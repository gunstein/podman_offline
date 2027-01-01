"""Local checks of the --whole-catalog scenario, without lab hosts.

FakeLab answers every command as a correct lab does; each test then changes one
answer and names the step that must stop the run.
"""

import contextlib
import io
import json
import re
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import catalog_run
import disk_use
import manual_run
import upgrade_run
import yaml
from test_acceptance import runner

HERE = Path(__file__).resolve().parent
REMOTE = (HERE / "remote.sh").read_text()
DEMO = {"platform": "0.4.1", "identity": "0.4.2", "app1": "0.5.0-rc.1",
        "app2": "0.5.0", "app3": "0.1.0", "help": "0.4.3"}  # fmt: skip
TOOLS = (HERE.parent / "tools/VERSION").read_text().strip()
TOOLS_PACKAGE = f"myproduct-tools-{TOOLS}-1.noarch"
OVERRIDES = {"identity": {"ENVIRONMENT": {"app": {"A": "@@secret:app3-api-secret/value@@"}}}}  # fmt: skip
OTHERS = "bash (none):5.1-1.x86_64\n"


class Stopped(Exception):
    """A step failed: (step, cause)."""


class FakeLab:
    """A lab where the delivery is right and every command works and says so.

    change: {step: function(answer) -> answer} of the answers one test makes wrong.
    An answer is a command's printed text, or upgrade-state's state as a dict.
    """

    def __init__(self, folder, versions, change=()):
        self.id, self.product, self.meta = "catalog-1", "myproduct", {}
        self.cfg = {"PROD_HOST": "prod.lab.test", "PROD_IP": "192.0.2.77",
                    "HTTPS_PORT": "9443"}  # fmt: skip
        self.private = Path(folder)
        self.versions, self.change = versions, dict(change)
        self.steps, self.actions, self.manual, self.scripts = [], [], [], []
        self.finished = False
        self.boot = 0
        self.placed = ""

    def step(self, name, action):
        self.steps.append(name)
        try:
            action()
        except RuntimeError as error:
            raise Stopped(name, str(error)) from error

    def answer(self, value):
        """The answer of the step that is running, as the test changed it."""
        return self.change.get(self.steps[-1], lambda same: same)(value)

    def transfer_image(self, name):
        assert name == "catalog"

    def transfer_ca(self):
        pass

    def credentials(self):
        pass

    def reboot(self):
        self.boot += 1

    # What the hosts hold.

    def files(self):
        """The RPM files a correct build delivers, with their digests."""
        names = ["myproduct-tools.rpm"] + [
            "myproduct-{}-{}-1-{}-1.noarch.rpm".format(
                name, version, version.replace("-", "~")
            )
            for name, version in self.versions.items()
        ]
        return {name: f"{number:064x}" for number, name in enumerate(names)}

    def credential_paths(self):
        return [f"{name}/credentials/lab/key" for name in catalog_run.CREDENTIALS]

    def entries(self):
        """{path: type} on the medium."""
        found = dict.fromkeys([*self.files(), *self.credential_paths()], "f")
        for path in self.credential_paths():
            for parent in list(Path(path).parents)[:-1]:
                found[str(parent)] = "d"
        return found

    def packages(self):
        rows = [f"myproduct-tools (none):{TOOLS}-1.noarch"] + [
            f"myproduct-{name}-{version}-1 (none):{version.replace('-', '~')}-1.noarch"
            for name, version in self.versions.items()
        ]
        return "\n".join(rows) + "\n" + OTHERS

    def state(self):
        rows, containers, expected = [], [], {}
        for name, version in self.versions.items():
            rows.append({"name": name, "version": version, "build": 1,
                         "complete": True, "state": "active"})  # fmt: skip
            expected[name] = {"pods": [name + "-web"],
                              "containers": {name + "-web-web": "image-" + name}}  # fmt: skip
            for kind, container in (("app", name + "-web-web"), ("service", name + "-service"),
                                    ("infra", name + "-infra")):  # fmt: skip
                containers.append({"id": container, "name": container, "kind": kind,
                                   "pod": name + "-web", "component": name,
                                   "started": f"boot-{self.boot}",
                                   "image": "image-" + name})  # fmt: skip
        return {
            "status": {"components": rows, "pending": None, "uninstalled": []},
            "containers": containers,
            "files": {f"state/{name}/{file}": "digest" for name in self.versions
                      for file in ("config.yaml", "credentials/key")},
            "units": {name: f"invocation-{self.boot}" for name in self.versions},
            "expected": expected,
        }  # fmt: skip

    # The answers.

    def ssh(self, role, script):
        self.scripts.append((self.steps[-1], role, script))
        digests = "".join(f"RPM {d}  {n}\n" for n, d in self.files().items())
        if "catalog_inputs.py" in script:
            value = json.dumps({"product": self.product, "versions": self.versions,
                                "overrides": OVERRIDES,
                                "environment": yaml.safe_dump(
                                    {"components": list(self.versions), "overrides": OVERRIDES})})  # fmt: skip
        elif "state/prod1.yaml" in script:
            value = json.dumps(yaml.safe_load(self.placed))
        elif "build-bundle.sh" in script:
            value = digests + "".join(
                "PACKAGE {} {}\n".format(
                    name,
                    TOOLS_PACKAGE if name == "myproduct-tools.rpm" else name[:-4],
                )
                for name in self.files()
            )
        elif "generate-certificates.sh" in script:
            value = "./PKI/private/ca.key\n" + "".join(
                f"./{path}\n" for path in self.credential_paths()
            )
        elif "xorriso" in script:
            value = "IMAGE 600\n" + "".join(
                f"CONTENT {path} {kind}\n" for path, kind in self.entries().items()
            )
        elif "iso9660" in script:
            value = (
                "IMAGE 600\nMOUNT iso9660 ro,nosuid,nodev,noexec\nENTRY  root 755 d\n"
            )
            for path, kind in self.entries().items():
                mode = "700" if kind == "d" else "644" if path.endswith(".rpm") else "600"  # fmt: skip
                value += f"ENTRY {path} root {mode} {kind}\n"
        elif "systemd-run" in script:
            assert disk_use.UNIT in script
            value = ""
        elif "LONGSIZE" in script:
            assert "systemctl stop " + disk_use.UNIT in script
            disk = {"places": ["/var/lib/myproduct", "/var/tmp", "/tmp"],
                    "before": 9 << 30, "lowest": 6 << 30, "now": 7 << 30}  # fmt: skip
            value = f"DISKS {json.dumps([disk])}\n" + "".join(
                f"RELEASE myproduct-{name}-{version}-1 {200 << 20} {190 << 20}\n"
                for name, version in self.versions.items()
                if f" myproduct-{name}-{version}-1" in script
            )
        elif script == catalog_run.INVENTORY:
            value = OTHERS if self.steps[-1] == "06-packages-before" else self.packages()  # fmt: skip
        elif "sha256sum" in script:
            value = digests
        else:
            assert "rpm -V" in script, script
            return ""
        return self.answer(value)

    def guest(self, role, action, log_stdout=True):
        self.actions.append((self.steps[-1], role, action))
        if action != "upgrade-state":
            return ""
        assert not log_stdout  # it holds digests of private files
        return json.dumps(self.answer(self.state()))

    def run_step(self, run, step, values, answers=()):
        assert run is self
        self.manual.append((self.steps[-1], step))
        repeat = "repeat" in self.steps[-1]
        return self.answer(
            {
                "tools": lambda: "Complete!\n",
                "umount": lambda: "",
                "admin": lambda: self.admin_output(repeat),
                "runtime-environment": lambda: self.runtime_output(repeat),
            }[step]()
        )

    def admin_output(self, repeat):
        account = "myproduct-ops"
        printed = [] if repeat else ["[OK] preflight"]
        for name, version in self.versions.items():
            package = f"myproduct-{name}-{version}-1"
            printed += (
                [f"[OK] {package} {version} build 1 is installed"]
                if repeat
                else [f"[OK] installed {package}", f"[OK] {account} can run {package}"]
            )
        printed += ["[OK] incoming/" + path for path in self.credential_paths()]
        printed += [
            f"[OK] credentials are in /var/lib/myproduct/incoming for {account}",
            (
                f"[OK] next: log in as {account} (at the console, or ssh "
                f"{account}@<server>) and run myproduct"
            ),
            "PASS: myproduct-admin completed",
        ]
        return "\n".join(printed) + "\n"

    def runtime_output(self, repeat):
        printed = [] if repeat else ["Public address (https://<host name>:<port>): "]
        if not repeat:
            printed += [f"[OK] {name} {version} build 1 installed"
                        for name, version in self.versions.items()]  # fmt: skip
        printed += ["Pending: none", "COMPONENT VERSION BUILD UNIT STATE INSTALLATION"]
        printed += [f"{name} {version} 1 myproduct-{name}.service active installed"
                    for name, version in self.versions.items()]  # fmt: skip
        printed.append("Product: myproduct")
        if repeat:
            printed += [f"[OK] {name}: the delivered credential files match those in "
                        f"/var/lib/myproduct/state/{name}; removed the extra copies from "
                        f"/var/lib/myproduct/incoming/{name}"
                        for name in catalog_run.CREDENTIALS]  # fmt: skip
        return "\n".join([*printed, "PASS: myproduct completed\n"])

    def laptop_step(self, run, step, values, directory):
        assert run is self and step == "environment-scp"
        self.placed = (directory / "prod1.yaml").read_text()


