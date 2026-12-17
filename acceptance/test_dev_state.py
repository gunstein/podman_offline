"""The normal scenario's dev-state step (backlog 100) without lab access.

The step runs against stand-in dev/dev.sh, deploy.sh and podman that act on
what the step changes: the stand-ins refuse as the product does, from the
files the step moves or edits and the pods it creates. One wrong behaviour
at a time (FAULT) must fail the step, and a failing run still restores the
checkout and removes only the pod it created. These are harness tests, not
lab results.
"""

import subprocess
import tempfile
import unittest
from pathlib import Path

from test_acceptance import shell_code
from test_versionless import DEV_TREE

REMOTE = Path(__file__).with_name("remote.sh").read_text()
CATALOG = "components: [platform, identity, app1, app2, app3, help]\n"
HELP = (
    "apiVersion: v1\nkind: Pod\nmetadata:\n  name: help-web\nspec:\n"
    "  containers:\n  - name: web\n    image: localhost/demo-help:1\n"
)
# p3 is on two networks, which the stand-in lists in a changing order.
LIVE = (
    "p1 app1-postgres Running myproduct\np2 help-web Running myproduct\n"
    "p3 other-web Running NETWORKS\n"
)

# dev/dev.sh and deploy.sh: refuse as the product does (FAULT changes one thing).
PRODUCT = r"""#!/usr/bin/env python3
import os, subprocess, sys
from pathlib import Path

work, fault = Path(os.environ["W"]), os.environ["FAULT"]
command = " ".join([Path(sys.argv[0]).name] + sys.argv[1:])
install = Path("build/install.yaml")
with (work / "calls").open("a") as calls:
    calls.write(command + "\n")


def refuse(message):
    if fault == "succeed":
        sys.exit(0)
    if fault == "create" and not install.exists():
        install.write_text("regenerated\n")
    if fault == "stdout":
        print("ERROR: " + message)
        sys.exit(1)
    if fault == "change":
        install.parent.joinpath("dev/changed").write_text("changed\n")
    if fault == "twolines":
        print("WARNING: extra", file=sys.stderr)
    if fault == "wrongtext":
        message = "something else"
    print("ERROR: " + message, file=sys.stderr)
    sys.exit(1)


if command == "dev.sh down":
    if fault == "downpodman":
        subprocess.run(["podman", "kube", "down", str(install)], check=False)
    if not install.is_file():
        refuse("build/install.yaml is missing, so down cannot tell which pods to stop. ...")
    sys.exit(0)
pods = (work / "pods").read_text()
if not install.is_file():
    refuse(f"{Path.cwd() / install} is missing, but Podman still has pods "
           "app1-postgres (network myproduct), help-web (network myproduct); ...")
if "help]" not in Path("bundles.yaml").read_text():
    refuse("Pods help-web (network myproduct) from the previous build/install.yaml ...")
extra = Path("components/help/manifests/90-dev-state.yaml")
if extra.exists() and " help-state " in pods:
    if fault == "replace":
        (work / "pods").write_text(pods.replace("foreign1", "replaced"))
    refuse("Pods help-state (network none) already exist but build/install.yaml ...")
(work / "started").write_text(command)
"""

PODMAN = r"""#!/usr/bin/env python3
import os, sys
from pathlib import Path

work, fault = Path(os.environ["W"]), os.environ["FAULT"]
pods = work / "pods"
args = sys.argv[1:]
if args[:2] == ["pod", "ps"]:
    if fault == "inspect":
        sys.exit(125)
    listings = work / "listings"
    count = len(listings.read_text()) if listings.exists() else 0
    listings.write_text("x" * (count + 1))
    order = "myproduct,lab" if count % 2 else "lab,myproduct"
    print(pods.read_text().replace("NETWORKS", order), end="")
elif args[:2] == ["pod", "create"]:
    assert args[2:] == ["--infra=false", "--name", "help-state"], args
    pods.write_text(pods.read_text() + "foreign1 help-state Created none\n")
    print("foreign1")
elif args[:2] == ["pod", "rm"]:
    kept = [line for line in pods.read_text().splitlines() if line.split()[0] != args[2]]
    pods.write_text("".join(line + "\n" for line in kept))
elif args[0] == "ps":
    print("c1 app1-postgres-db running 1700000000")
elif args[:2] in (["volume", "ls"], ["secret", "ls"]):
    print("app1-data")
else:
    sys.exit("stand-in: unexpected podman " + " ".join(args))
"""


