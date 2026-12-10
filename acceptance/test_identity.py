"""Independent Identity upgrade evidence and focused lab ordering without external services."""

import contextlib
import io
import os
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import test_acceptance as base
import test_components as components


class IdentityHarnessTests(unittest.TestCase):
    def setUp(self):
        self.stack = contextlib.ExitStack()
        self.addCleanup(self.stack.close)
        root = Path(self.stack.enter_context(tempfile.TemporaryDirectory()))
        self.stack.enter_context(mock.patch.object(base.runner, "RUNS", root))
        self.stack.enter_context(contextlib.redirect_stdout(io.StringIO()))
        self.harness = base.runner.Run("identity", "unused")
        self.harness.meta.update(
            version="0.4.0",
            platform_version="0.4.0",
            bundles_built={"identity": "0.4.0"},
        )
        self.harness.step = mock.Mock(side_effect=lambda name, action: action())
        for name in (
            "readiness",
            "reset",
            "source",
            "transfer",
            "record_bundles",
            "credentials",
            "registry_transfer",
            "reboot",
            "persistent_state",
            "guest",
        ):
            setattr(self.harness, name, mock.Mock())

    def test_identity_builds_41_and_42_of_one_version_then_retire_41(self):
        """Backlog 88: same version, new builds; retirement only after all checks."""
        self.harness.upgrade_identity()
        self.assertEqual(
            self.harness.transfer.call_args_list,
            [
                mock.call("0.4.0", bundle="identity", build=41),
                mock.call("0.4.0", bundle="identity", build=42),
            ],
        )
        calls = self.harness.guest.call_args_list
        names = [call.args[1] for call in calls]
        builds = [c for c in calls if c.args[1] == "identity-upgrade-bundle"]
        self.assertEqual(
            [(c.args[2], c.kwargs["bundle"], c.kwargs["build"]) for c in builds],
            [("0.4.0", "identity", 41), ("0.4.0", "identity", 42)],
        )
        # Build 41 with deploy.sh, build 42 through <product>-admin and <product>.
        installs = [
            (c.args[1], c.kwargs["build"])
            for c in calls
            if c.args[1] in ("identity-upgrade", "identity-build-upgrade")
        ]
        self.assertEqual(
            installs, [("identity-upgrade", 41), ("identity-build-upgrade", 42)]
        )
        self.assertLess(names.index("identity-before"), names.index("identity-upgrade"))
        self.assertLess(
            names.index("identity-build-upgrade"), names.index("identity-other-content")
        )
        after = [c.kwargs["build"] for c in calls if c.args[1] == "identity-after"]
        self.assertEqual(after, [41, 42])
        for check in (
            "identity-after",
            "identity-siblings-after",
            "identity-other-content",
            "prod-e2e",
            "markers-check",
            "database-auth",
        ):
            self.assertLess(names.index(check), names.index("identity-old-build"))
        self.assertLess(
            names.index("identity-old-build"), names.index("identity-retire")
        )
        for action in ("identity-old-build", "identity-retire"):
            (call,) = [c for c in calls if c.args[1] == action]
            self.assertEqual(
                (call.args[2], call.kwargs["old_version"], call.kwargs["build"]),
                ("0.4.0", "0.4.0", 42),
            )
            self.assertEqual(call.kwargs["old_build"], 41)
        self.assertEqual(names[-1], "identity-siblings-after")
        # The upgrade changes no persistent config: nothing is allowed to differ.
        self.harness.persistent_state.assert_called_once_with("after")

    def test_identity_failure_stops_without_retiring_old_trust(self):
        for failure in (
            "identity-after",
            "identity-other-content",
            "prod-e2e",
            "markers-check",
            "database-auth",
        ):
            with self.subTest(action=failure):
                self.harness.guest.reset_mock()

                def guest(role, action, *args, failure=failure, **kwargs):
                    if action == failure:
                        raise RuntimeError("fixture failure")

                self.harness.guest.side_effect = guest
                with self.assertRaisesRegex(RuntimeError, "fixture failure"):
                    self.harness.upgrade_identity()
                actions = [call.args[1] for call in self.harness.guest.call_args_list]
                self.assertNotIn("identity-old-build", actions)
                self.assertNotIn("identity-retire", actions)

    def test_focused_identity_run_keeps_both_apps_and_skips_crash_matrix(self):
        self.harness.identity_only = True
        self.harness.execute()
        calls = self.harness.guest.call_args_list
        self.assertEqual(
            [call.kwargs["bundle"] for call in calls if call.args[1] == "install"],
            ["platform", "identity", "app1", "app2", "help"],
        )
        actions = [call.args[1] for call in calls]
        self.assertIn("shared-login", actions)
        self.assertIn("identity-upgrade", actions)
        self.assertIn("identity-build-upgrade", actions)
        self.assertNotIn("crash", actions)
        self.assertNotIn("hang", actions)
        self.harness.reboot.assert_not_called()
        self.assertTrue(self.harness.finished)

    def test_platform_help_run_does_not_install_identity_or_read_its_credentials(self):
        self.harness.platform_help_only = True
        self.harness.execute()
        calls = self.harness.guest.call_args_list
        self.assertEqual(
            [call.kwargs["bundle"] for call in calls if call.args[1] == "install"],
            ["platform", "help"],
        )
        self.assertIn("help-without-identity", [call.args[1] for call in calls])
        self.harness.credentials.assert_not_called()
        self.harness.persistent_state.assert_not_called()
        self.assertTrue(self.harness.finished)


