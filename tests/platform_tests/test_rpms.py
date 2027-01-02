"""Release RPMs built by ./build-bundle.sh with rpmbuild.

Skipped where rpmbuild is not installed. Only Podman is stubbed; rpmbuild and
rpm run for real, and the erase guard is executed from the built package.
"""

import copy
import os
import re
import shutil
import subprocess
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

import bundle
import rpms
from deployment import catalog, common

from helpers.product_fixture import WORKER, ProductFixture
from helpers.release_names import CONTENT, package_name, without_content
from helpers.version_fixture import write_version

# The real function: ProductFixture replaces subprocess.run with a recorder.
RUN = subprocess.run


def rpm_query(path, *args):
    return RUN(
        ["rpm", "-qp", *args, str(path)],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        universal_newlines=True,
        check=True,
    ).stdout


@unittest.skipUnless(shutil.which("rpmbuild"), "rpmbuild is not installed")
class ReleaseRpmTests(ProductFixture):
    def setUp(self):
        super().setUp()
        self.product_name = "cedar"
        product: dict = copy.deepcopy(WORKER)
        product["worker"]["files"] = {"notes.txt": "public\n"}
        self.write_product(product, version="1.2.3")
        recorded = self.process.side_effect

        def command(arguments, **kwargs):
            if arguments[0] == "rpmbuild":
                return RUN(arguments, **kwargs)
            return recorded(arguments, **kwargs)

        self.process.side_effect = command

    def build(self, build=1, versions=None, built_at=None):
        """./build-bundle.sh --build <build>; built_at fixes the build time."""
        clock = mock.Mock(strftime=mock.Mock(return_value=built_at))
        with mock.patch.object(bundle, "time", clock if built_at else time):
            return bundle.build(build=build, versions=versions, git_hash="abc1234")

    def delivered(self):
        return sorted(p.name for p in (self.source / "dist/delivery").iterdir())

    def test_one_side_by_side_package_with_the_unchanged_release(self):
        (rpm,) = bundle.build(git_hash="abc1234")
        name = package_name(rpm)
        self.assertRegex(name, "^cedar-worker-1.2.3-1-[0-9a-f]{12}$")
        self.assertEqual(rpm.name, name + "-1.2.3-1.noarch.rpm")
        self.assertEqual(rpm.parent, self.source / "dist/rpm")
        self.assertEqual(self.delivered(), sorted([rpm.name, "cedar-tools.rpm"]))
        self.assertEqual(
            rpm_query(rpm, "--queryformat", "%{NAME} %{VERSION} %{RELEASE} %{ARCH}"),
            name + " 1.2.3 1 noarch",
        )
        # zstd level 3, whatever the build machine's default is.
        self.assertEqual(
            rpm_query(rpm, "--queryformat", "%{PAYLOADCOMPRESSOR} %{PAYLOADFLAGS}"),
            "zstd 3",
        )
        # No generated dependencies; nothing owned outside the release tree.
        self.assertNotIn("python", rpm_query(rpm, "--requires"))
        root = "/var/lib/cedar/releases/" + name
        listing = rpm_query(
            rpm, "--queryformat", "[%{FILEMODES:perms} %{FILEUSERNAME} %{FILENAMES}\n]"
        )
        paths = {line.split()[2]: line.split()[:2] for line in listing.splitlines()}
        self.assertTrue(all(path.startswith(root) for path in paths))
        self.assertEqual(paths[root], ["drwxr-xr-x", "root"])
        self.assertEqual(paths[root + "/deploy.sh"], ["-rwxr-xr-x", "root"])
        self.assertEqual(paths[root + "/bundle.yaml"], ["-rw-r--r--", "root"])
        self.assertIn(root + "/components/worker/files/notes.txt", paths)
        self.assertIn(root + "/images/index.json", paths)
        self.assertIn(root + "/worker_version.txt", paths)
        # rpm -V verifies the installed files.
        self.assertNotIn(root + "/checksums.sha256", paths)

    def test_a_declared_image_and_an_external_version_ship_resolved(self):
        """No component.yaml in the RPM; its version is the variable's value."""
        worker = self.source / "components/worker"
        (worker / "component.yaml").write_text(
            "images:\n  WORKER_IMAGE: team/worker:@@COMPONENT_VERSION@@\n"
        )
        manifest = worker / "manifests/10-resources.yaml"
        manifest.write_text(
            manifest.read_text().replace(
                "registry.example.test/team/worker:1",
                "registry.example.test/@@WORKER_IMAGE@@",
            )
        )
        write_version(worker, "@@$CEDAR_WORKER_VERSION@@")
        with mock.patch.object(
            common, "ENVIRON", {"CEDAR_WORKER_VERSION": "2.0.0-rc.1"}
        ):
            (rpm,) = self.build()
        self.assertEqual(
            without_content(rpm.name),
            "cedar-worker-2.0.0-rc.1-1-2.0.0~rc.1-1.noarch.rpm",
        )
        root = "/var/lib/cedar/releases/" + package_name(rpm)
        paths = rpm_query(rpm, "--queryformat", "[%{FILENAMES}\n]").split()
        self.assertIn(root + "/components/worker/manifests/10-resources.yaml", paths)
        self.assertFalse([path for path in paths if path.endswith("component.yaml")])
        # The external version is the package's version (RPM Version uses ~).
        self.assertEqual(rpm_query(rpm, "--queryformat", "%{VERSION}"), "2.0.0~rc.1")

    def test_two_builds_of_a_prerelease_are_two_packages(self):
        """The build in Name, Release and tree; Version with "~"."""
        versions = {"worker": "1.2.1-rc.2"}
        (rpm_41,) = self.build(41, versions)
        (rpm_42,) = self.build(42, versions)
        self.assertEqual(
            without_content(rpm_42.name),
            "cedar-worker-1.2.1-rc.2-42-1.2.1~rc.2-42.noarch.rpm",
        )
        query = "%{NAME} %{VERSION} %{RELEASE} %{FILENAMES}"
        self.assertEqual(
            rpm_query(rpm_42, "--queryformat", query),
            f"{package_name(rpm_42)} 1.2.1~rc.2 42 "
            f"/var/lib/cedar/releases/{package_name(rpm_42)}",
        )
        self.assertEqual(
            rpm_query(rpm_41, "--queryformat", "%{NAME} %{RELEASE}"),
            package_name(rpm_41) + " 41",
        )
        # dist/rpm/ keeps both; the delivery holds only this run's RPMs.
        self.assertTrue(rpm_41.is_file())
        self.assertEqual(self.delivered(), sorted([rpm_42.name, "cedar-tools.rpm"]))

    def guard(self, rpm, remaining, authorization=None, keep=None):
        """Run the package's %preun with a temporary /run/cedar.

        The guard requires a root-owned authorization; the test user owns it
        here, so only that one comparison names the test user's UID. keep, if
        given, receives whether the authorization still exists afterwards.
        """
        script = rpm_query(rpm, "--queryformat", "%{PREUN}")
        owner = '"$(stat -c %u "$auth")" = 0'
        self.assertIn(owner, script)
        with tempfile.TemporaryDirectory() as directory:
            record = Path(directory, "erase-authorization")
            if authorization is not None:
                record.write_text(authorization)
            script = script.replace("/run/cedar", directory).replace(
                owner, f'"$(stat -c %u "$auth")" = {os.getuid()}'
            )
            result = RUN(
                ["sh", "-c", script, "preun", str(remaining)],
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                universal_newlines=True,
                check=False,
            )
            if keep is not None:
                keep.append(record.exists())
            return result

    def test_erase_needs_a_live_authorization_for_exactly_this_package(self):
        (rpm,) = self.build()
        name = package_name(rpm) + "-1.2.3-1"
        started = Path("/proc/self/stat").read_text().rsplit(")", 1)[1].split()[19]
        live = f"{name} {os.getpid()} {started}\n"
        refused = self.guard(rpm, 0)
        self.assertEqual(refused.returncode, 1)
        self.assertIn("use: sudo cedar-admin", refused.stderr)
        # A finished process: its PID no longer names the author.
        dead = subprocess.Popen(["true"])
        dead.wait()
        for authorization in (
            live.replace(name, package_name(rpm)[:-1] + "x-1.2.3-1"),
            f"{name}\n",
            f"{name} {dead.pid} {started}\n",
            f"{name} {os.getpid()} {int(started) + 1}\n",
            f"{name} {os.getpid()} {started} extra\n",
        ):
            with self.subTest(authorization=authorization):
                self.assertEqual(self.guard(rpm, 0, authorization).returncode, 1)
        kept = []
        self.assertEqual(self.guard(rpm, 0, live, keep=kept).returncode, 0)
        self.assertEqual(kept, [False])  # consumed: a second erase finds nothing
        # An upgrade or reinstall leaves an instance: no authorization needed.
        self.assertEqual(self.guard(rpm, 1).returncode, 0)

    def test_a_version_and_build_can_be_built_again(self):
        """Same content: the same package. Other content: another beside it."""
        (rpm,) = self.build(built_at="2026-12-14T10:00:00")
        # Another build time alone: the RPM is built again under its name.
        self.assertEqual(self.build(built_at="2026-12-14T11:30:00"), [rpm])
        (self.source / "components/worker/files/notes.txt").write_text("changed\n")
        (other,) = self.build()
        self.assertNotEqual(package_name(other), package_name(rpm))
        query = ("--queryformat", "%{VERSION} %{RELEASE}")
        self.assertEqual(rpm_query(other, *query), rpm_query(rpm, *query))
        self.assertEqual(
            sorted(p.name for p in (self.source / "dist/delivery").iterdir()),
            sorted([other.name, "cedar-tools.rpm"]),
        )
        # No file in the directory is shared with the other package.
        files = [set(rpm_query(path, "-l").split()) for path in (rpm, other)]
        self.assertEqual(files[0] & files[1], set())

    def staged_release(self, stage):
        """The worker release as ./build-bundle.sh assembles it, and its descriptor."""
        descriptor = dict(catalog.source_descriptors(self.source)["worker"], build=1)
        return bundle.build_release(descriptor, "abc1234", "2026-12-14T10:00:00", stage)

    def test_the_release_rpm_wraps_only_the_checked_release(self):
        """bundle.yaml must be the descriptor checked; only files and directories."""
        dist = self.source / "dist"
        cases = {
            "another build in bundle.yaml": lambda release: (
                release / "bundle.yaml"
            ).write_text(
                (release / "bundle.yaml").read_text().replace("build: 1", "build: 2")
            ),
            "another content ID in bundle.yaml": lambda release: (
                release / "bundle.yaml"
            ).write_text(
                re.sub(
                    "content: .*",
                    "content: " + CONTENT,
                    (release / "bundle.yaml").read_text(),
                )
            ),
            "an invalid bundle.yaml": lambda release: (
                release / "bundle.yaml"
            ).write_text("name: worker\n"),
            "a symbolic link": lambda release: (release / "link").symlink_to(
                "deploy.sh"
            ),
            "a named pipe": lambda release: os.mkfifo(str(release / "pipe")),
        }
        for case, change in cases.items():
            with self.subTest(case=case), tempfile.TemporaryDirectory() as stage:
                release, descriptor = self.staged_release(Path(stage))
                change(release)
                with self.assertRaises((rpms.RpmError, common.DeployError)):
                    rpms.release_rpm(release, descriptor, dist)
                self.assertFalse((dist / "rpm").exists())
        with tempfile.TemporaryDirectory() as stage:
            release, descriptor = self.staged_release(Path(stage))
            self.assertTrue(rpms.release_rpm(release, descriptor, dist).is_file())

    def test_a_missing_build_command_is_refused_before_any_pull(self):
        (self.source / "dist/delivery").mkdir(parents=True)
        for missing, package in (("rpmbuild", "rpm-build"), ("skopeo", "skopeo")):
            with mock.patch.object(
                rpms.shutil,
                "which",
                lambda name, missing=missing: name != missing or None,
            ):
                self.assertEqual(
                    bundle.main(["--build", "1", "--git-hash", "abc1234"]), 1
                )
            self.assertIn(
                f"ERROR: {missing} is missing; install the {package} package",
                self.stderr.getvalue(),
            )
        self.assertEqual(
            [c for c in self.commands() if c[0] in ("podman", "skopeo")], []
        )
        self.assertFalse((self.source / "dist/delivery").exists())
        self.assertEqual(bundle.main(["--build", "1", "--git-hash", "abc1234"]), 0)
        self.assertIn("PASS: ./build-bundle.sh completed", self.stdout.getvalue())

    def test_a_delivery_that_cannot_be_removed_stops_the_run(self):
        delivery = self.source / "dist/delivery"
        delivery.mkdir(parents=True)
        (delivery / "earlier.rpm").write_text("earlier")
        rmtree = shutil.rmtree

        def refuse(path, *args, **kwargs):
            if Path(path) == delivery:
                if kwargs.get("ignore_errors"):
                    return None  # As rmtree does: the failure is not reported.
                raise PermissionError(13, "Permission denied", str(delivery))
            return rmtree(path, *args, **kwargs)

        with mock.patch.object(rpms.shutil, "rmtree", refuse):
            self.assertEqual(bundle.main(["--build", "1", "--git-hash", "abc1234"]), 1)
            self.assertEqual(bundle.main(["--tools"]), 1)
        self.assertIn(
            f"ERROR: Cannot remove {delivery} of an earlier run", self.stderr.getvalue()
        )
        self.assertEqual(self.commands(), [])  # No pull, no rpmbuild.
        self.assertFalse((self.source / "dist/rpm").exists())
        self.assertEqual(sorted(p.name for p in delivery.iterdir()), ["earlier.rpm"])


