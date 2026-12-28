"""Local checks of the --recovery scenario, without lab hosts."""

import contextlib
import copy
import io
import json
import os
import re
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import manual_run
import recovery_run
import upgrade_run
from test_acceptance import runner

REMOTE = Path(__file__).with_name("remote.sh").read_text()
VALUES = {"product": "myproduct"}
ROW = "required"


def host_state():
    """What recovery-state answers with identity and app1 installed."""
    files = {
        f"state/{component}/{name}": ["d-" + component + name, 32]
        for component in ("identity", "app1")
        for name in ("config.yaml", "credentials/database/password")
    }
    files["state/installed/app1"] = ["marker", 8]
    return {
        "files": files,
        "containers": {"app1-web": "c1 100", "identity-app": "c2 100"},
        "volumes": ["app1-data", "identity-data"],
        "directories": ["app1", "identity", "installed"],
    }


# What the commands print on a full disk: Podman's lines as Podman 4.9 gave them.
def podman_full(place="/var/lib/myproduct/storage/overlay-images/.tmp-1"):
    return (
        "[OK] Generated secret file /var/lib/myproduct/state/app1/credentials/a\n"
        "Error: payload does not match any of the supported image formats:\n"
        " * oci-archive: loading index: open /var/tmp/container_images_oci1/index.json: no such file or directory\n"
        f" * docker-archive: writing blob: open {place}: no space left on device\n"
        " * dir: open images.tar/manifest.json: not a directory\n"
        "ERROR: Command '['podman', 'load', '-i', 'images.tar']' returned non-zero exit status 125.\n"
        "ERROR: deploy.sh install stopped; fix what it names, then run the same command again\n"
    )


class Checks(unittest.TestCase):
    def fails(self, cause, check, *arguments, **options):
        with self.assertRaisesRegex(RuntimeError, re.escape(cause)):
            check(*arguments, **options)


