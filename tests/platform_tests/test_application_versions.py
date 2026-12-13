"""The application file of a component's image in dev (backlog 92, part 1).

A Pod annotation (render.VERSION_CONTAINER) selects the container whose
image represents the component's application; ./dev/dev.sh up writes
build/versions/<component>_version.txt from that started container's image
labels (deployment/image_labels.py, dev/image_versions.py). Expected file
texts are written out here, never computed by the code under test.
"""

import copy
import importlib.util
import io
import json
import os
import shutil
import subprocess
import sys
import unittest
from contextlib import redirect_stderr, redirect_stdout
from unittest import mock

import bundle
import yaml
from deployment import common, deploy, image_labels, validation
from deployment import render as rendering

from helpers.product_fixture import RENAMED, REPO, ProductFixture

REAL_RUN = subprocess.run  # The fixture records subprocess.run.

_spec = importlib.util.spec_from_file_location(
    "image_versions", REPO / "dev/image_versions.py"
)
assert _spec and _spec.loader
image_versions = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(image_versions)

ANNOTATION = "podman-offline.local/version-container"
COMMIT = "a1b2c3d4e5f60718293a4b5c6d7e8f9012345678"
COMMIT_256 = "0123456789abcdef" * 4
BACKEND = {
    "org.opencontainers.image.version": "0.2.2",
    "org.opencontainers.image.revision": COMMIT,
    "org.opencontainers.image.created": "2026-12-12T09:30:00Z",
}
FRONTEND = dict(BACKEND, **{"org.opencontainers.image.version": "9.9.9"})


class LabelTests(unittest.TestCase):
    def text(self, **changes):
        return image_labels.file_text(dict(BACKEND, **changes))

    def test_valid_labels_give_the_two_lines(self):
        cases = (
            ("0.2.2", COMMIT, "0.2.2.a1b2c3d4e5f6\n2026-12-12T09:30:00\n"),
            ("1.2.3-rc.1", COMMIT, "1.2.3-rc.1.a1b2c3d4e5f6\n2026-12-12T09:30:00\n"),
            # MinVer: a height and build metadata, outside the component grammar.
            (
                "1.2.4-alpha.0.5",
                COMMIT,
                "1.2.4-alpha.0.5.a1b2c3d4e5f6\n2026-12-12T09:30:00\n",
            ),
            (
                "1.2.3+ci.5",
                COMMIT_256,
                "1.2.3+ci.5.0123456789ab\n2026-12-12T09:30:00\n",
            ),
        )
        for version, revision, expected in cases:
            with self.subTest(version=version):
                self.assertEqual(
                    self.text(
                        **{
                            "org.opencontainers.image.version": version,
                            "org.opencontainers.image.revision": revision,
                        }
                    ),
                    expected,
                )

    def test_a_missing_label_is_named(self):
        for label in image_labels.LABELS:
            labels = dict(BACKEND)
            del labels[label]
            with self.subTest(label=label):
                with self.assertRaisesRegex(
                    image_labels.LabelError, "^is missing " + label + "$"
                ):
                    image_labels.file_text(labels)
        with self.assertRaisesRegex(image_labels.LabelError, "is missing"):
            image_labels.file_text(None)

    def test_invalid_labels_are_refused_without_their_value(self):
        cases = {
            "org.opencontainers.image.version": (
                "",
                "1.2 3",
                "1.2.3\n",
                "1.2.3\t",
                "1.2\x073",
                "1.2.3 ",
                3,
            ),
            "org.opencontainers.image.revision": (
                COMMIT[:12],
                COMMIT.upper(),
                COMMIT + "0",
                COMMIT[:-1] + "g",
                COMMIT + "\n",
            ),
            "org.opencontainers.image.created": (
                "2026-12-12T09:30:00",
                "2026-12-12T09:30:00.123Z",
                "2026-12-12T09:30:00+00:00",
                "2026-12-12 09:30:00Z",
                "2026-13-12T09:30:00Z",
                "2026-02-30T09:30:00Z",
                "2026-12-12T09:30:60Z",
                "2026-12-12T09:30:61Z",
                "2026-12-12T09:30:00Z\n",
            ),
        }
        for label, values in cases.items():
            for value in values:
                with self.subTest(label=label, value=value):
                    with self.assertRaises(image_labels.LabelError) as caught:
                        self.text(**{label: value})
                    message = str(caught.exception)
                    self.assertTrue(message.startswith("has an invalid " + label))
                    if isinstance(value, str) and value:
                        self.assertNotIn(value.strip(), message)


