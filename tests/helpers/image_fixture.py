"""Test manifest-driven dev build and pull helpers with a recording Podman stub."""

import json
import os
import re
import shlex
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[2]
COMMIT = "a1b2c3d4e5f60718293a4b5c6d7e8f9012345678"
CREATED = re.compile(
    r"org\.opencontainers\.image\.created=[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}Z"
)


def demo_build(image, app):
    """The expected build of a demo image: its labels, then the recipe.

    The created label is the build time: checked by CREATED, then replaced
    by "created" in the returned call.
    """
    return [
        "build",
        "--label",
        "org.opencontainers.image.version=" + image.rsplit(":", 1)[1],
        "--label",
        "org.opencontainers.image.revision=" + COMMIT,
        "--label",
        "created",
        "-t",
        image,
        "-f",
        "apps/" + app + "/Containerfile",
        "apps/" + app,
    ]


def with_created(call, test):
    """A recorded build call with its created label checked and replaced."""
    if call[0] != "build":
        return call
    index = call.index("--label", 4) + 1
    test.assertRegex(call[index], CREATED)
    return call[:index] + ["created"] + call[index + 1 :]


class ImageHelperFixture(unittest.TestCase):
    """Exercise the actual shell helpers without Podman, networking or registry credentials."""

    def setUp(self):
        """Copy the helpers into an isolated repo and install a recording Podman executable."""
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name)
        (self.root / "dev").mkdir()
        for name in (
            "bundle.py",
            "dev/build-images.sh",
            "dev/pull-images.sh",
        ):
            shutil.copy2(ROOT / name, self.root / name)
        self.bin = self.root / "bin"
        self.bin.mkdir()
        interpreter = self.bin / "python3"
        interpreter.write_text(
            "#!/bin/sh\nexec " + shlex.quote(sys.executable) + ' "$@"\n'
        )
        interpreter.chmod(0o755)
        stub = self.bin / "podman"
        stub.write_text(
            "#!" + sys.executable + "\n"
            "import json, os, sys\n"
            "with open(os.environ['IMAGE_COMMAND_LOG'], 'a') as stream:\n"
            "    stream.write(json.dumps(sys.argv[1:]) + '\\n')\n"
            "if os.environ.get('FAIL_PULL') and sys.argv[1] == 'pull':\n"
            "    print('private-auth-token', file=sys.stderr)\n"
            "    sys.exit(125)\n"
        )
        stub.chmod(0o755)
        # The checkout's commit for the demo images' revision label (backlog 92).
        git = self.bin / "git"
        git.write_text(
            "#!/bin/sh\n[ \"$*\" = 'rev-parse HEAD' ] && echo " + COMMIT + "\n"
        )
        git.chmod(0o755)
        self.log = self.root / "commands.jsonl"
        shutil.copytree(ROOT / "deployment", self.root / "deployment")
        self.env = dict(
            os.environ,
            PATH=str(self.bin) + os.pathsep + os.environ["PATH"],
            IMAGE_COMMAND_LOG=str(self.log),
        )

    def manifest(self, images):
        """Write a one-component product whose Pod uses the requested image names."""
        (self.root / "bundles.yaml").write_text(
            "product: myproduct\ncomponents: [app]\n"
        )
        component = self.root / "components/app"
        (component / "manifests").mkdir(parents=True)
        (component / "VERSION").write_text("1.0.0\n")
        (component / "manifests/app.yaml").write_text(
            yaml.safe_dump(
                {
                    "kind": "Pod",
                    "spec": {
                        "containers": [
                            {
                                "name": "app" + str(index),
                                "image": image,
                                "imagePullPolicy": "Never",
                            }
                            for index, image in enumerate(images)
                        ]
                    },
                }
            )
        )

    def helper(self, name):
        """Run a copied helper and return its result and recorded Podman arguments."""
        result = subprocess.run(
            ["bash", str(self.root / "dev" / name)],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            universal_newlines=True,
            check=False,
            env=self.env,
        )
        calls = (
            [json.loads(line) for line in self.log.read_text().splitlines()]
            if self.log.exists()
            else []
        )
        return result, calls
