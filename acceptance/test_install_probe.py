"""Local checks of the --install-probe scenario, without lab hosts.

The case script runs against stand-in commands (sudo, rpm, ausearch), the
mount check against a temporary directory, and the scenario's order against
a stand-in harness. Each check has a case that fails for the defect it reports.
"""

import contextlib
import io
import os
import re
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import install_probe
import manual_run

ROOT = Path(__file__).resolve().parents[1]


def write(path, text, mode=0o755):
    path.write_text(text)
    path.chmod(mode)


class StandIns:
    """A bin directory with stand-ins for the host commands the scripts use."""

    def __init__(self, directory):
        self.bin = Path(directory) / "bin"
        self.bin.mkdir()
        self.state = Path(directory) / "installed"
        write(self.bin / "sudo", '#!/bin/bash\n[[ $1 == -n ]] && shift\nexec "$@"\n')
        write(self.bin / "sleep", "#!/bin/sh\nexit 0\n")
        # rpm -q --quiet / --queryformat / -V for one package, from a state file.
        write(
            self.bin / "rpm",
            f"""#!/bin/bash
state={self.state}
case "$1 $2" in
    "-q --quiet") [[ -s $state ]];;
    "-q --queryformat") cat "$state";;
    "-V "*) [[ ! -e $state.changed ]];;
    *) exit 9;;
esac
""",
        )
        # AUSEARCH: none (no events), events (two denials) or broken.
        write(
            self.bin / "ausearch",
            """#!/bin/bash
case ${AUSEARCH:-none} in
    none) echo '<no matches>' >&2; exit 1;;
    events) printf '%s\\n' '----' 'type=FANOTIFY msg=audit(1): resp=2' \\
        'type=SYSCALL msg=audit(1): comm=sh' 'type=AVC msg=audit(2): denied'; exit 0;;
    *) echo 'Error opening log' >&2; exit 10;;
esac
""",
        )

    def environment(self, **extra):
        return dict(os.environ, PATH=f"{self.bin}:{os.environ['PATH']}", **extra)


class VersionAndLineTests(unittest.TestCase):
    def test_fixture_versions_surround_the_current_tools_version(self):
        self.assertEqual(install_probe.tools_versions("0.3.13"), ("0.3.12", "0.3.14"))
        for value in ("0.3.0", "0.3", "0.3.13-rc.1", ""):
            with self.subTest(value=value), self.assertRaises(ValueError):
                install_probe.tools_versions(value)
        current = (ROOT / "tools/VERSION").read_text().strip()
        install_probe.tools_versions(current)

    def test_the_tools_line_is_the_manuals_with_only_the_answer_given(self):
        manual = manual_run.command(
            "tools", dict.fromkeys(("account", "host", "ip", "port"), "") | {
                "delivery": install_probe.MEDIUM, "product": "cedar"})  # fmt: skip
        line = install_probe.tools_line("cedar")
        self.assertEqual(line, manual.replace("sudo dnf ", "sudo -n dnf -y ", 1))
        self.assertEqual(
            line,
            "sudo -n dnf -y --disablerepo='*' --setopt=localpkg_gpgcheck=0 install "
            "/mnt/probe/cedar-tools-*.rpm",
        )
        self.assertEqual(
            install_probe.tools_line("cedar", gpgcheck_option=False),
            "sudo -n dnf -y --disablerepo='*' install /mnt/probe/cedar-tools-*.rpm",
        )

    def test_a_changed_manual_line_stops_the_probe(self):
        for text in ("sudo rpm -U /mnt/probe/cedar-tools.rpm",
                     "sudo dnf install /mnt/probe/cedar-tools-*.rpm"):  # fmt: skip
            with (
                self.subTest(text=text),
                mock.patch.object(manual_run, "command", return_value=text),
                self.assertRaises(ValueError),
            ):
                if text.startswith("sudo dnf"):
                    install_probe.tools_line("cedar", gpgcheck_option=False)
                else:
                    install_probe.tools_line("cedar")