class CheckTests(Checks):
    def test_every_unintended_change_is_named_without_its_content(self):
        before = host_state()
        recovery_run.check_unchanged(before, host_state())
        for cause, change in (
            ("files changed: state/installed/app1", lambda s: s["files"].pop("state/installed/app1")),
            ("files changed: state/app1/config.yaml",
             lambda s: s["files"].update({"state/app1/config.yaml": ["other", 32]})),
            ("files changed: incoming/x", lambda s: s["files"].update({"incoming/x": ["new", 1]})),
            ("new or gone: app1-web", lambda s: s["containers"].update({"app1-web": "c1 exited 100"})),
            ("new or gone: identity-app", lambda s: s["containers"].pop("identity-app")),
            ("volumes changed: app1-data", lambda s: s["volumes"].remove("app1-data")),
        ):  # fmt: skip
            now = host_state()
            change(now)
            with self.subTest(cause=cause):
                self.fails(cause, recovery_run.check_unchanged, before, now)

    def test_only_exactly_the_files_the_step_may_write_are_allowed(self):
        allowed = ["state/app1/config.yaml", "state/pending-operation.json"]
        now = host_state()
        now["files"].update({name: ["x", 1] for name in allowed})
        recovery_run.check_unchanged(host_state(), now, allowed)
        for name in ("state/app1/config.yaml.old", "state/pending-operation.json.old", "state/app1/x"):  # fmt: skip
            other = copy.deepcopy(now)
            other["files"][name] = ["x", 1]
            self.fails("files changed: " + name, recovery_run.check_unchanged,
                       host_state(), other, allowed)  # fmt: skip

    def test_only_the_products_own_temporary_names_are_left_out(self):
        for name, temporary in (
            ("incoming/app1/credentials/web/key.partial", True),
            ("state/app1/config.yaml.partial", True),
            ("state/app1/.generated-1", True),
            ("state/.pending-1", True),
            ("state/installed/.install-1", True),
            ("state/identity/credentials/signing/.pfx-1/new.key", True),
            ("config/containers/systemd/.network-1", True),
            ("state/app1/credentials/web/key.partial", False),
            ("state/app1/credentials/web/.hidden", False),
            ("incoming/app1/credentials/web/.hidden", False),
            ("config/containers/systemd/app1.kube.partial", False),
        ):
            now = host_state()
            now["files"][name] = ["x", 1]
            with self.subTest(name=name):
                if temporary:
                    recovery_run.check_unchanged(host_state(), now)
                else:
                    self.fails("files changed: " + name, recovery_run.check_unchanged,
                               host_state(), now)  # fmt: skip

    def test_a_delivered_credential_may_move_but_not_change_or_disappear(self):
        path, check = "app1/credentials/client/key", recovery_run.check_delivered_kept
        before, moved = {"files": {"incoming/" + path: ["a", 9]}}, {"files": {"state/" + path: ["a", 9]}}  # fmt: skip
        check(before, before, [path])
        check(before, moved, [path])
        for now in ({}, {"state/" + path: ["b", 9]},
                    {"incoming/" + path: ["a", 9], "state/" + path: ["b", 9]}):  # fmt: skip
            self.fails(path + " is lost or changed", check, before, {"files": now}, [path])  # fmt: skip
        self.fails(path + " was not delivered", check, {"files": {}}, moved, [path])

    def test_a_lost_unrelated_package_is_found(self):
        before = "bash (none):5-1.x86_64\nkernel (none):5-1.x86_64\nkernel (none):5-1.x86_64\n"
        recovery_run.check_same_packages(before, before)
        self.fails("packages changed: bash", recovery_run.check_same_packages,
                   before, before.split("\n", 1)[1])  # fmt: skip
        self.fails("packages changed: kernel", recovery_run.check_same_packages,
                   before, before.rsplit("kernel", 1)[0])  # fmt: skip

    def test_a_generated_file_must_be_there_and_complete(self):
        check, made = recovery_run.check_generated, recovery_run.generated("identity")
        pfx, key = (f"state/identity/credentials/{n}" for n in ("signing/signing-cert.pfx", "audit/key"))  # fmt: skip
        state = {"files": {path: ["d", size or 2600] for path, size in made.items()}}
        check(state, "identity")
        for path, size in ((key, 3), (key, 0), (pfx, 0)):
            other = copy.deepcopy(state)
            other["files"][path][1] = size
            self.fails(f"{path} is incomplete: {size}", check, other, "identity")
            del other["files"][path]
            self.fails(path + " was not made", check, other, "identity")

    def test_the_generated_secrets_are_the_ones_the_components_declare(self):
        for component, paths in recovery_run.GENERATED.items():
            text = (manual_run.ROOT / "components" / component / "config.defaults.yaml").read_text()  # fmt: skip
            declared = re.findall(
                r"path: credentials/(\S+)\n    generate:\n    - (\S+)", text
            )
            made = {"/".join(pair) for pair in declared}
            made |= set(re.findall(r"path: credentials/(\S+)\n    certificate:", text))
            self.assertEqual(made, set(paths))

    def test_deleting_one_component_leaves_nothing_of_it_and_all_of_the_others(self):
        now = host_state()
        now["files"] = {k: v for k, v in now["files"].items() if "app1" not in k}
        now["volumes"] = ["identity-data"]
        now["directories"] = ["identity", "installed"]
        check = recovery_run.check_deleted
        check(host_state(), now, "app1")
        for cause, change in (
            ("app1 still has state/app1", lambda s: s["directories"].append("app1")),
            ("app1 still has app1-data", lambda s: s["volumes"].append("app1-data")),
            ("app1 still has state/app1/x", lambda s: s["files"].update({"state/app1/x": ["x", 1]})),
            ("other data changed: identity-data", lambda s: s["volumes"].clear()),
            ("other data changed: state/identity/credentials/database/password",
             lambda s: s["files"].pop("state/identity/credentials/database/password")),
        ):  # fmt: skip
            other = copy.deepcopy(now)
            change(other)
            with self.subTest(cause=cause):
                self.fails(cause, check, host_state(), other, "app1")

    def test_exactly_the_named_packages_are_removed(self):
        done = "PASS: myproduct-admin completed"
        names = ["myproduct-app1-1.0.0-1", "myproduct-app1-1.0.0-2"]
        lines = ["[OK] removed " + name for name in names]
        recovery_run.check_removed("\n".join([*lines, done]), VALUES, names)
        for printed in (lines[:1], [*lines, "[OK] removed myproduct-help-1.0.0-1"]):
            self.fails("removed: ", recovery_run.check_removed,
                       "\n".join([*printed, done]), VALUES, names)  # fmt: skip
        self.fails("no PASS line", recovery_run.check_removed, "\n".join(lines), VALUES, names)  # fmt: skip

    def test_a_refusal_needs_exactly_its_own_row_in_the_manual(self):
        check, text = recovery_run.check_documented, manual_run.MANUAL.read_text()
        for name, (message, role, remedy) in recovery_run.ROWS.items():
            with self.subTest(name=name):
                check(name)
                row = next(line for line in text.splitlines()
                           if line[:2] == "| " and message in line.split(" | ")[0])  # fmt: skip
                # The rows beside it and text outside the table do not count.
                self.fails("the manual has 0 rows for", check, name, text.replace(row, message))  # fmt: skip
                self.fails("the manual has 2 rows for", check, name, text + "\n" + row)
                self.fails(f"the manual gives {message} to nobody", check, name,
                           text.replace(row, row.replace(f" | {role} | ", " | nobody | ")))  # fmt: skip
                self.fails("the manual's remedy for", check, name,
                           text.replace(row, row.replace(remedy, "Guess")))  # fmt: skip

    def test_a_full_disk_must_have_stopped_the_operation_the_step_is_about(self):
        packages = recovery_run.PACKAGES_FULL.format(product="myproduct")
        settings = recovery_run.SETTINGS_FULL.format(component="app1")
        images, credentials = recovery_run.IMAGES_FULL, recovery_run.CREDENTIALS_FULL
        init = "ERROR: deploy.sh init-config stopped; fix what it names\n"
        cases = {
            credentials: ["ERROR: incoming/a/credentials/k could not be copied (No space left on device). Files"],
            packages: ["ERROR: dnf --disablerepo=* failed (exit 1): At least 210MB more space needed on the /var/lib/myproduct filesystem."],
            settings: ["ERROR: [Errno 28] No space left on device\n" + init,
                       "ERROR: [Errno 28] No space left on device: '/var/lib/myproduct/state/app1/config.yaml.partial'\n" + init],
            images: [podman_full(), podman_full("write /fb32")],
        }  # fmt: skip
        for pattern in cases:
            for other, outputs in cases.items():
                for output in outputs:
                    with self.subTest(pattern=pattern, output=output):
                        self.assertEqual(bool(re.search(pattern, output)), pattern == other)  # fmt: skip
            # A full disk in one line and another failure in the next.
            for output in (
                "warning: /tmp/x: no space left on device\nERROR: other failure\nERROR: deploy.sh install stopped; fix",
                "ERROR: [Errno 28] No space left on device: '/var/lib/myproduct/state/.pending-1'\nERROR: deploy.sh install stopped; fix",
                "ERROR: dnf install failed (exit 1): At least 9MB more space needed on the / filesystem.",
                podman_full("/var/tmp/container_images_storage1"),
            ):  # fmt: skip
                self.assertNotRegex(output, pattern)


