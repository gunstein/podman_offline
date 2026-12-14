"""Dev without component VERSION files; a production build needs some (backlogs 89, 95.2).

Dev reads a component's VERSION only for @@COMPONENT_VERSION@@; a production
build needs an effective version (--version, else VERSION) for each built
component and each direct dependency of one, and resolves only the built
components' images.
"""

import copy
import os
import shutil
import subprocess
import tarfile
from unittest import mock

import bundle
import yaml
from deployment import catalog, common, deploy, validation

from helpers.product_fixture import RENAMED, ProductFixture, pod

REAL_RUN = subprocess.run  # The fixture records subprocess.run.
# What dev registers for PRODUCT, written out here: routes for every
# component with route.conf, clients for the two client.yaml apps.
REGISTRATIONS = [
    "clients/inventory/client.crt",
    "clients/inventory/client.json",
    "clients/orders/client.crt",
    "clients/orders/client.json",
    "routes/inventory.conf",
    "routes/login-service.conf",
    "routes/manual.conf",
    "routes/orders.conf",
]

# The renamed product, plus a component whose image comes from config/images.yaml.
PRODUCT = dict(
    copy.deepcopy(RENAMED),
    feeds={"manifests": [pod("feeds-job", "@@REGISTRY@@/team/feeds:@@FEEDS_TAG@@")]},
)
VARIABLES = "REGISTRY: registry.example.test\nFEEDS_TAG: '2.1.0-rc.1'\n"


