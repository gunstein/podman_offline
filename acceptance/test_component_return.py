"""The lab steps that take a component away and bring it back, without lab access.

Each step runs against a small stand-in for the target: files below a temporary
directory and shell functions for the product's commands. BUG makes the
stand-in behave as a product with exactly one defect, which must fail the step.
"""

import contextlib
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

import yaml
from test_acceptance import shell_code

ROOT = Path(__file__).resolve().parents[1]
REMOTE = Path(__file__).with_name("remote.sh").read_text()

COMMON = r"""
set -euo pipefail
product_name=myproduct install_root=$ROOT_DIR state=$ROOT_DIR/state base=$ROOT_DIR/base
sudo() { [[ $1 == -n ]] && shift; "$@"; }
healthy() { echo healthy; }
environment_fingerprint() { find "$state" -type f ! -name '.*' -print0 | sort -z | xargs -0 cat; }
"""

# app1 0.1.1 is uninstalled with its data kept; 0.1.0 is delivered again.
APP1 = r"""
version=0.1.1 build=1 old_version=0.1.0 old_build=1 environment_option=(--environment lab)
installed_marker=$'0.1.1\n1'
record=$state/uninstalled/app1
mkdir -p "$state/installed" "$state/uninstalled" "$base"
demo_credentials() {
    mkdir -p "$state/$1/credentials/todo"; echo new > "$state/$1/credentials/todo/todo-client.crt"
}
demo_credentials app1
echo config > "$state/app1/config.yaml"
printf '0.1.1\n1\n' > "$record"
echo app1-data > "$base/volumes"
echo 0.1.1 > "$base/packages"
myproduct-admin() {
    if [[ $1 == --remove ]]; then : > "$base/packages"; return; fi
    local delivered=${1##*rpm-app1-}
    echo "${delivered%-1}" >> "$base/packages"
}
as_product() {
    case "$1" in
        podman)
            [[ $2 == volume ]] && { cat "$base/volumes"; return; }
            case "${*: -1}" in
                CREATE*) touch "$base/table";;
                *) if [[ -e $base/table ]]; then echo t; else echo f; fi;;
            esac;;
        myproduct) shift; app1_runtime "$@";;
        *) "$@";;
    esac
}
app1_runtime() {
    local new
    if [[ $1 == --uninstall ]]; then
        cp "$state/installed/app1" "$record"
        rm -r "$state/installed/app1" "$state/app1"
        [[ $BUG == keeps-volume ]] || : > "$base/volumes"
        [[ $BUG == keeps-database ]] || rm -f "$base/table"
        return
    fi
    new=$(sort "$base/packages" | tail -n 1)
    if [[ $new == 0.1.0 && $(head -n 1 "$record") == 0.1.1 ]]; then
        if [[ -e $state/app1 && $BUG != accepts-older ]]; then
            [[ $BUG == refusal-writes ]] && echo x > "$state/changed"
            echo "ERROR: app1 0.1.0 build 1 is older than 0.1.1 build 1, which was uninstalled here, and its data is still here (x)"
            return 1
        fi
        [[ $BUG == keeps-record ]] || printf '0.1.0\n1\n' > "$record"
    fi
    mkdir -p "$state/app1"; echo config > "$state/app1/config.yaml"
    if [[ ! -e $state/app1/credentials/todo/todo-client.crt ]]; then
        echo "ERROR: Missing public client certificate $state/app1/credentials/todo/todo-client.crt (certificate in x)"
        return 1
    fi
    echo app1-data > "$base/volumes"
    printf '%s\n1\n' "$new" > "$state/installed/app1"
    rm -f "$record"
}
runtime_completed() { app1_runtime "$@"; }
seed_content() { [[ $1 == prod && $2 == release-v1 ]]; }
"""

