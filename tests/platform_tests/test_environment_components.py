"""A target environment's components, and environment-neutral deliveries.

Bundles and RPMs are built without an environment; the operator's file
/var/lib/<product>/state/<environment>.yaml selects the components and their
overrides at deployment. Expected names and values are written out here,
never computed with the selection under test.
"""

import base64
import contextlib
import copy
import io
import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path
from unittest import mock

import bundle
import rpms
import yaml
from deployment import (
    catalog,
    cli,
    common,
    deploy,
    layout,
    registrations,
    status,
)

from helpers.product_fixture import RENAMED, ProductFixture

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "tools"))
import host  # pyright: ignore[reportMissingImports] - tools/ above
import runtime  # pyright: ignore[reportMissingImports] - tools/ above

from helpers.version_fixture import write_version


def package(descriptor, path):
    """The installed package of a built release, as tools/host.py reads it."""
    return host.Package(
        path.name,
        descriptor["version"],
        descriptor["build"],
        descriptor["name"],
        None,
    )


def api_pod(name):
    container = {"name": "main", "image": f"localhost/{name}:1"}
    container["imagePullPolicy"] = "Never"
    return {
        "apiVersion": "v1",
        "kind": "Pod",
        "metadata": {"name": name + "-server"},
        "spec": {"containers": [container]},
    }


def api_component(name):
    """An API backend that declares and uses its own generated secret."""
    return {
        "manifests": [api_pod(name)],
        "defaults": {
            "SECRET_FILES": {
                name + "-api-secret": [
                    {"path": "credentials/api-secret", "generate": ["value"]}
                ]
            }
        },
        "env": {
            "main": {"Authentication__ApiSecret": f"@@secret:{name}-api-secret/value@@"}
        },
    }


# accounts (Identity) has no API registration of its own: ledger and reports
# are optional APIs, registered only by the environments that include them.
PRODUCT = {
    "accounts": {
        "role": "identity",
        "manifests": [api_pod("accounts")],
        "env": {"main": {"Logging__Level": "Information"}},
    },
    "ledger": api_component("ledger"),
    "reports": api_component("reports"),
}


def registration(index, api):
    return {
        f"ApiResources__{index}__Name": api,
        f"ApiResources__{index}__ApiSecrets__0__Value": f"@@secret:{api}-api-secret/value@@",
    }


def environment_file(components, accounts=None):
    document = {"components": components}
    if accounts:
        document["overrides"] = {"accounts": {"ENVIRONMENT": {"main": accounts}}}
    return yaml.safe_dump(document, sort_keys=False)


class TargetSelectionTests(ProductFixture):
    """One set of neutral releases; the target's file decides the product."""

    def setUp(self):
        super().setUp()
        self.write_product(copy.deepcopy(PRODUCT))
        self.releases_built = self.build_and_unpack()
        shutil.rmtree(self.source)

    def quiet(self, action, *args):
        with contextlib.redirect_stdout(io.StringIO()):
            return action(*args)

    def test_moving_to_a_smaller_environment_needs_an_explicit_uninstall(self):
        releases = self.releases_built
        self.place_environment(
            "prod1",
            environment_file(
                ["accounts", "ledger", "reports"],
                dict(registration(0, "ledger"), **registration(1, "reports")),
            ),
        )
        with self.environment():
            for name in ("accounts", "ledger", "reports"):
                self.install(releases[name], environment_name="prod1")
            installed = catalog.load_installed_metadata(common.STATE)
            self.assertEqual(
                sorted(installed["accounts"]["api_secrets"]), ["ledger", "reports"]
            )
            # The operator's smaller environment: the same releases, no ledger.
            self.place_environment(
                "prod1",
                environment_file(["accounts", "reports"], registration(0, "reports")),
            )
            self.use_root(releases["accounts"])
            before = sorted(str(path) for path in common.STATE.rglob("*"))
            with self.assertRaisesRegex(
                common.DeployError,
                "This accounts release has no API secret line for installed "
                "ledger; uninstall ledger first",
            ):
                deploy.install("prod1")
            self.assertEqual(
                sorted(str(path) for path in common.STATE.rglob("*")), before
            )
            # ledger is not in the environment: its own install is refused too.
            self.use_root(releases["ledger"])
            with self.assertRaisesRegex(
                common.DeployError, "ledger is not in components:"
            ):
                deploy.install("prod1")
            self.quiet(deploy.uninstall)
            self.install(releases["accounts"], environment_name="prod1")
            installed = catalog.load_installed_metadata(common.STATE)
            self.assertNotIn("ledger", installed)
            self.assertEqual(
                installed["accounts"]["api_secrets"],
                {"reports": {"index": 0, "secret": "reports-api-secret/value"}},
            )
            report = status.collect()
            self.assertEqual(report["uninstalled"], ["ledger"])
            self.assertEqual(runtime.uninstalled(common.STATE), ["ledger"])
            with contextlib.redirect_stdout(io.StringIO()) as shown:
                status.status()
            self.assertIn("Uninstalled: ledger", shown.getvalue())
        # The environment file is the operator's and stays as written.
        self.assertIn("reports", (common.STATE / "prod1.yaml").read_text())