def product(selections):
    """The renamed product; orders-web gets a frontend and an init container.

    selections: {Pod name: annotation value}.
    """
    result = copy.deepcopy(RENAMED)
    web = result["orders"]["manifests"][2]
    web["spec"]["containers"].append(
        {
            "name": "frontend",
            "image": "localhost/shop-front:1",
            "imagePullPolicy": "Never",
        }
    )
    web["spec"]["initContainers"] = [
        {"name": "migrate", "image": "localhost/shop-app:1", "imagePullPolicy": "Never"}
    ]
    for spec in result.values():
        for document in spec["manifests"]:
            name = document["metadata"]["name"]
            if name in selections:
                document["metadata"]["annotations"] = {ANNOTATION: selections[name]}
    return result


SELECTED = {
    "orders-web": "main",
    "inventory-web": "main",
    "login-service-server": "main",
}


class SelectionTests(ProductFixture):
    def setUp(self):
        super().setUp()
        self.write_product(product(SELECTED))
        self.provide_credentials(RENAMED, common.BUILD / "dev")

    def resources(self, component):
        return self.source / "components" / component / "manifests/10-resources.yaml"

    def edit(self, component, change):
        path = self.resources(component)
        documents = list(yaml.safe_load_all(path.read_text()))
        change(documents)
        path.write_text(yaml.safe_dump_all(documents, sort_keys=False))

    def refused_everywhere(self, message):
        """validate, prepare and the bundle build: the same message, nothing written."""
        with self.assertRaises(common.DeployError) as caught:
            with redirect_stdout(io.StringIO()):
                validation.validate()
        self.assertIn(message, str(caught.exception))
        with self.assertRaises(common.DeployError) as caught:
            deploy.prepare()
        self.assertIn(message, str(caught.exception))
        self.assertFalse((common.BUILD / "install.yaml").exists())
        # The whole catalog is checked before any output, also for another
        # component's build.
        for selected in (["orders"], ["manual"], []):
            with self.assertRaises(bundle.BundleError) as caught:
                bundle.build(selected, build=1, git_hash="abc1234")
            self.assertEqual(str(caught.exception), message)
            self.assertFalse((self.source / "dist").exists())
            self.process.assert_not_called()  # No podman command.

    def test_the_selections_are_read(self):
        documents = [
            document
            for path in sorted(
                (self.source / "components/orders/manifests").glob("*.yaml")
            )
            for document in rendering.load_manifest(path)
        ]
        self.assertEqual(
            rendering.version_container(documents, "orders"), ("orders-web", "main")
        )
        manual = rendering.load_manifest(self.resources("manual"))
        self.assertIsNone(rendering.version_container(manual, "manual"))
        with redirect_stdout(io.StringIO()):
            validation.validate()
        deploy.prepare()
        install = list(yaml.safe_load_all((common.BUILD / "install.yaml").read_text()))
        web = next(d for d in install if d["metadata"]["name"] == "orders-web")
        self.assertEqual(web["metadata"]["annotations"], {ANNOTATION: "main"})

    def test_an_unknown_or_empty_value_is_refused(self):
        for value in ("backend", "", " ", None, ["main"]):
            with self.subTest(value=value):

                def change(documents, value=value):
                    documents[2]["metadata"]["annotations"][ANNOTATION] = value

                self.edit("orders", change)
                self.refused_everywhere(
                    f"components/orders/manifests: Pod orders-web: {ANNOTATION} must "
                    "name exactly one of its containers (main, frontend)"
                )

    def test_a_blank_value_is_refused_even_for_a_container_of_that_name(self):
        for value in ("", " ", "\t"):
            with self.subTest(value=value):

                def change(documents, value=value):
                    documents[2]["spec"]["containers"][1]["name"] = value
                    documents[2]["metadata"]["annotations"][ANNOTATION] = value

                self.edit("orders", change)
                self.refused_everywhere(
                    f"components/orders/manifests: Pod orders-web: {ANNOTATION} "
                    f"must name exactly one of its containers (main, {value})"
                )

    def test_a_name_two_containers_share_is_refused(self):
        def change(documents):
            documents[2]["spec"]["containers"][1]["name"] = "main"

        self.edit("orders", change)
        self.refused_everywhere(
            f"components/orders/manifests: Pod orders-web: {ANNOTATION} must "
            "name exactly one of its containers (main, main)"
        )

    def test_a_container_name_from_the_environment_cannot_make_it_ambiguous(self):
        """As written one container is main; rendered, both are."""

        def change(documents):
            documents[2]["spec"]["containers"][1]["name"] = "@@$SECOND@@"

        self.edit("orders", change)
        message = (
            f"components/orders/manifests: Pod orders-web: {ANNOTATION} must "
            "name exactly one of its containers (main, main)"
        )
        with mock.patch.dict(os.environ, {"SECOND": "main"}):
            with self.assertRaises(common.DeployError) as caught:
                with redirect_stdout(io.StringIO()):
                    validation.validate()
            self.assertIn(message, str(caught.exception))
            with self.assertRaises(common.DeployError) as caught:
                deploy.prepare()
            self.assertIn(message, str(caught.exception))
        self.assertFalse((common.BUILD / "install.yaml").exists())

    def test_an_init_container_is_refused(self):
        def change(documents):
            documents[2]["metadata"]["annotations"][ANNOTATION] = "migrate"

        self.edit("orders", change)
        self.refused_everywhere(
            f"components/orders/manifests: Pod orders-web: {ANNOTATION} names the "
            "init container 'migrate'; name the ordinary container that runs the "
            "application"
        )

    def test_two_selections_in_one_component_are_refused(self):
        second = self.source / "components/orders/manifests/20-extra.yaml"
        second.write_text(
            yaml.safe_dump(
                {
                    "apiVersion": "v1",
                    "kind": "Pod",
                    "metadata": {
                        "name": "orders-extra",
                        "annotations": {ANNOTATION: "main"},
                    },
                    "spec": {
                        "containers": [
                            {
                                "name": "main",
                                "image": "localhost/shop-app:1",
                                "imagePullPolicy": "Never",
                            }
                        ]
                    },
                }
            )
        )
        self.refused_everywhere(
            f"components/orders/manifests: {ANNOTATION} is set on Pods orders-web, "
            "orders-extra; set it on one Pod only"
        )

    def test_another_kind_with_the_annotation_is_refused(self):
        def change(documents):
            del documents[2]["metadata"]["annotations"]
            documents[0]["metadata"]["annotations"] = {ANNOTATION: "main"}

        self.edit("orders", change)
        self.refused_everywhere(
            f"components/orders/manifests: PersistentVolumeClaim orders-data has "
            f"{ANNOTATION}; set it on the Pod of the application's container"
        )


