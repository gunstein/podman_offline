"""Local checks of the disk use measurement, without lab hosts."""

import json
import os
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

import disk_use

MIB = disk_use.MIB
ROOT = "/var/lib/myproduct"


def answer(disks, sizes=(("one", 100, 90), ("two", 300, 280))):
    rows = [{"places": places, "before": before * MIB, "lowest": lowest * MIB, "now": now * MIB}
            for places, before, lowest, now in disks]  # fmt: skip
    return f"DISKS {json.dumps(rows)}\n" + "".join(
        f"RELEASE {name} {package * MIB} {images * MIB}\n"
        for name, package, images in sizes
    )


class WatcherTests(unittest.TestCase):
    def test_a_file_that_is_gone_again_is_in_the_peak(self):
        size = 64 * MIB
        with tempfile.TemporaryDirectory() as folder:
            result = Path(folder, "answer.json")
            # Neither is there yet; both are on the disk of the folder.
            places = [folder + "/product", folder + "/other/below"]
            watcher = subprocess.Popen(
                [sys.executable, "-I", "-B", "-c", disk_use.WATCHER, str(result), *places])  # fmt: skip
            try:

                def until(condition):
                    limit = time.monotonic() + 20
                    while time.monotonic() < limit:
                        if result.exists():
                            found = json.loads(result.read_text())
                            if condition(found[0]):
                                return found
                        time.sleep(0.02)
                    self.fail("the watcher never answered that")

                until(lambda disk: True)
                with open(folder + "/temporary", "wb") as stream:
                    os.posix_fallocate(stream.fileno(), 0, size)
                # Other tests use the same disk, so only roughly.
                until(lambda disk: disk["before"] - disk["lowest"] > size * 3 // 4)
                os.unlink(folder + "/temporary")
                found = until(lambda disk: disk["now"] - disk["lowest"] > size * 3 // 4)
            finally:
                watcher.kill()
                watcher.wait()
        self.assertEqual([disk["places"] for disk in found], [places])

    def test_the_factor_is_the_products_own(self):
        text = (Path(__file__).resolve().parents[1] / "tools/host.py").read_text()
        self.assertIn(f"\nUNPACKED = {disk_use.UNPACKED}\n", text)

    def test_systemd_expands_nothing_in_the_watcher(self):
        self.assertNotIn("$", disk_use.WATCHER)
        self.assertNotIn("%", disk_use.WATCHER)


class ScriptTests(unittest.TestCase):
    def run_script(self, script, stubs):
        return subprocess.run(["bash", "-c", stubs + script], capture_output=True,
                              text=True, check=False)  # fmt: skip

    def test_a_watcher_that_does_not_answer_stops_the_run(self):
        sudo = 'sleep() { :; }\nsudo() { echo "$*" >&2; [[ $2 != test ]] || %s; }\n'
        script = disk_use.start_script("myproduct")
        result = self.run_script(script, sudo % "true")
        self.assertEqual(result.returncode, 0, result.stderr)
        # It ends by itself when the run stops before the measurement does.
        self.assertIn("-p RuntimeMaxSec=7200", result.stderr)
        self.assertIn(f"{disk_use.ANSWER} {ROOT} /var/tmp /tmp", result.stderr)
        result = self.run_script(script, sudo % "false")
        self.assertEqual(result.returncode, 1)
        self.assertIn("FAIL: the disk use is not watched", result.stdout)

    def test_the_answer_needs_a_live_watcher_and_every_size(self):
        stubs = """sudo() {{
    case "$*" in
        *is-active*) {active};;
        *" cat "*) echo '[]';;
        *" find "*) {find};;
    esac
}}
rpm() {{ {rpm}; }}
"""
        working = {"active": "true", "find": "echo 3; echo 4", "rpm": "echo 9"}
        script = disk_use.stop_script("myproduct", ["one", "two"])
        result = self.run_script(script, stubs.format(**working))
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout, "DISKS []\nRELEASE one 9 7\nRELEASE two 9 7\n")
        for broken in working:
            with self.subTest(broken=broken):
                stub = stubs.format(**{**working, broken: "false"})
                self.assertNotEqual(self.run_script(script, stub).returncode, 0)


class ReportTests(unittest.TestCase):
    NAMES = ("one", "two")

    def record(self, output, command):
        run = mock.Mock(product="myproduct", meta={})
        run.ssh.return_value = output
        disk_use.record(run, "06-step", command, self.NAMES)
        return run.meta["disk_use"]["06-step"]

    def test_the_use_and_the_estimate_of_each_disk(self):
        shared = [([ROOT, "/var/tmp", "/tmp"], 5000, 4200, 4600)]
        apart = [([ROOT], 5000, 4600, 4600), (["/var/tmp", "/tmp"], 900, 600, 900)]
        for command, disks, use, estimate in (
            ("packages", shared, [(800, 400)], [400]),
            ("images", shared, [(800, 400)], [3 * 370 + 280]),
            ("images", apart, [(400, 400), (300, 0)], [3 * 370, 280]),
            ("images again", apart, [(400, 400), (300, 0)], [0, 0]),
        ):
            with self.subTest(command=command, disks=len(disks)):
                found = self.record(answer(disks), command)
                self.assertEqual(found["loads"], command)
                self.assertEqual(found["releases_mib"], {"one": [100, 90], "two": [300, 280]})  # fmt: skip
                self.assertEqual([(disk["highest_use_mib"], disk["kept_mib"])
                                  for disk in found["disks"]], use)  # fmt: skip
                self.assertEqual([disk["estimate_mib"] for disk in found["disks"]], estimate)  # fmt: skip

    def test_a_use_above_the_estimate_is_recorded_not_refused(self):
        found = self.record(answer([([ROOT], 9000, 1000, 1000)]), "packages")
        self.assertEqual(found["disks"][0]["highest_use_mib"], 8000)

    def test_a_measurement_that_shows_nothing_is_refused(self):
        used = [([ROOT], 5000, 4600, 4600)]
        for output, cause in (
            (answer([([ROOT], 5000, 5000, 5000)]), "no disk use was measured"),
            (answer(used, [("one", 100, 90)]), "the sizes of the releases are not known"),
            ("", "the sizes of the releases are not known"),
        ):  # fmt: skip
            with self.subTest(cause=cause), self.assertRaisesRegex(RuntimeError, cause):
                self.record(output, "images")


if __name__ == "__main__":
    unittest.main()