class RuntimeFixture(ProductFixture):
    """tools/runtime.py over the real deploy.sh code."""

    def identity_api_value(self):
        """The value Identity's rendered accounts-apis Secret holds for ledger."""
        path = common.QUADLET_DIR / "myproduct-accounts.yaml"
        for document in yaml.safe_load_all(path.read_text()):
            if document and document["metadata"]["name"] == "accounts-apis":
                return base64.b64decode(
                    document["data"]["ApiResources__0__ApiSecrets__0__Value"]
                )
        raise AssertionError("no accounts-apis Secret")

    def run_runtime(self, environment_name, *component):
        """tools/runtime.py's install, each deploy.sh call run by its release in-process.

        Only the host is simulated: the installed packages are the unpacked
        releases, /var/lib/myproduct/state is the fixture's state, host.conf
        holds the port of a prepared host, and the final plain status (which
        asks systemd) passes.
        """
        lib = self.root / "var-lib"
        (lib / "myproduct").mkdir(parents=True, exist_ok=True)
        if not (lib / "myproduct/state").exists():
            (lib / "myproduct/state").symlink_to(common.STATE)
        found = {
            name: (
                package(catalog.load_bundle_descriptor(path), path),
                path,
                yaml.safe_load((path / "bundle.yaml").read_text()),
            )
            for name, path in self.releases_built.items()
        }
        installs = []

        def deploy_sh(path, *command, capture=False):
            if command[0] == "init-layout" or command == ("status",):
                return subprocess.CompletedProcess(command, 0, "", "")
            self.use_root(path)
            if command[0] == "install":
                installs.append(path.name.split("-")[1])
            out, err = io.StringIO(), io.StringIO()
            with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
                code = cli.main(list(command))
            return subprocess.CompletedProcess(
                command, code, out.getvalue(), err.getvalue()
            )

        args = runtime.parser("myproduct").parse_args(
            ["--environment", environment_name, *component]
        )
        with mock.patch.multiple(
            runtime,
            check_account=mock.Mock(),
            releases=mock.Mock(return_value=found),
            deploy=deploy_sh,
        ), mock.patch.multiple(
            host, LIB=lib, configured_port=mock.Mock(return_value=8443)
        ), self.environment():
            with contextlib.redirect_stdout(io.StringIO()):
                runtime.install("myproduct", args)
        return installs