class DevVersionTests(ProductFixture):
    def setUp(self):
        super().setUp()
        self.write_product(PRODUCT)
        (self.source / "config").mkdir(exist_ok=True)
        (self.source / "config/images.yaml").write_text(VARIABLES)
        # Listed with every dependent before the gateway and Identity.
        self.write_catalog(
            list(reversed(list(PRODUCT))), gateway="gateway", identity="login-service"
        )
        self.provide_credentials(PRODUCT, common.BUILD / "dev")

    def version(self, name):
        return self.source / "components" / name / "VERSION"

    def dev_output(self):
        """validate and prepare, then what prepare wrote."""
        validation.validate()
        deploy.prepare()
        dev = common.BUILD / "dev"
        registrations = {
            str(path.relative_to(dev)): path.read_bytes()
            for role in catalog.ROLES
            for path in sorted((dev / role).rglob("*"))
            if path.is_file()
        }
        return (common.BUILD / "install.yaml").read_text(), registrations

    def test_dev_without_version_files_is_the_same_as_with_them(self):
        with_versions = self.dev_output()
        self.assertEqual(sorted(with_versions[1]), REGISTRATIONS)
        self.assertIn("registry.example.test/team/feeds:2.1.0-rc.1", with_versions[0])
        # Mixed: only some components without VERSION; then none.
        for name in ("orders", "feeds"):
            self.version(name).unlink()
        self.assertEqual(self.dev_output(), with_versions)
        for name in PRODUCT:
            if self.version(name).exists():
                self.version(name).unlink()
        self.assertEqual(self.dev_output(), with_versions)
        known, settings, _ = deploy.dev_settings()
        order = list(known)
        self.assertEqual(order[0], "gateway")
        for app in ("orders", "inventory"):
            self.assertLess(order.index("login-service"), order.index(app))
        for name in PRODUCT:
            self.assertEqual(settings[name]["PUBLIC_ORIGIN"], "https://shop.test:9443")
            self.assertEqual(settings[name]["HTTPS_PORT"], 9443)

    def test_a_needed_missing_version_stops_the_commands(self):
        """./deploy.sh validate and prepare: the message, no traceback, no output."""
        manifest = self.source / "components/feeds/manifests/10-resources.yaml"
        manifest.write_text(
            yaml.safe_dump(
                pod("feeds-job", "@@REGISTRY@@/team/feeds:@@COMPONENT_VERSION@@")
            )
        )
        self.version("feeds").unlink()
        for command in ("validate", "prepare"):
            with self.subTest(command=command):
                result = REAL_RUN(
                    ["bash", str(self.source / "deploy.sh"), command],
                    stdout=subprocess.PIPE,
                    stderr=subprocess.PIPE,
                    universal_newlines=True,
                    check=False,
                )
                self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
                self.assertTrue(result.stderr.startswith("ERROR: "), result.stderr)
                self.assertIn(
                    f"{manifest}: container 'main' of component feeds uses @@COMPONENT_VERSION@@, "
                    "but components/feeds/VERSION is missing; give it one version "
                    "such as 1.2.3 or 1.2.3-rc.1, or use an explicit image tag",
                    result.stderr,
                )
                self.assertNotIn("Traceback", result.stderr)
                self.assertFalse((self.source / "build/install.yaml").exists())

    def test_an_unused_version_file_is_not_read_in_dev(self):
        """D1: an invalid or linked VERSION nothing uses is ignored."""
        with_versions = self.dev_output()
        self.version("orders").write_text("01.2.3\n")
        self.version("manual").unlink()
        os.symlink(str(self.source / "README.md"), str(self.version("manual")))
        self.assertEqual(self.dev_output(), with_versions)

    def test_the_credentials_preflight_needs_no_version_file(self):
        """dev/demo-credentials.sh's checks before it issues anything."""
        for name in PRODUCT:
            self.version(name).unlink()
        known, settings, env_overrides = deploy.dev_settings()
        deploy.check_dev_components(known, settings, env_overrides)
        self.assertEqual(settings["gateway"]["PUBLIC_ORIGIN"], "https://shop.test:9443")

    def bundled_descriptor(self, archive):
        with tarfile.open(str(archive)) as tar:
            member = next(
                m for m in tar.getmembers() if m.name.endswith("/bundle.yaml")
            )
            stream = tar.extractfile(member)
            assert stream is not None
            return yaml.safe_load(stream.read())

    def test_a_built_component_and_its_dependencies_need_versions(self):
        dist, stage = self.source / "dist", self.source / "build/bundle"
        self.version("login-service").unlink()
        for selected in ([], ["orders"]):
            with self.subTest(selected=selected):
                with self.assertRaisesRegex(
                    common.DeployError,
                    "Component login-service needs a version, but components/"
                    "login-service/VERSION is missing; .*--version "
                    "login-service=<version>",
                ):
                    bundle.build(selected, build=1, git_hash="abc1234")
                self.assertFalse(dist.exists())
                self.assertFalse(stage.exists())
                self.process.assert_not_called()  # No podman command.
        # A valid --version is the effective version whatever the file is:
        # orders, built alone, records it in its range for login-service.
        for build, state in enumerate(("missing", "invalid", "dangling"), 1):
            if state == "invalid":
                self.version("login-service").write_text("01.2.3\n")
            if state == "dangling":
                self.version("login-service").unlink()
                os.symlink(
                    str(self.source / "gone"), str(self.version("login-service"))
                )
            with self.subTest(state=state):
                (archive,) = bundle.build(
                    ["orders"],
                    build=build,
                    versions={"login-service": "3.0.0-rc.1"},
                    git_hash="abc1234",
                )
                descriptor = self.bundled_descriptor(archive)
                self.assertEqual(
                    descriptor["requires"]["login-service"],
                    {"min": "3.0.0-rc.1", "before": "4.0.0"},
                )
                self.assertEqual(
                    (descriptor["version"], descriptor["build"]), ("1.0.0", build)
                )
        self.version("login-service").unlink()
        self.version("login-service").write_text("1.0.0\n")
        with self.assertRaisesRegex(
            common.DeployError, "--version login-service: Invalid"
        ):
            bundle.build(
                ["orders"],
                build=9,
                versions={"login-service": "3.0"},
                git_hash="abc1234",
            )

    def unrelated_without_versions_or_variables(self):
        """manual, inventory and feeds: no VERSION, unset image variables."""
        for name in ("manual", "inventory", "feeds"):
            self.version(name).unlink()
            manifest = self.source / "components" / name / "manifests/10-resources.yaml"
            manifest.write_text(
                yaml.safe_dump(pod(name + "-job", "@@$" + name.upper() + "_IMAGE@@"))
            )

    def test_a_partial_build_ignores_unrelated_components(self):
        """Backlog 95.2: neither versions nor image variables of other components."""
        self.unrelated_without_versions_or_variables()
        with mock.patch.object(common, "ENVIRON", {}):
            (archive,) = bundle.build(["orders"], build=1, git_hash="abc1234")
        descriptor = self.bundled_descriptor(archive)
        self.assertEqual(
            (descriptor["name"], descriptor["version"], sorted(descriptor["requires"])),
            ("orders", "1.0.0", ["gateway", "login-service"]),
        )
        self.assertEqual(
            descriptor["requires"]["login-service"], {"min": "1.0.0", "before": "2.0.0"}
        )
        # A full build still needs every component's version.
        with mock.patch.object(common, "ENVIRON", {}), self.assertRaisesRegex(
            common.DeployError, "Component (feeds|inventory|manual) needs a version"
        ):
            bundle.build(build=2, git_hash="abc1234")

    def test_a_partial_build_resolves_only_the_built_components_images(self):
        """A direct dependency's own image variables are not needed."""
        manifest = self.source / "components/login-service/manifests/10-resources.yaml"
        manifest.write_text(
            yaml.safe_dump(pod("login-service-server", "@@$LOGIN_IMAGE@@"))
        )
        with mock.patch.object(common, "ENVIRON", {}):
            (archive,) = bundle.build(["orders"], build=1, git_hash="abc1234")
        self.assertEqual(self.bundled_descriptor(archive)["name"], "orders")
        # Built itself, the variable is needed, before any Podman command.
        self.process.reset_mock()
        with mock.patch.object(common, "ENVIRON", {}), self.assertRaisesRegex(
            bundle.BundleError, "LOGIN_IMAGE"
        ):
            bundle.build(["login-service"], build=1, git_hash="abc1234")
        self.process.assert_not_called()

    def assert_the_last_built_component_stops_the_build(self, documents, message):
        """feeds is built first (catalog order), orders last; nothing is written."""
        # Each case starts without output, also after an earlier case failed.
        for directory in ("dist", "build/bundle"):
            shutil.rmtree(str(self.source / directory), ignore_errors=True)
        orders = self.source / "components/orders/manifests"
        for path in orders.glob("*.yaml"):
            path.unlink()
        (orders / "10-resources.yaml").write_text(yaml.safe_dump_all(documents))
        self.process.reset_mock()
        with mock.patch.object(common, "ENVIRON", {}), self.assertRaisesRegex(
            (bundle.BundleError, common.DeployError), message
        ):
            bundle.build(["feeds", "orders"], build=1, git_hash="abc1234")
        self.process.assert_not_called()
        self.assertFalse((self.source / "dist").exists())
        self.assertFalse((self.source / "build/bundle").exists())

    def test_the_last_built_components_images_are_checked_before_any_output(self):
        """Each built component's own images, before the first pull or bundle."""
        self.unrelated_without_versions_or_variables()
        self.version("feeds").write_text("2.1.0\n")
        feeds = self.source / "components/feeds/manifests/10-resources.yaml"
        feeds.write_text(yaml.safe_dump(pod("feeds-job", "registry.example.test/f:1")))
        for documents, message in (
            ([pod("orders-web", "@@$ORDERS_IMAGE@@")], "ORDERS_IMAGE"),
            (
                [
                    {
                        "apiVersion": "v1",
                        "kind": "ConfigMap",
                        "metadata": {"name": "orders-settings"},
                        "data": {"A": "b"},
                    }
                ],
                "No images found",
            ),
            (
                [pod("orders-web", "https://registry.example.test/team/orders:1")],
                "has a URL scheme",
            ),
        ):
            with self.subTest(message=message):
                self.assert_the_last_built_component_stops_the_build(documents, message)

    def test_image_variables_of_unbuilt_components_need_no_export(self):
        """config/images.yaml may name exported variables; only used ones are read."""
        (self.source / "config/images.yaml").write_text(
            VARIABLES
            + "LOGIN_IMAGE: '@@$LOGIN_IMAGE_OVERRIDE@@'\n"
            + "INVENTORY_IMAGE: '@@$INVENTORY_IMAGE_OVERRIDE@@'\n"
        )
        for name, image in (
            ("login-service", "@@LOGIN_IMAGE@@"),  # A direct dependency of orders.
            ("inventory", "@@INVENTORY_IMAGE@@"),  # Unrelated to orders.
        ):
            manifest = self.source / "components" / name / "manifests/10-resources.yaml"
            manifest.write_text(yaml.safe_dump(pod(name + "-server", image)))
        with mock.patch.object(common, "ENVIRON", {}):
            (archive,) = bundle.build(["orders"], build=1, git_hash="abc1234")
            self.assertEqual(self.bundled_descriptor(archive)["name"], "orders")
            self.process.reset_mock()
            with self.assertRaisesRegex(
                bundle.BundleError,
                "config/images.yaml: LOGIN_IMAGE: environment variable "
                "LOGIN_IMAGE_OVERRIDE is not set",
            ):
                bundle.build(["login-service"], build=1, git_hash="abc1234")
            self.process.assert_not_called()
        # Exported, it is resolved once into the bundled manifest.
        environ = {"LOGIN_IMAGE_OVERRIDE": "registry.example.test/login:7"}
        with mock.patch.object(common, "ENVIRON", environ):
            (archive,) = bundle.build(["login-service"], build=1, git_hash="abc1234")
        with tarfile.open(str(archive)) as tar:
            member = next(
                m
                for m in tar.getmembers()
                if m.name.endswith(
                    "components/login-service/manifests/10-resources.yaml"
                )
            )
            stream = tar.extractfile(member)
            assert stream is not None
            self.assertIn("registry.example.test/login:7", stream.read().decode())

    def test_a_given_version_of_an_unrelated_component_is_checked(self):
        """Decision 6: accepted when valid, refused when invalid or unknown."""
        self.unrelated_without_versions_or_variables()
        with mock.patch.object(common, "ENVIRON", {}):
            (archive,) = bundle.build(
                ["orders"],
                build=1,
                versions={"manual": "2.0.0", "orders": "1.4.0"},
                git_hash="abc1234",
            )
            self.assertEqual(self.bundled_descriptor(archive)["version"], "1.4.0")
            for versions, message in (
                ({"manual": "2.0"}, "--version manual: Invalid"),
                ({"reports": "1.0.0"}, "--version reports: not a component"),
            ):
                with self.subTest(versions=versions), self.assertRaisesRegex(
                    common.DeployError, message
                ):
                    bundle.build(
                        ["orders"], build=2, versions=versions, git_hash="abc1234"
                    )
