"""Dev without component VERSION files; a production build still needs versions (backlog 89).

Dev reads a component's VERSION only for @@COMPONENT_VERSION@@; a production
build needs an effective version (--version, else VERSION) for every catalog
component, built or not.
"""

import copy
import os

import bundle
from deployment import catalog, common, deploy, validation

from helpers.product_fixture import RENAMED, ProductFixture, pod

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
        order = list(deploy.dev_settings()[0])
        self.assertLess(order.index("gateway"), order.index("login-service"))
        self.assertLess(order.index("login-service"), order.index("orders"))
        # Mixed: only some components without VERSION; then none.
        for name in ("orders", "feeds"):
            self.version(name).unlink()
        self.assertEqual(self.dev_output(), with_versions)
        for name in PRODUCT:
            if self.version(name).exists():
                self.version(name).unlink()
        self.assertEqual(self.dev_output(), with_versions)
        self.assertEqual(list(deploy.dev_settings()[0]), order)
        self.assertIn("registry.example.test/team/feeds:2.1.0-rc.1", with_versions[0])
        self.assertTrue(with_versions[1])  # Routes and clients were registered.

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

    def test_a_production_build_needs_every_components_version(self):
        dist = self.source / "dist"
        self.version("manual").unlink()
        for selected in ([], ["orders"]):
            with self.subTest(selected=selected):
                with self.assertRaisesRegex(
                    common.DeployError,
                    "Component manual needs a version, but components/manual/"
                    "VERSION is missing; .*--version manual=<version>",
                ):
                    bundle.build(selected, build=1, git_hash="abc1234")
                self.assertFalse(dist.exists() and any(dist.iterdir()))
        # A valid --version is the effective version whatever the file is.
        for state in ("missing", "invalid", "dangling"):
            if state == "invalid":
                self.version("manual").write_text("01.2.3\n")
            if state == "dangling":
                self.version("manual").unlink()
                os.symlink(str(self.source / "gone"), str(self.version("manual")))
            with self.subTest(state=state):
                built = bundle.build(
                    ["orders"],
                    build=1 + ["missing", "invalid", "dangling"].index(state),
                    versions={"manual": "3.0.0"},
                    git_hash="abc1234",
                )
                self.assertEqual(len(built), 1)
        self.version("manual").unlink()
        self.version("manual").write_text("1.0.0\n")
        with self.assertRaisesRegex(common.DeployError, "--version manual: Invalid"):
            bundle.build(
                ["orders"], build=9, versions={"manual": "3.0"}, git_hash="abc1234"
            )