CONTAINER_INSPECT = [
    "podman",
    "container",
    "inspect",
    "--format",
    "{{.Image}} {{.ImageName}}",
]
IMAGE_INSPECT = ["podman", "image", "inspect", "--format", "{{json .Labels}}"]


class FakePodman:
    """Answers the two read-only inspect commands of dev/image_versions.py."""

    def __init__(self, fixture):
        self.fixture = fixture
        # container -> (image ID, image name); image ID -> labels.
        self.containers = {}
        self.labels = {}

    def __call__(self, arguments, **kwargs):
        args = list(map(str, arguments))
        if args[:2] != ["podman", "container"] and args[:2] != ["podman", "image"]:
            return self.fixture.host_command(arguments, **kwargs)
        # Exactly the commands and formats the module must use; anything
        # else fails the test.
        if args[:-1] == CONTAINER_INSPECT:
            if args[-1] not in self.containers:
                return subprocess.CompletedProcess(args, 125, "", "no such container")
            image_id, name = self.containers[args[-1]]
            return subprocess.CompletedProcess(args, 0, f"{image_id} {name}\n", "")
        if args[:-1] == IMAGE_INSPECT:
            labels = self.labels.get(args[-1])
            return subprocess.CompletedProcess(args, 0, json.dumps(labels) + "\n", "")
        raise AssertionError(f"unexpected podman command: {args}")


