"""Retry failures in fresh processes against the same actual installed files/import archives."""

import base64
import json
import re
import shutil
import subprocess
import sys
from pathlib import Path
from unittest import mock

import yaml
from deployment import catalog, common, deploy

from helpers.retry_fixture import DRIVER, REAL_RUN, SOURCE, service
from helpers.retry_lifecycle import RetryFixture
from helpers.version_fixture import write_version

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "tools"))
import host  # pyright: ignore[reportMissingImports] - tools/ is added above
import runtime  # pyright: ignore[reportMissingImports] - tools/ is added above


class RetryTests(RetryFixture):
    def test_last_owner_acknowledgement_does_not_finish_the_install(self):
        self.changed()  # Actual route/client changes require both owners.
        marker = common.STATE / "installed/app1"
        previous = marker.read_bytes()
        events = self.attempt(expected=1, record_failure="installed/app1")
        self.assertIn(service("identity", "is-active"), events)
        self.assertIn(service("platform", "is-active"), events)
        self.assertEqual(self.pending()["owners"], [])
        self.assertEqual(self.pending()["operation"], "install")
        self.assertEqual(marker.read_bytes(), previous)
        self.assert_finished(self.attempt(), ["app1"])

    def test_template_secret_survives_failure_and_retry_in_new_processes(self):
        self.actual_app_credentials()
        config_path = common.STATE / "app1/config.yaml"
        config = yaml.safe_load(config_path.read_text())
        # The new release adds a secret line to the db container's environment.
        self.write(
            "components/app1/config.defaults.yaml",
            "ENVIRONMENT:\n  db:\n    COMPLETE_CONNECTION: "
            "'@@DB_HOST@@:@@secret:app1-database-password/password@@'\n",
        )
        self.before = self.protected()
        self.attempt()
        password = (common.STATE / "app1/credentials/database/password").read_bytes()
        write_version(self.root / "components/app1", "1.2.4")
        self.changed()
        self.attempt(expected=1, failure=service("app1"))
        self.assertEqual(self.protected(), self.before)
        self.attempt()
        docs = list(yaml.safe_load_all(catalog.component_paths("app1")[2].read_text()))
        derived = next(
            doc for doc in docs if doc["metadata"]["name"] == "app1-db-env-secret"
        )
        self.assertEqual(
            base64.b64decode(derived["data"]["COMPLETE_CONNECTION"]),
            config["DB_HOST"].encode() + b":" + password,
        )
        self.assertEqual(self.protected(), self.before)

    def test_app_restart_failure_and_process_interruption_preserve_both_owners(self):
        for interrupt in (False, True):
            with self.subTest(interrupt=interrupt):
                self.changed()
                # Change each iteration so a successful previous attempt isn't a no-op.
                self.write(
                    "components/app1/route.conf",
                    "location /app1/ { return " + str(203 + interrupt) + "; }\n",
                )
                self.write(
                    "home/app1/credentials/todo/todo-client.crt",
                    "-----BEGIN CERTIFICATE-----\n"
                    + ("YQ==" if interrupt else "Yg==")
                    + "\n-----END CERTIFICATE-----\n",
                )
                self.before = self.protected()
                if interrupt:
                    self.attempt(expected=99, interrupt=service("app1"))
                else:
                    self.attempt(expected=1, failure=service("app1"))
                self.assertEqual(
                    set(self.pending()["owners"]), {"identity", "platform"}
                )
                self.assertEqual(
                    self.mode(common.STATE / "pending-operation.json"), 0o600
                )
                self.assert_finished(self.attempt(), ["app1", "identity", "platform"])
                self.assert_imports(True)

    def test_owner_restart_or_active_check_failure_only_retries_unconfirmed_owners(
        self,
    ):
        for owner in ("identity", "platform"):
            for operation in ("restart", "is-active"):
                with self.subTest(owner=owner, operation=operation):
                    self.changed()
                    self.write(
                        "components/app1/route.conf",
                        "location /app1/ { return "
                        + str(210 + self.sequence)
                        + "; }\n",
                    )
                    self.write(
                        "home/app1/credentials/todo/todo-client.crt",
                        "-----BEGIN CERTIFICATE-----\n"
                        + base64.b64encode(str(self.sequence).encode("ascii")).decode(
                            "ascii"
                        )
                        + "\n-----END CERTIFICATE-----\n",
                    )
                    self.before = self.protected()
                    self.attempt(expected=1, failure=service(owner, operation))
                    expected = (
                        ["identity", "platform"]
                        if owner == "identity"
                        else ["platform"]
                    )
                    self.assertEqual(set(self.pending()["owners"]), set(expected))
                    self.assert_finished(self.attempt(), ["app1"] + expected)

    def test_unhealthy_owner_stays_pending_and_the_retry_finishes(self):
        """An active but unhealthy owner is not acknowledged."""
        for owner, expected in (
            ("identity", ["identity", "platform"]),
            ("platform", ["platform"]),
        ):
            with self.subTest(owner=owner):
                self.changed()
                self.write(
                    "components/app1/route.conf",
                    "location /app1/ { return " + str(230 + self.sequence) + "; }\n",
                )
                self.write(
                    "home/app1/credentials/todo/todo-client.crt",
                    "-----BEGIN CERTIFICATE-----\n"
                    + base64.b64encode(str(self.sequence).encode("ascii")).decode()
                    + "\n-----END CERTIFICATE-----\n",
                )
                self.before = self.protected()
                self.attempt(expected=1, unhealthy=owner)
                self.assertEqual(set(self.pending()["owners"]), set(expected))
                self.assert_finished(self.attempt(), ["app1"] + expected)

    def test_unhealthy_first_install_writes_no_marker_and_the_retry_finishes(self):
        (common.STATE / "installed/app1").unlink()
        (common.STATE / "metadata/app1.json").unlink()
        self.attempt(expected=1, unhealthy="app1")
        self.assertTrue((common.STATE / "metadata/app1.json").is_file())
        self.assertFalse((common.STATE / "installed/app1").exists())
        self.attempt()
        self.assertTrue((common.STATE / "installed/app1").is_file())

    def test_import_failure_rebuilds_actual_archives_with_identical_registrations(self):
        self.changed()
        old = (common.STATE / "identity/files/identity-clients.tar").read_bytes()
        self.attempt(expected=1, archive_failure="identity")
        self.assertEqual(
            (common.STATE / "identity/files/identity-clients.tar").read_bytes(), old
        )
        self.assert_finished(self.attempt(), ["app1", "identity", "platform"])
        self.assertNotEqual(
            (common.STATE / "identity/files/identity-clients.tar").read_bytes(), old
        )
        self.assert_imports(True)

    def test_pending_route_work_combines_with_a_new_client_change(self):
        self.write("components/app1/route.conf", "location /app1/ { return 220; }\n")
        self.attempt(expected=1, failure=service("app1"))
        self.assertEqual(self.pending()["owners"], ["platform"])
        self.changed()
        self.assert_finished(self.attempt(), ["app1", "identity", "platform"])
        self.assert_imports(True)

    def test_partial_public_client_write_resumes_from_the_incoming_descriptor(self):
        self.changed()
        (common.STATE / "clients/app1/client.crt").unlink()
        self.attempt(expected=1, write_failure="clients/app1/client.crt")
        self.assert_finished(self.attempt(), ["app1", "identity", "platform"])
        self.assert_imports(True)

    def test_identity_install_records_resume_before_publishing_completion(self):
        """Metadata is written before registrations and services; the marker last."""
        # Start without installed dependents, as on a first Identity installation.
        for component in ("app1", "app2"):
            (common.STATE / "installed" / component).unlink()
        self.before = self.protected()
        marker = common.STATE / "installed/identity"
        metadata = common.STATE / "metadata/identity.json"
        for first_install in (True, False):
            for target in ("metadata/identity.json", "installed/identity"):
                for interrupted in (False, True):
                    with self.subTest(
                        first_install=first_install,
                        target=target,
                        interrupted=interrupted,
                    ):
                        if first_install:
                            marker.unlink()
                            metadata.unlink()
                            previous = None
                        else:
                            self.mark_installed("identity", "1.1.0")
                            previous = metadata.read_bytes(), marker.read_bytes()
                        write_version(self.root / "components/identity", "1.2.0")
                        descriptor = self.select("identity")
                        option = "record_interrupt" if interrupted else "record_failure"
                        events = self.attempt(
                            expected=99 if interrupted else 1, **{option: target}
                        )
                        current = (
                            (metadata.read_bytes(), marker.read_bytes())
                            if marker.exists()
                            else None
                        )
                        if target == "metadata/identity.json":
                            # Nothing was registered or restarted with old metadata.
                            self.assertNotIn(service("identity"), events)
                            self.assertEqual(current, previous)
                            if first_install:
                                self.assertFalse(metadata.exists())
                        else:
                            self.assertIn(service("identity", "is-active"), events)
                            # Even after every owner is acknowledged, a failed
                            # completion-marker write must leave the attempt open.
                            self.assertEqual(self.pending()["component"], "identity")
                            self.assertEqual(self.pending()["owners"], [])
                            self.assertEqual(
                                json.loads(metadata.read_text()),
                                descriptor,
                            )
                            self.assertEqual(
                                marker.read_bytes() if marker.exists() else None,
                                previous[1] if previous else None,
                            )
                        events = self.attempt()
                        self.assertIn(service("identity"), events)
                        self.assertEqual(marker.read_bytes(), b"1.2.0\n1\n")
                        self.assertEqual(
                            json.loads(metadata.read_text()),
                            descriptor,
                        )
                        for path in (marker, metadata):
                            self.assertEqual(self.mode(path), 0o600)
                        self.assertEqual(self.protected(), self.before)
        # A later platform upgrade can read the completed Identity contract.
        write_version(self.root / "components/platform", "1.2.0")
        self.select("platform")
        self.attempt()

    def test_uninstall_owner_failure_resumes_without_yaml_and_preserves_data(self):
        self.attempt("uninstall", expected=1, failure=service("platform", "is-active"))
        self.assertFalse(catalog.component_paths("app1")[2].exists())
        self.assertEqual(self.pending()["owners"], ["platform"])
        events = self.attempt("uninstall")
        self.assert_finished(events, ["platform"])
        self.assert_imports(False)
        self.assertFalse((common.STATE / "installed/app1").exists())
        self.assertFalse(any(event[:2] == ["podman", "volume"] for event in events))

    def test_uninstall_import_failure_retries_before_owner_restart(self):
        self.attempt("uninstall", expected=1, archive_failure="identity")
        self.assertEqual(set(self.pending()["owners"]), {"identity", "platform"})
        self.assert_finished(self.attempt("uninstall"), ["identity", "platform"])
        self.assert_imports(False)

    def test_delete_data_retry_handles_already_removed_volumes_and_scopes_deletion(
        self,
    ):
        volumes = ["app1-data", "app1-session", "app2-data", "identity-data"]
        self.write("host-volumes.json", json.dumps(volumes))
        self.attempt(
            "uninstall",
            expected=1,
            delete_data=True,
            failure=["podman", "volume", "rm", "app1-session"],
        )
        self.assertEqual(
            json.loads((self.root / "host-volumes.json").read_text()), volumes[1:]
        )
        events = self.attempt("uninstall", delete_data=True)
        self.assertEqual(
            [event for event in events if event[:3] == ["podman", "volume", "rm"]],
            [["podman", "volume", "rm", "app1-session"]],
        )
        self.assertEqual(
            json.loads((self.root / "host-volumes.json").read_text()), volumes[2:]
        )
        self.assertFalse((common.STATE / "app1").exists())
        self.assertFalse((common.STATE / "pending-operation.json").exists())
        after = self.protected()
        self.assertEqual(
            after,
            {
                name: value
                for name, value in self.before.items()
                if not name.startswith("app1/")
            },
        )

    def test_mounted_config_map_deletion_survives_retry_after_yaml_is_removed(self):
        manifest = self.root / "components/app1/manifests/10-pod.yaml"
        documents = list(yaml.safe_load_all(manifest.read_text()))
        pod = next(doc for doc in documents if doc.get("kind") == "Pod")
        pod["spec"]["volumes"].append(
            {"name": "public", "configMap": {"name": "app1-public-config"}}
        )
        documents.append(
            {
                "kind": "ConfigMap",
                "metadata": {"name": "app1-public-config"},
                "data": {"template": "public configuration"},
            }
        )
        manifest.write_text(yaml.safe_dump_all(documents))
        self.attempt()
        volumes = ["app1-data", "app1-public-config", "app1-session", "app2-data"]
        self.write("host-volumes.json", json.dumps(volumes))
        self.attempt(
            "uninstall",
            expected=1,
            delete_data=True,
            failure=["podman", "volume", "rm", "app1-session"],
        )
        self.assertFalse(catalog.component_paths("app1")[2].exists())
        self.assertEqual(
            json.loads((self.root / "host-volumes.json").read_text()), volumes[2:]
        )
        events = self.attempt("uninstall", delete_data=True)
        self.assertEqual(
            [event for event in events if event[:3] == ["podman", "volume", "rm"]],
            [["podman", "volume", "rm", "app1-session"]],
        )
        self.assertEqual(
            json.loads((self.root / "host-volumes.json").read_text()), volumes[3:]
        )
        self.assertFalse((common.STATE / "pending-operation.json").exists())
        self.assertEqual(
            self.protected(),
            {
                name: value
                for name, value in self.before.items()
                if not name.startswith("app1/")
            },
        )

    def test_uninstall_retry_after_marker_and_data_are_already_gone(self):
        self.write("host-volumes.json", '["app1-data", "app1-session"]')
        self.attempt("uninstall", expected=1, delete_data=True, clear_failure=True)
        self.assertFalse((common.STATE / "installed/app1").exists())
        self.assertFalse((common.STATE / "app1").exists())
        self.assertEqual(self.pending()["owners"], [])
        record = (common.STATE / "uninstalled/app1").read_text()
        events = self.attempt("uninstall", delete_data=True, report_removed=True)
        # The marker is gone; the record written before it names the delivery.
        self.assertEqual(events[-1], ["removed"] + record.splitlines())
        self.assertEqual(record.splitlines()[1], "1")
        self.assertFalse(
            any(event[:3] == ["podman", "volume", "rm"] for event in events)
        )
        self.assertFalse((common.STATE / "pending-operation.json").exists())

    def test_a_damaged_uninstall_record_stops_the_retry_with_its_pending_work(self):
        """A cut off build number is another build, never a guess at the right one."""
        self.write("host-volumes.json", '["app1-data", "app1-session"]')
        self.attempt("uninstall", expected=1, clear_failure=True)
        self.assertFalse((common.STATE / "installed/app1").exists())
        record = common.STATE / "uninstalled/app1"
        version = record.read_text().splitlines()[0]
        pending = (common.STATE / "pending-operation.json").read_bytes()
        damaged = (version + "\n1").encode()  # build 12, cut off
        record.write_bytes(damaged)
        self.attempt("uninstall", expected=1)
        self.assertEqual(record.read_bytes(), damaged)
        self.assertEqual(
            (common.STATE / "pending-operation.json").read_bytes(), pending
        )
        record.write_text(version + "\n12\n")
        events = self.attempt("uninstall", report_removed=True)
        self.assertEqual(events[-1], ["removed", version, "12"])
        self.assertFalse((common.STATE / "pending-operation.json").exists())
        self.assertEqual(self.protected(), self.before)

    GENERATED = "[A-Za-z0-9]{32}"  # the text generate_secrets writes

    def add_generated_secret(self):
        """A setting of app1 that its next install must generate a value for."""
        path = common.STATE / "app1/config.yaml"
        config = yaml.safe_load(path.read_text())
        config.setdefault("SECRET_FILES", {})["app1-made"] = [
            {"path": "credentials/made", "generate": ["value"]}
        ]
        self.write("home/app1/config.yaml", yaml.safe_dump(config), 0o600)
        manifest = self.root / "components/app1/manifests/10-pod.yaml"
        documents = list(yaml.safe_load_all(manifest.read_text()))
        documents[-1]["spec"]["containers"][0]["envFrom"] = [
            {"secretRef": {"name": "app1-made"}}
        ]
        manifest.write_text(yaml.safe_dump_all(documents))
        return common.STATE / "app1/credentials/made/value"

    def rendered_value(self):
        documents = yaml.safe_load_all(catalog.component_paths("app1")[2].read_text())
        secret = next(d for d in documents if d["metadata"]["name"] == "app1-made")
        self.assertEqual(list(secret["data"]), ["value"])
        return base64.b64decode(secret["data"]["value"])

    def assert_generated_once(self, value):
        """Complete, private, installed, and the same after another install."""
        data = value.read_bytes()
        self.assertTrue(re.fullmatch(self.GENERATED.encode(), data), len(data))
        self.assertTrue(self.rendered_value() == data)
        self.assertEqual((self.mode(value), self.mode(value.parent)), (0o600, 0o700))
        self.attempt()
        self.assertTrue(value.read_bytes() == data)
        after = self.protected()
        self.assertEqual({name: after[name] for name in self.before}, self.before)

    def test_a_generated_secret_is_never_published_incomplete(self):
        value = self.add_generated_secret()
        self.before = self.protected()
        saved = self.root / "saved"
        shutil.copytree(common.STATE, saved)
        for end, code in (("error", 1), ("exit", 99)):
            for length in (0, 3, 32):
                with self.subTest(end=end, length=length):
                    shutil.rmtree(common.STATE)
                    shutil.copytree(saved, common.STATE)
                    self.attempt(
                        expected=code, short_write=[self.GENERATED, length, end]
                    )
                    self.assertFalse(value.exists())
                    self.assertFalse((common.STATE / "pending-operation.json").exists())
                    if end == "error":
                        self.assertEqual(list(common.STATE.rglob(".generated-*")), [])
                    self.attempt()
                    self.assert_generated_once(value)

    def test_an_exit_around_publishing_a_generated_secret_is_continued(self):
        value = self.add_generated_secret()
        self.before = self.protected()
        self.attempt(expected=99, link_exit=["value", "before"])
        self.assertFalse(value.exists())
        self.attempt(expected=99, link_exit=["value", "after"])
        published = value.read_bytes()
        self.assertEqual(self.mode(value), 0o600)
        self.attempt()
        self.assertTrue(value.read_bytes() == published)
        self.assert_generated_once(value)

    def test_a_short_supplied_secret_is_kept(self):
        """Its length says nothing about whether a value is complete."""
        value = self.add_generated_secret()
        self.write("home/app1/credentials/made/value", b"abc", 0o600)
        self.attempt()
        self.assertEqual(value.read_bytes(), b"abc")
        self.assertEqual(self.rendered_value(), b"abc")

    NETWORK = r".*\[Network\]\nNetworkName=myproduct\n"  # the shared network's text

    def test_a_first_shared_network_is_never_published_incomplete(self):
        network = common.QUADLET_DIR / "myproduct.network"
        expected = network.read_bytes()
        network.unlink()
        self.changed()
        self.before = self.protected()
        saved = self.root / "saved"
        shutil.copytree(common.STATE, saved)
        for options, code, published in (
            ({"short_write": [self.NETWORK, 0, "exit"]}, 99, False),
            ({"short_write": [self.NETWORK, 4, "error"]}, 1, False),
            ({"link_exit": [network.name, "before"]}, 99, False),
            ({"link_exit": [network.name, "after"]}, 99, True),
        ):
            with self.subTest(**options):
                shutil.rmtree(common.STATE)
                shutil.copytree(saved, common.STATE)
                self.attempt("install", code, **options)
                self.assertEqual(network.exists(), published)
                if published:
                    self.assertEqual(network.read_bytes(), expected)
                    self.assertEqual(self.mode(network), 0o644)
                self.assertEqual(self.pending()["component"], "app1")
                self.assertEqual(self.protected(), self.before)
                self.assert_finished(self.attempt(), ["app1", "identity", "platform"])
                self.assertEqual(network.read_bytes(), expected)
                self.assertEqual(self.mode(network), 0o644)

    def test_a_network_that_appears_after_the_first_check_is_compared(self):
        network, text = deploy.check_shared_network()
        _, _, output, quadlet = catalog.component_paths("app1")
        before = (output.read_bytes(), quadlet.read_bytes())
        network.write_text(text + "# another definition\n")
        with self.assertRaisesRegex(common.DeployError, "shared network differs"):
            deploy.write_component_units_and_imports("app1", "", {}, "", network, text)
        self.assertEqual((output.read_bytes(), quadlet.read_bytes()), before)

    def test_an_existing_shared_network_is_kept_or_refused(self):
        network = common.QUADLET_DIR / "myproduct.network"
        network.chmod(0o600)
        before = (network.read_bytes(), network.stat().st_ino)
        self.attempt()
        self.assertEqual((network.read_bytes(), network.stat().st_ino), before)
        self.assertEqual(self.mode(network), 0o600)
        network.write_bytes(before[0] + b"# another definition\n")
        self.changed()
        self.before = self.protected()
        events = self.attempt(expected=1)
        self.assertIn("shared network differs", events[-1][2])
        self.assertIn("Do not delete", events[-1][2])
        self.assertEqual(len(events), 1)  # no host command
        self.assertEqual(self.protected(), self.before)
        self.assertTrue(network.read_bytes().endswith(b"# another definition\n"))
        self.assertFalse((common.STATE / "pending-operation.json").exists())

    def test_an_unfinished_first_install_can_be_given_up(self):
        (common.STATE / "installed/app1").unlink()
        (common.STATE / "metadata/app1.json").unlink()
        self.attempt(expected=1, failure=service("app1"))
        self.assertTrue((common.STATE / "metadata/app1.json").is_file())
        self.assertFalse((common.STATE / "installed/app1").exists())
        self.assertEqual(self.pending()["operation"], "install")
        self.attempt("uninstall")
        self.assertFalse((common.STATE / "pending-operation.json").exists())
        self.assertFalse((common.STATE / "metadata/app1.json").exists())
        self.assertFalse(catalog.component_paths("app1")[2].exists())
        self.assertEqual((common.STATE / "uninstalled/app1").read_text(), "1.2.3\n1\n")
        self.assertTrue((common.STATE / "app1/config.yaml").is_file())

    def test_a_first_install_without_its_pending_record_names_the_retry(self):
        """The record was lost; what the install had begun is then unknown."""
        (common.STATE / "installed/app1").unlink()
        events = self.attempt("uninstall", expected=1)
        self.assertEqual([event[0] for event in events], ["error"])
        self.assertIn("has an unfinished first install", events[0][2])

    def test_the_files_go_only_when_the_unit_and_its_pods_are_gone(self):
        for stop, state, pods, message in (
            (0, "inactive", "app10-web\nhelp-web\n", None),
            (0, "failed", "", None),
            (5, "inactive", "", None),  # not loaded
            (1, "inactive", "", "CalledProcessError"),
            (0, "active", "", "app1 is still running"),
            (5, "deactivating", "", "app1 is still running"),
            (0, None, "", "Cannot check whether app1 is stopped"),
            (0, "", "", "app1 is still running"),
            (0, "inactive", "app1-web\n", "app1-web"),
            (5, "inactive", "app1-web\n", "app1-web"),
            (0, "inactive", None, "Cannot check whether pods of app1"),
        ):

            def query(args, state=state, pods=pods, **options):
                unit = args[0] == "systemctl"
                answer = state if unit else pods
                text = f"ActiveState={state}\n" if unit and state else answer
                return subprocess.CompletedProcess(
                    args, 125 if answer is None else 0, text or "", ""
                )

            error = subprocess.CalledProcessError(stop, ["CalledProcessError"])
            with self.subTest(stop=stop, state=state, pods=pods), mock.patch.object(
                deploy, "run", side_effect=error if stop else None
            ), mock.patch.object(subprocess, "run", query):
                if message is None:
                    deploy.stop_service("app1")
                else:
                    with self.assertRaisesRegex(Exception, message):
                        deploy.stop_service("app1")

    def test_data_that_could_be_another_components_is_not_deleted(self):
        """Also the release's own command checks, before anything is stopped."""
        kept = ["app1-data", "app1-extra-db"]
        self.write("host-volumes.json", json.dumps(kept))
        begun = self.root / "home/pending-operation.json"
        record = self.write("home/uninstalled/app1-extra", "1.0.0\n1\n")

        def refused(message):
            before = begun.read_bytes() if begun.exists() else None
            events = self.attempt("uninstall", expected=1, delete_data=True)
            self.assertEqual([event[0] for event in events], ["error"])
            self.assertIn(message, events[0][2])
            self.assertEqual(begun.read_bytes() if begun.exists() else None, before)
            self.assertEqual(
                json.loads((self.root / "host-volumes.json").read_text()), kept
            )

        refused("component app1-extra starts with app1-")
        record.rename(record.with_name("Not-an-ID"))
        refused("Not-an-ID")
        record.with_name("Not-an-ID").unlink()
        # Again on a retry: the record can have come since.
        self.attempt(
            "uninstall",
            expected=1,
            delete_data=True,
            failure=service("app1", "stop"),
        )
        record.write_text("1.0.0\n1\n")
        refused("component app1-extra starts with app1-")
        record.unlink()
        # Without the other component both volumes are app1's own.
        self.attempt("uninstall", delete_data=True)
        self.assertEqual(json.loads((self.root / "host-volumes.json").read_text()), [])

    def test_flag_conflicts_installs_and_dependencies_refuse_during_uninstall(self):
        self.attempt("uninstall", expected=1, failure=service("app1", "stop"))
        before = (common.STATE / "pending-operation.json").read_bytes()
        for action, options in (
            ("uninstall", {"delete_data": True}),
            ("install", {}),
            ("init-config", {}),
        ):
            events = self.attempt(action, expected=1, **options)
            self.assertEqual(len(events), 1)
            self.assertEqual(events[0][0], "error")
            self.assertEqual(
                (common.STATE / "pending-operation.json").read_bytes(), before
            )
        self.select("identity")
        # Model an uninstalling dependency: start its pending record in a fresh fixture state.
        state = self.pending()
        state.update(component="identity", owners=[])
        (common.STATE / "pending-operation.json").write_text(json.dumps(state))
        self.select("app1")
        events = self.attempt(expected=1)
        self.assertIn("Pending uninstall for identity", events[0][-1])

    def test_another_components_pending_install_cannot_be_discarded(self):
        self.changed()
        self.attempt(expected=1, failure=service("app1"))
        before = (common.STATE / "pending-operation.json").read_bytes()
        self.select("identity")
        for action in ("install", "uninstall"):
            self.attempt(action, expected=1)
        self.assertEqual((common.STATE / "pending-operation.json").read_bytes(), before)

    def test_invalid_or_symlinked_pending_state_refuses_before_host_calls(self):
        path = common.STATE / "pending-operation.json"
        invalid = [
            "{",
            "[]",
            json.dumps({"operation": "unknown"}),
            json.dumps(
                {
                    "operation": "uninstall",
                    "component": "app1",
                    "product": "myproduct",
                    "owners": [],
                    "delete_data": "yes",
                }
            ),
        ]
        for text in invalid:
            self.write("home/pending-operation.json", text, 0o600)
            for action in ("install", "uninstall"):
                events = self.attempt(action, expected=1)
                self.assertEqual(len(events), 1)
                self.assertIn("Invalid pending-operation", events[0][-1])
                self.assertEqual(path.read_text(), text)
        path.chmod(0o644)
        self.attempt(expected=1)
        path.unlink()
        other = self.write("elsewhere", "untouched", 0o600)
        path.symlink_to(other)
        self.attempt(expected=1)
        self.attempt("uninstall", expected=1)
        self.assertEqual(other.read_text(), "untouched")

    def test_volume_inspection_error_remains_pending_and_is_not_absence(self):
        self.write("host-volumes.json", '["app1-data", "app1-session"]')
        self.attempt(
            "uninstall",
            expected=1,
            delete_data=True,
            failure=["podman", "volume", "ls", "--format", "{{.Name}}"],
        )
        self.assertTrue((common.STATE / "pending-operation.json").exists())
        self.assertEqual(
            json.loads((self.root / "host-volumes.json").read_text()),
            ["app1-data", "app1-session"],
        )
        self.attempt("uninstall", delete_data=True)
        self.assertFalse((common.STATE / "pending-operation.json").exists())


