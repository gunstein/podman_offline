"""Run actual entry points from an unrelated directory, using isolated host stubs."""

import json
import os
import shutil
import subprocess
import tarfile
import tempfile
import unittest
import warnings
from pathlib import Path

import yaml

from helpers.deploy_fixture import POD_LISTING
from helpers.version_fixture import read_version, write_version

ROOT = Path(__file__).resolve().parents[2]

# Loaded only by the child Python processes. Account/runtime policy has separate
# unit coverage; these tests exercise wrapper cwd, resources and config selection.
HOST_STUB = """
import json
import os
import pwd
import subprocess
import sys
from pathlib import Path
import tempfile
uid = int(os.environ["FIXTURE_UID"])
real_uid = os.geteuid()
os.getuid = os.geteuid = lambda: uid
pwd.getpwuid = lambda uid: pwd.struct_passwd(("fixture", "x", uid, uid, "", os.environ["FIXTURE_HOME"], "/bin/bash"))
user_runtime = "/run/user/" + str(uid)
is_dir = Path.is_dir
Path.is_dir = lambda path: True if str(path) == user_runtime else is_dir(path)
temporary_directory = tempfile.TemporaryDirectory
runtime = os.environ["XDG_RUNTIME_DIR"]
os.environ["XDG_RUNTIME_DIR"] = user_runtime
def staging(*args, **kwargs):
    if kwargs.get("dir") == user_runtime:
        kwargs["dir"] = runtime
    return temporary_directory(*args, **kwargs)
tempfile.TemporaryDirectory = staging
if "FIXTURE_ANCHOR" in os.environ:
    # The fixture's root-owned anchor is a temporary directory of this runner.
    from deployment import layout
    layout.ANCHOR = Path(os.environ["FIXTURE_ANCHOR"])
    layout.TRUSTED_TOP = layout.ANCHOR.parent
    layout.ROOT_UID = os.stat(os.environ["FIXTURE_ANCHOR"]).st_uid
    # The fixture files belong to this runner; only deploy's root refusal and
    # runtime path see the fake account UID, so no chown is needed.
    class RealOs:
        def geteuid(self):
            return real_uid
        def __getattr__(self, name):
            return getattr(os, name)
    layout.os = RealOs()

def command(args, **kwargs):
    if args[0] == "rpmbuild":
        sys.path.append(os.environ["FIXTURE_TESTS"])
        from helpers.product_fixture import stand_in_rpmbuild
        stand_in_rpmbuild(args)
        return subprocess.CompletedProcess(args, 0)
    if args[0] not in ("podman", "skopeo", "systemctl"):
        raise AssertionError("Unexpected host command")
    with open(os.environ["FIXTURE_COMMANDS"], "a") as stream:
        stream.write(json.dumps(args) + "\\n")
    with open(os.environ["FIXTURE_COMMANDS"] + ".storage", "a") as stream:
        stream.write(json.dumps([args, os.environ.get("XDG_DATA_HOME"), os.environ.get("XDG_CONFIG_HOME")]) + "\\n")
    if args == ["systemctl", "--user", "show-environment"]:
        return subprocess.CompletedProcess(args, 0, stdout=os.environ["FIXTURE_MANAGER_ENV"], stderr="")
    if args[:3] == ["systemctl", "--user", "show"]:
        return subprocess.CompletedProcess(args, 0, stdout="ActiveState=inactive\\n", stderr="")
    if args[:3] == ["systemctl", "--user", "is-active"]:
        return subprocess.CompletedProcess(args, 0, stdout="active\\n", stderr="")
    if args[:2] in (["podman", "push"], ["skopeo", "copy"]):
        sys.path.append(os.environ["FIXTURE_TESTS"])
        from helpers.product_fixture import copied_image, write_image
        image = copied_image(args)
        write_image(Path(kwargs["cwd"], "images"), image, image)
    if args[:3] == ["podman", "container", "inspect"]:
        healthy = '[{"State": {"Status": "running", "Health": {"Status": "healthy"}}}]'
        return subprocess.CompletedProcess(args, 0, stdout=healthy, stderr="")
    if args == ["podman", "pod", "ps", "--format", "{{.Name}}"]:
        return subprocess.CompletedProcess(args, 0, stdout="", stderr="")
    if args[:3] == ["podman", "pod", "ps"]:
        return subprocess.CompletedProcess(args, 0, stdout=b"[]", stderr=b"")
    return subprocess.CompletedProcess(args, 1 if args[:3] == ["podman", "volume", "exists"] else 0, stdout=b"", stderr=b"")
subprocess.run = command
"""


