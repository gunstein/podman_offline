"""Local checks of the trial's folders, its answers and the checks after it."""

import contextlib
import copy
import io
import json
import os
import re
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import manual_run
import trial_run
import upgrade_run
from manual_run import ROOT
from test_acceptance import runner

VALUES = {"product": "myproduct", "account": "myproduct-ops", "host": "prod.lab.test",
          "ip": "192.0.2.77", "port": "9443"}  # fmt: skip
REMOTE = (ROOT / "acceptance/remote.sh").read_text()


def state(*names):
    rows = [{"name": name, "complete": True, "state": "active"} for name in names]
    return {"status": {"components": rows}, "files": {"state/app1/config.yaml": "a"}}


COMPLETE = state("platform", "identity", "app1")


class FolderTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        with mock.patch.object(runner, "RUNS", self.root / "runs"):
            self.run = runner.Run("trial-1", "unused")
        self.run.private = self.root / "private"
        self.run.private.mkdir()
        (self.run.private / "runtime-key").write_text("synthetic-key")
        self.run.cfg = {"SSH_USER": "lab"}
        self.run.revision = "abc1234"
        with mock.patch.object(trial_run, "FOLDERS", self.root / "a trial"):
            self.folder = trial_run.write_folders(self.run, VALUES)
        self.laptop = self.folder / "laptop"

    def test_the_papers_have_every_value_and_the_laptop_shows_nothing_of_the_lab(self):
        self.assertEqual(
            {path.name for path in self.folder.iterdir()},
            {"laptop", "terminal.sh", "TASKS.md", "OBSERVATION.md", "PRODUCTION-INSTALL.md"},
        )  # fmt: skip
        self.assertEqual([p.name for p in self.laptop.iterdir()], [".laboratory"])
        for name in ("TASKS.md", "OBSERVATION.md"):
            text = (self.folder / name).read_text()
            self.assertNotIn("$", text)
            self.assertIn("`myproduct-ops`" if name == "TASKS.md" else "abc1234", text)

    def test_the_tasks_do_not_say_what_can_go_wrong(self):
        tasks = (self.folder / "TASKS.md").read_text().lower()
        for hint in ("subj_cache_size", "fapolicyd", "preflight", "myproduct-admin",
                     "dnf", "--uninstall", "journalctl", "step "):  # fmt: skip
            self.assertNotIn(hint, tasks)

    def test_the_window_logs_and_gives_ssh_and_scp_the_laboratorys_settings(self):
        """The real window, with programs that only print what they were given."""
        programs = self.root / "bin"
        programs.mkdir()
        for name in ("ssh", "scp"):
            (programs / name).write_text(f'#!/bin/sh\necho "RAN {name} $*"\n')
            (programs / name).chmod(0o700)
        subprocess.run(
            ["bash", str(self.folder / "terminal.sh")],
            input="pwd\nssh lab@prod.lab.test\nscp -r a lab@prod.lab.test:b/\nexit\n",
            env={**os.environ, "PATH": f"{programs}:{os.environ['PATH']}"},
            capture_output=True, text=True, check=True, timeout=30,
        )  # fmt: skip
        shown = (self.folder / "session.log").read_text()
        config = self.laptop / ".laboratory/ssh-config"
        self.assertRegex(shown, rf"(?m)^{re.escape(str(self.laptop))}\r?$")
        self.assertIn(f"RAN ssh -F {config} lab@prod.lab.test", shown)
        self.assertIn(f"RAN scp -F {config} -r a lab@prod.lab.test:b/", shown)

    def test_each_account_logs_in_at_the_name_the_manual_prints(self):
        config = self.laptop / ".laboratory/ssh-config"
        for user in ("lab", "myproduct-ops"):
            try:
                result = subprocess.run(
                    ["ssh", "-G", "-F", str(config), user + "@prod.lab.test"],
                    capture_output=True, text=True, check=True)  # fmt: skip
            except FileNotFoundError:
                self.skipTest("ssh is not installed")
            options = result.stdout.splitlines()
            for option in ("hostname 192.0.2.77", "hostkeyalias 192.0.2.77", "user " + user):  # fmt: skip
                self.assertIn(option, options)
            keys = [line for line in options if "runtime-key" in line]
            self.assertEqual(len(keys), int(user == "myproduct-ops"))

    def test_the_end_of_the_run_deletes_the_laptop_and_keeps_the_record(self):
        (self.laptop / "from-supplier").mkdir()
        (self.laptop / "from-supplier/web.key").write_text("synthetic-key")
        (self.folder / "session.log").write_text("shown")
        with contextlib.redirect_stdout(io.StringIO()):
            self.run.finalize()
        self.assertFalse(self.laptop.exists() or (self.root / "private").exists())
        self.assertTrue((self.folder / "session.log").exists())


