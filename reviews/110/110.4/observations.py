"""Run negative controls against the local harness. Print only classifications and counts."""

import contextlib
import csv
import io
import json
import os
import runpy
import subprocess
import sys
import tempfile
from pathlib import Path
from unittest.mock import Mock, patch

import manual_run
from mutations import CASES, checkout
from platform_tests.test_prepare_host import HostBoundaryTests, HostUserManagerTests
from test_components import ComponentHarnessTests
from test_manual_run import BOTH, STATUS, VALUES, HostCheckTests

writer = csv.writer(sys.stdout, lineterminator="\n")


def record(probe, case, expected, actual, details=""):
    writer.writerow([probe, case, expected, actual, details])


def help_actions():
    # Reuse the harness's own host doubles, including its no-op sudo for reboot.
    host = HostCheckTests()
    original = host.run_action
    setups = []

    def observe(action, installed=(), setup=""):
        if not setups and action == "rpm-start-recovered":
            setups.append(setup)
        return original(action, installed, setup)

    with patch.object(host, "run_action", side_effect=observe):
        host.test_a_recovered_start_needs_both_failures_and_no_login()
    versions = ["0.4.14", "0.4.13", "0.4.140", "0.4.14-rc.1"]
    for action in ("help-content", "rpm-upgrade-check", "rpm-start-recovered"):
        prefix = setups[0] if action == "rpm-start-recovered" else ""
        if action == "help-content":
            prefix += '\nstate="$root"; as_product() { "$@"; }\n'
        for version in versions:
            setup = prefix + 'curl() { echo "<p>help-release-' + version + '</p>"; }\n'
            result = original(action, setup=setup)
            record(
                action,
                version,
                "pass" if version == "0.4.14" else "reject",
                "pass" if result.returncode == 0 else "reject",
            )
        for case, body in [
            ("transport failure", "return 7"),
            (
                "simulated HTTP 500 with correct marker",
                'for arg in "$@"; do if [[ $arg == --fail ]]; then return 22; fi; done; echo "<p>help-release-0.4.14</p>"',
            ),
        ]:
            result = original(action, setup=prefix + "curl() { " + body + "; }\n")
            record(
                action, case, "reject", "pass" if result.returncode == 0 else "reject"
            )


def markers():
    check = runpy.run_path("acceptance/markers.py")["main"]
    smoke = check.__globals__["smoke"]
    saved = {
        u: {"title": f"Acceptance review {smoke.BASE_PATH} {u}", "id": i}
        for i, u in enumerate(["alice", "bob"], 1)
    }
    for case in (
        "correct",
        "no rows",
        "wrong user",
        "empty file object",
        "one user",
        "different run",
    ):
        data = dict(saved)
        if case == "empty file object":
            data = {}
        if case == "one user":
            del data["bob"]

        def reply(user, path, case=case):
            rows = [saved[user]]
            if case == "no rows":
                rows = []
            if case == "wrong user":
                rows = list(saved.values())
            response = Mock()
            response.json.return_value = rows
            return response

        with tempfile.TemporaryDirectory() as tmp:
            filename = Path(tmp) / "markers.json"
            filename.write_text(json.dumps(data))
            run_id = "other" if case == "different run" else "review"
            out = io.StringIO()
            with (
                patch.object(
                    sys, "argv", ["markers.py", "check", str(filename), run_id]
                ),
                patch.object(smoke, "login", side_effect=lambda user: user),
                patch.object(smoke, "get", side_effect=reply) as get,
                contextlib.redirect_stdout(out),
            ):
                try:
                    check()
                except AssertionError:
                    result = "reject"
                else:
                    result = "pass"
            record(
                "markers" if __debug__ else "markers optimized",
                case,
                "pass" if case == "correct" else "reject",
                result,
                f"{get.call_count} reads / {out.getvalue().count('PASS marker')} PASS lines",
            )


def journal():
    prefix = "Nov 07 20:25:04 prod myproduct[812]: "
    start = prefix + "myproduct-admin /srv/delivery: started\n"
    end = prefix + "myproduct-admin /srv/delivery: completed\n"
    for name, data in [
        ("valid", start + end),
        ("missing completion", start),
        ("unexpected text", start + end + prefix + "unrecognized\n"),
        ("unknown subject", start + end + prefix + "unrecognized: started\n"),
    ]:
        try:
            manual_run.check_journal(data, VALUES)
        except RuntimeError:
            result = "reject"
        else:
            result = "pass"
        record("journal", name, "pass" if name == "valid" else "reject", result)
    for name, line in [
        ("valid", ""),
        ("contradictory pending", "Pending: install help\n"),
    ]:
        try:
            manual_run.check_runtime(
                STATUS + line + "PASS: myproduct completed\n", VALUES, {}, BOTH
            )
        except RuntimeError:
            result = "reject"
        else:
            result = "pass"
        record("status", name, "pass" if name == "valid" else "reject", result)


