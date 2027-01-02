"""Local checks of the --rpm-manual scenario, without lab hosts.

The mapping from manual steps to the lab, the pseudo-terminal driver, the
output checks and the host-state checks in remote.sh each have a negative
case that fails for exactly the defect they report.
"""

import contextlib
import io
import json
import os
import re
import shlex
import socket
import subprocess
import sys
import tempfile
import time
import types
import typing
import unittest
from pathlib import Path
from unittest import mock

import manual_run
import removal_probe
import yaml
from test_acceptance import runner

CONTENT = "c0c0c0c0c0c0"  # the content ID in a release's name
REMOTE = Path(__file__).with_name("remote.sh").read_text()
ROOT = Path(__file__).resolve().parents[1]
VALUES = {
    "delivery": "/srv/delivery",
    "account": "myproduct-ops",
    "host": "prod.lab.test",
    "ip": "192.0.2.77",
    "port": "9443",
    "product": "myproduct",
}


class DemoVersionTests(unittest.TestCase):
    """The controller reads the demo's versions without PyYAML."""

    def test_the_line_reader_agrees_with_yaml_for_every_demo_component(self):
        for path in sorted((ROOT / "components").glob("*/component.yaml")):
            with self.subTest(component=path.parent.name):
                declared = yaml.safe_load(path.read_text())["version"]
                self.assertEqual(manual_run.demo_version(path.parent.name), declared)

    def test_another_form_is_refused_clearly(self):
        with tempfile.TemporaryDirectory() as directory:
            component = Path(directory) / "components/web"
            component.mkdir(parents=True)
            with mock.patch.object(manual_run, "ROOT", Path(directory)):
                for text in (
                    "version: 1.2.3\n",
                    "version: '01.2.3'\n",
                    "version: '1.2.3-rc.01'\n",
                    "version: '1.2.3'\n'version': '1.2.4'\n",
                    "version: '1.2.3'\nversion: '1.2.4'\n",
                    "version: '@@$WEB_VERSION@@'\n",
                    "images:\n  WEB_IMAGE: web:1\n",
                    "  version: '1.2.3'\n",
                ):
                    with self.subTest(text=text):
                        (component / "component.yaml").write_text(text)
                        with self.assertRaisesRegex(
                            RuntimeError, "must hold exactly one line version"
                        ):
                            manual_run.demo_version("web")
                (component / "component.yaml").write_text(
                    "# web\nversion: '1.2.3-rc.4'\n\nimages:\n  WEB_IMAGE: web:1\n"
                )
                self.assertEqual(manual_run.demo_version("web"), "1.2.3-rc.4")


class MappingTests(unittest.TestCase):
    def test_every_manual_step_has_one_lab_mapping(self):
        self.assertEqual(set(manual_run.blocks()), set(manual_run.STEPS))
        manual = manual_run.MANUAL.read_text()
        added = manual + "\n<!-- operator: new-step -->\n```sh\nmyproduct\n```\n"
        with self.assertRaisesRegex(ValueError, "Manual step IDs changed"):
            manual_run.blocks(added)
        removed = manual.replace("<!-- operator: umount -->\n", "")
        with self.assertRaisesRegex(ValueError, "Manual step IDs changed"):
            manual_run.blocks(removed)

    def test_only_the_example_values_are_replaced(self):
        self.assertEqual(set(manual_run.examples()), set(manual_run.EXAMPLE))
        self.assertEqual(
            manual_run.command("tools", VALUES),
            "sudo dnf --disablerepo='*' install /srv/delivery/myproduct-tools.rpm",
        )
        self.assertEqual(
            manual_run.command("tools-copy", dict(VALUES, product="cedar")),
            "sudo dnf --disablerepo='*' install ./cedar-tools.rpm",
        )
        self.assertEqual(
            manual_run.command("admin-copy", VALUES), "sudo myproduct-admin ."
        )
        self.assertEqual(
            manual_run.command("tools-exception", VALUES),
            "sudo dnf --disablerepo='*' --setopt=localpkg_gpgcheck=0 install "
            "/srv/delivery/myproduct-tools.rpm",
        )
        self.assertEqual(
            manual_run.command("credentials-scp", VALUES),
            "scp -r platform myproduct-ops@prod.lab.test:/var/lib/myproduct/incoming/",
        )
        self.assertEqual(
            manual_run.command("admin", VALUES), "sudo myproduct-admin /srv/delivery"
        )
        with self.assertRaisesRegex(ValueError, "substituted, not executed"):
            manual_run.command("mount", VALUES)

    def test_a_changed_example_table_stops_the_scenario(self):
        changed = manual_run.MANUAL.read_text().replace(
            "| `produser` |", "| `opsuser` |"
        )
        with (
            mock.patch.object(
                manual_run, "examples", return_value=manual_run.examples(changed)
            ),
            self.assertRaisesRegex(ValueError, "example values changed"),
        ):
            manual_run.substitute("myproduct", VALUES)


class DriverTests(unittest.TestCase):
    """The pseudo-terminal driver, run locally against a scripted command."""

    def drive(self, command, answers=(), stop=""):
        script = manual_run.driver_script(command, answers, stop).replace(
            "IDLE = 30", "IDLE = 1"
        )
        return subprocess.run(
            ["bash", "-c", script],
            capture_output=True,
            text=True,
            timeout=60,
            check=False,
        )

    def test_answers_are_typed_only_at_their_prompts(self):
        result = self.drive(
            'read -r -p "Runtime account (an account): " a; read -r -p "HTTPS port [8443]: " p;'
            ' echo "got $a/${p:-default}"',
            [["Runtime account", "ops"], ["HTTPS port", ""]],
        )
        self.assertEqual(result.returncode, 0, result.stdout)
        self.assertIn("got ops/default", result.stdout)

    def test_the_exit_status_is_the_commands(self):
        self.assertEqual(self.drive("echo stop; exit 7").returncode, 7)

    def test_an_unexpected_prompt_fails(self):
        result = self.drive('read -r -p "Something else: " a; echo "$a"')
        self.assertEqual(result.returncode, 3)
        self.assertIn("FAIL: unexpected prompt: Something else:", result.stdout)

    def test_a_prompt_that_never_comes_fails(self):
        result = self.drive("echo done", [["Public address", "https://x"]])
        self.assertEqual(result.returncode, 3)
        self.assertIn("FAIL: prompt not shown: Public address", result.stdout)

    def test_an_earlier_mention_of_the_question_is_not_the_prompt(self):
        result = self.drive(
            'echo "Runtime account already checked"; read -r -p "Different question: " a',
            [["Runtime account", "ops"]],
        )
        self.assertEqual(result.returncode, 3, result.stdout)
        self.assertIn("FAIL: unexpected prompt: Different question:", result.stdout)
        self.assertNotIn("ops", result.stdout.replace("Runtime account", ""))

    def test_the_terminal_closes_when_the_product_has_recorded_an_installation(self):
        # The product's own writes, in its order, then what must not be reached.
        install = """
import sys, time
from pathlib import Path
from deployment import common, deploy, registrations
common.STATE = Path(sys.argv[1])
descriptor = {"name": "app1", "product": "myproduct", "version": "1.0.0", "build": 6}
print("[OK] Loaded image one", flush=True)
time.sleep(0.05)
registrations.begin_install("app1", descriptor)
deploy.write_installed_metadata(descriptor)
time.sleep(0.05)
Path(sys.argv[1], "too-late").touch()
time.sleep(30)
"""
        with tempfile.TemporaryDirectory() as directory:
            record = Path(directory, "pending-operation.json")
            line = f"PYTHONPATH={manual_run.ROOT} {sys.executable} -c {shlex.quote(install)} {directory}"
            result = self.drive(line, stop=str(record))
            self.assertEqual(result.returncode, 129, result.stdout + result.stderr)
            self.assertIn(f"INTERRUPTED: terminal closed after {record} was written", result.stdout)  # fmt: skip
            self.assertEqual(json.loads(record.read_text())["build"], 6)
            self.assertFalse(Path(directory, "too-late").exists())

    def test_other_prompt_forms_and_a_prompt_after_the_last_answer_fail(self):
        for command in (
            'read -r -p "Proceed? " a',
            'read -r -p "Proceed [y/N] " a',
            'read -r -p "Runtime account: " a; read -r -p "One more: " b',
        ):
            with self.subTest(command=command):
                result = self.drive(command, [["Runtime account", "ops"]])
                self.assertEqual(result.returncode, 3, result.stdout)
                self.assertIn("FAIL: unexpected prompt", result.stdout)

    def test_a_question_split_over_two_writes_is_answered(self):
        result = self.drive(
            'printf "Runtime "; sleep 0.3; read -r -p "account: " a; echo "got $a"',
            [["Runtime account", "ops"]],
        )
        self.assertEqual(result.returncode, 0, result.stdout)
        self.assertIn("got ops", result.stdout)

    def test_a_command_ignoring_the_closed_terminal_is_killed(self):
        with tempfile.TemporaryDirectory() as directory:
            marker = Path(directory) / "survived"
            # The shell dies on HUP; its child ignores HUP and TERM and would
            # still write the marker.
            result = self.drive(
                f"(trap '' HUP TERM; sleep 2; touch {marker}) & "
                "echo '[OK] validated help;'; wait",
                stop="[OK] validated help;",
            )
            self.assertEqual(result.returncode, 129, result.stdout)
            time.sleep(3)
            self.assertFalse(marker.exists())

    def test_a_command_the_closed_terminal_did_not_end_is_no_interruption(self):
        for command in ("trap '' HUP; echo READY; exit 0", "trap '' HUP; echo READY; exit 1",
                        "trap 'exit 1' HUP; echo READY; sleep 3 & wait"):  # fmt: skip
            with self.subTest(command=command):
                result = self.drive(command, stop="READY")
                self.assertEqual(result.returncode, 3, result.stdout)
                self.assertIn("FAIL: closing the terminal did not end", result.stdout)
                self.assertNotIn("INTERRUPTED", result.stdout)

    def test_the_terminal_closes_after_the_stop_text(self):
        with tempfile.TemporaryDirectory() as directory:
            marker = Path(directory) / "survived"
            result = self.drive(
                f'echo "[OK] validated help;"; sleep 3; touch "{marker}"',
                stop="[OK] validated help;",
            )
            self.assertEqual(result.returncode, 129)
            self.assertIn(
                "INTERRUPTED: terminal closed after [OK] validated help;", result.stdout
            )
            self.assertFalse(marker.exists())


ADMIN_FIRST = """[OK] preflight
[OK] myproduct-tools 0.3.1 is installed
[OK] installed myproduct-help-0.4.13-1
[OK] installed myproduct-platform-0.4.14-1
[OK] myproduct-ops can run myproduct-help-0.4.13-1
[OK] myproduct-ops can run myproduct-platform-0.4.14-1
[OK] next: log in as myproduct-ops (at the console, or ssh myproduct-ops@<server>) and run myproduct
PASS: myproduct-admin completed
"""
ADMIN_REPEAT = """[OK] preflight
[OK] myproduct-help-0.4.13-1 0.4.13 build 1 is installed
[OK] myproduct-platform-0.4.14-1 0.4.14 build 1 is installed
PASS: myproduct-admin completed
"""
STATUS = """COMPONENT VERSION BUILD UNIT STATE INSTALLATION
platform 0.4.14 1 myproduct-platform.service active installed
help 0.4.13 1 myproduct-help.service active installed
Product: myproduct
Pending: none
"""
RUNTIME = (
    "[OK] platform 0.4.14 build 1 installed\n[OK] help 0.4.13 build 1 installed\n"
    + STATUS
    + "PASS: myproduct completed\n"
)
BOTH = {"platform": "0.4.14", "help": "0.4.13"}


