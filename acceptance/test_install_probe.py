"""Local checks of the --install-probe scenario, without lab hosts.

The case script runs against stand-in commands (sudo, rpm, ausearch), the
mount check against a temporary directory, and the scenario's order against
a stand-in harness. Each check has a case that fails for the defect it reports.
"""

import contextlib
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

import install_probe
import manual_run

ROOT = Path(__file__).resolve().parents[1]


def write(path, text, mode=0o755):
    path.write_text(text)
    path.chmod(mode)


class StandIns:
    """A bin directory with stand-ins for the host commands the scripts use."""

    def __init__(self, directory):
        self.bin = Path(directory) / "bin"
        self.bin.mkdir()
        self.state = Path(directory) / "installed"
        write(self.bin / "sudo", '#!/bin/bash\n[[ $1 == -n ]] && shift\nexec "$@"\n')
        write(self.bin / "sleep", "#!/bin/sh\nexit 0\n")
        # rpm -q --queryformat and -V for one package, from a state file; as
        # rpm, a missing package exits 1 with its own message.
        write(
            self.bin / "rpm",
            f"""#!/bin/bash
state={self.state}
if [[ -e $state.broken ]]; then echo 'error: cannot open Packages index'; exit 1; fi
case "$1 $2" in
    "-q --queryformat")
        if [[ -s $state ]]; then printf '%s\\n' "$(cat "$state")"
        else echo "package ${{@: -1}} is not installed"; exit 1; fi;;
    "-V "*) [[ ! -e $state.changed ]];;
    *) exit 9;;
esac
""",
        )
        # AUSEARCH: none (no events), events (three records), node (the same
        # with node= prefixes), empty or unknown (exit 0 without a known
        # record) or broken.
        write(
            self.bin / "ausearch",
            """#!/bin/bash
events() {
    printf '%s\\n' '----' "${1}type=FANOTIFY msg=audit(1): resp=2" \\
        "${1}type=SYSCALL msg=audit(1): comm=sh" "${1}type=AVC msg=audit(2): denied" \\
        "${1}type=USER_AVC msg=audit(3): denied"
}
case ${AUSEARCH:-none} in
    none) echo '<no matches>' >&2; exit 1;;
    events) events ''; exit 0;;
    node) events 'node=prod '; exit 0;;
    empty) exit 0;;
    unknown) echo 'denied by policy at 12:00'; exit 0;;
    *) echo 'Error opening log' >&2; exit 10;;
esac
""",
        )

    def environment(self, **extra):
        return dict(os.environ, PATH=f"{self.bin}:{os.environ['PATH']}", **extra)


class VersionAndLineTests(unittest.TestCase):
    def test_fixture_versions_surround_the_current_tools_version(self):
        self.assertEqual(manual_run.tools_versions("0.3.13"), ("0.3.12", "0.3.14"))
        for value in ("0.3.0", "0.3", "0.3.13-rc.1", ""):
            with self.subTest(value=value), self.assertRaises(ValueError):
                manual_run.tools_versions(value)
        current = (ROOT / "tools/VERSION").read_text().strip()
        manual_run.tools_versions(current)

    def test_the_tools_line_is_the_manuals_with_only_the_answer_given(self):
        manual = manual_run.command(
            "tools", dict.fromkeys(("account", "host", "ip", "port"), "") | {
                "delivery": install_probe.MEDIUM, "product": "cedar"})  # fmt: skip
        line = install_probe.tools_line("cedar")
        self.assertEqual(line, manual.replace("sudo dnf ", "sudo -n dnf -y ", 1))
        self.assertEqual(
            line,
            "sudo -n dnf -y --disablerepo='*' install /mnt/probe/cedar-tools.rpm",
        )
        self.assertEqual(
            install_probe.tools_line("cedar", "tools-exception"),
            "sudo -n dnf -y --disablerepo='*' --setopt=localpkg_gpgcheck=0 install "
            "/mnt/probe/cedar-tools.rpm",
        )

    def test_a_changed_manual_line_stops_the_probe(self):
        unchecked = "sudo dnf --setopt=localpkg_gpgcheck=0 install /mnt/probe/cedar-tools.rpm"
        for step, text in (
            ("tools", "sudo rpm -U /mnt/probe/cedar-tools.rpm"),
            ("tools", unchecked),
            ("tools-exception", "sudo dnf install /mnt/probe/cedar-tools.rpm"),
        ):
            with (
                self.subTest(step=step, text=text),
                mock.patch.object(manual_run, "command", return_value=text),
                self.assertRaises(ValueError),
            ):
                install_probe.tools_line("cedar", step)