def host_checks():
    real = subprocess.run

    def seed(root, outside):
        root.mkdir(mode=0o755)
        root.chmod(0o755)
        (root / "state").mkdir(mode=0o700)

    def simulate(cmd, **kwargs):
        # Answer the owner query for a regular directory with a different fixture UID.
        cmd[3] = cmd[3].replace(
            "stat() { if ",
            'stat() { if [[ $2 == %u && $3 == "$install_root/state" ]]; then echo "$((service_uid+1))"; elif ',
        )
        return real(cmd, **kwargs)

    path = Path("scripts/prepare-host.sh").resolve()
    read = Path.read_text
    for case in ["original", "P1", "P9", "P8"]:

        def edited(p, *args, case=case, **kwargs):
            text = read(p, *args, **kwargs)
            if case != "original" and p.resolve() == path:
                _, old, new, _ = CASES[case]
                if text.count(old) != 1:
                    raise ValueError(case)
                text = text.replace(old, new)
            return text

        with patch.object(Path, "read_text", edited):
            if case in ("original", "P1"):
                with patch.object(subprocess, "run", side_effect=simulate):
                    result, _ = HostBoundaryTests().run_root_block(seed)
                record(
                    "foreign owner",
                    case,
                    "reject",
                    "reject" if result.returncode else "pass",
                    "mode change requested"
                    if "chmod" in result.stdout
                    else "no mode change",
                )
            if case in ("original", "P9"):
                result, _, _ = HostUserManagerTests().run_dropin()
                record(
                    "enable linger",
                    case,
                    "called",
                    "called"
                    if "loginctl enable-linger operator1" in result.stdout
                    else "omitted",
                )
            if case in ("original", "P8"):
                fixture = HostUserManagerTests()
                text = fixture.dropin_text() + "Environment=EXAMPLE=fixture-value\n"
                result, after, calls = fixture.run_dropin(existing=text)
                if result.returncode != 1 or after != text or calls:
                    raise RuntimeError("refusal changed")
                record(
                    "drop-in refusal",
                    case,
                    "withheld",
                    "printed" if "fixture-value" in result.stdout else "withheld",
                    "file unchanged / no service calls",
                )


def witness(case):
    # Each child imports the harness from its own clean or singly altered checkout.
    host = HostCheckTests()
    result = host.run_action(
        "help-content",
        setup='state="$root"; as_product() { "$@"; }; curl() { echo "<p>help-release-0.4.13</p>"; }',
    )
    record(
        "independent stale page",
        case,
        "reject",
        "pass" if result.returncode == 0 else "reject",
    )
    fixture = ComponentHarnessTests()
    try:
        fixture.setUp()
        harness = fixture.harness
        harness.step = Mock(side_effect=lambda name, fn: fn())
        harness.upgrade_help()
        observed = [
            call.args[2]
            for call in harness.guest.call_args_list
            if call.args[1] == "help-content"
        ]
        sent = harness.transfer.call_args.args[0]
    finally:
        fixture.doCleanups()
    record("transferred version", case, "0.3.2", ",".join(observed), "transfer " + sent)
    main = runpy.run_path("acceptance/markers.py")["main"]
    smoke = main.__globals__["smoke"]
    data = {
        name: {"id": i, "title": f"Acceptance review {smoke.BASE_PATH} {name}"}
        for i, name in enumerate(("alice", "bob"), 1)
    }
    response = Mock()
    response.json.return_value = [data["alice"]]
    with tempfile.TemporaryDirectory() as temp:
        path = Path(temp) / "markers.json"
        path.write_text(json.dumps(data))
        with (
            patch.object(sys, "argv", ["markers.py", "check", str(path), "review"]),
            patch.object(smoke, "login", side_effect=lambda user: user),
            patch.object(smoke, "get", return_value=response) as get,
            contextlib.redirect_stdout(io.StringIO()),
        ):
            try:
                main()
            except AssertionError:
                status = "reject"
            else:
                status = "pass"
        record(
            "Bob row missing", case, "reject", status, str(get.call_count) + " reads"
        )


def compare():
    with checkout() as tree:
        for case in ("original", "A3", "A4", "A5"):
            if case != "original":
                file, old, new, _ = CASES[case]
                path = tree / file
                text = path.read_text()
                if text.count(old) != 1:
                    raise ValueError(case)
                path.write_text(text.replace(old, new))
            try:
                sys.stdout.flush()
                subprocess.run(
                    [sys.executable, "-B", str(Path(__file__).resolve()), case],
                    cwd=tree,
                    env=dict(os.environ, PYTHONPATH=".:tests:acceptance"),
                    check=True,
                )
            finally:
                if case != "original":
                    path.write_text(text)


if __name__ == "__main__":
    if os.geteuid() == 0:
        raise SystemExit("Run as an ordinary user")
    if len(sys.argv) > 1:
        witness(sys.argv[1])
        raise SystemExit(0)
    if __debug__:
        writer.writerow(["Probe", "Input", "Expected", "Observed", "Independent check"])
        host_checks()
        help_actions()
        journal()
        compare()
    markers()