class OutputCheckTests(unittest.TestCase):
    def fails(self, check, *arguments):
        with self.assertRaises(RuntimeError) as caught:
            check(*arguments)
        return str(caught.exception)

    def test_admin_first_run(self):
        both = {"platform": "0.4.14", "help": "0.4.13"}
        manual_run.check_admin_first(ADMIN_FIRST, VALUES, both)
        for output, cause in (
            (ADMIN_FIRST.replace("[OK] installed myproduct-help-0.4.13-1\n", ""), "help was not installed"),
            (ADMIN_FIRST.replace("can run myproduct-platform", "cannot run myproduct-platform"),
             "cannot run platform"),
            (ADMIN_FIRST.replace(" and run myproduct", ""), "next line differs"),
            (ADMIN_FIRST.replace("installed myproduct-help-0.4.13-1", "installed myproduct-help-0.4.12-1"),
             "help was not installed"),
            (ADMIN_FIRST.replace("PASS: myproduct-admin completed\n", ""), "no PASS line"),
        ):  # fmt: skip
            with self.subTest(cause=cause):
                self.assertIn(
                    cause,
                    self.fails(manual_run.check_admin_first, output, VALUES, both),
                )

    def test_a_taken_port_is_the_only_reason_to_stop(self):
        port = ("- HTTPS port 9443 is used by another program (sudo ss -ltnp 'sport = :9443' "
                "shows it); the system administrator asks its owner to free the port")  # fmt: skip
        stop = ("ERROR: Preflight stopped before any component or server setting was "
                f"changed:\n{port}\n")  # fmt: skip
        manual_run.check_port_stop(stop, VALUES)
        for output, cause in (
            (stop.replace("ERROR: Preflight", "Pre"), "no preflight stop"),
            (stop.replace(port, "- Account x does not exist"), "does not name the port alone"),
            (stop + "- SELinux is off\n", "does not name the port alone"),
            (stop.replace("9443", "8443"), "does not name the port alone"),
            (stop + "[OK] installed myproduct-help-0.4.14-1\n", "installed before the stop"),
        ):  # fmt: skip
            with self.subTest(cause=cause):
                self.assertIn(
                    cause, self.fails(manual_run.check_port_stop, output, VALUES)
                )

    def test_a_program_on_one_address_is_warned_about_twice(self):
        warning = "WARNING: another program uses port 9443 on 127.0.0.1 (sudo ss ...)\n"
        manual_run.check_port_warning(warning + "[OK] preflight\n" + warning, VALUES)
        for output, count in (
            ("[OK] preflight\n", 0),
            (warning, 1),
            (warning * 3, 3),
            (warning + warning.replace("127.0.0.1", "every IPv6 address"), 1),
        ):
            with self.subTest(output=output):
                self.assertIn(
                    f"{count} warnings about the port, not 2",
                    self.fails(manual_run.check_port_warning, output, VALUES),
                )

    def test_admin_repeat_installs_nothing(self):
        both = {"platform": "0.4.14", "help": "0.4.13"}
        manual_run.check_admin_repeat(ADMIN_REPEAT, VALUES, both)
        for output, cause in (
            (ADMIN_REPEAT + "[OK] installed myproduct-help-0.4.14-1\n", "installed or removed"),
            (ADMIN_REPEAT.replace("myproduct-help-0.4.13-1 0.4.13 build 1 is installed", "x"),
             "help 0.4.13 is not reported"),
            (ADMIN_REPEAT.replace("myproduct-help-0.4.13-1 0.4.13", "myproduct-help-0.4.12-1 0.4.12"),
             "help 0.4.13 is not reported"),
        ):  # fmt: skip
            with self.subTest(cause=cause):
                self.assertIn(
                    cause,
                    self.fails(manual_run.check_admin_repeat, output, VALUES, both),
                )

    def test_runtime_runs(self):
        installed = {"platform": "0.4.14", "help": "0.4.13"}
        asked = "Public address (https://<host name>:<port>) [x]: y\n" + RUNTIME
        manual_run.check_runtime(asked, VALUES, installed, BOTH, asked=True)
        repeat = STATUS + "PASS: myproduct completed\n"
        manual_run.check_runtime(repeat, VALUES, {}, BOTH)
        for output, expected, status, cause in (
            (RUNTIME, {}, BOTH, "other components were installed"),
            # An unexpected reinstall of a prerelease is still an install.
            ("[OK] help 0.4.14-rc.2 build 42 installed\n" + repeat, {}, BOTH,
             "other components were installed"),
            (RUNTIME, {"help": "0.4.14"}, BOTH, "help 0.4.14 was not installed"),
            # The right build does not excuse another build of the same component.
            ("[OK] help 0.4.13 build 2 installed\n" + RUNTIME, installed, BOTH,
             "other components were installed"),
            (RUNTIME.replace("Pending: none", "Pending: install help"), installed, BOTH,
             "pending work"),
            (RUNTIME.replace("Pending: none\n", ""), installed, BOTH, "pending work"),
            (RUNTIME.replace("Pending: none", "Pending: none\nPending: none"), installed,
             BOTH, "pending work"),
            (RUNTIME.replace("Pending: none", "Pending: none\nPending: install help"),
             installed, BOTH, "pending work"),
            (RUNTIME.replace("Pending: none", "Pending: install help\nPending: none"),
             installed, BOTH, "pending work"),
            (asked, installed, BOTH, "prompts were not as expected"),
            # The status table must show exactly the expected rows, active and installed.
            (RUNTIME.replace("platform 0.4.14 1 myproduct-platform.service active installed\n", ""),
             installed, BOTH, "status rows"),
            (RUNTIME.replace("help 0.4.13 1 myproduct-help.service active", "help 0.4.13 1 myproduct-help.service failed"),
             installed, BOTH, "status rows"),
            (RUNTIME.replace("help 0.4.13 1 myproduct-help.service", "help 0.4.12 1 myproduct-help.service"),
             installed, BOTH, "status rows"),
            (RUNTIME.replace("Product: myproduct", "Product: oak"), installed, BOTH, "another product"),
            (RUNTIME, installed, dict(BOTH, app1="0.1.0"), "status rows"),
            ("".join(line + "\n" for line in RUNTIME.splitlines() if "COMPONENT" not in line),
             installed, BOTH, "no status table"),
        ):  # fmt: skip
            with self.subTest(cause=cause):
                self.assertIn(
                    cause,
                    self.fails(
                        manual_run.check_runtime, output, VALUES, expected, status
                    ),
                )

    def test_an_uninstalled_component_is_named_only_when_expected(self):
        # As printed on the lab once help was uninstalled.
        output = (
            "COMPONENT VERSION BUILD UNIT STATE INSTALLATION\n"
            "platform 0.4.14 1 myproduct-platform.service active installed\n"
            "Uninstalled: help\nProduct: myproduct\nPending: none\n"
            "PASS: myproduct completed\n"
        )
        status = {"platform": "0.4.14"}

        def check(text, name):
            manual_run.check_runtime(text, VALUES, {}, status, uninstalled=name)

        check(output, "help")
        for text, name in (
            (output, ""),
            (output.replace("Uninstalled: help\n", ""), "help"),
            (output.replace("Uninstalled: help", "Uninstalled: help, app1"), "help"),
        ):
            with self.subTest(text=text, name=name):
                self.assertIn("uninstalled components: ", self.fails(check, text, name))

    def test_missing_credential_stop(self):
        stop = (
            "ERROR: Missing /var/lib/myproduct/state/platform/credentials/web (SECRET_FILES)\n"
            "ERROR: deploy.sh install stopped; do what the ERROR above says. If it names no other command, run the same command again\n"
        )
        manual_run.check_runtime_missing_credential(stop, VALUES)
        other = stop.replace("credentials/web", "images/images.tar")
        self.assertIn(
            "does not name the missing web credentials",
            self.fails(manual_run.check_runtime_missing_credential, other, VALUES),
        )

    def test_credentials_never_print_contents(self):
        files = ["platform/credentials/web/web.key"]
        where = (
            "[OK] credentials are in /var/lib/myproduct/incoming for myproduct-ops\n"
        )
        copied = "[OK] incoming/platform/credentials/web/web.key\n" + where
        manual_run.check_credentials(copied, VALUES, files)
        kept = (
            "[OK] incoming/platform/credentials/web/web.key is already there\n" + where
        )
        manual_run.check_credentials(kept, VALUES, files, True)
        self.assertIn(
            "no line for",
            self.fails(manual_run.check_credentials, copied, VALUES, files, True),
        )
        self.assertIn("naming where", self.fails(
            manual_run.check_credentials, copied.replace(where, ""), VALUES, files))  # fmt: skip
        printed = copied + "-----BEGIN PRIVATE KEY-----\n"
        self.assertIn(
            "content printed",
            self.fails(manual_run.check_credentials, printed, VALUES, files),
        )

    def test_credentials_only_delivery_installs_nothing(self):
        files = ["platform/credentials/web/web.key"]
        output = (
            "[OK] incoming/platform/credentials/web/web.key is already there\n"
            "[OK] credentials are in /var/lib/myproduct/incoming for myproduct-ops\n"
            "PASS: myproduct-admin completed\n"
        )
        manual_run.check_credentials_only(output, VALUES, files, True)
        self.assertIn("no line for", self.fails(
            manual_run.check_credentials_only, output, VALUES, files, False))  # fmt: skip
        for extra in ("[OK] installed myproduct-help-0.4.14-1\n",
                      "[OK] removed myproduct-help-0.4.13-1\n",
                      "[OK] next: log in as myproduct-ops\n",
                      "[OK] preflight\n", "HOST-PHASE: preflight\n"):  # fmt: skip
            with self.subTest(extra=extra):
                self.assertIn("installed, removed, checked or prepared", self.fails(
                    manual_run.check_credentials_only, extra + output, VALUES, files, True))  # fmt: skip
        self.assertIn("no PASS line", self.fails(
            manual_run.check_credentials_only, output.replace("PASS", "FAIL"), VALUES, files, True))  # fmt: skip

    def test_upgrade_retire_tools_and_journal(self):
        upgrade = (
            "[OK] installed myproduct-help-0.4.14-1\n"
            "[OK] myproduct-help-0.4.13-1 kept: help 0.4.13 build 1 is the installed version\n"
        )
        manual_run.check_admin_upgrade(upgrade, VALUES, "0.4.14", "0.4.13")
        self.assertIn("was not kept", self.fails(
            manual_run.check_admin_upgrade, upgrade.replace(" kept:", " x:"), VALUES, "0.4.14", "0.4.13"))  # fmt: skip
        retire = (
            "[OK] removed myproduct-help-0.4.13-1, which myproduct-ops no longer uses\n"
        )
        manual_run.check_admin_retire(retire, VALUES, "0.4.13")
        self.assertIn(
            "was not removed",
            self.fails(manual_run.check_admin_retire, "", VALUES, "0.4.13"),
        )
        removed = "[OK] removed myproduct-help-0.4.14-1\n"
        done = "PASS: myproduct-admin completed\n"
        manual_run.check_admin_remove(removed + done, VALUES, "help", "0.4.14")
        for output, cause in (
            (done, "not exactly help was removed"),
            ("[OK] removed myproduct-platform-0.4.14-1\n" + removed + done,
             "not exactly help was removed"),
            (removed, "no PASS line"),
        ):  # fmt: skip
            with self.subTest(output=output):
                self.assertIn(cause, self.fails(
                    manual_run.check_admin_remove, output, VALUES, "help", "0.4.14"))  # fmt: skip
        manual_run.check_tools_version(
            "myproduct-tools-0.3.1-1.noarch\n", VALUES, "0.3.1"
        )
        for output in ("myproduct-tools-0.3.0-1.noarch\n",
                       "myproduct-tools-0.3.0-1.noarch\nmyproduct-tools-0.3.1-1.noarch\n"):  # fmt: skip
            with self.subTest(output=output):
                self.assertIn("tools version", self.fails(
                    manual_run.check_tools_version, output, VALUES, "0.3.1"))  # fmt: skip
        journal = (
            "-- Logs begin --\n"
            "Nov 07 20:25:04 prod myproduct[812]: myproduct-admin /srv/delivery: started\n"
            "Nov 07 20:25:09 prod myproduct[812]: myproduct-admin /srv/delivery: completed\n"
            "Nov 07 20:26:00 prod myproduct[901]: install help (bundle 0.4.14 build 1): failed (exit 1)\n"
            # The tools write a bare "failed" (tools/admin.py, tools/runtime.py);
            # prepare-host.sh's logger may write no PID.
            "Nov 07 20:26:30 prod myproduct[950]: myproduct: failed\n"
            "Nov 07 20:26:40 prod myproduct: prepare-host --user myproduct-ops --port 9443: started\n"
        )
        manual_run.check_journal(journal, VALUES)
        # A copied delivery is named as it was typed; the dot is no pattern.
        copied = dict(VALUES, delivery=".")
        manual_run.check_journal(journal.replace("/srv/delivery", "."), copied)
        for typed in ("x", "/srv/delivery"):
            self.fails(
                manual_run.check_journal, journal.replace("/srv/delivery", typed), copied
            )
        # journalctl in a terminal prints logger's notice-level lines in bold;
        # run_step removes that before the checks.
        bold = journal.replace(
            "myproduct: prepare-host --user myproduct-ops --port 9443: started",
            "myproduct: \x1b[0;1;39mprepare-host --user myproduct-ops --port 9443: started\x1b[0m",
        )
        self.assertNotEqual(bold, journal)
        self.assertIn(
            "unexpected journal content",
            self.fails(manual_run.check_journal, bold, VALUES),
        )
        manual_run.check_journal(
            manual_run.terminal_text(bold.replace("\n", "\r\n")), VALUES
        )
        for version in ("0.4.14-rc.1", "0.4.14-beta.1"):  # every valid version
            manual_run.check_journal(journal.replace("0.4.14", version), VALUES)
        started, completed = journal.splitlines()[1], journal.splitlines()[2]
        for output, cause in (
            ("", "unexpected journal content"),
            (journal.replace(started + "\n", ""), "no start record"),
            (journal.replace(completed + "\n", ""), "no result record"),
            (journal + "Nov 07 20:27:00 prod myproduct[9]: password=hunter2\n",
             "unexpected journal content"),
            # A record's ending after a subject no command of the product writes.
            (journal + "Nov 07 20:27:00 prod myproduct[9]: password=hunter2: started\n",
             "unexpected journal content"),
            (journal + "Nov 07 20:27:00 prod other[9]: myproduct: hunter2: started\n",
             "unexpected journal content"),
        ):  # fmt: skip
            with self.subTest(cause=cause):
                failed = self.fails(manual_run.check_journal, output, VALUES)
                self.assertIn(cause, failed)
                self.assertNotIn("hunter2", failed)