def scenario(versions=None, change=()):
    """Run the whole scenario in a FakeLab; Stopped where a step failed."""
    with tempfile.TemporaryDirectory() as folder:
        lab = FakeLab(folder, versions or DEMO, change)
        with (
            mock.patch.object(manual_run, "run_step", lab.run_step),
            mock.patch.object(manual_run, "laptop_step", lab.laptop_step),
            mock.patch.object(manual_run, "runtime_login"),
        ):
            catalog_run.execute(lab)
    return lab


class ScenarioTests(unittest.TestCase):
    def stops(self, step, cause, change):
        """The run fails in step, whose answer change alters."""
        with self.subTest(step=step, cause=cause), self.assertRaises(Stopped) as caught:
            scenario(change={step: change})
        found, message = caught.exception.args
        self.assertEqual(found, step, message)
        self.assertIn(cause, message)

    def test_one_build_one_delivery_one_installation_and_a_repeat(self):
        lab = scenario()
        self.assertTrue(lab.finished)
        self.assertEqual(len(lab.steps), len(set(lab.steps)))
        self.assertEqual(
            lab.manual,
            [("06-manual-tools", "tools"), ("06-manual-admin", "admin"),
             ("06-manual-umount", "umount"), ("07-manual-runtime", "runtime-environment"),
             ("08-manual-admin-repeat", "admin"), ("08-manual-umount", "umount"),
             ("08-manual-runtime-repeat", "runtime-environment")],
        )  # fmt: skip
        builds = [script for _, _, script in lab.scripts if "build-bundle.sh" in script]
        self.assertEqual(len(builds), 1)
        # No component is named, so none can be forgotten.
        self.assertIn("\n./build-bundle.sh\n", builds[0])
        self.assertEqual(yaml.safe_load(lab.placed)["components"], list(DEMO))
        # After the reboot the state is read before anything can repair it.
        after = lab.steps[lab.steps.index("09-reboot") + 1 :]
        self.assertEqual(after[:2], ["09-wait-boot-service", "09-installed"])

    def test_the_same_checks_after_installation_repeat_and_reboot(self):
        lab = scenario()
        # Written out here: a probe that is dropped from the scenario must fail.
        required = {
            ("PROD", "check"),
            ("PROD", "database-auth"),
            ("PROD", "whoami-api-registration"),
            ("DEV", "prod-e2e"),
            ("DEV", "whoami-e2e"),
        }
        for prefix in ("07", "08", "09"):
            found = {row[1:] for row in lab.actions if row[0].startswith(prefix)}
            self.assertLessEqual(required, found, prefix)
        for prefix in ("08", "09"):
            for step in ("packages", "markers", "app3-session"):
                self.assertIn(f"{prefix}-{step}", lab.steps)
            for action in ("markers-check", "whoami-session-check"):
                self.assertIn(
                    ("DEV", action),
                    found,
                )

    def test_every_remote_action_exists(self):
        for _, _, action in scenario().actions:
            with self.subTest(action=action):
                self.assertRegex(
                    REMOTE, r"(?m)^([a-z0-9|-]*\|)?" + action + r"(\|[a-z0-9|-]*)?\)"
                )

    def test_the_report_records_what_was_expected_transferred_and_running(self):
        lab = scenario()
        found = lab.meta["whole_catalog"]
        self.assertEqual(
            found["expected"], {"tools": TOOLS, "build": "1", "components": DEMO}
        )
        self.assertEqual(found["built_sha256"], lab.files())
        self.assertEqual(found["transferred_sha256"], lab.files())
        self.assertEqual(
            found["running"], {name: [version, 1] for name, version in DEMO.items()}
        )

    def test_the_disk_use_of_installing_everything_is_in_the_report(self):
        lab = scenario()
        self.assertEqual(
            {step: (found["loads"], len(found["releases_mib"]), found["disks"][0]["highest_use_mib"])
             for step, found in lab.meta["disk_use"].items()},
            {"06-manual-admin": ("packages", len(DEMO), 3072),
             "07-manual-runtime": ("images", len(DEMO), 3072)},
        )  # fmt: skip
        for command in ("06-manual-admin", "07-manual-runtime"):
            at = lab.steps.index(command)
            self.assertEqual(
                [lab.steps[at - 1], lab.steps[at + 1]],
                [command[:3] + "disk-watch", command[:3] + "disk-use"],
            )
        self.stops("07-disk-use", "the sizes of the releases are not known",
                   lambda printed: printed.rsplit("RELEASE", 1)[0])  # fmt: skip

    def test_a_component_added_to_the_catalog_is_required_everywhere(self):
        versions = {**DEMO, "reports": "1.0.0"}
        lab = scenario(versions)
        self.assertIn("reports", lab.meta["whole_catalog"]["running"])

        def without(text):
            """An answer that says nothing of the new component."""
            return "".join(line for line in text.splitlines(True) if "reports" not in line)  # fmt: skip

        def state_without(state):
            rows = state["status"]["components"]
            rows[:] = [row for row in rows if row["name"] != "reports"]
            return state

        for step, change in (
            ("04-delivery", without),
            ("04-image", without),
            ("06-insert", without),
            ("06-manual-admin", without),
            ("06-packages", without),
            ("07-manual-runtime", without),
            ("07-installed", state_without),
        ):
            with self.subTest(step=step), self.assertRaises(Stopped) as caught:
                scenario(versions, {step: change})
            self.assertEqual(caught.exception.args[0], step)

    def test_another_product_in_the_catalog_is_refused(self):
        self.stops("03-catalog", "another product",
                   lambda text: text.replace("myproduct", "oak"))  # fmt: skip

    def test_a_wrong_build_stops_before_the_transfer(self):
        app2 = "myproduct-app2-0.5.0-1-0.5.0-1.noarch"
        line = f"RPM {'a' * 64}  "
        for change, cause in (
            # Missing, duplicate (an older version) and unexpected.
            (lambda text: re.sub(rf"RPM .*{app2}\.rpm\n", "", text), "the RPM files are"),
            (lambda text: text + line + app2.replace("0.5.0", "0.4.9") + ".rpm\n", "the RPM files are"),
            (lambda text: text + line + "stray-1-1.noarch.rpm\n", "the RPM files are"),
            (lambda text: text + line + "myproduct-tools-0.0.1-1.noarch.rpm\n", "the RPM files are"),
            # The right name on another package, another tools version, another file.
            (lambda text: text.replace(f"{app2}.rpm {app2}", f"{app2}.rpm other-1-1.noarch"), "other-1-1.noarch"),
            (lambda text: text.replace(TOOLS_PACKAGE, "myproduct-tools-0.0.1-1.noarch"), "myproduct-tools-0.0.1"),
            (lambda text: text + "PACKAGE notes.txt \n", "notes.txt"),
        ):  # fmt: skip
            self.stops("04-delivery", cause, change)

    def test_the_medium_holds_the_built_files_and_the_credentials_only(self):
        lost = "app3/credentials/lab/key"
        self.stops("04-credentials", "app3",
                   lambda text: text.replace(f"./{lost}\n", ""))  # fmt: skip
        for change, cause in (
            (lambda text: text.replace(f"CONTENT {lost} f\n", ""), lost),
            (lambda text: text + "CONTENT notes.txt f\n", "notes.txt"),
        ):
            self.stops("04-image", cause, change)

    def test_a_file_altered_on_the_way_stops_before_the_installation(self):
        digest = f"{3:064x}"
        for step in ("06-insert", "08-insert"):
            self.stops(step, "not the file DEV built: myproduct-app1",
                       lambda text: text.replace(digest, "f" * 64))  # fmt: skip

    def test_a_lost_or_extra_package_on_prod_is_found(self):
        for step in ("06-packages", "08-packages", "09-packages"):
            self.stops(step, "other packages changed: bash",
                       lambda text: text.replace(OTHERS, ""))  # fmt: skip
            self.stops(step, "the product's packages are",
                       lambda text: text + "myproduct-old-1.0.0-1 (none):1.0.0-1.noarch\n")  # fmt: skip
        self.stops("06-packages-before", "not a clean host",
                   lambda text: text + "myproduct-tools (none):0.3.1-1.noarch\n")  # fmt: skip

    def test_an_incomplete_environment_file_is_found_though_every_command_passes(self):
        def without(name):
            def change(text):
                found = json.loads(text)
                file = yaml.safe_load(found["environment"])
                file["components"].remove(name)
                return json.dumps({**found, "environment": yaml.safe_dump(file)})

            return change

        def no_settings(text):
            found = json.loads(text)
            file = dict(yaml.safe_load(found["environment"]), overrides={})
            return json.dumps({**found, "environment": yaml.safe_dump(file)})

        for change, cause in (
            (without("app2"), "does not list exactly the catalog"),
            (no_settings, "lacks the settings"),
        ):
            with self.subTest(cause=cause), self.assertRaises(Stopped) as caught:
                scenario(change={"03-catalog": change})
            step, message = caught.exception.args
            self.assertEqual(step, "07-environment-placed")
            self.assertIn(cause, message)

    def test_a_component_the_runtime_command_left_out_is_found(self):
        """It installed the others and passed."""

        def output(text):
            return "".join(line for line in text.splitlines(True) if "app2 " not in line)  # fmt: skip

        self.assertIn("PASS: myproduct completed", output(FakeLab("", DEMO).runtime_output(False)))  # fmt: skip
        self.stops("07-manual-runtime", "app2 0.5.0 was not installed", output)

        def state(answer):
            rows = answer["status"]["components"]
            rows[:] = [row for row in rows if row["name"] != "app2"]
            return answer

        self.stops("07-installed", "installed components", state)

    def test_a_component_inactive_after_the_reboot_is_found(self):
        def inactive(state):
            state["status"]["components"][4]["state"] = "inactive"
            return state

        self.stops("09-installed", "app3 is not complete and active", inactive)

    def test_a_reboot_that_changed_a_file_is_found(self):
        def changed(state):
            state["files"]["state/app3/credentials/key"] = "other"
            return state

        self.stops("09-installed", "files changed: state/app3/credentials/key", changed)

    def test_a_repeat_that_restarted_or_changed_anything_is_found(self):
        def restarted(state):
            state["units"]["help"] = "invocation-new"
            return state

        def container(state):
            state["containers"][0]["started"] = "later"
            return state

        def configuration(state):
            state["files"]["state/app1/config.yaml"] = "other"
            return state

        for change, cause in (
            (restarted, "services started again: help"),
            (container, "platform-web-web"),
            (configuration, "files changed: state/app1/config.yaml"),
        ):
            self.stops("08-nothing-changed", cause, change)
        self.stops("08-manual-admin-repeat", "a repeat installed or removed",
                   lambda text: "[OK] installed myproduct-help-0.4.3-1\n" + text)  # fmt: skip
        self.stops("08-manual-runtime-repeat", "other components were installed",
                   lambda text: "[OK] help 0.4.3 build 1 installed\n" + text)  # fmt: skip

    def test_a_repeat_that_warns_about_the_same_credentials_is_found(self):
        for change, cause in (
            (lambda text: "WARNING: x holds delivered files that app1 does not use yet\n" + text,
             "gave a warning"),
            (lambda text: text.replace("[OK] app3: the delivered", "[OK] x: the delivered"),
             "app3's delivered copies"),
        ):  # fmt: skip
            self.stops("08-manual-runtime-repeat", cause, change)

    def test_a_copy_left_behind_is_found_whatever_the_command_said(self):
        self.assertIn(("08-copies-removed", "PROD", "no-credential-copies"),
                      scenario().actions)  # fmt: skip
        check = REMOTE.split("\nno-credential-copies)\n")[1].split("\n    ;;\n")[0]
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            (root / "incoming").mkdir()
            (root / "state/app1").mkdir(parents=True)

            def run():
                script = (
                    'set -euo pipefail; sudo() { shift; "$@"; }; '
                    "install_root=$1 state=$1/state\n" + check
                )
                return subprocess.run(["bash", "-c", script, "-", folder],
                                      check=False, capture_output=True, text=True)  # fmt: skip

            self.assertEqual(run().returncode, 0)
            for left in ("incoming/app1/.key", "state/.credential-copy"):
                with self.subTest(left=left):
                    path = root / left
                    path.parent.mkdir(exist_ok=True)
                    path.write_text("secret")
                    result = run()
                    self.assertEqual(result.returncode, 1)
                    self.assertIn(left, result.stdout)
                    path.unlink()
                    if path.parent.name == "app1":
                        path.parent.rmdir()


