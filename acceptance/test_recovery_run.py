"""Local checks of the --recovery scenario, without lab hosts."""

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
import recovery_run
import upgrade_run
from test_acceptance import runner

REMOTE = Path(__file__).with_name("remote.sh").read_text()
VALUES = {"product": "myproduct"}
ROW = "is still required by: ..."


def host_state():
    """What recovery-state answers with identity and app1 installed."""
    files = {
        f"state/{component}/{name}": ["d-" + component + name, 32]
        for component in ("identity", "app1")
        for name in ("config.yaml", "credentials/database/password")
    }
    files["state/installed/app1"] = ["marker", 8]
    return {
        "files": files,
        "containers": {"app1-web": "c1 100", "identity-app": "c2 100"},
        "volumes": ["app1-data", "identity-data"],
    }


class Checks(unittest.TestCase):
    def fails(self, cause, check, *arguments, **options):
        with self.assertRaisesRegex(RuntimeError, re.escape(cause)):
            check(*arguments, **options)


class CheckTests(Checks):
    def test_every_unintended_change_is_named_without_its_content(self):
        before = host_state()
        recovery_run.check_unchanged(before, host_state())
        for cause, change in (
            ("files changed: state/installed/app1", lambda s: s["files"].pop("state/installed/app1")),
            ("files changed: state/app1/config.yaml",
             lambda s: s["files"].update({"state/app1/config.yaml": ["other", 32]})),
            ("files changed: incoming/x", lambda s: s["files"].update({"incoming/x": ["new", 1]})),
            ("again or gone: app1-web", lambda s: s["containers"].update({"app1-web": "c1 200"})),
            ("again or gone: identity-app", lambda s: s["containers"].pop("identity-app")),
            ("volumes changed: app1-data", lambda s: s["volumes"].remove("app1-data")),
        ):  # fmt: skip
            now = host_state()
            change(now)
            with self.subTest(cause=cause):
                self.fails(cause, recovery_run.check_unchanged, before, now)

    def test_only_what_the_step_may_write_is_allowed(self):
        now = host_state()
        now["files"]["state/app1/new"] = ["x", 1]
        recovery_run.check_unchanged(host_state(), now, ["state/app1/"])
        now["files"]["state/app10/new"] = ["x", 1]
        self.fails("files changed: state/app10/new", recovery_run.check_unchanged,
                   host_state(), now, ["state/app1/"])  # fmt: skip

    def test_a_lost_unrelated_package_is_found(self):
        before = "bash (none):5-1.x86_64\nkernel (none):5-1.x86_64\nkernel (none):5-1.x86_64\n"
        recovery_run.check_same_packages(before, before)
        self.fails("packages changed: bash", recovery_run.check_same_packages,
                   before, before.split("\n", 1)[1])  # fmt: skip
        self.fails("packages changed: kernel", recovery_run.check_same_packages,
                   before, before.rsplit("kernel", 1)[0])  # fmt: skip

    def test_a_generated_secret_must_be_there_and_complete(self):
        path = "state/app1/credentials/database/password"
        state = host_state()
        recovery_run.check_generated(state, [path])
        state["files"][path] = ["x", 3]
        self.fails("is incomplete: 3", recovery_run.check_generated, state, [path])
        del state["files"][path]
        self.fails("was not made", recovery_run.check_generated, state, [path])

    def test_the_generated_secrets_are_the_ones_the_components_declare(self):
        for component, paths in recovery_run.GENERATED.items():
            text = (manual_run.ROOT / "components" / component / "config.defaults.yaml").read_text()  # fmt: skip
            declared = re.findall(
                r"path: credentials/(\S+)\n    generate:\n    - (\S+)", text
            )
            self.assertEqual({"/".join(pair) for pair in declared}, set(paths))

    def test_deleting_one_component_leaves_nothing_of_it_and_all_of_the_others(self):
        now = host_state()
        now["files"] = {k: v for k, v in now["files"].items() if "app1" not in k}
        now["volumes"] = ["identity-data"]
        check = recovery_run.check_deleted
        check(host_state(), now, "app1")
        for cause, change in (
            ("app1 still has app1-data", lambda s: s["volumes"].append("app1-data")),
            ("app1 still has state/app1/x", lambda s: s["files"].update({"state/app1/x": ["x", 1]})),
            ("other data changed: identity-data", lambda s: s["volumes"].clear()),
            ("other data changed: state/identity/credentials/database/password",
             lambda s: s["files"].pop("state/identity/credentials/database/password")),
        ):  # fmt: skip
            other = copy.deepcopy(now)
            change(other)
            with self.subTest(cause=cause):
                self.fails(cause, check, host_state(), other, "app1")

    def test_exactly_the_named_packages_are_removed(self):
        done = "PASS: myproduct-admin completed"
        names = ["myproduct-app1-1.0.0-1", "myproduct-app1-1.0.0-2"]
        lines = ["[OK] removed " + name for name in names]
        recovery_run.check_removed("\n".join([*lines, done]), VALUES, names)
        for printed in (lines[:1], [*lines, "[OK] removed myproduct-help-1.0.0-1"]):
            self.fails("removed: ", recovery_run.check_removed,
                       "\n".join([*printed, done]), VALUES, names)  # fmt: skip
        self.fails("no PASS line", recovery_run.check_removed, "\n".join(lines), VALUES, names)  # fmt: skip

    def test_a_refusal_without_a_row_in_the_manual_is_a_missing_instruction(self):
        table = (
            "Text about No such row\n| `... is full` | administrator | Not `other`. |\n"
        )
        recovery_run.check_documented("is full", table)
        for row in ("No such row", "other"):
            self.fails("the manual has no row for " + row,
                       recovery_run.check_documented, row, table)  # fmt: skip

    def test_a_full_disk_is_recognized_in_each_programs_own_words(self):
        for text in (
            "ERROR: [Errno 28] No space left on device: '/x/.record-1'",
            "write /x/layer: no space left on device",
            "Error: database or disk is full",
            "installing package a needs 210MB more space on the /x filesystem",
            "   At least 210MB more space needed on the /x filesystem.",
        ):
            self.assertRegex(text, recovery_run.DISK_FULL)
        self.assertNotRegex("ERROR: Missing /x/credentials", recovery_run.DISK_FULL)


