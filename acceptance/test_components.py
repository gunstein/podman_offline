"""Test component acceptance ordering and strict public observations without lab access."""

import ast
import contextlib
import io
import json
import os
import shutil
import subprocess
import tempfile
import types
import unittest
from pathlib import Path
from unittest import mock

import test_acceptance as base

REMOTE = Path(__file__).with_name("remote.sh").read_text()


def guest_code(tag):
    """Load only declarations from a named repository heredoc, without its CLI entry point."""
    tree = ast.parse(base.shell_code(REMOTE, heredoc=tag))
    tree.body = [
        node
        for node in tree.body
        if isinstance(node, (ast.Import, ast.ImportFrom, ast.Assign, ast.FunctionDef))
    ]
    namespace: dict = {"__name__": "fixture"}
    exec(compile(tree, tag, "exec"), namespace)  # noqa: S102 - repository code under test
    return namespace


class ComponentHarnessTests(unittest.TestCase):
    """Verify both install orders, scoped transfers and stop rules with guest calls stubbed."""

    def setUp(self):
        """Create a private controller run with every external operation stubbed."""
        self.stack = contextlib.ExitStack()
        self.addCleanup(self.stack.close)
        root = Path(self.stack.enter_context(tempfile.TemporaryDirectory()))
        self.stack.enter_context(mock.patch.object(base.runner, "RUNS", root))
        self.stack.enter_context(contextlib.redirect_stdout(io.StringIO()))
        self.harness = base.runner.Run("components", "unused")
        self.harness.meta["version"] = "0.3.0"
        self.harness.meta["platform_version"] = "0.3.0"
        self.harness.meta["bundles_built"] = {"identity": "0.4.0"}
        for name in (
            "readiness",
            "reset",
            "source",
            "transfer",
            "record_bundles",
            "registry_transfer",
            "credentials",
            "reboot",
            "persistent_state",
        ):
            setattr(self.harness, name, mock.Mock())
        self.harness.guest = mock.Mock()

    def test_both_install_orders_finish_with_scoped_upgrade_and_uninstall(self):
        """Require help-alone first, both apps then help, and survivor checks after removal."""
        for first, second in (("app1", "app2"), ("app2", "app1")):
            with self.subTest(first=first):
                self.harness.first_app = first
                self.harness.guest.reset_mock()
                self.harness.step = mock.Mock(side_effect=lambda name, action: action())
                self.harness.execute()
                calls = self.harness.guest.call_args_list
                installs = [
                    call.kwargs["bundle"] for call in calls if call.args[1] == "install"
                ]
                self.assertEqual(
                    installs, ["platform", "identity", first, second, "help"]
                )
                actions = [call.args[1] for call in calls]
                self.assertLess(actions.index("help-alone"), actions.index("install"))
                self.assertLess(
                    actions.index("shared-login"), actions.index("markers-create")
                )
                self.assertLess(
                    actions.index("siblings-before"), actions.index("upgrade")
                )
                self.assertLess(
                    actions.index("upgrade"), actions.index("siblings-after")
                )
                self.assertLess(
                    actions.index("uninstall"), actions.index("survivor-e2e")
                )
                self.assertIn("survivor-markers", actions)
                self.assertTrue(self.harness.finished)

    def test_three_bundle_transfers_are_scoped_and_upgrade_is_app1_only(self):
        """Transfer all fresh bundles and only the app1 release for its upgrade."""
        self.harness.transfer_bundles()
        self.assertEqual(
            self.harness.transfer.call_args_list,
            [
                mock.call(bundle=name)
                for name in ("platform", "identity", "app1", "app2", "help")
            ],
        )
        self.harness.transfer.reset_mock()
        self.harness.step = mock.Mock(side_effect=lambda name, action: action())
        self.harness.upgrade()
        self.harness.transfer.assert_called_once_with("0.3.1")

    def run_upgrade_build(self, missing=False):
        """Run the real upgrade action against a fixture RPM and Git/build stubs.

        The fixture RPM is a tar of its release tree; rpm2cpio and cpio
        stand in to read it.
        """
        with tempfile.TemporaryDirectory() as directory:
            source = Path(directory)
            (source / "components/app1").mkdir(parents=True)
            # A comment and the version line, as the demo's.
            app1 = source / "components/app1/component.yaml"
            app1.write_text("# app1\nversion: '0.2.0'\n")
            # bundle.build stands in: app1's RPM (a tar of its tree) and its
            # record from the isolated checkout (ROOT) into the source's dist/.
            (source / "bundle.py").write_text(
                "import tarfile\n"
                "from pathlib import Path\n"
                "ROOT = STAGE = DIST = None\n"
                "def build(selected, build):\n"
                "    assert (list(selected), build) == (['app1'], '1')\n"
                "    # Published into the source's own dist/, never copied there.\n"
                "    assert DIST == Path.cwd().resolve() / 'dist', DIST\n"
                "    sql = ROOT / 'components/app1/files/sql/010-reference.sql'\n"
                "    assert 'release-v2' in sql.read_text()\n"
                "    text = (ROOT / 'components/app1/component.yaml').read_text()\n"
                "    assert text.startswith('# app1\\nversion: '), text\n"
                '    version = text.split("\'")[1]\n'
                "    release = 'myproduct-app1-' + version + '-1'\n"
                "    (STAGE / release / 'images').mkdir(parents=True)\n"
                "    (STAGE / release / 'images/images.txt').write_text(\n"
                "        'localhost/upgrade-fixture:1\\n')\n"
                "    rpm = DIST / 'rpm' / (release + '-' + version + '-1.noarch.rpm')\n"
                "    rpm.parent.mkdir(parents=True, exist_ok=True)\n"
                + (
                    "    return []\n"
                    if missing
                    else "    with tarfile.open(str(rpm), 'w') as tar:\n"
                    "        tar.add(str(STAGE / release), release)\n"
                    "    rpm.with_name(rpm.name + '.bundle.sha256').write_text('record')\n"
                    "    return [rpm]\n"
                )
            )
            (source / "components/app1/files/sql").mkdir(parents=True)
            sql = source / "components/app1/files/sql/010-reference.sql"
            sql.write_text("SELECT 'release-v1';\n")
            (source / "acceptance").mkdir()
            shutil.copy2(
                Path(__file__).with_name("seed_upgrade.py"),
                source / "acceptance/seed_upgrade.py",
            )
            subprocess.run(["git", "init", "-q", str(source)], check=True)
            subprocess.run(["git", "-C", str(source), "add", "."], check=True)
            subprocess.run(
                [
                    "git",
                    "-C",
                    str(source),
                    "-c",
                    "user.name=Fixture",
                    "-c",
                    "user.email=fixture@invalid",
                    "commit",
                    "-qm",
                    "fixture",
                ],
                check=True,
            )
            revision = (
                subprocess.check_output(["git", "-C", str(source), "rev-parse", "HEAD"])
                .decode()
                .strip()
            )
            code = (
                base.shell_code(REMOTE, function="release_rpm_file")
                + base.shell_code(REMOTE, function="release_file")
                + base.shell_code(REMOTE, action="upgrade-bundle")
            )
            result = subprocess.run(
                ["bash", "-se"],
                input="set -euo pipefail\nproduct_name=myproduct\n"
                'rpm2cpio() { cat "$1"; }\n'
                'cpio() { local path=${*: -1}; tar -xOf - "${path#./var/lib/myproduct/releases/}"; }\n'
                "src="
                + str(source)
                + "\nrequested_version=0.2.1\n"
                + "revision="
                + revision
                + "\n"
                + code,
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(app1.read_text(), "# app1\nversion: '0.2.0'\n")
            self.assertEqual(sql.read_text(), "SELECT 'release-v1';\n")
            self.assertEqual(
                subprocess.check_output(
                    [
                        "git",
                        "-C",
                        str(source),
                        "status",
                        "--porcelain",
                        "--untracked-files=no",
                    ]
                ),
                b"",
            )
            # bundle.build published the RPM and its record into the source's dist/rpm/.
            if not missing:
                self.assertEqual(
                    sorted(p.name for p in (source / "dist/rpm").iterdir()),
                    [
                        "myproduct-app1-0.2.1-1-0.2.1-1.noarch.rpm",
                        "myproduct-app1-0.2.1-1-0.2.1-1.noarch.rpm.bundle.sha256",
                    ],
                )
            return result

    def test_upgrade_build_reads_the_images_from_app1s_rpm(self):
        result = self.run_upgrade_build()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("localhost/upgrade-fixture:1", result.stdout)

    def test_upgrade_build_without_its_rpm_stops_before_image_list(self):
        result = self.run_upgrade_build(missing=True)
        self.assertNotEqual(result.returncode, 0)
        self.assertNotIn("localhost/upgrade-fixture:1", result.stdout)

    def test_sibling_change_stops_before_later_e2e(self):
        """Reject a changed sibling observation before reporting upgrade checks as passed."""

        def guest(role, action, *args, **kwargs):
            """Fail only the observation after the upgrade."""
            if action == "siblings-after":
                raise RuntimeError("Changed sibling")

        self.harness.guest.side_effect = guest
        with self.assertRaisesRegex(RuntimeError, "10-siblings-after"):
            self.harness.upgrade()
        self.assertNotIn(
            mock.call("DEV", "prod-e2e"), self.harness.guest.call_args_list
        )
        self.assertFalse(self.harness.finished)

    def test_help_upgrade_transfers_only_help_and_retires_after_all_checks(self):
        """A genuine content/image upgrade cannot retire old trust before HTTPS/e2e checks."""
        self.harness.step = mock.Mock(side_effect=lambda name, action: action())
        self.harness.upgrade_help()
        self.harness.transfer.assert_called_once_with("0.3.2", bundle="help")
        calls = self.harness.guest.call_args_list
        # One release from the build to the check of the page that is served.
        for role, action in (
            ("DEV", "help-upgrade-bundle"),
            ("PROD", "help-upgrade"),
            ("PROD", "help-content"),
        ):
            self.assertIn(mock.call(role, action, "0.3.2", bundle="help"), calls)
        self.assertEqual(self.harness.meta["help_upgrade_version"], "0.3.2")
        actions = [call.args[1] for call in calls]
        self.assertLess(
            actions.index("help-siblings-before"), actions.index("help-upgrade")
        )
        self.assertLess(actions.index("help-upgrade"), actions.index("help-content"))
        self.assertLess(
            actions.index("help-siblings-after"), actions.index("help-retire")
        )
        self.assertLess(actions.index("prod-e2e"), actions.index("help-retire"))
        self.assertLess(actions.index("markers-check"), actions.index("help-retire"))
        self.assertEqual(actions[-1], "help-siblings-after")
        self.harness.persistent_state.assert_called_once_with("after")
        build = base.shell_code(REMOTE, action="help-upgrade-bundle")
        # The ordinary component-only build.
        self.assertIn(
            "bundle.build([kind], build=build, versions={kind: version})", build
        )
        self.assertIn('"localhost/demo-help:" + version', build)
        self.assertIn('"<p>help-release-" + version', build)

    def test_platform_upgrade_checks_siblings_e2e_and_downgrade_before_retirement(self):
        """New platform changes deliberately while siblings remain; old platform refuses before writes."""
        self.harness.meta["upgrade_version"] = "0.2.1"
        self.harness.step = mock.Mock(side_effect=lambda name, action: action())
        self.harness.upgrade_platform()
        self.harness.transfer.assert_called_once_with("0.3.1", bundle="platform")
        actions = [call.args[1] for call in self.harness.guest.call_args_list]
        self.assertLess(
            actions.index("platform-siblings-before"), actions.index("platform-upgrade")
        )
        self.assertLess(
            actions.index("platform-upgrade"), actions.index("platform-after")
        )
        self.assertLess(
            actions.index("platform-siblings-after"), actions.index("prod-e2e")
        )
        self.assertLess(
            actions.index("platform-downgrade"), actions.index("platform-retire")
        )
        self.assertEqual(actions.count("prod-e2e"), 2)
        self.assertEqual(actions[-1], "platform-siblings-after")
        call = next(
            call
            for call in self.harness.guest.call_args_list
            if call.args[1] == "platform-downgrade"
        )
        self.assertEqual(call.kwargs["old_version"], "0.3.0")

    def test_help_upgrade_failure_preserves_old_release_and_trust(self):
        """Any content, sibling or e2e failure stops before old help trust is removed."""
        for failure in (
            "help-content",
            "help-siblings-after",
            "prod-e2e",
            "markers-check",
        ):
            with self.subTest(failure=failure):
                self.harness.guest.reset_mock()

                def guest(role, action, *args, failure=failure, **kwargs):
                    if action == failure:
                        raise RuntimeError("verification failed")

                self.harness.guest.side_effect = guest
                self.harness.step = mock.Mock(side_effect=lambda name, action: action())
                with self.assertRaisesRegex(RuntimeError, "verification failed"):
                    self.harness.upgrade_help()
                self.assertNotIn(
                    "help-retire",
                    [call.args[1] for call in self.harness.guest.call_args_list],
                )

    def test_help_only_run_installs_app1_then_help_without_second_app(self):
        """Keep a focused target scenario alongside both full installation orders."""
        self.harness.help_only = True
        self.harness.step = mock.Mock(side_effect=lambda name, action: action())
        self.harness.execute()
        calls = self.harness.guest.call_args_list
        self.assertEqual(
            [call.kwargs["bundle"] for call in calls if call.args[1] == "install"],
            ["platform", "identity", "app1", "help"],
        )
        actions = [call.args[1] for call in calls]
        self.assertIn("app1-e2e", actions)
        self.assertIn("app1-markers-check", actions)
        self.assertIn("help-upgrade", actions)
        self.assertNotIn("upgrade", actions)
        self.assertEqual(
            self.harness.transfer.call_args_list,
            [
                mock.call(bundle="platform"),
                mock.call(bundle="identity"),
                mock.call(bundle="app1"),
                mock.call(bundle="help"),
                mock.call("0.3.2", bundle="help"),
            ],
        )
        self.assertTrue(self.harness.finished)

    def test_guest_parameter_carries_bundle_without_changing_other_arguments(self):
        """Include the validated bundle selection in stdin arguments for fixed remote steps."""
        self.harness.cfg = {
            "LAB_CIDR": "192.0.2.0/24",
            "PROD_IP": "192.0.2.2",
            "PROD_HOST": "proxy",
            "HTTPS_PORT": "8443",
        }
        self.harness.ssh = mock.Mock()
        self.harness.guest = types.MethodType(base.runner.Run.guest, self.harness)
        self.harness.guest("PROD", "install", bundle="app2")
        header = self.harness.ssh.call_args.args[1].splitlines()[0]
        # The product name under test follows the bundle; then the build
        # numbers: none given for the release, old build 1.
        self.assertTrue(header.endswith(" app2 myproduct '' 1"), header)


class ComponentObservationTests(unittest.TestCase):
    """Verify strict dependencies, inventory unions, persistence and untouched sibling proofs."""

    def test_inventory_combines_installed_component_manifests(self):
        """Require all containers across separate installed YAML files to be healthy."""
        code = guest_code("HEALTHY")
        code["check_images"] = lambda paths: None
        code["check_configmap_inline"] = lambda paths: None
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            units = root / "config/containers/systemd"
            units.mkdir(parents=True)
            for name in ("platform", "identity", "app1", "app2", "help"):
                (units / ("myproduct-" + name + ".yaml")).write_text(
                    "kind: Pod\nmetadata: {name: "
                    + name
                    + "-pod}\nspec:\n  containers: [{name: app}]\n"
                )
            names = {
                name + "-pod-app"
                for name in ("platform", "identity", "app1", "app2", "help")
            }
            rows = [
                {
                    "Name": name,
                    "IsInfra": False,
                    "IsService": False,
                    "State": {"Status": "running", "Health": {"Status": "healthy"}},
                }
                for name in names
            ]

            def podman(arguments):
                """Return a complete safe inventory while keeping inspect private."""
                return json.dumps(rows) if "inspect" in arguments else "id\n"

            code["podman"] = podman
            with (
                mock.patch.dict(
                    os.environ, {"PRODUCT_STATE": str(root), "PRODUCT_ROOT": str(root)}
                ),
                contextlib.redirect_stdout(io.StringIO()) as output,
            ):
                code["main"]()
            self.assertIn("all 5 app containers", output.getvalue())
            rows.pop()
            with (
                mock.patch.dict(
                    os.environ, {"PRODUCT_STATE": str(root), "PRODUCT_ROOT": str(root)}
                ),
                self.assertRaisesRegex(RuntimeError, "Missing"),
            ):
                code["main"]()

    def test_duplicate_names_across_components_fail_before_inventory_command(self):
        """Reject duplicate installed names before asking Podman for container state."""
        code = guest_code("HEALTHY")
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            units = root / "config/containers/systemd"
            units.mkdir(parents=True)
            for name in ("platform", "app1"):
                (units / ("myproduct-" + name + ".yaml")).write_text(
                    "kind: Pod\nmetadata: {name: duplicate}\nspec:\n  containers: [{name: app}]\n"
                )
            code["podman"] = mock.Mock()
            with (
                mock.patch.dict(
                    os.environ, {"PRODUCT_STATE": str(root), "PRODUCT_ROOT": str(root)}
                ),
                self.assertRaisesRegex(RuntimeError, "across components"),
            ):
                code["main"]()
            code["podman"].assert_not_called()

    def test_help_alone_requires_exact_failure_without_state_writes(self):
        """Accept only the documented dependency refusal and an unchanged component home."""
        code = guest_code("HELP_ALONE")
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            result = subprocess.CompletedProcess(
                [],
                1,
                "",
                "ERROR: Install the separate platform bundle before installing help\n",
            )
            with (
                mock.patch.dict(
                    os.environ, {"PRODUCT_STATE": str(root), "PRODUCT_ROOT": str(root)}
                ),
                mock.patch.object(code["sys"], "argv", ["guest", "deploy.sh"]),
                mock.patch.object(subprocess, "run", return_value=result) as process,
                contextlib.redirect_stdout(io.StringIO()),
                contextlib.redirect_stderr(io.StringIO()),
            ):
                code["main"]()
                self.assertEqual(
                    process.call_args.args[0], ["bash", "deploy.sh", "install"]
                )
                (root / "app1").mkdir()
                with self.assertRaisesRegex(SystemExit, "changed"):
                    code["main"]()
                (root / "app1").rmdir()
                result.returncode = 0
                with self.assertRaisesRegex(SystemExit, "did not refuse"):
                    code["main"]()

    def test_sibling_observation_compares_every_public_field_and_trust(self):
        """Reject any PID, start, restart, version or trust change without printing trust hashes."""
        code = guest_code("SIBLINGS")
        before = {
            "containers": {
                "app2-todo-backend": {
                    "Pid": 1234,
                    "StartedAt": "before",
                    "RestartCount": 0,
                }
            },
            "versions": {"app2": "0.2.0"},
            "trust": ["public script trust hash withheld"],
        }
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "siblings.json"
            code["observe"] = lambda: before
            with (
                mock.patch.object(
                    code["sys"], "argv", ["guest", "siblings-before", str(path)]
                ),
                contextlib.redirect_stdout(io.StringIO()) as output,
            ):
                code["main"]()
            self.assertEqual(path.stat().st_mode & 0o777, 0o600)
            self.assertNotIn(before["trust"][0], output.getvalue())
            changes = [
                {
                    "containers": {
                        "app2-todo-backend": {
                            "Pid": 4321,
                            "StartedAt": "before",
                            "RestartCount": 0,
                        }
                    }
                },
                {"versions": {"app2": "other"}},
                {"trust": []},
            ]
            for change in changes:
                code["observe"] = lambda change=change: dict(before, **change)
                with (
                    mock.patch.object(
                        code["sys"], "argv", ["guest", "siblings-after", str(path)]
                    ),
                    self.assertRaisesRegex(SystemExit, "changed"),
                ):
                    code["main"]()
            code["observe"] = lambda: before
            with (
                mock.patch.object(
                    code["sys"], "argv", ["guest", "siblings-after", str(path)]
                ),
                contextlib.redirect_stdout(io.StringIO()),
            ):
                code["main"]()

    def test_platform_lifecycle_requires_restart_and_preserves_state_on_downgrade(self):
        """Reject unchanged platform identity and any mutation during an older-platform refusal."""
        code = guest_code("PLATFORM_LIFECYCLE")
        before = {
            "containers": {
                "platform-proxy-nginx": {
                    "Pid": 1234,
                    "StartedAt": "before",
                    "RestartCount": 0,
                }
            },
            "files": {"platform/config.yaml": "private-hash"},
            "version": "0.2.0",
        }
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            snapshot = root / "platform.json"
            snapshot.write_text(json.dumps(before))
            (root / "VERSION").write_text("0.2.1\n")  # The bundle's version copy.
            current: dict = dict(before, version="0.2.1")
            code["observe"] = lambda: current
            with (
                mock.patch.object(
                    code["sys"],
                    "argv",
                    ["guest", "platform-after", str(snapshot), str(root), str(root)],
                ),
                self.assertRaisesRegex(
                    SystemExit, "expected explicit platform restart"
                ),
            ):
                code["main"]()
            current["containers"] = {
                "platform-proxy-nginx": {
                    "Pid": 9999,
                    "StartedAt": "after",
                    "RestartCount": 0,
                }
            }
            with (
                mock.patch.object(
                    code["sys"],
                    "argv",
                    ["guest", "platform-after", str(snapshot), str(root), str(root)],
                ),
                contextlib.redirect_stdout(io.StringIO()) as output,
            ):
                code["main"]()
            self.assertNotIn("private-hash", output.getvalue())
            result = subprocess.CompletedProcess(
                [], 1, "", "ERROR: Platform downgrade refused"
            )
            with (
                mock.patch.object(
                    code["sys"],
                    "argv",
                    [
                        "guest",
                        "platform-downgrade",
                        str(snapshot),
                        str(root),
                        str(root),
                    ],
                ),
                mock.patch.object(subprocess, "run", return_value=result),
                contextlib.redirect_stdout(io.StringIO()),
            ):
                code["main"]()
                code["observe"] = mock.Mock(
                    side_effect=[current, dict(current, files={})]
                )
                with self.assertRaisesRegex(SystemExit, "changed persistent"):
                    code["main"]()
                code["observe"] = lambda: current
                result.stdout = "+ podman load images.tar"
                with self.assertRaisesRegex(SystemExit, "before image operations"):
                    code["main"]()

    def test_sibling_observation_requires_trust_for_the_installed_package(self):
        code = guest_code("SIBLINGS")
        with tempfile.TemporaryDirectory() as directory:
            # A path with a space: the dump and trust parsers keep it whole.
            home = Path(directory) / "lab root"
            # The installation root: state/, config/ and protected releases/.
            code["HOME"] = home / "state"
            contents = {
                "state/installed/platform": "0.4.3\n1\n",
                "state/platform/config.yaml": "retained",
                "config/containers/systemd/myproduct-platform.yaml": "retained",
                "config/containers/systemd/myproduct-platform.kube": "retained",
            }
            for name, value in contents.items():
                path = home / name
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text(value)
            package = home / "releases/myproduct-platform-0.4.3-1/deployment"
            files = [
                package / "__main__.py",
                package / "common.py",
                package / "nested/render.py",
            ]
            for path in files:
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text("fixture")
            # The delivered RPM's inventory is the expectation;
            # its deployment/ files must be trusted through rpmdb.
            deliveries = home / "deliveries"
            rpm = (
                deliveries
                / "rpm-platform-0.4.3-1/myproduct-platform-0.4.3-1-0.4.3-1.noarch.rpm"
            )
            rpm.parent.mkdir(parents=True)
            rpm.write_bytes(b"rpm")
            dump = [str(path) + " 123 1700000000 " + "a" * 64 + " 0100644 root root 0 0 0 X"
                    for path in files] + [
                str(package) + " 4096 1700000000 " + "0" * 64 + " 040755 root root 0 0 0 X",
                str(package.parent / "bundle.yaml") + " 9 1700000000 " + "b" * 64
                + " 0100644 root root 0 0 0 X",
            ]  # fmt: skip
            rows = ["rpmdb " + str(path) + " 123 " + "a" * 64 for path in files]
            trust = list(rows)

            def command(arguments):
                if arguments == ["fapolicyd-cli", "--dump-db"]:
                    return "\n".join(trust)
                if arguments == ["rpm", "-qp", "--dump", str(rpm)]:
                    return "\n".join(dump)
                if "network" in arguments:
                    return '[{"id":"network-id"}]'
                return json.dumps(
                    [
                        {
                            "Name": "platform-proxy-nginx",
                            "RestartCount": 0,
                            "State": {
                                "Status": "running",
                                "Health": {"Status": "healthy"},
                                "Pid": 1234,
                                "StartedAt": "before",
                            },
                        }
                    ]
                )

            code["command"] = command
            with (
                mock.patch.object(
                    code["sys"],
                    "argv",
                    ["guest", "identity-siblings-before", "unused", "identity"],
                ),
                mock.patch.dict(
                    os.environ,
                    {"PRODUCT_ROOT": str(home), "DELIVERIES": str(deliveries)},
                ),
            ):
                self.assertEqual(code["observe"]()["trust"], sorted(rows))
                # An older installed release of the same component is trusted too.
                older = rows + [rows[0].replace("0.4.3-1", "0.4.2-1")]
                trust = older
                self.assertEqual(code["observe"]()["trust"], sorted(older))
                first = rows[0]
                for broken in (
                    rows[:-1],
                    [first.replace("rpmdb ", "file ")] + rows[1:],
                    [first.replace(" 123 ", " 999 ")] + rows[1:],
                    [first.replace("a" * 64, "0" * 64)] + rows[1:],
                ):
                    with self.subTest(broken=broken[0][:30]):
                        trust = broken
                        with self.assertRaisesRegex(
                            SystemExit, "release package is not trusted"
                        ):
                            code["observe"]()

    def test_help_siblings_compare_platform_identity_state_network_and_other_trust(
        self,
    ):
        """Unchanged route permits no arbitrary platform restart or mutation of protected fields."""
        code = guest_code("SIBLINGS")
        before = {
            "containers": {
                "platform-proxy-nginx": {
                    "Pid": 1234,
                    "StartedAt": "before",
                    "RestartCount": 0,
                }
            },
            "versions": {"platform": "0.2.0", "app1": "0.2.0"},
            "trust": ["app1 trust"],
            "state": {"app1/config.yaml": "private-hash"},
            "network": "network-id",
        }
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "help.json"
            code["observe"] = lambda: before
            with (
                mock.patch.object(
                    code["sys"],
                    "argv",
                    ["guest", "help-siblings-before", str(path), "help"],
                ),
                contextlib.redirect_stdout(io.StringIO()),
            ):
                code["main"]()
            for key, value in (
                (
                    "containers",
                    {
                        "platform-proxy-nginx": {
                            "Pid": 9999,
                            "StartedAt": "after",
                            "RestartCount": 0,
                        }
                    },
                ),
                ("state", {}),
                ("versions", {"platform": "0.2.1"}),
                ("network", "other"),
                ("trust", []),
            ):
                with self.subTest(key=key):
                    code["observe"] = lambda key=key, value=value: dict(
                        before, **{key: value}
                    )
                    with (
                        mock.patch.object(
                            code["sys"],
                            "argv",
                            ["guest", "help-siblings-after", str(path), "help"],
                        ),
                        self.assertRaisesRegex(SystemExit, "changed"),
                    ):
                        code["main"]()
            code["observe"] = lambda: before
            with (
                mock.patch.object(
                    code["sys"],
                    "argv",
                    ["guest", "help-siblings-after", str(path), "help"],
                ),
                contextlib.redirect_stdout(io.StringIO()) as output,
            ):
                code["main"]()
            self.assertNotIn("private-hash", output.getvalue())
            self.assertNotIn("app1 trust", output.getvalue())

    def test_uninstall_checks_retained_data_and_inactive_route_before_e2e(self):
        """Keep survivor health and retired route/data/network checks in the removal step."""
        block = base.shell_code(REMOTE, action="uninstall")
        for text in (
            "./deploy.sh uninstall",
            "volume exists app1-data",
            'network exists "$product_name"',
            'test "$http" = 404',
            "healthy",
        ):
            self.assertIn(text, block)
        self.assertNotIn("--delete-data", block)
        self.assertNotIn("volume rm", block)

    def test_shared_login_failure_withholds_callback_details(self):
        """Report cross-app failures without an exception's callback URL or credentials."""
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "acceptance").mkdir()
            (root / "dev").mkdir()
            (root / "acceptance/shared_login.py").write_text(
                Path(__file__).with_name("shared_login.py").read_text()
            )
            (root / "dev/smoke-test.py").write_text(
                'def login(user):\n    raise RuntimeError("https://proxy/app1/auth/callback?code=secret-code&state=secret-state")\n'
            )
            result = subprocess.run(
                ["python3", str(root / "acceptance/shared_login.py")],
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(result.returncode, 1)
            for value in ("secret-code", "secret-state", "callback?"):
                self.assertNotIn(value, result.stdout + result.stderr)


class DatabaseHarnessTests(unittest.TestCase):
    """Verify installed authentication checks with private stdin and bounded evidence."""

    def test_installed_checks_use_environment_and_both_sibling_directions(self):
        namespace = guest_code("DATABASE_AUTH")
        namespace["logs_safe"] = mock.Mock()
        with tempfile.TemporaryDirectory() as directory:
            home = Path(directory)
            secret = "sensitive;double\"' $ equals= end "
            for component in ("app1", "app2"):
                (home / "installed").mkdir(exist_ok=True)
                (home / "installed" / component).write_text("0.2.1\n")
                password = home / component / "credentials/database/password"
                password.parent.mkdir(parents=True)
                password.write_text(secret + "\n")
            positive = subprocess.CompletedProcess(
                [],
                0,
                "PASS: correct secret connects; sibling password authentication rejected\n",
                "",
            )
            identity = subprocess.CompletedProcess(
                [],
                0,
                "Database connection verified via ConnectionStrings__Default\n",
                "",
            )
            output = io.StringIO()
            with (
                mock.patch.dict(
                    os.environ, {"PRODUCT_STATE": str(home), "PRODUCT_ROOT": str(home)}
                ),
                mock.patch.object(
                    subprocess, "run", side_effect=[identity, positive, positive]
                ) as process,
                contextlib.redirect_stdout(output),
            ):
                namespace["main"]()
            self.assertEqual(process.call_count, 3)
            self.assertIn("--database-check", process.call_args_list[0].args[0])
            self.assertEqual(
                [call.args[0][3] for call in process.call_args_list[1:]],
                ["app1-todo-backend", "app2-todo-backend"],
            )
            for call in process.call_args_list[1:]:
                self.assertEqual(
                    json.loads(call.kwargs["input"])["sibling_password"], secret
                )
                self.assertNotIn(secret, " ".join(call.args[0]))
            self.assertNotIn(secret, output.getvalue())
            self.assertEqual(output.getvalue().count("authentication rejected"), 2)
            self.assertIn("if not authentication_failed(error)", namespace["CHECK"])
            self.assertLess(
                namespace["CHECK"].index("values = parameters()"),
                namespace["CHECK"].index('values["password"] ='),
            )

    def test_identity_failure_withholds_subprocess_output(self):
        namespace = guest_code("DATABASE_AUTH")
        namespace["logs_safe"] = mock.Mock()
        failure = subprocess.CompletedProcess(
            [], 2, "private-connection-string", "private-password"
        )
        with (
            mock.patch.object(subprocess, "run", return_value=failure),
            self.assertRaisesRegex(RuntimeError, "Identity runtime") as caught,
        ):
            namespace["main"]()
        self.assertNotIn("private-", str(caught.exception))

    def test_container_log_credentials_fail_without_echoing_content(self):
        namespace = guest_code("DATABASE_AUTH")
        with tempfile.TemporaryDirectory() as directory:
            home = Path(directory)
            (home / "installed").mkdir()
            (home / "installed/identity").write_text("0.4.0\n")
            password = home / "identity/credentials/identity-db/password"
            password.parent.mkdir(parents=True)
            password.write_text("private-password\n")
            exposed = subprocess.CompletedProcess([], 0, "private-password", "")
            with (
                mock.patch.object(subprocess, "run", return_value=exposed),
                self.assertRaisesRegex(RuntimeError, "content withheld") as failure,
            ):
                namespace["logs_safe"](home)
            self.assertNotIn("private-password", str(failure.exception))
            clean = subprocess.CompletedProcess([], 0, "Database started", "")
            with (
                mock.patch.object(subprocess, "run", return_value=clean) as process,
                contextlib.redirect_stdout(io.StringIO()),
            ):
                namespace["logs_safe"](home)
            self.assertEqual(
                [call.args[0] for call in process.call_args_list],
                [
                    ["podman", "logs", "identity-server-app"],
                    ["podman", "logs", "identity-postgres-db"],
                ],
            )

    def test_journal_is_read_as_root_by_uid_without_echoing_content(self):
        namespace = guest_code("DATABASE_JOURNAL")
        with tempfile.TemporaryDirectory() as directory:
            home = Path(directory)
            (home / "installed").mkdir()
            (home / "installed/identity").write_text("0.4.0\n")
            password = home / "identity/credentials/identity-db/password"
            password.parent.mkdir(parents=True)
            password.write_text("private-password\n")
            for name in ("signing/pfx-password", "audit/key"):
                path = home / "identity/credentials" / name
                path.parent.mkdir()
                path.write_text("private-" + path.name)
            self.assertEqual(
                namespace["credentials"](home),
                ["private-password", "private-pfx-password", "private-key"],
            )
        values = mock.Mock(return_value=["private-password"])
        namespace["credentials"] = values
        cases = (
            (
                subprocess.CompletedProcess([], 1, "", "insufficient"),
                "could not be read",
            ),
            (subprocess.CompletedProcess([], 0, "  \n", ""), "no records"),
            (
                subprocess.CompletedProcess([], 0, "x private-password", ""),
                "content withheld",
            ),
        )
        for result, message in cases:
            with (
                self.subTest(message=message),
                mock.patch.object(subprocess, "run", return_value=result),
                mock.patch.dict(os.environ, {"PRODUCT_NAME": "myproduct"}),
                self.assertRaisesRegex(RuntimeError, message) as failure,
            ):
                namespace["main"]("995", "1792418529")
            self.assertNotIn("private-password", str(failure.exception))
        clean = subprocess.CompletedProcess([], 0, "started\nhealthy\n", "")
        output = io.StringIO()
        with (
            mock.patch.object(subprocess, "run", return_value=clean) as process,
            mock.patch.dict(os.environ, {"PRODUCT_NAME": "myproduct"}),
            contextlib.redirect_stdout(output),
        ):
            namespace["main"]("995", "1792418529")
        self.assertEqual(
            process.call_args.args[0],
            [
                "journalctl",
                "_UID=995",
                "--since",
                "@1792418529",
                "--no-pager",
                "--output=cat",
            ],
        )
        self.assertIn("2 records", output.getvalue())
        script = REMOTE
        start = script.index("    # The service user cannot read the system journal")
        self.assertTrue(
            script[start:]
            .splitlines()[1]
            .lstrip()
            .startswith('sudo -n "${as_root_env[@]}"')
        )


if __name__ == "__main__":
    unittest.main()