class JournalEvidenceTests(unittest.TestCase):
    """The help-journal step through a real Run, to every file it leaves."""

    MARKER = "synthetic-marker-91ab"  # never registered for masking
    GOOD = (
        "Nov 07 20:25:04 prod myproduct[812]: myproduct-admin /srv/delivery: started\n"
        "Nov 07 20:25:09 prod myproduct[812]: myproduct-admin /srv/delivery: completed\n"
        "Nov 07 20:26:00 prod myproduct[901]: install help (bundle 0.4.14 build 1): completed\n"
    )

    def evidence(self, stdout, stderr="", status=0):
        """(step passed, {file: text} of the run folder, printed text)."""
        with tempfile.TemporaryDirectory() as directory:
            with mock.patch.object(runner, "RUNS", Path(directory)):
                run = runner.Run("journal-1", Path(directory) / "lab.env")
            run.cfg = {"SSH_USER": "lab", "PROD_IP": "192.0.2.77"}
            _, actions, _ = ScenarioTests().scenario(strict=False, run=run)
            answer = subprocess.CompletedProcess([], status, stdout, stderr)
            printed = io.StringIO()
            with (
                mock.patch.object(manual_run.subprocess, "run", return_value=answer),
                contextlib.redirect_stdout(printed),
                contextlib.redirect_stderr(printed),
            ):
                try:
                    runner.Run.step(run, "help-journal", actions["10-manual-help-journal"])
                    passed = True
                except RuntimeError:
                    passed = False
                run.finished = passed
                run.report()
            files = {
                str(path.relative_to(run.folder)): path.read_text()
                for path in run.folder.rglob("*")
                if path.is_file()
            }
            return passed, files, printed.getvalue()

    def test_only_known_actions_and_results_are_saved(self):
        login = "umask: login 0077\numask: sudo 0077\n"
        entry = "Nov 07 20:27:00 prod myproduct[9]: "
        values = ScenarioTests.VALUES
        good = self.GOOD.replace("/srv/delivery", manual_run.MOUNT)
        self.assertEqual(values["PROD_HOST"], "prod.lab.test")
        for name, stdout, stderr, status, passes in (
            ("good", good, login, 0, True),
            ("unknown line", good + entry + self.MARKER + "\n", login, 0, False),
            ("unknown subject", good + entry + self.MARKER + ": started\n", login, 0, False),
            ("unknown note", good + entry + f"myproduct: completed; {self.MARKER}\n", login, 0, False),
            ("no result", good.split("completed")[0] + self.MARKER + "\n", login, 0, False),
            ("another sender", good + f"Nov 07 20:27:00 prod {self.MARKER}[9]: "
             "myproduct: started\n", login, 0, False),
            ("standard error", good, login + f"WARNING: {self.MARKER}\n", 0, True),
            ("failed command", good + self.MARKER + "\n", self.MARKER + "\n", 5, False),
        ):  # fmt: skip
            with self.subTest(case=name):
                passed, files, printed = self.evidence(stdout, stderr, status)
                self.assertEqual(passed, passes)
                self.assertEqual(
                    set(files),
                    {"logs/help-journal.log", "record.jsonl", "REPORT.md", "EVIDENCE.md"},
                )
                for path, text in [*files.items(), ("terminal", printed)]:
                    self.assertNotIn(self.MARKER, text, path)
                log = files["logs/help-journal.log"]
                self.assertIn(f"exit={status}\n", log)
                self.assertIn(f"myproduct-admin {manual_run.MOUNT}: started\n", log)
                self.assertIn('"result": "' + ("PASS" if passes else "FAIL"),
                              files["record.jsonl"])  # fmt: skip
                if status:
                    self.assertIn("exited 5, expected 0", log)
                elif not passes:
                    self.assertIn("unexpected journal content", log)
                if stderr != login or not passes:
                    self.assertIn("not shown", log)


class MediumTests(unittest.TestCase):
    MOUNTED = (
        "IMAGE 600\n"
        "MOUNT iso9660 ro,nosuid,nodev,noexec,relatime\n"
        "ENTRY  root 755 d\n"
        "ENTRY myproduct-tools.rpm root 644 f\n"
        "ENTRY platform root 700 d\n"
        "ENTRY platform/credentials root 700 d\n"
        "ENTRY platform/credentials/web.key root 600 f\n"
    )
    CONTENT: typing.ClassVar = {
        "myproduct-tools.rpm": "f",
        "platform": "d",
        "platform/credentials": "d",
        "platform/credentials/web.key": "f",
    }

    def fails(self, output, content=None):
        with self.assertRaises(RuntimeError) as caught:
            manual_run.check_medium(
                output, dict(self.CONTENT) if content is None else content
            )
        return str(caught.exception)

    def test_a_restricted_mount_of_the_image_passes(self):
        manual_run.check_medium(self.MOUNTED, dict(self.CONTENT))

    def test_each_missing_mount_option_or_another_file_system_fails(self):
        for option in ("ro", "noexec", "nosuid", "nodev"):
            with self.subTest(option=option):
                output = self.MOUNTED.replace(f",{option},", ",").replace(
                    f" {option},", " "
                )
                self.assertIn("lacks " + option, self.fails(output))
        self.assertIn(
            "not iso9660", self.fails(self.MOUNTED.replace("iso9660", "ext4"))
        )
        self.assertIn("no mount line", self.fails(self.MOUNTED.replace("MOUNT ", "X ")))

    def test_other_content_or_modes_fail(self):
        fewer = dict(self.CONTENT)
        del fewer["platform/credentials/web.key"]
        self.assertIn("holds", self.fails(self.MOUNTED, fewer))
        # The declared type counts: an RPM that is a directory, a credential
        # that is a link, even with the expected mode.
        for old, new in (("tools.rpm root 644 f", "tools.rpm root 644 d"),
                         ("web.key root 600 f", "web.key root 600 l")):  # fmt: skip
            with self.subTest(new=new):
                self.assertIn("holds", self.fails(self.MOUNTED.replace(old, new)))
        self.assertIn(
            "not private", self.fails(self.MOUNTED.replace("IMAGE 600", "IMAGE 644"))
        )
        for old, new, cause in (
            ("web.key root 600", "web.key root 644", "web.key is root 644"),
            ("tools.rpm root 644", "tools.rpm root 600", ".rpm is root 600"),
            ("platform root 700", "platform root 755", "platform is root 755"),
            ("web.key root 600", "web.key oper 600", "web.key is oper 600"),
            ("ENTRY  root 755 d", "ENTRY  root 700 d", "not root 755"),
        ):  # fmt: skip
            with self.subTest(cause=cause):
                self.assertIn(cause, self.fails(self.MOUNTED.replace(old, new)))

    def test_the_tools_upgrade_continues_to_pass(self):
        values = dict(VALUES)
        upgrade = (
            "[OK] preflight\n"
            "[OK] installed myproduct-tools 0.3.14; starting it\n"
            "[OK] preflight\n"
            "[OK] installed myproduct-help-0.4.14-1\n"
            "PASS: myproduct-admin completed\n"
        )
        releases = ["myproduct-help-0.4.14-1"]
        manual_run.check_tools_upgrade(upgrade, values, "0.3.14", releases)
        release_first = (
            "[OK] preflight\n[OK] installed myproduct-help-0.4.14-1\n"
            "[OK] installed myproduct-tools 0.3.14; starting it\n"
            "[OK] preflight\nPASS: myproduct-admin completed\n"
        )
        for output, cause in (
            (upgrade.replace("0.3.14;", "0.3.13;"), "not upgraded"),
            (upgrade.replace("[OK] preflight\n[OK] installed myproduct-help", "[OK] installed myproduct-help"),
             "did not continue"),
            (release_first, "installed before the tools"),
            (upgrade.replace("[OK] installed myproduct-help-0.4.14-1\n", ""),
             "not installed by the started tools"),
            (upgrade.replace("PASS", "FAIL"), "no PASS line"),
        ):  # fmt: skip
            with self.subTest(cause=cause), self.assertRaisesRegex(RuntimeError, cause):
                manual_run.check_tools_upgrade(output, values, "0.3.14", releases)

    def test_the_insert_and_fixture_scripts_are_valid_bash(self):
        for script in (
            manual_run.insert_script("a/b", "first"),
            manual_run.copy_script("a/b", "first", "a/copied first"),
            manual_run.UNREADABLE_REPOSITORY,
            manual_run.tools_fixtures_script(
                "a/b", "cedar", ["0.3.12"], "tools-fixtures"
            ),
        ):
            subprocess.run(["bash", "-n", "-c", script], check=True)

    def test_the_copy_is_a_new_private_directory_with_the_image_content(self):
        with tempfile.TemporaryDirectory() as directory:
            home = Path(directory) / "home"
            tree = Path(directory) / "tree"
            (home / "run/media").mkdir(parents=True)
            (home / "run/media/first.iso").write_text("")
            (tree / "platform/credentials").mkdir(parents=True)
            (tree / "platform/credentials/web.key").write_text("key\n")
            (tree / "cedar-tools.rpm").write_text("")
            bin_dir = Path(directory) / "bin"
            bin_dir.mkdir()
            for name, text in {
                "sudo": '[[ $1 == -n ]] && shift; exec "$@"',
                "mount": f'cp -a {tree}/. "${{@: -1}}/"',
                "umount": 'rm -rf "$1"; mkdir "$1"',
            }.items():
                (bin_dir / name).write_text("#!/bin/bash\n" + text + "\n")
                (bin_dir / name).chmod(0o755)

            def copy():
                script = manual_run.copy_script("run", "first", "run/copied first")
                return subprocess.run(
                    ["bash", "-c", "umask 077\n" + script], capture_output=True, text=True,
                    env=dict(os.environ, HOME=str(home), PATH=f"{bin_dir}:{os.environ['PATH']}"),
                    check=False,
                )  # fmt: skip

            result = copy()
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            content = {"cedar-tools.rpm": "f", "platform": "d", "platform/credentials": "d",
                       "platform/credentials/web.key": "f"}  # fmt: skip
            manual_run.check_copy(result.stdout, content)
            with self.assertRaisesRegex(RuntimeError, "the copy holds"):
                manual_run.check_copy(result.stdout, content | {"other.rpm": "f"})
            self.assertEqual(
                (home / "run/copied first").stat().st_mode & 0o777, 0o700
            )
            # Never into an earlier delivery's directory.
            self.assertNotEqual(copy().returncode, 0)

    def test_the_image_holds_its_sources_with_private_credentials(self):
        with tempfile.TemporaryDirectory() as directory:
            base = Path(directory)
            bin_dir = base / "bin"
            bin_dir.mkdir()
            stand_ins = {
                "sudo": '#!/bin/bash\n[[ $1 == -n ]] && shift; exec "$@"\n',
                "dnf": "#!/bin/bash\n[[ $DNF == ok ]]\n",
                # Copies the tree it was given beside the image name.
                "xorriso": "#!/bin/bash\nout=; while (($#)); do\n"
                "[[ $1 == -o ]] && { out=$2; shift; }; last=$1; shift; done\n"
                'cp -a "$last" "$out.tree"; touch "$out"\n',
            }
            for name, text in stand_ins.items():
                (bin_dir / name).write_text(text)
                (bin_dir / name).chmod(0o755)
            (base / "src/dist/delivery").mkdir(parents=True)
            (base / "src/dist/delivery/cedar-help-1-1.noarch.rpm").write_text("")
            (base / "tools-fixtures").mkdir()
            (base / "tools-fixtures/cedar-tools-0.3.1-1.noarch.rpm").write_text("older")
            (base / "medium/platform/credentials").mkdir(parents=True)
            (base / "medium/platform/credentials/web.key").write_text("key\n")
            script = manual_run.image_script(
                str(base), "first",
                ["src/dist/delivery/*.rpm", "medium/platform",
                 ("tools-fixtures/cedar-tools-0.3.1-1.noarch.rpm", "cedar-tools.rpm")],
            )  # fmt: skip

            def make(dnf):
                env = dict(os.environ, PATH=f"{bin_dir}:{os.environ['PATH']}", DNF=dnf)
                return subprocess.run(["bash", "-c", "umask 022\n" + script],
                                      capture_output=True, text=True, env=env, check=False)  # fmt: skip

            self.assertIn("could not install xorriso", make("broken").stdout)
            result = make("ok")
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            self.assertEqual(manual_run.image_content(result.stdout), {
                "cedar-help-1-1.noarch.rpm": "f", "platform": "d", "platform/credentials": "d",
                "platform/credentials/web.key": "f", "cedar-tools.rpm": "f"})  # fmt: skip
            # The image file holds the private key: private, in a private folder.
            self.assertEqual((base / "media/first.iso").stat().st_mode & 0o777, 0o600)
            self.assertEqual((base / "media").stat().st_mode & 0o777, 0o700)
            tree = base / "media/first.iso.tree"
            self.assertEqual((tree / "cedar-tools.rpm").read_text(), "older")
            for path, mode in (("", 0o755), ("cedar-help-1-1.noarch.rpm", 0o644),
                               ("platform", 0o700), ("platform/credentials/web.key", 0o600)):  # fmt: skip
                self.assertEqual((tree / path).stat().st_mode & 0o777, mode, path)