class TargetEffectTests(RuntimeFixture):
    """The same versions, another file: what changed is installed again."""

    def setUp(self):
        super().setUp()
        product = copy.deepcopy(PRODUCT)
        # Two keys of one secret and a second secret: Identity may name any.
        product["ledger"]["defaults"]["SECRET_FILES"] = {
            "ledger-api-secret": [
                {"path": "credentials/api-secret", "generate": ["value", "alternate"]}
            ],
            "ledger-api-key": [{"path": "credentials/api-key", "generate": ["value"]}],
        }
        product["ledger"]["env"]["main"]["Authentication__ApiKey"] = (
            "@@secret:ledger-api-key/value@@"
        )
        self.write_product(product)
        self.releases_built = self.build_and_unpack()
        shutil.rmtree(self.source)

    def test_a_resumed_install_is_decided_again_after_identity(self):
        """Pending first, then the environment in order: the API role is applied."""
        releases = self.releases_built
        self.place_environment("prod1", environment_file(["accounts", "ledger"]))
        with self.environment():
            for name in ("accounts", "ledger"):
                self.install(releases[name], environment_name="prod1")
            # A reinstall of ledger stops at its service start.
            failing = mock.patch.object(
                deploy, "restart_service", side_effect=OSError("power loss")
            )
            with failing, self.assertRaises(OSError):
                self.install(releases["ledger"], environment_name="prod1")
            self.assertEqual(status.collect()["pending"]["component"], "ledger")
        # Meanwhile the file makes ledger an API of accounts.
        self.place_environment(
            "prod1",
            environment_file(["accounts", "ledger"], registration(0, "ledger")),
        )
        installs = self.run_runtime("prod1")
        self.assertEqual(installs, ["ledger", "accounts", "ledger"])
        installed = catalog.load_installed_metadata(common.STATE)
        self.assertEqual(installed["ledger"]["apis"], "accounts")
        self.assertTrue((common.STATE / "apis/ledger/value").is_file())
        with self.environment():
            self.assertIsNone(status.collect()["pending"])
            # The same command again changes nothing.
            self.assertEqual(self.run_runtime("prod1"), [])

    def test_another_secret_line_for_an_api_is_not_yet_applied(self):
        """Identity names another key or secret of ledger: ledger delivers it again."""
        releases = self.releases_built
        self.place_environment(
            "prod1",
            environment_file(["accounts", "ledger"], registration(0, "ledger")),
        )
        with self.environment():
            for name in ("accounts", "ledger"):
                self.install(releases[name], environment_name="prod1")
            for secret, path in (
                ("ledger-api-secret/alternate", "credentials/api-secret/alternate"),
                ("ledger-api-key/value", "credentials/api-key/value"),
            ):
                with self.subTest(secret):
                    line = {
                        "ApiResources__0__Name": "ledger",
                        "ApiResources__0__ApiSecrets__0__Value": f"@@secret:{secret}@@",
                    }
                    self.place_environment(
                        "prod1", environment_file(["accounts", "ledger"], line)
                    )
                    self.assertFalse(self.applied("accounts"))
                    self.install(releases["accounts"], environment_name="prod1")
                    self.assertFalse(self.applied("ledger"))
                    self.install(releases["ledger"], environment_name="prod1")
                    self.assertTrue(self.applied("ledger"))
                    self.assertTrue(self.applied("accounts"))
                    value = (common.STATE / "ledger" / path).read_bytes()
                    self.assertTrue(value)
                    self.assertEqual(self.identity_api_value(), value)

    def applied(self, name, environment_name="prod1"):
        """deploy.sh check-environment <environment> --json, as the runtime asks it."""
        self.use_root(self.releases_built[name])
        with contextlib.redirect_stdout(io.StringIO()) as shown:
            deploy.check_environment(environment_name, True)
        answer = json.loads(shown.getvalue().splitlines()[-1])
        self.assertEqual(answer["component"], name)
        return answer["applied"]

    def test_a_changed_override_or_api_role_is_not_yet_applied(self):
        releases = self.releases_built
        self.place_environment("prod1", environment_file(["accounts", "ledger"]))
        with self.environment():
            for name in ("accounts", "ledger"):
                self.install(releases[name], environment_name="prod1")
            self.assertTrue(self.applied("accounts"))
            self.assertTrue(self.applied("ledger"))
            self.assertEqual(
                json.loads(
                    catalog.environment_record_path(common.STATE, "ledger").read_text()
                ),
                {"api_secret": None, "environment": "prod1", "overrides": {}},
            )
            # An override changes: only accounts, which it names, is not applied.
            self.place_environment(
                "prod1",
                environment_file(["accounts", "ledger"], {"Logging__Level": "Debug"}),
            )
            self.assertFalse(self.applied("accounts"))
            self.assertTrue(self.applied("ledger"))
            self.install(releases["accounts"], environment_name="prod1")
            self.assertTrue(self.applied("accounts"))
            output = catalog.component_paths("accounts")[2]
            self.assertIn("Debug", output.read_text())
            # Identity now registers ledger: ledger's role changes only once the
            # new Identity is installed, which the runtime does first.
            self.place_environment(
                "prod1",
                environment_file(
                    ["accounts", "ledger"],
                    dict(registration(0, "ledger"), Logging__Level="Debug"),
                ),
            )
            self.assertFalse(self.applied("accounts"))
            self.assertTrue(self.applied("ledger"))
            self.install(releases["accounts"], environment_name="prod1")
            self.assertFalse(self.applied("ledger"))
            self.install(releases["ledger"], environment_name="prod1")
            self.assertTrue(self.applied("ledger"))
            self.assertEqual(
                catalog.load_installed_metadata(common.STATE)["ledger"]["apis"],
                "accounts",
            )
            # Uninstall removes the record with the marker and metadata.
            self.use_root(releases["ledger"])
            with contextlib.redirect_stdout(io.StringIO()):
                deploy.uninstall()
            self.assertFalse(
                catalog.environment_record_path(common.STATE, "ledger").exists()
            )

    def test_an_install_without_the_environment_does_not_drop_it(self):
        """Plain myproduct stops, naming the environment."""
        releases = self.releases_built
        self.place_environment(
            "prod1",
            environment_file(["accounts", "ledger"], registration(0, "ledger")),
        )
        with self.environment():
            for name in ("accounts", "ledger"):
                self.install(releases[name], environment_name="prod1")
            before = sorted(
                (str(path), path.read_bytes())
                for path in common.STATE.rglob("*")
                if path.is_file()
            )
            # ledger has no overrides, but prod1 makes it an API of accounts.
            for name in ("ledger", "accounts"):
                with self.subTest(name):
                    self.use_root(releases[name])
                    with self.assertRaisesRegex(
                        common.DeployError,
                        f"{name} was installed with --environment prod1, which gave "
                        "it overrides or an API secret line; an install without it "
                        f"would remove them. Run myproduct --environment prod1 {name} "
                        "\\(or ./deploy.sh install --environment prod1\\); nothing "
                        "was changed",
                    ):
                        deploy.install()
            after = sorted(
                (str(path), path.read_bytes())
                for path in common.STATE.rglob("*")
                if path.is_file()
            )
            self.assertEqual(after, before)
            self.assertTrue((common.STATE / "apis/ledger/value").is_file())
            # An environment that gave a component nothing: no reason to stop.
            self.place_environment("plain", environment_file(["reports"]))
            self.install(releases["reports"], environment_name="plain")
            self.install(releases["reports"])

    def test_a_lost_environment_record_is_never_taken_as_no_environment(self):
        """The marker says the install completed, so its record must exist."""
        release = self.releases_built["accounts"]
        self.place_environment(
            "prod1", environment_file(["accounts"], {"Logging__Level": "Debug"})
        )
        with self.environment():
            self.install(release, environment_name="prod1")
            record = catalog.environment_record_path(common.STATE, "accounts")
            valid = record.read_text()
            output = catalog.component_paths("accounts")[2]
            for label, damage in (
                ("file", record.unlink),
                ("directory", lambda: shutil.rmtree(str(record.parent))),
            ):
                with self.subTest(label):
                    damage()
                    before = self.state_files()
                    self.process.reset_mock()
                    with self.assertRaisesRegex(
                        common.DeployError,
                        f"accounts is installed, but {record} is missing.*nothing was "
                        "changed.*run myproduct --environment <name> accounts ",
                    ):
                        deploy.install()
                    self.assertEqual(self.state_files(), before)
                    self.assertIn("Debug", output.read_text())
                    self.process.assert_not_called()
                    # The environment's own install writes the record again.
                    self.assertFalse(self.applied("accounts"))
                    self.install(release, environment_name="prod1")
                    self.assertEqual(record.read_text(), valid)
                    self.assertTrue(self.applied("accounts"))
            # An interrupted uninstall is named as such, not as a lost record.
            record.unlink()
            registrations.save_pending(
                {
                    "operation": "uninstall",
                    "product": "myproduct",
                    "component": "accounts",
                    "owners": [],
                    "stopped": False,
                    "delete_data": False,
                    "volumes": [],
                }
            )
            with self.assertRaisesRegex(
                common.DeployError, "Pending uninstall for accounts"
            ):
                deploy.install()

    def state_files(self):
        return sorted(
            (str(path), path.is_file() and path.read_bytes())
            for path in common.STATE.rglob("*")
        )

    def assert_refused_by_both(self, message):
        """deploy.sh install (with and without the environment) and the runtime reader."""
        before = sorted(
            (str(path), path.is_file() and path.read_bytes())
            for path in common.STATE.rglob("*")
            if not str(path).startswith(str(common.STATE / "environment"))
        )
        self.use_root(self.releases_built["ledger"])
        for environment_name in (None, "prod1"):
            with self.assertRaisesRegex(common.DeployError, re.escape(message)):
                deploy.install(environment_name)
        # The runtime command's checks, also its --json question.
        for json_output in (False, True):
            with self.assertRaisesRegex(common.DeployError, re.escape(message)):
                deploy.check_environment("prod1", json_output)
        with self.assertRaisesRegex(runtime.ToolError, re.escape(message)):
            runtime.environment_installs(common.STATE)
        after = sorted(
            (str(path), path.is_file() and path.read_bytes())
            for path in common.STATE.rglob("*")
            if not str(path).startswith(str(common.STATE / "environment"))
        )
        self.assertEqual(after, before)
        self.assertTrue((common.STATE / "apis/ledger/value").is_file())

    def test_an_invalid_environment_record_is_refused_by_both_readers(self):
        """deploy.sh install and the runtime command: one contract, before any change."""
        releases = self.releases_built
        self.place_environment(
            "prod1",
            environment_file(["accounts", "ledger"], registration(0, "ledger")),
        )
        with self.environment():
            for name in ("accounts", "ledger"):
                self.install(releases[name], environment_name="prod1")
            record = catalog.environment_record_path(common.STATE, "ledger")
            valid = record.read_text()
            elsewhere = self.root / "elsewhere.json"
            elsewhere.write_text(valid)
            fields = json.loads(valid)
            cases = {
                "directory": lambda: record.mkdir(),
                "link": lambda: record.symlink_to(elsewhere),
                "not JSON": lambda: record.write_text("{"),
                "no environment": lambda: record.write_text(
                    json.dumps({"overrides": {}, "api_secret": None})
                ),
                "another field": lambda: record.write_text(
                    json.dumps(dict(fields, extra=1))
                ),
                "overrides a list": lambda: record.write_text(
                    json.dumps(dict(fields, overrides=[]))
                ),
                "environment a number": lambda: record.write_text(
                    json.dumps(dict(fields, environment=1))
                ),
            }
            for label, damage in cases.items():
                with self.subTest(label):
                    record.unlink()
                    damage()
                    before = sorted(
                        (str(path), path.is_file() and path.read_bytes())
                        for path in common.STATE.rglob("*")
                    )
                    self.use_root(releases["ledger"])
                    for environment_name in (None, "prod1"):
                        with self.assertRaisesRegex(
                            common.DeployError,
                            f"Invalid environment record {record}; no component was installed",
                        ):
                            deploy.install(environment_name)
                    # check-environment too: an invalid record is never "applied".
                    for json_output in (False, True):
                        with self.assertRaisesRegex(
                            common.DeployError,
                            f"Invalid environment record {record}; no component was installed",
                        ):
                            deploy.check_environment("prod1", json_output)
                    with self.assertRaisesRegex(
                        runtime.ToolError,
                        f"Invalid environment record {record}; no component was installed",
                    ):
                        runtime.environment_installs(common.STATE)
                    after = sorted(
                        (str(path), path.is_file() and path.read_bytes())
                        for path in common.STATE.rglob("*")
                    )
                    self.assertEqual(after, before)
                    self.assertTrue((common.STATE / "apis/ledger/value").is_file())
                    if record.is_dir() and not record.is_symlink():
                        record.rmdir()
                        record.touch()
            record.unlink()
            record.write_text(valid)
            # The directory itself: a file, a link and a dangling link.
            directory = record.parent
            moved = self.root / "records"
            directory.rename(moved)
            for label, damage in (
                ("file", lambda: directory.write_text("x")),
                ("link", lambda: directory.symlink_to(moved)),
                ("dangling link", lambda: directory.symlink_to(self.root / "absent")),
            ):
                with self.subTest(label):
                    damage()
                    before = sorted(
                        (str(path), path.is_file() and path.read_bytes())
                        for path in common.STATE.rglob("*")
                    )
                    self.use_root(releases["ledger"])
                    for environment_name in (None, "prod1"):
                        with self.assertRaisesRegex(
                            common.DeployError,
                            f"Invalid environment records {directory}; no component was installed",
                        ):
                            deploy.install(environment_name)
                    with self.assertRaisesRegex(
                        common.DeployError,
                        f"Invalid environment records {directory}; no component was installed",
                    ):
                        deploy.check_environment("prod1", True)
                    with self.assertRaisesRegex(
                        runtime.ToolError,
                        f"Invalid environment records {directory}; no component was installed",
                    ):
                        runtime.environment_installs(common.STATE)
                    after = sorted(
                        (str(path), path.is_file() and path.read_bytes())
                        for path in common.STATE.rglob("*")
                    )
                    self.assertEqual(after, before)
                    self.assertTrue((common.STATE / "apis/ledger/value").is_file())
                    directory.unlink()
            moved.rename(directory)
            # A name the writer never produces, beside the valid records.
            for entry in ("ledger", "Ledger.json", "ledger.yaml"):
                with self.subTest(entry):
                    stray = directory / entry
                    stray.write_text(valid)
                    self.assert_refused_by_both(
                        f"Invalid environment record {stray}; no component was installed"
                    )
                    stray.unlink()
            # A directory that cannot be searched is not a missing one.
            real_lstat = os.lstat

            def denied(path, *args, **kwargs):
                if str(path) == str(directory):
                    raise PermissionError(13, "Permission denied", str(path))
                return real_lstat(path, *args, **kwargs)

            with self.subTest("permission denied"):
                with mock.patch.object(os, "lstat", denied):
                    self.assert_refused_by_both(
                        f"Invalid environment records {directory}; no component was installed"
                    )
            if os.getuid() != 0:  # Real file modes do not stop root.
                with self.subTest("mode 000"):
                    directory.chmod(0)
                    try:
                        self.assert_refused_by_both(
                            f"Invalid environment records {directory}; no component was installed"
                        )
                    finally:
                        directory.chmod(0o700)
            self.assertEqual(
                runtime.environment_installs(common.STATE),
                {"accounts": "prod1", "ledger": "prod1"},
            )
            # The status reads no bootstrap file: the runtime command reads
            # it before init-layout, so a refusal writes nothing.
            with mock.patch.object(layout, "select", side_effect=AssertionError):
                self.assertEqual(
                    [item["name"] for item in status.collect()["components"]],
                    ["accounts", "ledger"],
                )

    def test_effective_dependencies_and_foreign_secrets_are_refused_first(self):
        releases = self.releases_built
        self.place_environment(
            "prod1",
            environment_file(["accounts", "ledger"], registration(0, "ledger")),
        )
        with self.environment():
            for name in ("accounts", "ledger"):
                self.install(releases[name], environment_name="prod1")
            # ledger alone: the installed accounts makes it an API of accounts.
            self.place_environment("solo", environment_file(["ledger"]))
            # Only Identity may name another component's secret, also in an override.
            foreign = {
                "components": ["accounts", "ledger", "reports"],
                "overrides": {
                    "ledger": {
                        "ENVIRONMENT": {
                            "main": {
                                "ApiResources__0__ApiSecrets__0__Value": (
                                    "@@secret:reports-api-secret/value@@"
                                )
                            }
                        }
                    }
                },
            }
            self.place_environment("foreign", yaml.safe_dump(foreign))
            before = sorted(str(path) for path in common.STATE.rglob("*"))
            self.use_root(releases["ledger"])
            for name, pattern in (
                (
                    "solo",
                    (
                        "ledger requires accounts \\(the installed accounts registers "
                        "ledger as an API\\); add it to components:"
                    ),
                ),
                ("foreign", "reports-api-secret is another component's secret"),
            ):
                with self.subTest(name):
                    with self.assertRaisesRegex(common.DeployError, pattern):
                        deploy.check_environment(name)
                    with self.assertRaisesRegex(common.DeployError, pattern):
                        deploy.install(name)
                    self.assertEqual(
                        sorted(str(path) for path in common.STATE.rglob("*")), before
                    )


