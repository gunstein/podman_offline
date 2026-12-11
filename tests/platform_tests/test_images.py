"""Test manifest-driven dev build and pull helpers with a recording Podman stub."""

import shutil
import unittest
from pathlib import Path

from helpers.image_fixture import ImageHelperFixture

ROOT = Path(__file__).resolve().parents[2]


class ImageHelperTests(ImageHelperFixture):
    """Exercise the actual shell helpers without Podman, networking or registry credentials."""

    def test_registry_only_manifests_never_build(self):
        """Skip demo builds and pull exact sorted registry names, including localhost:port."""
        images = ["registry.example.test/app:2", "localhost:5000/app:1"]
        self.manifest(images)
        result, calls = self.helper("build-images.sh")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertFalse(calls)
        result, calls = self.helper("pull-images.sh")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(
            calls, [["pull", "--policy=always", image] for image in sorted(images)]
        )

    def test_helpers_need_no_version_file_unless_an_image_uses_it(self):
        """Backlog 89: the same Podman commands with and without VERSION."""
        images = ["registry.example.test/app:2", "localhost/demo-postgres:17"]
        recorded = []
        for version in ("1.0.0", None):
            shutil.rmtree(str(self.root / "components"), ignore_errors=True)
            if self.log.exists():
                self.log.unlink()
            self.manifest(images, version)
            for name in ("build-images.sh", "pull-images.sh"):
                result, calls = self.helper(name)
                self.assertEqual(result.returncode, 0, result.stderr)
            recorded.append(calls)
        # The demo image's pull and tag, then the registry image's pull.
        self.assertEqual(len(recorded[0]), 3)
        self.assertEqual(recorded[0], recorded[1])

    def test_a_needed_missing_version_stops_the_helpers_before_podman(self):
        shutil.rmtree(str(self.root / "components"), ignore_errors=True)
        self.manifest(["registry.example.test/app:@@COMPONENT_VERSION@@"], None)
        for name in ("build-images.sh", "pull-images.sh"):
            with self.subTest(helper=name):
                result, calls = self.helper(name)
                self.assertEqual(result.returncode, 1)
                self.assertIn("components/app/VERSION is missing", result.stderr)
                self.assertNotIn("Traceback", result.stderr)
                self.assertEqual(calls, [])

    def test_pull_failure_has_no_build_fallback_or_credential_output(self):
        """Fail the pull helper without echoing private registry diagnostics."""
        self.manifest(["registry.example.test/app:2"])
        self.env["FAIL_PULL"] = "1"
        result, calls = self.helper("pull-images.sh")
        self.assertEqual(result.returncode, 1)
        self.assertEqual(
            calls, [["pull", "--policy=always", "registry.example.test/app:2"]]
        )
        self.assertIn("podman login", result.stderr)
        self.assertNotIn("private-auth-token", result.stdout + result.stderr)


if __name__ == "__main__":
    unittest.main()