class DevVersionFileTests(ProductFixture):
    def setUp(self):
        super().setUp()
        self.write_product(product(SELECTED))
        self.provide_credentials(RENAMED, common.BUILD / "dev")
        deploy.prepare()
        self.podman = FakePodman(self)
        self.process.side_effect = self.podman
        self.podman.containers = {
            "orders-web-main": ("sha256:aaa", "localhost/shop-app:1"),
            "orders-web-frontend": ("sha256:fff", "localhost/shop-front:1"),
            "inventory-web-main": ("sha256:aaa", "localhost/shop-app:1"),
            "login-service-server-main": ("sha256:lll", "localhost/login:1"),
        }
        self.podman.labels = {
            "sha256:aaa": BACKEND,
            "sha256:fff": FRONTEND,
            "sha256:lll": dict(
                BACKEND,
                **{
                    "org.opencontainers.image.version": "1.2.4-alpha.0.5",
                    "org.opencontainers.image.revision": COMMIT_256,
                },
            ),
        }
        self.versions = common.BUILD / "versions"

    def run_command(self):
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            status = image_versions.main()
        return status, out.getvalue(), err.getvalue()

    def staging(self):
        return sorted(p.name for p in common.BUILD.glob(".versions-*"))

    def files(self):
        return {path.name: path.read_text() for path in sorted(self.versions.iterdir())}

    def test_the_selected_containers_give_the_files(self):
        status, out, err = self.run_command()
        self.assertEqual((status, err), (0, ""))
        backend = "0.2.2.a1b2c3d4e5f6\n2026-12-12T09:30:00\n"
        self.assertEqual(
            self.files(),
            {
                # orders and inventory share one image: identical files. The
                # frontend's and the init container's labels are not used.
                "orders_version.txt": backend,
                "inventory_version.txt": backend,
                "login-service_version.txt": "1.2.4-alpha.0.5.0123456789ab\n"
                "2026-12-12T09:30:00\n",
            },
        )
        self.assertIn(f"[OK] {self.versions / 'orders_version.txt'}", out)
        self.assertEqual(self.staging(), [])
        # Labels are read by the started container's image ID, not its tag.
        inspected = [
            args[-1]
            for args in self.commands()
            if args[:3] == ["podman", "image", "inspect"]
        ]
        self.assertEqual(sorted(set(inspected)), ["sha256:aaa", "sha256:lll"])
        # The same images again: the same files.
        before = self.files()
        self.assertEqual(self.run_command()[0], 0)
        self.assertEqual(self.files(), before)

    def test_a_moved_tag_does_not_change_the_file(self):
        """The started container's image ID decides, whatever the tag names now."""
        self.podman.labels["sha256:new"] = FRONTEND  # localhost/shop-app:1 moved.
        self.run_command()
        self.assertEqual(
            self.files()["orders_version.txt"],
            "0.2.2.a1b2c3d4e5f6\n2026-12-12T09:30:00\n",
        )

    def test_missing_or_invalid_labels_warn_and_write_no_file(self):
        self.podman.labels["sha256:lll"] = dict(BACKEND)
        del self.podman.labels["sha256:lll"]["org.opencontainers.image.revision"]
        self.podman.labels["sha256:aaa"] = dict(
            BACKEND, **{"org.opencontainers.image.created": "2026-12-12T09:30:00"}
        )
        status, _, err = self.run_command()
        self.assertEqual(status, 0)
        self.assertEqual(self.files(), {})
        self.assertIn(
            "WARNING: login-service: image localhost/login:1 is missing "
            "org.opencontainers.image.revision; no login-service_version.txt was "
            "written. Rebuild the image with the three OCI labels "
            "(docs/COMPONENTS.md).",
            err,
        )
        self.assertIn(
            "WARNING: orders: image localhost/shop-app:1 has an invalid "
            "org.opencontainers.image.created (UTC, as YYYY-MM-DDTHH:MM:SSZ); no "
            "orders_version.txt was written.",
            err,
        )
        # An image without any labels.
        self.podman.labels["sha256:aaa"] = None
        status, _, err = self.run_command()
        self.assertEqual(status, 0)
        self.assertIn("orders: image localhost/shop-app:1 is missing", err)

    def test_stale_files_and_a_removed_selection_leave_nothing_behind(self):
        self.versions.mkdir()
        (self.versions / "manual_version.txt").write_text("stale\n")
        self.run_command()
        self.assertEqual(
            sorted(self.files()),
            [
                "inventory_version.txt",
                "login-service_version.txt",
                "orders_version.txt",
            ],
        )

        def change(documents):
            del documents[2]["metadata"]["annotations"]

        path = self.source / "components/orders/manifests/10-resources.yaml"
        documents = list(yaml.safe_load_all(path.read_text()))
        change(documents)
        path.write_text(yaml.safe_dump_all(documents, sort_keys=False))
        self.process.side_effect = self.host_command
        deploy.prepare()
        self.process.side_effect = self.podman
        self.run_command()
        self.assertEqual(
            sorted(self.files()), ["inventory_version.txt", "login-service_version.txt"]
        )

    def test_a_container_podman_cannot_inspect_is_an_error(self):
        del self.podman.containers["inventory-web-main"]
        status, _, err = self.run_command()
        self.assertEqual(status, 1)
        self.assertEqual(
            err,
            "ERROR: podman container inspect inventory-web-main failed; check that "
            "./dev/dev.sh up started it\n",
        )
        self.assertFalse(self.versions.exists())
        self.assertEqual(self.staging(), [])
        self.podman.containers["inventory-web-main"] = ("", "")
        status, _, err = self.run_command()
        self.assertEqual(status, 1)
        self.assertIn("inventory-web-main named no image", err)

    def test_a_failure_after_a_written_file_publishes_and_reports_nothing(self):
        """[OK] only once the files are in place; the private directory goes."""
        self.versions.mkdir()
        (self.versions / "orders_version.txt").write_text("earlier\n")
        # inventory comes last in the catalog: login-service's and orders'
        # files are already written when its container cannot be inspected.
        del self.podman.containers["inventory-web-main"]
        status, out, err = self.run_command()
        self.assertEqual(status, 1)
        self.assertIn("failed; check that ./dev/dev.sh up started it", err)
        self.assertNotIn("[OK]", out)
        self.assertEqual(self.staging(), [])
        self.assertEqual(self.files(), {"orders_version.txt": "earlier\n"})

    def test_a_file_system_error_is_reported_without_a_traceback(self):
        error = OSError(28, "No space left on device")
        with mock.patch.object(image_versions.tempfile, "mkdtemp", side_effect=error):
            status, out, err = self.run_command()
        self.assertEqual((status, out), (1, ""))
        self.assertEqual(
            err,
            f"ERROR: the application files in {self.versions} could not be "
            "written (No space left on device); run ./dev/dev.sh up again\n",
        )