class CaseScriptTests(unittest.TestCase):
    """The case script, run locally against stand-in host commands."""

    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.hosts = StandIns(directory.name)

    def run_case(self, command, mask="077", before=None, **extra):
        script = install_probe.case_script("06-test", command, "cedar", before)
        return subprocess.run(
            # As the harness runs remote scripts: bash -se.
            ["bash", "-e", "-c", f"umask {mask}\n" + script],
            capture_output=True,
            text=True,
            env=self.hosts.environment(**extra),
            check=False,
        )

    def test_a_failing_command_is_recorded_and_indented(self):
        result = self.run_case('echo "Error: boom"; echo second; exit 3')
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertNotRegex(result.stdout, r"(?m)^(Error|FAIL):")
        probe = install_probe.parse(result.stdout, "06-test")
        keys = ("exit", "denials", "before", "after", "verify_before", "verify_after")
        self.assertEqual(
            {k: probe[k] for k in keys},
            {"exit": 3, "denials": 0, "before": "none", "after": "none",
             "verify_before": "none", "verify_after": "none"},
        )  # fmt: skip
        self.assertEqual(probe["message"], ["Error: boom", "second"])

    def test_installed_tools_are_reported_with_their_verification(self):
        self.hosts.state.write_text("0.3.13")
        probe = install_probe.parse(self.run_case("true").stdout, "06-test")
        self.assertEqual(
            [probe[k] for k in ("before", "after", "verify_before", "verify_after")],
            ["0.3.13", "0.3.13", "ok", "ok"],
        )
        changed = Path(str(self.hosts.state) + ".changed")
        probe = install_probe.parse(self.run_case(f"touch {changed}").stdout, "06-test")
        self.assertEqual((probe["verify_before"], probe["verify_after"]),
                         ("ok", "changed"))  # fmt: skip

    def test_a_case_stops_before_its_command_on_another_starting_state(self):
        marker = Path(self.hosts.bin.parent) / "ran"
        self.hosts.state.write_text("0.3.14")
        result = self.run_case(f"touch {marker}", before="0.3.13")
        self.assertEqual(result.returncode, 4)
        self.assertIn(
            "FAIL: 06-test started with tools 0.3.14, expected 0.3.13", result.stdout
        )
        result = self.run_case(f"touch {marker}", before="none")
        self.assertIn("started with tools 0.3.14, expected none", result.stdout)
        Path(str(self.hosts.state) + ".changed").touch()
        result = self.run_case(f"touch {marker}", before="0.3.14")
        self.assertEqual(result.returncode, 4)
        self.assertIn("changed tools files before the command", result.stdout)
        self.assertFalse(marker.exists())
        Path(str(self.hosts.state) + ".changed").unlink()
        probe = install_probe.parse(
            self.run_case("true", before="0.3.14").stdout, "06-test"
        )
        self.assertEqual(probe["before"], "0.3.14")

    def test_a_failed_rpm_lookup_is_not_recorded_as_no_tools(self):
        broken = Path(str(self.hosts.state) + ".broken")
        broken.touch()
        result = self.run_case("true")
        self.assertEqual(result.returncode, 4)
        self.assertIn(
            "FAIL: rpm -q cedar-tools failed before the command", result.stdout
        )
        self.assertIsNone(install_probe.RESULT.search(result.stdout))
        broken.unlink()
        result = self.run_case(f"touch {broken}")
        self.assertEqual(result.returncode, 4)
        self.assertIn("failed after the command", result.stdout)
        # Two installed versions are not one version.
        broken.unlink()
        self.hosts.state.write_text("0.3.13\n0.3.14")
        self.assertEqual(self.run_case("true").returncode, 4)

    def test_the_command_changes_the_installed_version(self):
        command = f"printf 0.3.14 > {self.hosts.state}"
        probe = install_probe.parse(self.run_case(command).stdout, "06-test")
        self.assertEqual((probe["before"], probe["after"]), ("none", "0.3.14"))

    def test_events_are_counted_and_shown_indented(self):
        for mode in ("events", "node"):
            with self.subTest(mode=mode):
                result = self.run_case("true", AUSEARCH=mode)
                probe = install_probe.parse(result.stdout, "06-test")
                self.assertEqual(probe["denials"], 3)
                self.assertIn("type=AVC msg=audit(2): denied", result.stdout)
                self.assertNotRegex(result.stdout, r"(?m)^(node=\S+ )?type=")

    def test_events_in_an_unknown_format_fail_the_case(self):
        for mode in ("empty", "unknown"):
            with self.subTest(mode=mode):
                result = self.run_case("true", AUSEARCH=mode)
                self.assertEqual(result.returncode, 4)
                self.assertIn("none in a known record format", result.stdout)
                self.assertIsNone(install_probe.RESULT.search(result.stdout))

    def test_a_failed_audit_lookup_fails_the_case(self):
        result = self.run_case("true", AUSEARCH="broken")
        self.assertEqual(result.returncode, 4)
        self.assertIn("FAIL: ausearch exited 10", result.stdout)
        self.assertIsNone(install_probe.RESULT.search(result.stdout))

    def test_a_wrong_umask_fails_before_the_command(self):
        marker = Path(self.hosts.bin.parent) / "ran"
        result = self.run_case(f"touch {marker}", mask="022")
        self.assertEqual(result.returncode, 4)
        self.assertIn("FAIL: umask is not 0077", result.stdout)
        self.assertFalse(marker.exists())


