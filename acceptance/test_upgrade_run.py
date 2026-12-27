"""Local checks of the --upgrade-from scenario, without lab hosts."""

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

import manual_run
import upgrade_run
from test_acceptance import runner

REMOTE = Path(__file__).with_name("remote.sh").read_text()
COMPONENTS = upgrade_run.COMPONENTS
STEP = "<!-- operator: {} -->\n```sh\n{}\n```\n"
OLD_MANUAL = "".join(
    STEP.format(step, "earlier " + step)
    for step in (*upgrade_run.MANUAL_STEPS, "since-removed")
)


def git(folder, *arguments):
    """Run Git in a fixture repository, without the caller's configuration."""
    identity = ["-c", "user.name=t", "-c", "user.email=t@example.invalid"]
    return subprocess.run(
        ["git", "-C", str(folder), *identity, *arguments],
        env=dict(os.environ, GIT_CONFIG_GLOBAL="/dev/null", GIT_CONFIG_NOSYSTEM="1"),
        check=True,
        capture_output=True,
        text=True,
    ).stdout


class BaselineTests(unittest.TestCase):
    """The earlier delivery is accepted or refused before a VM is changed."""

    def write(self, root, tools, version, manual=OLD_MANUAL, identity="0.4.1"):
        files = {"tools/VERSION": tools + "\n", "docs/PRODUCTION-INSTALL.md": manual}
        for component in COMPONENTS:
            files[f"components/{component}/component.yaml"] = (
                f"version: '{version if component in ('app1', 'help') else identity}'\n"
            )
        for name, text in files.items():
            (root / name).parent.mkdir(parents=True, exist_ok=True)
            (root / name).write_text(text)
        git(root, "add", "-A")
        git(root, "commit", "-q", "-m", "delivery")
        return git(root, "rev-parse", "HEAD").strip()

    def baseline(self, root, revision):
        run = mock.Mock()
        run.command = lambda arguments: git(root, *arguments[3:])
        with (
            mock.patch.object(upgrade_run, "ROOT", root),
            mock.patch.object(manual_run, "ROOT", root),
        ):
            return upgrade_run.baseline(run, revision)

    def test_the_earlier_revision_gives_its_own_versions_and_manual(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            git(root, "init", "-q")
            old = self.write(root, "0.3.9", "0.4.13")
            self.write(root, "0.3.10", "0.4.14", manual="today's manual")
            found = self.baseline(root, old[:7])
        self.assertEqual(found["revision"], old)
        self.assertEqual(found["tools"], "0.3.9")
        self.assertEqual(
            found["versions"],
            {
                "platform": "0.4.1",
                "identity": "0.4.1",
                "app1": "0.4.13",
                "help": "0.4.13",
            },
        )
        self.assertEqual(found["manual"]["admin"], "earlier admin")

    def test_a_baseline_that_is_no_upgrade_is_refused(self):
        for tools, version, manual, cause in (
            ("0.3.10", "0.4.13", OLD_MANUAL, "not older than 0.3.10"),
            ("0.3.11", "0.4.13", OLD_MANUAL, "not older than 0.3.10"),
            ("0.3.9", "0.4.15", OLD_MANUAL, "is newer than 0.4.14"),
            ("0.3.9", "0.4.13", "no steps", "has no step admin"),
        ):
            with (
                self.subTest(cause=cause, tools=tools),
                tempfile.TemporaryDirectory() as directory,
            ):
                root = Path(directory)
                git(root, "init", "-q")
                old = self.write(root, tools, version, manual)
                self.write(root, "0.3.10", "0.4.14", manual + "today")
                with self.assertRaisesRegex(RuntimeError, re.escape(cause)):
                    self.baseline(root, old)

    def test_another_identity_is_refused_as_app1_goes_first(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            git(root, "init", "-q")
            old = self.write(root, "0.3.9", "0.4.13", identity="0.4.0")
            self.write(root, "0.3.10", "0.4.14")
            with self.assertRaisesRegex(RuntimeError, "platform is 0.4.0 in"):
                self.baseline(root, old)

    def test_a_name_or_an_unrelated_commit_is_refused(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            git(root, "init", "-q")
            git(root, "checkout", "-q", "-b", "other")
            other = self.write(root, "0.3.9", "0.4.13")
            git(root, "checkout", "-q", "--orphan", "today")
            self.write(root, "0.3.10", "0.4.14")
            with self.assertRaisesRegex(RuntimeError, "a commit ID, not a name"):
                self.baseline(root, "other")
            with self.assertRaises(subprocess.CalledProcessError):
                self.baseline(root, other)

    def test_versions_are_ordered_by_number_and_final_after_prerelease(self):
        ordered = ["0.3.9", "0.3.10-rc.2", "0.3.10-rc.10", "0.3.10", "1.0.0"]
        self.assertEqual(
            sorted([*ordered[2:], *ordered[:2]], key=upgrade_run.number), ordered
        )


class DeliveryTests(unittest.TestCase):
    def test_the_build_must_deliver_exactly_what_the_scenario_expects(self):
        expected = upgrade_run.rpm_names("oak", "0.3.9", {"app1": "1.2.0-rc.1"}, "2")
        self.assertEqual(expected, {
            "oak-app1-1.2.0-rc.1-2-1.2.0~rc.1-2.noarch.rpm",
            "oak-tools-0.3.9-1.noarch.rpm",
        })  # fmt: skip
        output = "building\n" + "".join(f"RPM {'a' * 64}  {n}\n" for n in expected)
        self.assertEqual(set(upgrade_run.digests(output, expected)), expected)
        for wrong in (
            output.replace("tools-0.3.9", "tools-0.3.8"),
            output + f"RPM {'a' * 64}  oak-help-1.0.0-2-1.0.0-2.noarch.rpm\n",
            "building\n",
        ):
            with self.assertRaisesRegex(RuntimeError, "the build delivered"):
                upgrade_run.digests(wrong, expected)

    def test_an_image_holds_the_rpms_and_credentials_only(self):
        good = {"a.rpm": "f", "identity": "d", "identity/credentials": "d",
                "identity/credentials/users/alice-password": "f"}  # fmt: skip
        upgrade_run.check_image(good, {"a.rpm"})
        for change in (
            {"b.rpm": "f"},
            {"PKI": "d"},
            {"identity/config.yaml": "f"},
            {"a.rpm": "d"},
        ):
            with self.subTest(change=change), self.assertRaises(RuntimeError):
                upgrade_run.check_image({**good, **change}, {"a.rpm"})

    def test_the_scripts_are_valid_bash(self):
        for script in (
            upgrade_run.earlier_source_script("base", "a" * 40),
            upgrade_run.credentials_script("base", "prod.lab.test"),
            upgrade_run.delivery_script("base", "src", "2"),
            upgrade_run.INVENTORY,
        ):
            checked = subprocess.run(
                ["bash", "-n"],
                input=script,
                text=True,
                capture_output=True,
                check=False,
            )
            self.assertEqual(checked.returncode, 0, checked.stderr)


class InventoryTests(unittest.TestCase):
    BEFORE = "bash 5.1-1\nmyproductive 1-1\n"
    NOW = (
        "bash 5.1-1\nmyproduct-app1-0.4.13-1 0.4.13-1\n"
        "myproduct-app1-0.5.0-rc.1-2 0.5.0~rc.1-2\nmyproduct-tools 0.3.35-1\n"
        "myproductive 1-1\n"
    )

    def check(self, output):
        upgrade_run.check_inventory(
            output, self.BEFORE, "myproduct", "0.3.35",
            [("app1", "0.4.13", "1"), ("app1", "0.5.0-rc.1", "2")],
        )  # fmt: skip

    def test_every_package_on_the_host_is_accounted_for(self):
        self.check(self.NOW)
        for output, cause in (
            (self.NOW.replace("0.3.35", "0.3.34"), "the product's packages are"),
            (self.NOW.replace("myproduct-app1-0.4.13-1 0.4.13-1\n", ""), "the product's"),
            (self.NOW + "myproduct-help-1.0.0-1 1.0.0-1\n", "the product's packages are"),
            (self.NOW.replace("bash 5.1-1\n", ""), "other packages changed"),
            (self.NOW.replace("bash 5.1-1", "bash 5.2-1"), "other packages changed"),
            (self.NOW + "surprise 1-1\n", "other packages changed"),
        ):  # fmt: skip
            with self.subTest(cause=cause), self.assertRaisesRegex(RuntimeError, cause):
                self.check(output)


class FingerprintTests(unittest.TestCase):
    """The PROD comparisons, on a recorded fingerprint with one change each."""

    ROOT = "/var/lib/myproduct/"
    BEFORE = f"""\
a1  {ROOT}config/containers/systemd/myproduct-app1.yaml
a2  {ROOT}config/containers/systemd/myproduct-platform.yaml
a3  {ROOT}state/app1/config.yaml
a4  {ROOT}state/identity/credentials/users/alice-password
a5  {ROOT}state/installed/app1
a6  {ROOT}state/installed/platform
a7  {ROOT}state/routes/app1.conf
0123456789ab-infra t1
0123456789ab-service t1
app1-postgres-db t1
app1-todo-backend t1
platform-proxy-nginx t0
"""
    UPGRADED = (
        BEFORE.replace("a1 ", "b1 ").replace("a5 ", "b5 ").replace("a7 ", "b7 ")
        .replace("0123456789ab", "ba9876543210").replace("db t1", "db t2")
        .replace("backend t1", "backend t2")
    )  # fmt: skip

    def run_action(self, action, now):
        body = REMOTE[REMOTE.index("\n" + action + ")\n") + len(action) + 3 :]
        body = body[: body.index("\n    ;;\n")]
        with tempfile.TemporaryDirectory() as directory:
            Path(directory, "upgrade-fingerprint").write_text(self.BEFORE)
            Path(directory, "now").write_text(now)
            return subprocess.run(
                ["bash", "-c", "set -euo pipefail\n"
                 'environment_fingerprint() { cat "$base/now"; }\n' + body],
                env=dict(os.environ, base=directory, bundle="app1"),
                capture_output=True, text=True, check=False,
            )  # fmt: skip

    def expect(self, action, cases):
        for now, cause in cases:
            with self.subTest(cause=cause, now=now[-60:]):
                result = self.run_action(action, now)
                self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
                self.assertIn("FAIL: " + cause, result.stdout)

    def test_the_tools_alone_change_nothing(self):
        self.assertEqual(
            self.run_action("upgrade-unchanged", self.BEFORE).returncode, 0
        )
        self.expect("upgrade-unchanged", [
            (self.BEFORE.replace("nginx t0", "nginx t9"), "the state changed"),
            (self.BEFORE.replace("a3 ", "b3 "), "the state changed"),
            (self.BEFORE + "a9  /var/lib/myproduct/state/new\n", "the state changed"),
        ])  # fmt: skip

    def test_one_component_changes_alone_and_does_restart(self):
        result = self.run_action("upgrade-siblings", self.UPGRADED)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.expect("upgrade-siblings", [
            (self.UPGRADED.replace("nginx t0", "nginx t9"), "another component than app1"),
            (self.UPGRADED.replace("a4 ", "b4 "), "another component than app1"),
            (self.UPGRADED.replace("a6 ", "b6 "), "another component than app1"),
            (self.UPGRADED.replace("a2 ", "b2 "), "another component than app1"),
            (self.BEFORE, "a container of app1 was not started again"),
            (self.UPGRADED.replace("db t2", "db t1"), "a container of app1 was not"),
        ])  # fmt: skip

    def test_a_record_without_the_database_is_refused(self):
        result = self.run_action("upgrade-record", "platform-proxy-nginx t0\n")
        self.assertEqual(result.returncode, 1)
        self.assertIn("no running app1 database", result.stdout)


class ScenarioTests(unittest.TestCase):
    def scenario(self):
        run = mock.Mock()
        run.id, run.product, run.meta = "upgrade-1", "myproduct", {}
        run.cfg = {"PROD_HOST": "prod.lab.test", "PROD_IP": "192.0.2.77", "HTTPS_PORT": "9443"}  # fmt: skip
        names, actions = [], {}

        def step(name, action):
            names.append(name)
            actions[name] = action

        run.step = step
        earlier = {
            "revision": "a" * 40,
            "tools": "0.0.1",
            "versions": dict.fromkeys(COMPONENTS, "0.0.1"),
            "manual": upgrade_run.manual_steps(OLD_MANUAL),
        }
        upgrade_run.execute(run, earlier)
        return names, actions, run

    def test_every_remote_action_exists_and_no_step_name_repeats(self):
        names, actions, run = self.scenario()
        self.assertEqual(len(names), len(set(names)))
        self.assertTrue(run.finished)
        for name in names:
            with contextlib.suppress(Exception):
                actions[name]()
        used = {call.args[1] for call in run.guest.call_args_list}
        self.assertLessEqual(
            {"upgrade-lab-ca", "upgrade-record", "upgrade-unchanged",
             "upgrade-siblings", "check", "app1-e2e", "app1-markers-check"}, used)  # fmt: skip
        for action in used:
            self.assertRegex(
                REMOTE, r"(?m)^([a-z0-9|-]*\|)?" + action + r"(\|[a-z0-9|-]*)?\)"
            )

    def test_the_earlier_delivery_follows_the_earlier_manual(self):
        names, actions, _ = self.scenario()
        blocks = {}
        with mock.patch.object(manual_run, "run_step") as step:
            for name in names:
                if "-manual-" in name or name.split("-", 1)[1] in (
                    "earlier-tools", "earlier-admin", "earlier-umount", "earlier-runtime",
                ):  # fmt: skip
                    step.reset_mock()
                    with contextlib.suppress(Exception):
                        actions[name]()
                    blocks[name] = step.call_args.kwargs["block"]
        for name, block in blocks.items():
            if "-manual-" in name:
                self.assertIsNone(block, name)
            else:
                self.assertEqual(block, "earlier " + name.split("-")[2])

    def test_data_is_checked_after_each_step_and_after_the_reboot(self):
        names, _, _ = self.scenario()
        position = names.index
        self.assertLess(
            position("07-markers-create"), position("08-manual-admin-tools")
        )
        self.assertLess(
            position("07-persistent-before"), position("08-manual-admin-tools")
        )
        for phase in ("08", "09", "10", "11"):
            for check in ("check", "database-auth", "persistent", "e2e", "markers"):
                self.assertIn(f"{phase}-{check}", names)
        # The tools alone: compared after the runtime command also ran, before the
        # next component is delivered.
        self.assertLess(position("08-manual-runtime"), position("08-unchanged"))
        self.assertLess(position("08-unchanged"), position("09-manual-admin-app1"))
        self.assertLess(position("11-reboot"), position("11-check"))
        # Both can use the same image tags on DEV.
        self.assertLess(position("04-earlier-delivery"), position("04-delivery"))

    def test_the_flag_stands_alone(self):
        for extra in (["--rpm-manual"], ["--status-retry"], ["--strict-fapolicyd"]):
            arguments = [
                "acceptance.py",
                "--run",
                "x",
                "--upgrade-from",
                "abc1234",
                *extra,
            ]
            with (
                self.subTest(extra=extra),
                mock.patch.object(sys, "argv", [*arguments, "run"]),
                mock.patch.object(runner, "Run") as run,
                contextlib.redirect_stderr(io.StringIO()),
                self.assertRaises(SystemExit),
            ):
                runner.main()
            run.assert_not_called()


if __name__ == "__main__":
    unittest.main()