class CaseScriptTests(unittest.TestCase):
    """The case script, run locally against stand-in host commands."""

    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.hosts = StandIns(directory.name)

    def run_case(self, command, mask="077", **extra):
        script = install_probe.case_script("06-test", command, "cedar")
        return subprocess.run(
            # As the harness runs remote scripts: bash -se.
            ["bash", "-e", "-c", f"umask {mask}\n" + script],
            capture_output=True,
            text=True,
            env=self.hosts.environment(**extra),
            check=False,
        )

    def test_a_failing_command_is_recorded_and_indented(self):
        result = self.run_case('echo "Error: boom"; echo second; exit 3')
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertNotRegex(result.stdout, r"(?m)^(Error|FAIL):")
        probe = install_probe.parse(result.stdout, "06-test")
        self.assertEqual(
            {k: probe[k] for k in ("exit", "denials", "before", "after", "verify")},
            {"exit": 3, "denials": 0, "before": "none", "after": "none", "verify": "none"},
        )  # fmt: skip
        self.assertEqual(probe["message"], ["Error: boom", "second"])

    def test_installed_tools_are_reported_with_their_verification(self):
        self.hosts.state.write_text("0.3.13")
        probe = install_probe.parse(self.run_case("true").stdout, "06-test")
        self.assertEqual((probe["before"], probe["after"], probe["verify"]),
                         ("0.3.13", "0.3.13", "ok"))  # fmt: skip
        Path(str(self.hosts.state) + ".changed").touch()
        probe = install_probe.parse(self.run_case("true").stdout, "06-test")
        self.assertEqual(probe["verify"], "changed")

    def test_the_command_changes_the_installed_version(self):
        command = f"printf 0.3.14 > {self.hosts.state}"
        probe = install_probe.parse(self.run_case(command).stdout, "06-test")
        self.assertEqual((probe["before"], probe["after"]), ("none", "0.3.14"))

    def test_events_are_counted_and_shown_indented(self):
        result = self.run_case("true", AUSEARCH="events")
        probe = install_probe.parse(result.stdout, "06-test")
        self.assertEqual(probe["denials"], 2)
        self.assertIn("> type=AVC msg=audit(2): denied", result.stdout)
        self.assertNotRegex(result.stdout, r"(?m)^type=")

    def test_a_failed_audit_lookup_fails_the_case(self):
        result = self.run_case("true", AUSEARCH="broken")
        self.assertEqual(result.returncode, 4)
        self.assertIn("FAIL: ausearch exited 10", result.stdout)
        self.assertIsNone(install_probe.RESULT.search(result.stdout))

    def test_a_wrong_umask_fails_before_the_command(self):
        marker = Path(self.hosts.bin.parent) / "ran"
        result = self.run_case(f"touch {marker}", mask="022")
        self.assertEqual(result.returncode, 4)
        self.assertIn("FAIL: umask is not 0077", result.stdout)
        self.assertFalse(marker.exists())


class ResultTests(unittest.TestCase):
    LINE = "PROBE case=07-x exit=0 denials=0 before=none after=0.3.13 verify=ok\n"

    def test_exactly_one_line_of_this_case(self):
        output = "| first\n| second\n| third\n| fourth\n| fifth\n| sixth\n| last\n"
        result = install_probe.parse(output + self.LINE, "07-x")
        self.assertEqual(
            result["message"], ["first", "second", "third", "fifth", "sixth", "last"]
        )
        for text in ("", self.LINE * 2, self.LINE.replace("07-x", "07-y")):
            with self.subTest(text=text), self.assertRaises(RuntimeError):
                install_probe.parse(text, "07-x")

    def test_each_expectation_is_checked(self):
        result = install_probe.parse(self.LINE, "07-x")
        install_probe.check(result, status=0, before="none", after="0.3.13", denials=0)
        for expected in ({"status": 1}, {"before": "0.3.13"}, {"after": "none"},
                         {"denials": 1}):  # fmt: skip
            with self.subTest(expected=expected), self.assertRaises(RuntimeError):
                install_probe.check(result, **expected)
        changed = install_probe.parse(self.LINE.replace("=ok", "=changed"), "07-x")
        with self.assertRaisesRegex(RuntimeError, "rpm -V"):
            install_probe.check(changed)
        install_probe.check(dict(result, exit=126, denials=3))  # recorded only