class ResultTests(unittest.TestCase):
    LINE = (
        "PROBE case=07-x exit=0 denials=0 before=none after=0.3.13 "
        "verify_before=none verify_after=ok\n"
    )

    def test_exactly_one_line_of_this_case(self):
        output = "| first\n| second\n| third\n| fourth\n| fifth\n| sixth\n| last\n"
        result = install_probe.parse(output + self.LINE, "07-x")
        self.assertEqual(
            result["message"], ["first", "second", "third", "fifth", "sixth", "last"]
        )
        for text in ("", self.LINE * 2, self.LINE.replace("07-x", "07-y")):
            with self.subTest(text=text), self.assertRaises(RuntimeError):
                install_probe.parse(text, "07-x")

    def test_each_expectation_is_checked(self):
        result = install_probe.parse(self.LINE, "07-x")
        install_probe.check(result, status=0, after="0.3.13", denials=0)
        for expected in ({"status": 1}, {"after": "none"}, {"denials": 1}):
            with self.subTest(expected=expected), self.assertRaises(RuntimeError):
                install_probe.check(result, **expected)
        changed = install_probe.parse(self.LINE.replace("=ok", "=changed"), "07-x")
        with self.assertRaisesRegex(RuntimeError, "rpm -V.*after"):
            install_probe.check(changed)
        install_probe.check(dict(result, exit=126, denials=3))  # recorded only


class MediumTests(unittest.TestCase):
    """The mount check, run against a directory and stand-in mount commands."""

    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.hosts = StandIns(directory.name)
        self.medium = Path(directory.name) / "medium"
        self.medium.mkdir()
        self.medium.chmod(0o755)
        write(self.medium / "install.sh", "#!/bin/sh\n")
        write(self.medium / "cedar-tools.rpm", "", 0o644)
        for name in ("mountpoint", "ls"):
            write(self.hosts.bin / name, f"#!/bin/bash\n"
                  f"[[ {name} == ls && $1 != -*Z* ]] && exec /bin/ls \"$@\"\nexit 0\n")  # fmt: skip
        self.options = "ro,nosuid,nodev,noexec,relatime"

    def check(self, names=("cedar-tools.rpm", "install.sh")):
        write(self.hosts.bin / "findmnt", f"#!/bin/sh\necho iso9660 {self.options}\n")
        with mock.patch.object(install_probe, "MEDIUM", str(self.medium)):
            script = install_probe.prod_mount_script("/base", list(names))
        return subprocess.run(["bash", "-c", script], capture_output=True, text=True,
                              env=self.hosts.environment(), check=False)  # fmt: skip

    def test_the_delivery_on_a_restricted_mount_passes(self):
        result = self.check()
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_each_missing_mount_option_fails(self):
        for option in ("ro", "noexec", "nosuid", "nodev"):
            with self.subTest(option=option):
                self.options = ",".join(
                    o
                    for o in ["ro", "nosuid", "nodev", "noexec", "relatime"]
                    if o != option
                )
                result = self.check()
                self.assertEqual(result.returncode, 1)
                self.assertIn("lacks " + option, result.stdout)

    def test_other_content_or_a_lost_mode_fails(self):
        result = self.check(names=("install.sh",))
        self.assertIn("FAIL:", result.stdout)
        (self.medium / "install.sh").chmod(0o644)
        result = self.check()
        self.assertIn("install.sh lost its mode 0755", result.stdout)

    def test_a_medium_other_accounts_cannot_read_fails(self):
        rpm = self.medium / "cedar-tools.rpm"
        rpm.chmod(0o600)
        self.assertIn("has mode 600, not 644", self.check().stdout)
        rpm.chmod(0o644)
        self.medium.chmod(0o700)
        self.assertIn("has mode 700, not 755", self.check().stdout)