class ScenarioTests(unittest.TestCase):
    VALUES: typing.ClassVar = {
        "PROD_HOST": "prod.lab.test",
        "PROD_IP": "192.0.2.77",
        "HTTPS_PORT": "8443",
    }

    def scenario(self, strict, run=None):
        """(step names, step actions, the run) of execute, nothing run."""
        if run is None:
            run = mock.Mock()
            run.id, run.product = "rpm-manual-1", "myproduct"
            run.cfg = {}
        run.cfg.update(self.VALUES)
        names, actions = [], {}

        def step(name, action):
            names.append(name)
            actions[name] = action

        with mock.patch.object(run, "step", step):
            manual_run.execute(run, strict=strict)
        return names, actions, run

    def image_sources(self, actions, run, step):
        """The sources the image step gives image_script, its run on DEV stubbed."""
        with mock.patch.object(manual_run, "image_script", return_value="") as script:
            run.ssh.return_value = ""
            with self.assertRaises(RuntimeError):  # the stub image is empty
                actions[step]()
        return script.call_args.args[2]

    def test_steps_run_the_manual_and_every_remote_action_exists(self):
        names, actions, run = self.scenario(strict=True)
        self.assertEqual(names[0], "03-build-images")
        self.assertIn("06-fapolicyd-p2", names)
        manual = [name for name in names if "-manual-" in name]
        # Each ordinary manual step runs, including the stops and the repair.
        for expected in (
            "06-manual-tools-absent", "06-manual-admin-no-tools", "06-manual-tools",
            "06-manual-admin-no-account", "10-manual-tools-file-version",
            "06-manual-admin", "06-manual-admin-port-taken", "06-manual-admin-loopback-taken",
            "07-manual-runtime-no-credentials", "07-manual-umount-first",
            "07-manual-admin-credentials-only",
            "07-manual-admin-credentials-only-repeat", "07-manual-admin-credentials-other",
            "07-manual-umount-credentials", "07-manual-runtime", "07-manual-runtime-repeat",
            "08-manual-credentials-scp", "08-manual-runtime-waiting",
            "08-manual-runtime-platform", "09-manual-admin-upgrade",
            "09-manual-runtime-interrupted",
            "09-manual-runtime-resumed", "09-manual-admin-retire",
            "09-manual-uninstall", "09-manual-remove", "09-manual-admin-redeliver",
            "10-manual-tools-version", "10-manual-tools-reinstall", "10-manual-help-journal",
            "10-manual-umount",
        ):  # fmt: skip
            self.assertIn(expected, manual)
        self.assertLess(
            names.index("06-nothing-changed"), names.index("06-account-created")
        )
        # The port is free again before each command that needs it.
        for taken, following in (
            ("06-port-taken", ["06-manual-admin-port-taken", "06-port-changed-nothing",
                               "06-port-released", "06-manual-admin"]),
            ("06-loopback-taken", ["06-manual-admin-loopback-taken", "06-loopback-released"]),
        ):  # fmt: skip
            start = names.index(taken) + 1
            self.assertEqual(names[start : start + len(following)], following)
        # The strict umask is in place before the first manual step, the repair
        # of an older host's /etc/<product> is checked after the repeat, and the
        # umasks are reported once the services run.
        self.assertLess(
            names.index("05-strict-umask"), names.index("06-manual-admin-no-tools")
        )
        self.assertLess(
            names.index("06-manual-admin-no-tools"), names.index("06-manual-tools")
        )
        self.assertLess(names.index("06-runtime-umask"), names.index("06-manual-admin"))
        self.assertEqual(
            names[names.index("06-etc-root-only") :][:3],
            ["06-etc-root-only", "06-manual-admin-repeat", "06-host-repaired"],
        )
        self.assertLess(names.index("07-manual-runtime"), names.index("07-umask"))
        # On P2 the first medium holds no credentials: the runtime stops on
        # them, then a medium of credentials only hands them over.
        self.assertNotIn(
            "medium/platform", self.image_sources(actions, run, "04-image-first")
        )
        self.assertLess(names.index("07-manual-runtime-no-credentials"),
                        names.index("07-manual-admin-credentials-only"))  # fmt: skip
        self.assertLess(names.index("07-credentials-delivered"),
                        names.index("07-manual-runtime"))  # fmt: skip
        self.assertLess(names.index("09-manual-runtime-interrupted"),
                        names.index("09-left-unfinished"))  # fmt: skip
        self.assertLess(names.index("09-left-unfinished"),
                        names.index("09-manual-runtime-resumed"))  # fmt: skip
        self.assertTrue(run.finished)
        for name in ("port-taken", "port-taken-loopback", "port-released",
                     "rpm-nothing-changed", "rpm-host-check", "rpm-other-medium",
                     "rpm-credentials-check", "rpm-runtime-check", "rpm-no-restart",
                     "rpm-reinstall-check", "rpm-before-upgrade", "rpm-interrupted-check",
                     "rpm-upgrade-check",
                     "rpm-retire-check", "rpm-uninstall-before", "rpm-remove-before",
                     "rpm-remove-check", "rpm-override-check", "rpm-other-platform",
                     "rpm-uninstall-interrupted", "rpm-user-manager",
                     "rpm-boot-journal", "rpm-start-faults", "rpm-start-recovered",
                     "rpm-start-limits",
                     "rpm-volumes", "rpm-volume-released", "rpm-data-deleted",
                     "rpm-only-tools", "rpm-other-content", "wait-boot-service",
                     "launch-audit-check",
                     "rpm-tools-damage", "rpm-tools-intact", "rpm-release-protection", "admin-baseline",
                     "rpm-strict-umask", "rpm-umask-check", "rpm-etc-root-only",
                     "admin-erase-guard", "admin-medium", "rpms", "release-rpm",
                     "help-upgrade-bundle"):  # fmt: skip
            self.assertRegex(
                REMOTE, r"(?m)^(?:[a-z0-9|-]*\|)?" + name + r"(?:\|[a-z0-9|-]*)?\)"
            )

    def test_every_delivery_is_a_medium_inserted_after_the_last_was_removed(self):
        for strict in (False, True):
            with self.subTest(strict=strict):
                names, _, _ = self.scenario(strict)
                media = [n for n in names if "-insert-" in n or n.endswith(
                    ("-manual-umount-first", "-manual-umount-credentials", "-manual-umount"))]  # fmt: skip
                self.assertEqual(media, [
                    "06-insert-first", "07-manual-umount-first", "07-insert-credentials",
                    "07-manual-umount-credentials", "09-insert-upgrade", "10-manual-umount",
                    "11-insert-platform-other", "11-insert-replacement",
                ])  # fmt: skip
                self.assertLess(names.index("06-insert-first"),
                                names.index("06-manual-admin-no-tools"))  # fmt: skip
                # The other content's medium is out before the reboots.
                order = [n for n in names if n.startswith("11-")]
                self.assertEqual(order, [
                    "11-platform-other", "11-image-platform-other",
                    "11-transfer-platform-other", "11-insert-platform-other",
                    "11-manual-admin-other-content", "11-manual-umount-other",
                    "11-launch-audit", "11-start-faults", "11-reboot-faults",
                    "11-faults-journal", "11-start-recovered", "11-start-limits",
                    "11-volumes", "11-manual-delete-data-in-use",
                    "11-manual-runtime-deletion-unfinished",
                    "11-manual-remove-deletion-unfinished", "11-volume-released",
                    "11-manual-delete-data-repeated", "11-data-deleted",
                    "11-uninstall-interrupted", "11-reboot-unfinished",
                    "11-unfinished-journal",
                    "11-platform-started", "11-manual-remove-required",
                    "11-manual-remove-unfinished",
                    "11-manual-uninstall-resumed", "11-reboot-empty",
                    "11-empty-journal",
                    "11-user-manager", "11-manual-remove-help", "11-removal-probe",
                    "11-manual-remove-platform", "11-only-tools",
                    "11-insert-replacement", "11-manual-admin-replacement",
                    "11-manual-runtime-replacement", "11-replacement-runs",
                    "11-manual-umount-replacement",
                ])  # fmt: skip
                # Then the copied deliveries on a server without the product,
                # after the audit check of all that the reset removes.
                last = names[names.index(order[-1]) + 1 :]
                self.assertEqual(last, [
                    "12-prod-audit", "12-reset-prod", "12-isolate-prod",
                    "12-strict-umask", *(["12-fapolicyd-p2"] if strict else []),
                    "12-account-created", "12-runtime-login-key",
                    "12-unreadable-repository",
                    "12-transfer-complete", "12-copy-complete",
                    "12-manual-tools-absent", "12-manual-admin-no-tools",
                    "12-packages-before", "12-manual-tools", "12-only-tools",
                    "12-manual-admin", "12-manual-admin-repeat", "12-manual-runtime",
                    "12-umask",
                    "13-transfer-help-upgrade", "13-copy-help-upgrade",
                    "13-manual-admin-upgrade", "13-manual-runtime-upgrade",
                    "13-tools-intact", "13-manual-help-journal",
                ])  # fmt: skip

    def test_the_help_release_that_was_built_is_the_one_checked(self):
        """The checks compare with the built version, not with a value of their own."""
        major, minor, patch = manual_run.demo_version("help").split(".")
        new = f"{major}.{minor}.{int(patch) + 1}"
        for strict in (False, True):
            _, actions, run = self.scenario(strict)
            for name, action in (
                ("08-help-build", "help-upgrade-bundle"),
                ("08-help-rpm", "release-rpm"),
                ("09-left-unfinished", "rpm-interrupted-check"),
                ("09-upgraded", "rpm-upgrade-check"),
                ("09-retired", "rpm-retire-check"),
                ("11-start-recovered", "rpm-start-recovered"),
            ):
                with self.subTest(strict=strict, step=name):
                    run.guest.reset_mock()
                    actions[name]()
                    self.assertEqual(run.guest.call_args[0][1:3], (action, new))

    def test_the_tools_upgrade_between_the_first_and_the_upgrade_medium(self):
        _, actions, run = self.scenario(strict=False)
        tools = (manual_run.ROOT / "tools/VERSION").read_text().strip()
        older = manual_run.tools_versions(tools)[0]
        first = self.image_sources(actions, run, "04-image-first")
        # The first medium: the delivered releases, the older tools, and on
        # P1 the credentials; never the checkout's own tools.
        tools_rpm = "myproduct-tools.rpm"
        self.assertIn(
            (f"tools-fixtures/myproduct-tools-{older}-1.noarch.rpm", tools_rpm), first
        )
        self.assertIn("medium/platform", first)
        self.assertFalse([s for s in first if f"tools-{tools}-" in str(s)])
        self.assertNotIn("src/dist/delivery/" + tools_rpm, first)
        # The upgrade names its two files: dist/rpm/ holds every earlier RPM.
        old = manual_run.demo_version("help").split(".")
        new = ".".join(old[:2] + [str(int(old[2]) + 1)])
        self.assertEqual(self.image_sources(actions, run, "08-image-help-upgrade"),
                         [f"src/dist/release-help-{new}-1/myproduct-help-{new}-1-*-{new}-1.noarch.rpm",
                          (f"src/dist/rpm/myproduct-tools-{tools}-1.noarch.rpm", tools_rpm)])  # fmt: skip
        actions["08-transfer-upgrade"]()
        run.transfer_image.assert_called_with("help-upgrade")

        # An image must hold exactly the declared delivery: its RPMs, one
        # tools RPM of the expected version, and on P1 the credential tree.
        def printed(*entries):
            return "IMAGE 600\n" + "".join(f"CONTENT {e} {k}\n" for e, k in entries)

        platform = manual_run.demo_version("platform")
        declared = [
            (f"myproduct-platform-{platform}-1-{CONTENT}-{platform}-1.noarch.rpm", "f"),
            (f"myproduct-help-{'.'.join(old)}-1-{CONTENT}-{'.'.join(old)}-1.noarch.rpm", "f"),
            (tools_rpm, "f"),
            ("platform", "d"), ("platform/credentials", "d"),
            ("platform/credentials/web", "d"),
            ("platform/credentials/web/web.crt", "f"),
            ("platform/credentials/web/web.key", "f"),
        ]  # fmt: skip
        run.ssh.return_value = printed(*declared)
        actions["04-image-first"]()
        for entries in (
            declared[1:],  # a release missing
            [
                *declared[:2],
                (f"myproduct-tools-{tools}-1.noarch.rpm", "f"),
                *declared[3:],
            ],
            [*declared, ("src", "d")],  # more than the delivery
            [*declared[:7], ("platform/credentials/web/web.key", "l")],
        ):
            run.ssh.return_value = printed(*entries)
            with self.assertRaisesRegex(RuntimeError, "holds"):
                actions["04-image-first"]()

    def test_repeats_from_the_upgrade_medium_expect_only_its_release(self):
        # The lab output of rpm-manual-b641cf4: the medium holds help and the
        # tools; platform stays installed and is not reported.
        old = manual_run.demo_version("help").split(".")
        new = ".".join(old[:2] + [str(int(old[2]) + 1)])
        repeat = (
            "[OK] preflight\n[OK] myproduct-tools 0.3.14 is installed\n"
            f"[OK] myproduct-help-{new}-1 {new} build 1 is installed\n"
            f"[OK] myproduct-ops can run myproduct-help-{new}-1\n"
            "PASS: myproduct-admin completed\n"
        )
        _, actions, _ = self.scenario(strict=False)
        for step in ("09-manual-admin-retire-repeat", "10-manual-admin-repaired"):
            with (
                self.subTest(step=step),
                mock.patch.object(manual_run, "run_step", return_value=repeat),
            ):
                actions[step]()

    def test_p1_delivers_the_credentials_with_the_rpms(self):
        names, actions, run = self.scenario(strict=False)
        self.assertNotIn("07-manual-runtime-no-credentials", names)
        self.assertLess(
            names.index("07-credentials-delivered"), names.index("07-manual-runtime")
        )
        # incoming/ is checked right after the first admin command, before
        # any credentials-only medium could have delivered the same files.
        self.assertEqual(
            names[names.index("06-manual-admin") + 1], "06-credentials-handed-over"
        )
        actions["06-credentials-handed-over"]()
        run.guest.assert_called_with("PROD", "rpm-credentials-check")
        self.assertNotIn("06-credentials-handed-over", self.scenario(strict=True)[0])

    def test_manual_step_checks_the_login_and_elevated_umask(self):
        run = mock.Mock()
        run.operator_ssh = ["ssh", "runtime"]
        execute = subprocess.run
        for step, mask, elevated, succeeds in (
            ("runtime", "077", "077", True),
            ("runtime", "022", "077", False),
            ("admin", "077", "077", True),
            ("admin", "022", "077", False),
            ("admin", "077", "022", False),
        ):
            with self.subTest(step=step, mask=mask, elevated=elevated):

                def ssh(_args, input, mask=mask, elevated=elevated, **kwargs):
                    script = (
                        f"umask {mask}\n"
                        f'sudo() {{ (umask {elevated}; shift; "$@"); }}\n' + input
                    )
                    return execute(["bash", "-s"], input=script, **kwargs)

                with (
                    mock.patch.object(manual_run.subprocess, "run", side_effect=ssh),
                    mock.patch.object(
                        manual_run,
                        "driver_script",
                        return_value="echo manual-ran\nexit 1",
                    ),
                ):
                    if succeeds:
                        result = manual_run.run_step(run, step, VALUES, expect=1)
                        self.assertEqual(result.strip(), "manual-ran")
                    else:
                        with self.assertRaisesRegex(
                            RuntimeError, "exited 4, expected 1"
                        ):
                            manual_run.run_step(run, step, VALUES, expect=1)
                        self.assertNotIn("manual-ran", run.log_streams.call_args[0][0])

    def test_the_copied_delivery_steps_run_in_the_copy_with_the_dot(self):
        for strict in (False, True):
            _, actions, run = self.scenario(strict)
            directory = "podman-offline-acceptance/rpm-manual-1/copied "
            for step, name, block in (
                ("12-manual-admin-no-tools", "complete", "admin-copy"),
                ("12-manual-tools", "complete", "tools-copy"),
                ("12-manual-admin", "complete", "admin-copy"),
                ("12-manual-admin-repeat", "complete", "admin-copy"),
                ("13-manual-admin-upgrade", "help-upgrade", "admin-copy"),
            ):
                with (
                    self.subTest(strict=strict, step=step),
                    mock.patch.object(
                        manual_run, "run_step", side_effect=InterruptedError
                    ) as typed,
                ):
                    with self.assertRaises(InterruptedError):
                        actions[step]()
                    self.assertEqual(typed.call_args.args[1], block)
                    self.assertEqual(
                        typed.call_args.kwargs["directory"], directory + name
                    )
            # The complete delivery has the credentials on P2 as well.
            sources = self.image_sources(actions, run, "04-image-complete")
            self.assertEqual(sources.count("medium/platform"), 1)

    def test_a_step_runs_in_the_directory_it_is_given(self):
        run = mock.Mock()
        with (
            mock.patch.object(manual_run.subprocess, "run") as ssh,
            mock.patch.object(manual_run, "driver_script", return_value="") as driver,
        ):
            ssh.return_value = mock.Mock(returncode=0, stdout="", stderr="")
            manual_run.run_step(run, "admin-copy", VALUES, directory="run/copied it's")
        line = driver.call_args.args[0]
        with tempfile.TemporaryDirectory() as home:
            (Path(home) / "run/copied it's").mkdir(parents=True)
            shown = subprocess.run(
                ["bash", "-c", 'sudo() { pwd; printf "%s\\n" "$@"; }\n' + line],
                env=dict(os.environ, HOME=home), capture_output=True, text=True, check=True,
            ).stdout  # fmt: skip
            self.assertEqual(
                shown.splitlines(),
                [str(Path(home).resolve() / "run/copied it's"), "myproduct-admin", "."],
            )

    def test_only_the_product_tools_may_follow_the_first_command(self):
        host = "bash-5.1-9.el9.x86_64\ngpg-pubkey-1-1.(none)\ngpg-pubkey-2-1.(none)\n"
        tools = "cedar-tools-0.3.1-1.noarch\n"
        manual_run.check_only_tools(host, tools + host, "cedar", "0.3.1")
        for before, after in (
            (host, host),
            ("", tools),
            (host, host + "cedar-tools-0.3.2-1.noarch\n"),
            (host, host + tools + "cedar-help-1.0.0-1-1.0.0-1.noarch\n"),
            # A package that is not the product's, added, removed or replaced.
            (host, host + tools + "wget-1.21-8.el9.x86_64\n"),
            (host, tools + host.replace("bash-5.1-9.el9.x86_64\n", "")),
            (host, tools + host.replace("5.1-9", "5.1-10")),
        ):
            with self.subTest(after=after), self.assertRaises(RuntimeError):
                manual_run.check_only_tools(before, after, "cedar", "0.3.1")

    def test_the_repository_must_fail_for_its_missing_metadata(self):
        missing = (
            "Errors during downloading metadata for repository 'lab-unreadable':\n"
            "  - Curl error (37): Could not read a file:// file for "
            "file:///nonexistent/lab-repository/repodata/repomd.xml\n"
            "Error: Failed to download metadata for repo 'lab-unreadable': "
            "Cannot download repomd.xml\n"
        )
        listed = "repo id repo name\nlab-unreadable Unreadable lab repository\n"
        with tempfile.TemporaryDirectory() as directory:
            for name, text in {
                "sudo": '[[ $1 == -n ]] && shift; exec "$@"',
                "tee": "cat >/dev/null",
                "dnf": 'case "$*" in *repolist*) printf %s "$LISTED";; '
                '*makecache*) printf %s "$ANSWER" >&2; exit "$STATUS";; esac',
            }.items():
                stub = Path(directory) / name
                stub.write_text("#!/bin/bash\n" + text + "\n")
                stub.chmod(0o755)
            for repositories, answer, status, passes in (
                (listed, missing, 1, True),
                (listed, "dnf: command not found\n", 127, False),
                (listed, "Error: Unknown repo: 'lab-unreadable'\n", 1, False),
                (listed, missing.replace("lab-repository", "other"), 1, False),
                (listed, "Metadata cache created.\n", 0, False),
                ("repo id repo name\n", missing, 1, False),
            ):
                with self.subTest(answer=answer, repositories=repositories):
                    result = subprocess.run(
                        ["bash", "-c", manual_run.UNREADABLE_REPOSITORY],
                        env=dict(os.environ, PATH=f"{directory}:{os.environ['PATH']}",
                                 LISTED=repositories, ANSWER=answer, STATUS=str(status)),
                        capture_output=True, text=True, check=False,
                    )  # fmt: skip
                    self.assertEqual(result.returncode == 0, passes, result.stdout)

    def test_only_the_runtime_step_takes_a_component(self):
        run = mock.Mock()
        with self.assertRaisesRegex(ValueError, "does not document"):
            manual_run.run_step(run, "admin", VALUES, component="help")


