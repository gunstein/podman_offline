"""certificate: signing-pfx with the real OpenSSL; no Podman and no container."""

import base64
import contextlib
import copy
import io
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import yaml
from deployment import catalog, certificates, common, deploy, validation
from deployment import render as rendering

from helpers.product_fixture import ProductFixture, pod

PASSWORD = "Synthetic pass:word"


def openssl(*arguments):
    return subprocess.run(
        ["openssl"] + list(map(str, arguments)),
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        check=True,
    ).stdout


class SigningCertificateTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.base = Path(directory.name)
        self.directory = self.base / "credentials/signing"
        self.directory.mkdir(parents=True, mode=0o700)
        self.pfx = self.directory / "signing-cert.pfx"
        self.password = self.directory / "pfx-password"
        self.password.write_text(PASSWORD + "\n")
        self.password.chmod(0o600)
        self.config = {
            "SECRET_FILES": {
                "accounts-signing": [
                    {
                        "path": "credentials/signing/signing-cert.pfx",
                        "certificate": "signing-pfx",
                    }
                ],
                "accounts-session": [
                    {"path": "credentials/session", "generate": ["key"]}
                ],
            }
        }

    def generate(self):
        with contextlib.redirect_stdout(io.StringIO()) as output:
            rendering.generate_secrets(self.config, self.base)
        return output.getvalue()

    def names(self):
        return sorted(path.name for path in self.directory.iterdir())

    def pair(self, days="30", stem="signing-cert"):
        """A delivered PEM pair."""
        certificate, key = (self.directory / (stem + end) for end in (".crt", ".key"))
        openssl(
            *(
                "req",
                "-x509",
                "-newkey",
                "rsa:2048",
                "-nodes",
                "-subj",
                "/CN=delivered",
            ),
            *("-days", days, "-keyout", key, "-out", certificate),
        )
        return certificate, key

    def leaf(self):
        content = openssl(
            *("pkcs12", "-in", self.pfx, "-passin", f"pass:{PASSWORD}"),
            *("-clcerts", "-nokeys"),
        )
        path = self.base / "leaf.pem"
        path.write_bytes(content)
        return path

    def refused(self, message):
        """The refusal names no password and creates nothing, not even other secrets."""
        before = {path: path.read_bytes() for path in self.directory.iterdir()}
        with self.assertRaisesRegex(common.DeployError, message) as failure:
            self.generate()
        self.assertNotIn(PASSWORD, str(failure.exception))
        self.assertEqual(
            {path: path.read_bytes() for path in self.directory.iterdir()}, before
        )
        self.assertFalse((self.base / "credentials/session").exists())

    def test_a_missing_pfx_is_made_once_and_kept(self):
        output = self.generate()
        self.assertIn(f"Made signing certificate {self.pfx}", output)
        self.assertNotIn(PASSWORD, output)
        # Only the PFX: no loose key and no work directory is left.
        self.assertEqual(self.names(), ["pfx-password", "signing-cert.pfx"])
        self.assertEqual(self.pfx.stat().st_mode & 0o777, 0o600)
        text = openssl("x509", "-in", self.leaf(), "-noout", "-text").decode()
        self.assertIn("CN = accounts-signing", text.replace("CN=", "CN = "))
        self.assertIn("CA:FALSE", text)
        self.assertNotIn("CA:TRUE", text)
        self.assertIn("Digital Signature", text)
        # Nothing renews it: still valid in nine years.
        openssl("x509", "-in", self.leaf(), "-checkend", 9 * 365 * 86400)
        before = self.pfx.read_bytes()
        self.assertEqual(self.generate(), "")
        self.assertEqual(self.pfx.read_bytes(), before)

    def test_a_delivered_pem_pair_is_exported(self):
        certificate, _ = self.pair()
        self.generate()
        self.assertEqual(
            openssl("x509", "-in", self.leaf(), "-outform", "DER"),
            openssl("x509", "-in", certificate, "-outform", "DER"),
        )

    def test_incomplete_or_wrong_deliveries_stop_before_anything_is_made(self):
        certificate, key = self.pair()
        content = key.read_bytes()
        key.unlink()
        self.refused("Missing .*signing-cert.key; deliver both")
        _, other = self.pair(stem="other")
        key.write_bytes(other.read_bytes())
        key.chmod(0o600)
        self.refused("do not belong together")
        key.write_bytes(content)
        for wrong in ("", "\n", "two\nlines\n", "windows\r\n"):
            with self.subTest(password=wrong):
                self.password.write_bytes(wrong.encode())
                self.refused("as one line")
        self.password.unlink()
        self.refused("Missing .*pfx-password; deliver the password")
        self.password.write_text(PASSWORD)
        self.password.chmod(0o600)
        self.generate()
        self.password.write_text("another")
        (self.base / "credentials/session/key").unlink()
        (self.base / "credentials/session").rmdir()
        self.refused("cannot be opened with .*pfx-password")
        self.password.write_text(PASSWORD)
        self.pfx.write_bytes(b"damaged")
        self.refused("cannot be opened")
        self.assertTrue(certificate.exists())

    def test_an_expired_certificate_is_refused(self):
        self.pair()
        # Its own clock check is OpenSSL's; only the answer is replaced.
        real = certificates.openssl

        def expired(*arguments, **options):
            if "-checkend" in arguments:
                return None
            return real(*arguments, **options)

        with mock.patch.object(certificates, "openssl", expired):
            self.refused("has expired")

    def test_a_failed_or_interrupted_run_publishes_nothing(self):
        for failure in (KeyboardInterrupt, OSError("full")):
            with mock.patch.object(certificates.os, "link", side_effect=failure):
                with self.assertRaises((KeyboardInterrupt, OSError)):
                    self.generate()
            self.assertEqual(self.names(), ["pfx-password"])
        with mock.patch.object(
            certificates.subprocess, "run", side_effect=FileNotFoundError
        ):
            self.pfx.write_bytes(b"x")
            self.pfx.chmod(0o600)
            self.refused("installs the OS package openssl")
        with mock.patch.object(
            certificates.subprocess, "run", side_effect=PermissionError(1, "denied")
        ):
            self.refused("refused to run openssl .*fapolicyd")

    def test_a_killed_run_leaves_no_readable_key(self):
        kept = {}

        def killed(source, target):
            for path in Path(source).parent.iterdir():
                kept[path.name] = path.read_bytes()
            raise KeyboardInterrupt

        with mock.patch.object(certificates.os, "link", killed):
            with self.assertRaises(KeyboardInterrupt):
                self.generate()
        self.assertIn(b"BEGIN ENCRYPTED PRIVATE KEY", kept["new.key"])
        for name, content in kept.items():
            self.assertNotIn(b"BEGIN PRIVATE KEY", content, name)
            self.assertNotIn(PASSWORD.encode(), content, name)

    def test_links_and_files_others_can_read_are_refused(self):
        self.generate()
        for path in (self.password, self.pfx):
            path.chmod(0o640)
            with self.assertRaisesRegex(common.DeployError, f"chmod 600 {path}"):
                self.generate()
            path.chmod(0o600)
            aside = self.base / path.name
            path.rename(aside)
            path.symlink_to(aside)
            with self.assertRaisesRegex(common.DeployError, f"{path} is a link"):
                self.generate()
            path.unlink()
            aside.rename(path)
        self.pfx.unlink()
        with tempfile.TemporaryDirectory() as outside:
            moved = Path(outside) / "signing"
            shutil.move(str(self.directory), str(moved))
            self.directory.symlink_to(moved)
            with self.assertRaisesRegex(common.DeployError, "outside the config"):
                self.generate()
            self.assertEqual([path.name for path in moved.iterdir()], ["pfx-password"])

    def test_every_delivery_is_checked_before_anything_is_made(self):
        # A password ENVIRONMENT cannot insert, though OpenSSL accepts it.
        self.config["SECRET_FILES"]["accounts-password"] = [
            {"path": "credentials/signing/pfx-password"}
        ]
        self.config["SECRET_TEMPLATES"] = {
            "accounts-env": {"P": "@@secret:accounts-password/pfx-password@@"}
        }
        self.password.write_text("semi;colon")
        self.refused("unsafe substituted text")
        self.password.write_text(PASSWORD)
        # The second declaration is damaged: the first is not made either.
        other = self.base / "credentials/other"
        other.mkdir()
        for name, content in (("pfx-password", "x"), ("b.pfx", "damaged")):
            (other / name).write_text(content)
            (other / name).chmod(0o600)
        self.config["SECRET_FILES"]["accounts-other"] = [
            {"path": "credentials/other/b.pfx", "certificate": "signing-pfx"}
        ]
        self.refused("cannot be opened")

    def test_generated_names_have_one_spelling(self):
        for group, name in (("SECRET_FILES", "./key"), ("VOLUME_FILES", "a//key")):
            with self.assertRaisesRegex(common.DeployError, "write the generate name"):
                rendering.file_group_sources(
                    {group: {"x": [{"path": "credentials", "generate": [name]}]}},
                    group,
                )

    def test_invalid_declarations(self):
        source = self.config["SECRET_FILES"]["accounts-signing"][0]
        cases = (
            ({"certificate": "tls"}, "certificate must be signing-pfx"),
            ({"generate": ["key"]}, "without generate"),
            ({"path": "/etc/signing.pfx"}, "one .pfx file under"),
            ({"path": "../other/signing.pfx"}, "one .pfx file under"),
            ({"path": "~/signing.pfx"}, "one .pfx file under"),
            ({"path": "credentials/signing"}, "one .pfx file under"),
        )
        for change, message in cases:
            declared = dict(source, **change)
            with self.assertRaisesRegex(common.DeployError, message):
                rendering.file_group_sources(
                    {"SECRET_FILES": {"accounts-signing": [declared]}},
                    "SECRET_FILES",
                )
        with self.assertRaisesRegex(common.DeployError, "in SECRET_FILES"):
            rendering.file_group_sources(
                {"VOLUME_FILES": {"accounts-signing": [source]}}, "VOLUME_FILES"
            )


