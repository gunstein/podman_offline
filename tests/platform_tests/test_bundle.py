"""Build real bundle archives with only the Podman subprocess stubbed."""

import contextlib
import hashlib
import io
import json
import os
import shutil
import subprocess
import sys
import tarfile
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import bundle
import rpms
import yaml
from deployment import common

from helpers.bundle_fixture import BundleFixture
from helpers.catalog_fixture import REPO
from helpers.product_fixture import copied_image, write_image
from helpers.version_fixture import write_version

# The real function: BundleFixture replaces subprocess.run.
subprocess_run = subprocess.run


def member(tar, name):
    """The bytes of one regular file in an archive."""
    stream = tar.extractfile(name)
    assert stream is not None, name
    return stream.read()


class BundleTests(BundleFixture):
    def test_host_preparation_ships_the_real_helper(self):
        source = Path(__file__).resolve().parents[2] / "scripts"
        for name in ("prepare-host.sh",):
            (bundle.ROOT / "scripts" / name).write_bytes((source / name).read_bytes())
        bundle.build(build=1, git_hash="abc1234")
        with tarfile.open(str(self.release_rpm("myproduct-app-1.2.3-1"))) as archive:
            for name in ("prepare-host.sh",):
                contents = self.archive_bytes(archive, "scripts/" + name)
                self.assertEqual(contents, (source / name).read_bytes())

    def test_build_contents_and_modes(self):
        built = bundle.build(build=1, git_hash="abc1234")
        path = self.release_rpm("myproduct-app-1.2.3-1")
        self.assertEqual(path.name, "myproduct-app-1.2.3-1-1.2.3-1.noarch.rpm")
        self.assertEqual(built, [path])
        # The delivery: exactly this run's release RPM and the tools RPM.
        self.assertEqual(
            sorted(p.name for p in (bundle.DIST / "delivery").iterdir()),
            [path.name, "myproduct-tools.rpm"],
        )
        # Local images come from Podman's storage, with their own image IDs.
        podman = [c for c in self.process.call_args_list if c[0][0][0] == "podman"]
        self.assertEqual(
            [command for ((command,), _) in podman],
            [
                ["podman", "push", "--quiet", "--format", "v2s2", image]
                + ["oci:images:" + image]
                for image in ("localhost/app:1", "localhost/init:1")
            ],
        )
        # This invocation's private stage, removed when the build is done.
        release = Path(podman[0][1]["cwd"])
        self.assertEqual(release.parent.parent, bundle.STAGE)
        self.assertEqual(release.name, "myproduct-app-1.2.3-1")
        self.assertEqual(list(bundle.STAGE.iterdir()), [])
        with tarfile.open(str(path)) as archive:
            prefix = "myproduct-app-1.2.3-1/"
            regular = {
                m.name[len(prefix) :] for m in archive.getmembers() if m.isfile()
            }
            blobs = {name for name in regular if name.startswith("images/blobs/")}
            self.assertEqual(len(blobs), 4)  # a manifest and a configuration each
            self.assertFalse(
                any(
                    member.name.startswith(prefix + "dev/")
                    for member in archive.getmembers()
                )
            )
            self.assertEqual(
                regular - blobs,
                {
                    "VERSION",
                    "bundle.yaml",
                    "deploy.sh",
                    "deployment/__init__.py",
                    "deployment/__main__.py",
                    # The tools RPM's modules (BundleFixture) are in the package.
                    "deployment/arguments.py",
                    "deployment/output.py",
                    "README.md",
                    "scripts/prepare-host.sh",
                    "quadlet/template.kube",
                    "quadlet/template.network",
                    "images/index.json",
                    "images/images.txt",
                    "components/app/manifests/app.yaml",
                    "app_version.txt",
                },
            )
            # Version and Git hash, then the build time as date +%Y-%m-%dT%T.
            version_line, built_at = (
                self.archive_bytes(archive, "app_version.txt").decode().splitlines()
            )
            self.assertEqual(version_line, "1.2.3.abc1234")
            self.assertRegex(built_at, r"^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d$")
            self.assertEqual(
                self.archive_bytes(archive, "images/images.txt"),
                b"localhost/app:1\nlocalhost/init:1\n",
            )
            # Ownership is the spec's (tests/platform_tests/test_rpms.py).
            for name in ("deploy.sh", "scripts/prepare-host.sh"):
                self.assertEqual(archive.getmember(prefix + name).mode, 0o755)
            self.assertEqual(archive.getmember(prefix + "bundle.yaml").mode, 0o644)

    def test_real_package_and_nested_files_ship_without_bytecode_or_old_module(self):
        source = Path(__file__).resolve().parents[2] / "deployment"
        for path in source.glob("*.py"):
            self.write("deployment/" + path.name, path.read_text())
        self.write("deployment/__pycache__/cached.cpython-312.pyc", "bytecode excluded")
        self.write("deployment/stray.pyo", "bytecode excluded")
        bundle.build(build=1, git_hash="abc1234")
        with tarfile.open(str(self.release_rpm("myproduct-app-1.2.3-1"))) as archive:
            names = {member.name for member in archive.getmembers()}
            for path in source.glob("*.py"):
                self.assertIn("myproduct-app-1.2.3-1/deployment/" + path.name, names)
            self.assertNotIn("myproduct-app-1.2.3-1/deploy.py", names)
            self.assertFalse(
                any(
                    "__pycache__" in name or name.endswith((".pyc", ".pyo"))
                    for name in names
                )
            )

    def test_package_symlink_cannot_bundle_declared_private_state(self):
        self.write(
            "components/app/config.yaml",
            "SECRET_FILES:\n  generated-files:\n  - path: private\n    generate:\n    - token\n",
        )
        private = self.write("components/app/private/token", "private-fixture")
        (self.root / "deployment/alias.py").symlink_to(private)
        with self.assertRaisesRegex(bundle.BundleError, "generated secret"):
            bundle.build(build=1, git_hash="abc1234")
        self.process.assert_not_called()

    def test_external_secret_source_and_directory_alias_are_private_without_generation(
        self,
    ):
        private = self.write("outside-credentials/key", "private-fixture")
        self.write("components/app/files/public", "public-fixture")
        alias = self.root / "components/app/files/alias"
        for source in (private, private.parent):
            self.write(
                "components/app/config.yaml",
                yaml.safe_dump({"SECRET_FILES": {"private": [{"path": str(source)}]}}),
            )
            alias.symlink_to(source, target_is_directory=source.is_dir())
            with self.assertRaisesRegex(bundle.BundleError, "secret|without symlinks"):
                bundle.build(build=1, git_hash="abc1234")
            self.process.assert_not_called()
            alias.unlink()

    def test_generated_volume_file_alias_stays_out_of_offline_archive(self):
        self.write(
            "components/app/config.yaml",
            yaml.safe_dump(
                {
                    "VOLUME_FILES": {
                        "private": [{"path": "private", "generate": ["key"]}]
                    }
                }
            ),
        )
        private = self.write("components/app/private/key", "private-fixture")
        self.write("components/app/files/public", "public-fixture")
        (self.root / "components/app/files/alias").symlink_to(private)
        with self.assertRaisesRegex(bundle.BundleError, "secret|without symlinks"):
            bundle.build(build=1, git_hash="abc1234")
        self.process.assert_not_called()

    def test_optional_files_tree_is_included(self):
        self.write("components/app/files/templates/nested/example.txt", "example\n")
        bundle.build(build=1, git_hash="abc1234")
        with tarfile.open(str(self.release_rpm("myproduct-app-1.2.3-1"))) as archive:
            self.assertEqual(
                self.archive_bytes(
                    archive, "components/app/files/templates/nested/example.txt"
                ),
                b"example\n",
            )

    def test_generated_secret_under_shipped_files_is_rejected(self):
        """Refuse a bundle that would copy a declared generated secret."""
        for config in ("components/app/config.yaml",):
            with self.subTest(config=config):
                self.write(
                    config,
                    "SECRET_FILES:\n  generated-files:\n  - path: files/private\n    generate:\n    - token\n",
                )
                self.write(
                    "components/app/files/private/token", "synthetic-private-value"
                )
                with self.assertRaisesRegex(bundle.BundleError, "generated secret"):
                    bundle.build(build=1, git_hash="abc1234")
                self.process.assert_not_called()
                self.assertFalse(bundle.DIST.exists())
                (self.root / config).unlink()

    def test_shipped_symlink_cannot_copy_a_generated_secret(self):
        """Reject a files alias pointing at a private generated file or directory."""
        self.write(
            "components/app/config.yaml",
            "SECRET_FILES:\n  generated-files:\n  - path: private\n    generate:\n    - token\n",
        )
        secret = self.write("components/app/private/token", "synthetic-private-value")
        (self.root / "components/app/files").mkdir()
        for target in (secret, secret.parent):
            with self.subTest(target=target.name):
                alias = self.root / "components/app/files/alias"
                alias.symlink_to(target, target_is_directory=target.is_dir())
                with self.assertRaisesRegex(
                    bundle.BundleError, "generated secret|without symlinks"
                ):
                    bundle.build(build=1, git_hash="abc1234")
                self.process.assert_not_called()
                self.assertFalse(bundle.DIST.exists())
                alias.unlink()

    def test_private_credentials_and_symlink_aliases_cannot_enter_archives(self):
        """Externally delivered keys are private without any generation declaration."""
        component = self.root / "components/app"
        for base in (
            "credentials",
            "components/app/credentials",
            "build/dev/app/credentials",
        ):
            key = self.write(
                base + "/todo/client.key", "externally-delivered-private-key"
            )
            guard = bundle.generated_secret_guard([self.root, component])
            for source in (key, key.parent, key.parent.parent):
                with self.subTest(base=base, source=source.name):
                    with self.assertRaisesRegex(bundle.BundleError, "credentials"):
                        guard(source.parent, [source.name])
                    alias = self.root / "components/app/files/alias"
                    alias.parent.mkdir(exist_ok=True)
                    alias.symlink_to(source, target_is_directory=source.is_dir())
                    with self.assertRaisesRegex(bundle.BundleError, "credentials"):
                        guard(alias.parent, [alias.name])
                    alias.unlink()
        alias = self.root / "components/app/files/alias"
        alias.symlink_to(key.parent, target_is_directory=True)
        with self.assertRaisesRegex(bundle.BundleError, "credentials|without symlinks"):
            bundle.build(build=1, git_hash="abc1234")
        self.assertFalse(bundle.DIST.exists())
        self.process.assert_not_called()

    def test_multiple_files_documents_flow_maps_and_init_containers(self):
        self.write(
            "components/app/manifests/second.yaml",
            """# Empty document
---
kind: Pod
spec:
  containers: [{image: 'registry.firma.no/team/app:1'}]
  initContainers: [{image: 'localhost/init:1'}]
---
kind: Pod
spec:
  containers:
  - image: "localhost/app:1" # duplicate
    imagePullPolicy: Never
---
kind: ConfigMap
data: {image: ignored}
""",
        )
        self.assertEqual(
            bundle.manifest_images(),
            [
                "localhost/app:1",
                "localhost/init:1",
                "registry.firma.no/team/app:1",
            ],
        )

    def test_unsupported_kinds_fail_before_podman_or_stage_changes(self):
        """A Deployment or List would bypass lifecycle checks; refuse it at build."""
        old = self.write("build/bundle/keep", "previous build")
        for kind in ("Deployment", "List", None):
            with self.subTest(kind=kind):
                self.write(
                    "components/app/manifests/bad.yaml",
                    yaml.safe_dump(
                        {
                            "kind": kind,
                            "spec": {
                                "template": {
                                    "spec": {"containers": [{"image": "localhost/a:1"}]}
                                }
                            },
                        }
                    ),
                )
                with self.assertRaisesRegex(
                    bundle.BundleError, "bad.yaml: unsupported resource kind"
                ):
                    bundle.build(build=1, git_hash="abc1234")
        self.assertEqual(old.read_text(), "previous build")
        self.process.assert_not_called()
        self.assertFalse(bundle.DIST.exists())

    def test_invalid_image_fails_before_stage_is_removed_or_podman_runs(self):
        old = self.write("build/bundle/keep", "previous build")
        self.write(
            "components/app/manifests/bad.yaml",
            "kind: Pod\nspec:\n  initContainers:\n  - image: team/app:1\n",
        )
        with self.assertRaisesRegex(bundle.BundleError, "team/app:1.*fully qualified"):
            bundle.build(build=1, git_hash="abc1234")
        self.assertEqual(old.read_text(), "previous build")
        self.process.assert_not_called()
        self.assertFalse(bundle.DIST.exists())

    def test_image_validation_errors_are_bundle_errors(self):
        for image in (
            "postgres:16",
            "team/app:1",
            "@@IMAGE@@",
            "localhost/app:@@TAG@@",
            None,
        ):
            with self.subTest(image=image):
                self.write(
                    "components/app/manifests/app.yaml",
                    yaml.safe_dump(
                        {"kind": "Pod", "spec": {"containers": [{"image": image}]}}
                    ),
                )
                with self.assertRaises(bundle.BundleError):
                    bundle.manifest_images()
                self.assertEqual(
                    bundle.main(["--build", "1", "--git-hash", "abc1234"]), 1
                )
                self.assertIn("ERROR:", self.errors.getvalue())
                self.assertNotIn("Traceback", self.errors.getvalue())
        self.process.assert_not_called()

    def test_no_images_or_no_manifests(self):
        manifest = self.write(
            "components/app/manifests/app.yaml", "---\nkind: ConfigMap\n"
        )
        with self.assertRaisesRegex(bundle.BundleError, "No images"):
            bundle.build(build=1, git_hash="abc1234")
        manifest.unlink()
        with self.assertRaisesRegex(common.DeployError, "at least one"):
            bundle.build(build=1, git_hash="abc1234")
        self.process.assert_not_called()

    def test_invalid_yaml_returns_error_without_podman(self):
        self.write("components/app/manifests/app.yaml", "spec: [")
        self.assertEqual(bundle.main(["--build", "1", "--git-hash", "abc1234"]), 1)
        self.assertIn("ERROR:", self.errors.getvalue())
        self.assertNotIn("Traceback", self.errors.getvalue())
        self.process.assert_not_called()

    def test_duplicate_manifest_keys_fail_before_build(self):
        self.write(
            "components/app/manifests/app.yaml",
            "spec:\n  containers:\n  - image: localhost/first:1\n"
            "    image: localhost/second:1\n",
        )
        self.assertEqual(bundle.main(["--build", "1", "--git-hash", "abc1234"]), 1)
        self.assertIn("line 4", self.errors.getvalue())
        self.assertNotIn("Traceback", self.errors.getvalue())
        self.process.assert_not_called()
        self.assertFalse(bundle.STAGE.exists())

    def test_failed_copy_returns_one_without_final_bundle(self):
        self.process.side_effect = subprocess.CalledProcessError(1, "podman push")
        self.assertEqual(bundle.main(["--build", "1", "--git-hash", "abc1234"]), 1)
        self.assertIn("ERROR:", self.errors.getvalue())
        self.assertFalse(bundle.DIST.exists())

    def test_an_interrupted_rpm_build_is_completed_by_the_retry(self):
        """The retry has another build time; it is the same build."""

        def at(built_at):
            clock = mock.Mock(strftime=mock.Mock(return_value=built_at))
            return mock.patch.object(bundle, "time", clock)

        with at("2026-12-14T10:00:00"), mock.patch.object(
            rpms, "rpmbuild", side_effect=KeyboardInterrupt
        ):
            with self.assertRaises(KeyboardInterrupt):
                bundle.build(build=1, git_hash="abc1234")
        # The build is claimed for this content; no RPM and no delivery yet.
        self.assertEqual(
            [p.name for p in (bundle.DIST / "rpm").iterdir()],
            ["myproduct-app-1.2.3-1-1.2.3-1.noarch.rpm" + rpms.BUNDLE_SUFFIX],
        )
        self.assertFalse((bundle.DIST / "delivery").exists())
        with at("2026-12-14T11:30:00"):
            (rpm,) = bundle.build(build=1, git_hash="abc1234")
        self.assertEqual(rpm, self.release_rpm("myproduct-app-1.2.3-1"))
        self.assertEqual(list(bundle.STAGE.iterdir()), [])

    def test_other_content_needs_a_new_build_number(self):
        """Other files, images or dependency ranges are other content."""
        self.write_component_catalog()
        versions = {"app1": "1.2.3", "platform": "1.0.0"}
        (rpm,) = bundle.build(["app1"], build=1, versions=versions, git_hash="abc1234")
        before = rpm.read_bytes()
        delivery = bundle.DIST / "delivery"
        # The same content again: reused.
        self.assertEqual(
            bundle.build(["app1"], build=1, versions=versions, git_hash="abc1234"),
            [rpm],
        )
        changes = {
            "a dependency range": lambda: versions.update(platform="1.1.0"),
            "an image": lambda: self.write(
                "components/app1/manifests/pod.yaml",
                "kind: Pod\nspec: {containers: [{image: 'localhost/app1:2'}]}\n",
            ),
            "a file": lambda: self.write(
                "components/app1/config.defaults.yaml", "HTTPS_PORT: 9443\n"
            ),
        }
        for change, apply in changes.items():
            with self.subTest(change=change):
                saved = dict(versions)
                pod = (self.root / "components/app1/manifests/pod.yaml").read_text()
                defaults = (
                    self.root / "components/app1/config.defaults.yaml"
                ).read_text()
                apply()
                with self.assertRaisesRegex(
                    rpms.RpmError,
                    "already exists with other content.*app1 a new build number",
                ):
                    bundle.build(
                        ["app1"], build=1, versions=versions, git_hash="abc1234"
                    )
                self.assertEqual(rpm.read_bytes(), before)
                self.assertFalse(delivery.exists())
                versions.clear()
                versions.update(saved)
                self.write("components/app1/manifests/pod.yaml", pod)
                self.write("components/app1/config.defaults.yaml", defaults)
        (rpm_2,) = bundle.build(
            ["app1"], build=2, versions=dict(versions, platform="1.1.0"),
            git_hash="abc1234",
        )  # fmt: skip
        self.assertEqual(rpm_2.name, "myproduct-app1-1.2.3-2-1.2.3-2.noarch.rpm")

    def test_an_omitted_build_number_is_build_1(self):
        """Omitting --build, --build 1 and --build=1 make the same release."""
        name = "myproduct-app-1.2.3-1-1.2.3-1.noarch.rpm"
        record = bundle.DIST / "rpm" / (name + rpms.BUNDLE_SUFFIX)
        delivery = bundle.DIST / "delivery"
        with mock.patch.object(bundle, "time") as clock:
            clock.strftime.return_value = "2026-12-21T10:00:00"
            self.assertEqual(bundle.main(["app", "--git-hash", "abc1234"]), 0)
        rpm = bundle.DIST / "rpm" / name
        content, recorded = rpm.read_bytes(), record.read_bytes()
        with tarfile.open(str(rpm)) as archive:
            descriptor = yaml.safe_load(self.archive_bytes(archive, "bundle.yaml"))
            stamp = self.archive_bytes(archive, "app_version.txt").decode()
        self.assertEqual(descriptor["build"], 1)
        self.assertEqual(stamp.splitlines(), ["1.2.3.abc1234", "2026-12-21T10:00:00"])
        with mock.patch.object(bundle, "time") as clock, mock.patch.object(
            rpms, "rpmbuild"
        ) as build_rpm:
            clock.strftime.return_value = "2026-12-21T11:00:00"
            for given in (["--build", "1"], ["--build=1"], []):
                with self.subTest(given=given):
                    (delivery / name).unlink()
                    self.assertEqual(bundle.main(given + ["--git-hash", "abc1234"]), 0)
                    self.assertEqual((delivery / name).read_bytes(), content)
                    self.assertEqual(record.read_bytes(), recorded)
            build_rpm.assert_not_called()
        # The Python entry point has the same default.
        self.assertEqual(bundle.build(git_hash="abc1234"), [rpm])
        # An explicit number never changes what a later omission means.
        (rpm_42,) = bundle.build(build=42, git_hash="abc1234")
        self.assertEqual(rpm_42.name, "myproduct-app-1.2.3-42-1.2.3-42.noarch.rpm")
        self.assertEqual(bundle.build(git_hash="abc1234"), [rpm])
        # Other content under the default is refused like under --build 1.
        self.assertEqual(bundle.main(["--git-hash", "fedcba98"]), 1)
        self.assertIn("already exists with other content", self.errors.getvalue())
        self.assertEqual(rpm.read_bytes(), content)
        self.assertEqual(record.read_bytes(), recorded)
        self.assertFalse(delivery.exists())

    def test_independent_builds_have_the_same_name_and_content_record(self):
        # Copy the inputs before either job has a stage or a publication record.
        with tempfile.TemporaryDirectory() as directory:
            other = Path(directory) / "source"
            shutil.copytree(str(self.root), str(other))
            (first,) = bundle.build(["app"], git_hash="abc1234")
            with mock.patch.multiple(
                bundle, ROOT=other, DIST=other / "dist", STAGE=other / "build/bundle"
            ):
                (second,) = bundle.build(["app"], git_hash="abc1234")
            self.assertEqual(second, other / "dist/rpm" / first.name)
            self.assertTrue(second.is_file())
            record = first.name + rpms.BUNDLE_SUFFIX
            self.assertEqual(
                (first.parent / record).read_bytes(),
                (second.parent / record).read_bytes(),
            )

    def test_every_component_of_a_build_gets_the_default_build_number(self):
        self.write_component_catalog()
        delivery = bundle.DIST / "delivery"
        with mock.patch.object(bundle, "checkout_hash", return_value="abc1234"):
            self.assertEqual(bundle.main([]), 0)
            selected = [
                "myproduct-app1-1.2.3-1-1.2.3-1.noarch.rpm",
                "myproduct-help-1.2.3-1-1.2.3-1.noarch.rpm",
                "myproduct-tools.rpm",
            ]
            self.assertCountEqual(
                [p.name for p in delivery.iterdir()],
                selected
                + [
                    "myproduct-app2-1.2.3-1-1.2.3-1.noarch.rpm",
                    "myproduct-identity-1.1.0-1-1.1.0-1.noarch.rpm",
                    "myproduct-platform-1.0.0-1-1.0.0-1.noarch.rpm",
                ],
            )
            self.assertEqual(bundle.main(["app1", "help"]), 0)
            self.assertCountEqual([p.name for p in delivery.iterdir()], selected)
            args = ["app1", "--version", "app1=2.0.0", "--version", "platform=1.4.0"]
            self.assertEqual(bundle.main(args), 0)
        release = "myproduct-app1-2.0.0-1"
        with tarfile.open(str(delivery / (release + "-2.0.0-1.noarch.rpm"))) as archive:
            descriptor = yaml.safe_load(member(archive, release + "/bundle.yaml"))
        self.assertEqual(
            descriptor["requires"], {"platform": {"min": "1.4.0", "before": "2.0.0"}}
        )

    def test_an_invalid_build_number_is_never_replaced_by_the_default(self):
        delivery = bundle.DIST / "delivery"
        for value in (0, False, ""):
            with self.subTest(value=value), self.assertRaisesRegex(
                bundle.BundleError, "invalid build number"
            ):
                bundle.build(build=value, git_hash="abc1234")
        for bad in ("0", "-1", "", "01", "1.0", "abc"):
            for given in (["--build", bad], ["--build=" + bad]):
                with self.subTest(given=given):
                    delivery.mkdir(parents=True, exist_ok=True)
                    (delivery / "earlier.rpm").write_text("earlier")
                    self.errors.seek(0)
                    self.errors.truncate()
                    self.assertEqual(bundle.main(given + ["--git-hash", "abc1234"]), 1)
                    self.assertIn("invalid build number", self.errors.getvalue())
                    self.assertFalse(delivery.exists())
                    self.assertFalse((bundle.DIST / "rpm").exists())
        self.process.assert_not_called()

    def test_main_success(self):
        self.assertEqual(bundle.main(["--build", "1", "--git-hash", "abc1234"]), 0)
        self.assertIn("PASS: ./build-bundle.sh completed", self.output.getvalue())

    def test_tools_builds_only_the_tools_rpm(self):
        """--tools: the one other build."""
        (bundle.DIST / "delivery").mkdir(parents=True)
        (bundle.DIST / "delivery/myproduct-app-1.2.3-1-1.2.3-1.noarch.rpm").touch()
        self.assertEqual(bundle.main(["--tools"]), 0)
        self.assertEqual(
            [p.name for p in (bundle.DIST / "delivery").iterdir()],
            ["myproduct-tools.rpm"],
        )
        self.assertEqual(
            [c[0][0][0] for c in self.process.call_args_list], ["rpmbuild"]
        )

    def test_usage_errors_build_nothing_and_remove_the_delivery(self):
        """A refused command leaves no earlier delivery; --help changes nothing."""
        delivery = bundle.DIST / "delivery"
        for arguments, message in (
            (["--build"], "--build: expected one argument"),
            (["--build", "1", "--build=2"], "--build given more than once"),
            (["--version", "app=1.0.0", "--version", "app=2.0.0"], "more than once"),
            (["--build", "1", "--version", "app"], "--version"),
            (["--tools", "app"], "--tools takes no components"),
            (["--tools", "--build", "1"], "--tools takes no components"),
            (["--tools", "--version", "app=1.2.3"], "--tools takes no components"),
            (["--tools", "--git-hash", "abc1234"], "--tools takes no components"),
        ):
            with self.subTest(arguments=arguments):
                delivery.mkdir(parents=True, exist_ok=True)
                (delivery / "earlier.rpm").write_text("earlier")
                self.errors.seek(0)
                self.errors.truncate()
                self.assertEqual(bundle.main(arguments), 2)
                self.assertIn(message, self.errors.getvalue())
                self.assertFalse(delivery.exists())
        delivery.mkdir()
        previous = delivery / "earlier.rpm"
        previous.write_text("earlier")
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(bundle.main(["--help"]), 0)
        self.assertEqual(previous.read_text(), "earlier")
        self.process.assert_not_called()

    def test_registry_pulls_are_sorted_and_localhost_names_are_preserved(self):
        """Pull each remote name once, including localhost:port, and never build."""
        self.process.side_effect = None
        bundle.pull_images(
            [
                "registry.example.test/team/app:1",
                "localhost/app:1",
                "localhost:5000/test:2",
                "registry.example.test/team/app:1",
            ]
        )
        self.assertEqual(
            self.process.call_args_list,
            [
                mock.call(
                    ["podman", "pull", "--policy=always", image],
                    check=True,
                    stdout=subprocess.PIPE,
                    stderr=subprocess.PIPE,
                )
                for image in (
                    "localhost:5000/test:2",
                    "registry.example.test/team/app:1",
                )
            ],
        )

    def test_registry_images_are_copied_from_the_registry_unchanged(self):
        """Skopeo fetches them for the customers' platform; Podman's storage is unused."""
        self.write(
            "components/app/manifests/remote.yaml",
            "kind: Pod\nspec: {containers: [{image: 'registry.example.test/app:2'},"
            " {image: 'localhost:5000/test:2'}]}\n",
        )
        bundle.build(build=1, git_hash="abc1234")
        skopeo = [c for c in self.process.call_args_list if c[0][0][0] == "skopeo"]
        self.assertEqual(
            [command for ((command,), _) in skopeo],
            [
                ["skopeo", "copy", "--quiet", "--preserve-digests"]
                + ["--override-os", "linux", "--override-arch", "amd64"]
                + ["docker://" + image, "oci:images:" + image]
                for image in ("localhost:5000/test:2", "registry.example.test/app:2")
            ],
        )
        images = ["localhost/app:1", "localhost/init:1", "localhost:5000/test:2",
                  "registry.example.test/app:2"]  # fmt: skip
        self.assertEqual(self.copied(), images)
        with tarfile.open(str(self.release_rpm("myproduct-app-1.2.3-1"))) as archive:
            listed = self.archive_bytes(archive, "images/images.txt").decode()
            index = json.loads(self.archive_bytes(archive, "images/index.json"))
        self.assertEqual(listed.splitlines(), images)
        self.assertEqual(
            [
                entry["annotations"]["org.opencontainers.image.ref.name"]
                for entry in index["manifests"]
            ],
            images,
        )

    def test_a_local_image_needs_podman_before_anything_is_built(self):
        """A build container has none; a registry image needs only Skopeo."""
        which = shutil.which
        without = mock.patch.object(
            shutil, "which", lambda name: None if name == "podman" else which(name)
        )
        with without, self.assertRaisesRegex(
            bundle.BundleError, "app: image 'localhost/app:1' is read from Podman's"
        ):
            bundle.build(git_hash="abc1234")
        self.process.assert_not_called()
        self.assertFalse((bundle.DIST / "rpm").exists())
        manifest = self.root / "components/app/manifests/app.yaml"
        text = manifest.read_text().replace("localhost/", "localhost:5000/")
        manifest.write_text(text)
        with without:
            bundle.build(git_hash="abc1234")
        self.assertEqual(
            self.copied(), ["localhost:5000/app:1", "localhost:5000/init:1"]
        )

    def test_an_image_for_another_platform_is_refused(self):
        for platform in ("linux/arm64", "windows/amd64"):

            def other(args, check, platform=platform, **kwargs):
                layout = Path(kwargs["cwd"], "images")
                write_image(layout, copied_image(args), "app", platform)

            self.process.side_effect = other
            with self.subTest(platform), self.assertRaisesRegex(
                rpms.RpmError,
                f"Image localhost/app:1 is for {platform}, not linux/amd64",
            ):
                bundle.build(build=1, git_hash="abc1234")
            # The build number is not claimed.
            self.assertFalse((bundle.DIST / "rpm").exists())

    def test_a_wrong_copy_is_refused_before_the_build_number_is_used(self):
        """The copying command reports success, but the layout is not what was asked for."""

        def skip_init(layout, image):
            if image != "localhost/init:1":
                write_image(layout, image, image)

        def rename_init(layout, image):
            write_image(layout, image.replace("init", "other"), image)

        def twice(layout, image):
            write_image(layout, image, image)
            write_image(layout, image, image)

        def nameless(layout, image):
            write_image(layout, image, image)
            index = json.loads((layout / "index.json").read_text())
            index["manifests"][0].pop("annotations", None)
            (layout / "index.json").write_text(json.dumps(index))

        def not_json(layout, image):
            (layout / "index.json").write_text("{")

        both = "not localhost/app:1, localhost/init:1"
        for copy, message in (
            (skip_init, "The copied images are localhost/app:1, " + both),
            (rename_init, "localhost/app:1, localhost/other:1, " + both),
            (twice, "localhost/app:1, localhost/app:1, .*" + both),
            (nameless, "Cannot read the copied images: KeyError: 'annotations'"),
            (not_json, "Cannot read the copied images: JSONDecodeError"),
            (lambda layout, image: None, "Cannot read .*: FileNotFoundError"),
        ):

            def command(args, copy=copy, **kwargs):
                copy(Path(kwargs["cwd"], "images"), copied_image(args))

            self.process.side_effect = command
            with self.subTest(message), self.assertRaisesRegex(rpms.RpmError, message):
                bundle.build(build=1, git_hash="abc1234")
            self.assertFalse((bundle.DIST / "rpm").exists())
        self.process.side_effect = self.command
        bundle.build(build=1, git_hash="abc1234")

    def test_a_value_of_another_type_is_an_ordinary_error(self):
        name = "org.opencontainers.image.ref.name"
        for case, change in {
            "name": lambda entry: entry["annotations"].update({name: None}),
            "digest": lambda entry: entry.update(digest=None),
            "list": lambda entry: (self.layout / "images.txt").write_bytes(b"\xff"),
        }.items():
            with self.subTest(case):
                self.layout = self.root / case
                write_image(self.layout, "localhost/app:1", "content")
                (self.layout / "images.txt").write_text("localhost/app:1\n")
                index = json.loads((self.layout / "index.json").read_text())
                change(index["manifests"][0])
                (self.layout / "index.json").write_text(json.dumps(index))
                with self.assertRaisesRegex(rpms.RpmError, "Cannot read the copied"):
                    rpms.image_identity(self.layout)

    def test_an_image_with_text_outside_ascii_is_read_in_any_locale(self):
        layout = self.root / "layout"
        write_image(layout, "localhost/app:1", "content")
        (layout / "images.txt").write_text("localhost/app:1\n")
        index = json.loads((layout / "index.json").read_text())
        manifest = layout / "blobs" / index["manifests"][0]["digest"].replace(":", "/")
        config = {
            "os": "linux",
            "architecture": "amd64",
            "config": {"Labels": "bl\xe5"},
        }
        (layout / "blobs/sha256/config").write_text(
            json.dumps(config, ensure_ascii=False), encoding="utf-8"
        )
        manifest.write_text('{"config": {"digest": "sha256:config"}}')
        result = subprocess_run(
            [sys.executable, "-B", "-X", "utf8=0", "-c"]
            + [
                "import pathlib, rpms, sys; rpms.image_identity(pathlib.Path(sys.argv[1]))"
            ]
            + [str(layout)],
            cwd=str(Path(rpms.__file__).resolve().parent),
            env=dict(os.environ, LC_ALL="C", PYTHONCOERCECLOCALE="0"),
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            universal_newlines=True,
            check=False,
        )
        self.assertEqual(result.returncode, 0, result.stdout)

    def test_an_image_is_identified_by_its_name_and_id(self):
        """Not by how its layers are compressed: that changes only the manifest."""
        layout = self.root / "layout"
        write_image(layout, "localhost/app:1", "content")
        (layout / "images.txt").write_text("localhost/app:1\n")
        before = rpms.image_identity(layout)
        self.assertEqual([name for name, _ in before], ["localhost/app:1"])
        index = json.loads((layout / "index.json").read_text())
        blobs = layout / "blobs/sha256"
        manifest = json.loads(
            (blobs / index["manifests"][0]["digest"].split(":")[1]).read_text()
        )
        manifest["layers"] = [{"digest": "sha256:compressed-otherwise"}]
        (blobs / "other").write_text(json.dumps(manifest))
        index["manifests"][0]["digest"] = "sha256:other"
        (layout / "index.json").write_text(json.dumps(index))
        self.assertEqual(rpms.image_identity(layout), before)
        shutil.rmtree(str(layout))
        write_image(layout, "localhost/app:1", "other content")
        (layout / "images.txt").write_text("localhost/app:1\n")
        self.assertNotEqual(rpms.image_identity(layout), before)

    def test_failed_copy_reports_only_image_and_login_hint(self):
        """The registry's own message may contain credentials; nothing is published."""
        self.write(
            "components/app/manifests/remote.yaml",
            "kind: Pod\nspec: {containers: [{image: 'registry.example.test/app:2'}]}\n",
        )
        failed = subprocess.CalledProcessError(
            1,
            "skopeo copy",
            output=b"private-auth-token",
            stderr=b"private-auth-token",
        )

        def refused(args, **kwargs):
            if args[0] == "skopeo":
                raise failed
            self.command(args, **kwargs)

        self.process.side_effect = refused
        self.assertEqual(bundle.main(["--build", "1", "--git-hash", "abc1234"]), 1)
        self.assertIn("registry.example.test/app:2", self.errors.getvalue())
        self.assertIn("podman login registry.example.test", self.errors.getvalue())
        self.assertEqual(len(self.errors.getvalue().splitlines()), 1)
        self.assertNotIn(
            "private-auth-token", self.errors.getvalue() + self.output.getvalue()
        )
        self.assertFalse(bundle.DIST.exists())

    def test_component_default_and_dev_generated_paths_guard_materialized_aliases(self):
        """Reject symlink copies of generated dev secrets declared by every new source."""
        component = self.root / "components/app1"
        for source in (
            "components/app1/config.defaults.yaml",
            "components/app1/config.yaml",
            "config/dev.yaml",
            "build/dev/app1/config.yaml",
        ):
            with self.subTest(source=source):
                path = self.write(
                    source,
                    "SECRET_FILES:\n  generated-files:\n  - path: private\n    generate:\n    - token\n",
                )
                secret_base = (
                    "components/app1"
                    if source == "components/app1/config.yaml"
                    else "build/dev/app1"
                )
                secret = self.write(
                    secret_base + "/private/token", "private-generated-value"
                )
                alias = self.root / "files/alias"
                alias.parent.mkdir(exist_ok=True)
                alias.symlink_to(secret)
                guard = bundle.generated_secret_guard([self.root, component])
                with self.assertRaisesRegex(bundle.BundleError, "generated secret"):
                    guard(alias.parent, [alias.name])
                alias.unlink()
                path.unlink()
        self.process.assert_not_called()

    def test_component_bundles_include_only_selected_components_and_images(self):
        """Build three independent archives with matching platform versions and no local state."""
        self.write_component_catalog()
        built = bundle.build(build=1, git_hash="abc1234")
        for name, components in (
            ("platform", ("platform",)),
            ("identity", ("identity",)),
            ("app1", ("app1",)),
            ("app2", ("app2",)),
            ("help", ("help",)),
        ):
            release = (
                "myproduct-"
                + name
                + "-"
                + ({"platform": "1.0.0", "identity": "1.1.0"}.get(name, "1.2.3"))
                + "-1"
            )
            with tarfile.open(str(self.release_rpm(release))) as archive:
                prefix = release + "/"
                members = {
                    member.name[len(prefix) :] for member in archive.getmembers()
                }
                stream = archive.extractfile(prefix + "images/images.txt")
                assert stream is not None
                self.assertEqual(
                    stream.read().decode().splitlines(),
                    sorted("localhost/" + component + ":1" for component in components),
                )
                for component in ("platform", "identity", "app1", "app2", "help"):
                    self.assertEqual(
                        "components/" + component + "/manifests/pod.yaml" in members,
                        component in components,
                    )
                    self.assertNotIn(
                        "components/" + component + "/config.yaml", members
                    )
                self.assertNotIn("config/dev.yaml", members)
                self.assertFalse(
                    any(
                        "__pycache__" in name or name.endswith(".pyc")
                        for name in members
                    )
                )
                for component in components:
                    self.assertIn(
                        "components/" + component + "/config.defaults.yaml", members
                    )
                # The version is compiled into bundle.yaml; no component.yaml
                # ships, only the informational root VERSION.
                self.assertNotIn("components/platform/component.yaml", members)
                self.assertNotIn("components/identity/component.yaml", members)
                version_file = archive.extractfile(prefix + "VERSION")
                assert version_file is not None
                self.assertEqual(
                    version_file.read().decode().strip(),
                    {"platform": "1.0.0", "identity": "1.1.0"}.get(name, "1.2.3"),
                )
                descriptor_file = archive.extractfile(prefix + "bundle.yaml")
                assert descriptor_file is not None
                descriptor = yaml.safe_load(descriptor_file.read())
                self.assertEqual(descriptor["name"], name)
                self.assertEqual(
                    descriptor["version"],
                    {"platform": "1.0.0", "identity": "1.1.0"}.get(name, "1.2.3"),
                )
                # Without route or client files only the gateway is required.
                self.assertEqual(
                    descriptor["requires"],
                    {}
                    if name == "platform"
                    else {"platform": {"min": "1.0.0", "before": "2.0.0"}},
                )
                self.assertNotIn("checksums.sha256", members)

        # In dependency order, and delivered with the tools RPM.
        self.assertEqual(
            [rpm.name for rpm in built],
            [
                "myproduct-platform-1.0.0-1-1.0.0-1.noarch.rpm",
                "myproduct-identity-1.1.0-1-1.1.0-1.noarch.rpm",
                "myproduct-app1-1.2.3-1-1.2.3-1.noarch.rpm",
                "myproduct-app2-1.2.3-1-1.2.3-1.noarch.rpm",
                "myproduct-help-1.2.3-1-1.2.3-1.noarch.rpm",
            ],
        )
        self.assertEqual(
            sorted(p.name for p in (bundle.DIST / "delivery").iterdir()),
            sorted([rpm.name for rpm in built] + ["myproduct-tools.rpm"]),
        )

    def test_selected_components_build_only_those_bundles(self):
        """A partial build validates the catalog but writes only the named bundles."""
        self.write_component_catalog()
        bundle.build(build=1, git_hash="abc1234")
        write_version(self.root / "components/app1", "1.2.4")
        self.process.reset_mock()
        bundle.build(["app1"], build=1, git_hash="abc1234")
        self.assertEqual(self.copied(), ["localhost/app1:1"])
        # The delivery: only this run's RPMs; dist/rpm/ keeps the full build's.
        self.assertEqual(
            sorted(p.name for p in (bundle.DIST / "delivery").iterdir()),
            [
                "myproduct-app1-1.2.4-1-1.2.4-1.noarch.rpm",
                "myproduct-tools.rpm",
            ],
        )
        self.assertTrue(self.release_rpm("myproduct-app2-1.2.3-1").is_file())

    def test_a_component_version_is_given_per_component(self):
        """--version sets a version, a dependency's range and its tag."""
        self.write_component_catalog()
        self.write(
            "components/app1/manifests/pod.yaml",
            yaml.safe_dump(
                {
                    "kind": "Pod",
                    "spec": {
                        "containers": [
                            {"image": "localhost/app1:@@COMPONENT_VERSION@@"}
                        ]
                    },
                }
            ),
        )
        # A client registration makes app1 require Identity.
        self.write(
            "components/app1/client.yaml",
            (REPO / "components/app1/client.yaml").read_text(),
        )
        # Only app1 is built; Identity's version differs from its declared
        # one (1.1.0), which the build then never reads, so it may be missing.
        (self.root / "components/identity/component.yaml").unlink()
        (archive,) = bundle.build(
            ["app1"],
            build=7,
            versions={"app1": "1.3.0-rc.2", "identity": "1.4.0"},
            git_hash="a1b2c3d",
        )
        self.assertEqual(
            archive.name, "myproduct-app1-1.3.0-rc.2-7-1.3.0~rc.2-7.noarch.rpm"
        )
        self.assertEqual(self.copied(), ["localhost/app1:1.3.0-rc.2"])
        root = "myproduct-app1-1.3.0-rc.2-7/"
        with tarfile.open(str(archive)) as tar:
            descriptor = yaml.safe_load(member(tar, root + "bundle.yaml"))
            manifest = member(tar, root + "components/app1/manifests/pod.yaml").decode()
            stamp = member(tar, root + "app1_version.txt").decode()
        self.assertEqual(
            (descriptor["version"], descriptor["build"]), ("1.3.0-rc.2", 7)
        )
        self.assertEqual(
            descriptor["requires"]["identity"], {"min": "1.4.0", "before": "2.0.0"}
        )
        # Without --version, a dependency keeps its declared version.
        self.assertEqual(
            descriptor["requires"]["platform"], {"min": "1.0.0", "before": "2.0.0"}
        )
        self.assertIn("localhost/app1:1.3.0-rc.2", manifest)
        self.assertEqual(stamp.splitlines()[0], "1.3.0-rc.2.a1b2c3d")

    def test_the_git_hash_comes_from_the_checkout_or_the_option(self):
        self.write_component_catalog()
        failed = subprocess.CompletedProcess([], 128, "", "not a git repository")
        self.process.side_effect = lambda args, **kwargs: failed
        with self.assertRaisesRegex(
            bundle.BundleError, "Cannot read the Git hash .*--git-hash <hash>"
        ):
            bundle.build(["help"], build=1)
        self.assertFalse(bundle.DIST.exists())
        with self.assertRaisesRegex(bundle.BundleError, "Invalid Git hash 'HEAD'"):
            bundle.build(["help"], build=1, git_hash="HEAD")
        found = subprocess.CompletedProcess([], 0, "f00dcafe\n", "")
        asked = []

        def git_or_command(args, **kwargs):
            if args[0] != "git":
                return self.command(args, **kwargs)
            asked.append([str(arg) for arg in args])
            return found

        self.process.side_effect = git_or_command
        (archive,) = bundle.build(["help"], build=1)
        # At least 8 characters, as the offline copy's scripts write it.
        self.assertEqual(
            asked, [["git", "-C", str(bundle.ROOT), "rev-parse", "--short=8", "HEAD"]]
        )
        with tarfile.open(str(archive)) as tar:
            stamp = member(tar, "myproduct-help-1.2.3-1/help_version.txt")
        self.assertTrue(stamp.startswith(b"1.2.3.f00dcafe\n"))
        # The same content under the same build number is reused.
        self.assertEqual(bundle.build(["help"], build=1), [archive])
        for bad in ("0", "01", "1.0", "x"):
            with self.subTest(build=bad):
                with self.assertRaisesRegex(bundle.BundleError, "invalid build number"):
                    bundle.build(["help"], build=bad, git_hash="abc1234")

    def test_unknown_selected_component_builds_nothing(self):
        self.write_component_catalog()
        with self.assertRaisesRegex(
            common.DeployError, "Unknown component reports; see bundles.yaml"
        ):
            bundle.build(["app1", "reports"], build=1, git_hash="abc1234")
        self.process.assert_not_called()
        self.assertFalse(bundle.DIST.exists())

    def test_sha256_reads_more_than_one_chunk(self):
        path = self.root / "large.bin"
        data = bytes(range(256)) * 8193
        path.write_bytes(data)
        self.assertEqual(rpms.sha256(path), hashlib.sha256(data).hexdigest())


if __name__ == "__main__":
    unittest.main()
