"""Portable public inputs in dev and relocated releases, without app sources."""

import base64
import copy
import os
import shutil
import tarfile
from pathlib import Path
from unittest import mock

import bundle
import yaml
from deployment import cli, common, deploy, validation
from deployment import render as rendering

from helpers.product_fixture import RENAMED, ProductFixture, pod


class ComponentFileTests(ProductFixture):
    def product(self):
        self.write_product(
            {
                "processor": {
                    "defaults": {
                        "VOLUME_FILES": {
                            "processor-seed": [{"component_file": "sql/reference.sql"}]
                        },
                        "SECRET_FILES": {
                            "processor-public": [{"component_file": "public.pem"}]
                        },
                    },
                    "manifests": [
                        pod(
                            "processor-job",
                            "localhost/worker:1",
                            ["pvc:processor-seed", "secret:processor-public"],
                        )
                    ],
                }
            }
        )
        self.files = self.source / "components/processor/files"
        (self.files / "sql").mkdir(parents=True)
        (self.files / "sql/reference.sql").write_bytes(b"first release\n")
        (self.files / "public.pem").write_bytes(b"public binary\x00input")

    def settings(self):
        return deploy.dev_settings()[1]["processor"]

    def snapshot(self):
        return {
            str(path.relative_to(self.source)): path.read_bytes()
            for path in self.source.rglob("*")
            if path.is_file() and not path.is_symlink()
        }

    def test_same_logical_config_in_dev_relocated_install_and_new_release(self):
        self.product()
        config = self.settings()
        before = self.snapshot()
        with mock.patch.object(
            Path, "read_bytes", side_effect=AssertionError("validate read contents")
        ):
            validation.validate()
        self.assertEqual(self.snapshot(), before)
        self.process.assert_not_called()
        deploy.prepare()
        first = self.build_and_unpack()["processor"]
        # The new version must not overwrite existing authoritative defaults.
        defaults = yaml.safe_load(
            (self.source / "components/processor/config.defaults.yaml").read_text()
        )
        defaults["NEW_DEFAULT"] = "not-added-to-retained-config"
        (self.source / "components/processor/config.defaults.yaml").write_text(
            yaml.safe_dump(defaults)
        )
        (self.source / "components/processor/VERSION").write_text("1.0.1\n")
        (self.files / "sql/reference.sql").write_bytes(b"second release\n")
        second = self.build_and_unpack()["processor"]
        shutil.rmtree(self.source)
        relocated = self.root / "relocated"
        shutil.move(str(self.releases), str(relocated))
        first, second = relocated / first.name, relocated / second.name
        self.install(first)
        persistent = common.STATE / "processor/config.yaml"
        self.assertEqual(rendering.load_config(persistent), config)
        retained = persistent.read_bytes()
        self.assert_archive(b"first release\n")
        installed_yaml = common.QUADLET_DIR / "myproduct-processor.yaml"
        docs = list(yaml.safe_load_all(installed_yaml.read_text()))
        secret = next(doc for doc in docs if doc["kind"] == "Secret")
        self.assertEqual(
            base64.b64decode(secret["data"]["public.pem"]), b"public binary\x00input"
        )
        self.use_root(second)
        self.assertEqual(validation.validate_bundle()[1], [])
        deploy.install()
        self.assertEqual(persistent.read_bytes(), retained)
        self.assert_archive(b"second release\n")
        self.assertNotIn(str(relocated), persistent.read_text())
        self.assertFalse((second / "apps").exists())
        (second / "components/processor/files/sql/reference.sql").unlink()
        before = installed_yaml.read_bytes()
        self.process.reset_mock()
        with self.assertRaisesRegex(common.DeployError, "Missing component_file"):
            deploy.install()
        self.assertEqual(installed_yaml.read_bytes(), before)
        self.process.assert_not_called()

    def test_readonly_release_lifecycle_keeps_all_outputs_in_persistent_state(self):
        self.product()
        first = self.build_and_unpack()["processor"]
        (self.source / "components/processor/VERSION").write_text("1.0.1\n")
        second = self.build_and_unpack()["processor"]
        shutil.rmtree(self.source)
        before = {
            str(path): path.read_bytes()
            for path in self.releases.rglob("*")
            if path.is_file()
        }
        # Deny write attempts even when tests run as root. No chmod-only test
        # can establish nonwritability for a root test process.
        original_open = Path.open

        def readonly_open(path, mode="r", *args, **kwargs):
            if self.releases in path.parents and any(flag in mode for flag in "wax+"):
                raise AssertionError("write to read-only release")
            return original_open(path, mode, *args, **kwargs)

        original_mkdir = Path.mkdir

        def readonly_mkdir(path, *args, **kwargs):
            if path == self.releases or self.releases in path.parents:
                raise AssertionError("mkdir in read-only release")
            return original_mkdir(path, *args, **kwargs)

        with mock.patch.object(Path, "open", readonly_open), mock.patch.object(
            Path, "mkdir", readonly_mkdir
        ):
            self.use_root(first)
            deploy.init_config("processor")
            self.assertEqual(validation.validate_bundle()[1], [])
            # A failed host action leaves persistent work, then a fresh install
            # call retries it while the input tree remains read-only.
            original = deploy.run
            failed = [False]

            def fail_restart(*arguments):
                if (
                    arguments[:3] == ("systemctl", "--user", "restart")
                    and not failed[0]
                ):
                    failed[0] = True
                    raise common.DeployError("injected restart failure")
                return original(*arguments)

            with mock.patch.object(deploy, "run", side_effect=fail_restart):
                with self.assertRaises(common.DeployError):
                    deploy.install()
            deploy.install()
            retained = (common.STATE / "processor/config.yaml").read_bytes()
            self.use_root(second)
            deploy.install()
            self.assertEqual(
                (common.STATE / "processor/config.yaml").read_bytes(), retained
            )
            deploy.uninstall()
        self.assertEqual(
            before,
            {
                str(path): path.read_bytes()
                for path in self.releases.rglob("*")
                if path.is_file()
            },
        )
        self.assertTrue((common.STATE / "processor/config.yaml").exists())

    def assert_archive(self, expected):
        with tarfile.open(
            str(common.STATE / "processor/files/processor-seed.tar")
        ) as archive:
            stream = archive.extractfile("reference.sql")
            assert stream is not None
            self.assertEqual(stream.read(), expected)

    def test_unsafe_declarations_fail_before_output_generation_or_host_commands(self):
        self.product()
        config_path = self.source / "config/dev.yaml"
        config_path.parent.mkdir(exist_ok=True)
        invalid = [
            {"component_file": value}
            for value in (
                "",
                ".",
                "/etc/passwd",
                "../notifier/file",
                "sql/../../file",
                "~/.key",
                "missing.sql",
                17,
            )
        ] + [
            {"path": "private", "component_file": "public.pem"},
            {"component_file": "public.pem", "generate": []},
            {"component_file": "public.pem", "generate": ["password"]},
        ]
        for source in invalid:
            config_path.write_text(
                yaml.safe_dump({"VOLUME_FILES": {"processor-seed": [source]}})
            )
            before = self.snapshot()
            for action in (deploy.prepare, validation.validate):
                with self.subTest(source=source, action=action.__name__):
                    with self.assertRaises(common.DeployError):
                        action()
            self.assertEqual(self.snapshot(), before)
            self.process.assert_not_called()

    def test_symlink_ancestors_descendants_and_special_files_are_refused(self):
        self.product()
        outside = self.root / "outside"
        outside.write_text("private-external-value")
        nested = self.files / "sql/deep/nested"
        nested.mkdir(parents=True)
        entries = [nested / "link", nested / "pipe"]
        entries[0].symlink_to(outside)
        os.mkfifo(str(entries[1]))
        entry = {"component_file": "sql"}
        for path in entries:
            with self.subTest(path=path), self.assertRaises(
                common.DeployError
            ) as failure:
                rendering.resolve_file_source(entry, component="processor")
            self.assertNotIn("private-external-value", str(failure.exception))
            path.unlink()
        # Even an in-tree link is refused; the release has no mutable aliases.
        link = self.files / "alias"
        link.symlink_to(self.files / "public.pem")
        with self.assertRaisesRegex(common.DeployError, "symlink"):
            rendering.resolve_file_source(
                {"component_file": "alias"}, component="processor"
            )
        link.unlink()
        actual = self.files.with_name("actual")
        self.files.rename(actual)
        self.files.symlink_to(actual, target_is_directory=True)
        with self.assertRaisesRegex(common.DeployError, "symlink"):
            rendering.resolve_file_source(
                {"component_file": "public.pem"}, component="processor"
            )

    def test_standalone_context_is_refused_before_generation(self):
        self.product()
        config = self.settings()
        config["SECRET_FILES"]["processor-generated"] = [
            {"path": "private", "generate": ["password"]}
        ]
        with self.assertRaisesRegex(common.DeployError, "explicit component context"):
            rendering.materialize(
                config, self.root / "config.yaml", [], self.root / "files"
            )
        self.assertFalse((self.root / "private").exists())

    def test_directory_delivery_keeps_volume_trees_and_secret_one_level_rules(self):
        self.product()
        nested = self.files / "sql/nested"
        nested.mkdir()
        (nested / "extra.sql").write_bytes(b"nested public input")
        config = {"VOLUME_FILES": {"processor-seed": [{"component_file": "sql"}]}}
        groups = rendering.load_file_group(
            config, common.VOLUME_FILES, component="processor"
        )
        rendering.write_file_archives(groups, self.root / "archives")
        with tarfile.open(str(self.root / "archives/processor-seed.tar")) as archive:
            stream = archive.extractfile("nested/extra.sql")
            assert stream is not None
            self.assertEqual(stream.read(), b"nested public input")
        config = {"SECRET_FILES": {"processor-public": [{"component_file": "sql"}]}}
        with self.assertRaisesRegex(
            common.DeployError, "Secrets can only contain files"
        ):
            rendering.check_component_file_sources(config, "processor")

    def test_public_secret_key_size_and_redaction_rules_are_preserved(self):
        self.product()
        config = self.settings()
        self.assertEqual(
            rendering.secret_keys(config, self.root / "config.yaml", [], "processor"),
            {"processor-public": {"public.pem"}},
        )
        sources = rendering.load_file_group(
            config, common.SECRET_FILES, component="processor"
        )
        with mock.patch.object(common, "MAX_SECRET_SIZE", 1), self.assertRaises(
            common.DeployError
        ) as failure:
            rendering.secret_documents(sources)
        self.assertNotIn("public binary", str(failure.exception))
        invalid = self.files / "bad name"
        invalid.write_text("do-not-print")
        config["SECRET_FILES"]["processor-public"] = [{"component_file": "bad name"}]
        with self.assertRaisesRegex(common.DeployError, "file name") as failure:
            rendering.load_file_group(
                config, common.SECRET_FILES, component="processor"
            )
        self.assertNotIn("do-not-print", str(failure.exception))
        config["SECRET_FILES"]["processor-generated"] = [
            {"path": "private", "generate": ["token"]}
        ]
        with self.assertRaisesRegex(common.DeployError, "file name"):
            rendering.materialize(
                config,
                self.root / "config.yaml",
                [],
                self.root / "files",
                component="processor",
            )
        self.assertFalse((self.root / "private").exists())

    def test_bundle_guard_allows_public_secret_but_preserves_private_alias_protection(
        self,
    ):
        self.product()
        self.build_and_unpack()
        private_alias = self.source / "build/dev/processor/credentials/alias"
        private_alias.parent.mkdir(parents=True)
        private_alias.symlink_to(self.files / "public.pem")
        (self.source / "config").mkdir(exist_ok=True)
        (self.source / "config/dev.yaml").write_text(
            yaml.safe_dump(
                {"SECRET_FILES": {"processor-private": [{"path": "credentials/alias"}]}}
            )
        )
        with self.assertRaisesRegex(bundle.BundleError, "secret"):
            bundle.build(build=2, git_hash="abc1234")

    def test_sensitive_dev_seed_is_external_and_not_needed_in_production(self):
        self.product()
        external = self.root / "local-dev-seed.sql"
        external.write_text("sensitive-dev-fixture")
        (self.source / "config").mkdir(exist_ok=True)
        (self.source / "config/dev.yaml").write_text(
            yaml.safe_dump(
                {
                    "VOLUME_FILES": {
                        "processor-seed": [
                            {"component_file": "sql/reference.sql"},
                            {"path": str(external)},
                        ]
                    }
                }
            )
        )
        deploy.prepare()
        release = self.build_and_unpack()["processor"]
        with tarfile.open(
            str(next((self.source / "dist").glob("*.tar.gz")))
        ) as archive:
            self.assertFalse(
                any("local-dev-seed" in member.name for member in archive.getmembers())
            )
        external.unlink()
        shutil.rmtree(self.source)
        self.install(release)
        self.assertEqual(validation.validate_bundle()[1], [])
        self.assert_archive(b"first release\n")

    def test_dev_yaml_replaces_only_a_declared_id_of_its_own_component(self):
        """config/dev.yaml applies to every component; an ID names its owner."""
        self.product()
        dev = self.source / "config/dev.yaml"
        dev.parent.mkdir(exist_ok=True)
        for groups, message in (
            (
                {"VOLUME_FILES": {"processor-other": [{"path": "x.sql"}]}},
                "VOLUME_FILES.processor-other is not declared in components/processor",
            ),
            (
                {"SECRET_FILES": {"elsewhere-key": [{"path": "x"}]}},
                "SECRET_FILES.elsewhere-key does not start with a component ID",
            ),
        ):
            dev.write_text(yaml.safe_dump(groups))
            for operation in (deploy.prepare, validation.validate):
                with self.subTest(message=message, operation=operation.__name__):
                    with self.assertRaisesRegex(common.DeployError, message):
                        operation()
        self.assertFalse(common.BUILD.exists())

    def test_dev_yaml_file_groups_must_be_maps(self):
        """A number, boolean, list or text is refused as one ERROR, not a traceback."""
        self.product()
        dev = self.source / "config/dev.yaml"
        dev.parent.mkdir(exist_ok=True)
        cases = [
            (text, f"{dev}: {text.split(':')[0]} must be a map of IDs")
            for text in (
                "SECRET_FILES: 1\n",
                "VOLUME_FILES: true\n",
                "SECRET_FILES: [a]\n",
                "SECRET_FILES: MARKER\n",
                "VOLUME_FILES: null\n",
            )
        ]
        # Scalars PyYAML's constructors refuse with a Python error naming the value.
        cases += [
            (text, f"{dev}: invalid YAML")
            for text in (
                "VOLUME_FILES: [2026-02-30]\n",
                "SECRET_FILES: !!int MARKER\n",
                "SECRET_FILES: !!bool MARKER\n",
                "SECRET_FILES: {a: !!timestamp MARKER}\n",
            )
        ]
        for text, message in cases:
            dev.write_text(text)
            for command in ("prepare", "validate"):
                with self.subTest(text=text, command=command):
                    self.stderr.seek(0)
                    self.stderr.truncate()
                    self.assertEqual(cli.main([command]), 1)
                    shown = self.stderr.getvalue()
                    self.assertEqual(shown, f"ERROR: {message}\n")
        self.assertFalse(common.BUILD.exists())
        self.process.assert_not_called()

    def test_component_file_gone_after_an_earlier_query_keeps_dev_state(self):
        """A component file is checked again with the effective documents.

        Its config was validated before an earlier component's database
        query; if the file is gone by then, prepare stops before it writes a
        config, removes registrations or generates a credential.
        """
        product = copy.deepcopy(RENAMED)
        product["manual"]["defaults"] = {
            "VOLUME_FILES": {"manual-seed": [{"component_file": "reference.sql"}]}
        }
        product["manual"]["manifests"] = [
            pod(
                "manual-web", "registry.example.test/team/manual:2", ["pvc:manual-seed"]
            )
        ]
        self.write_product(product)
        reference = self.source / "components/manual/files/reference.sql"
        reference.parent.mkdir(parents=True)
        reference.write_text("reference\n")
        self.provide_credentials(product, common.BUILD / "dev")
        deploy.prepare()
        # The query happens only while orders' database password is missing.
        (common.BUILD / "dev/orders/credentials/database/password").unlink()
        before = {
            str(path): path.read_bytes()
            for path in common.BUILD.rglob("*")
            if path.is_file()
        }
        host_command = self.host_command

        def file_removed_during_query(arguments, **kwargs):
            if list(map(str, arguments)) == [
                "podman",
                "volume",
                "exists",
                "orders-data",
            ]:
                reference.unlink()
            return host_command(arguments, **kwargs)

        self.process.side_effect = file_removed_during_query
        with self.assertRaisesRegex(common.DeployError, "reference.sql"):
            deploy.prepare()
        after = {
            str(path): path.read_bytes()
            for path in common.BUILD.rglob("*")
            if path.is_file()
        }
        self.assertEqual(after, before)

    def test_database_password_cannot_be_a_component_file(self):
        product = copy.deepcopy(RENAMED)
        product["orders"]["defaults"]["SECRET_FILES"]["orders-database-password"] = [
            {"component_file": "password"}
        ]
        self.write_product(product)
        path = self.source / "components/orders/files/password"
        path.parent.mkdir(parents=True)
        path.write_text("private-password-content")
        self.provide_credentials(product, common.BUILD / "dev")
        for action in (validation.validate, deploy.prepare):
            with self.assertRaisesRegex(
                common.DeployError, "database passwords cannot use component_file"
            ) as failure:
                action()
            self.assertNotIn("private-password-content", str(failure.exception))
        self.process.assert_not_called()
