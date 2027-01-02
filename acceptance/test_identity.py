"""Independent Identity upgrade evidence and focused lab ordering without external services."""

import contextlib
import io
import json
import os
import subprocess
import sys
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
        """Same version, new builds; retirement only after all checks."""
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
        # identity-old-build retires 41; no other step retires Identity.
        self.assertNotIn("identity-retire", names)
        for action in ("identity-build-upgrade", "identity-old-build"):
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
    """identity-old-build: an older build is accepted only while it is installed."""

    def run_action(self, admin, marker="0.4.1-rc.2\n42\n", retired=True, packages=None):
        """The real action, with the administrator command and sudo stubbed.

        admin is the stub's body for each call, in order: its output and status.
        """
        remote = Path(__file__).with_name("remote.sh").read_text()
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "state/installed").mkdir(parents=True)
            (root / "state/installed/identity").write_text(marker)
            old = root / "releases/myproduct-identity-0.4.1-rc.2-41-c0c0c0c0c0c0"
            new = root / "releases/myproduct-identity-0.4.1-rc.2-42-c0c0c0c0c0c0"
            new.mkdir(parents=True)
            if not retired:
                old.mkdir(parents=True)
            if packages is None:
                packages = [new.name] + ([] if retired else [old.name])
            (root / "db").write_text("".join(name + "\n" for name in packages))
            calls = root / "calls"
            script = (
                "set -euo pipefail\n"
                + base.shell_code(remote, function="expect_refusal")
                + 'sudo() { [[ $1 == -n ]] && shift; "$@"; }\n'
                + 'as_product() { "$@"; }\n'
                + 'rpm() { [[ $1 == -q ]] && grep -Fxq "$2" "$base/db"; }\n'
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
                    product=str(new),
                    installed_marker="0.4.1-rc.2\n42",
                ),
                capture_output=True,
                text=True,
                check=False,
            )
        return result

    def test_installed_then_refused_and_never_activated(self):
        installed = (
            "echo '[OK] myproduct-identity-0.4.1-rc.2-41-c0c0c0c0c0c0 0.4.1-rc.2 build 41 "
            "is installed'"
        )
        refused = (
            "echo 'ERROR: myproduct-identity-0.4.1-rc.2-41-c0c0c0c0c0c0-0.4.1~rc.2-41.noarch.rpm "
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
        for packages, failure in (
            (["myproduct-identity-0.4.1-rc.2-42-c0c0c0c0c0c0", "myproduct-identity-0.4.1-rc.2-41-c0c0c0c0c0c0"],
             "0.4.1-rc.2-41-c0c0c0c0c0c0 is still installed"),
            ([], "build 42's release was removed"),
        ):  # fmt: skip
            with self.subTest(failure=failure):
                result = self.run_action([installed, refused], packages=packages)
                self.assertNotEqual(result.returncode, 0, result.stdout)
                self.assertIn(failure, result.stdout + result.stderr)


# InterruptedBuildTests' fakes. myproduct publishes the descriptor of build
# 42 (unless FAULT says otherwise), then works until Ctrl+C (exit 130). The
# release's deploy.sh answers status --json with what $STATUS_FILE holds.
FAKE_RUNTIME = r"""#!/bin/bash
trap 'echo "ERROR: Interrupted"; exit 130' INT
echo "[OK] runtime started"
[[ $FAULT == password ]] && cat "$PRODUCT_STATE/identity/credentials/db/password"
[[ $FAULT == finished ]] && exit 0
[[ $FAULT == never-published ]] || echo '{"build": 42, "name": "identity"}' > "$state/metadata/identity.json"
while :; do sleep 0.05; done
"""
FAKE_DEPLOY = r"""#!/bin/bash
[[ $1 == status ]] && { cat "$STATUS_FILE"; exit 1; }
"""
KEPT = "[OK] myproduct-identity-0.4.1-rc.2-41-c0c0c0c0c0c0 kept: an installation of identity is unfinished"


class InterruptedBuildTests(unittest.TestCase):
    """identity-build-upgrade: myproduct interrupted after build 42's descriptor."""

    def run_action(self, fault="", row=None, packages=None, pending=None, admin=KEPT):
        remote = Path(__file__).with_name("remote.sh").read_text()
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "state/metadata").mkdir(parents=True)
            (root / "state/identity/credentials/db").mkdir(parents=True)
            (root / "state/identity/credentials/db/password").write_text("Secret-db-1\n")
            old = root / "releases/myproduct-identity-0.4.1-rc.2-41-c0c0c0c0c0c0"
            new = root / "releases/myproduct-identity-0.4.1-rc.2-42-c0c0c0c0c0c0"
            for release in (old, new):
                release.mkdir(parents=True)
            (new / "deploy.sh").write_text(FAKE_DEPLOY)
            runtime = root / "bin/myproduct"
            runtime.parent.mkdir()
            runtime.write_text(FAKE_RUNTIME)
            runtime.chmod(0o755)
            status = {
                "version": "0.4.1-rc.2",
                "build": 41,
                "recorded_version": "0.4.1-rc.2",
                "recorded_build": 42,
                "complete": False,
                "name": "identity",
            }
            status.update(row or {})
            (root / "status.json").write_text(
                json.dumps(
                    {
                        "components": [status],
                        "pending": pending
                        or {"operation": "install", "component": "identity"},
                    }
                )
            )
            (root / "db").write_text(
                "".join(n + "\n" for n in (packages or [old.name, new.name]))
            )
            calls = root / "calls"
            script = (
                "set -euo pipefail\n"
                + "runtime_env=()\nenvironment_option=()\n"
                + 'sudo() { [[ $1 == -n ]] && shift; "$@"; }\n'
                + 'as_product() { "$@"; }\n'
                + 'rpm() { [[ $1 == -q ]] && grep -Fxq "$2" "$base/db"; }\n'
                + 'retire_release() { echo retire_release >> "$calls"; echo "$ADMIN"; }\n'
                + "".join(
                    f'{name}() {{ echo {name} >> "$calls"; }}\n'
                    for name in (
                        "prepare_release",
                        "runtime_completed",
                        "status_release",
                        "healthy",
                        "expected_image",
                    )
                )
                + base.shell_code(remote, action="identity-build-upgrade")
            )
            result = subprocess.run(
                ["bash", "-c", script],
                env=dict(
                    os.environ,
                    PATH=str(runtime.parent) + os.pathsep + os.environ["PATH"],
                    calls=str(calls),
                    base=str(root),
                    state=str(root / "state"),
                    PRODUCT_STATE=str(root / "state"),
                    STATUS_FILE=str(root / "status.json"),
                    FAULT=fault,
                    ADMIN=admin,
                    product_name="myproduct",
                    bundle="identity",
                    version="0.4.1-rc.2",
                    requested_version="0.4.1-rc.2",
                    build="42",
                    old_build="41",
                    old_release=str(old),
                    product=str(new),
                    installed_marker="0.4.1-rc.2\n42",
                ),
                capture_output=True,
                text=True,
                check=False,
                timeout=200,
            )
            steps = calls.read_text().split() if calls.exists() else []
        return result, steps

    def test_myproduct_is_interrupted_and_both_releases_are_kept(self):
        result, steps = self.run_action()
        self.assertIn("ERROR: Interrupted", result.stdout)
        self.assertIn(
            "PASS: myproduct interrupted after build 42's descriptor", result.stdout
        )
        self.assertIn("PASS: build 41 completed, build 42 recorded", result.stdout)
        # The marker check after the resume fails here (no real install); the
        # order up to it is what this test covers.
        self.assertEqual(
            steps[:3], ["prepare_release", "retire_release", "runtime_completed"]
        )

    def test_a_missed_split_state_fails(self):
        cases: list[tuple[dict, str]] = [
            ({"fault": "finished"}, "not published before the run ended"),
            ({"row": {"build": 42, "complete": True}}, "not completed 41 with 42"),
            ({"pending": {"operation": "uninstall", "component": "identity"}},
             "no pending Identity install"),
            ({"admin": "WARNING: older releases kept (...): status failed"},
             "build 41 was not kept for the unfinished install"),
            ({"packages": ["myproduct-identity-0.4.1-rc.2-42-c0c0c0c0c0c0"]},
             "myproduct-identity-0.4.1-rc.2-41-c0c0c0c0c0c0 was removed"),
        ]  # fmt: skip
        for options, failure in cases:
            with self.subTest(failure=failure):
                result, steps = self.run_action(**options)
                self.assertNotEqual(result.returncode, 0)
                self.assertIn(failure, result.stdout + result.stderr)
                self.assertNotIn("runtime_completed", steps)

    def test_a_password_in_the_output_is_withheld(self):
        result, steps = self.run_action(fault="password")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("contains a database password (content withheld)", result.stderr)
        self.assertNotIn("Secret-db-1", result.stdout + result.stderr)
        self.assertEqual(steps, ["prepare_release"])