class ScriptTests(unittest.TestCase):
    def test_the_scripts_are_valid_bash(self):
        for script in (catalog_run.inputs_script("base"), catalog_run.build_script("base"),
                       catalog_run.environment_script("ops", "myproduct")):  # fmt: skip
            checked = subprocess.run(["bash", "-n"], input=script, text=True,
                                     capture_output=True, check=False)  # fmt: skip
            self.assertEqual(checked.returncode, 0, checked.stderr)

    def test_the_build_reports_every_file_in_the_delivery(self):
        with tempfile.TemporaryDirectory() as folder:
            source = Path(folder, "base/src")
            source.mkdir(parents=True)
            (source / "build-bundle.sh").write_text(
                "#!/bin/bash\n[[ $# == 0 ]] || exit 9\nmkdir -p dist/delivery\n"
                "touch dist/delivery/{a.rpm,.old.rpm,notes.txt}\n"
            )
            (source / "build-bundle.sh").chmod(0o755)
            tools = Path(folder, "bin")
            tools.mkdir()
            (tools / "rpm").write_text('#!/bin/sh\necho "header-of-$4"\n')
            (tools / "rpm").chmod(0o755)
            result = subprocess.run(
                ["bash", "-se"], input=catalog_run.build_script("base"), cwd=folder,
                env={"PATH": f"{tools}:/usr/bin:/bin"}, text=True,
                capture_output=True, check=False)  # fmt: skip
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertRegex(result.stdout, r"RPM [0-9a-f]{64}  a\.rpm\n")
        self.assertIn("PACKAGE a.rpm header-of-a.rpm\n", result.stdout)
        self.assertIn("PACKAGE notes.txt ", result.stdout)
        with self.assertRaisesRegex(RuntimeError, r"\.old\.rpm"):
            upgrade_run.digests(result.stdout, {"a.rpm"})

    def inputs(self, folder):
        result = subprocess.run(
            [sys.executable, "-B", str(HERE / "catalog_inputs.py")],
            cwd=folder, capture_output=True, text=True, check=True)  # fmt: skip
        return json.loads(result.stdout)

    def test_the_expected_components_are_those_of_the_catalog(self):
        """Not those with a directory, and the environment file lists each of them."""
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            for name in ("web", "reports", "unlisted"):
                (root / "components" / name).mkdir(parents=True)
                (root / "components" / name / "component.yaml").write_text(
                    "version: '1.10.0'\n"
                )
            (root / "config").mkdir()
            overrides = {"identity": {"ENVIRONMENT": {"app": {"A": "@@secret:a/b@@"}}}}
            (root / "config/whoami.yaml").write_text(
                yaml.safe_dump({"components": ["web"], "overrides": overrides})
            )
            (root / "bundles.yaml").write_text(
                "product: oak\ncomponents: [web, reports]\n"
            )
            found = self.inputs(root)
        self.assertEqual(found["product"], "oak")
        self.assertEqual(found["overrides"], overrides)
        self.assertEqual(found["versions"], {"web": "1.10.0", "reports": "1.10.0"})
        self.assertEqual(
            yaml.safe_load(found["environment"]),
            {"components": ["web", "reports"], "overrides": overrides},
        )

    def test_the_demo_credentials_name_catalog_components(self):
        versions = self.inputs(HERE.parent)["versions"]
        self.assertLessEqual(set(catalog_run.CREDENTIALS), set(versions))