class RefusalTests(Checks):
    """Refusals with a host that answers what each test says."""

    REASON = "Platform is still required by: app1"
    COMMAND = ("uninstall", {"fill": {"<component>": "platform"}})

    def setUp(self):
        self.answers = []  # (exit status, output) of each command
        self.commands = []
        self.state = host_state()
        self.actions = []
        run = mock.Mock()
        run.step = lambda name, action: action()
        run.ssh.return_value = "bash (none):5-1.x86_64\n"
        run.guest.side_effect = self.guest
        self.run_, self.refusals = run, recovery_run.Refusals(run, VALUES)
        patcher = mock.patch.object(manual_run, "run_step", self.run_step)
        patcher.start()
        self.addCleanup(patcher.stop)

    def guest(self, role, action, **options):
        self.actions.append(action)
        return json.dumps(self.state)

    def run_step(self, run, step, values, answers=(), stop="", expect=0, **options):
        self.commands.append((step, options))
        status, output = self.answers.pop(0)
        if callable(output):
            output = output()
        if status != expect:
            raise manual_run.UnexpectedExit(f"exited {status}", output)
        return output

    def refuse(self, output=None, **options):
        self.answers.append((1, output or "ERROR: " + self.REASON))
        self.refusals.refused("first", ROW, self.REASON, self.COMMAND, **options)

    def test_the_same_command_passes_after_the_remedy(self):
        self.refuse()
        self.answers.append((0, "[OK] done"))
        checked = []
        self.refusals.recovered("again", "first", checked.append)
        self.assertEqual(self.commands, [self.COMMAND, self.COMMAND])
        self.assertEqual(checked, ["[OK] done"])
        self.refusals.finish()

    def test_a_remedy_that_repeats_the_same_refusal_is_a_loop(self):
        cause = "the documented remedy leads to the same refusal again: " + self.REASON
        for status in (0, 1, 2):
            self.refuse()
            self.answers.append((status, "ERROR: " + self.REASON))
            with self.subTest(status=status):
                self.fails(cause, self.refusals.recovered, "again", "first", mock.Mock())  # fmt: skip
            # Also when the next stop was expected, for another reason.
            self.refuse()
            self.answers.append((1, "ERROR: " + self.REASON))
            self.fails(cause, self.refusals.refused, "second", ROW, "another reason",
                       None, "first")  # fmt: skip
            self.refusals.open.clear()

    def test_another_failure_after_the_remedy_is_not_called_a_loop(self):
        self.refuse()
        self.answers.append((1, "ERROR: something else"))
        self.fails("exited 1", self.refusals.recovered, "again", "first", mock.Mock())

    def test_a_refusal_that_is_never_followed_up_fails_the_scenario(self):
        self.refuse()
        self.fails("never recovered: first", self.refusals.finish)
        with self.assertRaises(KeyError):
            self.refusals.recovered("again", "another step", mock.Mock())

    def test_a_refusal_that_is_wrong_in_itself_is_found(self):
        for cause, output in (
            ("the refusal does not say", "ERROR: other"),
            ("credential content printed", self.REASON + "\nBEGIN PRIVATE KEY"),
            ("the refused command passed", self.REASON + "\nPASS: myproduct completed"),
        ):
            with self.subTest(cause=cause):
                self.fails(cause, self.refuse, output)

    def test_a_change_made_while_refusing_is_found(self):
        def change():
            self.state["containers"].pop("app1-web")
            return "ERROR: " + self.REASON

        self.fails("again or gone: app1-web", self.refuse, change)

        def lose_package():
            self.run_.ssh.return_value = ""
            return "ERROR: " + self.REASON

        self.state = host_state()
        self.fails("packages changed: bash", self.refuse, lose_package)

    def test_the_disk_is_free_again_before_the_state_is_read(self):
        self.refuse(disk="disk-full")
        self.assertEqual(self.actions, ["recovery-state", "disk-full", "disk-free", "recovery-state"])  # fmt: skip
        self.actions.clear()
        self.fails("the refusal does not say", self.refuse, "other", disk="disk-full")
        self.assertEqual(self.actions[-1], "disk-free")

    def test_a_secret_made_before_the_stop_is_kept_by_the_repeat(self):
        path = "state/app1/credentials/database/password"
        for value, cause in ((None, ""), (["made again", 32], "made again: " + path),
                             (["cut", 0], "is incomplete: 0")):  # fmt: skip
            self.state = host_state()
            self.refuse(kept=[path])
            if value:
                self.state["files"][path] = value
            self.answers.append((0, ""))
            with self.subTest(cause=cause):
                context = self.assertRaisesRegex(RuntimeError, cause) if value else contextlib.nullcontext()  # fmt: skip
                with context:
                    self.refusals.recovered("again", "first", mock.Mock(), [path])