class RemovalProbeTests(unittest.TestCase):
    """removal_probe.main with stand-ins for the installed tools and the host."""

    def probe(self, answer="installed", seen="/s help-web", timed=True, unit=True, stays=False):
        """What the probe prints, or its FAIL message."""
        state = {"units": ""}
        bounded = mock.Mock(side_effect=lambda command: subprocess.CompletedProcess(
            command, 0 if "time.sleep" not in command[-1] else 1, seen + "\n", ""))  # fmt: skip
        admin = types.SimpleNamespace(
            CHECK=["python3"], CHECK_WAIT=90, run_bounded=bounded,
            prepared_account=lambda product: types.SimpleNamespace(pw_uid=1, pw_name="ops"),
        )  # fmt: skip

        def runtime_state(account, component):
            code = admin.CHECK[-1]
            if code == "python3":
                return answer
            waiting = removal_probe.MARKER in code
            state["units"] = removal_probe.MARKER if waiting and unit else ""
            if waiting:
                time.sleep(admin.CHECK_WAIT if timed else 0)
            admin.run_bounded([code])
            if not stays:
                state["units"] = ""

        admin.runtime_state = runtime_state
        output = io.StringIO()
        with (
            mock.patch.dict(sys.modules, admin=admin),
            mock.patch.object(sys, "path", list(sys.path)),
            mock.patch.object(sys, "argv", ["-", "myproduct", "help", "installed", "/s help-web"]),
            mock.patch.multiple(removal_probe, LIMIT=1.1, GRACE=0,
                                units=lambda account: state["units"],
                                left=lambda account: state["units"] if stays else ""),
            contextlib.redirect_stdout(output),
        ):  # fmt: skip
            try:
                removal_probe.main()
            except SystemExit as error:
                return str(error)
        return output.getvalue()

    def test_each_wrong_result_fails(self):
        self.assertEqual(self.probe().count("PASS: "), 4)
        for fault, cause in (
            ({"answer": None}, "says None, not installed"),
            ({"seen": "/home/s"}, "the check sees '/home/s'"),
            ({"timed": False}, "did not end the check at its limit"),
            ({"unit": False}, "no check ran when it was interrupted"),
            ({"stays": True}, "after the time limit is left"),
        ):
            with self.subTest(cause=cause):
                self.assertIn(cause, self.probe(**fault))

    def test_the_storage_question_uses_the_products_own_modules(self):
        """The code runs with the real tools and a stand-in for podman."""
        code = removal_probe.storage_code("myproduct")
        self.assertNotIn("$", code + removal_probe.WAIT)
        with tempfile.TemporaryDirectory() as directory:
            podman = Path(directory) / "podman"
            podman.write_text(
                "#!/bin/sh\n"
                'case $1 in info) echo "$XDG_DATA_HOME";; pod) echo b-pod; echo a-pod;; esac\n'
            )
            podman.chmod(0o755)
            tools = str(manual_run.ROOT / "tools")
            code = code.replace("/usr/libexec/myproduct-tools", tools).replace(
                "host.local_podman()", "host.product_name = lambda: 'myproduct'; host.local_podman()")  # fmt: skip
            result = subprocess.run(
                [sys.executable, "-B", "-c", code], capture_output=True, text=True, check=False,
                env=dict(os.environ, PATH=directory + ":" + os.environ["PATH"],
                         PYTHONPATH=str(manual_run.ROOT)),
            )  # fmt: skip
        self.assertEqual(result.stdout, "/var/lib/myproduct/storage a-pod b-pod\n", result.stderr)


