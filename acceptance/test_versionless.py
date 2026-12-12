"""Backlog 90: the normal scenario's dev run from a copy without component VERSION files.

versionless-generate and versionless-refusal run here on a real copy of this
checkout, with the product's own deploy.sh; the startup and the smoke tests
run against stand-in commands that record where they ran. These are harness
tests, not lab results.
"""

import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from test_acceptance import shell_code

ROOT = Path(__file__).resolve().parent.parent
REMOTE = Path(__file__).with_name("remote.sh").read_text()
# remote.sh's own choice of the tree the shared dev steps run in.
DEV_TREE_MATCH = re.search(
    r'^versionless="\$base/versionless"\n.*?; fi\n', REMOTE, re.MULTILINE | re.DOTALL
)
assert DEV_TREE_MATCH, "remote.sh no longer defines $versionless and $dev_tree"
DEV_TREE = DEV_TREE_MATCH.group(0)
HELP = "components/help/manifests/70-help.yaml"
IDENTITY = "components/identity/manifests/50-identity.yaml"
VALIDATED = "[OK] validated platform, identity, app1, app2, app3, help; nothing written"
PODS = (
    "platform-proxy\nidentity-postgres\nidentity-server\napp1-postgres\napp1-todo\n"
    "app2-postgres\napp2-todo\napp3-whoami\nhelp-web\n"
)
REFUSAL = (
    "ERROR: {manifest}: container 'web' of component help uses "
    "@@COMPONENT_VERSION@@, but components/help/VERSION is missing; give it one "
    "version such as 1.2.3 or 1.2.3-rc.1, or use an explicit image tag"
)


def run_step(action, work, env=None, path=None):
    """Run one remote.sh action with $base = work, as the harness would."""
    script = (
        "set -euo pipefail\n"
        f"action={action}\nbase={work}\nsrc=$base/src\n"
        + DEV_TREE
        + shell_code(REMOTE, action=action)
    )
    return subprocess.run(
        ["bash", "-c", script],
        stdin=subprocess.DEVNULL,
        capture_output=True,
        text=True,
        check=False,
        timeout=120,
        env=dict(
            os.environ,
            PATH=os.pathsep.join([*(path or []), os.environ["PATH"]]),
            **(env or {}),
        ),
    )


def executable(path, text):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("#!/usr/bin/env bash\n" + text)
    path.chmod(0o755)