class DevScriptTests(unittest.TestCase):
    def test_the_dev_scripts_are_valid_bash(self):
        for script in (
            manual_run.tools_fixtures_script(
                "a/b", "cedar", ["0.3.12", "0.3.14"], "probe/fixtures"
            ),
            install_probe.dev_iso_script("a/b", "cedar"),
            install_probe.FACTS,
            install_probe.GPGCHECK_ON,
        ):
            subprocess.run(["bash", "-n", "-c", script], check=True)

    def test_the_image_holds_the_delivery_and_an_executable_script(self):
        with tempfile.TemporaryDirectory() as directory:
            base = Path(directory)
            hosts = StandIns(directory)
            (base / "src/dist/delivery").mkdir(parents=True)
            (base / "src/dist/delivery/cedar-tools.rpm").write_text("")
            # The stand-in image writer copies the tree it was given.
            write(hosts.bin / "xorriso", '#!/bin/bash\nout=; while (($#)); do\n'
                  '[[ $1 == -o ]] && { out=$2; shift; }; last=$1; shift; done\n'
                  'cp -a "$last" "$out.tree"; touch "$out"\n')  # fmt: skip
            installed = base / "dnf-args"
            write(
                hosts.bin / "dnf",
                f'#!/bin/bash\n[[ $DNF == ok ]] && echo "$@" > {installed}\n',
            )

            def make_image(dnf):
                return subprocess.run(
                    ["bash", "-c", "umask 077\n" + install_probe.dev_iso_script(str(base), "cedar")],
                    capture_output=True, text=True, env=hosts.environment(DNF=dnf), check=False,
                )  # fmt: skip

            result = make_image("broken")
            self.assertEqual(result.returncode, 1)
            self.assertIn("FAIL: dnf could not install xorriso on DEV", result.stdout)
            result = make_image("ok")
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            self.assertEqual(installed.read_text(), "-y -q install xorriso\n")
            tree = base / "probe/delivery.iso.tree"
            script = tree / "install.sh"
            self.assertEqual(script.stat().st_mode & 0o777, 0o755)
            self.assertEqual(
                script.read_text(), install_probe.INSTALL_SH.format(product="cedar")
            )
            self.assertIn("$(id -un)", script.read_text())
            rpm = tree / "cedar-tools.rpm"
            self.assertEqual(rpm.stat().st_mode & 0o777, 0o644)
            self.assertEqual(tree.stat().st_mode & 0o777, 0o755)


class FactsTests(unittest.TestCase):
    def test_a_failed_rpm_policy_lookup_stops_the_step(self):
        with tempfile.TemporaryDirectory() as directory:
            hosts = StandIns(directory)
            for name, body in {
                "getenforce": "echo Enforcing",
                "systemctl": "echo active",
                "grep": "echo trust=rpmdb",
                "fapolicyd-cli": "echo rules",
                "python3": "echo dnf",
                "rpm": '[[ $RPM_EVAL == ok ]] && echo 1 || exit 1',
            }.items():  # fmt: skip
                write(hosts.bin / name, f"#!/bin/bash\n{body}\n")
            for outcome, code in (("ok", 0), ("broken", 1)):
                with self.subTest(outcome=outcome):
                    result = subprocess.run(
                        ["bash", "-se"], input=install_probe.FACTS, text=True,
                        capture_output=True, check=False,
                        env=hosts.environment(RPM_EVAL=outcome),
                    )  # fmt: skip
                    self.assertEqual(result.returncode, code, result.stdout)
                    if code == 0:
                        self.assertIn("rpm _pkgverify_level: 1", result.stdout)


class GpgcheckTests(unittest.TestCase):
    """GPGCHECK_ON against a copy of dnf.conf and a stand-in dnf module."""

    def run_script(self, text, applied):
        with tempfile.TemporaryDirectory() as directory:
            hosts = StandIns(directory)
            conf = Path(directory) / "dnf.conf"
            conf.write_text(text)
            (Path(directory) / "dnf.py").write_text(
                "import os\n"
                "class Base:\n"
                "    class conf:\n"
                "        localpkg_gpgcheck = os.environ['APPLIED'] == '1'\n"
                "        def read(): pass\n"
            )
            # python3 -I -c CODE, with the stand-in dnf module importable.
            write(hosts.bin / "python3", f"#!/bin/bash\nexec {sys.executable} -c "
                  f"'import sys; sys.path.insert(0, \"{directory}\"); exec(sys.argv[1])' \"$3\"\n")  # fmt: skip
            script = install_probe.GPGCHECK_ON.replace("/etc/dnf/dnf.conf", str(conf))
            result = subprocess.run(
                ["bash", "-se"], input=script, capture_output=True, text=True,
                env=hosts.environment(APPLIED=applied), check=False,
            )  # fmt: skip
            return result, conf.read_text()

    def test_the_setting_is_written_and_applied(self):
        for text in ("[main]\ngpgcheck=1\n", "[main]\nlocalpkg_gpgcheck=0\n"):
            with self.subTest(text=text):
                result, written = self.run_script(text, applied="1")
                self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
                self.assertIn("localpkg_gpgcheck=1\n", written)
                self.assertNotIn("localpkg_gpgcheck=0", written)

    def test_a_line_dnf_does_not_apply_fails(self):
        result, _ = self.run_script("[main]\n", applied="0")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("FAIL: dnf does not apply localpkg_gpgcheck=1", result.stdout)