PRODUCT = {
    "accounts": {
        "manifests": [
            pod(
                "accounts-server",
                "localhost/accounts:1",
                ["secret:accounts-signing", "secret:accounts-session"],
            )
        ],
        "defaults": {
            "SECRET_FILES": {
                "accounts-signing": [
                    {
                        "path": "credentials/signing/signing-cert.pfx",
                        "certificate": "signing-pfx",
                    }
                ],
                "accounts-session": [
                    {"path": "credentials/session", "generate": ["key"]}
                ],
            }
        },
    }
}


class InstalledCredentialTests(ProductFixture):
    """The PFX and generated files through validate, install and upgrade."""

    def quiet(self, action):
        with contextlib.redirect_stdout(io.StringIO()):
            return action()

    def installed(self):
        documents = yaml.safe_load_all(
            catalog.component_paths("accounts")[2].read_text()
        )
        return {
            doc["metadata"]["name"]: {
                key: base64.b64decode(value) for key, value in doc["data"].items()
            }
            for doc in documents
            if doc["kind"] == "Secret"
        }

    def test_first_install_upgrade_and_a_lost_key(self):
        self.write_product(PRODUCT)
        first = self.build_and_unpack()["accounts"]
        self.use_root(first)
        self.quiet(lambda: deploy.init_config("accounts"))
        credentials = common.STATE / "accounts/credentials"
        pfx = credentials / "signing/signing-cert.pfx"
        # validate names the missing password and makes nothing.
        with self.assertRaisesRegex(common.DeployError, "Missing .*pfx-password"):
            self.quiet(validation.validate)
        self.assertFalse(credentials.exists())
        (credentials / "signing").mkdir(parents=True)
        (credentials / "signing/pfx-password").write_text(PASSWORD)
        (credentials / "signing/pfx-password").chmod(0o600)
        self.quiet(validation.validate)
        self.assertFalse(pfx.exists())

        self.quiet(deploy.install)
        delivered = self.installed()
        self.assertEqual(
            delivered["accounts-signing"], {"signing-cert.pfx": pfx.read_bytes()}
        )
        # The password stays on the host unless the release declares it.
        self.assertNotIn(PASSWORD, str(delivered))

        self.write_product(PRODUCT, version="1.1.0")
        self.use_root(self.build_and_unpack()["accounts"])
        self.quiet(deploy.install)
        self.assertEqual(self.installed(), delivered)

        for lost in (pfx, credentials / "session/key"):
            with self.subTest(lost=lost.name):
                aside = credentials / "aside"
                lost.rename(aside)
                with self.assertRaisesRegex(
                    common.DeployError, f"Missing {lost}.*restore it from backup"
                ):
                    self.quiet(deploy.install)
                # An incomplete restore: the installed YAML is gone as well.
                output = catalog.component_paths("accounts")[2]
                yaml_aside = self.root / "yaml-aside"
                output.rename(yaml_aside)
                with self.assertRaisesRegex(
                    common.DeployError, f"Missing {lost} and the installed {output}"
                ):
                    self.quiet(deploy.install)
                output.write_text("a: !!int private-value\n")
                with self.assertRaises(yaml.YAMLError) as failure:
                    self.quiet(deploy.install)
                self.assertNotIn("private-value", str(failure.exception))
                yaml_aside.replace(output)
                self.assertFalse(lost.exists())
                aside.rename(lost)
        self.quiet(deploy.install)
        self.assertEqual(self.installed(), delivered)

    def test_a_delivered_pfx_replaces_one_that_was_moved_away(self):
        self.write_product(PRODUCT)
        self.use_root(self.build_and_unpack()["accounts"])
        self.quiet(lambda: deploy.init_config("accounts"))
        signing = common.STATE / "accounts/credentials/signing"
        signing.mkdir(parents=True)
        pfx, password = signing / "signing-cert.pfx", signing / "pfx-password"
        password.write_text(PASSWORD)
        password.chmod(0o600)
        self.quiet(deploy.install)
        first = self.installed()
        # The supplier's new pair: another key, opened with another password.
        delivered = self.root / "delivered"
        delivered.mkdir(mode=0o700)
        (delivered / "pfx-password").write_text("another-password")
        (delivered / "pfx-password").chmod(0o600)
        self.quiet(
            lambda: certificates.provision(delivered / "signing-cert.pfx", "accounts")
        )
        new = (delivered / "signing-cert.pfx").read_bytes()
        for path in (pfx, password):
            path.rename(self.root / path.name)
            (delivered / path.name).rename(path)
        self.quiet(deploy.install)
        now = self.installed()
        self.assertEqual(now["accounts-signing"], {"signing-cert.pfx": new})
        self.assertNotEqual(first["accounts-signing"], now["accounts-signing"])
        self.assertEqual(pfx.read_bytes(), new)

    def test_a_lost_volume_file_and_its_archive(self):
        product = copy.deepcopy(PRODUCT)
        product["accounts"]["manifests"] = [
            pod("accounts-server", "localhost/accounts:1", ["pvc:accounts-keys"])
        ]
        product["accounts"]["defaults"] = {
            "VOLUME_FILES": {
                "accounts-keys": [{"path": "credentials/keys", "generate": ["a/key"]}]
            }
        }
        self.write_product(product)
        self.quiet(lambda: self.install(self.build_and_unpack()["accounts"]))
        key = common.STATE / "accounts/credentials/keys/a/key"
        archive = common.STATE / "accounts/files/accounts-keys.tar"
        self.assertTrue(archive.is_file())
        key.unlink()
        for remove in (None, archive):
            if remove:
                remove.unlink()
            with self.assertRaisesRegex(common.DeployError, f"Missing {key}"):
                self.quiet(deploy.install)
            self.assertFalse(key.exists())
