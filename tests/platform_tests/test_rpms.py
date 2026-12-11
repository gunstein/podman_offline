"""Release RPMs from real bundles, built with rpmbuild (backlog 69 WP1).

Skipped where rpmbuild is not installed. Only Podman is stubbed; rpmbuild and
rpm run for real, and the erase guard is executed from the built package.
"""

import copy
import os
import shutil
import subprocess
import tarfile
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import bundle
import rpms

from helpers.product_fixture import WORKER, ProductFixture

# The real function: ProductFixture replaces subprocess.run with a recorder.
RUN = subprocess.run


def rpm_query(path, *args):
    return RUN(
        ["rpm", "-qp", *args, str(path)], capture_output=True, text=True, check=True
    ).stdout


@unittest.skipUnless(shutil.which("rpmbuild"), "rpmbuild is not installed")
class ReleaseRpmTests(ProductFixture):
    def setUp(self):
        super().setUp()
        self.product_name = "cedar"
        product: dict = copy.deepcopy(WORKER)
        product["worker"]["files"] = {"notes.txt": "public\n"}
        self.write_product(product, version="1.2.3")
        self.build_and_unpack()
        self.stack.enter_context(
            mock.patch.multiple(rpms, ROOT=self.source, DIST=self.source / "dist")
        )
        recorded = self.process.side_effect

        def command(arguments, **kwargs):
            if arguments[0] == "rpmbuild":
                return RUN(arguments, **kwargs)
            return recorded(arguments, **kwargs)

        self.process.side_effect = command

    def archive(self, version="1.2.3", build=1):
        return self.source / "dist" / f"cedar-worker-{version}-{build}-offline.tar.gz"

    def test_one_side_by_side_package_with_the_unchanged_release(self):
        rpm = rpms.build([self.archive()])[0]
        self.assertEqual(rpm.name, "cedar-worker-1.2.3-1-1.2.3-1.noarch.rpm")
        self.assertEqual(
            rpm_query(rpm, "--queryformat", "%{NAME} %{VERSION} %{RELEASE} %{ARCH}"),
            "cedar-worker-1.2.3-1 1.2.3 1 noarch",
        )
        # zstd level 3, whatever the build machine's default is.
        self.assertEqual(
            rpm_query(rpm, "--queryformat", "%{PAYLOADCOMPRESSOR} %{PAYLOADFLAGS}"),
            "zstd 3",
        )
        # No generated dependencies; nothing owned outside the release tree.
        self.assertNotIn("python", rpm_query(rpm, "--requires"))
        root = "/var/lib/cedar/releases/cedar-worker-1.2.3-1"
        listing = rpm_query(
            rpm, "--queryformat", "[%{FILEMODES:perms} %{FILEUSERNAME} %{FILENAMES}\n]"
        )
        paths = {line.split()[2]: line.split()[:2] for line in listing.splitlines()}
        self.assertTrue(all(path.startswith(root) for path in paths))
        self.assertEqual(paths[root], ["drwxr-xr-x", "root"])
        self.assertEqual(paths[root + "/deploy.sh"], ["-rwxr-xr-x", "root"])
        self.assertEqual(paths[root + "/bundle.yaml"], ["-rw-r--r--", "root"])
        self.assertIn(root + "/components/worker/files/notes.txt", paths)
        self.assertIn(root + "/checksums.sha256", paths)
        self.assertIn(root + "/worker_version.txt", paths)

    def test_two_builds_of_a_prerelease_are_two_packages(self):
        """Backlog 88: the build in Name, Release and tree; Version with "~"."""
        versions = {"worker": "1.2.1-rc.2"}
        for build in (41, 42):
            bundle.build(["worker"], build=build, versions=versions, git_hash="abc1234")
        # The exact archive given, with both builds present in dist/.
        rpm_41, _ = rpms.build([self.archive("1.2.1-rc.2", 41)])
        rpm_42, _ = rpms.build([self.archive("1.2.1-rc.2", 42)])
        self.assertEqual(
            rpm_42.name, "cedar-worker-1.2.1-rc.2-42-1.2.1~rc.2-42.noarch.rpm"
        )
        query = "%{NAME} %{VERSION} %{RELEASE} %{FILENAMES}"
        self.assertEqual(
            rpm_query(rpm_42, "--queryformat", query),
            "cedar-worker-1.2.1-rc.2-42 1.2.1~rc.2 42 "
            "/var/lib/cedar/releases/cedar-worker-1.2.1-rc.2-42",
        )
        self.assertEqual(
            rpm_query(rpm_41, "--queryformat", "%{NAME} %{RELEASE}"),
            "cedar-worker-1.2.1-rc.2-41 41",
        )
        self.assertEqual(
            sorted(p.name for p in (self.source / "dist/delivery").iterdir()),
            sorted(
                [rpm_42.name, "cedar-tools-" + self.tools_version() + "-1.noarch.rpm"]
            ),
        )

    def tools_version(self):
        return (self.source / "tools/VERSION").read_text().strip()

    def test_an_archive_must_carry_its_own_name(self):
        archive = self.archive()
        for name in (
            "cedar-worker-1.2.3-2-offline.tar.gz",
            "cedar-worker-1.2.3.tar.gz",
        ):
            with self.subTest(name=name):
                renamed = archive.with_name(name)
                shutil.copyfile(str(archive), str(renamed))
                shutil.copyfile(str(archive) + ".sha256", str(renamed) + ".sha256")
                (Path(str(renamed) + ".sha256")).write_text(
                    rpms.sha256(renamed) + "  " + name + "\n"
                )
                with self.assertRaisesRegex(
                    rpms.RpmError, "missing from the bundle|not a bundle"
                ):
                    rpms.build([renamed])
        with self.assertRaisesRegex(rpms.RpmError, "given more than once"):
            rpms.build([archive, archive])
        self.assertFalse((self.source / "dist/rpm").exists())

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
                capture_output=True,
                text=True,
                check=False,
            )
            if keep is not None:
                keep.append(record.exists())
            return result

    def test_erase_needs_a_live_authorization_for_exactly_this_package(self):
        rpm = rpms.build([self.archive()])[0]
        name = "cedar-worker-1.2.3-1-1.2.3-1"
        started = Path("/proc/self/stat").read_text().rsplit(")", 1)[1].split()[19]
        live = f"{name} {os.getpid()} {started}\n"
        refused = self.guard(rpm, 0)
        self.assertEqual(refused.returncode, 1)
        self.assertIn("use: sudo cedar-admin", refused.stderr)
        # A finished process: its PID no longer names the author.
        dead = subprocess.Popen(["true"])
        dead.wait()
        for authorization in (
            live.replace(name, "cedar-worker-1.2.3-2-1.2.3-2"),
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

    def test_a_build_is_built_once(self):
        """The same content is reused; other content under one build is refused."""
        rpm = rpms.build([self.archive()])[0]
        before = rpm.read_bytes()
        self.assertEqual(rpms.build([self.archive()])[0], rpm)
        self.assertEqual(rpm.read_bytes(), before)
        self.assertEqual(
            sorted(p.name for p in (self.source / "dist/delivery").iterdir()),
            sorted([rpm.name, rpms.build([self.archive()])[1].name]),
        )
        # The bundle step refuses to replace the archive of a build.
        with self.assertRaisesRegex(bundle.BundleError, "already exists.*new --build"):
            bundle.build(["worker"], build=1, git_hash="abc1234")
        # Without it (a clean bundle step), dist/rpm/ still refuses other
        # content; the same build time, so only the changed file differs.
        with tarfile.open(str(self.archive())) as tar:
            version_file = tar.extractfile("cedar-worker-1.2.3-1/worker_version.txt")
            assert version_file is not None
            built_at = version_file.read().decode().splitlines()[1]
        fixed = mock.Mock(strftime=mock.Mock(return_value=built_at))

        def rebuild():
            for path in self.archive().parent.glob("cedar-worker-1.2.3-1-offline*"):
                path.unlink()
            with mock.patch.object(bundle, "time", fixed):
                bundle.build(["worker"], build=1, git_hash="abc1234")

        rebuild()
        self.assertEqual(rpms.build([self.archive()])[0], rpm)
        (self.source / "components/worker/files/notes.txt").write_text("changed\n")
        rebuild()
        with self.assertRaisesRegex(rpms.RpmError, "already exists.*new build number"):
            rpms.build([self.archive()])
        self.assertEqual(rpm.read_bytes(), before)

    def test_a_changed_or_missing_bundle_is_refused_before_rpmbuild(self):
        archive = self.archive()
        archive.write_bytes(archive.read_bytes() + b"tampered")
        with self.assertRaisesRegex(rpms.RpmError, "does not match its .sha256"):
            rpms.build()
        archive.unlink()
        with self.assertRaisesRegex(rpms.RpmError, "not a bundle archive"):
            rpms.build()
        (self.source / "dist/current-bundles.txt").write_text("")
        with self.assertRaisesRegex(rpms.RpmError, "lists no archives"):
            rpms.build()
        (self.source / "dist/current-bundles.txt").unlink()
        with self.assertRaisesRegex(rpms.RpmError, "No dist/current-bundles.txt"):
            rpms.build()
        self.assertFalse((self.source / "dist/rpm").exists())

    def test_an_archive_with_a_wrong_inner_checksum_claims_no_build(self):
        """Its .sha256 matches, one checksums.sha256 line does not (review of 88)."""
        archive = self.archive()
        original = archive.read_bytes()
        root = "cedar-worker-1.2.3-1"
        with tempfile.TemporaryDirectory() as directory:
            with tarfile.open(str(archive)) as tar:
                tar.extractall(directory, filter="data")
            listing = Path(directory, root, "checksums.sha256")
            lines = listing.read_text().splitlines()
            lines[0] = "0" * 64 + lines[0][64:]
            listing.write_text("\n".join(lines) + "\n")
            with tarfile.open(str(archive), "w:gz") as tar:
                tar.add(str(Path(directory, root)), arcname=root)
        bundle.write_checksum(archive)
        with self.assertRaisesRegex(rpms.RpmError, "do not match checksums.sha256"):
            rpms.build([archive])
        self.assertEqual(list((self.source / "dist/rpm").glob("*.bundle.sha256")), [])
        archive.write_bytes(original)
        bundle.write_checksum(archive)
        self.assertTrue(rpms.build([archive])[0].is_file())

    def test_main_reports_one_error_line(self):
        with mock.patch.object(rpms.shutil, "which", return_value=None):
            self.assertEqual(rpms.main([]), 1)
        self.assertIn("ERROR: rpmbuild is missing", self.stderr.getvalue())
        self.assertEqual(rpms.main([]), 0)
        self.assertIn("PASS: ./build-rpms.sh completed", self.stdout.getvalue())


class PublicationTests(unittest.TestCase):
    """dist/rpm/ publication: the record claims a build; nothing is replaced."""

    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        patcher = mock.patch.multiple(rpms, ROOT=self.root, DIST=self.root / "dist")
        patcher.start()
        self.addCleanup(patcher.stop)
        self.rpm = self.root / "dist/rpm/cedar-worker-1.2.3-1-1.2.3-1.noarch.rpm"
        self.record = Path(str(self.rpm) + rpms.BUNDLE_SUFFIX)
        self.builds = []

    def prepare(self, payload="rpm", invalid=False, during=None):
        """prepare(work) for built_or_reused; during runs while the RPM is built."""

        def prepare(work):
            if invalid:
                raise rpms.RpmError("files do not match checksums.sha256")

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
        return rpms.built_or_reused(
            self.rpm, content, "worker a new build number", self.prepare(**options)
        )

    def test_a_new_build_publishes_its_record_and_rpm(self):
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

    def test_a_published_build_is_reused_reading_only(self):
        self.publish("a")
        self.rpm.parent.chmod(0o555)
        self.addCleanup(self.rpm.parent.chmod, 0o755)
        self.assertEqual(self.publish("a"), self.rpm)
        with self.assertRaisesRegex(rpms.RpmError, "other content"):
            self.publish("b")

    def test_an_invalid_input_claims_nothing(self):
        with self.assertRaisesRegex(rpms.RpmError, "checksums"):
            self.publish("a", invalid=True)
        self.assertFalse(self.record.exists())
        # The valid input then builds under the same build number.
        self.publish("b")
        self.assertEqual(self.record.read_text(), "b\n")

    def test_a_build_claimed_for_other_content_is_refused_before_building(self):
        """Another run (concurrent or interrupted) published its record first."""
        self.rpm.parent.mkdir(parents=True)
        self.record.write_text("other\n")
        with self.assertRaisesRegex(rpms.RpmError, "other content.*new build number"):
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
                    with mock.patch.object(rpms.shutil, "copy2", copy):
                        rpms.write_delivery([self.rpm])
                finally:
                    os.umask(previous)
                delivery = self.root / "dist/delivery"
                self.assertEqual(delivery.stat().st_mode & 0o777, expected)
                self.assertEqual(modes.pop(), 0o700)
                self.assertEqual(
                    sorted(p.name for p in delivery.iterdir()), [self.rpm.name]
                )