class FakeRun:
    """A harness stand-in: steps run in order and stop at the first failure.

    PROD's installed tools version is state: each case starts from the
    version the previous case or the reset left, and a case script that
    names another starting version fails as the real one does. The setup
    commands act on the fixture they name as dnf would: install only
    upgrades, downgrade only downgrades. Every script sent over SSH is kept
    with its step for running locally.
    """

    def __init__(self, folder, product="cedar", results=None):
        self.folder = Path(folder)
        self.id = "probe-test"
        self.product = product
        self.cfg = {"HTTPS_PORT": "9443"}
        # The names on the image, as DEV lists them.
        self.delivery = [
            f"cedar-{component}-{version}-1-{version}-1.noarch.rpm"
            for component in ("platform", "help")
            for version in [manual_run.demo_version(component)]
        ] + ["cedar-tools.rpm"]
        self.meta = {}
        self.steps = []
        self.commands = []
        self.scripts = []
        self.finished = False
        self.results = results or {}
        self.tools = (ROOT / "tools/VERSION").read_text().strip()
        self.installed = "none"

    def step(self, name, action):
        self.steps.append(name)
        action()

    def write(self, text):
        pass

    def host(self, role):
        return "lab@" + role.lower()

    def guest(self, role, action, *args, **kwargs):
        self.commands.append((role, action))

    def reset(self, role):
        self.commands.append((role, "reset"))
        self.installed = "none"

    def command(self, args, script=None):
        self.commands.append(tuple(map(str, args)))
        if args[0] == "scp" and not str(args[-1]).startswith("lab@"):
            Path(args[-1]).write_text("copy")
        return ""

    def ssh(self, role, script):
        self.scripts.append((self.steps[-1], role, script))
        if self.steps[-1] == "04-iso":
            return "".join(f"-rw-r--r--. 1 lab lab 1 {name}\n" for name in self.delivery)
        found = re.search(r"^case_id='?([\w-]+)'?$", script, re.MULTILINE)
        if not found:
            return ""
        case = found[1]
        if case in self.results:
            exit_status, denials, before, after, message = self.results[case]
        else:
            before = self.installed
            exit_status, denials, after, message = self.dnf(script) or self.expected(
                case
            )
        found = re.search(r"^expected='?([\w.]*)'?$", script, re.MULTILINE)
        expected = found[1] if found else ""
        if expected and before != expected:
            # The case script's own stop, as run.ssh reports a FAIL: line.
            raise RuntimeError(
                f"FAIL: {case} started with tools {before}, expected {expected}"
            )
        self.installed = after
        verify = {v: "none" if v == "none" else "ok" for v in (before, after)}
        return (f"| {message}\nPROBE case={case} exit={exit_status} denials={denials} "
                f"before={before} after={after} "
                f"verify_before={verify[before]} verify_after={verify[after]}\n")  # fmt: skip

    def dnf(self, script):
        """The result of a setup command on a probe fixture, or None."""
        found = re.search(
            r" (install|downgrade) \S*/probe/fixtures/cedar-tools-([\d.]+)-1\.noarch\.rpm",
            script,
        )
        if not found:
            return None
        action, version = found[1], found[2]
        installed = self.installed

        def key(value):
            return tuple(map(int, value.split(".")))

        if installed == "none":
            changes = action == "install"
        elif action == "install":
            changes = key(version) > key(installed)
        else:
            changes = key(version) < key(installed)
        return (0, 0, version if changes else installed, "Complete!")

    def expected(self, case):
        """Exit status, events, version after and message of a passing lab run."""
        current = self.tools
        return {
            "06-p4-admin-without-tools": (1, 0, "none", "sudo: cedar-admin: command not found"),
            "06-p1-direct-script": (1, 0, "none", "Permission denied"),
            "06-p2-sh-script": (126, 2, "none", "Operation not permitted"),
            "07-p3-none": (0, 0, current, "Complete!"),
            "07-p3-same": (0, 0, current, "Nothing to do."),
            "07-p3-admin-newer": (1, 0, self.installed, (
                f"ERROR: cedar-tools.rpm is older than the installed tools {self.installed}; "
                f"deliver {self.installed} or newer")),
            "07-p3-newer-installed": (0, 0, current, "Downgraded:"),
            "07-p3-older-installed": (0, 0, current, "Complete!"),
            "08-p5-admin": (0, 0, current, "PASS: cedar-admin completed"),
            "10-p6-refused": (1, 0, "none", "Package cedar-tools.rpm is not signed"),
            "10-p6-exception": (0, 0, current, "Complete!"),
        }[case]  # fmt: skip


