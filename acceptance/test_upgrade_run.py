"""Local checks of the --upgrade-from scenario, without lab hosts."""

import contextlib
import hashlib
import io
import json
import os
import re
import shutil
import subprocess
import sys
import tarfile
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import disk_use
import manual_run
import upgrade_run
import walkthrough
from test_acceptance import runner

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / "tests")]  # product_fixture imports helpers.*
from tests.helpers.product_fixture import write_image

REMOTE = Path(__file__).with_name("remote.sh").read_text()
COMPONENTS = upgrade_run.COMPONENTS
STEP = "<!-- operator: {} -->\n```sh\n{}\n```\n"
OLD_MANUAL = "".join(
    STEP.format(step, "earlier " + step)
    for step in (*upgrade_run.MANUAL_STEPS, "since-removed")
)


def git(folder, *arguments):
    """Run Git in a fixture repository, without the caller's configuration."""
    identity = ["-c", "user.name=t", "-c", "user.email=t@example.invalid"]
    return subprocess.run(
        ["git", "-C", str(folder), *identity, *arguments],
        env=dict(os.environ, GIT_CONFIG_GLOBAL="/dev/null", GIT_CONFIG_NOSYSTEM="1"),
        check=True,
        capture_output=True,
        text=True,
    ).stdout


