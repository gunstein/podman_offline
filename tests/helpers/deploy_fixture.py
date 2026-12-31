"""Isolated renderer/installer tests; no Podman, systemd, root or network."""

import contextlib
import io
import os
import stat
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import yaml
from deployment import common, health, layout, output
from deployment import render as rendering


def document(kind, name, **values):
    result = {"apiVersion": "v1", "kind": kind, "metadata": {"name": name}}
    result.update(values)
    return result


# Dev prepare's one read-only snapshot of the user's pods.
POD_LISTING = ["podman", "pod", "ps", "--format", "json"]


REAL_RUN = subprocess.run


def no_pods(arguments, **kwargs):
    """An empty `podman pod ps` and a stopped unit; mock.DEFAULT for anything else.

    openssl really runs: it only reads and writes the fixture's own files.
    """
    if arguments[0] == "openssl":
        return REAL_RUN(arguments, **kwargs)
    if list(map(str, arguments)) == POD_LISTING:
        return subprocess.CompletedProcess(arguments, 0, b"[]\n", b"")
    if arguments[:3] == ["podman", "pod", "ps"]:  # the names, as text
        return subprocess.CompletedProcess(arguments, 0, "", "")
    if arguments[:3] == ["systemctl", "--user", "show"]:
        return subprocess.CompletedProcess(arguments, 0, "ActiveState=inactive\n", "")
    return mock.DEFAULT


class DeployFixture(unittest.TestCase):
    def setUp(self):
        self.stack = contextlib.ExitStack()
        self.addCleanup(self.stack.close)
        self.root = Path(self.stack.enter_context(tempfile.TemporaryDirectory()))
        self.stack.enter_context(mock.patch.dict(os.environ))
        paths = {
            "HOME": self.root / "home",
            # Production state shares the fixture home; layout.select is
            # replaced below and tested separately (test_layout.py).
            "STATE": self.root / "home",
            "ROOT": self.root,
            "BUILD": self.root / "build",
            "QUADLET_TEMPLATE": self.root / "quadlet/template.kube",
            "QUADLET_DIR": self.root / "home/.config/containers/systemd",
        }
        for name, path in paths.items():
            self.stack.enter_context(mock.patch.object(common, name, path))
        for name in ("select", "select_state"):
            self.stack.enter_context(
                mock.patch.object(layout, name, return_value=self.root / "install")
            )
        self.stack.enter_context(mock.patch.object(layout, "check_user_manager"))
        self.process = self.stack.enter_context(mock.patch.object(subprocess, "run"))
        # Dev prepare lists the user's pods first: none here.
        # Every other command gets return_value, as a test may set it.
        self.process.side_effect = no_pods
        # Containers report healthy unless a test says otherwise.
        self.container_state = self.stack.enter_context(
            mock.patch.object(
                health, "container_state", return_value=("running", "healthy")
            )
        )
        self.euid = self.stack.enter_context(
            mock.patch.object(os, "geteuid", return_value=1000)
        )
        runtime = Path("/run/user/1000")
        original_is_dir = Path.is_dir
        self.stack.enter_context(
            mock.patch.object(
                Path,
                "is_dir",
                lambda path: True if path == runtime else original_is_dir(path),
            )
        )
        self.stack.enter_context(
            mock.patch.dict(
                os.environ,
                {"XDG_RUNTIME_DIR": str(runtime), "HOME": str(self.root / "home")},
            )
        )
        # The environment guard is tested separately. Keep staging inside the
        # fixture, even on machines without the synthetic runtime directory.
        temporary_directory = tempfile.TemporaryDirectory

        def staging(*args, **kwargs):
            if kwargs.get("dir") == str(runtime):
                kwargs["dir"] = str(self.root)
            return temporary_directory(*args, **kwargs)

        self.stack.enter_context(
            mock.patch.object(tempfile, "TemporaryDirectory", side_effect=staging)
        )
        # Logging configuration is global: no host journal, and reset after.
        self.stack.enter_context(
            mock.patch.object(output, "SYSLOG", str(self.root / "no-journal"))
        )
        self.addCleanup(output.configure)
        self.stdout = self.stack.enter_context(
            contextlib.redirect_stdout(io.StringIO())
        )
        self.stderr = self.stack.enter_context(
            contextlib.redirect_stderr(io.StringIO())
        )
        (self.root / "manifests").mkdir()
        # Render-level tests use manifests/ and config.yaml directly; the
        # catalog gives them the product name that Quadlet checks need.
        self.write("bundles.yaml", "product: myproduct\ncomponents: [app]\n")
        self.write("quadlet/template.kube", "[Kube]\nYaml=@@UNIT_NAME@@.yaml\n")
        self.write(
            "quadlet/template.network", "[Network]\nNetworkName=@@PRODUCT_NAME@@\n"
        )
        self.config = {"HTTPS_PORT": 8443, "HOSTNAME": "example.test"}
        self.write_config()

    def write(self, name, contents: object = b"test\n", mode=0o644):
        path = self.root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        if isinstance(contents, str):
            contents = contents.encode("utf-8")
        assert isinstance(contents, bytes)
        path.write_bytes(contents)
        path.chmod(mode)
        return path

    def write_config(self):
        self.write("config.yaml", yaml.safe_dump(self.config))

    def manifest(self, docs, name="10-pod.yaml"):
        return self.write("manifests/" + name, yaml.safe_dump_all(docs))

    def file_config(self, group, spec):
        """Build source declarations from the tests' shorthand path specifications."""
        self.config[group] = (
            {
                name: [
                    {"path": value} if isinstance(value, str) else value
                    for value in sources
                ]
                if isinstance(sources, list)
                else sources
                for name, sources in spec.items()
            }
            if isinstance(spec, dict)
            else spec
        )
        self.write_config()
        return rendering.load_file_group(self.config, group, self.root)

    def volume_fixture(self):
        self.write("files/message.txt", "hello\n", 0o600)
        self.file_config("VOLUME_FILES", {"uploads": ["files/message.txt"]})
        self.manifest(
            [
                document(
                    "Pod",
                    "app",
                    spec={
                        "volumes": [
                            {
                                "name": "uploads",
                                "persistentVolumeClaim": {"claimName": "uploads"},
                            }
                        ]
                    },
                )
            ]
        )

    def assert_only_pod_listing(self, prepares=1):
        """The host commands were one read-only pod listing per dev prepare."""
        calls = [list(map(str, call[0][0])) for call in self.process.call_args_list]
        calls = [call for call in calls if call[0] != "openssl"]
        self.assertEqual(calls, [POD_LISTING] * prepares)

    def mode(self, path):
        return stat.S_IMODE(path.stat().st_mode)