class RefusalTests(Checks):
    """Refusals with a host that answers what each test says."""

    REASON = "Platform is still required by: app1"
    COMMAND = ("uninstall", {"fill": {"<component>": "platform"}})

    def setUp(self):
        self.answers = []  # (exit status, output) of each command
        self.commands = []
        self.state = host_state()
        self.actions = []
        run = mock.Mock()
        run.step = lambda name, action: action()
        run.ssh.return_value = "bash (none):5-1.x86_64\n"
        run.guest.side_effect = self.guest
        self.run_, self.refusals = run, recovery_run.Refusals(run, VALUES)
        patcher = mock.patch.object(manual_run, "run_step", self.run_step)
        patcher.start()
        self.addCleanup(patcher.stop)

    def guest(self, role, action, **options):
        self.actions.append(action)
        return json.dumps(self.state)

    def run_step(self, run, step, values, answers=(), stop="", expect=0, **options):
        self.commands.append((step, options))
        status, output = self.answers.pop(0)
        if callable(output):
            output = output()
        if status != expect:
            raise manual_run.UnexpectedExit(f"exited {status}", output)
        return output

    def refuse(self, output=None, **options):
        self.answers.append((1, output or "ERROR: " + self.REASON))
        self.refusals.refused("first", ROW, self.REASON, self.COMMAND, **options)

    def test_the_same_command_passes_after_the_remedy(self):
        self.refuse()
        self.answers.append((0, "[OK] done"))
        checked = []
        self.refusals.recovered("again", "first", checked.append)
        self.assertEqual(self.commands, [self.COMMAND, self.COMMAND])
        self.assertEqual(checked, ["[OK] done"])
        self.refusals.finish()

    def test_a_remedy_that_repeats_the_same_refusal_is_a_loop(self):
        cause = "the documented remedy leads to the same refusal again: " + self.REASON
        for status in (0, 1, 2):
            self.refuse()
            self.answers.append((status, "ERROR: " + self.REASON))
            with self.subTest(status=status):
                self.fails(cause, self.refusals.recovered, "again", "first", mock.Mock())  # fmt: skip
            # Also when the next stop was expected, for another reason.
            self.refuse()
            self.answers.append((1, "ERROR: " + self.REASON))
            self.fails(cause, self.refusals.refused, "second", ROW, "another reason",
                       None, "first")  # fmt: skip
            self.refusals.open.clear()

    def test_another_failure_after_the_remedy_is_not_called_a_loop(self):
        self.refuse()
        self.answers.append((1, "ERROR: something else"))
        self.fails("exited 1", self.refusals.recovered, "again", "first", mock.Mock())

    def test_a_refusal_that_is_never_followed_up_fails_the_scenario(self):
        self.refuse()
        self.fails("never recovered: first", self.refusals.finish)
        with self.assertRaises(KeyError):
            self.refusals.recovered("again", "another step", mock.Mock())

    def test_a_refusal_that_is_wrong_in_itself_is_found(self):
        for cause, output in (
            ("the refusal does not say", "ERROR: other"),
            ("credential content printed", self.REASON + "\nBEGIN PRIVATE KEY"),
            (
                "a Python traceback",
                "Traceback (most recent call last):\n" + self.REASON,
            ),
            ("the refused command passed", self.REASON + "\nPASS: myproduct completed"),
        ):
            with self.subTest(cause=cause):
                self.fails(cause, self.refuse, output)

    def test_a_change_made_while_refusing_is_found(self):
        def change():
            self.state["containers"].pop("app1-web")
            return "ERROR: " + self.REASON

        self.fails("new or gone: app1-web", self.refuse, change)

        def lose_package():
            self.run_.ssh.return_value = ""
            return "ERROR: " + self.REASON

        self.state = host_state()
        self.fails("packages changed: bash", self.refuse, lose_package)

    def test_the_disk_is_free_again_before_the_state_is_read(self):
        self.refuse(disk="disk-full")
        self.assertEqual(self.actions, ["recovery-state", "disk-full", "disk-free", "recovery-state"])  # fmt: skip
        self.actions.clear()
        self.fails("the refusal does not say", self.refuse, "other", disk="disk-full")
        self.assertEqual(self.actions[-1], "disk-free")

    def test_what_an_interrupted_installation_made_is_kept_by_the_repeat(self):
        delivered = "identity/credentials/users/alice-password"
        made = recovery_run.generated("identity")
        pfx = "state/identity/credentials/signing/signing-cert.pfx"

        def begun():
            """The refused installation moves the credential and makes its own files."""
            files = self.state["files"]
            files["state/" + delivered] = files.pop("incoming/" + delivered)
            files.update({path: ["d", size or 2600] for path, size in made.items()})
            return "ERROR: " + self.REASON

        self.refusals.delivered = lambda component: [delivered]
        for cause, change in (
            ("", lambda files: None),
            ("made again: " + pfx, lambda files: files.update({pfx: ["new", 2600]})),
            ("made again: state/identity/config.yaml",
             lambda files: files.pop("state/identity/config.yaml")),
            (delivered + " is lost", lambda files: files.pop("state/" + delivered)),
            ("unfinished copies left", lambda files: files.update({"incoming/a.partial": ["x", 1]})),
        ):  # fmt: skip
            self.state = host_state()
            self.state["files"]["incoming/" + delivered] = ["secret", 9]
            self.refuse(begun, component="identity")
            change(self.state["files"])
            self.answers.append((0, ""))
            with self.subTest(cause=cause):
                context = self.assertRaisesRegex(RuntimeError, cause) if cause else contextlib.nullcontext()  # fmt: skip
                with context:
                    self.refusals.recovered("again", "first", mock.Mock(), "identity")

    def test_an_installation_that_stopped_may_not_lose_or_add_files(self):
        delivered = "app1/credentials/client/key"
        self.refusals.delivered = lambda component: [delivered]
        for cause, change in (
            (delivered + " is lost", lambda files: files.pop("incoming/" + delivered)),
            ("files changed: state/app1/x", lambda files: files.update({"state/app1/x": ["x", 1]})),
        ):  # fmt: skip
            self.state = host_state()
            self.state["files"].update({p: ["d", 32] for p in recovery_run.generated("app1")})  # fmt: skip
            self.state["files"]["incoming/" + delivered] = ["secret", 9]

            def output(change=change):
                change(self.state["files"])
                return "ERROR: " + self.REASON

            self.fails(cause, self.refuse, output, component="app1")