class RuntimeUninstallTests(RetryFixture):
    """<product> --uninstall over the real deploy.sh code; only the host is simulated."""

    def setUp(self):
        super().setUp()
        lib = self.root / "lib"
        (lib / "myproduct").mkdir(parents=True)
        (lib / "myproduct/state").symlink_to(common.STATE)
        self.options = {}
        package = host.Package("myproduct-app1-1.2.3-1", "1.2.3", 1, "app1", None)
        for target, values in (
            (host, {"LIB": lib, "installed": lambda product: [package]}),
            (
                runtime,
                {
                    "check_account": lambda product: None,
                    "deploy": self.status,
                    "deployed": self.deployed,
                    "service_run": self.service_run,
                    # It refuses the linked state directory of this fixture.
                    "remove_credential_copy": lambda product: None,
                },
            ),
        ):
            patch = mock.patch.multiple(target, **values)
            patch.start()
            self.addCleanup(patch.stop)
        self.volumes = self.root / "host-volumes.json"
        self.volumes.write_text('["app1-data", "app1-old", "app2-data"]')
        self.active = self.root / "host-service-active"

    def status(self, path, *command, capture):
        """The real deploy.sh status --json, in its own process."""
        parameters = {
            "root": str(self.root),
            "source": str(SOURCE),
            "record": str(self.root / "status.json"),
            "action": "status",
        }
        self.assertEqual((command, capture), (("status", "--json"), True))
        return REAL_RUN(
            [sys.executable, "-B", str(DRIVER)],
            input=json.dumps(parameters),
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            universal_newlines=True,
            check=False,
        )

    def deployed(self, path, *command):
        options = dict(self.options, delete_data="--delete-data" in command)
        self.attempt("uninstall", expected=options.pop("expected", 0), **options)
        if self.options:
            raise host.ToolError("deploy.sh uninstall stopped")

    def service_run(self, product, *command):
        self.assertEqual(command[:3], ("podman", "volume", "ls"))
        return subprocess.CompletedProcess(command, 0, "\n".join(self.left()), "")

    def uninstall(self, delete_data=True):
        runtime.uninstall("myproduct", "app1", delete_data)

    def left(self):
        return json.loads(self.volumes.read_text())

    def test_each_interruption_is_finished_by_the_same_command(self):
        reload = ["systemctl", "--user", "daemon-reload"]
        remove = ["podman", "volume", "rm"]
        everything = ["app1-data", "app1-old", "app2-data"]
        for name, options, left in (
            ("before the stop", {"interrupt": service("app1", "stop")}, everything),
            ("after the files", {"interrupt": reload}, everything),
            ("first volume", {"interrupt": [*remove, "app1-data"]}, everything),
            ("next volume", {"interrupt": [*remove, "app1-old"]}, everything[1:]),
            ("volume in use", {"failure": [*remove, "app1-old"]}, everything[1:]),
            ("last step", {"clear_failure": True}, ["app2-data"]),
        ):
            with self.subTest(name=name):
                self.options = dict(
                    options, expected=99 if "interrupt" in options else 1
                )
                with self.assertRaises(host.ToolError):
                    self.uninstall()
                self.assertEqual(self.left(), left)
                self.assertIs(self.pending()["delete_data"], True)
                self.options = {}
                self.active.write_text("")  # A reboot can start it again.
                self.uninstall()
                self.assertFalse(self.active.exists())
                self.assertEqual(self.left(), ["app2-data"])
                self.assertFalse((common.STATE / "pending-operation.json").exists())
                self.assertFalse((common.STATE / "app1").exists())
                self.uninstall()  # Repeating a completed deletion is harmless.
            self.install_again()

    def install_again(self):
        """app1 installed again with its data, for the next interruption."""
        self.write("home/app1/config.yaml", "{}\n", 0o600)
        for name, (data, mode) in self.before.items():
            if name.startswith("app1/"):
                self.write("home/" + name, data, mode & 0o777)
        self.attempt()
        self.volumes.write_text('["app1-data", "app1-old", "app2-data"]')

    def test_a_volume_in_use_is_named_with_the_others_that_remain(self):
        # Podman promises no order; the product's own is always the same.
        self.volumes.write_text('["app1-old", "app2-data", "app1-data"]')
        failure = ["podman", "volume", "rm", "app1-data"]
        events = self.attempt(
            "uninstall", expected=1, delete_data=True, failure=failure
        )
        self.assertIn(
            "these volumes remain: app1-data, app1-old. Run the same command again",
            events[-1][2],
        )

    def test_data_that_was_kept_is_never_deleted_by_a_later_command(self):
        self.uninstall(delete_data=False)
        with self.assertRaisesRegex(host.ToolError, "its data kept"):
            self.uninstall()
        self.attempt("uninstall", expected=1, delete_data=True)  # deploy.sh itself
        self.assertEqual(self.left(), ["app1-data", "app1-old", "app2-data"])
        self.assertEqual(self.protected(), self.before)

    def test_a_service_started_by_a_reboot_is_stopped_before_its_files_go(self):
        # Stopped here, the service is down and its Quadlet file still there.
        self.options = {
            "interrupt": ["podman", "pod", "ps", "--format", "{{.Name}}"],
            "expected": 99,
        }
        quadlet = catalog.component_paths("app1")[3]
        with self.assertRaises(host.ToolError):
            self.uninstall(delete_data=False)
        self.assertTrue(quadlet.exists())
        self.options = {}
        self.active.write_text("")
        self.uninstall(delete_data=False)
        self.assertFalse(self.active.exists())
        self.assertFalse(quadlet.exists())
        self.assertEqual(self.protected(), self.before)

    def test_another_data_choice_is_refused_before_any_change(self):
        for begun, choice in ((False, "without"), (True, "with")):
            with self.subTest(begun=begun):
                stop = {"interrupt": service("app1", "stop"), "expected": 99}
                self.attempt("uninstall", delete_data=begun, **stop)
                self.active.write_text("")
                events = self.attempt("uninstall", expected=1, delete_data=not begun)
                self.assertEqual([event[0] for event in events], ["error"])
                self.assertIn(f"was started {choice} --delete-data", events[0][2])
                self.assertTrue(self.active.exists())
                self.assertEqual(self.left(), ["app1-data", "app1-old", "app2-data"])
                self.assertEqual(self.protected(), self.before)
                self.uninstall(delete_data=begun)
            self.install_again()
