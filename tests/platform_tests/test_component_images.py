"""A component's version and named images in component.yaml, and overrides (backlogs 97.2, 99).

A generic two-component product: web declares its version and its own
images (one following the component's version, one with its own tag) next
to a shared PostgreSQL from config/images.yaml; worker has only shared
images and a component.yaml with only its version. The expected images are written out here, never computed
with the resolver under test.
"""

import os
from unittest import mock

import bundle
import yaml
from deployment import catalog, common, deploy
from deployment import render as rendering

from helpers.product_fixture import ProductFixture, pod
from helpers.version_fixture import drop_version

VARIABLES = (
    "ARTIFACTORY_1: artifactory1.example.test/docker\n"
    "ARTIFACTORY_2: artifactory2.example.test:8443/docker-remote\n"
    "POSTGRES_VER: '17.11'\n"
)
DECLARATIONS = (
    "version: '1.4.0'\n"
    "images:\n"
    "  WEB_IMAGE: team/web:@@COMPONENT_VERSION@@\n"
    "  WEB_TOOLS_IMAGE: team/tools:3\n"
)


def web_pod(server="@@ARTIFACTORY_2@@/@@WEB_IMAGE@@"):
    """Own images by name (cases A and B) next to a shared one (case D)."""
    document = pod("web-server", server)
    spec = document["spec"]
    spec["initContainers"] = [
        {
            "name": "migrate",
            "image": "@@ARTIFACTORY_1@@/postgres:@@POSTGRES_VER@@",
            "imagePullPolicy": "Never",
        }
    ]
    spec["containers"].append(
        {
            "name": "tools",
            "image": "@@ARTIFACTORY_2@@/@@WEB_TOOLS_IMAGE@@",
            "imagePullPolicy": "Never",
        }
    )
    return document


PRODUCT = {
    "web": {"manifests": [web_pod()]},
    # Only shared, third-party images (case C).
    "worker": {
        "manifests": [pod("worker-db", "@@ARTIFACTORY_1@@/postgres:@@POSTGRES_VER@@")]
    },
}

WEB_IMAGES = [
    "artifactory1.example.test/docker/postgres:17.11",
    "artifactory2.example.test:8443/docker-remote/team/tools:3",
    "artifactory2.example.test:8443/docker-remote/team/web:1.4.0",
]
WORKER_IMAGES = ["artifactory1.example.test/docker/postgres:17.11"]


