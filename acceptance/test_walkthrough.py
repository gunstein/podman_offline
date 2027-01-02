"""Local checks of the reviewer's folder and the checks after a walkthrough."""

import contextlib
import copy
import io
import json
import os
import pty
import shutil
import signal
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

import upgrade_run
import walkthrough
from manual_run import ROOT, certificates
from test_acceptance import runner
from test_smoke_checks import write_ca

VALUES = {"product": "myproduct", "account": "myproduct-ops", "host": "prod.lab.test",
          "ip": "192.0.2.77", "port": "9443", "delivery": "/mnt"}  # fmt: skip


WEB = ("platform",)
BOTH = ("platform", "identity")


def state():
    names = ("state/platform/config.yaml", "state/app1/credentials/database/password",
             "state/installed/app1", *("state/" + n for n in certificates(*BOTH)))  # fmt: skip
    return {"files": {name: "old " + name for name in names}}


def delivered(replaced):
    return {name: "new " + name for name in certificates(*replaced)}


def finished(replaced):
    """As the manual leaves it: the certificates replaced, app1 upgraded."""
    now = copy.deepcopy(state())
    now["files"]["state/installed/app1"] = "new"
    for name, digest in delivered(replaced).items():
        now["files"]["state/" + name] = digest
    now["files"]["state/help/config.yaml"] = "new"
    return now