class ApiRemovalTests(RuntimeFixture):
    """An API leaves the environment file and comes back."""

    def product(self, own_line):
        """accounts registers ledger in its own release, or only through the file."""
        product = copy.deepcopy(PRODUCT)
        if own_line:
            product["accounts"]["env"]["main"].update(registration(0, "ledger"))
        self.write_product(product)
        self.releases_built = self.build_and_unpack()
        shutil.rmtree(self.source)
        return None if own_line else registration(0, "ledger")

    def uninstall_ledger(self):
        self.use_root(self.releases_built["ledger"])
        with self.environment(), contextlib.redirect_stdout(io.StringIO()):
            deploy.uninstall()
        self.assertFalse((common.STATE / "apis/ledger").exists())
        with self.assertRaises(KeyError):
            self.identity_api_value()

    def assert_registered(self):
        installed = catalog.load_installed_metadata(common.STATE)
        self.assertEqual(installed["ledger"]["apis"], "accounts")
        self.assertEqual(
            self.identity_api_value(),
            (common.STATE / "ledger/credentials/api-secret/value").read_bytes(),
        )

    def leave_and_return(self, own_line, reduced_installs, return_installs):
        lines = self.product(own_line)
        every = ["accounts", "ledger", "reports"]
        self.place_environment("prod1", environment_file(every, lines))
        self.assertEqual(self.run_runtime("prod1"), every)
        self.assert_registered()
        self.uninstall_ledger()
        self.place_environment("prod1", environment_file(["accounts", "reports"]))
        self.assertEqual(self.run_runtime("prod1"), reduced_installs)
        self.assertEqual(self.run_runtime("prod1"), [])
        # One command brings it back with its registration.
        self.place_environment("prod1", environment_file(every, lines))
        self.assertEqual(self.run_runtime("prod1", "ledger"), return_installs)
        self.assert_registered()
        self.assertEqual(self.run_runtime("prod1"), [])

    def test_registered_by_the_file(self):
        # The file no longer registers it, so Identity is installed again both ways.
        self.leave_and_return(False, ["accounts"], ["accounts", "ledger"])

    def test_registered_by_identitys_own_release(self):
        """Its line has no value meanwhile; Identity needs no other release."""
        self.leave_and_return(True, [], ["ledger"])

    def test_a_running_api_left_out_of_the_file_stays_registered(self):
        self.product(True)
        every = ["accounts", "ledger", "reports"]
        self.place_environment("prod1", environment_file(every))
        self.assertEqual(self.run_runtime("prod1"), every)
        self.place_environment("prod1", environment_file(["accounts", "reports"]))
        self.assertEqual(self.run_runtime("prod1"), [])
        self.assert_registered()

    def test_a_line_left_in_the_file_is_refused_with_its_remedy(self):
        self.product(False)
        self.place_environment(
            "prod1", environment_file(["accounts"], registration(0, "ledger"))
        )
        self.use_root(self.releases_built["accounts"])
        with self.environment(), self.assertRaisesRegex(
            common.DeployError,
            "no listed component owns ledger-api-secret.*for a component you "
            "removed, delete this line",
        ):
            deploy.check_environment("prod1")

    def stop_at_ledger(self):
        """Its return with the environment stops at its service start."""
        real = deploy.restart_service

        def restart(component):
            if component == "ledger":
                raise common.DeployError("ledger does not start")
            real(component)

        with mock.patch.object(deploy, "restart_service", restart):
            with self.assertRaises(host.ToolError):
                self.run_runtime("prod1", "ledger")

    def test_an_interrupted_return_waits_with_a_newer_identity(self):
        lines = self.product(False)
        every = ["accounts", "ledger", "reports"]
        self.place_environment("prod1", environment_file(every, lines))
        self.run_runtime("prod1")
        self.uninstall_ledger()
        self.place_environment("prod1", environment_file(["accounts", "reports"]))
        self.run_runtime("prod1")
        self.place_environment("prod1", environment_file(every, lines))
        self.stop_at_ledger()
        # A newer Identity would come before ledger, which the unfinished install
        # forbids: refused before its delivered file is taken.
        built = dict(self.releases_built)
        self.write_product(copy.deepcopy(PRODUCT), version="1.1.0")
        newer = self.build_and_unpack()["accounts"]
        self.releases_built = dict(built, accounts=newer)
        with mock.patch.object(runtime, "move_credentials") as move:
            with self.assertRaisesRegex(
                host.ToolError,
                "The install of ledger is unfinished; finish it first with myproduct "
                "without a component name",
            ):
                self.run_runtime("prod1", "ledger")
        move.assert_not_called()
        # What the message says works, with the environment file unchanged.
        # ledger is decided again after Identity; then nothing is left to do.
        installs = self.run_runtime("prod1")
        self.assertEqual(installs[:2], ["ledger", "accounts"])
        self.assertEqual(self.run_runtime("prod1"), [])
        self.assert_registered()

    def test_an_interrupted_return_needs_no_other_command(self):
        """The same command goes on when Identity has nothing left to do."""
        lines = self.product(False)
        every = ["accounts", "ledger", "reports"]
        self.place_environment("prod1", environment_file(every, lines))
        self.run_runtime("prod1")
        self.uninstall_ledger()
        self.place_environment("prod1", environment_file(["accounts", "reports"]))
        self.run_runtime("prod1")
        self.place_environment("prod1", environment_file(every, lines))
        self.stop_at_ledger()
        self.assertEqual(self.run_runtime("prod1", "ledger"), ["ledger"])
        self.assert_registered()