class ContentIdTests(unittest.TestCase):
    """The controller names releases without the content ID their build gave them."""

    def test_only_a_releases_name_loses_its_content_id(self):
        for printed, read in (
            (f"[OK] installed cedar-help-1.3.0-rc.2-42-{CONTENT}",
             "[OK] installed cedar-help-1.3.0-rc.2-42"),
            (f"RPM d cedar-help-0.4.1-1-{CONTENT}-0.4.1-1.noarch.rpm",
             "RPM d cedar-help-0.4.1-1-0.4.1-1.noarch.rpm"),
            # A boot ID also ends with 12 such digits.
            (f"123e4567-e89b-42d3-9000-{CONTENT}", f"123e4567-e89b-42d3-9000-{CONTENT}"),
        ):  # fmt: skip
            self.assertEqual(manual_run.lines(printed + "\n"), [read])

    def test_the_rpm_on_dev_is_found_by_a_pattern(self):
        for path, pattern in (
            ("a-1/cedar-help-0.4.1-rc.2-1-0.4.1~rc.2-1.noarch.rpm",
             "a-1/cedar-help-0.4.1-rc.2-1-*-0.4.1~rc.2-1.noarch.rpm"),
            ("dist/delivery/cedar-tools.rpm", "dist/delivery/cedar-tools.rpm"),
        ):  # fmt: skip
            self.assertEqual(manual_run.rpm_source(path), pattern)


class ReleasePackageTests(unittest.TestCase):
    """rpm-host-check's release_package: Name, Version and Release agree."""

    def name(self, packages, build="1"):
        function = REMOTE[REMOTE.index("release_package() {") :]
        function = function[: function.index("\n}\n") + 3]
        result = subprocess.run(
            ["bash", "-c", "set -euo pipefail\n" + function
             + 'rpm() { printf "%s" "$packages"; }\nrelease_package platform'],
            env=dict(os.environ, packages=packages, product_name="myproduct", build=build),
            capture_output=True, text=True, check=False,
        )  # fmt: skip
        return result.stdout.strip() if result.returncode == 0 else None

    def test_the_package_of_the_expected_build(self):
        self.assertEqual(
            self.name("myproduct-platform-0.4.14-1-c0c0c0c0c0c0 0.4.14 1 "),
            "myproduct-platform-0.4.14-1-c0c0c0c0c0c0",
        )
        self.assertEqual(
            self.name("myproduct-platform-1.3.0-rc.2-42-c0c0c0c0c0c0 1.3.0~rc.2 42 ", build="42"),
            "myproduct-platform-1.3.0-rc.2-42-c0c0c0c0c0c0",
        )
        for packages in (
            "",
            "myproduct-platform-0.4.14-2-c0c0c0c0c0c0 0.4.14 2 ",  # another build
            "myproduct-platform-0.4.14 0.4.14 1 ",  # the name without the build
            "myproduct-platform-0.4.14-1 0.4.14 1 ",  # without its content ID
            "myproduct-platform-0.4.13-1-c0c0c0c0c0c0 0.4.14 1 ",  # Name and Version disagree
            "myproduct-platform-0.4.14-1-c0c0c0c0c0c0 0.4.14 1 myproduct-platform-0.4.13-1-c0c0c0c0c0c0 0.4.13 1 ",
        ):
            with self.subTest(packages=packages):
                self.assertIsNone(self.name(packages))


