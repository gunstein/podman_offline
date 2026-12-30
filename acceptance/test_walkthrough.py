"""Local checks of the reviewer's folder and the checks after a walkthrough."""

import contextlib
import copy
import io
import subprocess
import sys
import tempfile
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
        run = mock.Mock(id="walk-1", private=root / "private", cfg={"SSH_USER": "lab"})
        with mock.patch.object(walkthrough, "FOLDERS", root / "reviewers"):
            return walkthrough.write_folder(
                run, VALUES, ["platform", "app1"], "/dev/loop7"
            )

    def test_the_folder_holds_the_manual_the_task_and_the_logins_only(self):
        folder = self.folder()
        self.assertEqual(folder.stat().st_mode & 0o077, 0)
        self.assertEqual({path.name for path in folder.iterdir()},
                         {"PRODUCTION-INSTALL.md", "TASK.md", "ssh-config"})  # fmt: skip
        self.assertEqual(
            (folder / "PRODUCTION-INSTALL.md").read_bytes(),
            walkthrough.MANUAL.read_bytes(),
        )
        task = (folder / "TASK.md").read_text()
        for value in ("`myproduct-ops`", "`/dev/loop7`", "`platform`, `app1`", "9443"):
            self.assertIn(value, task)
        self.assertNotIn("$", task)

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
            key = [line for line in options if line.endswith("/private/runtime-key")]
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

    def test_settings_and_credentials_must_be_kept_and_the_certificate_new(self):
        walkthrough.check_kept(state(), finished())
        unchanged = finished()
        unchanged["files"]["state/platform/credentials/web/web.crt"] = "old"
        with self.assertRaisesRegex(RuntimeError, "not in use"):
            walkthrough.check_kept(state(), unchanged)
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
        now = finished()
        walkthrough.check_old_deleted(now)
        now["files"]["state/platform/old/web.key"] = "old"
        with self.assertRaisesRegex(RuntimeError, "old/web.key"):
            walkthrough.check_old_deleted(now)

    def test_only_the_word_ends_the_wait(self):
        with mock.patch("builtins.input", side_effect=["", "no", "done"]) as asked, \
                contextlib.redirect_stdout(io.StringIO()):  # fmt: skip
            walkthrough.wait(Path("/reviewers/walk-1"))
        self.assertEqual(asked.call_count, 3)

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