class BaselineTests(unittest.TestCase):
    """The earlier delivery is accepted or refused before a VM is changed."""

    def write(
        self,
        root,
        tools,
        version,
        manual=OLD_MANUAL,
        platform="0.4.1",
        identity="0.4.1",
    ):
        files = {"tools/VERSION": tools + "\n", "docs/PRODUCTION-INSTALL.md": manual}
        versions = {"platform": platform, "identity": identity}
        for component in COMPONENTS:
            files[f"components/{component}/component.yaml"] = (
                f"version: '{versions.get(component, version)}'\n"
            )
        for name, text in files.items():
            (root / name).parent.mkdir(parents=True, exist_ok=True)
            (root / name).write_text(text)
        git(root, "add", "-A")
        git(root, "commit", "-q", "-m", "delivery")
        return git(root, "rev-parse", "HEAD").strip()

    def baseline(self, root, revision):
        run = mock.Mock()
        run.command = lambda arguments: git(root, *arguments[3:])
        with (
            mock.patch.object(upgrade_run, "ROOT", root),
            mock.patch.object(manual_run, "ROOT", root),
        ):
            return upgrade_run.baseline(run, revision)

    def test_the_earlier_revision_gives_its_own_versions_and_manual(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            git(root, "init", "-q")
            old = self.write(root, "0.3.9", "0.4.13")
            self.write(root, "0.3.10", "0.4.14", manual="today's manual")
            found = self.baseline(root, old[:7])
        self.assertEqual(found["revision"], old)
        self.assertEqual(found["tools"], "0.3.9")
        self.assertEqual(
            found["versions"],
            {
                "platform": "0.4.1",
                "identity": "0.4.1",
                "app1": "0.4.13",
                "help": "0.4.13",
            },
        )
        self.assertEqual(found["manual"]["admin"], "earlier admin")

    def test_a_baseline_that_is_no_upgrade_is_refused(self):
        for tools, version, manual, cause in (
            ("0.3.10", "0.4.13", OLD_MANUAL, "not older than 0.3.10"),
            ("0.3.11", "0.4.13", OLD_MANUAL, "not older than 0.3.10"),
            ("0.3.9", "0.4.15", OLD_MANUAL, "is newer than 0.4.14"),
            ("0.3.9", "0.4.13", "no steps", "has no step admin"),
        ):
            with (
                self.subTest(cause=cause, tools=tools),
                tempfile.TemporaryDirectory() as directory,
            ):
                root = Path(directory)
                git(root, "init", "-q")
                old = self.write(root, tools, version, manual)
                self.write(root, "0.3.10", "0.4.14", manual + "today")
                with self.assertRaisesRegex(RuntimeError, re.escape(cause)):
                    self.baseline(root, old)

    def test_another_platform_or_identity_is_refused_as_app1_goes_first(self):
        for component in ("platform", "identity"):
            with (
                self.subTest(component=component),
                tempfile.TemporaryDirectory() as directory,
            ):
                root = Path(directory)
                git(root, "init", "-q")
                old = self.write(root, "0.3.9", "0.4.13", **{component: "0.4.0"})
                self.write(root, "0.3.10", "0.4.14")
                with self.assertRaisesRegex(RuntimeError, f"{component} is 0.4.0 in"):
                    self.baseline(root, old)

    def test_a_name_or_an_unrelated_commit_is_refused(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            git(root, "init", "-q")
            git(root, "checkout", "-q", "-b", "other")
            other = self.write(root, "0.3.9", "0.4.13")
            git(root, "checkout", "-q", "--orphan", "today")
            self.write(root, "0.3.10", "0.4.14")
            with self.assertRaisesRegex(RuntimeError, "a commit ID, not a name"):
                self.baseline(root, "other")
            with self.assertRaisesRegex(RuntimeError, "a commit ID, not a name"):
                self.baseline(root, "")
            with self.assertRaises(subprocess.CalledProcessError):
                self.baseline(root, other)

    def test_versions_are_ordered_by_number_and_final_after_prerelease(self):
        ordered = ["0.3.9", "0.3.10-rc.2", "0.3.10-rc.10", "0.3.10", "1.0.0"]
        self.assertEqual(
            sorted([*ordered[2:], *ordered[:2]], key=upgrade_run.number), ordered
        )


class DeliveryTests(unittest.TestCase):
    def test_the_build_must_deliver_exactly_what_the_scenario_expects(self):
        expected = upgrade_run.rpm_names(
            "oak", "oak-tools.rpm", {"app1": "1.2.0-rc.1"}, "2"
        )
        self.assertEqual(expected, {
            "oak-app1-1.2.0-rc.1-2-1.2.0~rc.1-2.noarch.rpm",
            "oak-tools.rpm",
        })  # fmt: skip
        output = "building\n" + "".join(f"RPM {'a' * 64}  {n}\n" for n in expected)
        self.assertEqual(set(upgrade_run.digests(output, expected)), expected)
        for wrong in (
            output.replace("oak-tools.rpm", "oak-tools-0.3.9-1.noarch.rpm"),
            output + f"RPM {'a' * 64}  oak-help-1.0.0-2-1.0.0-2.noarch.rpm\n",
            "building\n",
        ):
            with self.assertRaisesRegex(RuntimeError, "the RPM files are"):
                upgrade_run.digests(wrong, expected)

    CREDENTIALS = """\
Component app1 credentials ready
./PKI/private/ca.key
./app1/credentials/todo/ca.crt
./identity/credentials/users/alice-password
./platform/credentials/web/web.key
"""

    def test_an_image_holds_exactly_its_files(self):
        alice = "identity/credentials/users/alice-password"
        content = {"a.rpm": "f", "identity": "d", "identity/credentials": "d",
                   "identity/credentials/users": "d", alice: "f"}  # fmt: skip
        upgrade_run.check_image(content, {"a.rpm", alice})
        lost = {path: kind for path, kind in content.items() if path != alice}
        for changed in (
            lost,
            {**content, "b.rpm": "f"},
            {**content, "PKI": "d"},
            {**content, "identity/config.yaml": "f"},
            {**content, "a.rpm": "l"},
            {**content, "a.rpm": "d"},
        ):
            with self.subTest(changed=changed), self.assertRaises(RuntimeError):
                upgrade_run.check_image(changed, {"a.rpm", alice})
        # The media without credentials.
        with self.assertRaisesRegex(RuntimeError, "alice-password"):
            upgrade_run.check_image(content, {"a.rpm"})

    def test_the_medium_must_hold_the_files_dev_built(self):
        output = f"RPM {'a' * 64}  a.rpm\nRPM {'b' * 64}  b.rpm\n"
        built = {"a.rpm": "a" * 64, "b.rpm": "b" * 64}
        upgrade_run.check_delivered(output, built)
        with self.assertRaisesRegex(RuntimeError, "not the file DEV built: b.rpm"):
            upgrade_run.check_delivered(output, {**built, "b.rpm": "c" * 64})
        with self.assertRaisesRegex(RuntimeError, "the RPM files are"):
            upgrade_run.check_delivered(output, {"a.rpm": "a" * 64})

    def test_every_component_has_its_credentials_and_the_ca_key_is_none(self):
        self.assertEqual(
            upgrade_run.credential_files(self.CREDENTIALS),
            {"app1/credentials/todo/ca.crt", "platform/credentials/web/web.key",
             "identity/credentials/users/alice-password"},
        )  # fmt: skip
        with self.assertRaisesRegex(RuntimeError, "made for identity"):
            upgrade_run.credential_files(
                self.CREDENTIALS.replace(
                    "./identity/credentials/users/alice-password\n", ""
                )
            )
        # A file of another kind from the generator itself is not expected content.
        for path in ("identity/config.yaml", "app2/credentials/x", "stray"):
            with self.assertRaisesRegex(RuntimeError, "unexpected files made: " + path):
                upgrade_run.credential_files(self.CREDENTIALS + f"./{path}\n")

    def test_the_scripts_are_valid_bash(self):
        for script in (
            upgrade_run.earlier_source_script("base", "a" * 40),
            upgrade_run.credentials_script("base", "prod.lab.test"),
            upgrade_run.delivery_script("base", "src", "2"),
            upgrade_run.INVENTORY,
        ):
            checked = subprocess.run(
                ["bash", "-n"],
                input=script,
                text=True,
                capture_output=True,
                check=False,
            )
            self.assertEqual(checked.returncode, 0, checked.stderr)


class InventoryTests(unittest.TestCase):
    TWICE = "glibc (none):2.34-1.x86_64\n"
    OTHERS = "bash (none):5.1-1.x86_64\nglibc (none):2.34-1.i686\n" + 2 * TWICE
    BEFORE = OTHERS + "myproductive (none):1-1.noarch\n"
    NOW = OTHERS + (
        "myproduct-app1-0.4.13-1 (none):0.4.13-1.noarch\n"
        "myproduct-app1-0.5.0-rc.1-2 (none):0.5.0~rc.1-2.noarch\n"
        "myproduct-tools (none):0.3.35-1.noarch\n"
        "myproductive (none):1-1.noarch\n"
    )

    def check(self, output):
        upgrade_run.check_inventory(
            output, self.BEFORE, "myproduct", "0.3.35",
            [("app1", "0.4.13", "1"), ("app1", "0.5.0-rc.1", "2")],
        )  # fmt: skip

    def test_every_package_on_the_host_is_accounted_for(self):
        self.check(self.NOW)
        for output, cause in (
            (self.NOW.replace("0.3.35", "0.3.34"), "the product's packages are"),
            (self.NOW.replace("myproduct-app1-0.4.13-1 (none):0.4.13-1.noarch\n", ""), "the product's"),
            (self.NOW + "myproduct-help-1.0.0-1 (none):1.0.0-1.noarch\n", "the product's packages are"),
            (self.NOW.replace("bash (none):5.1-1.x86_64\n", ""), "other packages changed: bash"),
            (self.NOW.replace("bash (none):5.1-1", "bash (none):5.2-1"), "other packages changed"),
            (self.NOW.replace("glibc (none):2.34-1.i686\n", ""), "other packages changed: glibc"),
            (self.NOW.replace(self.TWICE, "", 1), "other packages changed: glibc"),
            (self.NOW + "surprise (none):1-1.noarch\n", "other packages changed"),
        ):  # fmt: skip
            with self.subTest(cause=cause), self.assertRaisesRegex(RuntimeError, cause):
                self.check(output)


def installed_state():
    """An upgrade-state answer: the earlier delivery, running."""
    app = {
        "platform": ["platform-proxy-nginx"],
        "identity": ["identity-postgres-db", "identity-server-app"],
        "app1": [
            "app1-postgres-db",
            "app1-todo-backend",
            "app1-todo-frontend",
            "app1-todo-prepare-database",
        ],
        "help": ["help-web-web"],
    }
    containers = []

    def add(component, name, pod, kind):
        containers.append({"id": "id-" + name, "name": name, "pod": pod, "kind": kind,
                           "component": component, "started": "t0",
                           "image": "image-" + name})  # fmt: skip

    pods = {}
    for component, names in app.items():
        add(component, component + "-hash-service", "", "service")
        pods[component] = sorted({"-".join(name.split("-")[:2]) for name in names})
        for pod in pods[component]:
            add(component, pod + "-infra", pod, "infra")
        for name in names:
            add(component, name, "-".join(name.split("-")[:2]), "app")
    files = ["state/routes/app1.conf", "config/containers/systemd/myproduct.network"]
    for component in COMPONENTS:
        files += [
            f"state/{component}/config.yaml",
            f"state/{component}/files/import.tar",
        ]
        files += upgrade_run.own_files("myproduct", component)
    files += ["state/identity/credentials/users-app1.password"]
    return {
        "status": {
            "components": [
                {"name": name, "version": "0.4.13", "build": 1, "complete": True, "state": "active"}
                for name in COMPONENTS
            ],
            "pending": None,
            "uninstalled": [],
        },
        "containers": containers,
        "files": {name: "old-digest" for name in files},
        "units": dict.fromkeys(COMPONENTS, "i0"),
        "expected": {
            component: {"pods": pods[component],
                        "containers": {name: "image-" + name for name in names}}
            for component, names in app.items()
        },
    }  # fmt: skip


def app1_upgraded():
    """installed_state after only app1 was upgraded, with everything that may change."""
    state = installed_state()
    for name in upgrade_run.own_files("myproduct", "app1"):
        state["files"][name] = "new-digest"
    state["units"]["app1"] = "i1"
    for row in state["containers"]:
        if row["name"].startswith("app1-"):
            row.update(id="new-" + row["id"], started="t1")
    return state


def container(state, name):
    return next(row for row in state["containers"] if row["name"] == name)


class StateTests(unittest.TestCase):
    """The comparisons of PROD's state, each with one defect they must report."""

    def fails(self, cause, check, *arguments):
        with self.assertRaises(RuntimeError) as caught:
            check(*arguments)
        self.assertIn(cause, str(caught.exception))
        # A digest of a password file must never reach a log.
        self.assertNotIn("digest", str(caught.exception))

    def changes(self, state, cause, upgraded):
        self.fails(cause, upgrade_run.check_changes,
                   installed_state(), state, "myproduct", upgraded)  # fmt: skip

    def test_the_tools_alone_change_nothing(self):
        upgrade_run.check_changes(installed_state(), installed_state(), "myproduct")
        self.changes(app1_upgraded(), "files changed", "")
        for part, name in (
            ("files", "state/app1/config.yaml"),
            ("units", "help"),
        ):
            for value in ("other-digest", None):
                state = installed_state()
                state[part][name] = value
                if value is None:
                    del state[part][name]
                self.changes(state, name, "")
        for kind in ("app", "infra", "service"):
            state = installed_state()
            next(r for r in state["containers"] if r["kind"] == kind)["started"] = "t1"
            self.changes(state, "containers started again or gone", "")

    def test_one_component_changes_alone_and_does_restart(self):
        upgrade_run.check_changes(
            installed_state(), app1_upgraded(), "myproduct", "app1"
        )
        self.changes(installed_state(), "services started again: none", "app1")
        for name in (
            "state/app1/config.yaml",
            "state/app1/files/import.tar",
            "state/installed/platform",
            "state/routes/app1.conf",
            "state/identity/credentials/users-app1.password",
            "config/containers/systemd/myproduct-help.yaml",
            "config/containers/systemd/myproduct.network",
        ):
            with self.subTest(file=name):
                state = app1_upgraded()
                state["files"][name] = "other-digest"
                self.changes(state, "files changed: " + name, "app1")
        for name in ("platform-proxy-nginx", "identity-postgres-infra"):
            with self.subTest(restarted=name):
                state = app1_upgraded()
                container(state, name)["started"] = "t1"
                self.changes(state, name, "app1")
                state["containers"].remove(container(state, name))
                self.changes(state, name, "app1")
        state = app1_upgraded()
        state["units"]["help"] = "i1"
        self.changes(state, "services started again: app1, help", "app1")
        state = app1_upgraded()
        state["containers"].remove(container(state, "help-hash-service"))
        self.changes(state, "gone: help service", "app1")
        # Exactly one service container was replaced, but the wrong one.
        state = app1_upgraded()
        container(state, "help-hash-service")["id"] = "new"
        container(state, "app1-hash-service")["id"] = "id-app1-hash-service"
        self.changes(state, "gone: help service", "app1")
        for name in ("app1-postgres-db", "app1-todo-infra", "app1-hash-service"):
            state = app1_upgraded()
            # Started again, but the same container as before.
            container(state, name)["id"] = "id-" + name
            self.changes(state, "not replaced: app1 ", "app1")

    def test_a_component_with_a_longer_name_is_a_sibling(self):
        before, now = installed_state(), app1_upgraded()
        for state, started in ((before, "t0"), (now, "t1")):
            state["containers"].append(
                {"id": "x", "name": "app10-web-web", "pod": "app10-web", "kind": "app",
                 "component": "app10",
                 "started": started, "image": "i"})  # fmt: skip
        self.fails("app10-web-web", upgrade_run.check_changes,
                   before, now, "myproduct", "app1")  # fmt: skip

    def test_exactly_the_expected_components_run_their_own_images(self):
        versions = dict.fromkeys(COMPONENTS, "0.4.13")
        builds = dict.fromkeys(COMPONENTS, "1")
        upgrade_run.check_installed(installed_state(), versions, builds)

        def fails(cause, change):
            state = installed_state()
            change(state)
            with self.subTest(cause=cause):
                self.fails(cause, upgrade_run.check_installed, state, versions, builds)

        rows = [row["name"] for row in installed_state()["status"]["components"]]
        app1, help_ = rows.index("app1"), rows.index("help")
        for change in (
            lambda s: s["status"]["components"].pop(help_),
            lambda s: s["status"]["components"][help_].update(build=2),
            lambda s: s["status"]["components"][help_].update(version="0.4.12"),
            lambda s: s["status"]["components"].append(
                dict(s["status"]["components"][0], name="app2")
            ),
        ):
            fails("installed components", change)
        for change in ({"complete": False}, {"state": "failed"}):
            fails("app1 is not", lambda s, c=change: s["status"]["components"][app1].update(c))  # fmt: skip
        fails("pending", lambda s: s["status"].update(pending={"operation": "install"}))
        fails("pending", lambda s: s["status"].update(uninstalled=["app2"]))
        fails("installed components", lambda s: s["status"]["components"].insert(
            0, dict(s["status"]["components"][help_], build=2)))  # fmt: skip
        for name in ("app1-todo-backend", "app1-todo-prepare-database"):
            fails("app1: missing, unexpected or with another image than its release's: "
                  + name, lambda s, n=name: container(s, n).update(image="earlier"))  # fmt: skip
        for name, cause in (
            ("app1-todo-frontend", "app1: missing"),
            ("app1-todo-infra", "app1 has the pods ['app1-postgres']"),
            ("help-hash-service", "help has 0 service containers"),
        ):
            fails(cause, lambda s, n=name: s["containers"].remove(container(s, n)))
        for changed, cause in (
            ({"name": "app1-todo-extra"}, "app1: missing, unexpected"),
            ({"name": "x", "component": ""}, "containers of no component: x"),
            ({"name": "x", "kind": "service"}, "app1 has 2 service containers"),
        ):
            fails(cause, lambda s, c=changed: s["containers"].append(
                dict(container(s, "app1-todo-backend"), **c)))  # fmt: skip
        fails("help's release names no container",
              lambda s: s["expected"]["help"].update(containers={}))  # fmt: skip


class RemoteStateTests(unittest.TestCase):
    """remote.sh's upgrade-state on local files, with the host commands stubbed."""

    def answer(self, change=lambda root: None):
        body = REMOTE[REMOTE.index("\nupgrade-state)\n") + len("\nupgrade-state)\n") :]
        body = body[: body.index("\n    ;;\n")]
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            units = root / "config/containers/systemd"
            release = root / "releases/oak-platform-1.0.0-2-c0c0c0c0c0c0"
            for folder in (units, release / "images", root / "bin",
                           root / "state/installed", root / "state/platform"):  # fmt: skip
                folder.mkdir(parents=True)
            (root / "state/installed/platform").write_text("1.0.0\n2\n")
            (root / "state/platform/password").write_text("synthetic")
            (root / "state/platform/.half").write_text("interrupted")
            # The installed YAML holds Secrets: only its digest is used.
            unit = b"kind: Secret\nstringData: {password: [synthetic-secret\n"
            (units / "oak-platform.yaml").write_bytes(unit)
            service = hashlib.sha256(unit).hexdigest()[:12] + "-service"
            manifests = release / "components/platform/manifests"
            manifests.mkdir(parents=True)
            (manifests / "80-proxy.yaml").write_text(
                "kind: ConfigMap\n---\nkind: Pod\nmetadata:\n  name: platform-proxy\n"
                "  annotations: {io.podman.annotations.init.container.type: always}\n"
                "spec:\n  containers: [{name: web, image: 'localhost/web:1'}]\n"
                "  initContainers: [{name: prepare, image: 'localhost/web:1'}]\n"
            )
            write_image(release / "images", "localhost/web:1", "new")
            status = {"components": [{"name": "platform", "version": "1.0.0", "build": 2,
                                      "complete": True, "unit": "oak-platform.service"}]}  # fmt: skip
            (release / "deploy.sh").write_text(
                f"echo '{json.dumps(status)}'\nexit 1  # as when something is incomplete\n"
            )
            rows = [
                {"Id": name, "Name": name, "Pod": pod, "IsInfra": name == "infra",
                 "IsService": name in (service, "stray-service"), "Image": "sha256:abc",
                 "State": {"StartedAt": "t0"}}
                for name, pod in (("web", "p1"), ("infra", "p1"), (service, ""),
                                  ("stray-service", ""))
            ]  # fmt: skip
            (root / "rows").write_text(json.dumps(rows))
            for name, script in (
                ("podman", ('case "$1" in pod) echo "p1 platform-proxy";; '
                           'ps) printf "web\\ninfra\\n";; '
                           f'inspect) cat {root}/rows;; esac')),
                ("systemctl", "echo invocation-1"),
            ):  # fmt: skip
                (root / "bin" / name).write_text("#!/bin/sh\n" + script + "\n")
                (root / "bin" / name).chmod(0o755)
            change(root)
            return subprocess.run(
                ["bash", "-c", 'set -euo pipefail\nas_product() { "$@"; }\n' + body],
                env=dict(os.environ, PATH=f"{root}/bin:{os.environ['PATH']}",
                         PRODUCT_NAME="oak", PRODUCT_ROOT=str(root),
                         PRODUCT_STATE=str(root / "state"),
                         release_root=str(root / "releases")),
                capture_output=True, text=True, check=False,
            )  # fmt: skip

    def test_the_answer_holds_what_the_comparisons_read(self):
        result = self.answer()
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        state = json.loads(result.stdout)
        self.assertEqual(state["units"], {"platform": "invocation-1"})
        expected = state["expected"]["platform"]
        self.assertEqual(expected["pods"], ["platform-proxy"])
        self.assertEqual(set(expected["containers"]),
                         {"platform-proxy-web", "platform-proxy-prepare"})  # fmt: skip
        self.assertNotIn("synthetic-secret", result.stdout + result.stderr)
        self.assertRegex(expected["containers"]["platform-proxy-web"], "^[0-9a-f]{64}$")
        self.assertEqual(
            [(row["pod"], row["kind"], row["component"], row["image"])
             for row in state["containers"]],
            [("platform-proxy", "app", "platform", "abc"),
             ("platform-proxy", "infra", "platform", "abc"),
             ("", "service", "platform", "abc"), ("", "service", "", "abc")],
        )  # fmt: skip
        self.assertEqual(
            set(state["files"]),
            {"state/installed/platform", "state/platform/password",
             "config/containers/systemd/oak-platform.yaml"},
        )  # fmt: skip

    def test_a_first_delivery_with_a_docker_archive_is_read_too(self):
        def older(root):
            images = root / "releases/oak-platform-1.0.0-2-c0c0c0c0c0c0/images"
            shutil.rmtree(images)
            images.mkdir()
            manifest = json.dumps(
                [{"RepoTags": ["localhost/web:1"], "Config": "d" * 64 + ".json"}]
            )
            with tarfile.open(images / "images.tar", "w") as archive:
                member = tarfile.TarInfo("manifest.json")
                member.size = len(manifest)
                archive.addfile(member, io.BytesIO(manifest.encode()))

        result = self.answer(older)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        containers = json.loads(result.stdout)["expected"]["platform"]["containers"]
        self.assertEqual(set(containers.values()), {"d" * 64})

    def test_the_health_check_never_quotes_a_damaged_unit(self):
        body = REMOTE[REMOTE.index("<<'HEALTHY'\n") + len("<<'HEALTHY'\n") :]
        with tempfile.TemporaryDirectory() as directory:
            units = Path(directory, "config/containers/systemd")
            units.mkdir(parents=True)
            (units / "oak-app1.yaml").write_text("password: [synthetic-secret\nb: }")
            result = subprocess.run(
                [sys.executable, "-", "https://prod.lab.test"],
                input=body[: body.index("\nHEALTHY\n")],
                env=dict(os.environ, PRODUCT_NAME="oak", PRODUCT_ROOT=directory),
                capture_output=True, text=True, check=False,
            )  # fmt: skip
        self.assertEqual(result.returncode, 1)
        self.assertIn("FAIL: an installed YAML file is invalid", result.stderr)
        self.assertNotIn("synthetic-secret", result.stdout + result.stderr)

    def test_a_state_that_cannot_be_read_is_a_failure_without_content(self):
        for change, cause in (
            (lambda root: (root / "releases/oak-platform-1.0.0-2-c0c0c0c0c0c0/images/index.json").unlink(),
             "FileNotFoundError"),
            (lambda root: (root / "releases/oak-platform-1.0.0-2-c0c0c0c0c0c0/images/index.json").write_text('{"manifests": []}'),
             "platform's release lacks the image of web"),
            (lambda root: (root / "releases/oak-platform-1.0.0-2-c0c0c0c0c0c0/components/platform"
                           "/manifests/80-proxy.yaml").write_text("a: [private\nb: }"),
             "ParserError"),
            (lambda root: (root / "bin/podman").write_text("#!/bin/sh\necho private; exit 5\n"),
             "podman pod exited with 5"),
        ):  # fmt: skip
            with self.subTest(cause=cause):
                result = self.answer(change)
                self.assertEqual(result.returncode, 1)
                self.assertIn(
                    "FAIL: the installed state could not be read", result.stderr
                )
                self.assertIn(cause, result.stderr)
                self.assertNotIn("private", result.stdout + result.stderr)


class ScenarioTests(unittest.TestCase):
    def scenario(self, reviewed=False, two=False, tools="earlier tools"):
        run = mock.Mock(walkthrough=reviewed, two_certificates=two)
        run.id, run.product, run.meta = "upgrade-1", "myproduct", {}
        run.cfg = {"PROD_HOST": "prod.lab.test", "PROD_IP": "192.0.2.77", "HTTPS_PORT": "9443"}  # fmt: skip
        names, actions = [], {}

        def step(name, action):
            names.append(name)
            actions[name] = action

        run.step = step
        earlier = {
            "revision": "a" * 40,
            "tools": "0.0.1",
            "versions": dict.fromkeys(COMPONENTS, "0.0.1"),
            "manual": {**upgrade_run.manual_steps(OLD_MANUAL), "tools": tools},
        }
        upgrade_run.execute(run, earlier)
        return names, actions, run

    def run_all(self, reviewed=False, two=False):
        """Run every step's own action; the host answers, and the checks only record."""
        names, actions, run = self.scenario(reviewed, two)
        calls = {}
        run.guest.return_value = "{}"
        run.ssh.return_value = ""
        recorded = {
            upgrade_run: ("check_image", "check_inventory", "check_installed", "check_changes"),
            manual_run: ("run_step", "runtime_login", "check_medium"),
            walkthrough: ("attached_device", "delivered_certificates", "write_folder",
                          "wait", "check_kept", "check_certificates",
                          "check_old_deleted", "check_packages"),
        }  # fmt: skip
        with contextlib.ExitStack() as stack:
            for module, functions in recorded.items():
                for function in functions:
                    double = stack.enter_context(mock.patch.object(module, function))
                    double.side_effect = lambda *arguments, _name=function, **options: (
                        calls.setdefault(step, []).append((_name, arguments, options))
                        or ""
                    )
            for function, answer in (("digests", {}), ("credential_files", set())):
                stack.enter_context(
                    mock.patch.object(upgrade_run, function, return_value=answer)
                )
            # check_medium's own RPM comparison reads the recorded content.
            stack.enter_context(
                mock.patch.object(manual_run, "image_content", return_value={})
            )
            stack.enter_context(mock.patch.object(upgrade_run, "require"))
            stack.enter_context(
                mock.patch.object(
                    disk_use,
                    "record",
                    lambda run, name, command, releases: calls.setdefault(
                        step, []
                    ).append(("record", (name, command, releases), {})),
                )
            )
            for name in ("check_admin_first", "check_runtime", "check_tools_upgrade"):
                stack.enter_context(mock.patch.object(manual_run, name))
            for step in names:
                actions[step]()
        return names, calls, run

    def test_every_remote_action_exists_and_no_step_name_repeats(self):
        names, _, run = self.run_all()
        self.assertEqual(len(names), len(set(names)))
        self.assertTrue(run.finished)
        used = {call.args[1] for call in run.guest.call_args_list}
        self.assertLessEqual(
            {"upgrade-lab-ca", "upgrade-state", "check", "app1-e2e",
             "app1-markers-check"}, used)  # fmt: skip
        for action in used:
            self.assertRegex(
                REMOTE, r"(?m)^([a-z0-9|-]*\|)?" + action + r"(\|[a-z0-9|-]*)?\)"
            )
        for call in run.guest.call_args_list:
            if call.args[1] == "upgrade-state":
                self.assertEqual(call.kwargs, {"log_stdout": False})

    def test_a_reviewer_upgrades_and_adds_help_between_the_checks(self):
        names, calls, run = self.run_all(reviewed=True)
        self.assertEqual(len(names), len(set(names)))
        self.assertTrue(run.finished)
        first = [name for name in COMPONENTS if name != "help"]
        by_name = {
            name: (step, arguments)
            for step, recorded in calls.items()
            for name, arguments, _ in recorded
        }
        images = [arguments for recorded in calls.values()
                  for name, arguments, _ in recorded if name == "check_image"]  # fmt: skip
        earlier, new = (files for _, files in images)
        self.assertFalse(any("-help-" in name for name in earlier))
        self.assertTrue(any("-help-" in name for name in new))
        self.assertEqual(
            {name for name in new if not name.endswith(".rpm")},
            set(manual_run.certificates("platform")),
        )
        installed = {step: list(arguments[1]) for step, recorded in calls.items()
                     for name, arguments, _ in recorded if name == "check_installed"}  # fmt: skip
        self.assertEqual(
            installed,
            {"07-earlier-installed": first, "09-installed": list(COMPONENTS)},
        )
        self.assertEqual(by_name["wait"][0], "08-walkthrough")
        # Nothing but the checks after the reviewer, and no manual step before.
        after = names[names.index("08-walkthrough") + 1 :]
        self.assertTrue(all(name.startswith("09-") for name in after), after)
        self.assertIn("09-markers", after)
        # The new certificate's answer has a private file's digest.
        self.assertIn(mock.call("DEV", mock.ANY, log_stdout=False), run.ssh.mock_calls)
        for check in ("check_kept", "check_certificates", "check_old_deleted", "check_packages"):  # fmt: skip
            self.assertIn(by_name[check][0], after)
        self.assertFalse(any("-manual-" in name for name in names))
        for call in run.guest.call_args_list:
            self.assertRegex(
                REMOTE, r"(?m)^([a-z0-9|-]*\|)?" + call.args[1] + r"(\|[a-z0-9|-]*)?\)"
            )

    def test_the_longer_walkthrough_also_replaces_the_signing_certificate(self):
        names, calls, run = self.run_all(reviewed=True, two=True)
        self.assertEqual(names, self.run_all(reviewed=True)[0])
        replaced = ("platform", "identity")
        new = calls["04-image-new"][0][1][1]
        self.assertEqual(
            {name for name in new if not name.endswith(".rpm")},
            set(manual_run.certificates(*replaced)),
        )
        script = next(call.args[1] for call in run.ssh.mock_calls
                      if "image" in call.args[1] and "new/identity" in call.args[1])  # fmt: skip
        self.assertIn("new/platform", script)
        self.assertEqual(calls["04-new-certificates"][0][1][1], replaced)
        self.assertEqual(calls["08-reviewer-folder"][0][1][4], replaced)

    def test_the_earlier_delivery_follows_the_earlier_manual(self):
        _, calls, _ = self.run_all()
        blocks = {
            step: options["block"]
            for step, recorded in calls.items()
            for name, _, options in recorded
            if name == "run_step"
        }
        self.assertEqual(
            {step: block for step, block in blocks.items() if block},
            {"06-earlier-tools": "earlier tools", "06-earlier-admin": "earlier admin",
             "06-earlier-umount": "earlier umount", "07-earlier-runtime": "earlier runtime"},
        )  # fmt: skip
        self.assertTrue(
            all("-manual-" in step for step, block in blocks.items() if not block)
        )

    def test_the_earlier_tools_have_the_name_their_manual_installs(self):
        for file, name in (
            ("myproduct-tools-*.rpm", "myproduct-tools-0.0.1-1.noarch.rpm"),
            ("myproduct-tools.rpm", "myproduct-tools.rpm"),
        ):
            _, actions, run = self.scenario(tools="sudo dnf install /mnt/" + file)
            rpms = upgrade_run.rpm_names(
                "myproduct", name, dict.fromkeys(COMPONENTS, "0.0.1"), "1"
            )
            run.ssh.return_value = "".join(f"RPM {'a' * 64}  {rpm}\n" for rpm in rpms)
            with self.subTest(file):
                actions["04-earlier-delivery"]()
                self.assertEqual(set(run.meta["rpms_sha256"]["earlier"]), rpms)

    def test_each_medium_is_compared_with_the_delivery_it_was_made_from(self):
        """The tools have the same file name in both deliveries, with other content."""
        names, actions, run = self.scenario(
            tools="dnf install /mnt/myproduct-tools.rpm"
        )
        built, media, mounted = {}, {}, []

        def rpm_lines(files):
            return "".join(f"RPM {digest}  {name}\n" for name, digest in files.items())

        def ssh(role, script, **options):
            if "./build-bundle.sh" in script:
                tree = "earlier" if "/earlier\n" in script else "src"
                version, build, digest = ("0.0.1", "1", "a" * 64) if tree == "earlier" else (None, "2", "b" * 64)  # fmt: skip
                versions = {
                    name: version or manual_run.demo_version(name)
                    for name in COMPONENTS
                }
                rpms = upgrade_run.rpm_names(
                    "myproduct", "myproduct-tools.rpm", versions, build
                )
                built[tree] = dict.fromkeys(rpms, digest)
                return rpm_lines(built[tree])
            if script == upgrade_run.digest_script(manual_run.MOUNT):
                return rpm_lines(media[mounted[-1]])
            return ""

        def written(content, expected):
            content.update(dict.fromkeys(expected, "f"))
            tree = "src" if media else "earlier"
            name = ("earlier", "tools", "app1", "product")[len(media)]
            media[name] = {rpm: built[tree][rpm] for rpm in expected}

        run.ssh.side_effect = ssh
        with (
            mock.patch.object(upgrade_run, "credential_files", return_value=set()),
            mock.patch.object(manual_run, "image_content", lambda output: {}),
            mock.patch.object(upgrade_run, "check_image", written),
            mock.patch.object(manual_run, "check_medium"),
        ):
            for name in names:
                if name.startswith("04-") and name != "04-venv":
                    actions[name]()
            for name in names:
                if "-insert-" in name:
                    mounted.append(name.split("-")[2])
                    actions[name]()
            self.assertEqual(
                mounted, ["earlier", "tools", "app1", "product", "product"]
            )
            # The other delivery's tools under the same name are not accepted.
            media["tools"] = {"myproduct-tools.rpm": "a" * 64}
            mounted.append("tools")
            with self.assertRaisesRegex(RuntimeError, "not the file DEV built"):
                actions["08-insert-tools"]()

    def test_the_disk_use_of_the_whole_upgrade_is_measured(self):
        names, calls, _ = self.run_all()
        for command, role, kind in (
            ("10-manual-admin", "admin", "packages"),
            ("10-manual-runtime", "runtime", "images"),
        ):
            use = names.index("10-disk-use-" + role)
            self.assertEqual(names[use - 2 : use], ["10-disk-watch-" + role, command])
            [(_, (name, measured, releases), _)] = calls["10-disk-use-" + role]
            self.assertEqual((name, measured), (command, kind))
            # app1 was upgraded before.
            self.assertEqual({release.split("-")[1] for release in releases},
                             set(COMPONENTS) - {"app1"})  # fmt: skip
            self.assertTrue(all(release.endswith("-2") for release in releases))

    def test_what_may_have_changed_at_each_step(self):
        names, calls, _ = self.run_all()
        changes = {
            step: arguments[3]
            for step, recorded in calls.items()
            for name, arguments, _ in recorded
            if name == "check_changes"
        }
        self.assertEqual(
            changes, {"08-nothing-changed": "", "09-only-app1-changed": "app1"}
        )
        builds = {
            step: set(arguments[2].values())
            for step, recorded in calls.items()
            for name, arguments, _ in recorded
            if name == "check_installed"
        }
        self.assertEqual(
            builds,
            {"07-earlier-installed": {"1"}, "08-nothing-changed": {"1"},
             "09-only-app1-changed": {"1", "2"}, "10-installed": {"2"},
             "11-installed": {"2"}},
        )  # fmt: skip
        # After the reboot, the state is read before anything else touches the product.
        self.assertEqual(
            names[names.index("11-reboot") + 1 :][:2],
            ["11-wait-boot-service", "11-installed"],
        )

    def test_the_medium_is_removed_before_the_runtime_user_installs(self):
        mounted = False
        names, _, _ = self.scenario()
        for name in names:
            if "-insert-" in name:
                self.assertFalse(mounted, name)
                mounted = True
            elif "umount" in name:
                mounted = False
            elif "runtime" in name or name.endswith("-check"):
                self.assertFalse(mounted, name)
        self.assertFalse(mounted)

    def test_data_is_checked_after_each_step_and_after_the_reboot(self):
        names, _, _ = self.scenario()
        position = names.index
        self.assertLess(
            position("07-markers-create"), position("08-manual-admin-tools")
        )
        self.assertLess(
            position("07-persistent-before"), position("08-manual-admin-tools")
        )
        for phase in ("08", "09", "10", "11"):
            for check in ("check", "database-auth", "persistent", "e2e", "markers"):
                self.assertIn(f"{phase}-{check}", names)
        # The tools alone: compared after the runtime command also ran, before the
        # next component is delivered.
        self.assertLess(position("08-manual-runtime"), position("08-nothing-changed"))
        self.assertLess(
            position("08-nothing-changed"), position("09-manual-admin-app1")
        )
        self.assertLess(position("11-reboot"), position("11-check"))
        # Both can use the same image tags on DEV.
        self.assertLess(position("04-earlier-delivery"), position("04-delivery"))

    def test_the_flag_stands_alone(self):
        for extra in (
            ["--rpm-manual"],
            ["--status-retry"],
            ["--strict-fapolicyd"],
            ["--first-app", "app2"],
        ):
            arguments = [
                "acceptance.py",
                "--run",
                "x",
                "--upgrade-from",
                "abc1234",
                *extra,
            ]
            with (
                self.subTest(extra=extra),
                mock.patch.object(sys, "argv", [*arguments, "run"]),
                mock.patch.object(runner, "Run") as run,
                contextlib.redirect_stderr(io.StringIO()),
                self.assertRaises(SystemExit),
            ):
                runner.main()
            run.assert_not_called()

    def test_an_empty_commit_never_starts_another_scenario(self):
        arguments = ["acceptance.py", "--run", "x", "--upgrade-from", "", "run"]
        with (
            mock.patch.object(sys, "argv", arguments),
            mock.patch.object(runner, "Run") as run,
            mock.patch.object(runner.os, "umask"),
            contextlib.suppress(SystemExit),
        ):
            runner.main()
        self.assertEqual(run.return_value.upgrade_from, "")
        empty = mock.Mock(upgrade_from="", first_app="app1", earlier={})
        for flag in ("help_only", "identity_only", "platform_help_only", "renamed_product",
                     "whoami", "rpm_manual", "install_probe", "image_layout"):  # fmt: skip
            setattr(empty, flag, False)
        with mock.patch.object(upgrade_run, "execute") as execute:
            runner.Run.execute(empty)
        execute.assert_called_once_with(empty, {})


if __name__ == "__main__":
    unittest.main()
