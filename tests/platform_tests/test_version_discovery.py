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
import io
import subprocess
import sys
from pathlib import Path
from unittest import mock

import bundle
import yaml
from deployment import catalog, common, templates

from helpers.product_fixture import RENAMED, ProductFixture, pod
from helpers.version_fixture import drop_version, write_version

REAL_RUN = subprocess.run  # The fixture records subprocess.run.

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


class DiscoveryFixture(ProductFixture):
    """The product above with its declared versions; no test methods."""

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

    def manifest_path(self, name):
        return self.component(name) / "manifests/10-resources.yaml"


class BuildVersionVariableTests(DiscoveryFixture):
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

    def test_a_selection_can_be_iterated_just_once(self):
        self.assertEqual(
            self.discover(iter(["orders"])),
            {"login-service": "SIGN_IN_RELEASE", "orders": "SHOP_VERSION"},
        )
        self.assertEqual(self.discover(iter(())), self.discover())

    def test_a_dependency_of_a_dependency_is_not_needed(self):
        # The fixture's gateway is also a direct dependency of every component.
        graph = {
            "worker": {"requires": ["login-service"]},
            "login-service": {"requires": ["gateway"]},
            "gateway": {"requires": []},
        }
        self.assertEqual(
            catalog.build_components(graph, ["worker"]),
            (["worker"], {"worker", "login-service"}),
        )

    def test_a_dependency_does_not_pull_in_its_dependents(self):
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
        login = {"login-service": "SIGN_IN_RELEASE"}
        stock = {"inventory": "SHOP_VERSION"}
        cases = (
            ((), None, dict(login, orders="SHOP_VERSION", **stock)),
            (["orders"], None, dict(login, orders="SHOP_VERSION")),
            (["inventory"], {"login-service": "3.0.0"}, stock),
            (
                ["orders", "inventory"],
                {"orders": "1.0.0", "manual": "1.0.0"},
                dict(login, **stock),
            ),
            (["manual"], None, {}),
        )
        for selected, versions, expected in cases:
            with self.subTest(selected=selected, versions=versions):
                self.assertEqual(self.discover(selected, versions), expected)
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


# What resolving the whole catalog needs besides component versions.
BASE_ENVIRON = {"REGISTRY_HOST": "registry.example.test", "FEEDS_TAG": "3.1.0"}