class AnswerTests(unittest.TestCase):
    def answers(self, fails=(), found=COMPLETE, tried=None):
        """One try on a host where these actions fail; the actions and the answer."""
        actions = []

        def guest(role, action, **options):
            actions.append(action)
            if action in fails:
                raise RuntimeError(f"Command exited {fails[action]}")
            return json.dumps(found)

        run = mock.Mock(guest=guest)
        run.credentials = lambda: actions.append("credentials")
        tried = {} if tried is None else tried
        return actions, trial_run.try_app1(run, tried), tried

    def test_nothing_is_written_before_app1_is_installed(self):
        for found, fails in (
            (state("platform", "identity"), {}),
            (COMPLETE, {"upgrade-state": 1}),
        ):
            actions, answer, tried = self.answers(fails, found)
            self.assertEqual(actions, ["upgrade-state"])
            self.assertIn("NO ANSWER", answer)
            self.assertEqual(tried, {})

    def test_the_first_working_try_makes_the_items_and_later_ones_only_check(self):
        actions, answer, tried = self.answers()
        self.assertEqual(
            actions,
            ["upgrade-state", "upgrade-lab-ca", "credentials", "app1-e2e",
             "app1-markers-create", "app1-markers-check"],
        )  # fmt: skip
        self.assertIn("works, and", answer)
        self.assertEqual(tried["state"], COMPLETE)
        actions, answer, _ = self.answers({"app1-markers-check": 3}, tried=tried)
        self.assertEqual(actions, ["app1-markers-check"])
        self.assertIn("did NOT work", answer)

    def test_an_app_that_did_not_work_can_be_tried_again(self):
        _, answer, tried = self.answers({"app1-e2e": 1})
        self.assertIn("did NOT work", answer)
        self.assertNotIn("state", tried)
        actions, answer, _ = self.answers(tried=tried)
        # The passwords were already fetched, which works only once.
        self.assertNotIn("credentials", actions)
        self.assertIn("works, and", answer)


class CheckTests(unittest.TestCase):
    def test_a_copy_is_found_in_any_folder_and_other_files_are_not(self):
        delivered = {"myproduct-tools.rpm", "platform/credentials/web/web.key"}
        trial_run.check_copies("FILE .bashrc\nFILE web.key\n", delivered)
        for path in ("delivery/from-supplier/myproduct-tools.rpm",
                     "myproduct-tools.rpm", "d/platform/credentials/web/web.key"):  # fmt: skip
            with self.subTest(path), self.assertRaisesRegex(RuntimeError, path):
                trial_run.check_copies(f"FILE .bashrc\nFILE {path}\n", delivered)

    def test_the_home_is_listed_without_the_laboratorys_files(self):
        with tempfile.TemporaryDirectory() as home:
            for path in ("podman-offline-acceptance/x.rpm", "a b/x.rpm"):
                (Path(home) / path).parent.mkdir()
                (Path(home) / path).touch()
            output = subprocess.run(["bash", "-c", trial_run.HOME_FILES], text=True,
                                    env={**os.environ, "HOME": home},
                                    capture_output=True, check=True).stdout  # fmt: skip
        self.assertEqual(trial_run.listed(output), {"a b/x.rpm"})

    def test_the_supplier_puts_credentials_in_the_first_folder_only(self):
        with tempfile.TemporaryDirectory() as name:
            root = Path(name)
            for path in ("src/dist/delivery/a-1.rpm", "next/dist/delivery/a-2.rpm",
                         *(f"medium/{c}/credentials/x" for c in upgrade_run.CREDENTIALS),
                         "medium/PKI/private/ca.key"):  # fmt: skip
                (root / path).parent.mkdir(parents=True)
                (root / path).touch()
            output = subprocess.run(["bash", "-s"], input=trial_run.folders_script(name),
                                    capture_output=True, text=True, check=True).stdout  # fmt: skip
        self.assertEqual(
            trial_run.listed(output),
            {"from-supplier/a-1.rpm", "from-supplier-2/a-2.rpm",
             *(f"from-supplier/{c}/credentials/x" for c in upgrade_run.CREDENTIALS)},
        )  # fmt: skip


