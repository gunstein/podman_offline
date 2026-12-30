"""Local checks of the reviewer's folder and the checks after a walkthrough."""

import contextlib
import copy
import io
import signal
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

import walkthrough
from test_acceptance import runner

VALUES = {"product": "myproduct", "account": "myproduct-ops", "host": "prod.lab.test",
          "ip": "192.0.2.77", "port": "9443", "delivery": "/mnt"}  # fmt: skip


def state():
    names = ("state/platform/config.yaml", "state/app1/credentials/database/password",
             "state/installed/app1", *("state/" + n for n in walkthrough.CERTIFICATE))  # fmt: skip
    return {"files": dict.fromkeys(names, "old")}


def finished():
    """As the manual leaves it: the certificate replaced, app1 upgraded."""
    now = copy.deepcopy(state())
    for name in ("state/installed/app1", *("state/" + n for n in walkthrough.CERTIFICATE)):  # fmt: skip
        now["files"][name] = "new"
    now["files"]["state/help/config.yaml"] = "new"
    return now


class WalkthroughTests(unittest.TestCase):
    def folder(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        root = Path(temporary.name)
        (root / "private").mkdir()
        (root / "private/runtime-key").write_text("synthetic-key")
        run = mock.Mock(id="walk-1", private=root / "private", cfg={"SSH_USER": "lab"})
        with mock.patch.object(walkthrough, "FOLDERS", root / "reviewers"):
            return walkthrough.write_folder(
                run, VALUES, ["platform", "app1"], "/dev/loop7"
            )

    def test_the_folder_holds_the_manual_the_task_and_the_logins_only(self):
        folder = self.folder()
        self.assertEqual(folder.stat().st_mode & 0o077, 0)
        self.assertEqual({path.name for path in folder.iterdir()},
                         {"PRODUCTION-INSTALL.md", "TASK.md", "ssh-config", "runtime-key"})  # fmt: skip
        self.assertEqual(
            (folder / "PRODUCTION-INSTALL.md").read_bytes(),
            walkthrough.MANUAL.read_bytes(),
        )
        task = (folder / "TASK.md").read_text()
        for value in ("`myproduct-ops`", "`/dev/loop7`", "`platform`, `app1`", "9443"):
            self.assertIn(value, task)
        self.assertNotIn("$", task)
        self.assertEqual((folder / "runtime-key").stat().st_mode & 0o777, 0o600)
        # Nothing leads to the run's own directory, which holds the users' passwords.
        self.assertNotIn("/private/", (folder / "ssh-config").read_text())

    def test_ssh_reads_both_logins(self):
        config = self.folder() / "ssh-config"
        for name, user in (("administrator", "lab"), ("runtime", "myproduct-ops")):
            try:
                result = subprocess.run(["ssh", "-G", "-F", str(config), name],
                                        capture_output=True, text=True, check=True)  # fmt: skip
            except FileNotFoundError:
                self.skipTest("ssh is not installed")
            options = result.stdout.splitlines()
            self.assertIn("user " + user, options)
            self.assertIn("hostname 192.0.2.77", options)
            key = [line for line in options if line.endswith("/runtime-key")]
            self.assertEqual(len(key), int(name == "runtime"))

    def test_the_task_does_not_say_what_can_go_wrong(self):
        task = walkthrough.TASK.read_text().lower()
        for hint in ("replace a certificate", "refus", "differs", "warning", "step "):
            self.assertNotIn(hint, task)

    def test_the_scripts_are_valid_and_the_device_is_read(self):
        for script in (
            walkthrough.certificate_script("base", "prod.lab.test"),
            walkthrough.attach_script("base", "new"),
        ):
            subprocess.run(["bash", "-n"], input=script, text=True, check=True)
        self.assertEqual(
            walkthrough.attached_device("DEVICE /dev/loop0\n"), "/dev/loop0"
        )
        with self.assertRaisesRegex(RuntimeError, "device"):
            walkthrough.attached_device("DEVICE \n")

    def test_the_certificate_in_use_must_be_the_delivered_one(self):
        output = "".join(f"NEW new {name}\n" for name in walkthrough.CERTIFICATE)
        delivered = walkthrough.delivered_certificate(output)
        walkthrough.check_certificate(delivered, finished())
        for other in ("old", "third"):
            now = finished()
            now["files"]["state/platform/credentials/web/web.key"] = other
            with self.assertRaisesRegex(RuntimeError, "web.key"):
                walkthrough.check_certificate(delivered, now)
        with self.assertRaisesRegex(RuntimeError, "did not name"):
            walkthrough.delivered_certificate("")

    def test_every_check_runs_and_one_failure_is_a_failure(self):
        ran = []

        def step(name, action):
            ran.append(name)
            action()

        def fails():
            raise RuntimeError("STOP")

        checks = [("a", fails), ("b", lambda: None), ("c", fails)]
        with self.assertRaisesRegex(RuntimeError, "failed a, c"):
            walkthrough.check_result(mock.Mock(step=step), checks)
        self.assertEqual(ran, ["a", "b", "c"])
        walkthrough.check_result(mock.Mock(step=step), checks[1:2])

    def test_older_packages_may_remain_but_the_new_ones_must_be_there(self):
        walkthrough.check_packages("old\nnew\nother\n", ["new"])
        with self.assertRaisesRegex(RuntimeError, "not installed: new"):
            walkthrough.check_packages("old\nother\n", ["new"])

    def test_settings_and_credentials_must_be_kept(self):
        walkthrough.check_kept(state(), finished())
        for name in ("state/platform/config.yaml", "state/app1/credentials/database/password"):  # fmt: skip
            for value in ("new", None):
                now = finished()
                now["files"][name] = value
                with (
                    self.subTest(name=name, value=value),
                    self.assertRaisesRegex(RuntimeError, "changed or gone: " + name),
                ):
                    walkthrough.check_kept(state(), now)

    def test_the_old_key_must_be_deleted(self):
        before, now = state(), finished()
        before["files"]["state/platform/credentials/web/web.key"] = "old key"
        walkthrough.check_old_deleted(before, now)
        now["files"]["state/platform/saved/key"] = "old key"
        with self.assertRaisesRegex(RuntimeError, "saved/key"):
            walkthrough.check_old_deleted(before, now)

    def test_the_colleague_tries_app1_until_the_reviewer_is_done(self):
        folder, output = self.folder(), io.StringIO()
        sign_in = mock.Mock(side_effect=[RuntimeError("STOP"), None])
        with mock.patch("builtins.input", side_effect=["", "try", "try", "done"]), \
                mock.patch.object(walkthrough.signal, "signal"), \
                contextlib.redirect_stdout(output):  # fmt: skip
            walkthrough.wait(folder, sign_in)
        self.assertRegex(output.getvalue(), r"did NOT work(.|\n)*works, and")
        self.assertFalse((folder / "runtime-key").exists())

    def test_a_closed_terminal_ends_the_wait_and_removes_the_key(self):
        """In a process of its own: a real SIGHUP while it waits for the answer."""
        folder = self.folder()
        code = (
            "import sys, pathlib; sys.path[:0] = sys.argv[1:3]\n"
            "import walkthrough\n"
            "try:\n"
            "    walkthrough.wait(pathlib.Path(sys.argv[3]), None)\n"
            "except KeyboardInterrupt:\n"
            "    print('cannot be shown', flush=True); sys.exit(7)\n"
        )
        here = Path(__file__).resolve().parent
        with subprocess.Popen(
            [sys.executable, "-B", "-c", code, str(here), str(here.parent), str(folder)],
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True,
        ) as process:  # fmt: skip
            assert process.stdout is not None
            while "the answer." not in process.stdout.readline():
                pass
            time.sleep(0.5)  # the handler is set right after that line
            process.send_signal(signal.SIGHUP)
            self.assertEqual(process.wait(timeout=20), 7)
        self.assertFalse((folder / "runtime-key").exists())

    def test_the_flag_needs_an_earlier_commit_and_a_terminal(self):
        base = ["acceptance.py", "--run", "x", "--walkthrough"]
        for arguments, terminal, cause in (
            (base, True, "needs --upgrade-from"),
            ([*base, "--upgrade-from", "abc1234"], False, "in a terminal"),
        ):
            error = io.StringIO()
            with (
                self.subTest(cause=cause),
                mock.patch.object(sys, "argv", [*arguments, "run"]),
                mock.patch.object(sys, "stdin", mock.Mock(isatty=lambda t=terminal: t)),
                mock.patch.object(runner, "Run") as run,
                contextlib.redirect_stderr(error),
                self.assertRaises(SystemExit),
            ):
                runner.main()
            run.assert_not_called()
            self.assertIn(cause, error.getvalue())


if __name__ == "__main__":
    unittest.main()