class ReasonTests(unittest.TestCase):
    def test_the_reason_is_found_anywhere_in_the_output(self):
        reason = re.escape("Package cedar-tools.rpm is not signed")
        ends = "".join(f"| line {n}\n" for n in range(6))
        long = ends + "| Package cedar-tools.rpm is not signed\n" + ends
        install_probe.require_reason(long, "case", reason)
        for output in (
            ends,
            "| Package other.rpm is not signed\n",
            "| Package old-cedar-tools.rpm is not signed\n",
            # An audit line, not the command's own output.
            "> Package cedar-tools.rpm is not signed\n",
        ):
            with (
                self.subTest(output=output),
                self.assertRaisesRegex(RuntimeError, "no line of the output"),
            ):
                install_probe.require_reason(output, "case", reason)


class ScenarioTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.folder = directory.name

    def test_the_cases_run_in_their_declared_order_and_are_recorded(self):
        run = FakeRun(self.folder)
        install_probe.execute(run, ["scp"], strict=True)
        self.assertTrue(run.finished)
        steps = run.steps
        cases = [s for s in steps if re.match(r"\d\d-p\d", s)]
        self.assertEqual(cases, [
            "06-p4-admin-without-tools", "06-p1-direct-script", "06-p2-sh-script",
            "07-p3-none", "07-p3-same", "07-p3-setup-newer", "07-p3-admin-newer",
            "07-p3-newer-installed",
            "07-p3-setup-older", "07-p3-older-installed", "08-p5-admin", "08-p5-passed",
            "10-p6-refused", "10-p6-exception"])  # fmt: skip
        # P2 is applied before anything of the product, again after the reset.
        self.assertLess(
            steps.index("05-fapolicyd-p2"), steps.index("06-p4-admin-without-tools")
        )
        self.assertLess(steps.index("09-reset-prod"), steps.index("09-fapolicyd-p2"))
        self.assertLess(
            steps.index("09-fapolicyd-p2"), steps.index("10-p6-refused")
        )
        self.assertLess(
            steps.index("10-gpgcheck-on"), steps.index("10-p6-refused")
        )
        # The admin command's preflight would stop on a missing account.
        self.assertLess(steps.index("07-account"), steps.index("07-p3-admin-newer"))
        recorded = run.meta["install_probe_cases"]
        self.assertEqual(recorded["06-p2-sh-script"]["exit"], 126)
        self.assertEqual(recorded["06-p2-sh-script"]["denials"], 2)
        self.assertEqual(sorted(p.name for p in Path(self.folder).iterdir()), [])

    def test_the_image_must_hold_exactly_the_delivery(self):
        platform, help_rpm, tools = FakeRun(self.folder).delivery
        for names in (
            (tools, "cedar-tools-0.0.1-1.noarch.rpm"),
            (tools, platform),
            (platform, help_rpm, "cedar-tools-0.3.1-1.noarch.rpm"),
            (platform, help_rpm, tools, "cedar-app1-1.0.0-1-1.0.0-1.noarch.rpm"),
        ):
            with self.subTest(names=names):
                run = FakeRun(self.folder)
                run.delivery = list(names)
                with self.assertRaisesRegex(RuntimeError, "Unexpected delivery"):
                    install_probe.execute(run, ["scp"])

    def test_p1_runs_without_the_p2_steps(self):
        run = FakeRun(self.folder)
        install_probe.execute(run, ["scp"])
        self.assertFalse([s for s in run.steps if "fapolicyd-p2" in s])

    def test_a_wrong_result_or_starting_state_stops_the_run(self):
        current = FakeRun(self.folder).tools
        older, newer = manual_run.tools_versions(current)
        for case, result, reason in (
            ("07-p3-none", (0, 1, "none", current, "Complete!"), "denials"),
            ("07-p3-none", (1, 0, "none", "none", "Error: nothing provides python3"),
             "exit"),
            ("07-p3-setup-newer", (0, 0, current, current, "Nothing to do."), "after"),
            ("07-p3-newer-installed", (0, 1, newer, current, "Complete!"), "denials"),
            ("07-p3-setup-older", (0, 0, newer, newer, "Error"), "after"),
            ("08-p5-admin", (0, 0, current, current, "[OK] preflight"), "PASS"),
            ("06-p1-direct-script", (0, 0, "none", current, "installed"), "after"),
            # A step that does not start where the previous one left off.
            ("07-p3-setup-newer", (0, 0, older, newer, "Complete!"), "started with"),
            ("08-p5-admin", (0, 0, older, current, "PASS: cedar-admin completed"),
             "started with"),
            # The next case then starts from the wrong state.
            ("06-p4-admin-without-tools", (1, 0, "none", "0.0.1", "?"), "after"),
            ("07-p3-admin-newer", (0, 0, newer, current, "PASS"), "exit"),
            ("07-p3-admin-newer", (1, 0, newer, newer, "ERROR: no runtime account"),
             "07-p3-admin-newer: no line of the output"),
            ("10-p6-refused", (0, 0, "none", current, "Complete!"), "exit"),
            ("10-p6-refused", (1, 0, "none", "none", "Error: nothing provides python3"),
             "10-p6-refused: no line of the output"),
            # Another refusal for keys, and another unsigned file.
            ("10-p6-refused", (1, 0, "none", "none", "Error: GPG check FAILED"),
             "no line of the output"),
            ("10-p6-refused", (1, 0, "none", "none", "Package other.rpm is not signed"),
             "no line of the output"),
            ("10-p6-exception", (0, 1, "none", current, "Complete!"), "denials"),
            ("10-p6-exception", (1, 0, "none", "none", "is not signed"), "exit"),
        ):  # fmt: skip
            with (
                self.subTest(case=case, result=result),
                tempfile.TemporaryDirectory() as folder,
            ):
                run = FakeRun(folder, results={case: result})
                with self.assertRaisesRegex(RuntimeError, reason):
                    install_probe.execute(run, ["scp"])
                self.assertFalse(run.finished)
                # No delivery copy stays in the run folder after a failure.
                self.assertEqual(list(Path(folder).iterdir()), [])

    def test_the_setup_steps_use_the_dnf_action_that_reaches_the_fixture(self):
        run = FakeRun(self.folder)
        install_probe.execute(run, ["scp"])
        older, newer = manual_run.tools_versions(run.tools)
        sent = {step: script for step, role, script in run.scripts}
        fixtures = "/probe/fixtures/cedar-tools-"
        for step, action, version in (("07-p3-setup-newer", "install", newer),
                                      ("07-p3-setup-older", "downgrade", older)):  # fmt: skip
            with self.subTest(step=step):
                self.assertIn(f" {action} ", sent[step])
                self.assertIn(f"{fixtures}{version}-1.noarch.rpm", sent[step])
                self.assertEqual(
                    run.meta["install_probe_cases"][step]["after"], version
                )
        # The stand-in dnf, as the real one, does not downgrade by install.
        run.installed = newer
        installed = run.dnf(
            sent["07-p3-setup-older"].replace(" downgrade ", " install ")
        )
        self.assertEqual(installed and installed[2], newer)

    def test_the_scripts_work_from_the_login_directory_as_sent(self):
        """Run the scripts execute() sends, by bash -se from a home directory.

        DEV and PROD share one home here; the stand-ins write the image as a
        tree, mount it by copying and install a fixture by recording its
        version, each after checking the path it was given exists.
        """
        directory = Path(self.folder)
        home = directory / "home"
        medium = directory / "medium"
        hosts = StandIns(directory)
        run = FakeRun(directory / "run")
        run.folder.mkdir()
        with mock.patch.object(install_probe, "MEDIUM", str(medium)):
            install_probe.execute(run, ["scp"])
        sent = {step: script for step, role, script in run.scripts}
        older, newer = manual_run.tools_versions(run.tools)

        src = home / "podman-offline-acceptance/probe-test/src"
        (src / "tools").mkdir(parents=True)
        (src / "tools/VERSION").write_text(run.tools + "\n")
        (src / "dist/delivery").mkdir(parents=True)
        for name in run.delivery:
            (src / "dist/delivery" / name).write_text("")
        write(src / "build-bundle.sh", "#!/bin/bash\nmkdir -p dist/rpm\n"
              'touch "dist/rpm/cedar-tools-$(cat tools/VERSION)-1.noarch.rpm"\n')  # fmt: skip
        stand_ins = {
            "git": '[[ $1 == clone && -d $3 ]] || exit 1; cp -a "$3" "$4"',
            "xorriso": 'while (($#)); do [[ $1 == -o ]] && { out=$2; shift; }; '
                       'last=$1; shift; done; cp -a "$last" "$out.tree"; touch "$out"',
            "mountpoint": "exit 1",
            "mount": 'image=${@: -2:1}; [[ $image == /* && -f $image ]] || exit 1; '
                     'cp -a "$image.tree/." "${@: -1}/"',
            "findmnt": "echo iso9660 ro,nosuid,nodev,noexec,relatime",
            "dnf": '[[ ${@: -1} == xorriso ]] && exit 0; '
                   'rpm=${@: -1}; [[ -f $rpm ]] || { echo "no file $rpm"; exit 1; }; '
                   f'v=${{rpm##*-tools-}}; printf %s "${{v%-1.noarch.rpm}}" > {hosts.state}',
        }  # fmt: skip
        for name, body in stand_ins.items():
            write(hosts.bin / name, f"#!/bin/bash\n{body}\n")

        def remote(step, mask="022"):
            # As the harness: the script on standard input of bash -se.
            return subprocess.run(
                ["bash", "-se"], input=f"umask {mask}\n" + sent[step],
                capture_output=True, text=True, cwd=home, check=False,
                env=hosts.environment(HOME=str(home)),
            )  # fmt: skip

        for step in ("04-tools-fixtures", "04-iso", "05-mount"):
            result = remote(step)
            self.assertEqual(result.returncode, 0, step + result.stdout + result.stderr)
        fixtures = home / "podman-offline-acceptance/probe-test/probe/fixtures"
        self.assertEqual(sorted(p.name for p in fixtures.iterdir()), [
            f"cedar-tools-{older}-1.noarch.rpm", f"cedar-tools-{newer}-1.noarch.rpm"])  # fmt: skip
        self.assertTrue((medium / "install.sh").exists())

        hosts.state.write_text(run.tools)
        result = remote("07-p3-setup-newer", mask="077")
        probe = install_probe.parse(result.stdout, "07-p3-setup-newer")
        self.assertEqual((probe["exit"], probe["before"], probe["after"]),
                         (0, run.tools, newer), result.stdout)  # fmt: skip