class MediumTests(unittest.TestCase):
    """The mount check, run against a directory and stand-in mount commands."""

    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.hosts = StandIns(directory.name)
        self.medium = Path(directory.name) / "medium"
        self.medium.mkdir()
        write(self.medium / "install.sh", "#!/bin/sh\n")
        write(self.medium / "cedar-tools-0.3.13-1.noarch.rpm", "", 0o644)
        for name in ("mountpoint", "ls"):
            write(self.hosts.bin / name, f"#!/bin/bash\n"
                  f"[[ {name} == ls && $1 != -*Z* ]] && exec /bin/ls \"$@\"\nexit 0\n")  # fmt: skip
        self.options = "ro,nosuid,nodev,noexec,relatime"

    def check(self, names=("cedar-tools-0.3.13-1.noarch.rpm", "install.sh")):
        write(self.hosts.bin / "findmnt", f"#!/bin/sh\necho iso9660 {self.options}\n")
        with mock.patch.object(install_probe, "MEDIUM", str(self.medium)):
            script = install_probe.prod_mount_script("/base", list(names))
        return subprocess.run(["bash", "-c", script], capture_output=True, text=True,
                              env=self.hosts.environment(), check=False)  # fmt: skip

    def test_the_delivery_on_a_restricted_mount_passes(self):
        result = self.check()
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_each_missing_mount_option_fails(self):
        for option in ("ro", "noexec", "nosuid", "nodev"):
            with self.subTest(option=option):
                self.options = ",".join(
                    o
                    for o in ["ro", "nosuid", "nodev", "noexec", "relatime"]
                    if o != option
                )
                result = self.check()
                self.assertEqual(result.returncode, 1)
                self.assertIn("lacks " + option, result.stdout)

    def test_other_content_or_a_lost_mode_fails(self):
        result = self.check(names=("install.sh",))
        self.assertIn("FAIL:", result.stdout)
        (self.medium / "install.sh").chmod(0o644)
        result = self.check()
        self.assertIn("install.sh lost its mode 0755", result.stdout)


class DevScriptTests(unittest.TestCase):
    def test_the_dev_scripts_are_valid_bash(self):
        for script in (
            install_probe.dev_fixtures_script("$HOME/b", "cedar", "0.3.12", "0.3.14"),
            install_probe.dev_iso_script("$HOME/b", "cedar"),
            install_probe.FACTS,
            install_probe.GPGCHECK_ON,
        ):
            subprocess.run(["bash", "-n", "-c", script], check=True)

    def test_the_image_holds_the_delivery_and_an_executable_script(self):
        with tempfile.TemporaryDirectory() as directory:
            base = Path(directory)
            hosts = StandIns(directory)
            (base / "src/dist/delivery").mkdir(parents=True)
            (base / "src/dist/delivery/cedar-tools-0.3.13-1.noarch.rpm").write_text("")
            # The stand-in image writer copies the tree it was given.
            write(hosts.bin / "xorriso", '#!/bin/bash\nout=; while (($#)); do\n'
                  '[[ $1 == -o ]] && { out=$2; shift; }; last=$1; shift; done\n'
                  'cp -a "$last" "$out.tree"; touch "$out"\n')  # fmt: skip
            result = subprocess.run(
                ["bash", "-c", "umask 077\n" + install_probe.dev_iso_script(str(base), "cedar")],
                capture_output=True, text=True, env=hosts.environment(), check=False,
            )  # fmt: skip
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            tree = base / "probe/delivery.iso.tree"
            script = tree / "install.sh"
            self.assertEqual(script.stat().st_mode & 0o777, 0o755)
            self.assertEqual(
                script.read_text(), install_probe.INSTALL_SH.format(product="cedar")
            )
            self.assertIn("$(id -un)", script.read_text())
            rpm = tree / "cedar-tools-0.3.13-1.noarch.rpm"
            self.assertEqual(rpm.stat().st_mode & 0o777, 0o644)
            self.assertEqual(tree.stat().st_mode & 0o777, 0o755)


