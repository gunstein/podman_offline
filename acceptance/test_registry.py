"""Test registry evidence and failure handling without Podman, TLS keys or network access."""

import contextlib
import importlib.util
import io
import json
import subprocess
import sys
import tarfile
import tempfile
import types
import unittest
from pathlib import Path
from unittest import mock

import yaml

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / "tests")]  # product_fixture imports helpers.*
from tests.helpers.product_fixture import write_image

spec = importlib.util.spec_from_file_location(
    "registry_test", Path(__file__).with_name("registry_test.py")
)
assert spec is not None and spec.loader is not None
registry = importlib.util.module_from_spec(spec)
spec.loader.exec_module(registry)


class RegistryTests(unittest.TestCase):
    """Verify safe access evidence and exact copy/error criteria."""

    def setUp(self):
        """Capture output and use an isolated fixture directory."""
        self.stack = contextlib.ExitStack()
        self.addCleanup(self.stack.close)
        self.root = Path(self.stack.enter_context(tempfile.TemporaryDirectory()))
        self.out, self.err = io.StringIO(), io.StringIO()
        self.stack.enter_context(contextlib.redirect_stdout(self.out))
        self.stack.enter_context(contextlib.redirect_stderr(self.err))

    def requests(self):
        """Build public manifest/blob response fixtures with private headers to omit."""
        return "\n".join(
            json.dumps(
                {
                    "http.request.method": "GET",
                    "http.response.status": 200,
                    "http.request.uri": "/v2/acceptance/busybox/" + suffix,
                    "authorization": "private-auth-token",
                }
            )
            for suffix in ("manifests/1.37.0", "blobs/sha256:" + "a" * 64)
        )

    def combined(self, path, method="GET", status=200):
        """Recreate Gorilla's Combined format using public run-21 request fields."""
        return (
            "127.0.0.1 - - [13/Oct/2026:16:18:00 +0000] "
            f'"{method} {path} HTTP/1.1" {status} 528 '
            '"https://example.test/?token=private-referrer" '
            '"test-agent/private-agent\\"quoted\\""\n'
        )

    def test_mixed_formats_across_streams_project_only_public_request_fields(self):
        """Accept JSON and Combined records without logging referrers or user agents."""
        manifest, blob = self.requests().splitlines()
        combined = self.combined("/v2/acceptance/busybox/manifests/1.37.0")
        result = subprocess.CompletedProcess(
            [],
            0,
            manifest + "\n" + combined,
            '{"msg":"private-startup-message"}\n' + blob,
        )
        with mock.patch.object(subprocess, "run", return_value=result):
            registry.registry_requests("test-registry", "test-time")
        self.assertEqual(self.out.getvalue().count("REGISTRY_REQUEST"), 3)
        for private in (
            "private-referrer",
            "private-agent",
            "private-auth-token",
            "private-startup-message",
        ):
            self.assertNotIn(private, self.out.getvalue() + self.err.getvalue())

    def test_combined_only_download_evidence_passes(self):
        """Require manifest and blob GETs from the recorded public run-21 request paths."""
        paths = [
            "/v2/acceptance/busybox/manifests/1.37.0",
            "/v2/acceptance/busybox/blobs/sha256:30ecbe1509090b38ef3260f3609d64d8261230464eaa4d235901db496e9647fb",
            "/v2/acceptance/busybox/blobs/sha256:531a57b3af5d57dd80ed8d71a11c248764b564adf7076b7109606e769ea8bf6e",
        ]
        output = "".join(self.combined(path) for path in paths)
        result = subprocess.CompletedProcess([], 0, output, "")
        with mock.patch.object(subprocess, "run", return_value=result):
            registry.registry_requests("test-registry", "test-time")
        for row, path in zip(registry.access_requests(output), paths):
            self.assertEqual(row, {"method": "GET", "path": path, "status": 200})
        self.assertEqual(self.out.getvalue().count("REGISTRY_REQUEST"), 3)

    def test_combined_private_queries_and_non_get_requests_are_not_evidence(self):
        """Exclude query strings, unapproved paths and non-GET methods in Combined logs."""
        path = "/v2/acceptance/busybox/manifests/1.37.0"
        for output in (
            self.combined(path + "?token=private-query"),
            self.combined("/v2/private-repository/manifests/secret-tag"),
            self.combined(path, method="HEAD"),
            self.combined(path, method="PUT"),
        ):
            self.assertEqual(registry.access_requests(output), [])
        self.assertEqual(self.out.getvalue() + self.err.getvalue(), "")

    def test_malformed_combined_records_and_unknown_lines_fail_privately(self):
        """Reject truncated or wrapped access lines without echoing their private contents."""
        line = self.combined("/v2/acceptance/busybox/manifests/1.37.0").rstrip("\n")
        for invalid in (
            line.rsplit(" ", 1)[0],
            "prefix " + line,
            line + " trailing",
            line.replace(" 200 ", " invalid-status "),
            line.replace("HTTP/1.1", "not-http"),
            line.replace("[13/Oct/2026:16:18:00 +0000]", "[not-a-time]"),
            '{"msg": "private-broken-json"',
            "private-unknown-line",
            " ",
        ):
            with (
                self.subTest(kind=invalid[:20]),
                self.assertRaises(RuntimeError) as caught,
            ):
                registry.access_requests(invalid)
            self.assertNotIn("private-", str(caught.exception))
        self.assertEqual(self.out.getvalue() + self.err.getvalue(), "")

    def test_combined_download_requires_successful_get_for_both_artifacts(self):
        """Refuse HEAD, missing or failed manifest/blob evidence in either order."""
        manifest = "/v2/acceptance/busybox/manifests/1.37.0"
        blob = "/v2/acceptance/busybox/blobs/sha256:" + "a" * 64
        for absent, present in ((manifest, blob), (blob, manifest)):
            for method, status in (("HEAD", 200), ("GET", 404), ("GET", 500)):
                result = subprocess.CompletedProcess(
                    [], 0, self.combined(present), self.combined(absent, method, status)
                )
                with (
                    mock.patch.object(subprocess, "run", return_value=result),
                    self.assertRaisesRegex(RuntimeError, "download not proven"),
                ):
                    registry.registry_requests("test-registry", "test-time")

    def test_failed_log_command_cannot_supply_success_evidence(self):
        """Reject nonzero log-command exit even with valid successful download records."""
        result = subprocess.CompletedProcess([], 125, self.requests(), "private-error")
        with (
            mock.patch.object(subprocess, "run", return_value=result),
            self.assertRaisesRegex(RuntimeError, "Cannot read registry"),
        ):
            registry.registry_requests("test-registry", "test-time")
        self.assertEqual(self.out.getvalue() + self.err.getvalue(), "")

    def test_registry_logs_require_manifest_and_blob_gets_across_separate_streams(self):
        """Prove data download from both log streams without printing private log fields."""
        manifest, blob = self.requests().splitlines()
        result = subprocess.CompletedProcess([], 0, manifest, blob)
        with mock.patch.object(subprocess, "run", return_value=result) as command:
            registry.registry_requests("test-registry", "test-time")
        self.assertEqual(self.out.getvalue().count("REGISTRY_REQUEST"), 2)
        self.assertNotIn(
            "private-auth-token", self.out.getvalue() + self.err.getvalue()
        )
        self.assertEqual(command.call_args.kwargs["stdout"], subprocess.PIPE)
        self.assertEqual(command.call_args.kwargs["stderr"], subprocess.PIPE)

    def test_missing_or_failed_blob_download_fails(self):
        """Reject access evidence without a successful blob GET."""
        manifest = self.requests().splitlines()[0]
        result = subprocess.CompletedProcess([], 0, manifest, "")
        with (
            mock.patch.object(subprocess, "run", return_value=result),
            self.assertRaisesRegex(RuntimeError, "blobs GET"),
        ):
            registry.registry_requests("test-registry", "test-time")

    def test_private_query_and_unrelated_messages_are_not_access_evidence(self):
        """Omit authentication queries, headers and unrelated registry messages."""
        data = json.dumps(
            {
                "http.request.method": "GET",
                "http.response.status": 200,
                "http.request.uri": "/v2/acceptance/busybox/manifests/1.37.0?token=private-auth-token",
            }
        )
        self.assertFalse(registry.access_requests(data))
        self.assertFalse(registry.access_requests('{"msg":"private-auth-token"}'))

    def test_malformed_registry_json_fails_without_echoing_content(self):
        """Reject malformed logs rather than interpreting arbitrary diagnostic content."""
        for value in ("private-auth-token", "[]"):
            with (
                self.subTest(value=value),
                self.assertRaisesRegex(RuntimeError, "Invalid registry JSON"),
            ):
                registry.access_requests(value)
        self.assertNotIn(
            "private-auth-token", self.out.getvalue() + self.err.getvalue()
        )

    def test_expected_failure_requires_exact_exit_and_keeps_stderr_separate(self):
        """Accept only exit 1 for a planned negative bundle test."""
        for status, accepted in ((0, False), (1, True), (125, False)):
            result = subprocess.CompletedProcess(
                [], status, "stdout-data\n", "stderr-data\n"
            )
            with (
                self.subTest(status=status),
                mock.patch.object(subprocess, "run", return_value=result),
            ):
                if accepted:
                    registry.command(["fixture"], expected_failure=True)
                else:
                    with self.assertRaises(RuntimeError):
                        registry.command(["fixture"], expected_failure=True)
        self.assertIn("stdout-data", self.out.getvalue())
        self.assertNotIn("stderr-data", self.out.getvalue())
        self.assertIn("stderr-data", self.err.getvalue())

    def test_image_cache_probe_does_not_accept_arbitrary_podman_failure(self):
        """Allow only exists=0 and missing=1; permission/configuration failures stop."""
        for status, expected in ((0, True), (1, False), (125, None)):
            with (
                self.subTest(status=status),
                mock.patch.object(
                    subprocess,
                    "run",
                    return_value=subprocess.CompletedProcess([], status, "", ""),
                ),
            ):
                if expected is None:
                    with self.assertRaises(RuntimeError):
                        registry.image_exists("registry.example.test/app:1")
                else:
                    self.assertEqual(
                        registry.image_exists("registry.example.test/app:1"), expected
                    )

    def test_operation_guard_rejects_builds_and_a_push_after_a_failed_copy(self):
        """Refuse a hidden build or a copy from Podman's storage in the registry-only phase."""
        log = self.root / "operations.txt"
        for operations in (["copy"], ["build"], ["copy", "push"]):
            log.write_text("\n".join(operations) + "\n")
            if operations == ["copy"]:
                registry.check_operations(log, ["copy"])
            else:
                with self.assertRaises(RuntimeError):
                    registry.check_operations(log, ["copy"])

    def test_negative_bundle_checks_name_login_hint_and_no_fallback(self):
        """Reject a generic exit-1 error or any fallback."""
        (self.root / registry.MANIFEST.parent).mkdir(parents=True)
        image = "registry.example.test/app:1"
        log = self.root / "operations.txt"

        def failure(arguments, **kwargs):
            """Return the expected public diagnostic and record one failed copy."""
            log.write_text("copy\n")
            return "", "ERROR: Cannot pull " + image + "; check podman login\n"

        with mock.patch.object(registry, "command", side_effect=failure):
            registry.negative_bundle(self.root, image, {}, log, "cached image")
        self.assertIn("no fallback", self.out.getvalue())
        with (
            mock.patch.object(
                registry, "command", return_value=("", "ERROR: bad YAML\n")
            ),
            self.assertRaisesRegex(RuntimeError, "Wrong diagnostic"),
        ):
            registry.negative_bundle(self.root, image, {}, log, "cached image")

    def write_layout(self, release, image, image_id="a" * 64):
        """images/ of a release as the build writes it, without the layers."""
        images = release / "images"
        write_image(images, image, "content")
        index = json.loads((images / "index.json").read_text())
        blob = images / "blobs" / index["manifests"][0]["digest"].replace(":", "/")
        blob.write_text(json.dumps({"config": {"digest": "sha256:" + image_id}}))
        (images / "images.txt").write_text(image + "\n")

    def test_a_release_with_another_name_or_image_is_refused(self):
        image = "registry.example.test/app:1"
        for name, image_id, cause in (
            (image, "a" * 64, None),
            (image, "b" * 64, "another ID than its source"),
            ("registry.example.test/app:2", "a" * 64, "name not preserved"),
        ):
            with self.subTest(cause=cause), tempfile.TemporaryDirectory() as directory:
                self.write_layout(Path(directory), name, image_id)
                archive = Path(directory, "images.tar")
                with tarfile.open(archive, "w") as tar:
                    tar.add(Path(directory, "images"), "images")
                if cause is None:
                    registry.check_layout(archive, image, "sha256:" + "a" * 64)
                else:
                    with self.assertRaisesRegex(RuntimeError, cause):
                        registry.check_layout(archive, image, "sha256:" + "a" * 64)

    def run_fixture(self, fail_push=False, existing_certificate=False):
        """Simulate the full registry lifecycle and cache without executing host commands."""
        runtime, home, base = (
            self.root / "runtime",
            self.root / "home",
            self.root / "base",
        )
        runtime.mkdir(mode=0o700)
        home.mkdir()
        base.mkdir()
        certificate = home / ".config/containers/certs.d/127.0.0.1:17000"
        if existing_certificate:
            certificate.mkdir(parents=True)
            (certificate / "ca.crt").write_text("existing certificate")
        cache, calls, server = set(), [], types.SimpleNamespace(running=True)

        def command(arguments, cwd=None, env=None, expected_failure=False):
            """Emulate cache mutations and write only the public bundle fixture artifacts."""
            args = list(map(str, arguments))
            calls.append(args)
            if args[0] == "openssl":
                Path(args[args.index("-keyout") + 1]).write_text(
                    "synthetic-test-private-key"
                )
                Path(args[args.index("-out") + 1]).write_text("synthetic certificate")
            elif args[:2] == ["podman", "port"]:
                return "127.0.0.1:17000\n", ""
            elif args[:3] == ["podman", "image", "inspect"]:
                return "a" * 64 + "\n", ""
            elif args[:2] == ["podman", "pull"] and args[-1] == registry.SOURCE:
                cache.add(registry.SOURCE)
            elif args[:2] == ["podman", "tag"]:
                cache.add(args[-1])
            elif args[:3] == ["podman", "image", "rm"]:
                cache.discard(args[-1])
            elif args[:2] == ["podman", "push"] and fail_push:
                raise RuntimeError("simulated push failure")
            elif args[:2] == ["podman", "stop"]:
                server.running = False
            elif args[0] == "date":
                return "2026-10-13T10:00:00Z\n", ""
            elif args in (registry.BUNDLE, registry.FAILING_BUNDLE):
                assert cwd is not None and env is not None
                image = yaml.safe_load((cwd / registry.MANIFEST).read_text())["spec"][
                    "containers"
                ][0]["image"]
                log = Path(env["REGISTRY_COMMAND_LOG"])
                build = args[args.index("--build") + 1]
                release = registry.RELEASE[: -len("-1")] + f"-{build}-c0c0c0c0c0c0"
                # The stand-in RPM is a tar of its release tree.
                rpm = cwd / "dist/rpm" / (release + "-0.0.0-" + build + ".noarch.rpm")
                self.assertFalse(rpm.exists())  # Each build number once.
                if "/acceptance/missing:" in image or not server.running:
                    self.assertTrue(expected_failure)
                    log.write_text("copy\n")
                    return "", "ERROR: Cannot pull " + image + "; check podman login\n"
                log.write_text("copy\n")
                rpm.parent.mkdir(parents=True, exist_ok=True)
                tree = self.root / "stand-in" / release
                tree.mkdir(parents=True)
                self.write_layout(tree, image)
                with tarfile.open(str(rpm), "w") as tar:
                    tar.add(str(tree), release)
            elif args[:2] == ["sh", "-c"] and "rpm2cpio" in args[2]:
                # rpm2cpio | cpio of the stand-in RPM, into the current directory.
                assert cwd is not None
                self.assertIn("/registry-fixture/dist/rpm/" + registry.RELEASE, args[4])
                with tarfile.open(args[4]) as tar:
                    tar.extractall((cwd / args[5]).parent, filter="data")
            elif args[:1] == ["tar"]:
                subprocess.Popen(args, cwd=cwd).wait()
            elif args[:1] == ["sha256sum"]:
                assert cwd is not None
                return "".join("0" * 64 + "  " + name + "\n" for name in args[1:]), ""
            elif args == ["bash", "dev/pull-images.sh"]:
                assert env is not None
                Path(env["REGISTRY_COMMAND_LOG"]).write_text("pull\n")
                cache.add("127.0.0.1:17000/acceptance/busybox:1.37.0")
            return "", ""

        def exists(image):
            """Resolve the synthetic image ID only while a fixture alias remains cached."""
            return bool(cache) if image == "a" * 64 else image in cache

        with (
            mock.patch.object(registry, "command", side_effect=command),
            mock.patch.object(registry, "image_exists", side_effect=exists),
            mock.patch.object(Path, "home", return_value=home),
            mock.patch.dict("os.environ", {"XDG_RUNTIME_DIR": str(runtime)}),
            mock.patch("shutil.which", return_value="/usr/bin/true"),
            mock.patch.object(
                subprocess,
                "run",
                return_value=subprocess.CompletedProcess([], 0, self.requests(), ""),
            ),
        ):
            if fail_push or existing_certificate:
                with self.assertRaises((RuntimeError, FileExistsError)):
                    registry.main(base, "fixture")
            else:
                registry.main(base, "fixture")
        self.assertFalse(list(runtime.iterdir()))
        self.assertNotIn(
            "synthetic-test-private-key", self.out.getvalue() + self.err.getvalue()
        )
        self.assertIn(
            ["podman", "rm", "--force", "--volumes", "offline-registry-fixture"], calls
        )
        return calls, certificate

    def test_full_fixture_proves_download_and_cached_failures_then_removes_keys(self):
        """Exercise both source modes and planned negative pulls with automatic secret cleanup."""
        calls, certificate = self.run_fixture()
        self.assertFalse(certificate.exists())
        self.assertIn(["bash", "dev/build-images.sh"], calls)
        self.assertIn(["bash", "dev/pull-images.sh"], calls)
        self.assertEqual(calls.count(registry.BUNDLE), 1)
        self.assertEqual(calls.count(registry.FAILING_BUNDLE), 2)
        self.assertNotIn(["podman", "build"], [args[:2] for args in calls])
        self.assertIn("zero builds", self.out.getvalue())

    def test_failed_fixture_still_removes_registry_and_private_keys(self):
        """Clean up owned registry resources after an unexpected setup failure."""
        _, certificate = self.run_fixture(fail_push=True)
        self.assertFalse(certificate.exists())
        self.assertIn("simulated push failure", self.err.getvalue())

    def test_preexisting_registry_certificate_is_never_deleted(self):
        """Refuse an existing certificate directory without touching the user's certificate."""
        _, certificate = self.run_fixture(existing_certificate=True)
        self.assertEqual((certificate / "ca.crt").read_text(), "existing certificate")

    def test_fixture_is_a_catalog_product_the_real_tooling_accepts(self):
        """The copied bundle.py finds the image through the fixture's own catalog."""
        image = "127.0.0.1:17000/acceptance/busybox:1.37.0"
        fixture = registry.create_fixture(self.root)
        registry.write_manifest(fixture, image)
        result = subprocess.run(
            [
                "python3",
                "-B",
                "-c",
                (
                    "import bundle, json, rpms; from deployment import catalog; "
                    "descriptor = catalog.source_descriptors(bundle.ROOT)['registry']; "
                    "print(json.dumps([bundle.manifest_images(), "
                    "rpms.rpm_file(dict(descriptor, build=1, content='c0' * 32))]))"
                ),
            ],
            cwd=str(fixture),
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        # The copied bundle.py and rpms.py name the RPM registry_test.py reads.
        self.assertEqual(
            json.loads(result.stdout),
            [[image], registry.RELEASE + "-c0c0c0c0c0c0-0.0.0-1.noarch.rpm"],
        )
        # The controller copies the images directory registry_test.py writes.
        root = Path(registry.__file__).parent
        self.assertIn(
            '"/registry-fixture/' + registry.IMAGES + '/"',
            (root / "acceptance.py").read_text(),
        )


if __name__ == "__main__":
    unittest.main()
