"""@@sha256:<id>/<key>@@: a component gets the SHA-256 of identity's secret.

A product with none of the demo names: accounts is identity and owns the
audit key; journal needs only its digest, and has no other link to accounts.
"""

import base64
import contextlib
import copy
import io
import shutil
from unittest import mock

import yaml
from deployment import catalog, common, deploy, validation

from helpers.product_fixture import ProductFixture, pod

KEY = "Synthetic0Key1For2Digest3Tests45"
# printf %s "$KEY" | sha256sum
DIGEST = "3517e65d36a5eba9e64b51e0d38fd32bc2bca547e0b5c4f3d3e6aff7a00657cb"
LINE = "@@sha256:accounts-audit-key/key@@"

PRODUCT = {
    "accounts": {
        "role": "identity",
        "manifests": [pod("accounts-server", "localhost/accounts:1")],
        "defaults": {
            "SECRET_FILES": {
                "accounts-audit-key": [
                    {"path": "credentials/audit", "generate": ["key"]}
                ]
            }
        },
        "env": {"main": {"Audit__Key": "@@secret:accounts-audit-key/key@@"}},
    },
    "journal": {
        "manifests": [pod("journal-server", "localhost/journal:1")],
        "env": {"main": {"AUDIT_KEY_SHA256": LINE}},
    },
}


