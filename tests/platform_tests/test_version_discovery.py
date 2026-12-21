"""Which external component versions an operation needs, without their values.

catalog.build_version_variables lists {component: NAME} for the components
a build needs a version of (built ones and their direct dependencies) that
no --version gives and whose component.yaml declares version: '@@$NAME@@'.
It is a supported interface for integrations that compute versions (such as
MinVer) before ./build-bundle.sh, so it must agree with what the build
reads and never read a variable's value itself.
"""

import collections.abc
import copy
from unittest import mock

import yaml
from deployment import catalog, common, templates

from helpers.product_fixture import RENAMED, ProductFixture, pod
from helpers.version_fixture import drop_version, write_version

# The renamed product (hyphenated login-service) plus a worker without a
# version whose image comes from exported variables, never a version.
PRODUCT = dict(
    copy.deepcopy(RENAMED),
    feeds={"manifests": [pod("feeds-job", "@@REGISTRY@@/team/feeds:@@$FEEDS_TAG@@")]},
)
# Variable names unrelated to the component IDs: no name is derived.
DECLARED = {
    "gateway": "1.0.0",
    "login-service": "@@$SIGN_IN_RELEASE@@",
    "orders": "@@$SHOP_VERSION@@",
    "inventory": "@@$STOCK_VERSION@@",
    "manual": "2.0.0-rc.1",
}


class TrappedEnvironment(collections.abc.Mapping):
    """An environment whose names can be listed but whose values cannot be read.

    os.environ's membership test reads the value through __getitem__, so a
    plain dict would hide such a read.
    """

    def __init__(self, names):
        self.names = list(names)

    def __getitem__(self, name):
        raise AssertionError(f"the value of {name} was read")

    def __contains__(self, name):
        raise AssertionError(f"the presence of {name} was tested by value")

    def __iter__(self):
        return iter(self.names)

    def __len__(self):
        return len(self.names)


