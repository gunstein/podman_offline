"""Build real releases and stand-in RPMs with Podman and rpmbuild stubbed."""

import contextlib
import io
import os
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import bundle
import rpms
import yaml

from helpers.catalog_fixture import DEMO_COMPONENTS
from helpers.product_fixture import copied_image, stand_in_rpmbuild, write_image
from helpers.version_fixture import write_version


def tree(archive):
    """The release directory in an RPM's tar, with its slash."""
    return archive.getnames()[0].split("/")[0] + "/"


class BundleFixture(unittest.TestCase):
    def setUp(self):
        self.stack = contextlib.ExitStack()
        self.addCleanup(self.stack.close)
        self.root = Path(self.stack.enter_context(tempfile.TemporaryDirectory()))
        # The build's check of its commands finds these stand-ins last on PATH;
        # command() stands in for the commands themselves.
        bin_directory = self.root / "stand-in-bin"
        bin_directory.mkdir()
        for name in ("podman", "rpmbuild", "skopeo"):
            (bin_directory / name).write_text("#!/bin/sh\nexit 1\n")
            (bin_directory / name).chmod(0o755)
        path = os.environ.get("PATH", "") + os.pathsep + str(bin_directory)
        self.stack.enter_context(mock.patch.dict(os.environ, PATH=path))
        self.stack.enter_context(
            mock.patch.multiple(
                bundle,
                ROOT=self.root,
                STAGE=self.root / "build/bundle",
                DIST=self.root / "dist",
            )
        )
        self.output = self.stack.enter_context(
            contextlib.redirect_stdout(io.StringIO())
        )
        self.errors = self.stack.enter_context(
            contextlib.redirect_stderr(io.StringIO())
        )
        self.process = self.stack.enter_context(
            mock.patch.object(subprocess, "run", side_effect=self.command)
        )
        # A one-component product: bundles.yaml lists only app.
        for name, text in {
            "bundles.yaml": "product: myproduct\ncomponents: [app]\n",
            "components/app/component.yaml": "version: '1.2.3'\n",
            "deploy.sh": '#!/bin/sh\nexec python3 -B -m deployment "$@"\n',
            "deployment/__init__.py": "",
            "deployment/__main__.py": "print('test fixture')\n",
            "README.md": "Test fixture only\n",
            "dev/generate-certificates.sh": "#!/bin/sh\nexit 0\n",
            "scripts/prepare-host.sh": "#!/bin/sh\nexit 0\n",
            "dev/dev.sh": "#!/bin/sh\nexit 0\n",
            "dev/build-images.sh": "#!/bin/sh\nexit 0\n",
            "dev/smoke-test.py": "print('dev only')\n",
            "quadlet/template.kube": "[Kube]\nYaml=@@UNIT_NAME@@.yaml\n",
            "quadlet/template.network": "[Network]\nNetworkName=@@PRODUCT_NAME@@\n",
            "components/app/manifests/app.yaml": "kind: Pod\nspec:\n  initContainers:\n  - image: localhost/init:1\n  containers:\n  - name: app\n    image: localhost/app:1\n    imagePullPolicy: Never\n",
        }.items():
            self.write(name, text)
        # The tools RPM every component build delivers with its releases.
        self.write("tools/VERSION", "1.0.0\n")
        for source in rpms.TOOLS_FILES.values():
            if not (self.root / source).exists():
                self.write(source, "# tools fixture\n")

    def write(self, name, text):
        path = self.root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
        return path

    def command(self, args, check, **kwargs):
        """Stand in for rpmbuild and for the commands that copy an image."""
        self.assertTrue(check)
        if args[:1] == ["rpmbuild"]:
            stand_in_rpmbuild(args)
            return
        image = copied_image(args)
        assert image is not None, args
        write_image(Path(kwargs["cwd"], "images"), image, image)

    def copied(self):
        """The images the build copied into releases, in order."""
        commands = [call[0][0] for call in self.process.call_args_list]
        return [image for image in map(copied_image, commands) if image]

    def release_rpm(self, release):
        """The one RPM of <product>-<component>-<version>-<build>: a tar (stand_in_rpmbuild)."""
        (rpm,) = (bundle.DIST / "rpm").glob(release + "-*.noarch.rpm")
        return rpm

    def archive_bytes(self, archive, name):
        stream = archive.extractfile(tree(archive) + name)
        self.assertIsNotNone(stream)
        assert stream is not None
        with stream:
            return stream.read()

    def write_component_catalog(self):
        """Write the demo catalog without registrations: no route/client files."""
        self.write(
            "bundles.yaml",
            yaml.safe_dump(
                {
                    "product": "myproduct",
                    "gateway": "platform",
                    "identity": "identity",
                    "components": list(DEMO_COMPONENTS),
                }
            ),
        )
        write_version(self.root / "components/platform", "1.0.0")
        write_version(self.root / "components/identity", "1.1.0")
        for component in ("app1", "app2", "help"):
            write_version(self.root / "components" / component, "1.2.3")
        for component in ("platform", "identity", "app1", "app2", "help"):
            self.write(
                "components/" + component + "/manifests/pod.yaml",
                yaml.safe_dump(
                    {
                        "kind": "Pod",
                        "spec": {
                            "containers": [{"image": "localhost/" + component + ":1"}]
                        },
                    }
                ),
            )
            self.write(
                "components/" + component + "/config.defaults.yaml",
                "HTTPS_PORT: 8443\n",
            )
            self.write(
                "components/" + component + "/config.yaml", "PRIVATE: do-not-bundle\n"
            )