APP3 = r"""
file=$state/whoami.yaml
mkdir -p "$state/apis/app3" "$state/app3" "$state/metadata"
echo config > "$state/app3/config.yaml"
echo yes > "$base/secret"
echo '{"api_secrets": {"app3": 0}}' > "$state/metadata/identity.json"
as_product() {
    case "$1" in
        podman) if [[ $(cat "$base/secret") == yes ]]; then
                    echo 'ApiResources__0__ApiSecrets__0__Value=never-printed'
                else echo OTHER=1; fi;;
        python3) shift; "$PYTHON" "$@";;
        *) "$@";;
    esac
}
whoami_api_check() { [[ $(cat "$base/secret") == yes ]] || { echo 'FAIL: api check'; return 1; }; }
runtime_completed() {
    local done=
    if [[ $1 == --uninstall ]]; then
        rm -r "$state/apis/app3"
        [[ $BUG == keeps-secret ]] || echo no > "$base/secret"
        output=PASS:; return
    fi
    if grep -q app3 "$file"; then
        if [[ ${3:-} == app3 ]]; then
            done="identity app3"; echo yes > "$base/secret"
            [[ $BUG == unregistered ]] && { done=app3; echo no > "$base/secret"; }
        fi
    elif ! grep -q '{}' "$state/metadata/identity.json" || [[ $BUG == repeats ]]; then
        done=identity
        [[ $BUG == keeps-registration ]] || echo '{"api_secrets": {}}' > "$state/metadata/identity.json"
    fi
    output=
    local name
    for name in $done; do output+="[OK] $name 1.0.0 build 1 installed"$'\n'; done
    output+=PASS:
}
"""


class ReturnTests(unittest.TestCase):
    def setUp(self):
        self.stack = contextlib.ExitStack()
        self.addCleanup(self.stack.close)

    def run_step(self, prepare, functions, actions, bug):
        root = Path(self.stack.enter_context(tempfile.TemporaryDirectory()))
        (root / "state").mkdir()
        (root / "base").mkdir()
        (root / "state/whoami.yaml").write_text(
            (ROOT / "config/whoami.yaml").read_text()
        )
        script = (
            COMMON
            + prepare
            + "".join(shell_code(REMOTE, function=name) + "\n" for name in functions)
            + "\n".join(shell_code(REMOTE, action=name) for name in actions)
        )
        result = subprocess.run(
            ["bash", "-c", script],
            capture_output=True,
            text=True,
            check=False,
            env={
                "PATH": "/usr/bin:/bin",
                "ROOT_DIR": str(root),
                "BUG": bug,
                "PYTHON": sys.executable,
                "POSTGRES_PASSWORD_FILE": "/dev/null",
            },
        )
        return root, result

    def older(self, bug=""):
        return self.run_step(
            APP1, ("app1_newer_table", "expect_refusal"), ("app1-older-release",), bug
        )[1]

    def test_the_older_release_step_names_each_defect(self):
        result = self.older()
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn("PASS: app1 0.1.0 was refused with kept data", result.stdout)
        for bug, message in (
            ("accepts-older", "FAIL: as_product myproduct --environment lab app1 succ"),
            ("refusal-writes", "FAIL: the refused older release changed something"),
            ("keeps-volume", "FAIL: a volume of app1 is left"),
            ("keeps-database", "FAIL: the newer release's table is not absent"),
            ("keeps-record", "FAIL: the uninstall record does not name the accepted"),
        ):
            with self.subTest(bug=bug):
                result = self.older(bug)
                self.assertNotEqual(result.returncode, 0)
                self.assertIn(message, result.stdout + result.stderr)

    def app3(self, bug=""):
        return self.run_step(
            APP3,
            ("whoami_identity_secret", "environment_installs"),
            ("whoami-environment-remove", "whoami-environment-return"),
            bug,
        )

    def test_the_api_steps_name_each_defect(self):
        root, result = self.app3()
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn("PASS: app3 and its registration are gone", result.stdout)
        self.assertIn("PASS: one command restored app3", result.stdout)
        self.assertNotIn("never-printed", result.stdout + result.stderr)
        # The file is back as the operator had it.
        self.assertEqual(
            yaml.safe_load((root / "state/whoami.yaml").read_text()),
            yaml.safe_load((ROOT / "config/whoami.yaml").read_text()),
        )
        for bug, message in (
            ("keeps-secret", "FAIL: Identity still holds app3's secret"),
            ("keeps-registration", "FAIL: the installed Identity still registers"),
            ("repeats", "FAIL: installed ['identity'], expected []"),
            ("unregistered", "FAIL: installed ['app3'], expected ['identity', 'app3']"),
        ):
            with self.subTest(bug=bug):
                _, result = self.app3(bug)
                self.assertNotEqual(result.returncode, 0)
                self.assertIn(message, result.stdout + result.stderr)


if __name__ == "__main__":
    unittest.main()