class PublicationTests(unittest.TestCase):
    """The tools RPM: its record claims a version; nothing is replaced."""

    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.rpm = self.root / "dist/rpm/cedar-tools-1.0.0-1.noarch.rpm"
        self.record = Path(str(self.rpm) + rpms.BUNDLE_SUFFIX)
        self.builds = []

    def prepare(self, payload="rpm", invalid=False, during=None):
        """prepare(work) for built_or_reused; during runs while the RPM is built."""

        def prepare(work):
            if invalid:
                raise rpms.RpmError("a tools file is missing")

            def finish():
                self.builds.append(work)
                if during:
                    during()
                path = work / self.rpm.name
                path.write_text(payload)
                return path

            return finish

        return prepare

    def publish(self, content, **options):
        return rpms.built_or_reused(self.rpm, content, self.prepare(**options))

    def test_a_new_version_publishes_its_record_and_rpm(self):
        self.assertEqual(self.publish("a"), self.rpm)
        self.assertEqual(self.record.read_text(), "a\n")
        self.assertEqual(self.rpm.read_text(), "rpm")
        self.assertEqual(self.publish("a"), self.rpm)
        self.assertEqual(len(self.builds), 1)
        # Private build directories are gone.
        self.assertEqual(
            sorted(p.name for p in self.rpm.parent.iterdir()),
            sorted([self.rpm.name, self.record.name]),
        )

    def test_a_published_version_is_reused_reading_only(self):
        self.publish("a")
        self.rpm.parent.chmod(0o555)
        self.addCleanup(self.rpm.parent.chmod, 0o755)
        self.assertEqual(self.publish("a"), self.rpm)
        with self.assertRaisesRegex(rpms.RpmError, "other content"):
            self.publish("b")

    def test_an_invalid_input_claims_nothing(self):
        with self.assertRaisesRegex(rpms.RpmError, "is missing"):
            self.publish("a", invalid=True)
        self.assertFalse(self.record.exists())
        # The valid input then builds under the same version.
        self.publish("b")
        self.assertEqual(self.record.read_text(), "b\n")

    def test_a_version_claimed_for_other_content_is_refused_before_building(self):
        """Another run (concurrent or interrupted) published its record first."""
        self.rpm.parent.mkdir(parents=True)
        self.record.write_text("other\n")
        with self.assertRaisesRegex(rpms.RpmError, "other content.*new tools/VERSION"):
            self.publish("a")
        self.assertEqual(self.builds, [])
        self.assertFalse(self.rpm.exists())
        self.assertEqual(self.record.read_text(), "other\n")

    def test_an_interrupted_claim_is_completed_by_the_same_content(self):
        self.rpm.parent.mkdir(parents=True)
        self.record.write_text("a\n")
        self.publish("a")
        self.assertEqual(self.rpm.read_text(), "rpm")

    def test_an_rpm_published_meanwhile_is_never_replaced(self):
        """A concurrent run of the same content publishes while this one builds."""
        self.publish("a", payload="second", during=lambda: self.rpm.write_text("first"))
        self.assertEqual(self.rpm.read_text(), "first")

    def test_an_rpm_without_its_record_is_refused(self):
        self.rpm.parent.mkdir(parents=True)
        self.rpm.write_text("unknown")
        with self.assertRaisesRegex(rpms.RpmError, "other content"):
            self.publish("a")
        self.assertEqual(self.rpm.read_text(), "unknown")
        self.assertFalse(self.record.exists())

    def test_the_delivery_is_private_until_complete_then_follows_the_umask(self):
        self.publish("a")
        copy2 = shutil.copy2
        modes = []

        def copy(source, target):
            modes.append(os.stat(os.path.dirname(target)).st_mode & 0o777)
            return copy2(source, target)

        for umask, expected in ((0o077, 0o700), (0o022, 0o755)):
            with self.subTest(umask=oct(umask)):
                previous = os.umask(umask)
                try:
                    rpms.clear_delivery(self.root / "dist")
                    with mock.patch.object(rpms.shutil, "copy2", copy):
                        rpms.write_delivery(
                            [(self.rpm, "delivered.rpm")], self.root / "dist"
                        )
                finally:
                    os.umask(previous)
                delivery = self.root / "dist/delivery"
                self.assertEqual(delivery.stat().st_mode & 0o777, expected)
                self.assertEqual(modes.pop(), 0o700)
                self.assertEqual(
                    [p.name for p in delivery.iterdir()], ["delivered.rpm"]
                )