class HostCheckTests(unittest.TestCase):
    """remote.sh observation actions on local files, with the host commands stubbed."""

    def run_action(self, action, installed=(), setup="", version="0.4.14"):
        body = REMOTE[REMOTE.index("\n" + action + ")\n") + len(action) + 3 :]
        body = body[: body.index("\n    ;;\n")]
        refusal = REMOTE[REMOTE.index("expect_refusal() {") :]
        refusal = refusal[: refusal.index("\n}\n") + 3]
        page = REMOTE[REMOTE.index("serves_help_release() {") :]
        refusal += page[: page.index("\n}\n") + 3]
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "db").write_text("".join(name + "\n" for name in installed))
            for name in ("invocations-first", "invocations-before-upgrade"):
                (root / name).write_text(
                    "myproduct-platform.service p1\nmyproduct-help.service h1\n"
                )
            (root / "invocations-now").write_text(
                "myproduct-platform.service p1\nmyproduct-help.service h1\n"
            )
            (root / "other-db").write_text("bash\nother-help-1.0.0-1\n")
            (root / "help-page").write_text("<p>help-release-0.4.14</p>\n")
            (root / "releases").mkdir()
            (root / "lib/incoming").mkdir(parents=True)
            stubs = refusal + (
                # One line at a time with a pause, as on the VM.
                'invocations() { while IFS= read -r line; do printf "%s\\n" "$line";'
                ' sleep 0.1; done < "$root/invocations-now"; }\n'
                # The answer of the proxy: http is its status, or none for no answer.
                "curl() {\n"
                '    printf "%s\\n" "$*" >> "$root/curl"\n'
                "    [[ ${http:-200} != none ]] || return 7\n"
                '    if [[ ${http:-200} -ge 400 && " $* " == *" --fail "* ]]; then return 22; fi\n'
                '    cat "$root/help-page"\n'
                "    [[ \" $* \" != *\" --write-out \"* ]] || printf '\\n%s' \"${http:-200}\"\n"
                "}\n"
                'as_product() { "$@"; }\n'
                'sudo() { [[ $1 == -n ]] && shift; "$@"; }\n'
                "rpm() {\n"
                '  case "$1" in\n'
                '    -q) for name in "${@:2}"; do grep -Fxq "$name" "$root/db" || return 1; done;;\n'
                "    -qa) if [[ $2 == --queryformat ]]; then sed 's/$/ (none):1-1.noarch/' \"$root/db\" \"$root/other-db\";\n"
                '        else grep "^${2%\\*}" "$root/db" || true; fi;;\n'
                '    -V) for name in "${@:2}"; do if grep -Fxq "$name" "$root/damaged" 2>/dev/null; then return 1; fi; done; return 0;;\n'
                "    -e) if [[ -e $root/guard-open ]]; then return 0; fi\n"
                '        echo "myproduct: removing $2 is refused; use: sudo myproduct-admin" >&2; return 1;;\n'
                "  esac\n"
                "}\n"
            )
            result = subprocess.run(
                ["bash", "-c", "set -euo pipefail\n" + stubs + setup + "\n" + body],
                env=dict(
                    os.environ,
                    root=str(root),
                    base=str(root),
                    state=str(root / "state"),
                    product_name="myproduct",
                    service_user="myproduct-ops",
                    install_root=str(root / "lib"),
                    release_root=str(root / "releases"),
                    erase_authorization=str(root / "erase-authorization"),
                    requested_version=version,
                    old_version="0.4.13",
                    build="1",
                    old_build="1",
                    prod_host="prod.lab.test",
                    prod_ip="192.0.2.10",
                    port="8443",
                ),
                capture_output=True,
                text=True,
                check=False,
            )
            curl = root / "curl"
            self.curl = curl.read_text().splitlines() if curl.exists() else []
        return result

    def expect(self, action, cases, installed=()):
        for setup, cause in cases:
            with self.subTest(cause=cause):
                result = self.run_action(action, installed, setup)
                self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
                failed = [
                    line
                    for line in result.stdout.splitlines()
                    if line.startswith("FAIL: ")
                ]
                self.assertTrue(failed and cause in failed[-1], result.stdout)

    def test_retire_check(self):
        after = [
            "myproduct-help-0.4.14-1-c0c0c0c0c0c0",
            "myproduct-platform-0.4.14-1-c0c0c0c0c0c0",
            "myproduct-tools",
        ]
        result = self.run_action("rpm-retire-check", after)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.expect("rpm-retire-check", [
            ('echo myproduct-help-0.4.13-1-c0c0c0c0c0c0 >> "$root/db"', "myproduct-help-0.4.13-1-c0c0c0c0c0c0 is still installed"),
            ('mkdir -p "$release_root/myproduct-help-0.4.13-1-c0c0c0c0c0c0"', "is left"),
            ('touch "$erase_authorization"', "the erase authorization is left"),
            ('touch "$root/guard-open"', "sudo -n rpm -e myproduct-help-0.4.14-1-c0c0c0c0c0c0 succeeded"),
            ('echo myproduct-platform-0.4.14-1-c0c0c0c0c0c0 > "$root/damaged"', "a remaining package is damaged"),
        ], after)  # fmt: skip

    def test_remove_check(self):
        gone = "myproduct-help-0.4.14-1-c0c0c0c0c0c0"
        before = [gone, "myproduct-platform-0.4.14-1-c0c0c0c0c0c0", "myproduct-tools"]

        def block(action):
            text = REMOTE[REMOTE.index("\n" + action + ")\n") + len(action) + 3 :]
            return text[: text.index("\n    ;;\n")] + "\n"

        function = REMOTE[REMOTE.index("\nhelp_data() {") :]
        data = (
            function[: function.index("\n}\n") + 3]
            + 'user_service() { [[ ! -e "$root/stopped" ]]; }\n'
            'mkdir -p "$install_root/state/help" "$release_root"\n'
            'echo "KEPT: 1" > "$install_root/state/help/config.yaml"\n'
            'chmod 600 "$install_root/state/help/config.yaml"\n'
            + block("rpm-uninstall-before")
        )
        # Recorded with help installed, then --remove took it.
        setup = data + block("rpm-remove-before") + (
            f'grep -Fxv {gone} "$root/db" > "$root/left"; mv "$root/left" "$root/db"\n'
        )
        result = self.run_action("rpm-remove-check", before, setup)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        config = '"$install_root/state/help/config.yaml"'
        self.expect("rpm-remove-before", [
            (data + fault, cause) for fault, cause in (
                (f'echo "KEPT: 2" > {config}', "the uninstall changed help's data"),
                (f'grep -Fxv {gone} "$root/db" > "$root/l"; mv "$root/l" "$root/db"', "expected only"),
                ('echo myproduct-help-0.4.13-1-c0c0c0c0c0c0 >> "$root/db"', "expected only"),
                ('echo "myproduct-platform.service " > "$root/invocations-now"', "no invocation ID"),
            )
        ], before)  # fmt: skip
        self.expect("rpm-remove-check", [
            (setup + fault, cause) for fault, cause in (
                (f'echo {gone} >> "$root/db"', "other packages than expected"),
                ('echo myproduct-help-0.4.13-1-c0c0c0c0c0c0 >> "$root/db"', "other packages than expected"),
                ('echo myproduct-tools > "$root/db"', "other packages than expected"),
                ('echo bash > "$root/other-db"', "other packages than expected"),
                ('find() { command find "$@"; [[ $* != *printf* ]]; }', "help's data could not be read"),
                (f'mkdir "$release_root/{gone}"', "is left"),
                (f'ln -s nowhere "$release_root/{gone}"', "is left"),
                ('rmdir "$release_root"', "could not be read"),
                ('touch "$erase_authorization"', "erase-authorization is left"),
                ('ln -s nowhere "$erase_authorization"', "erase-authorization is left"),
                ('echo myproduct-tools > "$root/damaged"', "a remaining package is damaged"),
                ('echo "myproduct-platform.service p2" > "$root/invocations-now"', "a service changed"),
                ('touch "$root/stopped"', "platform does not run"),
                (f'echo "KEPT: 2" > {config}', "kept data changed"),
                (f'chmod 777 {config}', "kept data changed"),
                (f'rm {config}', "kept data changed"),
            )
        ], before)  # fmt: skip

    def test_only_tools_are_left(self):
        recorded = "myproduct-help-1-1", "myproduct-platform-1-1", "myproduct-tools"
        setup = (
            f'{{ printf "%s (none):1-1.noarch\\n" {" ".join(recorded)} bash '
            'other-help-1.0.0-1; } | sort > "$base/remove-packages"\n'
            'mkdir -p "$release_root"\n'
        )
        left = ["myproduct-tools"]
        result = self.run_action("rpm-only-tools", left, setup)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.expect("rpm-only-tools", [
            (setup + fault, cause) for fault, cause in (
                ('echo myproduct-platform-1-1 >> "$root/db"', "other packages than expected"),
                ('echo bash > "$root/other-db"', "other packages than expected"),
                ('mkdir "$release_root/tree"', "is left"),
                ('rmdir "$release_root"', "could not be read"),
                ('echo myproduct-tools > "$root/damaged"', "the tools are damaged"),
            )
        ], left)  # fmt: skip

    def test_the_boot_journal_requires_the_settings_in_effect(self):
        good = (
            "id() { echo 1001; }; timeout() { :; }; sudo() { echo 'Started User Manager for UID 1001.'; }\n"
            "after='basic.target fapolicyd.service' failure=user@1001.service restart=on-failure\n"
            "systemctl() { case $3 in After*) echo After=$after; echo OnFailure=$failure;;"
            " *) echo Restart=$restart;; esac; }\n"
        )
        result = self.run_action("rpm-boot-journal", setup=good)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.expect("rpm-boot-journal", [
            (good + fault, "not in effect: " + name) for fault, name in (
                ("after=basic.target", "After"), ("failure=", "OnFailure"), ("restart=no", "Restart"),
            )
        ])  # fmt: skip

    # Both units failed at this boot and were started again, without a login.
    RECOVERED = (
        "sleep() { :; }; wait_boot_service() { :; }; id() { echo 1001; }\n"
        'sudo() { shift; if [[ $1 != rm ]]; then "$@"; fi; }\n'
        'test() { [[ $2 != "${gone:-}" ]]; }\n'
        "state=active\n"
        "log='user-runtime-dir@1001.service: Failed with result exit-code.\n"
        "user@1001.service: Failed with result exit-code.\n"
        "user-runtime-dir@1001.service: Triggering OnFailure= dependencies.\n"
        "user@1001.service: Scheduled restart job, restart counter is at 1.\n"
        "New session 4 of user admin.'\n"
        "systemctl() { case $1 in show|is-active) echo \"$state\"; [[ $state == active ]];; esac; }\n"
        'journalctl() { echo "$log"; }\n'
    )

    def test_a_recovered_start_needs_both_failures_and_no_login(self):
        good = self.RECOVERED
        result = self.run_action("rpm-start-recovered", setup=good)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.expect("rpm-start-recovered", [
            (good + fault, cause) for fault, cause in (
                ("state=failed", "the user manager is down"),
                ("gone=/run/lab-user", "user@1001.service was not made to fail"),
                ("log=${log#*$'\\n'}", "user-runtime-dir@1001.service did not fail"),
                ("log+=$'\\n''New session 5 of user myproduct-ops.'", "a login could have started"),
                ("log=${log/Triggering/x}", "the journal lacks: user-runtime-dir@1001"),
                ("log=${log/Scheduled/x}", "the journal lacks: user@1001"),
            )
        ])  # fmt: skip

    def test_https_checks_accept_only_the_delivered_help_release(self):
        """A longer, prerelease, second or failed answer is another release or none."""

        def page(*versions):
            text = "".join(f"<p>help-release-{version}</p>" for version in versions)
            return f'echo "<html><body>{text}</body></html>" > "$root/help-page"\n'

        for action, setup in (
            ("help-content", ""),
            ("rpm-upgrade-check", ""),
            ("rpm-start-recovered", self.RECOVERED),
        ):
            for version, answer, accepted in (
                ("0.4.14", page("0.4.14"), True),
                ("0.4.14", page("0.4.13"), False),
                ("0.4.14", page("0.4.140"), False),
                ("0.4.14", page("0.4.14-rc.1"), False),
                ("0.4.14", page("0.4.14", "0.4.13"), False),
                ("0.4.14", page("0.4.14", "0.4.14"), False),
                ("0.4.14", page(), False),
                ("0.4.14", page("0.4.14") + "http=none\n", False),
                ("0.4.14", page("0.4.14") + "http=500\n", False),
                *(("0.4.14", page("0.4.14") + f"http={code}\n", False)
                  for code in (204, 301, 302, 307, 308)),
                ("0.4.15-rc.2", page("0.4.15-rc.2"), True),
                ("0.4.15-rc.2", page("0.4.15"), False),
                ("0.4.15-rc.2", page("0.4.15-rc.20"), False),
            ):
                with self.subTest(action=action, version=version, answer=answer):
                    result = self.run_action(
                        action, setup=setup + answer, version=version
                    )
                    output = result.stdout + result.stderr
                    self.assertEqual(result.returncode == 0, accepted, output)
                    self.assertEqual("PASS: " in result.stdout, accepted, output)
                    self.assertEqual("FAIL: " in result.stdout, not accepted, output)
                    # Only the check after a reboot waits for an answer.
                    waits = action == "rpm-start-recovered" and answer.endswith(
                        ("http=none\n", "http=500\n")
                    )
                    self.assertEqual(len(self.curl), 13 if waits else 1)
                    request = " " + self.curl[0] + " "
                    self.assertIn("/PKI/private/ca.crt ", request)
                    self.assertIn(" --cacert ", request)
                    self.assertTrue(request.endswith(" https://prod.lab.test:8443/help/ "))
                    self.assertNotRegex(request, " (-k|--insecure) ")

    def test_only_the_last_answer_after_a_reboot_counts(self):
        """A broken transfer can print its page first; it is not part of the next."""
        page = "<p>help-release-0.4.14</p>"
        for last, accepted in ((page, True), ("<p>other</p>", False)):
            with self.subTest(last=last):
                # curl's own --retry prints both answers to the same output.
                answers = (
                    "curl() {\n"
                    "    if [[ ! -e $root/broken ]]; then\n"
                    f'        touch "$root/broken"; echo "{page}"\n'
                    '        [[ " $* " == *" --retry "* ]] || return 18\n'
                    "    fi\n"
                    f"    echo '{last}'; printf '\\n200'\n"
                    "}\n"
                )
                result = self.run_action(
                    "rpm-start-recovered", setup=self.RECOVERED + answers
                )
                output = result.stdout + result.stderr
                self.assertEqual(result.returncode == 0, accepted, output)

    def test_a_failing_start_must_end_and_a_stop_must_hold(self):
        good = (
            "sleep() { :; }; wait_boot_service() { :; }; id() { echo 1001; }\n"
            'sudo() { shift; case $1 in tee) cat >/dev/null;; mkdir|rm) ;; *) "$@";; esac; }\n'
            "stopped=inactive count=5 more=0 limit='Start request repeated too quickly.'\n"
            'systemctl() { case $1 in show) echo "$stopped";; start) [[ -e $root/both ]];; esac; }\n'
            "journalctl() {\n"
            '    echo x >> "$root/asked"; asked=$(wc -l < "$root/asked")\n'
            '    [[ $asked -lt 4 ]] || touch "$root/both"\n'
            "    for ((i = 0; i < count + more * asked; i++)); do\n"
            '        echo "user-runtime-dir@1001.service: Failed with result"; echo "user@1001.service: Failed with result"\n'
            "    done\n"
            '    echo "user-runtime-dir@1001.service: $limit"; echo "user@1001.service: $limit"\n'
            "}\n"
        )
        result = self.run_action("rpm-start-limits", setup=good)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.expect("rpm-start-limits", [
            (good + fault, cause) for fault, cause in (
                ("stopped=active", "the stopped manager started again"),
                ('touch "$root/both"', "the manager started"),
                ("limit=", "user-runtime-dir@1001.service did not reach the start limit"),
                ("count=1", "was not repeated a few times and then ended"),
                ("more=1", "was not repeated a few times and then ended"),
            )
        ])  # fmt: skip

    def test_only_helps_data_is_deleted(self):
        def block(action):
            text = REMOTE[REMOTE.index("\n" + action + ")\n") + len(action) + 3 :]
            return text[: text.index("\n    ;;\n")] + "\n"

        function = REMOTE[REMOTE.index("\nother_data() {") :]
        # podman: a volume is a directory; help-old is in use while held exists.
        created = (
            function[: function.index("\n}\n") + 3]
            + 'state="$install_root/state"; mkdir -p "$state/platform" "$state/help" "$root/v"\n'
            'echo a > "$state/platform/config.yaml"\n'
            'mkdir "$state/platform/files"; echo a > "$state/platform/files/platform-routes.tar"\n'
            'as_product() { "$@"; }\n'
            "podman() {\n"
            '  case "$1 $2" in\n'
            '    "volume create") mkdir "$root/v/$3";;\n'
            '    "volume inspect") [[ -d $root/v/$5 ]] && echo "$root/v/$5";;\n'
            '    "volume ls") ls "$root/v";;\n'
            '    "create "*) touch "$root/held";;\n'
            '    "rm "*) rm "$root/held";;\n'
            "  esac\n"
            "}\n" + block("rpm-volumes")
        )
        self.expect("rpm-volume-released", [(created + 'rm -r "$root/v/help-old"', "help-old is gone")])
        deleted = (
            created + 'rm -r "$root/v/help-data"\n' + block("rpm-volume-released")
            + 'rm -r "$root/v/help-old" "$state/help"\n'
            # As on the lab: platform's routes are written again without help's.
            'echo b > "$state/platform/files/platform-routes.tar"\n'
        )
        result = self.run_action("rpm-data-deleted", setup=deleted)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.expect("rpm-data-deleted", [
            (deleted + fault, cause) for fault, cause in (
                ('mkdir "$root/v/help-data"', "a volume of help is left"),
                ('mkdir "$state/help"', "is left"),
                ('touch "$state/pending-operation.json"', "is left"),
                ('rm -r "$root/v/helpdesk-data"', "could not be read"),
                ('rm "$root/v/platform-data/content"', "other data than help's changed"),
                ('echo b > "$state/platform/config.yaml"', "other data than help's changed"),
                ('echo b > "$state/platform/files/other.tar"', "other data than help's changed"),
            )
        ])  # fmt: skip

    def test_the_override_and_the_replacement_are_seen_in_what_runs(self):
        for action, name, good in (
            ("rpm-override-check", "as_product", "kept"),
            ("rpm-other-content", "curl", "204"),
        ):
            for value in (good, "404"):
                with self.subTest(action=action, value=value):
                    result = self.run_action(action, setup=f"{name}() {{ echo {value}; }}")
                    self.assertEqual(result.returncode, int(value != good), result.stdout)

    def test_the_uninstall_is_interrupted_only_after_it_began(self):
        # A stand-in for <product>: records the uninstall, then waits to be stopped.
        text = (
            "#!/usr/bin/env python3\nimport json, os, signal, sys, time\n"
            # Tests started in the background inherit an ignored Ctrl+C.
            "signal.signal(signal.SIGINT, signal.default_int_handler)\n"
            "try:\n    if os.environ['BEGINS'] == '1':\n"
            "        with open(os.environ['PENDING'], 'w') as record:\n"
            "            json.dump({'operation': 'uninstall'}, record)\n"
            "        time.sleep(60)\n"
            "except KeyboardInterrupt:\n    sys.exit(130)\n"
        )
        setup = (
            'state="$root/state"; mkdir -p "$state" "$install_root/config/containers/systemd" "$root/bin"\n'
            f'printf %s {shlex.quote(text)} > "$root/bin/myproduct"; chmod 755 "$root/bin/myproduct"\n'
            'export PATH="$root/bin:$PATH" PENDING="$state/pending-operation.json" BEGINS=1\n'
            'as_product() { "$@"; }\n'
        )
        kube = 'touch "$install_root/config/containers/systemd/myproduct-platform.kube"\n'
        action = "rpm-uninstall-interrupted"
        result = self.run_action(action, setup=setup + kube)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.expect(action, [(setup, "too late")])
        result = self.run_action(action, setup=setup + kube + "export BEGINS=0\n")
        self.assertIn("not an uninstall interrupted", result.stderr)
        self.assertEqual(result.returncode, 1)

    def test_other_platform_content_changes_the_real_manifest(self):
        line = re.search(r"(?m)^    sed -i (.*) \"\$config\"$", REMOTE[REMOTE.index("\nrpm-other-platform)") :])
        manifest = manual_run.ROOT / "components/platform/manifests/20-proxy-config.yaml"
        changed = subprocess.run(["bash", "-c", f"sed {line[1]} {shlex.quote(str(manifest))}"],
                                 capture_output=True, text=True, check=True).stdout  # fmt: skip
        config = yaml.safe_load(changed)["data"]["default.conf.template"]
        self.assertIn("\n    location = /other-content { return 204; }\n", config)

    def test_restart_checks_read_every_line(self):
        # A check that stops reading early makes its producer fail with SIGPIPE:
        # an unchanged platform must pass.
        self.assertEqual(self.run_action("rpm-upgrade-check").returncode, 0)
        self.assertEqual(self.run_action("rpm-no-restart").returncode, 0)
        restarted = 'echo "myproduct-platform.service p9" > "$root/invocations-now"'
        self.expect("rpm-upgrade-check", [
            (restarted, "platform restarted"),
            ('echo old > "$root/help-page"', "/help/ does not serve help 0.4.14"),
        ])  # fmt: skip
        self.expect("rpm-no-restart", [(restarted, "a service restarted")])
        help_restarted = (
            'printf "myproduct-platform.service p1\\nmyproduct-help.service h2\\n"'
            ' > "$root/invocations-now"'
        )
        self.assertEqual(
            self.run_action("rpm-reinstall-check", setup=help_restarted).returncode, 0
        )
        self.expect("rpm-reinstall-check", [
            ("", "expected platform and one restarted help service"),
            ('printf "myproduct-platform.service p1\\n" > "$root/invocations-now"',
             "expected platform and one restarted help service"),
            (('printf "myproduct-platform.service p9\\nmyproduct-help.service h2\\n"'
              ' > "$root/invocations-now"'), "platform restarted"),
        ])  # fmt: skip

    def test_before_upgrade_requires_the_credentials_taken(self):
        result = self.run_action("rpm-before-upgrade")
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.expect("rpm-before-upgrade", [
            ('mkdir -p "$install_root/incoming/platform"', "credentials sent with scp left"),
        ])  # fmt: skip

    def test_interrupted_check(self):
        old = 'state="$root/state"; mkdir -p "$state/installed"; printf "0.4.13\\n1\\n" > "$state/installed/help"'
        result = self.run_action("rpm-interrupted-check", setup=old)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.expect("rpm-interrupted-check", [
            (old.replace("0.4.13", "0.4.14"), "help is completed at 0.4.14 build 1, not left at 0.4.13 build 1"),
        ])  # fmt: skip

    def test_strict_umask_configures_both_pam_stacks(self):
        line = "session optional pam_umask.so umask=0077 nousergroups"
        remote = REMOTE.replace("/etc/pam.d/", "$root/")
        # postlogin already has the rule via its authselect symlink.
        # The setup must add the other rule without duplicating this one.
        setup = (
            f'echo {shlex.quote(line)} > "$root/authselect"; '
            'ln -s "$root/authselect" "$root/postlogin"; '
            'touch "$root/systemd-user"'
        )
        with mock.patch(__name__ + ".REMOTE", remote):
            result = self.run_action("rpm-strict-umask", setup=setup)
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            self.assertEqual(
                [part.split(":", 1)[1] for part in result.stdout.splitlines()],
                [line, line],
            )
            self.expect(
                "rpm-strict-umask",
                [(setup + '; rm "$root/systemd-user"', "missing PAM stack")],
            )

    def test_umask_check_reports_every_account(self):
        manager = (
            "id() { echo 1234; }; "
            'systemctl() { [[ "$*" == "show --property=MainPID --value user@1234.service" ]] '
            "|| return 1; echo $$; }; "
            "user_service() { echo 0077; }; "
            'as_product() { [[ "$*" == "journalctl --user --unit myproduct-platform.service --lines=1 --quiet --output=json --no-pager" ]] '
            """|| return 1; echo '{"MESSAGE":"private journal record"}'; }; umask 077"""
        )
        result = self.run_action("rpm-umask-check", setup=manager)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn(
            "umask: administrator 0077, sudo 0077, myproduct-ops user manager 0077",
            result.stdout,
        )
        self.assertIn("umask: myproduct-platform.service 0077", result.stdout)
        self.assertIn("umask: myproduct-help.service 0077", result.stdout)
        self.assertIn("can read its service journal", result.stdout)
        self.assertNotIn("private journal record", result.stdout + result.stderr)
        self.expect("rpm-umask-check", [
            (manager + "; systemctl() { echo 0; }", "no user manager of myproduct-ops"),
            (manager + "; umask 022", "the administrator's umask is 0022"),
            (manager + '; sudo() { [[ $1 == -n ]] && shift; (umask 022; "$@"); }',
             "the umask under sudo is 0022"),
            (manager + "; awk() { echo 0022; }", "the user manager's umask is 0022"),
            (manager + "; awk() { :; }", "the user manager's umask is "),
            (manager + '; user_service() { [[ ${*: -1} == myproduct-help.service ]] && echo 0022 || echo 0077; }',
             "myproduct-help.service has UMask=0022"),
            (manager + "; as_product() { return 1; }", "cannot read its service journal"),
            (manager + "; as_product() { :; }", "no readable platform service journal record"),
        ])  # fmt: skip

    def test_nothing_changed_after_the_preflight_stop(self):
        fresh = 'rm -r "$install_root"'
        result = self.run_action("rpm-nothing-changed", ["myproduct-tools"], fresh)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.expect("rpm-nothing-changed", [
            (fresh + '; echo myproduct-help-0.4.13 >> "$root/db"', "a package was installed"),
            ("", "was created"),
        ], ["myproduct-tools"])  # fmt: skip