class DevVersionVariableTests(DiscoveryFixture):
    """dev_version_variables against the resolver every dev path uses."""

    def setUp(self):
        super().setUp()
        # orders uses its version directly, login-service through a
        # declaration; inventory's version is used by nothing in dev.
        self.edit(
            "orders", "localhost/shop-app:1", "localhost/shop-app:@@COMPONENT_VERSION@@"
        )
        self.declare("login-service", SIGN_IN_IMAGE="team/login:@@COMPONENT_VERSION@@")
        self.edit("login-service", "localhost/login:1", "localhost/@@SIGN_IN_IMAGE@@")

    def edit(self, name, old, new):
        """Replace an image as written in the component's manifest."""
        manifest = self.manifest_path(name)
        text = manifest.read_text()
        self.assertIn(old, text)
        manifest.write_text(text.replace(old, new))

    def declare(self, name, **images):
        path = self.component(name) / "component.yaml"
        data = yaml.safe_load(path.read_text())
        data.setdefault("images", {}).update(images)
        path.write_text(yaml.safe_dump(data, sort_keys=False))

    def discover(self, environ=None):
        with mock.patch.object(common, "ENVIRON", environ or {}):
            return catalog.dev_version_variables(self.source)

    def resolve(self, environ):
        with mock.patch.object(common, "ENVIRON", dict(BASE_ENVIRON, **environ)):
            return bundle.manifest_images()

    def test_only_versions_an_image_uses_are_listed(self):
        expected = {"login-service": "SIGN_IN_RELEASE", "orders": "SHOP_VERSION"}
        self.assertEqual(self.discover(), expected)
        self.assertEqual(list(self.discover()), ["login-service", "orders"])
        # An unused invalid reference is never interpreted.
        self.set_version("inventory", "@@$1STOCK@@")
        self.assertEqual(self.discover(), expected)
        self.set_version("orders", "@@$1SHOP@@")
        with self.assertRaisesRegex(
            common.DeployError,
            "components/orders/component.yaml: version: invalid environment variable",
        ):
            self.discover()

    def test_an_override_that_replaces_the_only_use_removes_the_need(self):
        # Presence decides, also an empty value; resolution then refuses it.
        for value in ("team/login:dev", ""):
            with self.subTest(value=value):
                self.assertEqual(
                    self.discover({"SIGN_IN_IMAGE_OVERRIDE": value}),
                    {"orders": "SHOP_VERSION"},
                )
        # An override of an undeclared name changes nothing.
        self.assertEqual(
            self.discover({"SHOP_APP_OVERRIDE": "team/shop:dev"}),
            {"login-service": "SIGN_IN_RELEASE", "orders": "SHOP_VERSION"},
        )

    def test_every_remaining_use_counts(self):
        """Two declarations and a direct use in a second manifest."""
        second = self.component("login-service") / "manifests/20-tools.yaml"
        second.write_text(
            yaml.safe_dump(pod("login-tools", "localhost/@@SIGN_IN_TOOLS@@"))
        )
        override = {"SIGN_IN_IMAGE_OVERRIDE": "team/login:dev"}
        for tools, environ, listed in (
            ("team/login-tools:2.0.0", override, False),
            ("team/login-tools:@@COMPONENT_VERSION@@", override, True),
            (
                "team/login-tools:@@COMPONENT_VERSION@@",
                dict(override, SIGN_IN_TOOLS_OVERRIDE="team/login-tools:dev"),
                False,
            ),
        ):
            self.declare("login-service", SIGN_IN_TOOLS=tools)
            with self.subTest(tools=tools, environ=environ):
                self.assertEqual("login-service" in self.discover(environ), listed)
        # A direct use beside overridden declarations still needs the version.
        third = self.component("login-service") / "manifests/30-job.yaml"
        third.write_text(
            yaml.safe_dump(
                pod("login-job", "localhost/login-job:@@COMPONENT_VERSION@@")
            )
        )
        environ = dict(override, SIGN_IN_TOOLS_OVERRIDE="team/login-tools:dev")
        self.assertIn("login-service", self.discover(environ))

    def test_an_init_container_alone_needs_the_version(self):
        documents = list(
            yaml.safe_load_all(self.manifest_path("inventory").read_text())
        )
        for document in documents:
            if document.get("kind") == "Pod":
                document["spec"]["initContainers"] = [
                    {
                        "name": "prepare",
                        "image": "localhost/stock:@@COMPONENT_VERSION@@",
                    }
                ]
        self.manifest_path("inventory").write_text(yaml.safe_dump_all(documents))
        self.assertEqual(self.discover()["inventory"], "STOCK_VERSION")

    def test_standalone_worker_uses_a_declaration_only_in_an_init_container(self):
        self.write_catalog(["feeds"], gateway="", identity="")
        self.set_version("feeds", "@@$JOB_RELEASE@@")
        self.declare("feeds", SETUP_IMAGE="team/setup:@@COMPONENT_VERSION@@")
        worker = pod(
            "feeds-job",
            "localhost/worker:1",
            initContainers=[{"name": "setup", "image": "localhost/@@SETUP_IMAGE@@"}],
        )
        config = {"kind": "ConfigMap", "data": {"image": "@@COMPONENT_VERSION@@"}}
        self.manifest_path("feeds").write_text(yaml.safe_dump_all([worker, config]))
        self.assertEqual(self.discover(), {"feeds": "JOB_RELEASE"})
        self.assertIn(
            "localhost/team/setup:1.2.3", self.resolve({"JOB_RELEASE": "1.2.3"})
        )
        override = {"SETUP_IMAGE_OVERRIDE": "team/setup:dev"}
        self.assertEqual(self.discover(override), {})
        self.assertIn("localhost/team/setup:dev", self.resolve(override))

    def test_a_shared_version_is_needed_by_each_consumer_independently(self):
        self.set_version("orders", "@@$SIGN_IN_RELEASE@@")
        self.assertEqual(
            self.discover(),
            {"login-service": "SIGN_IN_RELEASE", "orders": "SIGN_IN_RELEASE"},
        )
        for name, other in (("orders", "login-service"), ("login-service", "orders")):
            with self.subTest(component=name):
                self.set_version(other, "1.0.0")
                self.assertEqual(self.discover(), {name: "SIGN_IN_RELEASE"})
                with self.assertRaisesRegex(
                    bundle.BundleError,
                    f"component {name} uses .*SIGN_IN_RELEASE is not set",
                ):
                    self.resolve({})
                self.set_version(other, "@@$SIGN_IN_RELEASE@@")

    def test_escaped_markers_and_other_variables_are_no_use(self):
        self.edit(
            "inventory",
            "localhost/shop-app:1",
            "localhost/shop:@@@@COMPONENT_VERSION@@@@",
        )
        self.edit(
            "manual",
            "registry.example.test/team/manual:2",
            "'@@REGISTRY@@/team/manual:@@$MANUAL_TAG@@'",
        )
        self.assertEqual(
            self.discover(),
            {"login-service": "SIGN_IN_RELEASE", "orders": "SHOP_VERSION"},
        )

    def test_no_environment_value_is_read(self):
        names = ["SIGN_IN_IMAGE_OVERRIDE", "SHOP_VERSION", "REGISTRY_HOST"]
        with mock.patch.object(common, "ENVIRON", TrappedEnvironment(names)):
            result = catalog.dev_version_variables(self.source)
        self.assertEqual(result, {"orders": "SHOP_VERSION"})

    def test_an_unreadable_manifest_is_reported_without_its_values(self):
        # The first manifest already uses the version.
        path = self.component("orders") / "manifests/20-extra.yaml"
        path.write_text("kind: Pod\nspec:\n  replicas: !!int PRIVATE-MARKER-102\n")
        with self.assertRaises(yaml.YAMLError) as caught:
            self.discover()
        self.assertIn(str(path), str(caught.exception))
        self.assertNotIn("PRIVATE-MARKER-102", str(caught.exception))

    def test_a_manifest_that_cannot_be_opened_raises_an_os_error(self):
        path = self.manifest_path("manual")
        path.unlink()
        path.symlink_to("missing.yaml")
        with self.assertRaises(FileNotFoundError):
            self.discover()

    def test_queries_are_silent_and_never_expose_exported_values(self):
        names = ("SHOP_VERSION", "SIGN_IN_IMAGE_OVERRIDE", "REGISTRY_HOST")
        environ = dict.fromkeys(names, "PRIVATE-MARKER")
        output = io.StringIO()
        with mock.patch.object(common, "ENVIRON", environ), mock.patch.object(
            sys, "stdout", output
        ), mock.patch.object(sys, "stderr", output):
            for query in (
                catalog.build_version_variables,
                catalog.dev_version_variables,
            ):
                self.set_version("orders", "@@$SHOP_VERSION@@")
                self.assertNotIn("PRIVATE-MARKER", str(query(self.source)))
                self.set_version("orders", "@@$1INVALID@@")
                with self.assertRaises(common.DeployError) as caught:
                    query(self.source)
                self.assertNotIn("PRIVATE-MARKER", str(caught.exception))
        self.assertEqual(output.getvalue(), "")

    def test_dev_resolution_reads_exactly_the_listed_variables(self):
        versions = {"SIGN_IN_RELEASE": "1.4.0", "SHOP_VERSION": "2.0.0-rc.1"}
        for environ in ({}, {"SIGN_IN_IMAGE_OVERRIDE": "team/login:dev"}):
            with self.subTest(environ=environ):
                needed = {"orders": "SHOP_VERSION"}
                if not environ:
                    needed["login-service"] = "SIGN_IN_RELEASE"
                self.assertEqual(self.discover(environ), needed)
                given = {name: versions[name] for name in needed.values()}
                images = self.resolve(dict(environ, **given))
                self.assertIn("localhost/shop-app:2.0.0-rc.1", images)
                for component, name in needed.items():
                    missing = {
                        key: value for key, value in given.items() if key != name
                    }
                    with self.subTest(unset=name), self.assertRaisesRegex(
                        bundle.BundleError,
                        f"container 'main'.*component {component} uses .*"
                        f"environment variable {name} is not set",
                    ):
                        self.resolve(dict(environ, **missing))
        self.assertIn("localhost/team/login:dev", images)

    def test_earlier_placeholders_report_their_errors_first(self):
        """The version is looked up when its placeholder is reached, not before."""
        self.declare("orders", SHOP_IMAGE="team/shop:@@COMPONENT_VERSION@@")
        self.edit(
            "orders",
            "localhost/shop-app:@@COMPONENT_VERSION@@",
            "'@@$SHOP_REGISTRY@@/@@SHOP_IMAGE@@'",
        )
        with self.assertRaisesRegex(
            bundle.BundleError, "environment variable SHOP_REGISTRY is not set"
        ):
            self.resolve({"SIGN_IN_RELEASE": "1.0.0"})
        with self.assertRaisesRegex(
            bundle.BundleError,
            r"container 'main' \(SHOP_IMAGE in .*components/orders/component.yaml\) "
            "of component orders uses @@COMPONENT_VERSION@@, but .*SHOP_VERSION is not set",
        ):
            self.resolve({"SIGN_IN_RELEASE": "1.0.0", "SHOP_REGISTRY": "localhost"})

    def test_the_queries_need_neither_bundle_nor_rpms(self):
        result = REAL_RUN(
            [
                sys.executable,
                "-B",
                "-c",
                (
                    "import sys; from pathlib import Path; from deployment import catalog; "
                    "root = Path(sys.argv[1]); catalog.build_version_variables(root); "
                    "catalog.dev_version_variables(root); "
                    "print(sorted({'bundle', 'rpms'} & set(sys.modules)))"
                ),
                str(self.source),
            ],
            cwd=str(Path(__file__).resolve().parents[2]),
            stdout=subprocess.PIPE,
            universal_newlines=True,
            check=True,
        )
        self.assertEqual(result.stdout.strip(), "[]")