class RemoteTests(unittest.TestCase):
    """remote.sh's own actions on local files, with host commands stubbed."""

    def run_disk_action(self, action, available, dd="No space left on device",
                        probe="No space left on device", reserved="20971520"):  # fmt: skip
        """The action's exit status and output; available: df's answers in turn."""
        start = "own-filesystem)" if action == "own-filesystem" else "disk-full|disk-nearly-full)"  # fmt: skip
        body = REMOTE.split("\n" + start + "\n", 1)[1].split("\n    ;;\n", 1)[0]
        with tempfile.TemporaryDirectory() as directory:
            Path(directory, "answers").write_text("\n".join(map(str, available)) + "\n")
            stubs = f"""set -euo pipefail
action={action} install_root={directory}/product
mountpoint() {{ :; }}
df() {{
    [[ $1 == --output=avail ]] || return 0
    echo Avail; head -n 1 {directory}/answers; sed -i 1d {directory}/answers
}}
stat() {{ [[ $2 == %b ]] && echo {reserved} || echo "root 755"; }}
sudo() {{
    echo "sudo $*" >&2
    case "$*" in
        *" stat "*) stat -c %b;;
        *" dd "*) echo "dd: {dd}"; [[ -z "{dd}" ]];;
    esac
}}
as_product() {{ [[ $1 != env ]] || {{ echo "sh: {probe}"; [[ -z "{probe}" ]]; }}; }}
"""
            return subprocess.run(["bash", "-c", stubs + body], capture_output=True,
                                  text=True, check=False)  # fmt: skip

    def test_the_products_file_system_cannot_take_the_hosts_space(self):
        result = self.run_disk_action("own-filesystem", [12])
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        # Reserved first, and not given back by mkfs.
        self.assertRegex(result.stderr, r"fallocate -l 10G (?s:.*)mkfs\.xfs -q -K (?s:.*)mount")  # fmt: skip
        self.assertNotIn("truncate", result.stderr)
        result = self.run_disk_action("own-filesystem", [11])
        self.assertIn("FAIL: /var/lib has 11 GiB free; this needs 12", result.stdout)
        self.assertNotIn("fallocate", result.stderr)
        result = self.run_disk_action("own-filesystem", [12], reserved="100")
        self.assertIn("is not reserved in full", result.stdout)
        self.assertNotIn("mount", result.stderr)

    def test_the_disk_is_full_for_the_right_reason_and_measured(self):
        for action, available, options, cause in (
            ("disk-full", [9000, 20], {}, ""),
            ("disk-nearly-full", [9000, 32620], {}, ""),
            ("disk-full", [9000, 5000], {}, "FAIL: 5000 KiB free, not 0 to 1024"),
            ("disk-nearly-full", [9000, 20], {}, "FAIL: 20 KiB free, not 24576"),
            ("disk-full", [9000, 20], {"dd": "Permission denied"}, "the disk was not filled"),
            ("disk-full", [9000, 20], {"dd": ""}, "the disk was not filled"),
            ("disk-full", [9000, 20], {"probe": "Permission denied"}, "did not stop on a full disk"),
            ("disk-full", [9000, 20], {"probe": ""}, "did not stop on a full disk"),
        ):  # fmt: skip
            with self.subTest(action=action, cause=cause, options=options):
                result = self.run_disk_action(action, available, **options)
                self.assertEqual(result.returncode, 1 if cause else 0, result.stdout + result.stderr)  # fmt: skip
                self.assertIn(cause, result.stdout)

    def answer(self, podman):
        body = REMOTE.split("\nrecovery-state)\n", 1)[1].split("\n    ;;\n", 1)[0]
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            for name in ("state/app1", "incoming/app1", "bin"):
                (root / name).mkdir(parents=True)
            (root / "state/app1/password").write_text("synthetic-secret")
            (root / "state/app1/.generated-1").write_text("interrupted")
            (root / "incoming/app1/key").write_text("synthetic-secret")
            (root / "incoming/app1/other.partial").write_text("interrupted")
            (root / "bin/podman").write_text("#!/bin/sh\n" + podman)
            (root / "bin/podman").chmod(0o755)
            return subprocess.run(
                ["bash", "-c", 'set -euo pipefail\nas_product() { "$@"; }\n' + body],
                env=dict(os.environ, PATH=f"{root}/bin:{os.environ['PATH']}",
                         PRODUCT_ROOT=directory),
                capture_output=True, text=True, check=False,
            )  # fmt: skip

    def test_the_answer_holds_what_the_checks_read(self):
        result = self.answer(
            'case "$1 $*" in ps*State*Started*) echo "app1-web c1 running 2026-01-01 10:00";;'
            " volume*) echo app1-data;; esac\n"
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        state = json.loads(result.stdout)
        self.assertEqual(
            set(state["files"]),
            {"state/app1/password", "state/app1/.generated-1", "incoming/app1/key",
             "incoming/app1/other.partial"},
        )  # fmt: skip
        self.assertEqual(state["directories"], ["app1"])
        self.assertEqual(state["files"]["state/app1/password"][1], 16)
        self.assertEqual(
            state["containers"], {"app1-web": "c1 running 2026-01-01 10:00"}
        )
        self.assertEqual(state["volumes"], ["app1-data"])
        self.assertNotIn("synthetic-secret", result.stdout + result.stderr)

    def test_podman_that_cannot_answer_is_not_an_empty_host(self):
        result = self.answer("echo private >&2; exit 125\n")
        self.assertEqual(result.returncode, 1)
        self.assertIn("FAIL: podman ps exited with 125", result.stderr)
        self.assertNotIn("private", result.stderr)

    def test_the_scripts_are_valid_bash(self):
        for script in (recovery_run.next_build_script("base"), recovery_run.other_key_script("base"),
                       upgrade_run.credentials_script("base", "prod.lab.test", "src")):  # fmt: skip
            subprocess.run(["bash", "-n"], input=script, text=True, check=True)

    def test_the_other_key_is_a_private_key_of_its_own(self):
        with tempfile.TemporaryDirectory() as directory:
            key = Path(directory, "base/medium", recovery_run.WEB_KEY)
            key.parent.mkdir(parents=True)
            key.write_text("the supplier's")
            subprocess.run(["bash", "-c", recovery_run.other_key_script("base")],
                           cwd=directory, check=True)  # fmt: skip
            other = Path(directory, "base/other-key", recovery_run.WEB_KEY)
            self.assertIn("PRIVATE KEY", other.read_text())
            self.assertEqual(other.stat().st_mode & 0o777, 0o600)


class ScenarioTests(unittest.TestCase):
    def scenario(self, step=None, run=None):
        run = run or mock.Mock()
        run.id, run.product, run.meta = "recovery-1", "myproduct", {}
        run.cfg = {"PROD_HOST": "prod.lab.test", "PROD_IP": "192.0.2.77", "HTTPS_PORT": "9443"}  # fmt: skip
        run.operator_ssh = ["ssh"]
        names, refusals = [], {}

        def record(name, action):
            names.append(name)
            if step:
                step(name, action)

        run.step = record
        original = recovery_run.Refusals.refused

        def refused(self, name, row, reason, *arguments, **options):
            original(self, name, row, reason, *arguments, **options)
            refusals[name] = row, *self.open[name], options

        with mock.patch.object(recovery_run.Refusals, "refused", refused):
            recovery_run.execute(run)
        return names, refusals, run

    def test_every_refusal_has_a_row_in_the_manual_and_is_recovered(self):
        names, refusals, run = self.scenario()
        self.assertTrue(run.finished)
        self.assertEqual(len(names), len(set(names)))
        self.assertGreaterEqual(len(refusals), 15)
        for name, (row, *_) in refusals.items():
            with self.subTest(name=name):
                recovery_run.check_documented(row)

    def test_the_required_causes_are_covered(self):
        _, refusals, _ = self.scenario()
        reasons = " ".join(reason for _, _, _, reason, _ in refusals.values())
        for cause in ("Missing", "requires identity", "other content", "INTERRUPTED",
                      "still required by", "packages are still installed"):  # fmt: skip
            self.assertIn(cause, reasons)
        # A full disk: delivered credentials, an installation at two levels, an
        # upgrade as both roles.
        disks = {name: (command, options["disk"])
                 for name, (_, command, _, _, options) in refusals.items() if options.get("disk")}  # fmt: skip
        self.assertEqual(
            disks,
            {"07-manual-admin-disk-full": ("admin", "disk-full"),
             "08-manual-runtime-disk-nearly-full": ("runtime", "disk-nearly-full"),
             "09-manual-runtime-disk-full": ("runtime", "disk-full"),
             "12-manual-admin-disk-full": ("admin", "disk-full"),
             "12-manual-runtime-disk-full": ("runtime", "disk-full")},
        )  # fmt: skip

    def test_every_step_runs_with_the_manuals_own_commands(self):
        """Every step's own action; the host answers, and the output checks only record."""
        commands = []

        def run_step(run, step, values, answers=(), stop="", expect=0, component=None, fill=None):  # fmt: skip
            line = manual_run.command(step, values)
            for placeholder, value in (fill or {}).items():
                self.assertIn(placeholder, line)
                line = line.replace(placeholder, value)
            commands.append(line + (" " + component if component else ""))
            return ""

        with contextlib.ExitStack() as stack:
            stack.enter_context(mock.patch.object(manual_run, "run_step", run_step))
            stack.enter_context(mock.patch.object(recovery_run, "require"))
            for function in ("check_refused", "check_generated", "check_delivered_kept", "check_deleted",
                             "check_removed"):  # fmt: skip
                stack.enter_context(mock.patch.object(recovery_run, function))
            for function in ("check_image", "check_delivered", "check_inventory", "check_installed"):  # fmt: skip
                stack.enter_context(mock.patch.object(upgrade_run, function))
            stack.enter_context(mock.patch.object(upgrade_run, "credential_files", return_value={"app1/x"}))  # fmt: skip
            stack.enter_context(mock.patch.object(
                upgrade_run, "digests", lambda output, expected: dict.fromkeys(expected, "d")))  # fmt: skip
            stack.enter_context(mock.patch.object(manual_run, "image_content", return_value={}))  # fmt: skip
            for function in ("check_medium", "check_admin_first", "check_runtime",
                             "check_credentials_only", "runtime_login"):  # fmt: skip
                stack.enter_context(mock.patch.object(manual_run, function))
            answers = {"recovery-state": json.dumps(
                {"files": {}, "containers": {}, "volumes": []})}  # fmt: skip
            guests, lab = [], mock.Mock()
            lab.guest.side_effect = lambda role, action, **options: (
                guests.append((action, options)) or answers.get(action, "{}"))  # fmt: skip
            lab.ssh.return_value = ""
            self.scenario(lambda name, action: action(), lab)
        self.assertIn("sudo myproduct-admin --remove platform", commands)
        self.assertIn("myproduct --uninstall app1 --delete-data", commands)
        removal = [call.args[0] for call in lab.command.call_args_list]
        self.assertEqual(
            removal,
            [["ssh", "rm /var/lib/myproduct/incoming/platform/credentials/web/web.key"]] * 2,
        )  # fmt: skip
        for action, options in guests:
            self.assertRegex(REMOTE, r"(?m)^([a-z0-9|-]*\|)?" + action + r"(\|[a-z0-9|-]*)?\)")  # fmt: skip
            # Both answers hold digests of private files.
            if action in ("recovery-state", "upgrade-state"):
                self.assertEqual(options, {"log_stdout": False})

    def test_every_delivery_with_packages_holds_the_tools(self):
        images = {}

        def action(name, act):
            if name.startswith(("04-delivery", "04-next", "04-other-p", "04-image-")):
                act()

        def image_script(base, name, paths):
            images[name] = [path.rsplit("/", 1)[1] for path in paths]
            return ""

        with (
            mock.patch.object(upgrade_run, "digests",
                              lambda output, expected: dict.fromkeys(expected, "d")),
            mock.patch.object(upgrade_run, "check_image"),
            mock.patch.object(manual_run, "image_content", return_value={}),
            mock.patch.object(manual_run, "image_script", image_script),
        ):  # fmt: skip
            self.scenario(action)
        self.assertGreaterEqual(len(images), 7)
        for name, files in images.items():
            packages = [file for file in files if file.endswith(".rpm")]
            tools = [file for file in packages if file.startswith("myproduct-tools-")]
            self.assertEqual(len(tools), 1 if packages else 0, name)

    def test_the_refused_admin_commands_have_their_medium(self):
        names, refusals, _ = self.scenario()
        mounted = ""
        admin = {n for n, (_, step, *_) in refusals.items() if step == "admin"}
        for name in names:
            if "-insert-" in name:
                self.assertFalse(mounted, name)
                mounted = name.split("-insert-")[1]
            elif "-umount-" in name:
                self.assertEqual(name.split("-umount-")[1], mounted)
                mounted = ""
            elif name in admin or "-manual-admin" in name:
                self.assertTrue(mounted, name)
            elif "-manual-runtime" in name or "uninstall" in name:
                self.assertFalse(mounted, name)
        self.assertFalse(mounted)

    def test_a_users_data_is_checked_through_the_replacement(self):
        names, _, _ = self.scenario()
        order = ["10-persistent-before", "10-markers-create", "12-manual-runtime-upgrade",
                 "12-markers", "13-manual-admin-other-content", "13-check", "13-markers",
                 "14-only-tools", "15-manual-admin-replacement", "15-replacement-runs",
                 "15-persistent", "15-markers", "16-manual-delete-data", "16-e2e"]  # fmt: skip
        self.assertEqual(sorted(order, key=names.index), order)

    def test_the_flag_stands_alone(self):
        for extra in (["--rpm-manual"], ["--status-retry"], ["--first-app", "app2"],
                      ["--strict-fapolicyd"], ["--upgrade-from", "abc1234"]):  # fmt: skip
            arguments = ["acceptance.py", "--run", "x", "--recovery", *extra, "run"]
            with (
                self.subTest(extra=extra),
                mock.patch.object(sys, "argv", arguments),
                mock.patch.object(runner, "Run") as run,
                contextlib.redirect_stderr(io.StringIO()),
                self.assertRaises(SystemExit),
            ):
                runner.main()
            run.assert_not_called()

    def test_the_flag_starts_this_scenario(self):
        run = mock.Mock(upgrade_from=None, recovery=True)
        for flag in ("help_only", "identity_only", "platform_help_only", "renamed_product",
                     "whoami", "rpm_manual", "install_probe"):  # fmt: skip
            setattr(run, flag, False)
        with mock.patch.object(recovery_run, "execute") as execute:
            runner.Run.execute(run)
        execute.assert_called_once_with(run)


if __name__ == "__main__":
    unittest.main()
