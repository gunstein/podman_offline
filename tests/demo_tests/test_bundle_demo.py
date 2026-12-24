"""Build real bundle archives with only the Podman subprocess stubbed."""

import os
import re
import shutil
import tarfile
import unittest
from pathlib import Path
from unittest import mock

import bundle
import yaml
from deployment import catalog, common

from demo_tests.demo_fixture import copy_image_variables
from helpers.bundle_fixture import BundleFixture
from helpers.version_fixture import write_version


class DemoBundleTests(BundleFixture):
    def test_actual_platform_bundle_ships_yaml_proxy_and_stock_image(
        self,
    ):
        repo = Path(__file__).resolve().parents[2]
        self.write(
            "bundles.yaml",
            "product: myproduct\ngateway: platform\ncomponents: [platform]\n",
        )
        shutil.copytree(repo / "components/platform", self.root / "components/platform")
        copy_image_variables(self.root)
        write_version(self.root / "components/platform", "1.2.4")
        bundle.build(build=1, git_hash="abc1234")
        image = "docker.io/library/nginx:1.28-alpine"
        self.assertEqual(
            self.process.call_args_list[0].args[0],
            ["podman", "pull", "--policy=always", image],
        )
        self.assertEqual(self.process.call_args_list[1].args[0][-1], image)
        path = self.release_rpm("myproduct-platform-1.2.4-1")
        with tarfile.open(str(path)) as archive:
            prefix = "myproduct-platform-1.2.4-1/"
            images = archive.extractfile(prefix + "images/images.txt")
            assert images is not None
            with images:
                self.assertEqual(images.read().decode().splitlines(), [image])
            for filename in ("20-proxy-config.yaml", "80-proxy.yaml"):
                self.assertIn(
                    prefix + "components/platform/manifests/" + filename,
                    archive.getnames(),
                )
            self.assertFalse(any("apps/proxy" in name for name in archive.getnames()))

    def test_actual_app1_bundle_includes_init_image_once_and_retains_init_command(self):
        repo = Path(__file__).resolve().parents[2]
        # Only the app1 manifests matter here, so the catalog has no registrations.
        self.write("bundles.yaml", "product: myproduct\ncomponents: [app1]\n")
        shutil.copytree(repo / "components/app1", self.root / "components/app1")
        copy_image_variables(self.root)
        for name in ("route.conf", "client.yaml"):
            (self.root / "components/app1" / name).unlink()
        # Without Identity in the catalog, app1 cannot name its audit key.
        defaults = self.root / "components/app1/config.defaults.yaml"
        defaults.write_text(
            "".join(
                line
                for line in defaults.read_text().splitlines(True)
                if "@@sha256:" not in line
            )
        )
        write_version(self.root / "components/app1", "1.2.3")
        bundle.build(build=1, git_hash="abc1234")
        image = "localhost/demo-todo-backend:0.2.2"
        with tarfile.open(str(self.release_rpm("myproduct-app1-1.2.3-1"))) as archive:
            prefix = "myproduct-app1-1.2.3-1/"
            image_list = archive.extractfile(prefix + "images/images.txt")
            assert image_list is not None
            with image_list:
                self.assertEqual(
                    image_list.read().decode().splitlines().count(image), 1
                )
            manifest = archive.extractfile(
                prefix + "components/app1/manifests/60-todo.yaml"
            )
            assert manifest is not None
            with manifest:
                pod = yaml.safe_load(manifest.read())
            init = pod["spec"]["initContainers"][0]
            self.assertEqual(init["image"], image)
            self.assertEqual(init["command"], ["python", "/app/schema.py"])
            self.assertEqual(init["imagePullPolicy"], "Never")
        save = next(
            call.args[0]
            for call in self.process.call_args_list
            if call.args[0][1] == "save"
        )
        self.assertEqual(save.count(image), 1)


class ReleaseDocumentTests(BundleFixture):
    """Every relative link in a shipped operator document resolves in the release."""

    def test_shipped_documents_link_only_to_shipped_files(self):
        repo = Path(__file__).resolve().parents[2]
        shipped = {Path(name) for name in bundle.RELEASE_DOCS} | {Path("README.md")}
        for name in bundle.RELEASE_DOCS:
            text = (repo / name).read_text()
            for link in re.findall(r"\]\(([^)\s]+)\)", text):
                target = link.split("#", 1)[0]
                if not target or re.match(r"[a-z]+:", target):
                    continue
                resolved = Path(os.path.normpath(str(Path(name).parent / target)))
                with self.subTest(document=name, link=link):
                    self.assertIn(resolved, shipped)


# The demo's expected ranges and images, written out by hand from a known
# build, never computed with the resolver under test.
PLATFORM_RANGE = {"min": "0.4.14", "before": "0.5.0"}
IDENTITY_RANGE = {"min": "0.4.16", "before": "0.5.0"}
TODO_IMAGES = [
    "localhost/demo-postgres:17.11",
    "localhost/demo-todo-backend:0.2.2",
    "localhost/demo-todo-frontend:0.2.0",
]
DEMO_RELEASES = {
    "platform": ("0.4.14", {}, ["docker.io/library/nginx:1.28-alpine"]),
    "identity": (
        "0.4.16",
        {"platform": PLATFORM_RANGE},
        ["localhost/demo-identity:0.4.16", "localhost/demo-postgres:17.11"],
    ),
    "app1": (
        "0.4.13",
        {"platform": PLATFORM_RANGE, "identity": IDENTITY_RANGE},
        TODO_IMAGES,
    ),
    "app2": (
        "0.4.13",
        {"platform": PLATFORM_RANGE, "identity": IDENTITY_RANGE},
        TODO_IMAGES,
    ),
    "app3": (
        "0.1.3",
        {"platform": PLATFORM_RANGE, "identity": IDENTITY_RANGE},
        [
            "localhost/demo-whoami-backend:0.1.1",
            "localhost/demo-whoami-frontend:0.1.0",
        ],
    ),
    "help": ("0.4.13", {"platform": PLATFORM_RANGE}, ["localhost/demo-help:0.4.13"]),
}


class DemoVersionTests(unittest.TestCase):
    def test_the_demo_resolves_as_before_the_move_to_component_yaml(self):
        repo = Path(__file__).resolve().parents[2]
        self.assertEqual(list((repo / "components").glob("*/VERSION")), [])
        with mock.patch.object(common, "ENVIRON", {}), mock.patch.object(
            bundle, "ROOT", repo
        ):
            descriptors = catalog.source_descriptors(repo)
            self.assertEqual(list(descriptors), list(DEMO_RELEASES))
            for name, (version, requires, images) in DEMO_RELEASES.items():
                with self.subTest(component=name):
                    descriptor = descriptors[name]
                    self.assertEqual(descriptor["version"], version)
                    self.assertEqual(descriptor["requires"], requires)
                    self.assertEqual(
                        bundle.manifest_images(versions={name: version}), images
                    )
