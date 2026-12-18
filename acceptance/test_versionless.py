"""Backlog 90: the normal scenario's dev run from a copy without component versions.

Since backlog 99 a component's version is the version key of its
component.yaml; the copy has none, and keeps Identity's and app3's image
declarations.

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

import yaml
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
IDENTITY_IMAGES = "components/identity/component.yaml"
VALIDATED = "[OK] validated platform, identity, app1, app2, app3, help; nothing written"
PODS = (
    "platform-proxy\nidentity-postgres\nidentity-server\napp1-postgres\napp1-todo\n"
    "app2-postgres\napp2-todo\napp3-whoami\nhelp-web\n"
)
REFUSAL = (
    "ERROR: {manifest}: container 'web' of component help uses "
    "@@COMPONENT_VERSION@@, but components/help/component.yaml declares no "
    "version; declare one such as version: '1.2.3' or '1.2.3-rc.1', or use an "
    "explicit image tag"
)


def run_step(action, work, env=None, path=None):
    """Run one remote.sh action with $base = work, as the harness would."""
    script = (
        "set -euo pipefail\n"
        f"action={action}\nbase={work}\nsrc=$base/src\n"
        + DEV_TREE
        + "whoami_marker=whoami-log-marker-7f3c\n"
        + shell_code(REMOTE, function="whoami_log_safety")
        + shell_code(REMOTE, function="component_version")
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


# A podman stand-in for versionless-version-variable and -image-override: it
# records its calls, has no volumes or pods, and "runs" the help and Identity images
# that build/install.yaml names. FAULT=oldimage: the earlier ones; stopped:
# not running; lost: only the 97.x lab tags exist; storage: image exists
# fails (125) for a lab tag.
VARIABLE_PODMAN = (
    'echo "$*" >> "$W/podman-calls"\n'
    'case "$1" in\n'
    "  pod) echo '[]';;\n"
    "  volume) [[ $2 != exists ]];;\n"
    "  image)\n"
    "    [[ $FAULT != storage || $3 != *:97.* ]] || exit 125\n"
    "    [[ $FAULT != lost || $3 == *:97.* ]];;\n"
    "  inspect)\n"
    '    [[ "$2 $3" == "--format {{.State.Running}} {{.ImageName}}" ]] || exit 125\n'
    '    case "$4" in\n'
    "      help-web-web) name=demo-help old=0.4.13;;\n"
    "      identity-server-app) name=demo-identity old=0.4.15;;\n"
    "      *) exit 125;;\n"
    "    esac\n"
    "    running=true\n"
    "    [[ $FAULT != stopped ]] || running=false\n"
    '    [[ $FAULT != oldimage ]] || { echo "$running localhost/$name:$old"; exit 0; }\n'
    '    echo "$running $(grep -o "localhost/$name:[^\\" ]*" build/install.yaml | head -n 1)";;\n'
    "esac\n"
)


def assert_lab_tag_removed(test, calls, tag):
    """The lab tag is untagged by name; untag never gets the image alone."""
    test.assertIn(f"untag {tag} {tag}", calls)
    test.assertEqual(
        [call for call in calls if call.startswith("untag ")], [f"untag {tag} {tag}"]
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
            name: self.declared(self.src, name)["version"]
            for name in ("help", "identity")
        }

    @staticmethod
    def declared(tree, name):
        return yaml.safe_load((tree / "components" / name / "component.yaml").read_text())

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
        # Backlog 99: no version anywhere; only the image declarations stay.
        self.assertEqual(
            sorted(p.parent.name for p in self.copy.glob("components/*/component.yaml")),
            ["app3", "identity"],
        )
        self.assertEqual(
            self.declared(self.copy, "app3"),
            {"images": self.declared(self.src, "app3")["images"]},
        )
        self.assertEqual(
            self.declared(self.copy, "identity"),
            {
                "images": {
                    "IDENTITY_IMAGE": "demo-identity:" + self.versions["identity"]
                }
            },
        )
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
        self.assertIn(
            "image: '@@LOCAL_REGISTRY@@/@@IDENTITY_IMAGE@@'\n",
            (self.copy / IDENTITY).read_text(),
        )
        self.assertIn(
            f"IDENTITY_IMAGE: demo-identity:{self.versions['identity']}\n",
            (self.copy / IDENTITY_IMAGES).read_text(),
        )
        self.assertIn(
            f"image: localhost/demo-help:{self.versions['help']}\n",
            (self.copy / HELP).read_text(),
        )
        # The product's own image resolution, in the copy, without versions.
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
        # app3 declares its images in component.yaml (backlog 97.2), which
        # the generation's check reads as well as the manifests.
        manifest = self.src / "components/app3/component.yaml"
        text = manifest.read_text()
        manifest.write_text(
            re.sub(
                r"demo-whoami-backend:\S+",
                "demo-whoami-backend:@@COMPONENT_VERSION@@",
                text,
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
        self.assertIn(
            "FAIL: a manifest or component.yaml of the copy still uses", result.stdout
        )

    @unittest.skipUnless(shutil.which("openssl"), "OpenSSL is required")
    def test_the_startup_runs_with_git_absent_from_path(self):
        """The product's startup commands in the copy, with no git to find at all.

        The lab step's recording git catches calls; this catches a startup that
        only looks for git (command -v, shutil.which). Podman is a stand-in:
        no volume exists, everything else succeeds.
        """
        self.generate()
        # Fresh dev state: demo-credentials.sh creates it in the copy.
        shutil.rmtree(str(self.copy / "build"))
        farm = self.work / "path-without-git"
        farm.mkdir()
        for directory in os.environ["PATH"].split(os.pathsep):
            for entry in sorted(Path(directory).glob("*")) if directory else []:
                link = farm / entry.name
                if entry.name in ("git", "podman") or link.exists():
                    continue
                if entry.is_file() and os.access(str(entry), os.X_OK):
                    link.symlink_to(entry.absolute())
        # A linked python3 would lose an active virtual environment (and its
        # PyYAML): it finds the environment from its own path.
        (farm / "python3").unlink(missing_ok=True)
        executable(farm / "python3", f'exec "{sys.executable}" "$@"\n')
        executable(
            farm / "podman",
            # No volumes; no pods for dev prepare's listing (backlog 100).
            '[[ "$1 $2" != "pod ps" ]] || { echo "[]"; exit 0; }\n'
            '[[ "$1 $2" != "volume exists" ]]\n',
        )
        self.assertIsNone(shutil.which("git", path=str(farm)))
        for command in (
            ["./dev/pull-images.sh"],
            ["./dev/demo-credentials.sh"],
            ["./deploy.sh", "validate"],
            ["./deploy.sh", "prepare"],
            ["./dev/dev.sh", "up"],
        ):
            with self.subTest(command=command):
                result = subprocess.run(
                    command,
                    cwd=str(self.copy),
                    env=dict(os.environ, PATH=str(farm)),
                    capture_output=True,
                    text=True,
                    check=False,
                    timeout=300,
                )
                self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn(
            "image: localhost/demo-identity:" + self.versions["identity"],
            (self.copy / "build/install.yaml").read_text(),
        )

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

    def test_the_product_reads_help_version_from_the_named_variable(self):
        """versionless-version-variable with the real deploy.sh and dev/dev.sh up."""
        self.generate()
        stubs = self.work / "bin"
        executable(stubs / "podman", VARIABLE_PODMAN)
        env = {"W": str(self.work), "FAULT": ""}
        result = subprocess.run(
            ["./dev/demo-credentials.sh"],
            cwd=str(self.copy),
            env=dict(
                os.environ,
                PATH=os.pathsep.join([str(stubs), os.environ["PATH"]]),
                **env,
            ),
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        install = self.copy / "build/install.yaml"
        install.write_text("earlier dev up\n")
        before = (self.copy / HELP).read_text()
        # The step sets the variable itself: an inherited value is never used.
        result = run_step(
            "versionless-version-variable",
            self.work,
            env=dict(env, LAB_HELP_VERSION="9.9.9"),
            path=[str(stubs)],
        )
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn("dev runs localhost/demo-help:97.1.0", result.stdout)
        self.assertIn("image: localhost/demo-help:97.1.0\n", install.read_text())
        calls = (self.work / "podman-calls").read_text().splitlines()
        tag = f"tag localhost/demo-help:{self.versions['help']} localhost/demo-help:97.1.0"
        self.assertIn(tag, calls)
        self.assertTrue(any(c.startswith("kube play --replace") for c in calls))
        assert_lab_tag_removed(self, calls, "localhost/demo-help:97.1.0")
        self.assertEqual(
            calls[-1], f"image exists localhost/demo-help:{self.versions['help']}"
        )
        self.assertEqual((self.copy / HELP).read_text(), before)
        self.assertFalse((self.copy / "components/help/component.yaml").exists())

    def test_the_product_overrides_identitys_declared_image(self):
        """versionless-image-override with the real deploy.sh and dev/dev.sh up."""
        self.generate()
        stubs = self.work / "bin"
        executable(stubs / "podman", VARIABLE_PODMAN)
        env = {"W": str(self.work), "FAULT": ""}
        path = os.pathsep.join([str(stubs), os.environ["PATH"]])
        for command in (["./dev/demo-credentials.sh"], ["./deploy.sh", "prepare"]):
            result = subprocess.run(
                command,
                cwd=str(self.copy),
                env=dict(os.environ, PATH=path, **env),
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        result = run_step(
            "versionless-image-override", self.work, env=env, path=[str(stubs)]
        )
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn("demo-identity:97.2.0 runs", result.stdout)
        install = (self.copy / "build/install.yaml").read_text()
        self.assertIn("image: localhost/demo-identity:97.2.0\n", install)
        self.assertIn(f"image: localhost/demo-help:{self.versions['help']}\n", install)
        calls = (self.work / "podman-calls").read_text().splitlines()
        self.assertIn(
            f"tag localhost/demo-identity:{self.versions['identity']} "
            "localhost/demo-identity:97.2.0",
            calls,
        )
        assert_lab_tag_removed(self, calls, "localhost/demo-identity:97.2.0")
        self.assertEqual(
            calls[-1],
            f"image exists localhost/demo-identity:{self.versions['identity']}",
        )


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
            '    [[ "$2 $3" == "--format {{.ImageName}}" ]] || exit 125\n'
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
            (
                "components/help/component.yaml",
                "FAIL: the copy declares a version in components/help/component.yaml",
            ),
            ("apps/todo-backend/app.py", "FAIL: the copy has apps"),
            (".git/HEAD", "FAIL: the copy has .git"),
        ):
            with self.subTest(path):
                target = self.copy / path
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_text("version: '1.0.0'\n")
                result = self.start()
                target.unlink()
                if target.parent != self.copy / "components/help":
                    shutil.rmtree(str(self.copy / path.split("/")[0]))
                self.assertNotEqual(result.returncode, 0, result.stdout)
                self.assertIn(message, result.stdout)
                self.assertFalse((self.work / "calls").exists())

    def test_a_version_in_flow_style_also_stops_startup(self):
        path = self.copy / "components/help/component.yaml"
        path.write_text("{version: '1.0.0'}\n")
        result = self.start()
        self.assertNotEqual(result.returncode, 0)
        self.assertIn(
            "the copy declares a version in components/help/component.yaml",
            result.stdout,
        )
        self.assertFalse((self.work / "calls").exists())


class VersionlessSmokeTests(unittest.TestCase):
    """The plain smoke-test steps run in the copy and keep their failures."""

    def run_smoke(self, action, fault=""):
        work = Path(self.enterContext(tempfile.TemporaryDirectory()))
        for tree in ("src", "versionless"):
            (work / tree / "dev").mkdir(parents=True)
        executable(
            work / "src/.venv-smoke/bin/python",
            'echo "$PWD ${APP_BASE_PATH:-} ${SMOKE_RESTART_COMMAND:-} $*" >> "$W/calls"\n'
            "[[ $FAULT != fail ]]\n",
        )
        executable(
            work / "bin/podman",
            '[[ "$*" == "logs --tail 5000 app3-whoami-backend" ]] || exit 125\n'
            "echo 'OIDC sign-in failed: OpenIdConnectProtocolException'\n"
            "if [[ $FAULT == leak ]]; then echo whoami-log-marker-7f3c; fi\n",
        )
        # The smoke settings come from the step alone, not from the caller.
        result = run_step(
            action,
            work,
            env={
                "W": str(work),
                "FAULT": fault,
                "APP_BASE_PATH": "",
                "SMOKE_RESTART_COMMAND": "",
            },
            path=[str(work / "bin")],
        )
        calls = (work / "calls").read_text().splitlines()
        return result, calls, work

    def test_each_step_runs_its_smoke_tests_in_its_tree(self):
        restart = "dev/dev.sh restart app3-whoami"
        for action, tree in (
            ("dev-e2e", "src"),
            ("versionless-dev-e2e", "versionless"),
            ("dev-whoami-e2e", "src"),
            ("versionless-dev-whoami-e2e", "versionless"),
        ):
            with self.subTest(action):
                result, calls, work = self.run_smoke(action)
                self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
                where = work / tree
                if "whoami" in action:
                    expected = [f"{where}  {restart} dev/whoami-smoke-test.py"]
                    self.assertIn(
                        "PASS: the OIDC error response is logged", result.stdout
                    )
                else:
                    expected = [
                        f"{where} /app1  dev/smoke-test.py",
                        f"{where} /app2  dev/smoke-test.py",
                    ]
                self.assertEqual(calls, expected)

    def test_a_failing_smoke_test_fails_the_step(self):
        for action in ("versionless-dev-e2e", "versionless-dev-whoami-e2e"):
            with self.subTest(action):
                result, calls, _ = self.run_smoke(action, "fail")
                self.assertNotEqual(result.returncode, 0)
                self.assertEqual(len(calls), 1)

    def test_a_leaked_whoami_log_fails_the_step(self):
        result, _, _ = self.run_smoke("versionless-dev-whoami-e2e", "leak")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("FAIL: protocol error text reached", result.stdout)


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


class VersionVariableTests(unittest.TestCase):
    """versionless-version-variable against stand-ins, one fault at a time."""

    def run_variable(self, fault=""):
        work = Path(self.enterContext(tempfile.TemporaryDirectory()))
        copy = work / "versionless"
        (copy / "components/help/manifests").mkdir(parents=True)
        (copy / "build").mkdir()
        (copy / "build/install.yaml").write_text("earlier dev up\n")
        (copy / HELP).write_text("    image: localhost/demo-help:0.4.13\n")
        (work / "versionless-images").write_text("0.4.13 0.4.15\n")
        if fault == "existing":
            (copy / "components/help/component.yaml").write_text(
                "images: {HELP_IMAGE: 'team/help:1'}\n"
            )
        prefix = (
            f"ERROR: {HELP}: container 'web' of component help uses "
            "@@COMPONENT_VERSION@@, but components/help/component.yaml: version: "
            "environment variable LAB_HELP_VERSION "
        )
        executable(
            copy / "deploy.sh",
            f'prefix="{prefix}"\n'
            "grep -qx \"version: '@@\\$LAB_HELP_VERSION@@'\" components/help/component.yaml "
            "|| exit 3\n"
            "if [[ ${LAB_HELP_VERSION-unset} == unset ]]; then\n"
            "  [[ $FAULT != unset ]] || exit 0\n"
            '  echo "${prefix}is not set" >&2; exit 1\n'
            "elif [[ $LAB_HELP_VERSION != 97.1.0 ]]; then\n"
            '  [[ $FAULT != shown ]] || { echo "${prefix}does not hold one valid version: $LAB_HELP_VERSION" >&2; exit 1; }\n'
            '  [[ $FAULT != traceback ]] || echo "Traceback (most recent call last):" >&2\n'
            "  [[ $FAULT != write || $1 != prepare ]] || echo changed > build/install.yaml\n"
            '  echo "${prefix}does not hold one valid version" >&2; exit 1\n'
            "fi\n"
            "[[ $1 != prepare ]] "
            '|| echo "    image: localhost/demo-help:$LAB_HELP_VERSION" > build/install.yaml\n',
        )
        executable(
            copy / "dev/dev.sh", "[[ $FAULT == stale ]] || ./deploy.sh prepare\n"
        )
        executable(work / "bin/podman", VARIABLE_PODMAN)
        result = run_step(
            "versionless-version-variable",
            work,
            env={"FAULT": fault, "W": str(work)},
            path=[str(work / "bin")],
        )
        return result, copy, work

    def assert_restored(self, copy, work):
        self.assertEqual(
            (copy / HELP).read_text(), "    image: localhost/demo-help:0.4.13\n"
        )
        self.assertFalse((copy / "components/help/component.yaml").exists())
        self.assertTrue((copy / "build/install.yaml").exists())
        calls = work / "podman-calls"
        if calls.exists():
            assert_lab_tag_removed(
                self, calls.read_text().splitlines(), "localhost/demo-help:97.1.0"
            )

    def test_the_step_passes_and_restores_the_copy(self):
        result, copy, work = self.run_variable()
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assert_restored(copy, work)

    def test_refusing_an_existing_file_keeps_its_declarations(self):
        result, copy, work = self.run_variable("existing")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("components/help/component.yaml", result.stdout)
        self.assertEqual(
            (copy / "components/help/component.yaml").read_text(),
            "images: {HELP_IMAGE: 'team/help:1'}\n",
        )
        self.assertFalse((work / "podman-calls").exists())

    def test_each_wrong_answer_fails_the_step_and_restores_the_copy(self):
        for fault, message in (
            ("unset", "FAIL: ./deploy.sh validate (unset) exited 0, not 1"),
            ("shown", "FAIL: ./deploy.sh validate shows the variable's value"),
            (
                "traceback",
                (
                    "FAIL: ./deploy.sh validate (lab_version_marker_97) did not "
                    "print exactly one ERROR line"
                ),
            ),
            ("write", "FAIL: a refused prepare changed build/install.yaml"),
            (
                "stale",
                "FAIL: help-web-web is 'true ', not running localhost/demo-help:97.1.0",
            ),
            (
                "oldimage",
                (
                    "FAIL: help-web-web is 'true localhost/demo-help:0.4.13', "
                    "not running localhost/demo-help:97.1.0"
                ),
            ),
            (
                "stopped",
                (
                    "FAIL: help-web-web is 'false localhost/demo-help:97.1.0', "
                    "not running localhost/demo-help:97.1.0"
                ),
            ),
            ("lost", "FAIL: localhost/demo-help:0.4.13 is gone after the cleanup"),
        ):
            with self.subTest(fault):
                result, copy, work = self.run_variable(fault)
                self.assertNotEqual(result.returncode, 0, result.stdout)
                self.assertIn(message, result.stdout)
                self.assert_restored(copy, work)

    def test_a_storage_error_is_no_missing_tag(self):
        """image exists exiting 125 fails the step instead of skipping the untag."""
        result, copy, _ = self.run_variable("storage")
        self.assertNotEqual(result.returncode, 0, result.stdout)
        self.assertIn(
            "FAIL: podman image exists localhost/demo-help:97.1.0 exited 125",
            result.stdout,
        )
        self.assertNotIn("PASS:", result.stdout)
        self.assertFalse((copy / "components/help/component.yaml").exists())


class ImageOverrideTests(unittest.TestCase):
    """versionless-image-override against stand-ins, one fault at a time."""

    def run_override(self, fault=""):
        work = Path(self.enterContext(tempfile.TemporaryDirectory()))
        copy = work / "versionless"
        (copy / "build").mkdir(parents=True)
        (copy / "build/install.yaml").write_text("earlier dev up\n")
        (work / "versionless-images").write_text("0.4.13 0.4.15\n")
        message = (
            f"ERROR: {IDENTITY}: container 'app': environment variable "
            "IDENTITY_IMAGE_OVERRIDE must be an image <path>:<tag> without a "
            "registry or digest"
        )
        executable(
            copy / "deploy.sh",
            f'message="{message}"\n'
            "if [[ $IDENTITY_IMAGE_OVERRIDE == registry.* ]]; then\n"
            "  [[ $FAULT != accept ]] || exit 0\n"
            '  [[ $FAULT != shown ]] || message+=" $IDENTITY_IMAGE_OVERRIDE"\n'
            "  [[ $FAULT != traceback ]] "
            '|| echo "Traceback (most recent call last):" >&2\n'
            "  [[ $FAULT != write ]] || echo changed > build/install.yaml\n"
            '  echo "$message" >&2; exit 1\n'
            "fi\n"
            "printf '    image: localhost/%s\\n    image: localhost/demo-help:0.4.13\\n' "
            '"$IDENTITY_IMAGE_OVERRIDE" > build/install.yaml\n',
        )
        executable(copy / "dev/dev.sh", "./deploy.sh prepare\n")
        executable(work / "bin/podman", VARIABLE_PODMAN)
        result = run_step(
            "versionless-image-override",
            work,
            env={"FAULT": fault, "W": str(work)},
            path=[str(work / "bin")],
        )
        calls = work / "podman-calls"
        return result, calls.read_text().splitlines() if calls.exists() else []

    def test_the_step_passes_and_removes_its_tag(self):
        result, calls = self.run_override()
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        assert_lab_tag_removed(self, calls, "localhost/demo-identity:97.2.0")
        self.assertEqual(calls[-1], "image exists localhost/demo-identity:0.4.15")

    def test_each_wrong_answer_fails_the_step_and_removes_its_tag(self):
        for fault, message in (
            ("accept", "FAIL: ./deploy.sh prepare exited 0, not 1"),
            ("shown", "FAIL: ./deploy.sh prepare shows the override"),
            (
                "traceback",
                "FAIL: ./deploy.sh prepare did not print exactly one ERROR line",
            ),
            ("write", "FAIL: the refused prepare changed build/install.yaml"),
            (
                "oldimage",
                (
                    "FAIL: identity-server-app is 'true "
                    "localhost/demo-identity:0.4.15', not running "
                    "localhost/demo-identity:97.2.0"
                ),
            ),
            (
                "stopped",
                (
                    "FAIL: identity-server-app is 'false "
                    "localhost/demo-identity:97.2.0', not running "
                    "localhost/demo-identity:97.2.0"
                ),
            ),
            (
                "lost",
                "FAIL: localhost/demo-identity:0.4.15 is gone after the cleanup",
            ),
        ):
            with self.subTest(fault):
                result, calls = self.run_override(fault)
                self.assertNotEqual(result.returncode, 0, result.stdout)
                self.assertIn(message, result.stdout)
                assert_lab_tag_removed(self, calls, "localhost/demo-identity:97.2.0")

    def test_a_storage_error_is_no_missing_tag(self):
        """image exists exiting 125 fails the step instead of skipping the untag."""
        result, calls = self.run_override("storage")
        self.assertNotEqual(result.returncode, 0, result.stdout)
        self.assertIn(
            "FAIL: podman image exists localhost/demo-identity:97.2.0 exited 125",
            result.stdout,
        )
        self.assertNotIn("PASS:", result.stdout)
        self.assertFalse([call for call in calls if call.startswith("untag ")])


if __name__ == "__main__":
    unittest.main()