class ScenarioTests(unittest.TestCase):
    def run_all(self, trial=lambda tried: None, now=None):
        """Every step's own action, on a host that answers; checks of output record only."""
        run = mock.Mock(id="trial-1", product="myproduct", meta={}, handed_out="laptop")
        run.cfg = {"PROD_HOST": "prod.lab.test", "PROD_IP": "192.0.2.77", "HTTPS_PORT": "9443"}  # fmt: skip
        run.guest.return_value = json.dumps(now or COMPLETE)
        run.ssh.return_value = ""
        names, failed, checked = [], [], {}

        def step(name, action):
            names.append(name)
            try:
                action()
            except RuntimeError:
                failed.append(name)
                raise

        run.step = step
        files = {"platform/credentials/web/web.key"}

        def sent(output):
            expected = {
                f"{folder}/{name}"
                for folder, hashes in run.meta["rpms_sha256"].items()
                for name in hashes
            }
            return expected | {f"from-supplier/{name}" for name in files}

        def record(name):
            return lambda *arguments: checked.setdefault(name, arguments)

        with (
            mock.patch.multiple(
                trial_run,
                digests=lambda output, expected: dict.fromkeys(expected, "0"),
                credential_files=lambda output: files,
                listed=sent,
                write_folders=mock.Mock(return_value=Path("folder")),
                wait=lambda run, folder, tried: trial(tried),
                check_installed=record("installed"),
                check_inventory=record("packages"),
                check_copies=record("copies"),
            ),
            mock.patch.object(manual_run, "runtime_login"),
            contextlib.suppress(RuntimeError),
        ):
            trial_run.execute(run, ["scp"])
        return run, names, failed, checked

    def test_a_trial_is_followed_by_every_check(self):
        run, names, failed, checked = self.run_all(
            lambda tried: tried.update(state=COMPLETE)
        )
        self.assertEqual(failed, [])
        self.assertTrue(run.finished)
        self.assertEqual(len(names), len(set(names)))
        after = names[names.index("08-trial") + 1 :]
        self.assertEqual(len(after), 9)
        self.assertEqual(set(checked["installed"][2].values()), {"2"})
        # Only the second delivery's packages: the first's must have been removed.
        self.assertEqual({build for *_, build in checked["packages"][4]}, {"2"})
        self.assertIn("platform/credentials/web/web.key", checked["copies"][1])
        for call in run.guest.call_args_list:
            self.assertRegex(
                REMOTE, r"(?m)^([a-z0-9|-]*\|)?" + call.args[1] + r"(\|[a-z0-9|-]*)?\)"
            )
            if call.args[1] == "upgrade-state":
                self.assertEqual(call.kwargs, {"log_stdout": False})
        scripts = [call.args[1] for call in run.ssh.call_args_list]
        for script in scripts:
            subprocess.run(["bash", "-n"], input=script, text=True, check=True)
        # The server's settings are the participant's task.
        self.assertFalse([script for script in scripts if "subj_cache_size" in script])
        self.assertNotIn("admin-baseline", str(run.guest.call_args_list))

    def test_a_setting_that_is_gone_or_an_app_never_tried_fails(self):
        _, _, failed, _ = self.run_all()
        self.assertEqual(failed, ["09-kept"])
        changed = copy.deepcopy(COMPLETE)
        changed["files"]["state/app1/config.yaml"] = "b"
        _, _, failed, _ = self.run_all(lambda t: t.update(state=COMPLETE), changed)
        self.assertEqual(failed, ["09-kept"])

    def test_the_flag_starts_this_scenario(self):
        run = mock.Mock(upgrade_from=None, trial=True)
        for flag in ("renamed_product", "whoami", "rpm_manual", "install_probe"):
            setattr(run, flag, False)
        with mock.patch.object(trial_run, "execute") as execute:
            runner.Run.execute(run)
        execute.assert_called_once_with(run, runner.SCP)

    def test_the_flag_stands_alone_and_needs_a_terminal(self):
        base = ["acceptance.py", "--run", "x", "--trial"]
        for extra, terminal, cause in (
            ([], False, "in a terminal"),
            (["--recovery"], True, "only one"),
            (["--status-retry"], True, "separate"),
        ):
            error = io.StringIO()
            with (
                self.subTest(cause),
                mock.patch.object(sys, "argv", [*base, *extra, "run"]),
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