class TargetDependencyTests(ProductFixture):
    """A selected component's dependency must be selected and installed."""

    def setUp(self):
        super().setUp()
        self.write_product(copy.deepcopy(RENAMED))
        self.releases_built = self.build_and_unpack()
        shutil.rmtree(self.source)
        self.provide_credentials(RENAMED, common.STATE)

    def test_a_selected_set_installs_and_uninstall_retry_keeps_its_record(self):
        """gateway and manual only: no Identity, no client, nothing else deployed."""
        releases = self.releases_built
        self.place_environment("small", environment_file(["gateway", "manual"]))
        with self.environment():
            for name in ("gateway", "manual"):
                self.install(releases[name], environment_name="small")
        installed = catalog.load_installed_metadata(common.STATE)
        self.assertEqual(sorted(installed), ["gateway", "manual"])
        self.assertEqual(
            sorted(path.name for path in (common.STATE / "routes").iterdir()),
            ["manual.conf"],
        )
        # An uninstall interrupted after the marker is gone keeps the version.
        with self.environment():
            self.use_root(releases["manual"])
            failing = mock.patch.object(
                deploy.registrations, "clear_pending", side_effect=OSError("stop")
            )
            with failing, contextlib.redirect_stdout(io.StringIO()):
                with self.assertRaises(OSError):
                    deploy.uninstall()
            record = catalog.uninstalled_path(common.STATE, "manual")
            with contextlib.redirect_stdout(io.StringIO()):
                deploy.uninstall()
            self.assertEqual(record.read_text(), "1.0.0\n1\n")
            self.install(releases["manual"], environment_name="small")
            self.assertFalse(record.exists())

    def test_a_release_outside_its_environment_or_without_its_file_is_refused(self):
        releases = self.releases_built
        self.place_environment("small", environment_file(["gateway", "manual"]))
        with self.environment():
            self.use_root(releases["orders"])
            for name, pattern in (
                ("small", "orders is not in components:"),
                ("absent", "missing file .*absent.yaml"),
            ):
                with self.subTest(name):
                    with self.assertRaisesRegex(common.DeployError, pattern):
                        deploy.init_config("orders", environment_name=name)
                    self.assertFalse((common.STATE / "orders/config.yaml").exists())