@unittest.skipUnless(shutil.which("git"), "Git is required")
class VersionlessCopyTests(unittest.TestCase):
    """versionless-generate on a committed copy of this checkout."""

    def setUp(self):
        self.work = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.src = self.work / "src"
        listing = subprocess.run(
            ["git", "-C", str(ROOT), "ls-files", "-z"],
            stdout=subprocess.PIPE,
            check=True,
        ).stdout.decode()
        for relative in filter(None, listing.split("\0")):
            if (ROOT / relative).is_file():
                (self.src / relative).parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(str(ROOT / relative), str(self.src / relative))
        self.commit()
        # The plain dev run's local state, which git archive does not carry.
        shutil.copy2(
            str(self.src / "config/dev.yaml.example"), str(self.src / "config/dev.yaml")
        )
        (self.src / "build/dev/app1/credentials").mkdir(parents=True)
        (self.src / "build/dev/app1/credentials/password").write_text("kept\n")
        self.copy = self.work / "versionless"
        self.versions = {
            name: (self.src / "components" / name / "VERSION").read_text().strip()
            for name in ("help", "identity")
        }

    def commit(self):
        identity = {
            "GIT_AUTHOR_NAME": "test",
            "GIT_AUTHOR_EMAIL": "test@example.invalid",
            "GIT_COMMITTER_NAME": "test",
            "GIT_COMMITTER_EMAIL": "test@example.invalid",
        }
        for args in (["init", "-q"], ["add", "-A"], ["commit", "-q", "-m", "src"]):
            subprocess.run(
                ["git", "-C", str(self.src), *args],
                check=True,
                env=dict(os.environ, **identity),
            )

    def generate(self):
        result = run_step("versionless-generate", self.work)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        return result

    def test_the_copy_has_no_git_sources_or_versions_and_keeps_dev_state(self):
        self.generate()
        self.assertFalse((self.copy / ".git").exists())
        self.assertFalse((self.copy / "apps").exists())
        self.assertEqual(list((self.copy / "components").glob("*/VERSION")), [])
        self.assertEqual(
            (self.work / "versionless-images").read_text(),
            f"{self.versions['help']} {self.versions['identity']}\n",
        )
        self.assertEqual(
            (self.copy / "build/dev/app1/credentials/password").read_text(), "kept\n"
        )
        self.assertTrue((self.copy / "config/dev.yaml").is_file())
        # The source checkout is unchanged.
        status = subprocess.run(
            ["git", "-C", str(self.src), "status", "--porcelain"],
            stdout=subprocess.PIPE,
            text=True,
            check=True,
        ).stdout
        self.assertEqual(status, "")

    def test_the_product_resolves_both_image_forms_in_the_copy(self):
        self.generate()
        manifest = (self.copy / IDENTITY).read_text()
        self.assertIn("image: localhost/demo-identity:@@IDENTITY_TAG@@\n", manifest)
        self.assertIn(
            f"image: localhost/demo-help:{self.versions['help']}\n",
            (self.copy / HELP).read_text(),
        )
        # The product's own image resolution, in the copy, without VERSION.
        images = subprocess.run(
            [
                sys.executable,
                "-B",
                "-c",
                "import bundle; print('\\n'.join(bundle.manifest_images()))",
            ],
            cwd=str(self.copy),
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(images.returncode, 0, images.stderr)
        listed = images.stdout.split()
        self.assertIn(f"localhost/demo-help:{self.versions['help']}", listed)
        self.assertIn(f"localhost/demo-identity:{self.versions['identity']}", listed)

    def test_an_existing_copy_is_never_reused(self):
        self.copy.mkdir()
        result = run_step("versionless-generate", self.work)
        self.assertNotEqual(result.returncode, 0, result.stdout)

    def test_another_component_version_user_fails_the_generation(self):
        manifest = self.src / "components/app3/manifests/60-whoami.yaml"
        text = manifest.read_text()
        manifest.write_text(
            text.replace(
                "demo-whoami-backend:0.1.1", "demo-whoami-backend:@@COMPONENT_VERSION@@"
            )
        )
        self.assertNotEqual(manifest.read_text(), text)
        subprocess.run(
            ["git", "-C", str(self.src), "commit", "-q", "-am", "uses it"],
            check=True,
            env=dict(
                os.environ,
                GIT_AUTHOR_NAME="test",
                GIT_AUTHOR_EMAIL="test@example.invalid",
                GIT_COMMITTER_NAME="test",
                GIT_COMMITTER_EMAIL="test@example.invalid",
            ),
        )
        result = run_step("versionless-generate", self.work)
        self.assertNotEqual(result.returncode, 0, result.stdout)
        self.assertIn("FAIL: a manifest of the copy still uses", result.stdout)

    def test_the_product_refuses_component_version_without_version(self):
        """versionless-refusal with the real deploy.sh validate and prepare."""
        self.generate()
        install = self.copy / "build/install.yaml"
        install.write_text("earlier dev up\n")
        before = (self.copy / HELP).read_text()
        stubs = self.work / "bin"
        executable(stubs / "podman", "exit 125\n")
        result = run_step("versionless-refusal", self.work, path=[str(stubs)])
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn("PASS: validate and prepare refused", result.stdout)
        self.assertEqual(install.read_text(), "earlier dev up\n")
        self.assertEqual((self.copy / HELP).read_text(), before)


class VersionlessStartupTests(unittest.TestCase):
    """versionless-dev-up against stand-ins that record where they ran."""

    def setUp(self):
        self.work = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.copy = self.work / "versionless"
        (self.work / "versionless-images").write_text("0.4.13 0.4.15\n")
        (self.copy / "components/help").mkdir(parents=True)
        record = 'echo "$PWD $(basename "$0") $*" >> "$W/calls"\n'
        executable(self.copy / "dev/pull-images.sh", record)
        executable(
            self.copy / "dev/demo-credentials.sh",
            record + "[[ $FAULT != git ]] || git rev-parse HEAD || true\n",
        )
        executable(
            self.copy / "deploy.sh",
            record
            + f'[[ $1 != validate || $FAULT == validate ]] || echo "{VALIDATED}"\n',
        )
        executable(self.copy / "dev/dev.sh", record + "[[ $FAULT != up ]] || exit 1\n")
        executable(
            self.work / "bin/podman",
            'case "$1" in\n'
            f"  pod) printf '{PODS}';;\n"
            "  inspect)\n"
            '    case "$4" in\n'
            '      help-web-web) echo "localhost/demo-help:0.4.13";;\n'
            "      identity-server-app) [[ $FAULT == image ]] "
            '&& echo "localhost/demo-identity:@@COMPONENT_VERSION@@" '
            '|| echo "localhost/demo-identity:0.4.15";;\n'
            "    esac;;\n"
            "esac\n",
        )

    def start(self, fault=""):
        return run_step(
            "versionless-dev-up",
            self.work,
            env={"W": str(self.work), "FAULT": fault},
            path=[str(self.work / "bin")],
        )

    def test_the_startup_runs_every_command_in_the_copy(self):
        result = self.start()
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn("PASS: dev started from the copy", result.stdout)
        calls = (self.work / "calls").read_text().splitlines()
        self.assertEqual(
            calls,
            [
                f"{self.copy} pull-images.sh ",
                f"{self.copy} demo-credentials.sh ",
                f"{self.copy} deploy.sh validate",
                f"{self.copy} deploy.sh prepare",
                f"{self.copy} dev.sh up",
            ],
        )

    def test_each_wrong_result_fails_the_step(self):
        for fault, message in (
            ("git", "FAIL: the startup called git rev-parse HEAD"),
            ("image", "FAIL: identity-server-app runs localhost/demo-identity:@@"),
            ("validate", ""),
            ("up", ""),
        ):
            with self.subTest(fault):
                (self.work / "calls").unlink(missing_ok=True)
                result = self.start(fault)
                self.assertNotEqual(result.returncode, 0, result.stdout)
                self.assertIn(message, result.stdout)

    def test_versions_sources_and_git_in_the_copy_fail_before_the_startup(self):
        for path, message in (
            ("components/help/VERSION", "FAIL: the copy has components/help/VERSION"),
            ("apps/todo-backend/app.py", "FAIL: the copy has apps"),
            (".git/HEAD", "FAIL: the copy has .git"),
        ):
            with self.subTest(path):
                target = self.copy / path
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_text("x\n")
                result = self.start()
                target.unlink()
                if target.parent != self.copy / "components/help":
                    shutil.rmtree(str(self.copy / path.split("/")[0]))
                self.assertNotEqual(result.returncode, 0, result.stdout)
                self.assertIn(message, result.stdout)
                self.assertFalse((self.work / "calls").exists())


class VersionlessSmokeTests(unittest.TestCase):
    """The plain smoke-test steps run in the copy and keep their failures."""

    def run_e2e(self, action, fault=""):
        work = Path(self.enterContext(tempfile.TemporaryDirectory()))
        for tree in ("src", "versionless"):
            (work / tree / "dev").mkdir(parents=True)
        executable(
            work / "src/.venv-smoke/bin/python",
            'echo "$PWD $*" >> "$W/calls"\n[[ $FAULT != fail ]]\n',
        )
        result = run_step(action, work, env={"W": str(work), "FAULT": fault})
        calls = (work / "calls").read_text().splitlines()
        return result, calls, work

    def test_the_versionless_step_runs_the_smoke_tests_in_the_copy(self):
        for action, tree in (
            ("dev-e2e", "src"),
            ("versionless-dev-e2e", "versionless"),
        ):
            with self.subTest(action):
                result, calls, work = self.run_e2e(action)
                self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
                self.assertEqual(
                    calls,
                    [f"{work / tree} dev/smoke-test.py"] * 2,
                )

    def test_a_failing_smoke_test_fails_the_step(self):
        result, calls, _ = self.run_e2e("versionless-dev-e2e", "fail")
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(len(calls), 1)


class VersionlessRefusalTests(unittest.TestCase):
    """versionless-refusal against a stand-in deploy.sh, one fault at a time."""

    def refuse(self, fault=""):
        work = Path(self.enterContext(tempfile.TemporaryDirectory()))
        copy = work / "versionless"
        (copy / "components/help/manifests").mkdir(parents=True)
        (copy / "build").mkdir()
        (copy / "build/install.yaml").write_text("earlier dev up\n")
        (copy / HELP).write_text("    image: localhost/demo-help:0.4.13\n")
        (work / "versionless-images").write_text("0.4.13 0.4.15\n")
        (work / "message").write_text(REFUSAL.format(manifest=HELP) + "\n")
        executable(
            copy / "deploy.sh",
            f"message={work / 'message'}\n"
            "case $FAULT in\n"
            "  succeed) exit 0;;\n"
            '  usage) cat "$message" >&2; exit 2;;\n'
            "  vague) echo 'ERROR: help needs a version' >&2; exit 1;;\n"
            "  traceback) echo 'Traceback (most recent call last):' >&2;;\n"
            "  write) [[ $1 != prepare ]] || echo changed > build/install.yaml;;\n"
            "esac\n"
            'cat "$message" >&2\nexit 1\n',
        )
        result = run_step("versionless-refusal", work, env={"FAULT": fault})
        return result, copy

    def test_the_refusal_passes_and_restores_the_manifest(self):
        result, copy = self.refuse()
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual(
            (copy / HELP).read_text(), "    image: localhost/demo-help:0.4.13\n"
        )

    def test_each_wrong_refusal_fails_the_step(self):
        for fault, message in (
            ("succeed", "FAIL: ./deploy.sh validate exited 0, not 1"),
            ("usage", "FAIL: ./deploy.sh validate exited 2, not 1"),
            ("vague", "FAIL: ./deploy.sh validate does not say: components/help"),
            ("traceback", "FAIL: ./deploy.sh validate shows a traceback"),
            ("write", "FAIL: the refused prepare changed build/install.yaml"),
        ):
            with self.subTest(fault):
                result, _ = self.refuse(fault)
                self.assertNotEqual(result.returncode, 0, result.stdout)
                self.assertIn(message, result.stdout)


if __name__ == "__main__":
    unittest.main()