class PortTests(unittest.TestCase):
    """remote.sh's own listener on this machine, with systemd replaced."""

    def run_action(self, action, port, stubs):
        start = "port-taken|port-taken-loopback" if "taken" in action else action
        body = REMOTE.split(f"\n{start})\n", 1)[1].split("\n    ;;\n", 1)[0]
        head = f"set -euo pipefail\naction={action} port={port}\n"
        return subprocess.run(["bash", "-c", head + stubs + body], capture_output=True,
                              text=True, check=False)  # fmt: skip

    def test_the_listener_is_on_the_address_the_step_needs(self):
        with tempfile.TemporaryDirectory() as directory:
            # The unit: its command in the background, stopped by its process ID.
            stubs = f"""sudo() {{
    case "$*" in
        *systemd-run*) while [[ $1 != /usr/bin/python3 ]]; do shift; done
                       "$@" >/dev/null 2>&1 & echo $! >{directory}/pid;;
        # As systemd: until the process has ended.
        *" stop "*) pid=$(cat {directory}/pid); kill "$pid"
                    while grep -q . "/proc/$pid/cmdline" 2>/dev/null; do sleep 0.02; done;;
    esac
}}
ss() {{
    python3 - "$2" <<'SOCKETS'
import re, sys
found = re.search(r"(?:src ([0-9.]+)|sport = ):([0-9]+)", sys.argv[1])
for line in open("/proc/net/tcp").readlines()[1:]:
    address, state = line.split()[1], line.split()[3]
    host, port = address.split(":")
    shown = ".".join(str(byte) for byte in reversed(bytes.fromhex(host)))
    if state == "0A" and int(port, 16) == int(found[2]) and found[1] in (None, shown):
        print("LISTEN", shown)
SOCKETS
}}
"""
            with socket.socket() as probe:
                probe.bind(("127.0.0.1", 0))
                port = probe.getsockname()[1]
            for action, address in (
                ("port-taken", "0.0.0.0"),
                ("port-taken-loopback", "127.0.0.1"),
            ):
                with self.subTest(action=action):
                    result = self.run_action(action, port, stubs)
                    self.assertEqual(result.returncode, 0, result.stdout + result.stderr)  # fmt: skip
                    self.assertIn(f"another program uses {address}:{port}", result.stdout)  # fmt: skip
                    result = self.run_action("port-released", port, stubs)
                    self.assertEqual(result.returncode, 0, result.stdout + result.stderr)  # fmt: skip

    def test_a_port_that_is_not_as_the_step_says_is_found(self):
        quiet = "sudo() { :; }\nsleep() { :; }\nss() { %s; }\n"
        result = self.run_action("port-taken", 9443, quiet % ":")
        self.assertIn("FAIL: nothing listens on 0.0.0.0:9443", result.stdout)
        self.assertEqual(result.returncode, 1)
        result = self.run_action("port-released", 9443, quiet % "echo LISTEN")
        self.assertIn("FAIL: port 9443 is still in use", result.stdout)
        self.assertEqual(result.returncode, 1)


class ReleaseProtectionTests(unittest.TestCase):
    """rpm-release-protection: each attempt, run as the account, must be refused.

    The probe's Python runs with pathlib's changing operations replaced: all
    refuse (PermissionError) except the one ALLOW names, which then "succeeds"
    without changing anything; ERROR names one that fails for another reason.
    """

    PRELUDE = (
        "import io, os, pathlib\n"
        "ALLOW, ERROR = os.environ.get('ALLOW', ''), os.environ.get('ERROR', '')\n"
        "def replace(name):\n"
        "    def operation(self, *args, **kwargs):\n"
        "        if ALLOW == name + ':' + self.name:\n"
        "            return io.BytesIO() if name == 'open' else None\n"
        "        if ERROR == name:\n"
        "            raise FileNotFoundError(2, 'gone')\n"
        "        raise PermissionError(13, 'denied')\n"
        "    setattr(pathlib.Path, name, operation)\n"
        "for name in ('open', 'touch', 'symlink_to', 'rename', 'unlink', 'chmod', 'mkdir'):\n"
        "    replace(name)\n"
    )

    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.tree = (
            Path(directory.name) / "myproduct/releases/myproduct-platform-0.4.14"
        )
        (self.tree / "deployment").mkdir(parents=True)
        (self.tree / "deployment/__init__.py").write_text("")
        start = "<<'RELEASE_PROTECTION'\n"
        body = REMOTE[REMOTE.index(start) + len(start) :]
        self.source = body[: body.index("\nRELEASE_PROTECTION\n")]

    def probe(self, uid=None, allow="", error=""):
        return subprocess.run(
            [sys.executable, "-", str(self.tree), str(os.geteuid() if uid is None else uid)],
            input=self.PRELUDE + self.source, env=dict(os.environ, ALLOW=allow, ERROR=error),
            capture_output=True, text=True, check=False,
        )  # fmt: skip

    def test_all_refused_passes(self):
        result = self.probe()
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn("PASS: runtime UID confirmed", result.stdout)

    def test_each_permitted_change_fails_for_its_own_attempt(self):
        for allow, label in (
            ("open:__init__.py", "append to a packaged file"),
            ("touch:added.py", "add a module"),
            ("symlink_to:linked", "add a symlink"),
            ("rename:myproduct-platform-0.4.14", "rename the release"),
            ("unlink:__init__.py", "remove a packaged file"),
            ("chmod:myproduct-platform-0.4.14", "change release permissions"),
            ("mkdir:protection-probe-new-release", "add a release"),
            ("rename:releases", "rename releases"),
            ("rename:myproduct", "rename the product root"),
        ):
            with self.subTest(label=label):
                result = self.probe(allow=allow)
                self.assertEqual(result.returncode, 1, result.stdout)
                self.assertIn("FAIL: runtime account could " + label, result.stderr)

    def test_a_probe_that_cannot_prove_anything_fails(self):
        result = self.probe(uid=os.geteuid() + 1)
        self.assertIn("FAIL: protection probe ran as the wrong UID", result.stderr)
        result = self.probe(error="chmod")
        self.assertIn(
            "FAIL: protection probe could not test: change release permissions",
            result.stderr,
        )
        (self.tree / "deployment/__init__.py").unlink()
        result = self.probe()
        self.assertIn("FAIL: protection probe target is missing", result.stderr)

    def test_the_action_runs_the_probe_as_the_account(self):
        body = REMOTE[REMOTE.index("\nrpm-release-protection)\n") + 25 :]
        body = body[: body.index("\n    ;;\n")]
        self.assertIn(
            'sudo -n -u "$service_user" python3 - "$tree" "$(id -u "$service_user")"',
            body,
        )
        # Without the account's restrictions every attempt works: the action fails.
        stubs = (
            'rpm() { case "$1" in -qa) echo myproduct-platform-0.4.14;; -V) return 0;; esac; }\n'
            "id() { command id -u; }\n"
            'sudo() { [[ $1 == -n ]] && shift; [[ $1 == -u ]] && shift 2; "$@"; }\n'
        )
        result = subprocess.run(
            ["bash", "-c", "set -euo pipefail\n" + stubs + body],
            env=dict(os.environ, product_name="myproduct", bundle="platform",
                     service_user="myproduct-ops", release_root=str(self.tree.parent)),
            capture_output=True, text=True, check=False,
        )  # fmt: skip
        self.assertEqual(result.returncode, 1, result.stdout)
        self.assertIn(
            "FAIL: runtime account could append to a packaged file", result.stderr
        )


if __name__ == "__main__":
    unittest.main()
