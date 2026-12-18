"""Renamed-product acceptance: generator, dev rendering and scenario wiring, without a lab."""

import contextlib
import filecmp
import gzip
import io
import json
import os
import re
import shlex
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import renamed_product
import yaml
from test_acceptance import runner, shell_code

from deployment import catalog, common, environment

ROOT = Path(__file__).resolve().parent.parent


def rpm_name(product, component, version, build=1):
    """A release RPM file name as dist/delivery/ lists it (backlog 95.3)."""
    rpm_version = version.replace("-", "~")
    return f"{product}-{component}-{version}-{build}-{rpm_version}-{build}.noarch.rpm"


REMOTE = Path(__file__).with_name("remote.sh").read_text()
# The generated product's dependency order; the harness reads it from the build
# listing (delivered_releases), never from a directory listing.
RENAMED_ORDER = ("gateway", "login-service", "orders", "inventory", "manual")
OLD_PREFIX = re.compile(r"^(platform|identity|app1|app2|help)(-|$)")


def resource_names(value, found):
    """Collect metadata names and every Secret/PVC/ConfigMap reference."""
    if isinstance(value, dict):
        for key, item in value.items():
            if key == "metadata" and isinstance(item, dict):
                found.add(item.get("name"))
            elif key in ("claimName", "secretName"):
                found.add(item)
            elif key in (
                "configMap",
                "configMapRef",
                "secretRef",
                "secretKeyRef",
            ) and isinstance(item, dict):
                found.add(item.get("name"))
            resource_names(item, found)
    elif isinstance(value, list):
        for item in value:
            resource_names(item, found)
    return found


def images(directory, components="*"):
    return sorted(
        set(
            re.findall(
                r"image: (\S+)",
                "".join(
                    path.read_text()
                    for component in components
                    for path in sorted(
                        directory.glob("components/" + component + "/manifests/*.yaml")
                    )
                ),
            )
        )
    )


class EscapedSecretTests(unittest.TestCase):
    """Escaped @@@@secret:...@@@@ is text: never renamed, never dropped (backlog 87)."""

    def test_only_real_secret_references_are_renamed_or_dropped(self):
        for values, expected in (
            # The review's two cases: literal text stays as written.
            (
                {"Literal": "@@@@secret:app3-token/value@@@@"},
                {"Literal": "@@@@secret:app3-token/value@@@@"},
            ),
            (
                {"Literal": "@@@@secret:app1-token/value@@@@"},
                {"Literal": "@@@@secret:app1-token/value@@@@"},
            ),
            # Real references still behave as before.
            (
                {"Real": "@@secret:app1-token/value@@"},
                {"Real": "@@secret:orders-token/value@@"},
            ),
            ({"Api": "@@secret:app3-api-secret/value@@"}, {}),
            (
                {"Both": "@@@@secret:app1-x/k@@@@ @@secret:app1-x/k@@"},
                {"Both": "@@@@secret:app1-x/k@@@@ @@secret:orders-x/k@@"},
            ),
        ):
            with self.subTest(values):
                self.assertEqual(renamed_product.rename_env(values), expected)
        self.assertEqual(
            renamed_product.rename_secrets(
                "a=@@@@secret:app1-x/k@@@@\nb=@@secret:app1-x/k@@\n"
            ),
            "a=@@@@secret:app1-x/k@@@@\nb=@@secret:orders-x/k@@\n",
        )


