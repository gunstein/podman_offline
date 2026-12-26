"""Compare original and altered checks in a private checkout. Use local test fixtures only."""

import argparse
import contextlib
import os
import re
import signal
import subprocess
import sys
import tempfile
from pathlib import Path

SOURCE = "1393db291407bc39750364a06b6dba5caa33107a"
PREPARE = "scripts/prepare-host.sh"
HOST = "platform_tests.test_prepare_host"
STATUS = "platform_tests.test_status.StatusTests"
DATABASE = "platform_tests.test_database_preflight.ConfiguredDatabaseTests"
MANUAL = "test_manual_run.HostCheckTests"
# One edit per row. All external effects stay in the existing unit-test fixtures.
CASES = {
    "P1": (PREPARE, ' && $(stat -c %u "$path") == "$service_uid"', "", HOST),
    "P2": (
        "tools/admin.py",
        "if run(command, check=False, capture=False).returncode != 0:",
        "if run(command, check=False, capture=False).returncode == 999:",
        "platform_tests.test_admin.AdminInstallTests.test_failed_host_preparation_writes_no_host_conf",
    ),
    "P3": (PREPARE, '\nRestart=on-failure"', '"', HOST + ".HostUserManagerTests"),
    "P4": (
        PREPARE,
        "Environment=XDG_CONFIG_HOME=$install_root/config XDG_DATA_HOME=$install_root/storage",
        "Environment=XDG_CONFIG_HOME=$install_root/config",
        HOST + ".HostUserManagerTests",
    ),
    "P5": (
        "deployment/status.py",
        ' or (state == "active" and result.returncode != 0)',
        "",
        STATUS,
    ),
    "P6": (
        "deployment/status.py",
        "version, build = marker_delivery(name)",
        'version, build = descriptors[name]["version"], descriptors[name]["build"]',
        STATUS,
    ),
    "P7": (
        "deployment/deploy.py",
        '["podman", "volume", "exists", claim]',
        '["podman", "volume", "exists", "other-data"]',
        DATABASE,
    ),
    "P8": (
        PREPARE,
        " (a changed installation root is not migrated): $other",
        " (a changed installation root is not migrated)",
        HOST + ".HostUserManagerTests",
    ),
    "P9": (PREPARE, 'loginctl enable-linger "$user"', "true", HOST),
    "A1": (
        "acceptance/test_manual_run.py",
        "<p>help-release-0.4.14</p>",
        "<p>help-release-0.4.13</p>",
        MANUAL + ".test_restart_checks_read_every_line",
    ),
    "A2": (
        "acceptance/test_manual_run.py",
        "<p>help-release-0.4.14</p>",
        "<p>help-release-0.4.140</p>",
        MANUAL + ".test_restart_checks_read_every_line",
    ),
    "A3": (
        "acceptance/remote.sh",
        'grep -Fq "help-release-$requested_version" <<< "$content"',
        "true",
        "test_components.ComponentHarnessTests.test_help_upgrade_transfers_only_help_and_retires_after_all_checks",
    ),
    "A4": (
        "acceptance/acceptance.py",
        '"PROD", "help-content", new_version, bundle="help"',
        '"PROD", "help-content", "0.0.1", bundle="help"',
        "test_components.ComponentHarnessTests.test_help_upgrade_transfers_only_help_and_retires_after_all_checks",
    ),
    "A5": (
        "acceptance/markers.py",
        "for user, marker in markers.items():",
        "for user, marker in list(markers.items())[:1]:",
        "test_components.ComponentHarnessTests.test_help_upgrade_transfers_only_help_and_retires_after_all_checks",
    ),
    "A6": (
        "acceptance/manual_run.py",
        'require("completed" in admin, "no result record of the admin command")',
        "pass",
        "test_manual_run.OutputCheckTests.test_upgrade_retire_tools_and_journal",
    ),
    "A8": (
        "acceptance/remote.sh",
        '"<p>help-release-" + version + "</p></body>"',
        'f"<p>help-release-{version}</p></body>"',
        "test_components.ComponentHarnessTests.test_help_upgrade_transfers_only_help_and_retires_after_all_checks test_release_builders.ReleaseBuilderTests.test_help_and_identity_builders_tag_the_new_image_and_build_one_bundle",
    ),
    "A7": (
        "acceptance/remote.sh",
        'grep -Fq "help-release-$requested_version" <<< "$body"',
        "true",
        MANUAL + ".test_restart_checks_read_every_line",
    ),
    "P10": (
        PREPARE,
        '    || die "Storage-directory relabeling failed; inspect $install_root before retrying"',
        "    || true",
        HOST + ".HostBoundaryTests",
    ),
}