class ComponentImageTests(ProductFixture):
    def setUp(self):
        super().setUp()
        self.write_product(PRODUCT)
        (self.source / "config").mkdir()
        (self.source / "config/images.yaml").write_text(VARIABLES)
        self.declarations = self.source / "components/web/component.yaml"
        self.declarations.write_text(DECLARATIONS)
        self.web_manifest = self.source / "components/web/manifests/10-resources.yaml"
        # Exactly these variables: none of the developer's shell.
        patcher = mock.patch.object(common, "ENVIRON", {})
        self.environ = patcher.start()
        self.addCleanup(patcher.stop)

    def images(self, component):
        return bundle.manifest_images(
            self.source / "components" / component / "manifests"
        )

    def refused(self, message, catalog_too=True):
        """load_manifest refuses with message; so does the catalog for a structure error."""
        readers = [lambda: rendering.load_manifest(self.web_manifest)]
        if catalog_too:
            readers.append(lambda: catalog.load_catalog(self.source))
        shown = []
        for read in readers:
            with self.assertRaises((common.DeployError, yaml.YAMLError)) as caught:
                read()
            self.assertIn(message, str(caught.exception))
            shown.append(str(caught.exception))
        return shown[0]

    def test_declared_images_resolve_as_the_same_references_written_directly(self):
        self.assertEqual(self.images("web"), WEB_IMAGES)
        self.assertEqual(self.images("worker"), WORKER_IMAGES)
        # The same images without declarations (criterion 7): only the version.
        document = web_pod("@@ARTIFACTORY_2@@/team/web:@@COMPONENT_VERSION@@")
        document["spec"]["containers"][1]["image"] = "@@ARTIFACTORY_2@@/team/tools:3"
        self.web_manifest.write_text(yaml.safe_dump(document))
        self.declarations.write_text("version: '1.4.0'\n")
        self.assertEqual(self.images("web"), WEB_IMAGES)

    def test_an_unused_declaration_needs_no_version(self):
        # Only images: worker declares no version.
        (self.source / "components/worker/component.yaml").write_text(
            "images:\n  WORKER_IMAGE: team/worker:@@COMPONENT_VERSION@@\n"
        )
        self.assertEqual(self.images("worker"), WORKER_IMAGES)
        catalog.load_catalog(self.source)

    def test_a_used_declaration_needs_the_version_like_a_direct_reference(self):
        drop_version(self.source / "components/web")
        self.refused(
            f"{self.web_manifest}: container 'main' ({{}}) of component web uses "
            "@@COMPONENT_VERSION@@, but components/web/component.yaml declares no "
            "version; declare one".format(f"WEB_IMAGE in {self.declarations}"),
            catalog_too=False,
        )

    def test_the_version_alone_declares_no_images(self):
        """Backlog 99: version and images are independent keys of one file."""
        self.declarations.write_text("version: '1.4.0'\n")
        self.refused(
            "image uses @@WEB_IMAGE@@, which is not in config/images.yaml or "
            "components/web/component.yaml",
            catalog_too=False,
        )
        catalog.load_catalog(self.source)
        # A version nothing uses is not interpreted, next to valid images.
        self.declarations.write_text(DECLARATIONS.replace("'1.4.0'", "[1, 4]"))
        self.web_manifest.write_text(
            yaml.safe_dump(web_pod("@@ARTIFACTORY_2@@/@@WEB_TOOLS_IMAGE@@"))
        )
        self.assertIn(
            "artifactory2.example.test:8443/docker-remote/team/tools:3",
            self.images("web"),
        )

    def test_an_override_replaces_one_image_and_keeps_the_manifests_registry(self):
        self.environ["WEB_IMAGE_OVERRIDE"] = "team/web-dev:local.7"
        self.assertEqual(
            self.images("web"),
            [
                "artifactory1.example.test/docker/postgres:17.11",
                "artifactory2.example.test:8443/docker-remote/team/tools:3",
                "artifactory2.example.test:8443/docker-remote/team/web-dev:local.7",
            ],
        )
        # An override replaces the whole declaration: dev needs no version.
        drop_version(self.source / "components/web")
        self.assertIn(
            "artifactory2.example.test:8443/docker-remote/team/web-dev:local.7",
            self.images("web"),
        )
        # A direct reference still needs it, and so does a build of web,
        # whose descriptor has a version even with every image overridden.
        self.environ["WEB_TOOLS_IMAGE_OVERRIDE"] = "team/tools:4"
        with self.assertRaisesRegex(
            common.DeployError, "component.yaml declares no version"
        ):
            bundle.build(["web"], build=1, git_hash="abc1234")
        self.process.assert_not_called()
        self.web_manifest.write_text(
            yaml.safe_dump(web_pod("@@ARTIFACTORY_2@@/team/web:@@COMPONENT_VERSION@@"))
        )
        self.refused(
            "components/web/component.yaml declares no version", catalog_too=False
        )

    def test_overrides_act_only_on_declarations(self):
        self.environ["POSTGRES_VER_OVERRIDE"] = "18"
        self.environ["ARTIFACTORY_1_OVERRIDE"] = "x/y:1"
        self.assertEqual(self.images("web"), WEB_IMAGES)

    def test_an_invalid_override_is_refused_without_its_value(self):
        for value in (
            "docker.io/team/web:1.2.3",
            "localhost/web:1",
            "registry.example.test:5000/web:1",
            "my.team/web:1",
            "team/web",
            "team/web@sha256:" + "a" * 64,
            "team/web:1@sha256:" + "a" * 64,
            "https://team/web:1",
            "team/web:1 ",
            "Team/Web:1",
            "team//web:1",
            "team/web:-1",
            "",
            "team/web:@@X@@",
        ):
            with self.subTest(value=value):
                self.environ["WEB_IMAGE_OVERRIDE"] = value
                with self.assertRaises(common.DeployError) as caught:
                    rendering.load_manifest(self.web_manifest)
                message = str(caught.exception)
                self.assertIn(
                    f"{self.web_manifest}: container 'main': environment "
                    "variable WEB_IMAGE_OVERRIDE ",
                    message,
                )
                if value:
                    self.assertNotIn(value, message)

    def test_valid_relative_references(self):
        for value in (
            "web:1",
            "team/web:1.2.3-rc.1",
            "a/b-c/d_e.f:Tag_1.x",
            "my-directory/customer--backend:1.2.3",
            "team/api---web:1",
            "team/api__web:1",
        ):
            with self.subTest(value=value):
                self.assertEqual(rendering.check_relative_image(value, "x"), value)

    def test_invalid_path_parts_are_refused(self):
        for value in ("team/api___web:1", "team/-web:1", "team/web.:1", "team/_web:1"):
            with self.subTest(value=value), self.assertRaises(common.DeployError):
                rendering.check_relative_image(value, "x")

    def test_a_declaration_is_the_whole_image_after_the_registry(self):
        for image in (
            "@@ARTIFACTORY_2@@/@@WEB_IMAGE@@:extra",
            "@@ARTIFACTORY_2@@/@@WEB_IMAGE@@@sha256:" + "a" * 64,
            "@@ARTIFACTORY_2@@/team-@@WEB_IMAGE@@",
            "@@WEB_IMAGE@@",
        ):
            with self.subTest(image=image):
                self.web_manifest.write_text(yaml.safe_dump(web_pod(image)))
                self.refused(
                    f"{self.web_manifest}: container 'main': @@WEB_IMAGE@@ is a whole "
                    f"image <path>:<tag> from {self.declarations}; write it last, "
                    "after the registry and /",
                    catalog_too=False,
                )

    def test_a_build_refuses_before_any_pull_or_rpm(self):
        """The last component built has the error: nothing is pulled or published."""
        (self.source / "components/worker/component.yaml").write_text(
            "images:\n  WORKER_IMAGE: team/worker:2\n"
        )
        worker = self.source / "components/worker/manifests/10-resources.yaml"
        for case, manifest, environ in (
            (
                "override",
                "@@ARTIFACTORY_1@@/@@WORKER_IMAGE@@",
                {"WORKER_IMAGE_OVERRIDE": "docker.io/x:1"},
            ),
            ("suffix", "@@ARTIFACTORY_1@@/@@WORKER_IMAGE@@:extra", {}),
            ("unknown", "@@ARTIFACTORY_1@@/@@WEB_IMAGE@@", {}),
        ):
            with self.subTest(case):
                worker.write_text(yaml.safe_dump(pod("worker-job", manifest)))
                self.environ.clear()
                self.environ.update(environ)
                with self.assertRaises((common.DeployError, bundle.BundleError)):
                    bundle.build(build=1, git_hash="abc1234")
                self.process.assert_not_called()
                self.assertEqual(list(self.source.rglob("*.rpm")), [])

    def test_a_declaration_that_is_no_relative_reference_is_refused(self):
        for value in (
            "docker.io/team/web:1",
            "localhost/web:1",
            "team/web",
            "team/web@sha256:" + "a" * 64,
            "team/web:@@COMPONENT_VERSION@@-x y",
        ):
            with self.subTest(value=value):
                self.declarations.write_text(
                    f"version: '1.4.0'\nimages:\n  WEB_IMAGE: '{value}'\n"
                )
                self.refused(
                    f"{self.declarations}: WEB_IMAGE must be an image <path>:<tag> "
                    "without a registry or digest",
                    catalog_too=False,
                )

    def test_invalid_component_yaml_structure_is_refused_by_both_readers(self):
        for text, message in (
            ("", "must contain KEY: value pairs"),
            ("# only a comment\n", "must contain KEY: value pairs"),
            ("images: [\n", "invalid YAML"),
            (
                "images:\n  WEB_IMAGE: a/b:1\n  WEB_IMAGE: a/b:2\n",
                "duplicate key",
            ),
            ("images:\n  WEB_IMAGE: a/b:1\nextra: 1\n", "'extra' is not a known key"),
            ("images: [team/web:1]\n", "images must map NAME: image"),
            ("images: {}\n", "images must map NAME: image"),
            ("other: 1\n", "'other' is not a known key"),
            ("{}\n", "declares neither version nor images; delete the file"),
            ("version: '1.4.0'\nversions: 1\n", "'versions' is not a known key"),
            ("VERSION: '1.4.0'\n", "'VERSION' is not a known key"),
            ("version: '1.4.0'\nimages: {}\n", "images must map NAME: image"),
            ("version: '1.4.0'\nimages:\n", "images must map NAME: image"),
            ("images:\n  web-image: a/b:1\n", "'web-image' is not a variable name"),
            ("images:\n  COMPONENT_VERSION: a/b:1\n", "is a reserved name"),
            ("images:\n  WEB_IMAGE: 3\n", "WEB_IMAGE must be a nonempty text value"),
            ("images:\n  WEB_IMAGE: ''\n", "WEB_IMAGE must be a nonempty text value"),
            (
                "images:\n  WEB_IMAGE: 'team/web:@@POSTGRES_VER@@'\n",
                "WEB_IMAGE may use only @@COMPONENT_VERSION@@",
            ),
            (
                "images:\n  WEB_IMAGE: 'team/web:@@$TAG@@'\n",
                "WEB_IMAGE may use only @@COMPONENT_VERSION@@",
            ),
            (
                "images:\n  WEB_IMAGE: 'team/web:1@@@@'\n",
                "WEB_IMAGE may use only @@COMPONENT_VERSION@@",
            ),
            (
                "images:\n  WEB_IMAGE: 'team/web:1@@'\n",
                "WEB_IMAGE may use only @@COMPONENT_VERSION@@",
            ),
        ):
            with self.subTest(text=text):
                self.declarations.write_text(text)
                shown = self.refused(message)
                self.assertIn(str(self.declarations), shown)

    def test_a_linked_component_yaml_is_refused(self):
        target = self.root / "elsewhere.yaml"
        target.write_text(DECLARATIONS)
        self.declarations.unlink()
        os.symlink(str(target), str(self.declarations))
        self.refused(f"{self.declarations} is a link")

    def test_one_name_has_one_meaning(self):
        (self.source / "config/images.yaml").write_text(
            VARIABLES + "WEB_TOOLS_IMAGE: x/y:1\n"
        )
        self.refused(
            f"WEB_TOOLS_IMAGE is declared in {self.declarations} and also in "
            "config/images.yaml; rename one",
            catalog_too=False,
        )
        (self.source / "config/images.yaml").write_text(VARIABLES)
        defaults = self.source / "components/web/config.defaults.yaml"
        defaults.write_text("WEB_IMAGE: something\n")
        self.refused(
            f"WEB_IMAGE is declared in {self.declarations} and also in {defaults}",
            catalog_too=False,
        )

    def test_a_name_declared_by_two_components_is_refused(self):
        (self.source / "components/worker/component.yaml").write_text(
            "images:\n  WEB_TOOLS_IMAGE: team/tools:4\n"
        )
        with self.assertRaises(common.DeployError) as caught:
            catalog.load_catalog(self.source)
        self.assertEqual(
            str(caught.exception),
            "WEB_TOOLS_IMAGE is declared in components/web/component.yaml and "
            "components/worker/component.yaml; an image name belongs to one component",
        )

    def test_a_declaration_is_used_only_in_an_image(self):
        document = web_pod()
        document["spec"]["containers"][0]["env"] = [
            {"name": "IMAGE", "value": "@@WEB_IMAGE@@"}
        ]
        self.web_manifest.write_text(yaml.safe_dump(document))
        self.refused(
            f"{self.web_manifest}: @@WEB_IMAGE@@ is an image declared in "
            f"{self.declarations}; use it only in a container image",
            catalog_too=False,
        )

    def test_a_configmap_key_called_image_is_no_container_image(self):
        settings = {
            "apiVersion": "v1",
            "kind": "ConfigMap",
            "metadata": {"name": "web-settings"},
            "data": {"image": "@@WEB_IMAGE@@"},
        }
        self.web_manifest.write_text(yaml.safe_dump_all([web_pod(), settings]))
        self.refused(
            f"{self.web_manifest}: @@WEB_IMAGE@@ is an image declared in "
            f"{self.declarations}; use it only in a container image",
            catalog_too=False,
        )

    def test_a_malformed_pod_is_reported_as_such(self):
        """Its images stay unresolved; the shape is the finding, not the name."""
        for image in (
            "@@ARTIFACTORY_2@@/@@WEB_IMAGE@@",
            "@@ARTIFACTORY_1@@/x:@@POSTGRES_VER@@",
        ):
            with self.subTest(image=image):
                document = pod("web-server", image)
                document["spec"]["containers"] = document["spec"]["containers"][0]
                self.web_manifest.write_text(yaml.safe_dump(document))
                with self.assertRaises(common.DeployError) as caught:
                    rendering.load_manifest(self.web_manifest)
                self.assertEqual(str(caught.exception), "containers must be a list")

    def test_an_unknown_name_names_both_sources(self):
        self.web_manifest.write_text(
            yaml.safe_dump(web_pod("@@ARTIFACTORY_2@@/@@WEB_IMAGES@@"))
        )
        self.refused(
            "image uses @@WEB_IMAGES@@, which is not in config/images.yaml or "
            "components/web/component.yaml; add it there or fix the name",
            catalog_too=False,
        )

    def test_another_components_declaration_is_not_visible(self):
        (self.source / "components/worker/component.yaml").write_text(
            "images:\n  WORKER_IMAGE: team/worker:2\n"
        )
        self.web_manifest.write_text(
            yaml.safe_dump(web_pod("@@ARTIFACTORY_2@@/@@WORKER_IMAGE@@"))
        )
        self.refused("image uses @@WORKER_IMAGE@@, which is not in", catalog_too=False)

    def test_dev_renders_declarations_and_refuses_before_writing(self):
        self.environ["WEB_IMAGE_OVERRIDE"] = "team/web-dev:7"
        deploy.prepare()
        text = (common.BUILD / "install.yaml").read_text()
        self.assertIn(
            "image: artifactory2.example.test:8443/docker-remote/team/web-dev:7", text
        )
        self.assertIn(
            "image: artifactory2.example.test:8443/docker-remote/team/tools:3", text
        )
        (common.BUILD / "install.yaml").unlink()
        self.environ["WEB_IMAGE_OVERRIDE"] = "docker.io/team/web:7"
        with self.assertRaises(common.DeployError):
            deploy.prepare()
        self.assertFalse((common.BUILD / "install.yaml").exists())

    def test_a_build_names_its_overrides_and_ships_only_resolved_references(self):
        self.environ["WEB_TOOLS_IMAGE_OVERRIDE"] = "team/tools:4-patched"
        with self.assertLogs("deployment", "INFO") as shown:
            releases = self.build_and_unpack(versions={"web": "1.5.0"})
        self.assertIn(
            "INFO:deployment.bundle:web: image override WEB_TOOLS_IMAGE_OVERRIDE used",
            shown.output,
        )
        self.assertEqual(sum("image override" in line for line in shown.output), 1)
        web = releases["web"]
        self.assertEqual(
            (web / "images/images.txt").read_text().split(),
            [
                "artifactory1.example.test/docker/postgres:17.11",
                "artifactory2.example.test:8443/docker-remote/team/tools:4-patched",
                "artifactory2.example.test:8443/docker-remote/team/web:1.5.0",
            ],
        )
        manifest = (web / "components/web/manifests/10-resources.yaml").read_text()
        self.assertNotIn("@@", manifest)
        self.assertIn("team/tools:4-patched", manifest)
        self.assertEqual((web / "VERSION").read_text(), "1.5.0\n")
        for release in releases.values():
            self.assertEqual(list(release.rglob("component.yaml")), [])

    def test_a_build_without_overrides_names_none(self):
        with self.assertLogs("deployment", "INFO") as shown:
            self.build_and_unpack()
        self.assertFalse([line for line in shown.output if "override" in line])