PODMAN_STUB = """\
#!{python}
import json, os, sys
state = json.loads(open(os.environ["STUB_STATE"]).read())
with open(os.environ["STUB_LOG"], "a") as log:
    log.write(json.dumps(sys.argv[1:]) + "\\n")
args = sys.argv[1:]
if args[:2] == ["kube", "play"]:
    sys.exit(state["play"])
if args[:-1] == ["container", "inspect", "--format", "{{{{.Image}}}} {{{{.ImageName}}}}"]:
    image_id, name = state["containers"][args[-1]]
    print(image_id + " " + name)
elif args[:-1] == ["image", "inspect", "--format", "{{{{json .Labels}}}}"]:
    print(json.dumps(state["labels"][args[-1]]))
elif args[:2] == ["volume", "exists"]:
    sys.exit(1)
elif args[:1] in (["container"], ["image"]):
    sys.exit("unexpected podman command: " + " ".join(args))
"""


class DevStartTests(ProductFixture):
    """./dev/dev.sh up end to end: real prepare, a stand-in podman."""

    def setUp(self):
        super().setUp()
        self.write_product(product({"orders-web": "main"}))
        self.provide_credentials(RENAMED, common.BUILD / "dev")
        (self.source / "dev").mkdir()
        for name in ("dev.sh", "image_versions.py"):
            shutil.copy2(str(REPO / "dev" / name), str(self.source / "dev" / name))
        bin_directory = self.root / "bin"
        bin_directory.mkdir()
        stub = bin_directory / "podman"
        stub.write_text(PODMAN_STUB.format(python=sys.executable))
        stub.chmod(0o755)
        self.state = self.root / "state.json"
        self.log = self.root / "podman.log"
        self.env = dict(
            os.environ,
            PATH=str(bin_directory) + os.pathsep + os.environ["PATH"],
            STUB_STATE=str(self.state),
            STUB_LOG=str(self.log),
        )

    def up(self, play):
        self.state.write_text(
            json.dumps(
                {
                    "play": play,
                    "containers": {
                        "orders-web-main": ["sha256:aaa", "localhost/shop-app:1"]
                    },
                    "labels": {"sha256:aaa": BACKEND},
                }
            )
        )
        return REAL_RUN(
            ["bash", str(self.source / "dev/dev.sh"), "up"],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            universal_newlines=True,
            check=False,
            env=self.env,
        )

    def test_a_started_dev_writes_the_file_and_a_failed_start_leaves_none(self):
        versions = self.source / "build/versions"
        result = self.up(0)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual(
            (versions / "orders_version.txt").read_text(),
            "0.2.2.a1b2c3d4e5f6\n2026-12-12T09:30:00\n",
        )
        self.assertEqual(
            sorted(p.name for p in versions.iterdir()), ["orders_version.txt"]
        )
        # A failed start: the earlier file is gone, no new one is written.
        result = self.up(125)
        self.assertNotEqual(result.returncode, 0)
        self.assertFalse(versions.exists())
        calls = [json.loads(line) for line in self.log.read_text().splitlines()]
        self.assertNotIn(["container", "inspect"], [call[:2] for call in calls[-2:]])


if __name__ == "__main__":
    unittest.main()
