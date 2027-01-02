"""The lab's release builders on the real product, with only git, Podman and rpmbuild stubbed.

The help, identity and platform upgrade builders in remote.sh (HELP_BUILD) edit
a checkout of the product, commit the change and build one bundle with the
ordinary component-only build (--build, --version), whose RPM
joins the checkout's dist/rpm/. They never
change a manifest: help and identity tag their image @@COMPONENT_VERSION@@.
These tests run that code on a
copy of the files Git tracks, so a builder that no longer fits the product's
manifests, catalog or bundle format fails here instead of in the lab.
"""

import contextlib
import io
import os
import shutil
import subprocess
import sys
import tarfile
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import renamed_product
import test_acceptance as base
import yaml

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))  # bundle.py lives at the repository root.

import bundle
import rpms
from deployment import catalog

sys.path.insert(0, str(ROOT / "tests"))  # product_fixture imports helpers.*
from tests.helpers.product_fixture import copied_image, stand_in_rpmbuild, write_image

REMOTE = Path(__file__).with_name("remote.sh").read_text()
HELP_BUILD = base.shell_code(REMOTE, heredoc="HELP_BUILD")


class ReleaseBuilderTests(unittest.TestCase):
    def setUp(self):
        directory = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.directory = directory
        self.source = directory / "source"
        renamed_product.copy_tracked_files(ROOT, self.source)

    def build(self, kind, version="9.9.9", build="1", heads=("c0ffee12", "c0ffee12")):
        """Run HELP_BUILD for one kind; return (release tree, podman builds)."""
        _, builds = self.run_help_build(kind, version, build, heads)
        # Built into the source's dist/rpm/, beside its other builds.
        (rpm,) = self.built(kind, version, build)
        name = rpm.name.rsplit("-", 2)[0]
        with tarfile.open(str(rpm)) as tar:
            tar.extractall(str(self.directory / "release"), filter="data")
        release = self.directory / "release" / name
        self.assertEqual(
            (release / f"{kind}_version.txt").read_text().splitlines()[0],
            f"{version}.c0ffee12",
        )
        return release, builds

    def built(self, kind, version, build):
        """The RPMs of one version and build in the source's dist/rpm/."""
        name = f"{catalog.product_name(self.source)}-{kind}-{version}-{build}-*"
        return list((self.source / "dist/rpm").glob(name))

    def run_help_build(self, kind, version, build, heads, action=None):
        """Run HELP_BUILD; return (its output, podman builds).

        heads: what git rev-parse answers, first to the build, then to the
        check. rpmbuild stands in (stand_in_rpmbuild: the RPM is a tar of
        its tree), and so does rpm2cpio | cpio reading the stamp from it.
        """
        answers = iter(heads)
        source = self.source
        builds = []
        commits = []

        def command(args, **kwargs):
            args = list(map(str, args))
            if args[:2] == ["git", "clone"]:
                shutil.copytree(source, Path(args[-1]))
            elif args[:1] == ["git"] and args[3:5] == ["checkout", "-q"]:
                pass  # The copy is already the tested revision.
            elif args[:1] == ["git"] and "commit" in args:
                commits.append(args)
            elif args[:1] == ["git"] and args[3:] == ["rev-parse", "--short=8", "HEAD"]:
                return subprocess.CompletedProcess(args, 0, next(answers) + "\n", "")
            elif args[:2] == ["podman", "build"]:
                context = Path(args[-1])
                code = "".join(
                    (context / name).read_text()
                    for name in ("Program.cs", "index.html")
                    if (context / name).is_file()
                )
                builds.append((args, code))
            elif copied_image(args):
                # An image built here has the code it was built from.
                built = {arguments[arguments.index("-t") + 1]: code
                         for arguments, code in builds}  # fmt: skip
                image = copied_image(args)
                write_image(
                    Path(kwargs["cwd"], "images"), image, image + built.get(image, "")
                )
            elif args[:1] == ["rpmbuild"]:
                stand_in_rpmbuild(args)
            elif args[:2] == ["sh", "-c"] and "rpm2cpio" in args[2]:
                member = args[5].split("/releases/", 1)[1]
                with tarfile.open(args[4]) as tar:
                    stream = tar.extractfile(member)
                    assert stream is not None, member
                    return subprocess.CompletedProcess(
                        args, 0, stream.read().decode(), ""
                    )
            else:
                raise AssertionError("Unexpected external command: " + str(args))
            return subprocess.CompletedProcess(args, 0, b"", b"")

        with (
            mock.patch.object(Path, "cwd", return_value=source),
            mock.patch.object(subprocess, "run", side_effect=command),
            mock.patch.multiple(
                bundle, ROOT=source, STAGE=source / "unused", DIST=source / "dist"
            ),
            mock.patch.object(rpms.shutil, "which", return_value="/usr/bin/true"),
            mock.patch.dict(
                os.environ,
                HELP_RELEASE_VERSION=version,
                RELEASE_BUILD=build,
                RELEASE_KIND=kind,
                RELEASE_ACTION=action or kind + "-upgrade-bundle",
                SOURCE_REVISION="f" * 40,
            ),
            contextlib.redirect_stdout(io.StringIO()) as output,
        ):
            exec(compile(HELP_BUILD, "HELP_BUILD", "exec"), {})  # noqa: S102 - repository action under test
        self.assertEqual(len(commits), 1)  # Each build has its own Git hash.
        return output.getvalue(), builds

    def check_release(self, release, kind, version, build=1):
        """The built release is a valid bundle whose images match its manifests."""
        descriptor = catalog.load_bundle_descriptor(release)
        self.assertEqual(
            (descriptor["name"], descriptor["version"], descriptor["build"]),
            (kind, version, build),
        )
        images = (release / "images/images.txt").read_text().split()
        self.assertEqual(
            images, bundle.manifest_images(release / "components" / kind / "manifests")
        )
        self.assertFalse(any("@@" in image for image in images))
        return images

    def test_the_requested_delivery_is_the_one_the_builder_is_given(self):
        action = base.shell_code(REMOTE, action="help-upgrade-bundle")
        stub = (
            "python3() { cat > /dev/null; "
            'echo "$RELEASE_KIND $HELP_RELEASE_VERSION $RELEASE_BUILD"; exit; }\n'
        )
        result = subprocess.run(
            ["bash", "-euo", "pipefail", "-c", stub + action],
            env=dict(
                os.environ,
                src=str(self.directory),
                action="help-upgrade-bundle",
                bundle="help",
                requested_version="9.9.9",
                build="7",
                old_version="1.2.3",
                revision="f" * 40,
            ),
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout, "help 9.9.9 7\n")

    def test_a_stamp_of_another_commit_stops_the_build(self):
        with self.assertRaisesRegex(
            SystemExit, "names 9.9.9.c0ffee12, not 9.9.9.badbad12"
        ):
            self.build("identity", build="41", heads=("c0ffee12", "badbad12"))

    def test_help_and_identity_builders_tag_the_new_image_and_build_one_bundle(self):
        for kind, build, image, marker in (
            ("help", "1", "localhost/demo-help:", "<p>help-release-9.9.9</p>"),
            # Each Identity build serves its own payload.
            (
                "identity",
                "41",
                "localhost/demo-identity:",
                'release = "9.9.9 build 41"',
            ),
            (
                "identity",
                "42",
                "localhost/demo-identity:",
                'release = "9.9.9 build 42"',
            ),
        ):
            with self.subTest(kind=kind, build=build):
                release, builds = self.build(kind, build=build)
                images = self.check_release(release, kind, "9.9.9", int(build))
                self.assertIn(image + "9.9.9", images)
                self.assertEqual(len(builds), 1)
                arguments, code = builds[0]
                self.assertIn(image + "9.9.9", arguments)
                self.assertIn(marker, code)  # The built application changed.
                self.assertEqual(
                    sorted(p.name for p in (release / "components").iterdir()), [kind]
                )

    def test_other_content_under_a_built_build_number_is_another_release(self):
        """identity-other-content: another payload under Identity build 42."""
        self.build("identity", build="42")
        output, _ = self.run_help_build(
            "identity", "9.9.9", "42", ("c0ffee12",), "identity-other-content"
        )
        self.assertIn(
            "PASS: other content under identity 9.9.9 build 42 is another release: "
            "myproduct-identity-9.9.9-42-",
            output,
        )
        # Only the delivered one is left for the steps that follow.
        self.assertEqual(len(self.built("identity", "9.9.9", "42")), 1)
        # Without an earlier build 43 the action has shown nothing.
        with self.assertRaisesRegex(SystemExit, "FAIL: other content .* of its own"):
            self.run_help_build(
                "identity", "9.9.9", "43", ("c0ffee12",), "identity-other-content"
            )

    def test_platform_builder_changes_only_the_version(self):
        release, builds = self.build("platform")
        self.check_release(release, "platform", "9.9.9")
        self.assertEqual(builds, [])
        source_images = bundle.manifest_images(ROOT / "components/platform/manifests")
        self.assertEqual(
            (release / "images/images.txt").read_text().split(), source_images
        )
        self.assertEqual(
            yaml.safe_load((release / "bundle.yaml").read_text())["version"], "9.9.9"
        )