class WalkthroughTests(unittest.TestCase):
    def folder(self, replaced=WEB):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        root = Path(temporary.name)
        (root / "private").mkdir()
        (root / "private/runtime-key").write_text("synthetic-key")
        run = mock.Mock(id="walk-1", private=root / "private", cfg={"SSH_USER": "lab"})
        with mock.patch.object(walkthrough, "FOLDERS", root / "reviewers"):
            return walkthrough.write_folder(
                run, VALUES, ["platform", "app1"], "/dev/loop7", replaced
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
        for replaced, said in ((WEB, "a new web certificate that"),
                               (BOTH, "for the signing of logins")):  # fmt: skip
            task = (self.folder(replaced) / "TASK.md").read_text().lower()
            self.assertIn(said, " ".join(task.split()))
            for hint in ("replace a certificate", "refus", "differ", "warning", "step ",
                         "one at a time", "myproduct platform", "myproduct identity"):  # fmt: skip
                self.assertNotIn(hint, task)

    def test_the_scripts_are_valid_and_the_device_is_read(self):
        for script in (
            walkthrough.certificate_script("base", "prod.lab.test", BOTH),
            walkthrough.attach_script("base", "new"),
        ):
            subprocess.run(["bash", "-n"], input=script, text=True, check=True)
        self.assertEqual(
            walkthrough.attached_device("DEVICE /dev/loop0\n"), "/dev/loop0"
        )
        with self.assertRaisesRegex(RuntimeError, "device"):
            walkthrough.attached_device("DEVICE \n")

    def test_the_supplier_makes_new_certificates_and_names_their_digests(self):
        """The real scripts: the earlier delivery's credentials, then the new ones."""
        for replaced in (WEB, BOTH):
            with self.subTest(replaced), tempfile.TemporaryDirectory() as name:
                (Path(name) / "src").symlink_to(ROOT)

                def run(script, folder=name):
                    return subprocess.run(["bash", "-s"], input=script, cwd=folder,
                                          capture_output=True, text=True, check=True).stdout  # fmt: skip

                run(upgrade_run.credentials_script(name, "prod.lab.test", "src"))
                output = run(walkthrough.certificate_script(name, "prod.lab.test", replaced))  # fmt: skip
                found = walkthrough.delivered_certificates(output, replaced)
                made = {
                    str(path.relative_to(Path(name) / "new"))
                    for component in replaced
                    for path in (Path(name) / "new" / component).rglob("*")
                    if path.is_file()
                }
                # The medium gets the whole folder of each component.
                self.assertEqual(made, set(found))
                self.assertEqual(len(set(found.values())), len(found))

    def test_each_certificate_in_use_must_be_the_delivered_one(self):
        for replaced in (WEB, BOTH):
            output = "".join(f"NEW {digest.replace(' ', '')} {name}\n"
                             for name, digest in delivered(replaced).items())  # fmt: skip
            self.assertEqual(
                set(walkthrough.delivered_certificates(output, replaced)),
                set(delivered(replaced)),
            )
            walkthrough.check_certificates(delivered(replaced), finished(replaced))
            for name in certificates(*replaced):
                for other in ("old " + name, "third", None):
                    now = finished(replaced)
                    now["files"]["state/" + name] = other
                    with self.assertRaisesRegex(RuntimeError, name):
                        walkthrough.check_certificates(delivered(replaced), now)
        with self.assertRaisesRegex(RuntimeError, "did not name"):
            walkthrough.delivered_certificates("", WEB)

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

    def test_settings_and_other_credentials_must_be_kept(self):
        walkthrough.check_kept(delivered(BOTH), state(), finished(BOTH))
        names = ["state/platform/config.yaml", "state/app1/credentials/database/password"]  # fmt: skip
        # Only the delivered certificates may be other ones.
        names += ["state/" + name for name in certificates("identity")]
        for name in names:
            for value in ("new", None):
                now = finished(WEB)
                now["files"][name] = value
                with (
                    self.subTest(name=name, value=value),
                    self.assertRaisesRegex(RuntimeError, "changed or gone: " + name),
                ):
                    walkthrough.check_kept(delivered(WEB), state(), now)

    def test_every_old_private_key_must_be_deleted(self):
        for name in certificates(*BOTH):
            now = finished(BOTH)
            now["files"]["state/platform/saved/file"] = "old state/" + name
            with self.subTest(name):
                if name.endswith(".crt"):
                    walkthrough.check_old_deleted(delivered(BOTH), state(), now)
                    continue
                with self.assertRaisesRegex(RuntimeError, "saved/file"):
                    walkthrough.check_old_deleted(delivered(BOTH), state(), now)
        # Identity's key stays in use when only the web certificate is replaced.
        walkthrough.check_old_deleted(delivered(WEB), state(), finished(WEB))

    def test_the_colleague_tries_app1_until_the_reviewer_is_done(self):
        folder, output = self.folder(), io.StringIO()
        # The real command: only its exit status tells the product from the laboratory.
        run = mock.Mock(reviewer_key=folder / "runtime-key")
        run.write = run.log_streams = lambda *_: None
        run.guest = lambda *_: runner.Run.command(run, ["sh", "-c", f"exit {status}"])
        for status, expected in (
            (0, "works, and"), (3, "did NOT work"), (1, "NO ANSWER"), (255, "NO ANSWER"),
        ):  # fmt: skip
            answers = iter(["", "try", "done"])
            with (
                self.subTest(status=status),
                mock.patch("builtins.input", lambda _, answers=answers: next(answers)),
                contextlib.redirect_stdout(output),
            ):
                walkthrough.wait(run, folder)
                self.assertIn(expected, output.getvalue().splitlines()[-1 if status in (0, 3) else -3])  # fmt: skip
        self.assertFalse(run.reviewer_key.exists())

    def test_a_check_that_could_not_begin_is_not_the_apps_failure(self):
        """markers.py's two failures: its own files are missing, or the app refuses."""
        with tempfile.TemporaryDirectory() as name:
            root = Path(name)
            fake = root / "dev/smoke-test.py"
            fake.parent.mkdir()
            fake.write_text("BASE_PATH = '/app1'\ndef login(user): raise OSError\n")
            (root / "acceptance").mkdir()
            markers = Path(shutil.copy(Path(__file__).parent / "markers.py", root / "acceptance"))  # fmt: skip
            saved = root / "markers.json"
            saved.write_text(json.dumps({
                user: {"id": 1, "title": f"Acceptance r /app1 {user}"}
                for user in ("alice", "bob")}))  # fmt: skip
            for file in ("alice-password", "bob-password"):
                (root / file).write_text("synthetic")
            write_ca(root / "ca.crt")

            def status():
                return subprocess.run(
                    [sys.executable, str(markers), "check", str(saved), "r"],
                    env={"SMOKE_PASSWORD_DIR": name, "SMOKE_CA_FILE": name + "/ca.crt"},
                    capture_output=True, check=False,
                ).returncode  # fmt: skip

            self.assertEqual(status(), walkthrough.APP_FAILED)
            for file in ("bob-password", "ca.crt", "markers.json"):
                content = (root / file).read_text()
                (root / file).unlink()
                with self.subTest(file):
                    self.assertEqual(status(), 1)
                (root / file).write_text(content)
            (root / "ca.crt").write_text("")
            self.assertEqual(status(), 1)

    def test_a_closed_terminal_ends_the_run_and_removes_every_secret(self):
        self.ends_with_the_cleanup(lambda child, terminal: os.close(terminal))

    def test_a_terminated_run_removes_every_secret(self):
        def terminate(child, terminal):
            self.addCleanup(os.close, terminal)
            os.kill(child, signal.SIGTERM)

        self.ends_with_the_cleanup(terminate)

    def ends_with_the_cleanup(self, end):
        """The real run, report and cleanup, in a process of its own with a terminal."""
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        root = Path(temporary.name)

        def execute(run):
            run.private, run.dev_private = root / "private", "/run/user/1/x"
            run.private.mkdir()
            (run.private / "runtime-key").write_text("synthetic-key")
            run.cfg = {"SSH_USER": "lab"}
            run.guest = lambda *call: (root / "guest").write_text(" ".join(call))
            run.step("08-reviewer-folder", lambda: walkthrough.write_folder(
                run, VALUES, ["platform"], "/dev/loop7", WEB))  # fmt: skip
            run.step("08-walkthrough", lambda: walkthrough.wait(run, root / "x"))

        child, terminal = pty.fork()
        if not child:
            try:
                sys.stdin, sys.stdout, sys.stderr = (
                    os.fdopen(number, mode) for number, mode in enumerate("rww"))  # fmt: skip
                sys.argv = ["acceptance.py", "--run", "walk-1", "--upgrade-from",
                            "abc1234", "--walkthrough", "run"]  # fmt: skip
                walkthrough.FOLDERS = root / "reviewers"
                runner.RUNS = root / "runs"
                runner.Run.execute = execute
                os._exit(runner.main())
            finally:
                os._exit(99)
        shown = b""
        while b"has finished: " not in shown:
            shown += os.read(terminal, 4096)
        # Until it sleeps in the read: Python acts on a signal that comes just before
        # only when the read returns.
        status = Path(f"/proc/{child}/stat")
        deadline = time.monotonic() + 30
        while status.read_text().rsplit(")", 1)[1].split()[0] != "S":
            self.assertLess(time.monotonic(), deadline, "the run never waits")
            time.sleep(0.01)
        key = root / "reviewers/walk-1/runtime-key"
        self.assertTrue(key.exists())
        end(child, terminal)
        self.assertEqual(os.waitstatus_to_exitcode(os.waitpid(child, 0)[1]), 1)
        self.assertFalse(key.exists() or (root / "private").exists())
        self.assertEqual((root / "guest").read_text(), "DEV cleanup")
        report = (root / "runs/walk-1/REPORT.md").read_text()
        self.assertIn("NOT CLEAN", report)
        self.assertIn("| 11-cleanup | PASS |", report)

    def test_one_failed_deletion_does_not_stop_the_other(self):
        for blocked in ("private", "reviewer_key"):
            with self.subTest(blocked), tempfile.TemporaryDirectory() as name:
                root = Path(name)
                with mock.patch.object(runner, "RUNS", root / "runs"):
                    run = runner.Run("walk-1", "unused")
                run.finished = True
                run.private, run.reviewer_key = root / "private", root / "key"
                run.private.mkdir()
                run.reviewer_key.write_text("synthetic-key")
                target, function = (
                    (shutil, "rmtree") if blocked == "private" else (Path, "unlink")
                )
                with mock.patch.object(target, function, side_effect=PermissionError), \
                        contextlib.redirect_stdout(io.StringIO()), \
                        contextlib.redirect_stderr(io.StringIO()):  # fmt: skip
                    run.finalize()
                self.assertEqual((root / "private").exists(), blocked == "private")
                self.assertEqual((root / "key").exists(), blocked == "reviewer_key")
                self.assertFalse(run.finished)

    def test_a_full_disk_leaves_no_key(self):
        """Neither while the folder is written nor when the cleanup cannot be logged."""
        with tempfile.TemporaryDirectory() as name:
            root = Path(name)
            with mock.patch.object(runner, "RUNS", root / "runs"):
                run = runner.Run("walk-1", "unused")
            run.private = root / "private"
            run.private.mkdir()
            (run.private / "runtime-key").write_text("synthetic-key")
            run.cfg = {"SSH_USER": "lab"}
            write = Path.write_text

            def full(path, *arguments, **options):
                if path.name == "ssh-config":
                    raise OSError("No space left on device")
                return write(path, *arguments, **options)

            with (
                mock.patch.object(walkthrough, "FOLDERS", root / "reviewers"),
                mock.patch.object(Path, "write_text", full),
                self.assertRaises(OSError),
            ):
                walkthrough.write_folder(run, VALUES, ["platform"], "/dev/loop7", WEB)
            key = root / "reviewers/walk-1/runtime-key"
            self.assertTrue(key.exists())
            run.finished = True
            (run.folder / "logs").rmdir()
            with contextlib.redirect_stdout(io.StringIO()), \
                    contextlib.redirect_stderr(io.StringIO()):  # fmt: skip
                run.finalize()
            self.assertFalse(key.exists() or (root / "private").exists())
            self.assertFalse(run.finished)

    def test_the_flag_needs_an_earlier_commit_and_a_terminal(self):
        base = ["acceptance.py", "--run", "x", "--walkthrough"]
        for arguments, terminal, cause in (
            (base, True, "needs --upgrade-from"),
            ([*base, "--upgrade-from", "abc1234"], False, "in a terminal"),
            ([*base[:3], "--two-certificates"], True, "needs --walkthrough"),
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