class RemoteTests(unittest.TestCase):
    """remote.sh's recovery-state on local files, with podman stubbed."""

    def answer(self, podman):
        body = REMOTE.split("\nrecovery-state)\n", 1)[1].split("\n    ;;\n", 1)[0]
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            for name in ("state/app1", "incoming/app1", "bin"):
                (root / name).mkdir(parents=True)
            (root / "state/app1/password").write_text("synthetic-secret")
            (root / "state/app1/.generated-1").write_text("interrupted")
            (root / "incoming/app1/key").write_text("synthetic-secret")
            (root / "incoming/app1/other.partial").write_text("interrupted")
            (root / "bin/podman").write_text("#!/bin/sh\n" + podman)
            (root / "bin/podman").chmod(0o755)
            return subprocess.run(
                ["bash", "-c", 'set -euo pipefail\nas_product() { "$@"; }\n' + body],
                env=dict(os.environ, PATH=f"{root}/bin:{os.environ['PATH']}",
                         PRODUCT_ROOT=directory),
                capture_output=True, text=True, check=False,
            )  # fmt: skip

    def test_the_answer_holds_what_the_checks_read(self):
        result = self.answer(
            'case $1 in ps) echo "app1-web c1 2026-01-01 10:00";; volume) echo app1-data;; esac\n'
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        state = json.loads(result.stdout)
        self.assertEqual(set(state["files"]), {"state/app1/password", "incoming/app1/key"})  # fmt: skip
        self.assertEqual(state["files"]["state/app1/password"][1], 16)
        self.assertEqual(state["containers"], {"app1-web": "c1 2026-01-01 10:00"})
        self.assertEqual(state["volumes"], ["app1-data"])
        self.assertNotIn("synthetic-secret", result.stdout + result.stderr)

    def test_podman_that_cannot_answer_is_not_an_empty_host(self):
        result = self.answer("echo private >&2; exit 125\n")
        self.assertEqual(result.returncode, 1)
        self.assertIn("FAIL: podman ps exited with 125", result.stderr)
        self.assertNotIn("private", result.stderr)

    def test_the_scripts_are_valid_bash(self):
        for script in (recovery_run.next_build_script("base"), recovery_run.other_key_script("base"),
                       upgrade_run.credentials_script("base", "prod.lab.test", "src")):  # fmt: skip
            subprocess.run(["bash", "-n"], input=script, text=True, check=True)

    def test_the_other_key_is_a_private_key_of_its_own(self):
        with tempfile.TemporaryDirectory() as directory:
            key = Path(directory, "base/medium", recovery_run.WEB_KEY)
            key.parent.mkdir(parents=True)
            key.write_text("the supplier's")
            subprocess.run(["bash", "-c", recovery_run.other_key_script("base")],
                           cwd=directory, check=True)  # fmt: skip
            other = Path(directory, "base/other-key", recovery_run.WEB_KEY)
            self.assertIn("PRIVATE KEY", other.read_text())
            self.assertEqual(other.stat().st_mode & 0o777, 0o600)


class ScenarioTests(unittest.TestCase):
    def scenario(self, step=None, run=None):
        run = run or mock.Mock()
        run.id, run.product, run.meta = "recovery-1", "myproduct", {}
        run.cfg = {"PROD_HOST": "prod.lab.test", "PROD_IP": "192.0.2.77", "HTTPS_PORT": "9443"}  # fmt: skip
        run.operator_ssh = ["ssh"]
        names, refusals = [], {}

        def record(name, action):
            names.append(name)
            if step:
                step(name, action)

        run.step = record
        original = recovery_run.Refusals.refused

        def refused(self, name, row, reason, *arguments, **options):
            original(self, name, row, reason, *arguments, **options)
            refusals[name] = row, *self.open[name], options

        with mock.patch.object(recovery_run.Refusals, "refused", refused):
            recovery_run.execute(run)
        return names, refusals, run

    def test_every_refusal_has_a_row_in_the_manual_and_is_recovered(self):
        names, refusals, run = self.scenario()
        self.assertTrue(run.finished)
        self.assertEqual(len(names), len(set(names)))
        self.assertGreaterEqual(len(refusals), 15)
        for name, (row, *_) in refusals.items():
            with self.subTest(name=name):
                recovery_run.check_documented(row)

    def test_the_required_causes_are_covered(self):
        _, refusals, _ = self.scenario()
        reasons = " ".join(reason for _, _, _, reason, _ in refusals.values())
        for cause in ("Missing", "requires identity", "other content", "INTERRUPTED",
                      "still required by", "packages are still installed"):  # fmt: skip
            self.assertIn(cause, reasons)
        # A full disk: delivered credentials, an installation at two levels, an
        # upgrade as both roles.
        disks = {name: (command, options["disk"])
                 for name, (_, command, _, _, options) in refusals.items() if options.get("disk")}  # fmt: skip
        self.assertEqual(
            disks,
            {"07-manual-admin-disk-full": ("admin", "disk-full"),
             "08-manual-runtime-disk-nearly-full": ("runtime", "disk-nearly-full"),
             "09-manual-runtime-disk-full": ("runtime", "disk-full"),
             "12-manual-admin-disk-full": ("admin", "disk-full"),
             "12-manual-runtime-disk-full": ("runtime", "disk-full")},
        )  # fmt: skip

    def test_every_step_runs_with_the_manuals_own_commands(self):
        """Every step's own action; the host answers, and the output checks only record."""
        commands = []

        def run_step(run, step, values, answers=(), stop="", expect=0, component=None, fill=None):  # fmt: skip
            line = manual_run.command(step, values)
            for placeholder, value in (fill or {}).items():
                self.assertIn(placeholder, line)
                line = line.replace(placeholder, value)
            commands.append(line + (" " + component if component else ""))
            return ""

        with contextlib.ExitStack() as stack:
            stack.enter_context(mock.patch.object(manual_run, "run_step", run_step))
            stack.enter_context(mock.patch.object(recovery_run, "require"))
            for function in ("check_refused", "check_generated", "check_deleted", "check_removed"):  # fmt: skip
                stack.enter_context(mock.patch.object(recovery_run, function))
            for function in ("check_image", "check_delivered", "check_inventory", "check_installed"):  # fmt: skip
                stack.enter_context(mock.patch.object(upgrade_run, function))
            stack.enter_context(mock.patch.object(upgrade_run, "credential_files", return_value={"app1/x"}))  # fmt: skip
            stack.enter_context(mock.patch.object(
                upgrade_run, "digests", lambda output, expected: dict.fromkeys(expected, "d")))  # fmt: skip
            stack.enter_context(mock.patch.object(manual_run, "image_content", return_value={}))  # fmt: skip
            for function in ("check_medium", "check_admin_first", "check_runtime",
                             "check_credentials_only", "runtime_login"):  # fmt: skip
                stack.enter_context(mock.patch.object(manual_run, function))
            fixed = {path: ["d", 32] for name in recovery_run.GENERATED
                     for path in recovery_run.generated(name)}  # fmt: skip

            answers = {"recovery-state": json.dumps(
                {"files": fixed, "containers": {}, "volumes": []})}  # fmt: skip
            guests, lab = [], mock.Mock()
            lab.guest.side_effect = lambda role, action, **options: (
                guests.append((action, options)) or answers.get(action, "{}"))  # fmt: skip
            lab.ssh.return_value = ""
            self.scenario(lambda name, action: action(), lab)
        self.assertIn("sudo myproduct-admin --remove platform", commands)
        self.assertIn("myproduct --uninstall app1 --delete-data", commands)
        removal = [call.args[0] for call in lab.command.call_args_list]
        self.assertEqual(
            removal,
            [["ssh", "rm /var/lib/myproduct/incoming/platform/credentials/web/web.key"]] * 2,
        )  # fmt: skip
        for action, options in guests:
            self.assertRegex(REMOTE, r"(?m)^([a-z0-9|-]*\|)?" + action + r"(\|[a-z0-9|-]*)?\)")  # fmt: skip
            # Both answers hold digests of private files.
            if action in ("recovery-state", "upgrade-state"):
                self.assertEqual(options, {"log_stdout": False})

    def test_the_refused_admin_commands_have_their_medium(self):
        names, refusals, _ = self.scenario()
        mounted = ""
        admin = {n for n, (_, step, *_) in refusals.items() if step == "admin"}
        for name in names:
            if "-insert-" in name:
                self.assertFalse(mounted, name)
                mounted = name.split("-insert-")[1]
            elif "-umount-" in name:
                self.assertEqual(name.split("-umount-")[1], mounted)
                mounted = ""
            elif name in admin or "-manual-admin" in name:
                self.assertTrue(mounted, name)
            elif "-manual-runtime" in name or "uninstall" in name:
                self.assertFalse(mounted, name)
        self.assertFalse(mounted)

    def test_a_users_data_is_checked_through_the_replacement(self):
        names, _, _ = self.scenario()
        order = ["10-persistent-before", "10-markers-create", "12-manual-runtime-upgrade",
                 "12-markers", "13-manual-admin-other-content", "13-check", "13-markers",
                 "14-only-tools", "15-manual-admin-replacement", "15-replacement-runs",
                 "15-persistent", "15-markers", "16-manual-delete-data", "16-e2e"]  # fmt: skip
        self.assertEqual(sorted(order, key=names.index), order)

    def test_the_flag_stands_alone(self):
        for extra in (["--rpm-manual"], ["--status-retry"], ["--first-app", "app2"],
                      ["--strict-fapolicyd"], ["--upgrade-from", "abc1234"]):  # fmt: skip
            arguments = ["acceptance.py", "--run", "x", "--recovery", *extra, "run"]
            with (
                self.subTest(extra=extra),
                mock.patch.object(sys, "argv", arguments),
                mock.patch.object(runner, "Run") as run,
                contextlib.redirect_stderr(io.StringIO()),
                self.assertRaises(SystemExit),
            ):
                runner.main()
            run.assert_not_called()

    def test_the_flag_starts_this_scenario(self):
        run = mock.Mock(upgrade_from=None, recovery=True)
        for flag in ("help_only", "identity_only", "platform_help_only", "renamed_product",
                     "whoami", "rpm_manual", "install_probe"):  # fmt: skip
            setattr(run, flag, False)
        with mock.patch.object(recovery_run, "execute") as execute:
            runner.Run.execute(run)
        execute.assert_called_once_with(run)


if __name__ == "__main__":
    unittest.main()