class OptionTests(unittest.TestCase):
    def test_the_flag_stands_alone(self):
        for extra in (["--rpm-manual"], ["--whoami"], ["--status-retry"],
                      ["--strict-fapolicyd"], ["--first-app", "app2"]):  # fmt: skip
            arguments = ["acceptance.py", "--run", "x", "--whole-catalog", *extra, "run"]  # fmt: skip
            with (
                self.subTest(extra=extra),
                mock.patch.object(sys, "argv", arguments),
                mock.patch.object(runner, "Run") as run,
                contextlib.redirect_stderr(io.StringIO()),
                self.assertRaises(SystemExit),
            ):
                runner.main()
            run.assert_not_called()

    def test_the_flag_runs_this_scenario_only(self):
        arguments = ["acceptance.py", "--run", "x", "--whole-catalog", "run"]
        with (
            mock.patch.object(sys, "argv", arguments),
            mock.patch.object(runner, "Run") as run,
            mock.patch.object(runner.os, "umask"),
        ):
            runner.main()
        self.assertIs(run.return_value.whole_catalog, True)
        lab = mock.Mock(upgrade_from=None, whole_catalog=True)
        for flag in ("renamed_product", "whoami", "rpm_manual", "install_probe", "image_layout",
                     "recovery"):  # fmt: skip
            setattr(lab, flag, False)
        with mock.patch.object(catalog_run, "execute") as execute:
            runner.Run.execute(lab)
        execute.assert_called_once_with(lab)


if __name__ == "__main__":
    unittest.main()