@contextlib.contextmanager
def checkout():
    with tempfile.TemporaryDirectory() as temp:
        tree = Path(temp) / "repo"
        subprocess.run(
            ["git", "clone", "--quiet", "--no-local", "--no-checkout", ".", str(tree)],
            check=True,
        )
        subprocess.run(
            ["git", "-C", str(tree), "checkout", "--quiet", "--detach", SOURCE],
            check=True,
        )
        yield tree


def run(tree, suite):
    args = (
        ["discover", "-s", "acceptance", "-p", "test_*.py"]
        if suite == "harness"
        else suite.split()
    )
    env = dict(
        os.environ,
        PYTHONPATH=os.pathsep.join([".", "tests", "acceptance"]),
        PYTHONDONTWRITEBYTECODE="1",
    )
    env.pop("LOCAL_PODMAN", None)
    env.pop("PYTHONOPTIMIZE", None)
    result = subprocess.run(
        [sys.executable, "-B", "-m", "unittest", *args],
        cwd=tree,
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    totals = re.search(r"^Ran (\d+) tests? in ", result.stderr, re.MULTILINE)
    if not totals or int(totals[1]) == 0:
        raise RuntimeError("Test discovery failed")
    failures = re.findall(r"^(?:FAIL|ERROR): (\w+)", result.stderr, re.MULTILINE)
    skipped = re.findall(r"skipped=(\d+)", result.stderr)
    brief = (
        result.returncode,
        int(totals[1]),
        int(skipped[0]) if skipped else 0,
        sorted(set(failures)),
    )
    return brief, result.stderr


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("cases", nargs="*")
    parser.add_argument(
        "--harness",
        action="store_true",
        help="Run the full local harness for each requested case",
    )
    parser.add_argument(
        "--host",
        action="store_true",
        help="Run both host preparation modules for P1 and P9",
    )
    args = parser.parse_args()
    if args.host and (args.harness or not args.cases or set(args.cases) - {"P1", "P9"}):
        parser.error("Use --host P1 P9")
    if signal.getsignal(signal.SIGINT) == signal.SIG_IGN:
        parser.error("Run in the foreground with SIGINT enabled for interruption tests")
    if os.geteuid() == 0:
        parser.error("Use a regular test account")
    cases = args.cases or list(CASES)
    if set(cases) - set(CASES):
        parser.error("Unknown case")
    with checkout() as tree:
        controls = {}
        for key in cases:
            filename, original, change, suite = CASES[key]
            if args.host:
                suite = HOST + " platform_tests.test_prepare_home"
            if args.harness:
                suite = "harness"
            if suite not in controls:
                controls[suite], _ = run(tree, suite)
                print("control", suite, controls[suite], flush=True)
                if controls[suite][0] or controls[suite][2] != (
                    1 if suite == "harness" else 0
                ):
                    raise RuntimeError("Control run did not match prerequisites")
            path = tree / filename
            text = path.read_text()
            if text.count(original) != 1:
                raise ValueError(key)
            try:
                path.write_text(text.replace(original, change))
                outcome, _ = run(tree, suite)
                print(key, outcome, flush=True)
                if outcome[1:3] != controls[suite][1:3] or (
                    outcome[0] and not outcome[3]
                ):
                    raise RuntimeError(
                        "Test count changed or no failing test identified"
                    )
            finally:
                path.write_text(text)
            subprocess.run(
                ["git", "diff", "--exit-code", "--quiet"], cwd=tree, check=True
            )


if __name__ == "__main__":
    main()