class DeliveryTests(ProductFixture):
    """dist/delivery/ holds exactly one run's RPMs; one build has one content."""

    def setUp(self):
        super().setUp()
        product = copy.deepcopy(PRODUCT)
        # A component file named like the removed checksum list: ordinary content.
        product["ledger"]["mounts"] = {
            "main": {"/etc/checksums.sha256": "checksums.sha256"}
        }
        product["ledger"]["files"] = {"checksums.sha256": "first\n"}
        self.write_product(product)

    def wrapped(self):
        """The packages the stand-in rpmbuild built since the last reset."""
        return [
            Path(command[-1]).stem
            for command in self.commands()
            if command[0] == "rpmbuild"
        ]

    def test_a_delivery_holds_exactly_its_components(self):
        bundle.build(build=1, git_hash="abc1234")
        self.assertEqual(
            self.delivered(),
            [
                "myproduct-accounts-1.0.0-1-1.0.0-1.noarch.rpm",
                "myproduct-ledger-1.0.0-1-1.0.0-1.noarch.rpm",
                "myproduct-reports-1.0.0-1-1.0.0-1.noarch.rpm",
                "myproduct-tools.rpm",
            ],
        )
        # A customer without ledger: the same RPMs, reused, without ledger.
        self.process.reset_mock()
        bundle.build(["accounts", "reports"], build=1, git_hash="abc1234")
        self.assertEqual(self.wrapped(), [])
        self.assertEqual(
            self.delivered(),
            [
                "myproduct-accounts-1.0.0-1-1.0.0-1.noarch.rpm",
                "myproduct-reports-1.0.0-1-1.0.0-1.noarch.rpm",
                "myproduct-tools.rpm",
            ],
        )
        self.assertTrue(
            (bundle.DIST / "rpm/myproduct-ledger-1.0.0-1-1.0.0-1.noarch.rpm").is_file()
        )
        # A dependency's new version: dist/rpm/ keeps the earlier dependent
        # RPM for an external build system to deliver.
        write_version(self.source / "components/accounts", "1.1.0")
        bundle.build(["accounts"], build=1, git_hash="abc1234")
        self.assertEqual(
            self.delivered(),
            [
                "myproduct-accounts-1.1.0-1-1.1.0-1.noarch.rpm",
                "myproduct-tools.rpm",
            ],
        )
        self.assertTrue(
            (bundle.DIST / "rpm/myproduct-reports-1.0.0-1-1.0.0-1.noarch.rpm").is_file()
        )

    def test_other_content_under_one_build_is_refused(self):
        bundle.build(build=1, git_hash="abc1234")
        for label, change, refused in (
            (
                "declarations",
                lambda: (
                    self.source / "components/reports/config.defaults.yaml"
                ).write_text(
                    (self.source / "components/reports/config.defaults.yaml")
                    .read_text()
                    .replace("Authentication__ApiSecret", "Auth__Secret")
                ),
                "reports",
            ),
            (
                "same tag, other image",
                lambda: self.image_ids.update({"localhost/ledger:1": "rebuilt"}),
                "ledger",
            ),
        ):
            with self.subTest(label):
                change()
                with self.assertRaisesRegex(
                    rpms.RpmError,
                    f"myproduct-{refused}-1.0.0-1-1.0.0-1.noarch.rpm already exists "
                    f"with other content; one build has one content, so give "
                    f"{refused} a new build number",
                ):
                    bundle.build([refused], build=1, git_hash="abc1234")
                self.assertFalse((bundle.DIST / "delivery").exists())

    def test_the_releases_own_runtime_files_are_its_content(self):
        """deploy.sh's code, scripts and Quadlet policy ship in every release."""
        bundle.build(build=1, git_hash="abc1234")
        for relative, old, new in (
            ("components/ledger/files/checksums.sha256", "first", "second"),
            ("quadlet/template.kube", "Restart=on-failure", "Restart=no"),
            ("deployment/output.py", '"""', '"""Changed. '),
            ("scripts/prepare-host.sh", "\n", "\n# changed\n"),
        ):
            with self.subTest(relative):
                original = (self.source / relative).read_text()
                self.replace_text(relative, old, new, count=1)
                with self.assertRaisesRegex(
                    rpms.RpmError,
                    "myproduct-ledger-1.0.0-1-1.0.0-1.noarch.rpm already exists "
                    "with other content",
                ):
                    bundle.build(["ledger"], build=1, git_hash="abc1234")
                (self.source / relative).write_text(original)
                # The same content again: reused.
                self.process.reset_mock()
                bundle.build(["ledger"], build=1, git_hash="abc1234")
                self.assertEqual(self.wrapped(), [])

    def replace_text(self, relative, old, new, count=-1):
        path = self.source / relative
        text = path.read_text()
        self.assertIn(old, text)
        path.write_text(text.replace(old, new, count))

    def test_tools_changed_without_a_new_version_are_refused(self):
        bundle.build(build=1, git_hash="abc1234")
        runtime_file = self.source / "tools/runtime.py"
        runtime_file.write_text(runtime_file.read_text() + "\n# changed\n")
        for build in (
            lambda: bundle.build(["accounts"], build=1, git_hash="abc1234"),
            bundle.build_tools,
        ):
            with self.assertRaisesRegex(
                rpms.RpmError,
                "tools-.* already exists with other content.*new tools/VERSION",
            ):
                build()
            self.assertFalse((bundle.DIST / "delivery").exists())

    def test_a_failed_copy_leaves_no_delivery(self):
        built = bundle.build(build=1, git_hash="abc1234")
        copies = []

        def copy(source, target):
            copies.append(target)
            if len(copies) == 2:
                raise OSError("disk full")
            return shutil.copyfile(source, target)

        rpms.clear_delivery(bundle.DIST)  # As at the start of a run.
        with mock.patch.object(rpms.shutil, "copy2", copy), self.assertRaises(OSError):
            rpms.write_delivery([(rpm, rpm.name) for rpm in built], bundle.DIST)
        self.assertFalse((bundle.DIST / "delivery").exists())
        self.assertEqual(sorted(bundle.DIST.glob(".delivery-*")), [])