class GeneratorTests(unittest.TestCase):
    """The renamed product differs from the demo only in declarations."""

    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.target = Path(directory.name) / "renamed"
        with contextlib.redirect_stdout(io.StringIO()):
            renamed_product.generate(ROOT, self.target)

    def test_dev_example_keeps_only_renamed_overrides(self):
        """Backlog 85: the demo's app3 registration and build environments stay out."""
        self.assertEqual(
            sorted(path.name for path in (self.target / "config").iterdir()),
            ["dev.yaml.example", "images.yaml"],
        )
        example = yaml.safe_load((self.target / "config/dev.yaml.example").read_text())
        self.assertNotIn("app3", yaml.safe_dump(example))
        self.assertEqual(set(example.get("overrides") or {}) - {"login-service"}, set())
        # The catalog accepts the copied example as dev config.
        dev = self.target / "config/dev.yaml"
        dev.write_bytes((self.target / "config/dev.yaml.example").read_bytes())
        overrides = environment.read_dev_overrides(dev)
        catalog.load_catalog(self.target, overrides)

    def test_catalog_and_components_use_only_new_ids(self):
        descriptors = catalog.source_descriptors(self.target)
        self.assertEqual(
            list(descriptors),
            ["gateway", "login-service", "orders", "inventory", "manual"],
        )
        self.assertEqual(tuple(descriptors), RENAMED_ORDER)
        for old, new in renamed_product.NAMES.items():
            # Backlog 99: component.yaml (version and images) as written.
            self.assertEqual(
                (self.target / "components" / new / "component.yaml").read_bytes(),
                (ROOT / "components" / old / "component.yaml").read_bytes(),
            )
            self.assertFalse((self.target / "components" / new / "VERSION").exists())
        self.assertEqual(descriptors["orders"]["clients"], "login-service")
        self.assertEqual(
            descriptors["gateway"]["accepts"], {"routes": "gateway-routes"}
        )
        self.assertEqual(
            sorted(path.name for path in (self.target / "components").iterdir()),
            ["gateway", "inventory", "login-service", "manual", "orders"],
        )
        names = set()
        for path in self.target.glob("components/*/manifests/*.yaml"):
            for document in yaml.safe_load_all(path.read_text()):
                resource_names(document, names)
        self.assertTrue(names)
        self.assertFalse([name for name in names if OLD_PREFIX.match(str(name))])

    def test_mounts_file_names_the_renamed_secret(self):
        defaults = yaml.safe_load(
            (self.target / "components/orders/config.defaults.yaml").read_text()
        )
        self.assertIn("orders-report-password", defaults["SECRET_FILES"])
        source = defaults["MOUNTS"]["seed-database"]["/seed-secret/020-report-role.sql"]
        text = (self.target / "components/orders/files" / source).read_text()
        self.assertIn("@@secret:orders-report-password/password@@", text)
        self.assertNotIn("app1", text)

    def test_declared_images_are_copied_and_resolve_the_same(self):
        """Backlog 97.2: component.yaml is copied, and each component's images resolve as before."""
        self.assertEqual(
            (self.target / "components/login-service/component.yaml").read_bytes(),
            (ROOT / "components/identity/component.yaml").read_bytes(),
        )
        script = (
            "import sys, bundle\n"
            "for name in sys.argv[1:]:\n"
            "    print(name, *bundle.manifest_images(versions={name: '9.8.7'}))\n"
        )

        def resolved(root, names):
            result = subprocess.run(
                [sys.executable, "-B", "-c", script, *names],
                cwd=str(root),
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(result.returncode, 0, result.stderr)
            return [line.split()[1:] for line in result.stdout.splitlines()]

        self.assertEqual(
            resolved(self.target, renamed_product.NAMES.values()),
            resolved(ROOT, renamed_product.NAMES),
        )

    def test_images_and_generic_files_are_unchanged(self):
        self.assertEqual(images(self.target), images(ROOT, renamed_product.NAMES))
        for name in ("deployment", "dev", "scripts", "quadlet", "apps"):
            comparison = filecmp.dircmp(
                str(ROOT / name), str(self.target / name), ignore=["__pycache__"]
            )
            self.assertFalse(comparison.diff_files, name)
            self.assertFalse(comparison.left_only, name)
        for name in ("bundle.py", "deploy.sh", "build-bundle.sh"):
            self.assertEqual(
                (ROOT / name).read_bytes(), (self.target / name).read_bytes()
            )

    def test_application_identity_and_paths_are_runtime_settings(self):
        client = yaml.safe_load(
            (self.target / "components/orders/client.yaml").read_text()
        )
        self.assertEqual(client["id"], "orders-web")
        self.assertEqual(client["base_path"], "/orders")
        self.assertEqual(client["scopes"], ["openid", "profile", "orders-web"])
        stock = yaml.safe_load(
            (self.target / "components/inventory/client.yaml").read_text()
        )
        self.assertEqual((stock["id"], stock["base_path"]), ("inventory", "/stock"))
        manifest = self.target / "components/orders/manifests/60-todo.yaml"
        pod = next(yaml.safe_load_all(manifest.read_text()))
        # The app reads them from client.yaml through ENVIRONMENT.
        backend = yaml.safe_load(
            (self.target / "components/orders/config.defaults.yaml").read_text()
        )["ENVIRONMENT"]["backend"]
        self.assertEqual(
            (backend["APP_ID"], backend["BASE_PATH"]),
            ("@@CLIENT_ID@@", "@@CLIENT_BASE_PATH@@"),
        )
        self.assertEqual(pod["spec"]["initContainers"][0]["name"], "prepare-database")
        route = (self.target / "components/inventory/route.conf").read_text()
        self.assertIn("location /stock/api/", route)
        self.assertIn("set $inventory_backend inventory-todo:8000;", route)
        self.assertNotIn("app2", route)
        self.assertIn(
            "set $login_service_upstream login-service-server:8080;",
            (self.target / "components/login-service/route.conf").read_text(),
        )
        defaults = yaml.safe_load(
            (self.target / "components/orders/config.defaults.yaml").read_text()
        )
        self.assertEqual(defaults["DB_HOST"], "orders-postgres")
        self.assertIn("orders-database-password", defaults["SECRET_FILES"])
        self.assertEqual(
            defaults["VOLUME_FILES"]["orders-seed"],
            [{"component_file": "sql/010-reference.sql"}],
        )
        self.assertEqual(
            (
                self.target / "components/orders/files/sql/010-reference.sql"
            ).read_bytes(),
            (ROOT / "components/app1/files/sql/010-reference.sql").read_bytes(),
        )

    @unittest.skipUnless(shutil.which("git"), "Git is required")
    def test_untracked_local_files_are_never_copied(self):
        """Local dev config and credentials stay out of the generated tree."""
        source = self.target.parent / "source"
        (source / "config").mkdir(parents=True)
        (source / "config/settings.yaml").write_text("{}\n")
        subprocess.run(["git", "init", "-q", str(source)], check=True)
        subprocess.run(["git", "-C", str(source), "add", "-A"], check=True)
        (source / "config/dev.yaml").write_text("SECRET_FILES: {platform-x: []}\n")
        (source / "credentials").mkdir()
        (source / "credentials/key").write_text("private")
        target = self.target.parent / "copy"
        renamed_product.copy_tracked_files(source, target)
        self.assertEqual(
            sorted(str(path.relative_to(target)) for path in target.rglob("*")),
            ["config", "config/settings.yaml"],
        )

    def test_platform_group_inventory_survives_renamed_generation(self):
        def inventory(directory):
            result = subprocess.run(
                [
                    sys.executable,
                    "-B",
                    str(directory / "tests/run.py"),
                    "platform",
                    "--list",
                ],
                cwd=str(directory),
                capture_output=True,
                text=True,
                check=True,
            )
            return result.stdout.splitlines()

        expected = inventory(ROOT)
        self.assertTrue(expected)
        self.assertEqual(expected, inventory(self.target))

    def test_inventory_drop_action_removes_derived_route_and_client(self):
        """The lab action edits the generated tree; only the build is stubbed."""
        build = self.target / "build-bundle.sh"
        build.write_text(
            "#!/usr/bin/env bash\nset -euo pipefail\n"
            # The source checkout's hash: the generated tree is no checkout.
            'test "$*" = "inventory --build 1 --git-hash abc1234"\n'
            "mkdir -p dist/delivery && cd dist/delivery\n"
            "version=$(sed -n \"s/^version: '\\\\(.*\\\\)'$/\\\\1/p\" "
            "../../components/$1/component.yaml)\n"
            'touch "shop-$1-$version-1-$version-1.noarch.rpm"\n'
            'touch "shop-tools-$(cat ../../tools/VERSION)-1.noarch.rpm"\n'
        )
        stubs = self.target.parent / "stubs"
        stubs.mkdir()
        (stubs / "git").write_text("#!/bin/sh\nprintf 'abc1234\\n'\n")
        (stubs / "git").chmod(0o755)
        before = catalog.source_descriptors(self.target)["inventory"]
        self.assertEqual(
            (before["routes"], before["clients"]), ("gateway", "login-service")
        )
        result = subprocess.run(
            [
                "bash",
                "-c",
                "set -euo pipefail\n"
                + shell_code(REMOTE, function="delivered_releases")
                + shell_code(REMOTE, function="component_version")
                + shell_code(REMOTE, action="renamed-inventory-drop"),
            ],
            env=dict(
                os.environ,
                PATH=str(stubs) + os.pathsep + os.environ["PATH"],
                renamed=str(self.target),
                src="unused",
                product_name="shop",
            ),
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        after = catalog.source_descriptors(self.target)
        major, minor, patch = before["version"].split(".")
        version = ".".join((major, minor, str(int(patch) + 1)))
        self.assertEqual(
            result.stdout,
            "shop-inventory-" + version + "-1-" + version + "-1.noarch.rpm\n",
        )
        self.assertEqual(after["inventory"]["version"], version)
        self.assertEqual(
            (after["inventory"]["routes"], after["inventory"]["clients"]), (None, None)
        )
        self.assertNotIn("login-service", after["inventory"]["requires"])
        self.assertEqual(after["orders"]["clients"], "login-service")
        environment = yaml.safe_load(
            (self.target / "components/inventory/config.defaults.yaml").read_text()
        )["ENVIRONMENT"]["backend"]
        self.assertEqual(
            (environment["APP_ID"], environment["BASE_PATH"]), ("inventory", "/stock")
        )
        # The real validation accepts inventory's ENVIRONMENT; dev credentials
        # are not prepared here, so only that finding is checked.
        validate = subprocess.run(
            ["bash", "./deploy.sh", "validate"],
            cwd=str(self.target),
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertIn("[OK] inventory:", validate.stdout)
        self.assertNotIn("comes from client.yaml", validate.stdout + validate.stderr)

    def test_manual_removal_action_leaves_a_valid_product(self):
        """The lab action on the generated tree; Podman, curl, dev.sh and smoke stubbed.

        The real bundle.py builds the remaining releases, so a removal that
        leaves a reference to manual (catalog, route, ENVIRONMENT) fails here;
        rpmbuild stands in (stand_in_rpmbuild: the RPM is a tar of its tree).
        """
        helpers = (
            "import sys\nfrom pathlib import Path\n"
            f"sys.path[:0] = [{str(ROOT)!r}, {str(ROOT / 'tests')!r}]\n"
            "from helpers.product_fixture import stand_in_rpmbuild, write_image_archive\n"
        )
        root = self.target.parent
        stubs = root / "bin"
        stubs.mkdir()
        pods = (
            "gateway-proxy\ninventory-postgres\ninventory-todo\nlogin-service-postgres\n"
            "login-service-server\norders-postgres\norders-todo\n"
        )
        for name, text in (
            (
                "podman",
                (
                    'case "$1 $2" in\n'
                    f"  'pod ps') printf '{pods}';;\n"
                    '  save*) shift 3; "$(dirname "$0")/save" "$@";;\n'
                    "esac\n"
                ),
            ),
            (
                "save",
                "exec python3 - \"$@\" <<'SAVE'\n"
                + helpers
                + "write_image_archive(Path(sys.argv[1]), {i: i for i in sys.argv[2:]})\n"
                "SAVE\n",
            ),
            (
                "rpmbuild",
                "exec python3 - \"$@\" <<'RPMBUILD'\n"
                + helpers
                + "stand_in_rpmbuild(sys.argv)\nRPMBUILD\n",
            ),
            ("curl", "printf 404\n"),
            ("git", "printf 'abc1234\\n'\n"),
        ):
            (stubs / name).write_text("#!/usr/bin/env bash\n" + text)
            (stubs / name).chmod(0o755)
        (self.target / "dev/dev.sh").write_text("#!/bin/sh\nexit 0\n")
        smoke = root / "src/.venv-smoke/bin/python"
        smoke.parent.mkdir(parents=True)
        smoke.write_text("#!/bin/sh\nexit 0\n")
        smoke.chmod(0o755)
        # The earlier manual RPM, which the action keeps.
        (self.target / "dist/rpm").mkdir(parents=True)
        (self.target / "dist/rpm/shop-manual-1.0.0-1-1.0.0-1.noarch.rpm").touch()
        result = subprocess.run(
            [
                "bash",
                "-c",
                "set -euo pipefail\n"
                + shell_code(REMOTE, function="delivered_releases")
                + shell_code(REMOTE, action="renamed-remove-manual"),
            ],
            env=dict(
                os.environ,
                PATH=str(stubs) + os.pathsep + os.environ["PATH"],
                renamed=str(self.target),
                src=str(root / "src"),
                product_name="shop",
            ),
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn("PASS: manual removed", result.stdout)
        descriptors = catalog.source_descriptors(self.target)
        self.assertNotIn("manual", descriptors)
        self.assertFalse((self.target / "components/manual").exists())
        delivered = sorted(p.name for p in (self.target / "dist/delivery").iterdir())
        self.assertEqual(len(delivered), 5)
        self.assertTrue(delivered[-1].startswith("shop-tools-"), delivered)

    def test_delivered_releases_follow_dependency_order(self):
        """The harness installs in this order: login-service before inventory.

        The directory lists alphabetically (inventory first); lab run
        renamed-fcd1680-r2 installed inventory before login-service and failed.
        """
        delivery = self.target / "dist/delivery"
        delivery.mkdir(parents=True)
        for name in sorted(RENAMED_ORDER):
            (delivery / rpm_name("shop", name, "1.0.0")).touch()
        tools = delivery / "shop-tools-1.0.0-1.noarch.rpm"
        tools.touch()

        def listing():
            return subprocess.run(
                [
                    "bash",
                    "-c",
                    "set -euo pipefail\n"
                    + shell_code(REMOTE, function="delivered_releases")
                    + "delivered_releases dist/delivery\n",
                ],
                cwd=str(self.target),
                env=dict(os.environ, product_name="shop"),
                capture_output=True,
                text=True,
                check=False,
            )

        result = listing()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(
            result.stdout.splitlines(),
            [rpm_name("shop", name, "1.0.0") for name in RENAMED_ORDER],
        )
        # A release of no catalog component, or no tools RPM, is an error.
        stray = delivery / rpm_name("shop", "other", "1.0.0")
        stray.touch()
        result = listing()
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("is not a component of bundles.yaml", result.stderr)
        stray.unlink()
        tools.unlink()
        result = listing()
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("no single tools RPM", result.stderr)

    def test_existing_target_is_never_overwritten(self):
        with self.assertRaisesRegex(SystemExit, "already exists"):
            renamed_product.generate(ROOT, self.target)

    @unittest.skipUnless(shutil.which("openssl"), "OpenSSL is required")
    def test_generated_tree_prepares_with_moved_demo_credentials(self):
        """Run the real prepare in the generated tree with Podman reporting no volumes or pods."""
        work = self.target.parent
        shim = work / "bin"
        shim.mkdir()
        # No volumes, and no pods for dev prepare's listing (backlog 100).
        (shim / "podman").write_text(
            '#!/bin/sh\n[ "$1 $2" = "pod ps" ] && echo "[]" && exit 0\nexit 1\n'
        )
        (shim / "podman").chmod(0o755)
        env = dict(os.environ, PATH=str(shim) + os.pathsep + os.environ["PATH"])
        dev = self.target / "build/dev"

        def run(*args):
            result = subprocess.run(
                list(args),
                cwd=str(self.target),
                env=env,
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

        tool = str(self.target / "acceptance/renamed_product.py")
        run(sys.executable, "-B", tool, "credentials", str(dev), "myproduct-proxy")
        key = dev / "orders/credentials/todo/todo-client.key"
        before = key.read_bytes()
        run(
            sys.executable,
            "-B",
            tool,
            "credentials",
            str(dev),
            "myproduct-proxy",
            "orders",
        )
        self.assertEqual(key.read_bytes(), before)
        for name in ("platform", "identity", "app1", "app2", "help"):
            self.assertFalse((dev / name).exists(), name)
        run("./deploy.sh", "prepare")
        documents = list(
            yaml.safe_load_all((self.target / "build/install.yaml").read_text())
        )
        pods = sorted(
            doc["metadata"]["name"] for doc in documents if doc["kind"] == "Pod"
        )
        self.assertEqual(
            pods,
            [
                "gateway-proxy",
                "inventory-postgres",
                "inventory-todo",
                "login-service-postgres",
                "login-service-server",
                "manual-web",
                "orders-postgres",
                "orders-todo",
            ],
        )
        registration = json.loads((dev / "clients/orders/client.json").read_text())
        self.assertEqual(registration["Id"], "orders-web")
        self.assertEqual(
            sorted(path.name for path in (dev / "routes").iterdir()),
            ["inventory.conf", "login-service.conf", "manual.conf", "orders.conf"],
        )
        # Only gateway's defaults hold the public settings; dev gives every
        # other component gateway's values.
        sources = self.target / "components"
        gateway = yaml.safe_load((dev / "gateway/config.yaml").read_text())
        for name in ("login-service", "orders", "inventory", "manual"):
            defaults = sources / name / "config.defaults.yaml"
            if defaults.exists():
                self.assertNotIn("PUBLIC_ORIGIN", yaml.safe_load(defaults.read_text()))
            config = yaml.safe_load((dev / name / "config.yaml").read_text())
            self.assertEqual(config["PUBLIC_ORIGIN"], gateway["PUBLIC_ORIGIN"], name)


class RemoteActionTests(unittest.TestCase):
    def test_target_credential_mapping_matches_the_generator(self):
        code = shell_code(REMOTE, function="demo_credentials")
        mapping = dict(
            re.findall(r"^\s*([a-z0-9-]+)\) demo=([a-z0-9]+);;", code, re.MULTILINE)
        )
        self.assertEqual(
            mapping, {new: old for old, new in renamed_product.NAMES.items()}
        )

    def test_demo_credentials_run_the_script_from_stdin(self):
        """Product bundles lack the demo script; the target runs the copied one on stdin."""
        code = shell_code(REMOTE, function="demo_credentials")
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            state, base = root / "state", root / "base"
            state.mkdir(mode=0o700)
            base.mkdir()
            shutil.copy2(ROOT / "dev/generate-certificates.sh", base)
            script = (
                "set -euo pipefail\n"
                f"state={shlex.quote(str(state))}\nbase={shlex.quote(str(base))}\n"
                "prod_host=proxy.test\n"
                'as_product() { (cd "$state" && "$@"); }\n'
                'sudo() { shift; "$@"; }\n'
                + code
                + "demo_credentials identity\ndemo_credentials gateway\n"
            )
            result = subprocess.run(
                ["bash", "-c", script],
                stdin=subprocess.DEVNULL,
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            self.assertTrue((state / "PKI/private/ca.crt").is_file())
            self.assertTrue(
                (state / "identity/credentials/identity/identity.crt").is_file()
            )
            # gateway reuses the platform recipe, then the result is moved.
            self.assertTrue((state / "gateway/credentials/web/web.crt").is_file())
            self.assertFalse((state / "platform").exists())

    def test_bundle_argument_accepts_any_component_id_only(self):
        self.assertIn(
            "[[ $bundle =~ ^[a-z0-9]([a-z0-9-]*[a-z0-9])?$ ]] || exit 2", REMOTE
        )
        for action in (
            "renamed-generate",
            "renamed-dev-up",
            "renamed-dev-e2e",
            "renamed-dev-down",
            "renamed-bundle",
            "renamed-init-check",
            "renamed-remove-manual",
            "renamed-uninstall",
        ):
            shell_code(REMOTE, action=action)
        generate = shell_code(REMOTE, action="renamed-generate")
        self.assertIn('diff -r -x __pycache__ "$src/$path" "$renamed/$path"', generate)
        uninstall = shell_code(REMOTE, action="renamed-uninstall")
        self.assertIn('test "$http" = 404', uninstall)
        self.assertIn('sudo -n test -d "$state/clients/orders"', uninstall)


class ScenarioTests(unittest.TestCase):
    def setUp(self):
        self.stack = contextlib.ExitStack()
        self.addCleanup(self.stack.close)
        root = Path(self.stack.enter_context(tempfile.TemporaryDirectory()))
        self.stack.enter_context(mock.patch.object(runner, "RUNS", root))
        self.stack.enter_context(contextlib.redirect_stdout(io.StringIO()))
        self.harness = runner.Run("renamed", "not-used")
        self.harness.renamed_product = True
        self.harness.meta.update(
            version="0.4.9",
            platform_version="0.4.7",
            bundles_built={"identity": "0.4.7"},
        )
        for name in ("readiness", "reset", "source", "credentials"):
            setattr(self.harness, name, mock.Mock())
        self.calls = []

        def guest(role, action, *args, **kwargs):
            self.calls.append((role, action, kwargs.get("bundle")))
            if action == "renamed-bundle-list":
                return "".join(
                    rpm_name("shop", name, "0.4.9") + "\n" for name in RENAMED_ORDER
                )
            if action == "renamed-inventory-drop":
                return rpm_name("shop", "inventory", "0.4.10") + "\n"
            return ""

        self.harness.guest = mock.Mock(side_effect=guest)
        self.harness.transfer = mock.Mock()

    def steps(self):
        return [
            json.loads(line)["step"]
            for line in (self.harness.folder / "record.jsonl").read_text().splitlines()
        ]

    def test_renamed_flow_runs_dev_bundle_offline_install_and_scoped_uninstall(self):
        self.harness.execute()
        self.assertTrue(self.harness.finished)
        installs = [bundle for _, action, bundle in self.calls if action == "install"]
        self.assertEqual(installs, list(RENAMED_ORDER) + ["orders", "inventory"])
        self.assertEqual(
            [call.kwargs for call in self.harness.transfer.call_args_list],
            [{"bundle": name, "tree": "renamed"} for name in RENAMED_ORDER]
            + [{"version": "0.4.10", "bundle": "inventory", "tree": "renamed"}],
        )
        self.harness.credentials.assert_called_once_with("login-service")
        actions = [action for _, action, _ in self.calls]
        for earlier, later in (
            ("renamed-generate", "renamed-dev-up"),
            ("renamed-dev-down", "renamed-bundle"),
            ("renamed-markers-create", "restart"),
            ("restart", "renamed-markers-check"),
            ("renamed-inventory-drop", "renamed-registrations-removed"),
            ("renamed-registrations-removed", "renamed-uninstall"),
        ):
            self.assertLess(actions.index(earlier), actions.index(later))
        self.assertIn(("PROD", "renamed-uninstall", "inventory"), self.calls)
        # manual leaves the source product after bundling; prod uninstalls it last.
        self.assertLess(
            actions.index("renamed-bundle"), actions.index("renamed-remove-manual")
        )
        self.assertLess(
            actions.index("renamed-remove-manual"), actions.index("install")
        )
        self.assertEqual(self.calls[-3], ("PROD", "renamed-uninstall", "manual"))
        # Backlog 64: the login home still holds only the bootstrap file.
        self.assertEqual(self.calls[-1], ("PROD", "home-unchanged", None))
        # No demo-specific production checks run in this scenario.
        for demo in ("check", "prod-e2e", "uninstall", "dev-up", "bundle"):
            self.assertNotIn(demo, actions)
        self.assertIn("10-survivor", self.steps())
        self.assertIn("10-survivor-after-removal", self.steps())
        self.assertEqual(self.harness.meta["inventory_without_registrations"], "0.4.10")

    def test_inventory_without_registrations_must_be_newer(self):
        def guest(role, action, *args, **kwargs):
            self.calls.append((role, action, kwargs.get("bundle")))
            if action in ("renamed-bundle-list", "renamed-inventory-drop"):
                return rpm_name("shop", "inventory", "0.4.9") + "\n"
            return ""

        self.harness.guest = mock.Mock(side_effect=guest)
        with self.assertRaisesRegex(
            RuntimeError, "STOP at 10-inventory-drop-registrations"
        ):
            self.harness.execute()
        self.assertFalse(self.harness.report())

    def test_failure_stops_the_renamed_flow_and_is_not_clean(self):
        def guest(role, action, *args, **kwargs):
            self.calls.append((role, action, kwargs.get("bundle")))
            if action == "renamed-dev-e2e":
                raise RuntimeError("smoke failed")

        self.harness.guest = mock.Mock(side_effect=guest)
        with self.assertRaisesRegex(RuntimeError, "STOP at 03-renamed-dev-e2e"):
            self.harness.execute()
        self.assertEqual(self.calls[-1][1], "renamed-dev-e2e")
        self.harness.transfer.assert_not_called()
        self.assertFalse(self.harness.report())

    def test_bundle_versions_come_from_the_build_listing_in_order(self):
        listing = (
            "myproduct-gateway-0.4.9-1-0.4.9-1.noarch.rpm\n"
            "myproduct-login-service-0.4.8-1-0.4.8-1.noarch.rpm\n"
            "myproduct-orders-1.2.3-rc.2-1-1.2.3~rc.2-1.noarch.rpm\n"
        )
        self.assertEqual(
            list(runner.bundle_versions(listing).items()),
            [
                ("gateway", "0.4.9"),
                ("login-service", "0.4.8"),
                ("orders", "1.2.3-rc.2"),
            ],
        )
        with self.assertRaisesRegex(RuntimeError, "No release RPMs listed"):
            runner.bundle_versions("\n")
        # The renamed product's RPMs carry its own product name.
        orders = rpm_name("shop", "orders", "1.2.3")
        self.assertEqual(
            runner.bundle_versions(orders + "\n", "shop"), {"orders": "1.2.3"}
        )
        # Backlog 88: a line of another form is an error, never skipped.
        for other in (
            rpm_name("myproduct", "orders", "1.2.3"),  # another product
            "shop-orders-1.2.3-1.2.3.noarch.rpm",  # no build
            rpm_name("shop", "orders", "1.2.3", build=2),  # another build
            rpm_name("shop", "orders", "1.2"),  # no supported version
            "shop-orders-1.2.3-1-1.2.4-1.noarch.rpm",  # another RPM version
            "shop-orders-1.2.3-rc.2-1-1.2.3-rc.2-1.noarch.rpm",  # no ~
            "shop-tools-1.0.0-1.noarch.rpm",  # delivered_releases omits it
            "truncated-entry",  # not an RPM name
            "build failed",
        ):
            with (
                self.subTest(other=other),
                self.assertRaisesRegex(RuntimeError, "Unexpected line"),
            ):
                runner.bundle_versions(orders + "\n" + other + "\n", "shop")
        # The product's grammar: an ID with inner hyphens, canonical numbers.
        self.assertEqual(
            runner.bundle_versions(rpm_name("myproduct", "my--app", "1.2.3") + "\n"),
            {"my--app": "1.2.3"},
        )
        with self.assertRaisesRegex(RuntimeError, "Unexpected line"):
            runner.bundle_versions(rpm_name("myproduct", "app", "01.2.3") + "\n")
        for value in ("my--app", "a", "app-1", "-app", "app-", "App"):
            with self.subTest(component=value):
                self.assertEqual(
                    bool(re.fullmatch(runner.COMPONENT_ID, value)),
                    bool(common.ID.fullmatch(value)),
                )
        for value in ("1.2.3", "0.4.15", "1.2.1-rc.2", "1.2.1-rc.02", "01.2.3", "1.2"):
            with self.subTest(version=value):
                self.assertEqual(
                    bool(re.fullmatch(runner.COMPONENT_VERSION, value)),
                    bool(common.VERSION.fullmatch(value)),
                )
        with self.assertRaisesRegex(RuntimeError, "listed twice"):
            runner.bundle_versions(
                listing + rpm_name("myproduct", "orders", "1.2.4") + "\n"
            )

    def test_renamed_scenario_runs_under_the_generated_product_name(self):
        """The harness and the generator name the same product and service user."""
        self.assertEqual(runner.RENAMED_PRODUCT, renamed_product.PRODUCT)
        self.assertEqual(
            renamed_product.rename_catalog(
                {
                    "gateway": "platform",
                    "identity": "identity",
                    "components": {"app1": {}},
                }
            )["product"],
            runner.RENAMED_PRODUCT,
        )
        harness = runner.Run("product-name", "not-used")
        self.assertEqual(harness.product, "myproduct")
        harness.renamed_product = True
        self.assertEqual(harness.product, "shop")

    def test_transfer_reads_the_renamed_tree_and_version_keys(self):
        harness = runner.Run("transfer", "not-used")
        harness.renamed_product = True
        harness.meta.update(platform_version="0.4.7", version="0.4.9")
        harness.command = mock.Mock()
        harness.ssh = mock.Mock()
        harness.host = lambda role: role.lower()
        harness.guest = mock.Mock()
        rpm = "shop-gateway-0.4.7-1-0.4.7-1.noarch.rpm"
        # release-rpm's directory: this RPM and the tree's tools RPM (backlog 85).
        harness.ssh = mock.Mock(return_value=rpm + "\nshop-tools-0.3.2-1.noarch.rpm\n")
        (harness.folder / rpm).write_bytes(b"rpm")
        harness.meta["bundles_built"] = runner.bundle_versions(rpm + "\n", "shop")
        harness.transfer(bundle="gateway", tree="renamed")
        sources = [str(call.args[0][-2]) for call in harness.command.call_args_list]
        # Demo provisioning travels separately; product bundles do not carry it.
        self.assertTrue(sources[0].endswith("/dev/generate-certificates.sh"))
        # PROD's fapolicyd denies opening untrusted Python files: the probe
        # travels compressed and no .py file is written to PROD.
        probe = harness.command.call_args_list[1].args[0][-2]
        self.assertEqual(probe.name, "prepare_host_test.py.gz")
        self.assertEqual(
            gzip.decompress(probe.read_bytes()),
            (runner.ROOT / "acceptance/prepare_host_test.py").read_bytes(),
        )
        targets = [str(call.args[0][-1]) for call in harness.command.call_args_list]
        self.assertEqual([t for t in targets if t.endswith(".py")], [])
        # Backlog 69: the release RPM and the tools RPM of the renamed tree.
        self.assertEqual(harness.guest.call_args_list[0],
                         mock.call("DEV", "release-rpm", "0.4.7", bundle="gateway", build=1))  # fmt: skip
        release = "dev:podman-offline-acceptance/transfer/renamed/dist/release-gateway-0.4.7-1/"
        self.assertIn(release + rpm, sources)
        self.assertIn(release + "shop-tools-0.3.2-1.noarch.rpm", sources)
        self.assertIn(
            "prod:podman-offline-acceptance/transfer/rpm-gateway-0.4.7-1/" + rpm,
            targets,
        )
        self.assertFalse(
            [s for s in sources if s.endswith((".tar.gz", ".asc", ".gpg"))]
        )
        self.assertEqual(harness.guest.call_args_list[-1],
                         mock.call("PROD", "publish-release", "0.4.7", bundle="gateway", build=1))  # fmt: skip


class ClientRemovalCheckTests(unittest.TestCase):
    """renamed-registrations-removed asks the running Identity, not only the disk."""

    LOGIN = "302 https://shop.test:8443/identity/account/login?ReturnUrl=%2Fidentity"
    ERROR = "302 https://shop.test:8443/identity/home/error?errorId=CfDJ8"

    def verdict(self, kept, removed):
        script = Path(__file__).with_name("remote.sh").read_text()
        function = re.search(r"(?ms)^check_client_removed\(\) \{.*?^\}\n", script)
        assert function is not None
        return subprocess.run(
            ["bash", "-c", function.group(0) + 'check_client_removed "$1" "$2"', "-",
             kept, removed],
            env=dict(os.environ, prod_host="shop.test", port="8443"),
            capture_output=True, text=True, check=False,
        )  # fmt: skip

    def test_the_removed_client_must_be_refused_by_identity(self):
        self.assertEqual(self.verdict(self.LOGIN, self.ERROR).returncode, 0)
        for kept, removed, cause in (
            # Identity still holds the removed client (for example not restarted).
            (self.LOGIN, self.LOGIN, "does not refuse the removed client"),
            # Identity unreachable: no answer proves no refusal.
            (self.LOGIN, "000 ", "does not refuse the removed client"),
            (self.LOGIN, "502 ", "does not refuse the removed client"),
            # The request itself is wrong: the kept client fails the same way.
            (self.ERROR, self.ERROR, "kept client does not reach the login page"),
        ):
            with self.subTest(kept=kept, removed=removed):
                result = self.verdict(kept, removed)
                self.assertEqual(result.returncode, 1)
                self.assertIn(cause, result.stdout)


if __name__ == "__main__":
    unittest.main()
