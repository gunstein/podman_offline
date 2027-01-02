"""Local checks of the --recovery scenario, without lab hosts."""

import contextlib
import copy
import hashlib
import io
import json
import os
import re
import shlex
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import disk_use
import manual_run
import recovery_run
import upgrade_run
import yaml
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


# What the commands print on a full disk: Podman's lines as Podman 5.8.2 gave them, first
# for an image that is there already, then while a layer is unpacked.
def podman_full(place="/var/lib/myproduct/storage/overlay-images/4b44/.tmp-1", line=""):
    line = (
        line
        or f"committing the finished image: saving big data: write {place}: no space left on device"
    )
    source = "/var/lib/myproduct/releases/myproduct-app1-1.2.3-1/images:docker.io/library/postgres:17"
    return (
        "[OK] Generated secret file /var/lib/myproduct/state/app1/credentials/a\n"
        'time="2027-01-01T17:01:51Z" level=error msg="Rolling back transaction: cannot rollback - no transaction is active"\n'
        f"Error: unable to perform copy: unable to copy from source oci:{source}: {line}\n"
        "ERROR: Could not load image docker.io/library/postgres:17. Correct what Podman's error above says, then run the same command again\n"
        "ERROR: deploy.sh install stopped; do what the ERROR above says. If it names no other command, run the same command again\n"
    )