class DevStateStepTests(unittest.TestCase):
    def run_step(self, fault=""):
        self.work = work = Path(self.enterContext(tempfile.TemporaryDirectory()))
        src = work / "src"
        for path, text, mode in (
            ("src/dev/dev.sh", PRODUCT, 0o755),
            ("src/deploy.sh", PRODUCT, 0o755),
            ("bin/podman", PODMAN, 0o755),
            # FAULT=paste: normalizing a pod's networks fails without output.
            (
                "bin/paste",
                '#!/bin/sh\n[ "$FAULT" != paste ] || exit 1\nexec /usr/bin/paste "$@"\n',
                0o755,
            ),
            ("src/build/install.yaml", "kind: Pod\n", 0o600),
            ("src/build/dev/app1/config.yaml", "{}\n", 0o600),
            ("src/bundles.yaml", CATALOG, 0o644),
            ("src/components/help/manifests/70-help.yaml", HELP, 0o644),
            ("pods", LIVE, 0o644),
        ):
            (work / path).parent.mkdir(parents=True, exist_ok=True)
            (work / path).write_text(text)
            (work / path).chmod(mode)
        script = (
            "set -euo pipefail\n"
            + f"action=dev-state base={work} src={src}\n"
            + DEV_TREE
            + shell_code(REMOTE, action="dev-state")
        )
        return subprocess.run(
            ["bash", "-c", script],
            stdin=subprocess.DEVNULL,
            capture_output=True,
            text=True,
            check=False,
            timeout=60,
            env={
                "PATH": f"{work / 'bin'}:/usr/bin:/bin",
                "W": str(work),
                "FAULT": fault,
            },
        )

    def assert_restored(self):
        """The checkout as before, and only the step's own pod removed."""
        src = self.work / "src"
        self.assertEqual((src / "build/install.yaml").read_text(), "kind: Pod\n")
        self.assertEqual((src / "bundles.yaml").read_text(), CATALOG)
        self.assertFalse((src / "components/help/manifests/90-dev-state.yaml").exists())
        self.assertFalse((self.work / "dev-state-install.yaml").exists())
        self.assertFalse((self.work / "dev-state-bundles.yaml").exists())
        self.assertNotIn("foreign1", (self.work / "pods").read_text())
        self.assertIn("help-web", (self.work / "pods").read_text())

    def test_the_step_passes_for_the_products_behaviour(self):
        result = self.run_step()
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        for line in (
            "PASS: up and prepare refused a lost build/install.yaml",
            "PASS: up refused help-web, which the new catalog no longer prepares",
            "PASS: up refused to replace a foreign pod with a name it prepares",
        ):
            self.assertIn(line, result.stdout)
        self.assert_restored()
        calls = (self.work / "calls").read_text().splitlines()
        self.assertEqual(
            calls,
            [
                "dev.sh up",
                "deploy.sh prepare",
                "dev.sh down",
                "dev.sh up",
                "dev.sh up",
                "dev.sh up",
            ],
        )
        # After the restore the last up starts again.
        self.assertTrue((self.work / "started").exists())

    def test_each_wrong_behaviour_fails_the_step_and_restores(self):
        for fault, message in (
            ("succeed", "exited 0, not 1"),
            ("change", "changed pods, containers, volumes, Secrets or build/"),
            ("twolines", "did not print exactly one ERROR line"),
            ("wrongtext", "does not say: build/install.yaml is missing, but Podman"),
            ("replace", "FAIL: the refused ./dev/dev.sh up changed pods"),
            ("create", "FAIL: the refused ./dev/dev.sh up changed pods"),
            ("inspect", "FAIL: cannot inspect pods, containers, volumes, Secrets"),
            ("stdout", "FAIL: ./dev/dev.sh up printed on stdout"),
            ("downpodman", "FAIL: down without the file called podman kube down"),
            ("paste", "FAIL: cannot inspect pods, containers, volumes, Secrets"),
        ):
            with self.subTest(fault=fault):
                result = self.run_step(fault)
                self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
                self.assertIn(message, result.stdout)
                self.assertFalse((self.work / "started").exists())
                self.assert_restored()