class ExpectedImageTests(unittest.TestCase):
    """help-upgrade/identity-upgrade: the installed YAML names the new version's image."""

    def run_check(self, image):
        directory = Path(self.enterContext(tempfile.TemporaryDirectory()))
        units = directory / "config/containers/systemd"
        units.mkdir(parents=True)
        (units / "myproduct-help.yaml").write_text(
            "kind: Pod\nmetadata: {name: help}\nspec:\n"
            "  containers: [{name: web, image: 'localhost/demo-help:9.9.9'}]\n"
        )
        script = (
            'as_product() { "$@"; }\n'
            + base.shell_code(
                Path(__file__).with_name("remote.sh").read_text(),
                function="expected_image",
            )
            + '\nexpected_image "$1"\n'
        )
        return subprocess.run(
            ["bash", "-c", script, "-", image],
            env=dict(
                os.environ,
                install_root=str(directory),
                product_name="myproduct",
                bundle="help",
            ),
            capture_output=True,
            text=True,
            check=False,
        )

    def test_new_version_image_passes_and_old_one_fails(self):
        result = self.run_check("localhost/demo-help:9.9.9")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("PASS: the installed YAML names", result.stdout)
        result = self.run_check("localhost/demo-help:9.9.8")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("FAIL: the installed YAML does not name", result.stderr)