UNPACKING_FULL = podman_full(
    line='writing blob: adding layer with blob "sha256:bc1b"/""/"sha256:5b11": unpacking failed (error: exit status 1; '
    "output: write /usr/lib/gconv/libJIS.so: no space left on device)\nexhausting input failed (error: write "
    "/var/lib/myproduct/storage/overlay-layers/tmp/temp-dir-1/0-addition: no space left on device)"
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
            ("state/installed/.install-1", True),
            ("state/identity/credentials/signing/.pfx-1/new.key", True),
            ("state/uninstalled/.record-1", True),
            ("state/identity/credentials/signing/.pfx-backup", False),
            ("state/routes/.record-test", False),
            ("state/app1/.install-1", False),
            ("state/routes/.install-1", False),
            ("state/clients/.install-1", False),
            ("state/apis/.install-1", False),
            ("state/apis/app1/.install-1", False),
            ("state/app1/files/.install-1", True),
            ("state/.install-1", True),
            ("state/app1/credentials/.install-1", False),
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
                # One that was there may not disappear, whatever its name.
                self.fails("files changed: " + name, recovery_run.check_unchanged,
                           now, host_state())  # fmt: skip

    def test_one_of_a_containers_volumes_without_a_name_may_not_disappear(self):
        # Both go by the container's name, so only their number shows it.
        name = "identity-app (anonymous)"
        before, now = host_state(), host_state()
        before["volumes"] += [name, name]
        now["volumes"] += [name]
        recovery_run.check_unchanged(before, before)
        self.fails("volumes changed: " + name, recovery_run.check_unchanged, before, now)  # fmt: skip
        for state in (before, now):
            state["files"] = {
                k: v for k, v in state["files"].items() if "app1" not in k
            }
            state["volumes"] = [v for v in state["volumes"] if "app1" not in v]
            state["directories"] = ["identity", "installed"]
        recovery_run.check_deleted(before, before, "app1")
        self.fails("other data changed: " + name, recovery_run.check_deleted, before, now, "app1")  # fmt: skip

    def test_a_component_directory_is_new_or_gone_only_where_the_step_makes_one(self):
        check, now = recovery_run.check_unchanged, host_state()
        now["directories"].append("app10")
        for allowed in ([], ["state/app1/config.yaml"], ["state/app1/"]):
            self.fails("files changed: state/app10/", check, host_state(), now, allowed)
        for allowed in (["state/app10/"], ["state/app10/config.yaml"]):
            check(host_state(), now, allowed)
        self.fails("files changed: state/app10/", check, now, host_state())
        # The directory alone does not allow files in it.
        now["files"]["state/app10/x"] = ["x", 1]
        self.fails("files changed: state/app10/x", check, host_state(), now, ["state/app10/"])  # fmt: skip

    def test_after_the_repeat_a_delivered_credential_is_in_state_alone(self):
        path, check = "app1/credentials/client/key", recovery_run.check_delivered_moved
        both = {"incoming/" + path: ["a", 9], "state/" + path: ["a", 9]}
        moved = {"state/" + path: ["a", 9]}
        for before in (both, moved):
            check({"files": before}, {"files": moved}, [path])
            for now in (both, {"incoming/" + path: ["a", 9]}):
                self.fails("not moved to state/: " + path, check, {"files": before},
                           {"files": now}, [path])  # fmt: skip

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
        self.fails("state/identity/config.yaml was not made", check, state, "identity")
        state["files"]["state/identity/config.yaml"] = ["d", 9]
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
        # The volumes without a name of its containers went with them.
        before = host_state()
        before["volumes"].append("app1-todo-seed-database (anonymous)")
        check(before, now, "app1")
        for name in ("identity-app (anonymous)", "abc2"):
            before["volumes"] = [*host_state()["volumes"], name]
            self.fails("other data changed: " + name, check, before, now, "app1")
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

    def test_an_uninstall_that_stopped_has_kept_what_it_needs(self):
        def state(change=lambda s: None):
            now = host_state()
            del now["containers"]["app1-web"]
            now["files"].update({"state/pending-operation.json": ["p", 9], **{
                f"config/containers/systemd/myproduct-app1.{kind}": ["u", 9] for kind in ("kube", "yaml")}})  # fmt: skip
            change(now)
            return now

        def check(now):
            recovery_run.check_stopped(host_state(), now, "myproduct", "app1")

        check(state())
        for cause, change in (
            ("still there: app1-web", lambda s: s["containers"].update({"app1-web": "x"})),
            ("its unit files are removed too early",
             lambda s: s["files"].pop("config/containers/systemd/myproduct-app1.kube")),
            ("no uninstall is unfinished",
             lambda s: s["files"].pop("state/pending-operation.json")),
            ("data changed: app1-data", lambda s: s["volumes"].remove("app1-data")),
        ):  # fmt: skip
            with self.subTest(cause=cause):
                self.fails(cause, check, state(change))

    def test_an_installation_that_is_given_up_leaves_its_data_and_its_version(self):
        def state(change=lambda s: None):
            now = host_state()
            del now["containers"]["app1-web"], now["files"]["state/installed/app1"]
            record = hashlib.sha256(b"1.0.0\n3\n").hexdigest()
            now["files"]["state/uninstalled/app1"] = [record, 8]
            change(now)
            return now

        def check(now):
            before = host_state()
            before["volumes"].append("app1-todo-seed-database (anonymous)")
            recovery_run.check_given_up(before, now, "myproduct", "app1", "1.0.0", "3")

        check(state())
        for path in ("config/containers/systemd/myproduct-app1.kube", "state/installed/app1",
                     "state/metadata/app1.json", "state/environment/app1.json", "state/routes/app1.conf",
                     "state/clients/app1/client.json", "state/apis/app1/api.json",
                     "state/pending-operation.json"):  # fmt: skip
            with self.subTest(path=path):
                self.fails("app1 still has " + path, check,
                           state(lambda s, path=path: s["files"].update({path: ["x", 1]})))  # fmt: skip
        password = "state/app1/credentials/database/password"
        for cause, change in (
            ("app1 still has app1-web", lambda s: s["containers"].update({"app1-web": "x"})),
            ("data changed: " + password, lambda s: s["files"].pop(password)),
            ("data changed: " + password, lambda s: s["files"].update({password: ["new", 32]})),
            ("data changed: app1-data", lambda s: s["volumes"].remove("app1-data")),
            ("data changed: identity-data", lambda s: s["volumes"].remove("identity-data")),
            ("does not name 1.0.0 build 3", lambda s: s["files"].pop("state/uninstalled/app1")),
            ("does not name 1.0.0 build 3",
             lambda s: s["files"].update({"state/uninstalled/app1": ["older", 8]})),
        ):  # fmt: skip
            with self.subTest(cause=cause):
                self.fails(cause, check, state(change))

    def test_app1_must_have_stopped_on_its_own_unit(self):
        stopped = "ERROR: deploy.sh install stopped; do what the ERROR above says. If it names no other command, run the same command again"
        unit = "ERROR: Command '['systemctl', '--user', 'restart', 'myproduct-{}.service']' returned non-zero exit status 1."
        for lines, expected in (
            ([unit.format("app1"), stopped], True),
            (["ERROR: myproduct-app1.service is active, but after 150s these containers are not", stopped], True),
            ([unit.format("platform"), stopped], False),
            # The correction itself was tried, before the platform it needs.
            (["ERROR: platform version does not satisfy dependency for app1", stopped], False),
            ([unit.format("app1")], False),
        ):  # fmt: skip
            with self.subTest(lines=lines):
                self.assertEqual(recovery_run.app1_not_started("\n".join(lines), VALUES), expected)  # fmt: skip

    def test_a_reboot_may_change_no_file(self):
        check, before = recovery_run.check_still_unfinished, host_state()
        before["files"]["state/pending-operation.json"] = ["p", 9]
        now = copy.deepcopy(before)
        now["containers"].clear()  # They have started again, or not yet.
        check(before, now)
        for path in ("state/pending-operation.json", "state/app1/config.yaml"):
            other = copy.deepcopy(now)
            del other["files"][path]
            self.fails("files changed: " + path, check, before, other)

    def test_exactly_the_expected_installation_is_unfinished(self):
        pending = {"operation": "install", "component": "app1", "product": "myproduct",
                   "version": "1.0.0", "build": "5"}  # fmt: skip
        kube = "config/containers/systemd/myproduct-app1.kube"

        def check(change=lambda s: None, earlier="4"):
            state = host_state()
            state["pending"] = dict(pending)
            state["installed"] = {"app1": ["1.0.0", "4"]} if earlier else {}
            change(state)
            recovery_run.check_unfinished(state, "myproduct", "app1", "1.0.0", "5", earlier)  # fmt: skip

        check()
        check(earlier=None)
        check(lambda s: s["files"].update({kube: ["u", 9]}))  # The earlier build's.
        for name, other in (("operation", "uninstall"), ("component", "help"),
                            ("product", "other"), ("version", "1.0.1"), ("build", "4")):  # fmt: skip
            with self.subTest(name=name):
                self.fails("has another " + name, check,
                           lambda s, name=name, other=other: s["pending"].update({name: other}))  # fmt: skip
        for cause, change, earlier in (
            ("stopped too early", lambda s: s.update(pending=None), "4"),
            ("the completed version is None", lambda s: s["installed"].clear(), "4"),
            ("the completed version is ['1.0.0', '5']",
             lambda s: s["installed"].update(app1=["1.0.0", "5"]), "4"),
            ("the completed version is ['1.0.0', '4']",
             lambda s: s["installed"].update(app1=["1.0.0", "4"]), None),
            ("stopped too late: " + kube, lambda s: s["files"].update({kube: ["u", 9]}), None),
        ):  # fmt: skip
            with self.subTest(cause=cause):
                self.fails(cause, check, change, earlier)

    def test_the_crash_must_be_that_of_the_app_container_alone(self):
        stopped = "\nERROR: deploy.sh install stopped; do what the ERROR above says. If it names no other command, run the same command again"
        active = "ERROR: myproduct-app1.service is active, but after 150s these containers are not running and healthy: {}. Troubleshoot: journalctl --user -u myproduct-app1.service and podman logs <container>"
        unhealthy = "ERROR: Container {0} is unhealthy. Troubleshoot: journalctl --user -u myproduct-app1.service and podman logs {0}"
        for line, expected in (
            (active.format("app1-todo-backend (running/starting)"), True),
            (active.format("app1-todo-backend (exited)"), True),
            (unhealthy.format("app1-todo-backend"), True),
            (active.format("app1-todo-backend (missing)"), False),
            (active.format("app1-postgres-postgres (missing), app1-todo-backend (exited)"), False),
            (active.format("app1-todo-backend (exited), app1-todo-frontend (exited)"), False),
            (unhealthy.format("app1-todo-frontend"), False),
            ("ERROR: myproduct-app1.service and app1-todo-backend: another failure", False),
            ("ERROR: Command '['systemctl', '--user', 'restart', 'myproduct-app1.service']' returned", False),
        ):  # fmt: skip
            with self.subTest(line=line):
                self.assertEqual(recovery_run.app1_crashed(line + stopped, VALUES), expected)  # fmt: skip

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
        for name, (messages, role, remedies) in recovery_run.ROWS.items():
            with self.subTest(name=name):
                check(name)
                message = messages[0]
                row = next(line for line in text.splitlines()
                           if line[:2] == "| " and message in line.split(" | ")[0])  # fmt: skip
                # The rows beside it and text outside the table do not count.
                self.fails("the manual has 0 rows for", check, name, text.replace(row, message))  # fmt: skip
                self.fails("the manual has 2 rows for", check, name, text + "\n" + row)
                self.fails(f"the manual gives {message} to nobody", check, name,
                           text.replace(row, row.replace(f" | {role} | ", " | nobody | ")))  # fmt: skip
                for part in messages[1:]:
                    self.fails(f"the manual's row for {message} lacks {part}", check, name,
                               text.replace(row, row.replace(part, "Other")))  # fmt: skip
                for part in remedies:
                    self.fails(f"the manual's remedy for {message} is not {part}", check, name,
                               text.replace(row, row.replace(part, "Guess")))  # fmt: skip

    def test_a_full_disk_must_have_stopped_the_operation_the_step_is_about(self):
        settings = "ERROR: [Errno 28] No space left on device{}\nERROR: deploy.sh init-config stopped; do"
        packages = "ERROR: dnf --disablerepo=* failed (exit 1): At least 210MB more space needed on the {} filesystem."
        cases = {
            recovery_run.packages_full: [packages.format("/var/lib/myproduct")],
            recovery_run.app1_settings_full: [
                settings.format(""),
                settings.format(": '/var/lib/myproduct/state/app1'"),
                settings.format(": '/var/lib/myproduct/state/app1/config.yaml.partial'")],
            recovery_run.images_full: [
                podman_full(),
                UNPACKING_FULL,
                podman_full(line="processing tar file(write /tmp/in-the-image: no space left on device): exit status 1"),
                podman_full(line='unpacking failed (error: exit status 1; output: write /usr/lib/libapt-pkg.so.6: no space left on device)'),
                podman_full(line="unpacking failed (error: exit status 1; output: open /var/lib/myproduct/storage/overlay/a/diff: no space left on device)"),
                podman_full(line="exhausting input failed (error: write /var/lib/myproduct/storage/tmp/0-addition: no space left on device)"),
                podman_full(line="writing blob: no space left on device")],
        }  # fmt: skip
        others = (
            settings.format(": '/var/lib/myproduct/state/app10/config.yaml.partial'"),
            "ERROR: [Errno 28] No space left on device: '/var/lib/myproduct/state/.install-1'\nERROR: deploy.sh install stopped; do",
            packages.format("/"),
            # Another file system under the same directory.
            packages.format("/var/lib/another"),
            packages.format("/var/lib/myproduct2"),
            settings.format(": '/var/lib/another/state/app1/config.yaml.partial'"),
            podman_full("/var/lib/another/storage/x"),
            podman_full("/var/lib/myproduct2/storage/x"),
            packages.format("/var/lib/myproduct") + "\nERROR: another failure",
            # Another file system, and a warning before Podman's error for another cause.
            podman_full("/var/tmp/container_images_storage1"),
            podman_full("/run/user/1001/containers/x"),
            # While unpacking, but in another container storage than the product's.
            podman_full(line="unpacking failed (error: exit status 1; output: open /var/lib/another/storage/overlay/a/diff: no space left on device)"),
            podman_full(line="processing tar file(write /var/lib/containers/storage/tmp/x: no space left on device): exit status 1"),
            "WARN[0000] cache: no space left on device\n" + podman_full(line="writing blob: open /x: permission denied"),
            podman_full().replace("Error: unable", "unable"),
            podman_full().replace("ERROR: Could not load", "ERROR: Could not find"),
        )  # fmt: skip
        for reason in cases:
            for other, outputs in cases.items():
                for output in outputs:
                    with self.subTest(reason=reason.__name__, output=output):
                        self.assertEqual(reason(output, VALUES), reason == other)
            for output in others:
                with self.subTest(reason=reason.__name__, output=output):
                    self.assertFalse(reason(output, VALUES))
        self.fails("the refusal does not say: loading an image stopped on", recovery_run.check_refused,
                   others[0], VALUES, recovery_run.images_full)  # fmt: skip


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

    def test_the_runtime_command_warned_before_its_disk_was_full(self):
        warning = ("WARNING: the disk with /var/lib/myproduct/storage has 0.0 GiB free, and about "
                   "0.4 GiB may be needed there. If this command stops\n")  # fmt: skip
        command = ("runtime", {})
        for printed, count in (
            ("", 0),
            (warning * 2, 2),
            (warning.replace("/var/lib/myproduct/storage", "/var/tmp"), 0),
            (warning.replace("myproduct/", "myproduct2/"), 0),
        ):
            self.answers.append((1, printed + "ERROR: " + self.REASON))
            with self.subTest(printed=printed):
                self.fails(f"{count} warnings about the disk, not 1", self.refusals.refused,
                           "first", ROW, self.REASON, command, disk="disk-full")  # fmt: skip
        self.answers.append((1, warning + "ERROR: " + self.REASON))
        self.refusals.refused("first", ROW, self.REASON, command, disk="disk-full")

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
             lambda files: files.update({"state/identity/config.yaml": ["new", 9]})),
            ("state/identity/config.yaml was not made",
             lambda files: files.pop("state/identity/config.yaml")),
            ("not moved to state/: " + delivered,
             lambda files: files.update({"incoming/" + delivered: ["secret", 9]})),
            (delivered + " is lost", lambda files: files.pop("state/" + delivered)),
            ("unfinished copies left", lambda files: files.update({"incoming/a.partial": ["x", 1]})),
            ("unfinished copies left",
             lambda files: files.update({"state/apis/ledger/.install-x": ["x", 1]})),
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
        start = "disk-full|disk-nearly-full)" if action.endswith("full") else action + ")"  # fmt: skip
        body = REMOTE.split("\n" + start + "\n", 1)[1].split("\n    ;;\n", 1)[0]
        with tempfile.TemporaryDirectory() as directory:
            Path(directory, "answers").write_text("\n".join(map(str, available)) + "\n")
            stubs = f"""set -euo pipefail
action={action} install_root={directory}/product
mountpoint() {{ :; }}
df() {{
    [[ $1 == --output=avail ]] || return 0
    # A unit that rounds up may not decide.
    [[ $2 != -B1G ]] || return 1
    echo Avail; head -n 1 {directory}/answers; sed -i 1d {directory}/answers
}}
stat() {{ [[ $2 == %b ]] && echo {reserved} || echo "root 755"; }}
sudo() {{
    echo "sudo $*" >&2
    case "$*" in
        *" stat "*) stat -c %b;;
        *" tee "*) cat >/dev/null;;
        *" dd "*) echo "dd: {dd}"; [[ -z "{dd}" ]];;
    esac
}}
as_product() {{ [[ $1 != env ]] || {{ echo "sh: {probe}"; [[ -z "{probe}" ]]; }}; }}
"""
            return subprocess.run(["bash", "-c", stubs + body], capture_output=True,
                                  text=True, check=False)  # fmt: skip

    def test_the_products_file_system_cannot_take_the_hosts_space(self):
        gib = 1 << 30
        result = self.run_disk_action("own-filesystem", [12 * gib, 2 * gib])
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        # Reserved first, and not given back by mkfs.
        self.assertRegex(result.stderr, r"fallocate -l 10G (?s:.*)mkfs\.xfs -q -K (?s:.*)systemctl start")  # fmt: skip
        self.assertNotIn("truncate", result.stderr)
        # df rounds up in larger units: one block too little is too little.
        result = self.run_disk_action("own-filesystem", [12 * gib - 4096])
        self.assertIn("bytes free; this needs 12 GiB", result.stdout)
        self.assertNotIn("fallocate", result.stderr)
        for available, reserved, cause in (
            ([12 * gib, 2 * gib], "100", "is not reserved in full"),
            ([12 * gib, gib], "20971520", "has only 1073741824 bytes left"),
        ):
            result = self.run_disk_action("own-filesystem", available, reserved=reserved)  # fmt: skip
            self.assertIn(cause, result.stdout)
            self.assertNotIn("mount", result.stderr)

    def test_the_space_is_measured_in_bytes_after_it_is_freed(self):
        self.assertEqual(self.run_disk_action("disk-free", [1 << 30]).returncode, 0)
        result = self.run_disk_action("disk-free", [(1 << 30) - 4096])
        self.assertIn("FAIL: only 1073737728 bytes free again", result.stdout)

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

    def test_the_packages_have_room_but_not_their_images_too(self):
        body = REMOTE.split("\ndisk-low)\n", 1)[1].split("\n    ;;\n", 1)[0]
        with tempfile.TemporaryDirectory() as directory:
            medium = Path(directory)
            for name in ("tools", "help-1.0.0-1", "app1-1.0.0-1"):
                (medium / f"myproduct-{name}.rpm").touch()

            def run(size, free):
                stubs = f"""set -euo pipefail
product_name=myproduct install_root=/product
mountpoint() {{ :; }}
rpm() {{ {size}; }}
df() {{ echo Avail; echo {free}; }}
sudo() {{ echo "sudo $*" >&2; }}
"""
                return subprocess.run(
                    ["bash", "-c", stubs + body.replace("/mnt/", directory + "/")],
                    capture_output=True, text=True, check=False)  # fmt: skip

            # Two releases of 200 MiB; the tools do not count.
            result = run("echo 209715200", 9000)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertIn("fallocate -l 8400M /product/lab-fill", result.stderr)
            self.assertIn("FAIL: only 600 MiB free", run("echo 209715200", 600).stdout)
            self.assertNotIn("fallocate", run("false", 9000).stderr)
            for name in ("help-1.0.0-1", "app1-1.0.0-1"):
                (medium / f"myproduct-{name}.rpm").unlink()
            self.assertIn("holds no release", run("echo 1", 9000).stdout)

    def answer(self, podman):
        body = REMOTE.split("\nrecovery-state)\n", 1)[1].split("\n    ;;\n", 1)[0]
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            for name in ("state/app1", "state/installed", "incoming/app1", "bin"):
                (root / name).mkdir(parents=True)
            (root / "state/installed/app1").write_text("1.0.0\n4\n")
            (root / "state/installed/.install-1").write_text("interrupted")
            (root / "state/pending-operation.json").write_text(json.dumps(
                {"operation": "install", "component": "app1", "product": "myproduct",
                 "version": "1.0.0", "build": 5, "owners": ["owner-name"]}))  # fmt: skip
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
            " ps*volume=abc1*) echo app1-todo-seed-database;; ps*volume=*) ;;"
            ' volume*Anonymous*) printf "false app1-data\\ntrue abc1\\ntrue abc2\\n";; esac\n'
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        state = json.loads(result.stdout)
        self.assertEqual(
            set(state["files"]),
            {"state/app1/password", "state/app1/.generated-1", "incoming/app1/key",
             "incoming/app1/other.partial", "state/installed/app1", "state/installed/.install-1",
             "state/pending-operation.json"},
        )  # fmt: skip
        self.assertNotIn("owner-name", result.stdout)
        self.assertCountEqual(state["directories"], ["app1", "installed"])
        self.assertEqual(state["installed"], {"app1": ["1.0.0", "4"]})
        self.assertEqual(
            state["pending"],
            {"operation": "install", "component": "app1", "product": "myproduct",
             "version": "1.0.0", "build": "5"},
        )  # fmt: skip
        self.assertEqual(state["files"]["state/app1/password"][1], 16)
        self.assertEqual(
            state["containers"], {"app1-web": "c1 running 2026-01-01 10:00"}
        )
        # One without a name goes by its container; one nobody uses keeps its own.
        self.assertEqual(
            state["volumes"],
            ["abc2", "app1-data", "app1-todo-seed-database (anonymous)"],
        )
        self.assertNotIn("synthetic-secret", result.stdout + result.stderr)

    def test_podman_that_cannot_answer_is_not_an_empty_host(self):
        result = self.answer("echo private >&2; exit 125\n")
        self.assertEqual(result.returncode, 1)
        self.assertIn("FAIL: podman ps exited with 125", result.stderr)
        self.assertNotIn("private", result.stderr)

    def test_the_scripts_are_valid_bash(self):
        build = recovery_run.app1_build_script
        for script in (build("base", "next", "2"), build("base", "broken", "3", recovery_run.BROKEN_EDIT),
                       recovery_run.fixed_script("base", "1.0.1"), recovery_run.other_key_script("base"),
                       upgrade_run.credentials_script("base", "prod.lab.test", "src")):  # fmt: skip
            subprocess.run(["bash", "-n"], input=script, text=True, check=True)

    def changed_manifest(self, folder, build, edit):
        """app1's manifest before and after the edit, as the lab's script makes it."""
        with tempfile.TemporaryDirectory() as directory:
            source = Path(directory, "base/src")
            manifest = Path("components/app1/manifests/60-todo.yaml")
            (source / manifest).parent.mkdir(parents=True)
            original = (manual_run.ROOT / manifest).read_text()
            (source / manifest).write_text(original)
            (source / "build-bundle.sh").write_text(
                '#!/bin/sh\necho "built $*"\nmkdir -p dist/delivery\ntouch dist/delivery/a.rpm\n'
            )
            (source / "build-bundle.sh").chmod(0o755)
            git = ["git", "-C", str(source), "-c", "user.name=t", "-c", "user.email=t@example.invalid"]  # fmt: skip
            for arguments in (["init", "-q"], ["add", "."], ["commit", "-q", "-m", "source"]):  # fmt: skip
                subprocess.run([*git, *arguments], check=True)
            script = recovery_run.app1_build_script("base", folder, build, edit)
            result = subprocess.run(["bash", "-c", script], cwd=directory,
                                    capture_output=True, text=True, check=True)  # fmt: skip
            self.assertIn("built app1 --build " + build, result.stdout)
            changed = Path(directory, "base", folder, manifest).read_text()
        return yaml.safe_load(original), yaml.safe_load(changed)

    def test_the_releases_that_fail_differ_only_in_one_command(self):
        before, after = self.changed_manifest("broken", "3", recovery_run.BROKEN_EDIT)
        first = after["spec"]["initContainers"][0]
        self.assertEqual(first["name"], "prepare-database")
        self.assertEqual(first["command"], ["python", "-c", "raise SystemExit(3)"])
        first["command"] = before["spec"]["initContainers"][0]["command"]
        self.assertEqual(after, before)
        before, after = self.changed_manifest("crashing", "5", recovery_run.CRASHING_EDIT)  # fmt: skip
        backend = after["spec"]["containers"][0]
        self.assertEqual(backend["name"], "backend")
        self.assertEqual(backend.pop("command"),
                         ["python", "-c", "import time; time.sleep(3); raise SystemExit(4)"])  # fmt: skip
        self.assertEqual(after, before)
        before, after = self.changed_manifest("corrected", "6", "")
        self.assertEqual(after, before)

    def failed_start(self, state="activating auto-restart exit-code", backend="created",
                     listed="p1 app1-todo", load="loaded"):  # fmt: skip
        """app1-failed-start's status and output, without its waits."""
        body = REMOTE.split("\napp1-failed-start)\n", 1)[1].split("\n    ;;\n", 1)[0]
        active, sub, result = state.split()
        shown = (
            f"LoadState={load}\\nActiveState={active}\\nSubState={sub}\\n"
            f"Result={result}\\nNRestarts=7\\n"
        )
        rows = [
            {"Names": ["app1-todo-prepare-database"], "Pod": "p1", "State": "exited", "ExitCode": 3},
            {"Names": ["app1-todo-backend"], "Pod": "p1", "State": backend, "ExitCode": 0},
            {"Names": ["identity-app"], "Pod": "p9", "State": "running", "ExitCode": 0},
        ]  # fmt: skip
        with tempfile.TemporaryDirectory() as directory:
            for name, script in (
                ("systemctl", f"printf '{shown}'"),
                ("podman", f"case $1 in pod) echo '{listed}'; echo 'p9 identity-app';; *) echo '{json.dumps(rows)}';; esac"),
            ):  # fmt: skip
                Path(directory, name).write_text("#!/bin/sh\n" + script + "\n")
                Path(directory, name).chmod(0o755)
            return subprocess.run(
                ["bash", "-c", 'set -euo pipefail\nproduct_name=myproduct\nas_product() { "$@"; }\n'
                 + body.replace("time.sleep(0.5)", "pass").replace("range(40)", "range(3)")],
                env=dict(os.environ, PATH=f"{directory}:{os.environ['PATH']}"),
                capture_output=True, text=True, check=False,
            )  # fmt: skip

    def test_a_failed_start_is_recorded_as_systemd_and_podman_see_it(self):
        result = self.failed_start()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(
            json.loads(result.stdout),
            {"unit_states": {"loaded activating auto-restart exit-code": 3}, "restarts": 7,
             "pods": ["app1-todo"], "init_exit_codes": [3], "podman_answers": 3},
        )  # fmt: skip
        for cause, options in (
            ("app1 runs; its start did not fail", {"backend": "running"}),
            ("podman pod ps does not show a pod of app1", {"listed": "p2 app1-other"}),
            ("systemd has not loaded app1's unit", {"load": "not-found"}),
        ):
            with self.subTest(cause=cause):
                result = self.failed_start(**options)
                self.assertEqual(result.returncode, 1)
                self.assertIn("FAIL: " + cause, result.stderr)

    def backend_crashes(self, restarts=3, events="", status=0):
        """app1-backend-crashes' status and output, without its waits."""
        body = REMOTE.split("\napp1-backend-crashes)\n", 1)[1].split("\n    ;;\n", 1)[0]
        rows = json.dumps([{"Id": "c1", "RestartCount": restarts}])
        with tempfile.TemporaryDirectory() as directory:
            podman = Path(directory, "podman")
            podman.write_text(
                f"#!/bin/sh\ncase \"$*\" in container*) echo '{rows}';;\n"
                f"*container=c1*died*) echo '{events}'; exit {status};; *) exit 2;; esac\n"
            )
            podman.chmod(0o755)
            return subprocess.run(
                ["bash", "-c", 'as_product() { "$@"; }\n'
                 + body.replace("time.sleep(1)", "pass").replace("range(120)", "range(2)")],
                env=dict(os.environ, PATH=f"{directory}:{os.environ['PATH']}"),
                capture_output=True, text=True, check=False,
            )  # fmt: skip

    def test_the_backend_must_have_started_and_ended_again(self):
        died = json.dumps({"Name": "app1-todo-backend", "ContainerExitCode": 4})
        for options, codes in (
            ({"events": died + "\n" + died}, [4]),
            ({"events": "", "status": 125}, []),  # The account cannot read them.
        ):
            result = self.backend_crashes(**options)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(json.loads(result.stdout), {"restarts": 3, "exit_codes": codes})  # fmt: skip
        result = self.backend_crashes(restarts=0)
        self.assertIn("FAIL: app1-todo-backend was never restarted", result.stderr)
        result = self.backend_crashes(events=died.replace("4}", "137}"))
        self.assertIn("ended with 137, not 4", result.stderr)

    def unfinished_boot(self, mounted=0):
        body = REMOTE.split("\napp1-unfinished-boot)\n", 1)[1].split("\n    ;;\n", 1)[0]
        waiter = REMOTE.split("\nwait_boot_service() {\n", 1)[1].split("\n}\n", 1)[0]
        stubs = f"""set -euo pipefail
product_name=myproduct install_root=/product
mountpoint() {{ return {mounted}; }}
installed_components() {{ printf 'app1\\nhelp\\nplatform\\n'; }}
user_service() {{
    case "$*" in
        *app1*) [[ $1 == show ]] || return 9; printf 'LoadState=loaded\\nActiveState=deactivating\\n';;
        *) echo "asked $2" >&2; echo active;;
    esac
}}
wait_boot_service() {{
{waiter}
}}
"""
        return subprocess.run(["bash", "-c", stubs + body], capture_output=True,
                              text=True, check=False)  # fmt: skip

    def test_after_the_reboot_only_the_others_must_be_active(self):
        result = self.unfinished_boot()
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual(result.stdout.splitlines()[-1], "ActiveState=deactivating LoadState=loaded")  # fmt: skip
        for name in ("help", "platform"):
            self.assertIn(f"asked myproduct-{name}.service", result.stderr)
        self.assertIn("FAIL: /product is not mounted", self.unfinished_boot(mounted=1).stdout)  # fmt: skip

    def test_the_planted_pod_is_the_one_the_refusal_must_name(self):
        for action, line in (("app1-leave-pod", f"--name {recovery_run.LEFT_POD} "),
                             ("app1-remove-pod", f"rm {recovery_run.LEFT_POD} ")):  # fmt: skip
            body = REMOTE.split(f"\n{action})\n", 1)[1].split("\n    ;;\n", 1)[0]
            self.assertIn(line, body)

    def certificates_in_use(self, served="installed", keys=(("AQA", "AQAB"),)):
        """remote.sh's action; the key in state/ has modulus 256 and exponent 65537."""
        body = REMOTE.split("\ncertificates-in-use)\n", 1)[1].split("\n    ;;\n", 1)[0]
        stubs = """set -euo pipefail
prod_ip=192.0.2.77 port=9443 prod_host=prod.lab.test state=/state
as_product() { echo installed; }
openssl() {
    if [[ $1 == s_client ]]; then echo "$served"; return; fi
    read -r name
    if [[ $* == *-modulus* ]]; then printf '   Exponent: 65537 (0x10001)\nModulus=0100\n'; elif [[ $name ]]; then echo "Fingerprint=$name"; fi
}
curl() { echo "$keys"; }
"""
        answer = json.dumps({"keys": [{"n": n, "e": e} for n, e in keys]})
        given = f"served={shlex.quote(served)} keys={shlex.quote(answer)}\n"
        return subprocess.run(["bash", "-c", given + stubs + body],
                              capture_output=True, text=True, check=False)  # fmt: skip

    def test_the_certificates_used_must_be_the_installed_ones(self):
        result = self.certificates_in_use()
        self.assertEqual((result.returncode, result.stdout.count("PASS")), (0, 2), result.stderr)  # fmt: skip
        result = self.certificates_in_use("another")
        self.assertEqual(result.returncode, 1)
        self.assertIn("FAIL: another HTTPS certificate is served", result.stdout)
        self.assertNotEqual(self.certificates_in_use("").returncode, 0)
        right = ("AQA", "AQAB")
        for keys in ((), (("AQE", "AQAB"),), (("AQA", "Aw"),), (right, ("AQE", "AQAB")), (right, right)):  # fmt: skip
            with self.subTest(keys=keys):
                result = self.certificates_in_use(keys=keys)
                self.assertEqual(result.returncode, 1)
                self.assertIn("FAIL: Identity does not sign with exactly", result.stderr)  # fmt: skip

    def test_a_new_certificate_that_is_not_new_stops_the_lab(self):
        """The script's own check, with a generator that makes the files given."""
        script = recovery_run.new_certificates_script("base", "prod.lab.test")
        check = "for file in" + script.split("\nfor file in", 1)[1].split("\n(cd new", 1)[0]  # fmt: skip
        with tempfile.TemporaryDirectory() as directory:
            for path in recovery_run.certificates():
                for tree in ("new", "medium"):
                    file = Path(directory, tree, path)
                    file.parent.mkdir(parents=True, exist_ok=True)
                    file.write_text(tree)

            def run():
                return subprocess.run(["bash", "-c", "set -euo pipefail\n" + check],
                                      cwd=directory, capture_output=True, text=True, check=False)  # fmt: skip

            Path(
                directory, "medium/identity/credentials/signing/signing-cert.pfx"
            ).unlink()
            self.assertEqual(run().returncode, 0, run().stderr)
            same = "platform/credentials/web/web.crt"  # The first of all.
            Path(directory, "new", same).write_text("medium")
            result = run()
            self.assertEqual((result.returncode, result.stderr), (1, f"FAIL: {same} is not new\n"))  # fmt: skip
            Path(directory, "medium", same).unlink()
            self.assertIn("there is no earlier " + same, run().stderr)

    def test_a_replacement_takes_the_new_files_and_no_other(self):
        paths = recovery_run.certificates("platform")
        key = "state/app1/credentials/todo/todo-client.key"
        other = "state/identity/credentials/identity-db/password"
        before = {"files": {other: "kept", key: "kept"}}
        now = {"files": {other: "kept", key: "kept"}}
        for path in paths:
            before["files"] |= {"state/" + path: "old " + path, "incoming/" + path: "new " + path}  # fmt: skip
            now["files"] |= {"state/" + path: "new " + path,
                             "state/platform/old/" + path.rsplit("/", 1)[1]: "old " + path}  # fmt: skip
        recovery_run.check_replaced(before, now, "platform")
        for change, cause in (
            ({"state/" + paths[0]: "old " + paths[0]}, "was not replaced"),
            ({"state/platform/old/web.key": "lost"}, "was not kept aside"),
            ({other: "made again"}, "other credentials changed: " + other),
            ({key: "lost"}, "other credentials changed: " + key),
            ({"incoming/" + paths[1]: "new"}, "left in incoming/"),
        ):
            with self.subTest(cause=cause), self.assertRaisesRegex(RuntimeError, cause):
                recovery_run.check_replaced(before, {"files": now["files"] | change}, "platform")  # fmt: skip

    def test_a_restarted_app_shows_nothing_about_the_new_signing_key(self):
        before = {"files": {}, "containers": {"app1-todo-backend": "abc running 1"}}
        now = {"files": {}, "containers": dict(before["containers"])}
        for path in recovery_run.certificates("identity"):
            before["files"] |= {"state/" + path: "old", "incoming/" + path: "new"}
            now["files"] |= {"state/" + path: "new",
                             "state/identity/old/" + path.rsplit("/", 1)[1]: "old"}  # fmt: skip
        recovery_run.check_replaced(before, now, "identity")
        now["containers"]["app1-todo-backend"] = "abc running 2"
        with self.assertRaisesRegex(RuntimeError, "app1 backend was restarted"):
            recovery_run.check_replaced(before, now, "identity")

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
        reasons = " ".join(recovery_run.shown(reason) for _, _, _, reason, _ in refusals.values())  # fmt: skip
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

    def test_the_file_that_was_not_copied_must_be_one_of_the_delivery(self):
        def action(name, act):
            if name == "04-credentials":
                act()

        path = "platform/credentials/web/web.key"
        with mock.patch.object(upgrade_run, "credential_files", return_value={path}):
            _, refusals, _ = self.scenario(action)
        reason = refusals["07-manual-admin-disk-full"][3]
        line = "ERROR: incoming/{} could not be copied (No space left on device). Files"
        found = [reason(text, VALUES) for text in (
            line.format(path),
            line.format("other/credentials/key"),
            "WARNING: " + line.format(path)[7:] + "\nERROR: another failure",
            line.format(path) + "\nERROR: another failure",
        )]  # fmt: skip
        self.assertEqual(found, [True, False, False, False])

    def test_little_room_warns_once_the_packages_are_to_be_installed(self):
        outputs = {}

        def step(name, action):
            if name.startswith("06-manual-admin"):
                with (
                    mock.patch.object(manual_run, "run_step", lambda *a, **k: outputs[name]),
                    mock.patch.object(manual_run, "check_admin_first"),
                    mock.patch.object(manual_run, "check_admin_repeat"),
                ):  # fmt: skip
                    action()

        warning = (
            "WARNING: the disk with /var/lib/myproduct has 1.0 GiB free, and about 2\n"
        )
        outputs.update({"06-manual-admin": warning * 2, "06-manual-admin-repeat": ""})
        names, _, _ = self.scenario(step)
        first = names.index("06-disk-low")
        self.assertEqual(names[first : first + 4], ["06-disk-low", "06-manual-admin",
                         "06-manual-admin-repeat", "06-disk-free"])  # fmt: skip
        for name, wrong, cause in (
            ("06-manual-admin", warning, "1 warnings about the disk, not 2"),
            ("06-manual-admin-repeat", warning, "1 warnings about the disk, not 0"),
        ):
            with (
                self.subTest(name=name),
                mock.patch.dict(outputs, {name: wrong}),
                self.assertRaisesRegex(RuntimeError, cause),
            ):
                self.scenario(step)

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
            for function in ("check_refused", "check_generated", "check_delivered_kept",
                             "check_delivered_moved", "check_deleted",
                             "check_removed", "check_stopped", "check_given_up",
                             "check_unfinished", "check_still_unfinished", "check_replaced"):  # fmt: skip
                stack.enter_context(mock.patch.object(recovery_run, function))
            for function in ("check_image", "check_delivered", "check_inventory", "check_installed"):  # fmt: skip
                stack.enter_context(mock.patch.object(upgrade_run, function))
            stack.enter_context(mock.patch.object(upgrade_run, "credential_files", return_value={"app1/x"}))  # fmt: skip
            stack.enter_context(mock.patch.object(
                upgrade_run, "digests", lambda output, expected: dict.fromkeys(expected, "d")))  # fmt: skip
            stack.enter_context(mock.patch.object(manual_run, "image_content", return_value={}))  # fmt: skip
            for function in ("check_medium", "check_admin_first", "check_runtime",
                             "check_admin_repeat", "check_credentials_only", "runtime_login"):  # fmt: skip
                stack.enter_context(mock.patch.object(manual_run, function))
            stack.enter_context(mock.patch.object(disk_use, "record"))
            answers = {"recovery-state": json.dumps(
                {"files": {}, "directories": [], "containers": {}, "volumes": []})}  # fmt: skip
            guests, lab = [], mock.Mock()
            lab.guest.side_effect = lambda role, action, **options: (
                guests.append((action, options)) or answers.get(action, "{}"))  # fmt: skip
            lab.ssh.return_value = ""
            self.scenario(lambda name, action: action(), lab)
        self.assertIn("sudo myproduct-admin --remove platform", commands)
        self.assertIn("myproduct --uninstall app1 --delete-data", commands)
        removal = [call.args[0] for call in lab.command.call_args_list]
        self.assertEqual(
            removal[:2],
            [["ssh", "rm /var/lib/myproduct/incoming/platform/credentials/web/web.key"]] * 2,
        )  # fmt: skip
        typed = [command for _, command in removal[2:]]
        self.assertIn("openssl x509 -noout -enddate", typed[0])
        self.assertEqual(typed[-2:], [
            ("cd /var/lib/myproduct/state/identity &&\nmkdir -m 700 old &&\n"
             "mv credentials/signing/signing-cert.pfx credentials/signing/pfx-password old/"),
            "rm -r /var/lib/myproduct/state/identity/old",
        ])  # fmt: skip
        self.assertEqual(len(typed), 1 + 2 * len(recovery_run.CERTIFICATES))
        for action, options in guests:
            self.assertRegex(REMOTE, r"(?m)^([a-z0-9|-]*\|)?" + action + r"(\|[a-z0-9|-]*)?\)")  # fmt: skip
            # Both answers hold digests of private files.
            if action in ("recovery-state", "upgrade-state"):
                self.assertEqual(options, {"log_stdout": False})

    def test_every_delivery_with_packages_holds_the_tools(self):
        images = {}

        def action(name, act):
            if name.startswith(("04-delivery", "04-next", "04-other-p", "04-broken", "04-fixed", "04-crash", "04-corr", "04-image-")):  # fmt: skip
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
            tools = [file for file in packages if file == "myproduct-tools.rpm"]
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

    def test_the_release_that_never_starts_is_given_up_before_its_correction(self):
        names, _, _ = self.scenario()
        order = ["17-markers-create", "17-persistent-before", "17-state-before",
                 "17-manual-admin-broken", "17-manual-runtime-never-starts", "17-failed-start",
                 "17-manual-admin-fixed", "17-manual-runtime-still-blocked", "17-leave-pod",
                 "17-manual-uninstall-pod-left", "17-remove-pod", "17-manual-uninstall-app1",
                 "17-manual-runtime-platform", "17-manual-runtime-app1", "17-installed",
                 "17-persistent", "17-markers"]  # fmt: skip
        self.assertEqual(sorted(order, key=names.index), order)

    def test_the_host_restarts_in_an_unfinished_upgrade_and_first_installation(self):
        names, _, _ = self.scenario()
        order = ["17-markers", "18-manual-admin-crashing", "18-manual-runtime-crashes",
                 "18-backend-crashes", "18-state-before", "18-launch-audit", "18-reboot",
                 "18-others-started", "18-still-unfinished", "18-backend-crashes-again",
                 "18-manual-admin-corrected", "18-manual-runtime-corrected", "18-installed", "18-markers",
                 "19-manual-delete-data", "19-manual-admin-credentials", "19-manual-runtime-interrupted",
                 "19-state-before", "19-launch-audit", "19-reboot", "19-others-started", "19-still-unfinished", "19-manual-uninstall-app1",
                 "19-manual-runtime-app1", "19-installed", "19-e2e", "21-launch-audit"]  # fmt: skip
        self.assertEqual(sorted(order, key=names.index), order)

    def test_each_certificate_is_refused_moved_and_then_replaced(self):
        names, _, _ = self.scenario()
        order = ["20-certificates-in-use", "20-manual-admin-certificates"]
        for component in ("platform", "app1", "identity"):
            order += [f"20-manual-runtime-{component}-differs", f"20-manual-move-{component}",
                      f"20-manual-runtime-{component}", f"20-certificates-in-use-{component}",
                      f"20-{component}-e2e", f"20-replaced-{component}",
                      f"20-manual-delete-{component}", f"20-deleted-{component}"]  # fmt: skip
        order.append("21-launch-audit")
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
                     "whoami", "rpm_manual", "install_probe", "image_layout"):  # fmt: skip
            setattr(run, flag, False)
        with mock.patch.object(recovery_run, "execute") as execute:
            runner.Run.execute(run)
        execute.assert_called_once_with(run)


if __name__ == "__main__":
    unittest.main()