class HarnessTests(unittest.TestCase):
    """The probe's place in acceptance.py."""

    @classmethod
    def setUpClass(cls):
        import importlib.util

        spec = importlib.util.spec_from_file_location(
            "probe_runner", Path(__file__).with_name("acceptance.py")
        )
        assert spec is not None and spec.loader is not None
        cls.runner = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(cls.runner)

    def test_a_finished_probe_collects_the_audit_without_the_check(self):
        with (
            tempfile.TemporaryDirectory() as root,
            contextlib.redirect_stdout(io.StringIO()),
        ):
            with mock.patch.object(self.runner, "RUNS", Path(root)):
                run = self.runner.Run("probe", "not-used")
            run.install_probe = run.finished = run.prod_ready = True
            run.guest = mock.Mock()
            run.cleanup = mock.Mock()
            run.finalize()
            run.guest.assert_called_once_with("PROD", "audit")

    def test_a_failed_removal_of_the_copies_is_not_a_clean_run(self):
        with (
            tempfile.TemporaryDirectory() as root,
            contextlib.redirect_stdout(io.StringIO()),
        ):
            with mock.patch.object(self.runner, "RUNS", Path(root)):
                run = self.runner.Run("probe", "not-used")
            stand_in = FakeRun(run.folder)
            for name in ("guest", "reset", "command", "ssh", "host"):
                setattr(run, name, getattr(stand_in, name))
            run.cfg = stand_in.cfg
            stand_in.steps = []
            real_step = run.step

            def step(name, action):
                stand_in.steps.append(name)
                real_step(name, action)

            run.step = step
            unlink = Path.unlink

            def refuse(path, missing_ok=False):
                if path.name == "delivery.iso":
                    raise PermissionError("simulated unlink error")
                unlink(path, missing_ok=missing_ok)

            with (
                mock.patch.object(self.runner.Run, "product", stand_in.product),
                mock.patch.object(Path, "unlink", refuse),
                self.assertRaisesRegex(RuntimeError, "STOP at 11-remove-copies"),
            ):
                install_probe.execute(run, ["scp"])
            self.assertFalse(run.finished)
            records = [json.loads(line) for line in
                       (run.folder / "record.jsonl").read_text().splitlines()]  # fmt: skip
            self.assertEqual(
                (records[-1]["step"], records[-1]["result"]),
                ("11-remove-copies", "FAIL"),
            )
            self.assertFalse(run.report())
            self.assertIn("**NOT CLEAN**", (run.folder / "REPORT.md").read_text())

    def test_the_probe_is_a_separate_focused_scenario(self):
        for extra in (["--status-retry"], ["--rpm-manual"], ["--whoami"]):
            argv = ["acceptance.py", "--run", "x", "run", "--install-probe"] + extra
            with self.subTest(extra=extra), mock.patch.object(sys, "argv", argv), \
                    contextlib.redirect_stderr(io.StringIO()), \
                    self.assertRaises(SystemExit) as stopped:  # fmt: skip
                self.runner.main()
            self.assertEqual(stopped.exception.code, 2)


if __name__ == "__main__":
    unittest.main()