class ReleaseRpmDeliveryTests(unittest.TestCase):
    """release-rpm: an upgrade's own delivery directory, not dist/rpm.

    The build put the release RPM and the tree's tools RPM into dist/rpm/,
    beside the RPMs of other builds; the step copies
    exactly those two.
    """

    def run_release_rpm(self, version="0.3.2", build="1", missing=None, earlier=False):
        tree = Path(self.enterContext(tempfile.TemporaryDirectory()))
        built = tree / "dist/rpm"
        built.mkdir(parents=True)
        (tree / "tools").mkdir()
        (tree / "tools/VERSION").write_text("0.3.6\n")
        rpm_version = version.replace("-", "~")
        for name in (
            f"myproduct-help-{version}-{build}-c0c0c0c0c0c0-{rpm_version}-{build}.noarch.rpm",
            "myproduct-tools-0.3.6-1.noarch.rpm",
        ):
            if missing is None or missing not in name:
                (built / name).write_text("rpm")
        # Another build of help and older tools: never part of this delivery.
        (built / "myproduct-help-0.3.1-1-c0c0c0c0c0c0-0.3.1-1.noarch.rpm").write_text(
            "rpm"
        )
        (built / "myproduct-tools-0.3.5-1.noarch.rpm").write_text("rpm")
        delivery = tree / f"dist/release-help-{version}-{build}"
        if earlier:  # A delivery an earlier run of this step left.
            delivery.mkdir()
            (delivery / "old.noarch.rpm").write_text("old")
        script = (
            "set -euo pipefail\n"
            + base.shell_code(REMOTE, function="release_rpm_file")
            + base.shell_code(REMOTE, action="release-rpm")
            + "\n"
        )
        result = subprocess.run(
            ["bash", "-c", script],
            env=dict(
                os.environ,
                product_name="myproduct",
                bundle="help",
                requested_version=version,
                build=build,
                src=str(tree),
                renamed=str(tree / "absent"),
            ),
            capture_output=True,
            text=True,
            check=False,
        )
        return result, delivery

    def test_the_delivery_holds_only_the_release_and_the_trees_tools(self):
        for version, build, rpm in (
            ("0.3.2", "1", "myproduct-help-0.3.2-1-c0c0c0c0c0c0-0.3.2-1.noarch.rpm"),
            # A prerelease: RPM Version spells it with ~, Release is the build.
            (
                "0.3.3-rc.2",
                "42",
                "myproduct-help-0.3.3-rc.2-42-c0c0c0c0c0c0-0.3.3~rc.2-42.noarch.rpm",
            ),
        ):
            with self.subTest(version=version, build=build):
                result, delivery = self.run_release_rpm(version, build, earlier=True)
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertEqual(
                    sorted(path.name for path in delivery.iterdir()),
                    [rpm, "myproduct-tools-0.3.6-1.noarch.rpm"],
                )

    def test_a_missing_rpm_stops_the_step(self):
        for missing, cause in (
            ("help", "no single RPM of myproduct-help-0.3.2-1"),
            ("tools", "no tools RPM"),
        ):
            for earlier in (False, True):
                with self.subTest(missing=missing, earlier=earlier):
                    result, delivery = self.run_release_rpm(
                        missing=missing, earlier=earlier
                    )
                    self.assertNotEqual(result.returncode, 0)
                    self.assertIn("FAIL: " + cause, result.stderr)
                    self.assertFalse(delivery.exists())


if __name__ == "__main__":
    unittest.main()