class IdentityRangeTests(unittest.TestCase):
    """The bundle step's check of app1's recorded Identity range."""

    def check(self, requirement, version="0.4.16-rc.2"):
        code = base.shell_code(
            Path(__file__).with_name("remote.sh").read_text(), heredoc="IDENTITY_RANGE"
        )
        descriptor = json.dumps({"requires": {"identity": requirement}})
        return subprocess.run(
            [sys.executable, "-", descriptor, version],
            input=code,
            capture_output=True,
            text=True,
            check=False,
        )

    def test_only_the_range_of_the_given_version_passes(self):
        exact = self.check({"min": "0.4.16-rc.2", "before": "0.5.0"})
        self.assertEqual(exact.returncode, 0, exact.stderr)
        self.assertEqual(
            self.check({"min": "1.4.0-rc.2", "before": "2.0.0"}, "1.4.0-rc.2").returncode,
            0,
        )
        # The checkout version's range also accepts the version: not enough.
        for requirement in (
            {"min": "0.4.15", "before": "0.5.0"},
            {"min": "0.4.16-rc.2", "before": "1.0.0"},
        ):
            with self.subTest(requirement=requirement):
                result = self.check(requirement)
                self.assertNotEqual(result.returncode, 0)
                self.assertIn("FAIL: app1's recorded Identity range", result.stderr)
