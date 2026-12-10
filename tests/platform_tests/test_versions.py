"""One order of component deliveries for both Python parsers and RPM (backlog 88).

deployment.catalog (releases, build side and target) and tools/host.py (the
tools RPM, which does not ship catalog.py) each parse versions. The same
table runs against both, and against RPM's own EVR comparison of the
Version and Release rpms.py writes, where rpm is installed.
"""

import shutil
import subprocess
import sys
import unittest
from pathlib import Path

import rpms
from deployment import catalog, common

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "tools"))
import host  # pyright: ignore[reportMissingImports] - tools/ is added above

# (older, newer): version and build of two deliveries of one component.
ORDER = [
    (("1.2.1-rc.2", 9), ("1.2.1-rc.2", 10)),
    (("1.2.1-rc.2", 41), ("1.2.1-rc.2", 42)),
    (("1.2.1-rc.2", 42), ("1.2.1-rc.10", 1)),
    (("1.2.1-rc.10", 42), ("1.2.1", 1)),
    (("1.2.1-alpha.3", 1), ("1.2.1-rc.1", 1)),
    (("1.2.1", 7), ("1.2.2-rc.1", 1)),
    (("1.9.0", 99), ("1.10.0", 1)),
    # The existing 0.x upper bound: 0.4.15 is below 0.5.0, which is excluded.
    (("0.4.15", 1), ("0.5.0", 1)),
]
VALID = ["1.2.3", "0.4.15", "1.2.1-rc.2", "1.2.1-rc.10", "10.0.0-beta.0"]
INVALID = [
    "1.2", "1.2.3.4", "1.2.3-rc", "1.2.3-rc.2.5", "1.2.3-RC.2", "1.2.3-rc2",
    "1.2.3+build.5", "1.2.3~rc.2", "v1.2.3", " 1.2.3", "",
    # One version, one spelling: these would compare equal to 1.2.1-rc.2,
    # 1.2.3 and 1.2.3 under another package name.
    "1.2.1-rc.02", "01.2.3", "1.02.3", "1.2.03",
]  # fmt: skip
INVALID_BUILDS = ["0", "042", "-1", "4.2", ""]


def catalog_key(version, build):
    return catalog.version_number(version), build


def host_key(version, build):
    return host.package_key(host.Package("", version, build, "worker", None))


class VersionOrderTests(unittest.TestCase):
    def test_both_parsers_order_every_pair_alike(self):
        for key in (catalog_key, host_key):
            for older, newer in ORDER:
                with self.subTest(parser=key.__name__, older=older, newer=newer):
                    self.assertLess(key(*older), key(*newer))

    def test_both_parsers_accept_and_refuse_the_same_versions(self):
        for version in VALID:
            with self.subTest(version=version):
                catalog.version_number(version)
                self.assertTrue(host.VERSION.fullmatch(version))
        for version in INVALID:
            with self.subTest(version=version):
                with self.assertRaises(common.DeployError):
                    catalog.version_number(version)
                self.assertIsNone(host.VERSION.fullmatch(version))

    def test_build_numbers_are_positive_whole_numbers(self):
        self.assertEqual(catalog.build_number("42", "--build"), 42)
        self.assertEqual(catalog.build_number(42, "build"), 42)
        self.assertTrue(host.BUILD.fullmatch("42"))
        for value in INVALID_BUILDS + [None, True, 0]:
            with self.subTest(value=value):
                with self.assertRaisesRegex(common.DeployError, "invalid build number"):
                    catalog.build_number(value, "--build")
        for value in INVALID_BUILDS:
            with self.subTest(host=value):
                self.assertIsNone(host.BUILD.fullmatch(value))

    def test_a_dependency_range_uses_the_version_alone(self):
        self.assertEqual(
            catalog.compatible_range("1.2.1-rc.2"),
            {"min": "1.2.1-rc.2", "before": "2.0.0"},
        )
        self.assertEqual(
            catalog.compatible_range("0.4.15"), {"min": "0.4.15", "before": "0.5.0"}
        )

    @unittest.skipUnless(shutil.which("rpm"), "rpm is not installed")
    def test_rpm_orders_the_written_version_and_release_alike(self):
        """RPM's EVR order of what rpms.py writes (the build host, not the target).

        EVR compares Version first and Release only when they are equal.
        """

        def vercmp(left, right):
            result = subprocess.run(
                ["rpm", "--eval", f'%{{lua: print(rpm.vercmp("{left}", "{right}"))}}'],
                stdout=subprocess.PIPE,
                universal_newlines=True,
                check=True,
            )
            return int(result.stdout)

        for older, newer in ORDER:
            with self.subTest(older=older, newer=newer):
                versions = rpms.rpm_version(older[0]), rpms.rpm_version(newer[0])
                order = vercmp(*versions) or vercmp(str(older[1]), str(newer[1]))
                self.assertEqual(order, -1, (versions, older[1], newer[1]))


if __name__ == "__main__":
    unittest.main()