class IdentityEvidenceTests(unittest.TestCase):
    def test_runtime_image_content_and_credentials_are_required_beyond_version_marker(
        self,
    ):
        code = components.guest_code("IDENTITY_STATE")
        old = {
            "files": {"config.yaml": "private-config-hash"},
            "volumes": {
                "identity-data": "retained-data",
                "identity-protection": "retained-protection",
            },
            "image": "old-id",
            "image_name": "localhost/demo-identity:0.2.1",
        }
        new = dict(old, image="new-id", image_name="localhost/demo-identity:0.4.1")
        with (
            tempfile.TemporaryDirectory() as directory,
            contextlib.redirect_stdout(io.StringIO()) as output,
        ):
            root = Path(directory)
            (root / "installed").mkdir()
            (root / "installed/identity").write_text("0.4.1\n42\n")
            code["observe"] = lambda: old
            with (
                mock.patch.dict(
                    os.environ, {"PRODUCT_STATE": str(root), "PRODUCT_ROOT": str(root)}
                ),
                mock.patch.object(
                    code["sys"], "argv", ["guest", "identity-before", ""]
                ),
            ):
                code["main"]()
            code["observe"] = lambda: new
            code["command"] = mock.Mock(
                side_effect=lambda args: (
                    "new-id\n"
                    if args[1:3] == ["image", "inspect"]
                    else 'HTTP/1.0 200 OK\r\n\r\n{"status":"ok","release":"0.4.1 build 42"}'
                )
            )
            with (
                mock.patch.dict(
                    os.environ, {"PRODUCT_STATE": str(root), "PRODUCT_ROOT": str(root)}
                ),
                mock.patch.object(
                    code["sys"], "argv", ["guest", "identity-after", "0.4.1", "42"]
                ),
            ):
                code["main"]()
                for bad in (
                    dict(new, image="old-id"),
                    dict(new, files={}),
                    dict(new, volumes={}),
                    dict(new, image_name="localhost/demo-identity:0.2.1"),
                ):
                    code["observe"] = lambda bad=bad: bad
                    with self.assertRaises(RuntimeError):
                        code["main"]()
                code["observe"] = lambda: new
                # Another build of the same version is not the delivered one.
                for served in ('{"release":"old"}', '{"release":"0.4.1 build 41"}'):
                    code["command"] = lambda args, served=served: (
                        "new-id\n" if args[1:3] == ["image", "inspect"] else served
                    )
                    with self.assertRaisesRegex(RuntimeError, "not observable"):
                        code["main"]()
                (root / "installed/identity").write_text("0.4.1\n41\n")
                with self.assertRaisesRegex(RuntimeError, "marker missing"):
                    code["main"]()
            self.assertEqual(
                (root / "identity-lifecycle.json").stat().st_mode & 0o777, 0o600
            )
            self.assertNotIn("private-config-hash", output.getvalue())


class OldBuildTests(unittest.TestCase):
    """identity-old-build: decision 6 of backlog 88 on the lab host."""

    def run_action(self, admin, marker="0.4.1-rc.2\n42\n", retired=True):
        """The real action, with the administrator command and sudo stubbed.

        admin is the stub's body for each call, in order: its output and status.
        """
        remote = Path(__file__).with_name("remote.sh").read_text()
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "state/installed").mkdir(parents=True)
            (root / "state/installed/identity").write_text(marker)
            old = root / "releases/myproduct-identity-0.4.1-rc.2-41"
            if not retired:
                old.mkdir(parents=True)
            calls = root / "calls"
            script = (
                "set -euo pipefail\n"
                + base.shell_code(remote, function="expect_refusal")
                + 'sudo() { [[ $1 == -n ]] && shift; "$@"; }\n'
                + 'as_product() { "$@"; }\n'
                + 'myproduct-admin() { echo x >> "$calls"; case $(wc -l < "$calls") in\n'
                + "".join(f"  {i}) {body};;\n" for i, body in enumerate(admin, 1))
                + "esac; }\n"
                + base.shell_code(remote, action="identity-old-build")
            )
            result = subprocess.run(
                ["bash", "-c", script],
                env=dict(
                    os.environ,
                    calls=str(calls),
                    base=str(root),
                    state=str(root / "state"),
                    product_name="myproduct",
                    bundle="identity",
                    version="0.4.1-rc.2",
                    build="42",
                    old_version="0.4.1-rc.2",
                    old_build="41",
                    old_release=str(old),
                    installed_marker="0.4.1-rc.2\n42",
                ),
                capture_output=True,
                text=True,
                check=False,
            )
        return result

    def test_installed_then_refused_and_never_activated(self):
        installed = (
            "echo '[OK] myproduct-identity-0.4.1-rc.2-41 0.4.1-rc.2 build 41 "
            "is installed'"
        )
        refused = (
            "echo 'ERROR: myproduct-identity-0.4.1-rc.2-41-0.4.1~rc.2-41.noarch.rpm "
            "is older than the installed identity 0.4.1-rc.2 build 42; deliver "
            "0.4.1-rc.2 build 42 or newer' >&2; return 1"
        )
        result = self.run_action([installed, refused])
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn("PASS: build 41 installed-then-refused", result.stdout)
        build_42 = "0.4.1-rc.2\n42\n"
        for admin, marker, retired, failure in (
            (["echo '[OK] installed'", refused], build_42, True, "not reported as installed"),
            ([installed, refused], build_42, False, "was not retired"),
            ([installed, "return 0"], build_42, True, "succeeded"),
            ([installed, "echo other >&2; return 1"], build_42, True, "not refused as older"),
            ([installed, refused], "0.4.1-rc.2\n41\n", True, ""),
        ):  # fmt: skip
            with self.subTest(failure=failure or "activated"):
                result = self.run_action(admin, marker, retired)
                self.assertNotEqual(result.returncode, 0, result.stdout)
                self.assertIn(failure, result.stdout + result.stderr)