class SecretDigestTests(ProductFixture):
    def product(self, component=None, **changes):
        product = copy.deepcopy(PRODUCT)
        if component:
            product[component].update(changes)
            for key in [key for key, value in changes.items() if value is None]:
                del product[component][key]
        return product

    def quiet(self, action):
        with contextlib.redirect_stdout(io.StringIO()) as output:
            action()
        return output.getvalue()

    def documents(self, name):
        return catalog.component_paths(name)[2].read_text()

    def secrets(self, text):
        return {
            doc["metadata"]["name"]: {
                key: base64.b64decode(value).decode()
                for key, value in doc["data"].items()
            }
            for doc in yaml.safe_load_all(text)
            if doc and doc["kind"] == "Secret"
        }

    def supply(self, base, text):
        path = base / "accounts/credentials/audit/key"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)
        return path

    def test_dev_gives_only_the_digest_of_exactly_the_key(self):
        # A final newline is no part of the value @@secret:...@@ inserts.
        for text in (KEY, KEY + "\n"):
            with self.subTest(text=text):
                self.write_product(PRODUCT)
                self.supply(common.BUILD / "dev", text)
                output = self.quiet(deploy.prepare) + self.quiet(validation.validate)
                secrets = self.secrets((common.BUILD / "install.yaml").read_text())
                self.assertEqual(
                    secrets["accounts-main-env-secret"], {"Audit__Key": KEY}
                )
                self.assertEqual(
                    secrets["journal-main-env-secret"], {"AUDIT_KEY_SHA256": DIGEST}
                )
                self.assertIn("SHA-256 of accounts-audit-key", output)
                self.assertIn("journal: requires accounts", output)
                self.assertNotIn(KEY, output)
                self.assertNotIn(DIGEST, output)

    def test_install_reads_the_installed_identity(self):
        self.write_product(PRODUCT)
        releases = self.build_and_unpack()
        with self.assertRaisesRegex(
            common.DeployError, "separate accounts bundle before"
        ):
            self.install(releases["journal"])
        self.quiet(lambda: self.install(releases["accounts"]))
        key = self.secrets(self.documents("accounts"))["accounts-audit-key"]["key"]
        self.quiet(lambda: self.install(releases["journal"]))
        first = self.documents("journal")
        self.assertNotIn(key, first)
        self.assertNotIn(base64.b64encode(key.encode()).decode(), first)
        self.assertEqual(self.secrets(first).keys(), {"journal-main-env-secret"})
        self.quiet(deploy.install)
        self.assertEqual(self.documents("journal"), first)

        # Removing the consumer keeps the key; a new install gives the same.
        self.quiet(lambda: deploy.uninstall(delete_data=True))
        self.quiet(lambda: self.install(releases["journal"]))
        self.assertEqual(self.documents("journal"), first)
        # A replaced key arrives when identity, then the consumer, is installed.
        self.supply(common.STATE, KEY)
        self.quiet(lambda: self.install(releases["accounts"]))
        self.quiet(lambda: self.install(releases["journal"]))
        self.assertEqual(
            self.secrets(self.documents("journal")),
            {"journal-main-env-secret": {"AUDIT_KEY_SHA256": DIGEST}},
        )

    def test_an_identity_release_without_the_key_stops_before_any_change(self):
        self.write_product(self.product("accounts", defaults=None, env=None))
        # A bundle is built from its own component's declarations.
        releases = self.build_and_unpack()
        self.quiet(lambda: self.install(releases["accounts"]))
        self.use_root(releases["journal"])
        self.quiet(lambda: deploy.init_config("journal"))
        with self.assertRaisesRegex(
            common.DeployError, "first install a release of accounts that declares"
        ):
            self.quiet(deploy.install)
        self.assertFalse(catalog.component_paths("journal")[2].exists())
        self.use_root(self.source)
        for action in (validation.validate, deploy.prepare):
            with self.assertRaisesRegex(common.DeployError, "declares no such secret"):
                self.quiet(action)

    def test_only_a_whole_value_naming_a_secret_of_identity(self):
        line = {"main": {"AUDIT_KEY_SHA256": LINE}}
        cases = (
            (
                self.product("journal", env={"main": {"A": "x " + LINE}}),
                "only as the whole value",
            ),
            (
                self.product(
                    "journal", env={"main": {"A": "@@sha256:journal-key/key@@"}}
                ),
                "not a secret of accounts",
            ),
            (self.product("accounts", env=line), "for a component that needs"),
            (self.product("accounts", role=None), "for a component that needs"),
        )
        for product, message in cases:
            with self.subTest(message=message):
                shutil.rmtree(str(self.source), ignore_errors=True)
                self.write_product(product)
                with self.assertRaisesRegex(common.DeployError, message):
                    self.quiet(deploy.prepare)
                self.assertFalse((common.BUILD / "install.yaml").exists())

    def test_a_wrong_key_name_stops_dev_before_any_write(self):
        env = {"main": {"A": LINE.replace("/key@@", "/kye@@")}}
        self.write_product(self.product("journal", env=env))
        for action in (validation.validate, deploy.prepare):
            with self.assertRaisesRegex(common.DeployError, "declares no such secret"):
                self.quiet(action)
        self.assertFalse((common.BUILD / "dev/accounts").exists())

    def environment_file(self, component, key, value):
        self.place_environment(
            "prod1",
            yaml.safe_dump(
                {
                    "components": ["accounts", "journal"],
                    "overrides": {component: {"ENVIRONMENT": {"main": {key: value}}}},
                }
            ),
        )

    def test_an_environment_file_cannot_change_a_digest_line(self):
        for env, value in ((None, LINE), (PRODUCT["journal"]["env"], "0" * 64)):
            with self.subTest(value=value):
                shutil.rmtree(str(self.source), ignore_errors=True)
                self.write_product(self.product("journal", env=env))
                releases = self.build_and_unpack()
                self.quiet(lambda r=releases: self.install(r["accounts"]))
                self.environment_file("journal", "AUDIT_KEY_SHA256", value)
                self.use_root(releases["journal"])
                with self.assertRaisesRegex(
                    common.DeployError, "belongs to the release"
                ):
                    deploy.check_environment("prod1")

    def test_an_identity_that_gets_another_value_is_refused(self):
        self.write_product(PRODUCT)
        releases = self.build_and_unpack()
        self.environment_file(
            "accounts", "Audit__Key", "prefix-@@secret:accounts-audit-key/key@@"
        )
        self.quiet(lambda: self.install(releases["accounts"], environment_name="prod1"))
        with self.assertRaisesRegex(common.DeployError, "secret unchanged"):
            self.quiet(
                lambda: self.install(releases["journal"], environment_name="prod1")
            )
        self.assertFalse(catalog.component_paths("journal")[2].exists())

    def test_validate_reads_no_secret_of_identity(self):
        self.write_product(PRODUCT)
        releases = self.build_and_unpack()
        self.quiet(lambda: self.install(releases["accounts"]))
        self.use_root(releases["journal"])
        self.quiet(lambda: deploy.init_config("journal"))
        with mock.patch.object(deploy, "installed_documents") as read:
            self.quiet(validation.validate)
        read.assert_not_called()

    def test_dev_checks_every_delivery_before_its_first_write(self):
        product = self.product()
        product["accounts"]["defaults"]["SECRET_FILES"]["accounts-signing"] = [
            {"path": "credentials/signing/a.pfx", "certificate": "signing-pfx"}
        ]
        product["accounts"]["manifests"] = [
            pod("accounts-server", "localhost/accounts:1", ["secret:accounts-signing"])
        ]
        self.write_product(product)
        with self.assertRaisesRegex(common.DeployError, "Missing .*pfx-password"):
            self.quiet(deploy.prepare)
        self.assertFalse((common.BUILD / "dev").exists())