class BuildVersionVariableTests(ProductFixture):
    def setUp(self):
        super().setUp()
        self.product_name = "shop"
        self.write_product(PRODUCT)
        self.write_catalog(list(PRODUCT), gateway="gateway", identity="login-service")
        (self.source / "config").mkdir(exist_ok=True)
        (self.source / "config/images.yaml").write_text(
            "REGISTRY: '@@$REGISTRY_HOST@@'\n"
        )
        for name, version in DECLARED.items():
            self.set_version(name, version)
        drop_version(self.component("feeds"))

    def component(self, name):
        return self.source / "components" / name

    def set_version(self, name, version):
        write_version(self.component(name), version)

    def discover(self, selected=(), versions=None):
        return catalog.build_version_variables(self.source, selected, versions)

    def test_the_needed_external_versions_are_listed_in_catalog_order(self):
        cases = (
            (
                (),
                [
                    ("login-service", "SIGN_IN_RELEASE"),
                    ("orders", "SHOP_VERSION"),
                    ("inventory", "STOCK_VERSION"),
                ],
            ),
            # Built orders and its direct dependencies gateway and login-service.
            (
                ["orders"],
                [("login-service", "SIGN_IN_RELEASE"), ("orders", "SHOP_VERSION")],
            ),
            (["manual"], []),  # A fixed version and a fixed dependency.
            (["feeds"], []),  # No version at all: the build refuses it itself.
        )
        for selected, expected in cases:
            with self.subTest(selected=selected):
                self.assertEqual(list(self.discover(selected).items()), expected)

    def test_an_explicit_version_skips_its_declaration(self):
        # Only the keys count: an invalid --version is the build's to refuse,
        # and one for an unrelated component changes nothing.
        self.set_version("login-service", "@@$1INVALID@@")
        self.assertEqual(
            self.discover(["orders"], {"login-service": "x", "manual": "1.0.0"}),
            {"orders": "SHOP_VERSION"},
        )
        self.assertEqual(
            self.discover(["orders"], {"login-service": "x", "orders": "y"}), {}
        )

    def test_a_dependency_of_a_dependency_is_not_needed(self):
        # login-service depends on gateway; orders on both, inventory on both.
        self.set_version("gateway", "@@$EDGE_VERSION@@")
        self.assertEqual(
            self.discover(["login-service"]),
            {"gateway": "EDGE_VERSION", "login-service": "SIGN_IN_RELEASE"},
        )
        self.assertNotIn("orders", self.discover(["login-service"]))

    def test_only_a_whole_reference_in_the_version_key_is_listed(self):
        # Other forms are the build's to refuse where the version is needed.
        for text in ("1.2.@@$PATCH@@", "@@@@", "@@SHOP_VERSION@@", 3, None, ""):
            self.set_version("orders", text)
            with self.subTest(text=text):
                self.assertNotIn("orders", self.discover(["orders"]))
        drop_version(self.component("orders"))
        self.assertNotIn("orders", self.discover(["orders"]))

    def test_other_environment_references_are_never_versions(self):
        """config/images.yaml, manifests and settings name exported variables too."""
        manifest = self.component("orders") / "manifests/10-resources.yaml"
        text = manifest.read_text().replace("localhost/shop-app:1", "@@$SHOP_IMAGE@@")
        manifest.write_text(text)
        defaults = self.component("orders") / "config.defaults.yaml"
        settings = yaml.safe_load(defaults.read_text())
        settings["DB_USER"] = "@@$SHOP_DB_USER@@"
        defaults.write_text(yaml.safe_dump(settings))
        self.set_version("orders", "4.0.0")
        self.assertEqual(
            self.discover(["orders", "feeds"]), {"login-service": "SIGN_IN_RELEASE"}
        )

    def test_an_invalid_name_is_refused_only_where_the_version_is_needed(self):
        self.set_version("inventory", "@@$1STOCK@@")
        self.assertNotIn("inventory", self.discover(["orders"]))
        for text in ("@@$1STOCK@@", "@@$STOCK@@ @@$PATCH@@"):
            self.set_version("inventory", text)
            with self.subTest(text=text), self.assertRaisesRegex(
                common.DeployError,
                "components/inventory/component.yaml: version: invalid "
                "environment variable in @@\\$",
            ):
                self.discover(["inventory"])

    def test_a_shared_name_is_listed_for_each_component(self):
        self.set_version("orders", "@@$SUITE_VERSION@@")
        self.set_version("inventory", "@@$SUITE_VERSION@@")
        self.assertEqual(
            self.discover(["orders", "inventory"]),
            {
                "login-service": "SIGN_IN_RELEASE",
                "orders": "SUITE_VERSION",
                "inventory": "SUITE_VERSION",
            },
        )

    def test_catalog_and_selection_errors_are_the_builds(self):
        with self.assertRaisesRegex(common.DeployError, "Unknown component billing"):
            self.discover(["billing"])
        (self.component("manual") / "component.yaml").write_text("versions: '1.0.0'\n")
        with self.assertRaisesRegex(
            common.DeployError, "'versions' is not a known key"
        ):
            self.discover(["orders"])

    def test_no_environment_variable_is_read(self):
        names = ["SIGN_IN_RELEASE", "SHOP_VERSION", "REGISTRY_HOST", "FEEDS_TAG"]
        with mock.patch.object(common, "ENVIRON", TrappedEnvironment(names)):
            result = self.discover()
        self.assertEqual(
            sorted(result.values()),
            ["SHOP_VERSION", "SIGN_IN_RELEASE", "STOCK_VERSION"],
        )

    def test_the_build_reads_exactly_the_listed_variables(self):
        """source_descriptors, the build's version reader, agrees with discovery."""
        self.set_version("inventory", "@@$SHOP_VERSION@@")  # One name, two users.
        self.set_version("feeds", "1.0.0")  # A full build needs every version.
        cases = (
            ((), None),
            (["orders"], None),
            (["inventory"], {"login-service": "3.0.0"}),
            (["orders", "inventory"], {"orders": "1.0.0", "manual": "1.0.0"}),
            (["manual"], None),
        )
        for selected, versions in cases:
            with self.subTest(selected=selected, versions=versions):
                expected = self.discover(selected, versions)
                read = []

                def environment_value(name, where, read=read):
                    read.append(name)
                    return "1.2.3"

                with mock.patch.object(
                    templates, "environment_value", side_effect=environment_value
                ):
                    catalog.source_descriptors(self.source, versions, selected)
                self.assertEqual(sorted(read), sorted(expected.values()))
                # Each listed variable unset on its own stops the build.
                for name in set(expected.values()):
                    environ = {other: "1.2.3" for other in expected.values()}
                    del environ[name]
                    with mock.patch.object(
                        common, "ENVIRON", environ
                    ), self.assertRaisesRegex(
                        common.DeployError, f"environment variable {name} is not set"
                    ):
                        catalog.source_descriptors(self.source, versions, selected)