class WrapperTests(unittest.TestCase):
    """Build/extract a real bundle and run each root command via its absolute path."""

    def test_source_and_release_commands_ignore_callers_directory(self):
        self.run_source_and_release_commands({})

    def test_a_build_keeps_its_users_storage_and_production_never_uses_it(self):
        self.run_source_and_release_commands(
            {"XDG_DATA_HOME": "/builder/share", "XDG_CONFIG_HOME": "/builder/config"}
        )

    def run_source_and_release_commands(self, build_paths):
        """build_paths: the XDG variables of the caller, both absent when empty."""
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source, caller, home, shim = [
                root / name for name in ("source", "caller", "home", "shim")
            ]
            for path in (source, caller, home, shim, root / "runtime"):
                path.mkdir()
            # A real production layout in miniature: the login home holds only
            # the bootstrap file; state, Quadlets and storage use the root.
            uid = os.geteuid() or 1000
            anchor = root / "var-lib"
            install = anchor / "myproduct"
            state = install / "state"
            for path in (anchor, install):
                path.mkdir(mode=0o755)
            for name in ("state", "config", "storage"):
                (install / name).mkdir(mode=0o700)
            bootstrap = home / ".myproduct/myproduct.env"
            bootstrap.parent.mkdir(mode=0o700)
            bootstrap.write_text(
                "# installation settings\nAPP_SETTING=$(touch "
                + str(root / "executed")
                + ")\nINSTALL_ROOT='"
                + str(install)
                + "'\n"
            )
            bootstrap.chmod(0o600)
            os.chmod(str(home), 0o755)
            for name in (
                "deploy.sh",
                "bundle.py",
                "rpms.py",
                "build-bundle.sh",
                "README.md",
            ):
                shutil.copy2(ROOT / name, source / name)
            for name in ("deployment", "quadlet", "scripts", "tools"):
                shutil.copytree(
                    ROOT / name,
                    source / name,
                    ignore=shutil.ignore_patterns("__pycache__", "*.pyc", "*.pyo"),
                )
            (source / "docs").mkdir()
            (source / "docs/PRODUCTION-INSTALL.md").write_text("# Operator guide\n")
            (source / "docs/PFX-CREDENTIALS.md").write_text("# PFX guide\n")
            (source / "bundles.yaml").write_text(
                yaml.safe_dump(
                    {
                        "product": "myproduct",
                        "gateway": "platform",
                        "identity": "identity",
                        # Dev prepare and install resolve app1's route state
                        # path.
                        "components": ["platform", "identity", "app1"],
                    }
                )
            )
            for component in ("platform", "identity", "app1", "app2", "help"):
                folder = source / "components" / component
                (folder / "manifests").mkdir(parents=True)
                write_version(folder, "1.0.0")
                (folder / "config.defaults.yaml").write_text(
                    "PUBLIC_ORIGIN: https://fixture.test:8443\nHTTPS_PORT: 8443\n"
                    if component == "platform"
                    else "{}\n"
                )
                (folder / "manifests/10-pod.yaml").write_text(
                    yaml.safe_dump(
                        {
                            "kind": "Pod",
                            "metadata": {"name": component + "-worker"},
                            "spec": {
                                "containers": [
                                    {
                                        "name": "worker",
                                        "image": "localhost/fixture:1",
                                        "imagePullPolicy": "Never",
                                        "volumeMounts": [
                                            {"name": "routes", "mountPath": "/routes"}
                                        ]
                                        if component == "platform"
                                        else [],
                                    }
                                ],
                                "volumes": [
                                    {
                                        "name": name,
                                        "persistentVolumeClaim": {
                                            "claimName": component + "-" + name
                                        },
                                    }
                                    # No component has client.yaml, so identity
                                    # receives no clients volume.
                                    for name in ("routes",)
                                ]
                                if component == "platform"
                                else [],
                            },
                        }
                    )
                )
            (source / "components/app1/route.conf").write_text(
                "location /app1/ { return 204; }\n"
            )
            (shim / "sitecustomize.py").write_text(HOST_STUB)
            commands = root / "commands.jsonl"
            # The build's check of its commands finds these last on PATH;
            # HOST_STUB stands in for the command itself.
            for name in ("podman", "rpmbuild", "skopeo"):
                (shim / name).write_text("#!/bin/sh\nexit 1\n")
                (shim / name).chmod(0o755)
            env = dict(
                os.environ,
                PATH=os.environ.get("PATH", "") + os.pathsep + str(shim),
                FIXTURE_TESTS=str(ROOT / "tests"),
                HOME=str(home),
                FIXTURE_HOME=str(home),
                FIXTURE_UID=str(uid),
                FIXTURE_ANCHOR=str(anchor),
                FIXTURE_MANAGER_ENV=f"XDG_CONFIG_HOME={install}/config\nXDG_DATA_HOME={install}/storage\n",
                FIXTURE_COMMANDS=str(commands),
                XDG_RUNTIME_DIR=str(root / "runtime"),
            )
            # The variables of the desktop or login that runs the tests stay out.
            for name in (
                "PYTHONDONTWRITEBYTECODE",
                "XDG_DATA_HOME",
                "XDG_CONFIG_HOME",
            ):
                env.pop(name, None)
            env.update(build_paths)
            # A tempting, invalid caller config must never be read or overwritten.
            (caller / "config.yaml").write_text("invalid: [\n")
            before = (caller / "config.yaml").read_bytes()

            def run(folder, wrapper, *args, expected=0):
                env["PYTHONPATH"] = os.pathsep.join((str(shim), str(folder)))
                result = subprocess.run(
                    [str(folder / wrapper)] + list(args),
                    check=False,
                    cwd=str(caller),
                    env=env,
                    stdout=subprocess.PIPE,
                    stderr=subprocess.PIPE,
                    universal_newlines=True,
                    timeout=30,
                )
                self.assertEqual(
                    result.returncode, expected, result.stdout + result.stderr
                )
                return result

            self.assertFalse((ROOT / "deploy").exists())
            self.assertFalse((source / "apps").exists())
            usage = run(source, "deploy.sh", expected=2)
            self.assertIn("Usage: ./deploy.sh ", usage.stderr)
            run(source, "deploy.sh", "prepare", "unexpected", expected=2)
            refusal = run(source, "deploy.sh", "init-config", "app1", expected=1)
            self.assertIn("unpacked component bundle", refusal.stderr)
            run(source, "deploy.sh", "validate")
            run(source, "deploy.sh", "prepare")
            self.assertTrue((source / "build/install.yaml").is_file())
            # This fixture has no database pods, so prepare's only host
            # command is its read-only pod listing.
            self.assertEqual(commands.read_text(), json.dumps(POD_LISTING) + "\n")
            # The production checks below see only the bundle's commands.
            commands.unlink()
            Path(str(commands) + ".storage").unlink()
            run(source, "build-bundle.sh", "--build", "1", "--git-hash", "abc1234")
            version = read_version(source / "components/app1")
            extracted = root / "extracted"
            extracted.mkdir()
            platform_version = read_version(source / "components/platform")
            identity_version = read_version(source / "components/identity")
            releases = {}
            for name, release_version in (
                ("app1", version),
                ("platform", platform_version),
                ("identity", identity_version),
            ):
                release_name = f"myproduct-{name}-{release_version}-1"
                rpm = (
                    source
                    / "dist/delivery"
                    / (f"{release_name}-{release_version}-1.noarch.rpm")
                )
                # The stand-in RPM is a tar of the release tree, generated
                # here from our fixture. Keep the Python 3.6 extract API.
                with tarfile.open(str(rpm)) as archive:
                    with warnings.catch_warnings():
                        warnings.simplefilter("ignore", DeprecationWarning)
                        archive.extractall(str(extracted))
                releases[name] = extracted / release_name
            release = releases["app1"]
            platform_release = releases["platform"]
            identity_release = releases["identity"]
            # The operator guide is delivered inside every component release.
            self.assertEqual(
                (platform_release / "docs/PRODUCTION-INSTALL.md").read_text(),
                "# Operator guide\n",
            )
            self.assertEqual(
                (platform_release / "docs/PFX-CREDENTIALS.md").read_text(),
                "# PFX guide\n",
            )
            wrapper_bytes = (source / "deploy.sh").read_bytes()
            self.assertFalse(list(source.rglob("__pycache__")))
            self.assertFalse(list(source.rglob("*.pyc")))
            shutil.rmtree(source)
            relocated = root / "offline-releases"
            extracted.rename(relocated)
            extracted = relocated
            release = relocated / release.name
            platform_release = relocated / platform_release.name
            identity_release = relocated / identity_release.name
            for folder in (release, platform_release, identity_release):
                self.assertFalse((folder / "deploy").exists())
                self.assertEqual((folder / "deploy.sh").read_bytes(), wrapper_bytes)
                self.assertEqual((folder / "deploy.sh").stat().st_mode & 0o777, 0o755)
                usage = run(folder, "deploy.sh", "--help", expected=0)
                self.assertIn("Usage: ./deploy.sh ", usage.stdout)
            run(platform_release, "deploy.sh", "init-config", "platform")
            run(platform_release, "deploy.sh", "install")
            run(identity_release, "deploy.sh", "init-config", "identity")
            run(identity_release, "deploy.sh", "install")
            run(release, "deploy.sh", "init-config", "app1")
            run(release, "deploy.sh", "validate")
            # Persistent settings override deliberately different release defaults.
            config = state / "app1/config.yaml"
            config_before = config.read_bytes()
            (release / "components/app1/config.defaults.yaml").write_text(
                "PUBLIC_ORIGIN: https://changed.test:443\nHTTPS_PORT: 443\n"
            )
            run(release, "deploy.sh", "install")
            self.assertEqual(config.read_bytes(), config_before)
            self.assertIn("fixture.test", (state / "platform/config.yaml").read_text())
            self.assertEqual((state / "installed/app1").read_text(), version + "\n1\n")
            # Status works from any same-product release, without usable config.
            config.write_text("invalid: [\n")
            report = json.loads(
                run(platform_release, "deploy.sh", "status", "--json").stdout
            )
            self.assertEqual(report["product"], "myproduct")
            self.assertEqual(
                {row["name"]: row["version"] for row in report["components"]},
                {
                    "platform": platform_version,
                    "identity": identity_version,
                    "app1": version,
                },
            )
            self.assertTrue(
                all(
                    row["complete"] and row["state"] == "active"
                    for row in report["components"]
                )
            )
            config.write_bytes(config_before)
            run(release, "deploy.sh", "uninstall")
            for folder in (extracted,):
                self.assertFalse(list(folder.rglob("__pycache__")))
                self.assertFalse(list(folder.rglob("*.pyc")))
            self.assertFalse((state / "installed/app1").exists())
            self.assertTrue((state / "installed/platform").exists())
            self.assertEqual(config.read_bytes(), config_before)
            calls = [json.loads(line) for line in commands.read_text().splitlines()]
            loads = [
                args
                for args in calls
                if args[:3] == ["podman", "pull", "--quiet"]
                and args[3].startswith(f"oci:{release}/images:")
            ]
            self.assertTrue(loads)
            self.assertEqual(
                sorted(path.name for path in caller.iterdir()), ["config.yaml"]
            )
            self.assertEqual((caller / "config.yaml").read_bytes(), before)
            # Only the bootstrap file is in the login home; the unknown,
            # command-like setting was never executed.
            self.assertEqual(
                sorted(str(path.relative_to(home)) for path in home.rglob("*")),
                [".myproduct", ".myproduct/myproduct.env"],
            )
            self.assertFalse((root / "executed").exists())
            self.assertTrue(
                (
                    install / "config/containers/systemd/myproduct-platform.kube"
                ).is_file()
            )
            storage = [
                json.loads(line)
                for line in (root / "commands.jsonl.storage").read_text().splitlines()
            ]
            # Bundle building keeps the storage of the user who builds; every
            # production Podman command uses the installation storage.
            self.assertIn(
                [
                    loads[0],
                    str(install / "storage"),
                    str(install / "config"),
                ],
                storage,
            )
            built_with = tuple(
                build_paths.get(name) for name in ("XDG_DATA_HOME", "XDG_CONFIG_HOME")
            )
            self.assertIn("push", [args[1] for args, _, _ in storage])
            for args, data, config_home in storage:
                if args[0] != "podman":
                    continue
                if args[1] == "push":
                    self.assertEqual((data, config_home), built_with, args)
                else:
                    self.assertEqual(
                        (data, config_home),
                        (str(install / "storage"), str(install / "config")),
                        args,
                    )