class FakeRun:
    """A harness stand-in: steps run in order and stop at the first failure."""

    def __init__(self, folder, product="cedar", results=None):
        self.folder = Path(folder)
        self.id = "probe-test"
        self.product = product
        self.cfg = {"HTTPS_PORT": "9443"}
        self.meta = {}
        self.steps = []
        self.commands = []
        self.finished = False
        self.results = results or {}
        self.tools = (ROOT / "tools/VERSION").read_text().strip()

    def step(self, name, action):
        self.steps.append(name)
        action()

    def write(self, text):
        pass

    def host(self, role):
        return "lab@" + role.lower()

    def guest(self, role, action, *args, **kwargs):
        self.commands.append((role, action))

    def reset(self, role):
        self.commands.append((role, "reset"))

    def command(self, args, script=None):
        self.commands.append(tuple(map(str, args)))
        if args[0] == "scp" and not str(args[-1]).startswith("lab@"):
            Path(args[-1]).write_text("copy")
        return ""

    def ssh(self, role, script):
        if "delivery.iso" in script and role == "DEV" and "maker" in script:
            return (f"-rw-r--r--. 1 lab lab 1 cedar-platform-1.0.0-1-1.0.0-1.noarch.rpm\n"
                    f"-rw-r--r--. 1 lab lab 1 cedar-tools-{self.tools}-1.noarch.rpm\n")  # fmt: skip
        found = re.search(r"^case_id='?([\w-]+)'?$", script, re.MULTILINE)
        if not found:
            return ""
        case = found[1]
        exit_status, denials, before, after, message = self.results.get(
            case, self.expected(case)
        )
        return (f"| {message}\nPROBE case={case} exit={exit_status} denials={denials} "
                f"before={before} after={after} verify={'none' if after == 'none' else 'ok'}\n")  # fmt: skip

    def expected(self, case):
        older, newer = install_probe.tools_versions(self.tools)
        current = self.tools
        return {
            "06-p4-admin-without-tools": (1, 0, "none", "none", "sudo: cedar-admin: command not found"),
            "06-p1-direct-script": (1, 0, "none", "none", "Permission denied"),
            "06-p2-sh-script": (126, 2, "none", "none", "Operation not permitted"),
            "07-p3-none": (0, 0, "none", current, "Complete!"),
            "07-p3-same": (0, 0, current, current, "Nothing to do."),
            "07-p3-setup-newer": (0, 0, current, newer, "Complete!"),
            "07-p3-newer-installed": (0, 0, newer, newer, "Nothing to do."),
            "07-p3-setup-older": (0, 0, newer, older, "Complete!"),
            "07-p3-older-installed": (0, 0, older, current, "Complete!"),
            "08-p5-admin": (0, 0, current, current, "PASS: cedar-admin completed"),
            "10-p6-without-setopt": (1, 0, "none", "none", "is not signed"),
            "10-p6-with-setopt": (0, 0, "none", current, "Complete!"),
        }[case]  # fmt: skip


class ScenarioTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.folder = directory.name

    def test_the_cases_run_in_their_declared_order_and_are_recorded(self):
        run = FakeRun(self.folder)
        install_probe.execute(run, ["scp"], strict=True)
        self.assertTrue(run.finished)
        steps = run.steps
        cases = [s for s in steps if re.match(r"\d\d-p\d", s)]
        self.assertEqual(cases, [
            "06-p4-admin-without-tools", "06-p1-direct-script", "06-p2-sh-script",
            "07-p3-none", "07-p3-same", "07-p3-setup-newer", "07-p3-newer-installed",
            "07-p3-setup-older", "07-p3-older-installed", "08-p5-admin", "08-p5-passed",
            "10-p6-without-setopt", "10-p6-with-setopt"])  # fmt: skip
        # P2 is applied before anything of the product, again after the reset.
        self.assertLess(
            steps.index("05-fapolicyd-p2"), steps.index("06-p4-admin-without-tools")
        )
        self.assertLess(steps.index("09-reset-prod"), steps.index("09-fapolicyd-p2"))
        self.assertLess(
            steps.index("09-fapolicyd-p2"), steps.index("10-p6-without-setopt")
        )
        self.assertLess(
            steps.index("10-gpgcheck-on"), steps.index("10-p6-without-setopt")
        )
        recorded = run.meta["install_probe_cases"]
        self.assertEqual(recorded["06-p2-sh-script"]["exit"], 126)
        self.assertEqual(recorded["06-p2-sh-script"]["denials"], 2)
        self.assertEqual(sorted(p.name for p in Path(self.folder).iterdir()), [])

    def test_p1_runs_without_the_p2_steps(self):
        run = FakeRun(self.folder)
        install_probe.execute(run, ["scp"])
        self.assertFalse([s for s in run.steps if "fapolicyd-p2" in s])

    def test_the_supported_path_fails_on_any_denial_or_wrong_result(self):
        run = FakeRun(self.folder)
        current = run.tools
        for case, result in (
            ("07-p3-none", (0, 1, "none", current, "Complete!")),
            ("07-p3-none", (1, 0, "none", "none", "Error: nothing provides python3")),
            ("07-p3-older-installed", (0, 0, "0.0.1", current, "Complete!")),
            ("08-p5-admin", (0, 0, current, current, "[OK] preflight")),
            ("06-p1-direct-script", (0, 0, "none", current, "installed")),
        ):
            with (
                self.subTest(case=case, result=result),
                tempfile.TemporaryDirectory() as folder,
            ):
                run = FakeRun(folder, results={case: result})
                with self.assertRaises(RuntimeError):
                    install_probe.execute(run, ["scp"])
                self.assertFalse(run.finished)


class HarnessTests(unittest.TestCase):
    """The probe's place in acceptance.py."""

    @classmethod
    def setUpClass(cls):
        import importlib.util

        spec = importlib.util.spec_from_file_location(
            "probe_runner", Path(__file__).with_name("acceptance.py")
        )
        assert spec is not None and spec.loader is not None
        cls.runner = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(cls.runner)

    def test_a_finished_probe_collects_the_audit_without_the_check(self):
        with (
            tempfile.TemporaryDirectory() as root,
            contextlib.redirect_stdout(io.StringIO()),
        ):
            with mock.patch.object(self.runner, "RUNS", Path(root)):
                run = self.runner.Run("probe", "not-used")
            run.install_probe = run.finished = run.prod_ready = True
            run.guest = mock.Mock()
            run.cleanup = mock.Mock()
            run.finalize()
            run.guest.assert_called_once_with("PROD", "audit")

    def test_the_probe_is_a_separate_focused_scenario(self):
        for extra in (["--status-retry"], ["--rpm-manual"], ["--whoami"]):
            argv = ["acceptance.py", "--run", "x", "run", "--install-probe"] + extra
            with self.subTest(extra=extra), mock.patch.object(sys, "argv", argv), \
                    contextlib.redirect_stderr(io.StringIO()), \
                    self.assertRaises(SystemExit) as stopped:  # fmt: skip
                self.runner.main()
            self.assertEqual(stopped.exception.code, 2)


if __name__ == "__main__":
    unittest.main()
