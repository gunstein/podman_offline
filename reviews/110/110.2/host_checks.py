"""Observe redaction, ACL handling and credential handover in disposable test fixtures."""

import base64
import contextlib
import io
import json
import os
import stat
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import ClassVar
from unittest import mock

import manual_run
from platform_tests import test_admin as ta
from platform_tests import test_cli_output as co
from platform_tests import test_prepare_host as ph
from test_manual_run import VALUES

import acceptance
from deployment import output

sentinel = "fixture-" + os.urandom(12).hex()
encoded = base64.b64encode(sentinel.encode()).decode()


def found(s):
    return sentinel in s or encoded in s


def log(name, **data):
    print(json.dumps({"case": name, **data}), file=sys.__stdout__, flush=True)


script = Path("scripts/prepare-host.sh").read_text()


def piece(start, end):
    return script[script.index(start) : script.index(end, script.index(start))]


def dropin(d, which):
    d = Path(d)
    unit = d / "user@4321.service.d/podman-offline-orders.conf"
    runtime = d / "user-runtime-dir@4321.service.d/podman-offline-orders.conf"
    f = unit if which == "manager" else runtime
    f.parent.mkdir(parents=True)
    s = "[Service]\nEnvironment=DB_PASSWORD=" + sentinel + "\n"
    f.write_text(s)
    stubs = """
user=operator1
product=orders
port=8443
service_uid=4321
install_root=/var/lib/orders
logger() { echo "$*" >> "$dir/journal"; }
systemctl() { echo called >> "$dir/actions"; }
loginctl() { echo called >> "$dir/actions"; }
"""
    body = (
        "dir=$1\n"
        + piece("set -euo pipefail", "# Also used by the disposable")
        + stubs
        + piece("audit() {", "[[ $port -ge")
        + piece("dropin_dir=/etc", "# The root creates").replace(
            "/etc/systemd/system", "$dir"
        )
        + piece("# The user's systemd manager", "systemctl daemon-reload")
        + "systemctl daemon-reload\n"
    )
    res = subprocess.run(
        ["bash", "-c", body, "probe", str(d)],
        capture_output=True,
        text=True,
        check=False,
    )
    journal = (d / "journal").read_text()
    assert (
        res.returncode == 1
        and "differs from the expected settings" in res.stderr
        and "failed (exit 1)" in journal
    )
    log(
        "dropin-" + which,
        exit=res.returncode,
        stdout=found(res.stdout),
        stderr=found(res.stderr),
        file_unchanged=f.read_text() == s,
        manager_file=unit.exists(),
        actions=(d / "actions").exists(),
        journal=found(journal),
        audit_lines=len(journal.splitlines()),
    )
    return res.stderr


def evidence(d, case, step, text, code=0, redact=False):
    with (
        mock.patch.object(acceptance, "RUNS", d),
        contextlib.redirect_stdout(io.StringIO()),
    ):
        run = acceptance.Run(case, None)
        run.cfg = {"SSH_USER": "tester", "PROD_IP": "192.0.2.1"}
        if redact:
            run.redactions = [sentinel]

        def action():
            with mock.patch.object(
                manual_run.subprocess,
                "run",
                return_value=subprocess.CompletedProcess([], code, text, ""),
            ):
                out = manual_run.run_step(run, step, VALUES)
            if step == "help-journal":
                manual_run.check_journal(out, VALUES)

        try:
            run.step(case, action)
        except RuntimeError:
            pass
        run.report()
        result = json.loads((run.folder / "record.jsonl").read_text())["result"]
        log(
            case,
            result=result,
            **{
                x.name: found(x.read_text())
                for x in run.folder.rglob("*")
                if x.is_file()
            },
        )


with tempfile.TemporaryDirectory() as d:
    d = Path(d)
    err = dropin(d / "a", "manager")
    dropin(d / "b", "runtime")
    evidence(d, "dropin", "admin", err, 1)
    evidence(d, "known-value", "admin", err, 1, True)
    prefix = "Nov 07 20:25:04 prod myproduct[812]: "
    ok = "".join(
        prefix + "myproduct-admin /srv/delivery: " + s + "\n"
        for s in ["started", "completed"]
    )
    evidence(d, "journal-ok", "help-journal", ok)
    evidence(
        d,
        "journal-unknown",
        "help-journal",
        ok + prefix + "password=" + sentinel + "\n",
    )
    evidence(
        d,
        "journal-shaped",
        "help-journal",
        ok + prefix + "password=" + sentinel + ": started\n",
    )

real_run = subprocess.run
for kind, stub in [("clean", ":"), ("acl", "echo acl"), ("error", "return 1")]:

    def replace(cmd, *, stub=stub, **kw):
        cmd[3] = cmd[3].replace("getfacl() { :; }", "getfacl() { " + stub + "; }")
        return real_run(cmd, **kw)

    def setup(root, outside):
        root.mkdir(mode=0o755)
        root.chmod(0o755)

    with mock.patch.object(ph.subprocess, "run", side_effect=replace):
        res, _ = ph.HostBoundaryTests().run_root_block(setup)
    log(
        "acl-" + kind,
        exit=res.returncode,
        changes="chown" in res.stdout,
        acl_error="Remove the ACL" in res.stdout,
    )


class Sink:
    lines_out: ClassVar[list[str]] = []

    def __init__(self, *args, **kwargs):
        pass

    def __enter__(self):
        return self

    def __exit__(self, *args):
        pass

    def sendto(self, data, addr):
        Sink.lines_out.append(data.decode())


def audit():
    Sink.lines_out.clear()
    return mock.patch.object(output.socket, "socket", Sink)


with audit():
    for method in (
        "test_lifecycle_actions_are_audited_without_secret_values",
        "test_ctrl_c_is_a_short_error_and_a_failed_journal_line",
        "test_uninstall_records_the_removed_installed_version",
    ):

        class Journal:
            def __init__(self, *args):
                self.path = "synthetic"

            def close(self):
                pass

            def lines(self):
                result = Sink.lines_out.copy()
                Sink.lines_out.clear()
                return result

        Sink.lines_out.clear()
        with mock.patch.object(co, "Journal", Journal):
            res = co.AuditTests(method).run()
            log(
                method,
                success=res.wasSuccessful(),
                errors=len(res.errors),
                failures=len(res.failures),
            )
            if not res.wasSuccessful():
                raise RuntimeError(method)

case = ta.AdminCredentialTests(
    "test_files_are_copied_with_the_same_layout_and_kept_on_a_repeat"
)
try:
    case.setUp()
    case.password.write_text(sentinel)
    target = case.incoming / "worker/credentials/database/password"

    def hand(label):
        with audit():
            rc = case.admin(case.media, "--verbose")
            log(
                label,
                exit=rc,
                stdout=found(case.stdout.getvalue()),
                stderr=found(case.stderr.getvalue()),
                journal=found("".join(Sink.lines_out)),
                records=len(Sink.lines_out),
                pass_line="PASS:" in case.stdout.getvalue(),
                target_exists=target.is_file(),
                identical=target.is_file() and target.read_text() == sentinel,
                mode=oct(stat.S_IMODE(target.stat().st_mode))
                if target.is_file()
                else None,
            )

    hand("deliver")
    hand("repeat")
    case.password.write_text("other-" + sentinel)
    hand("conflict")
    case.password.write_text(sentinel)
    case.password.with_name("token.partial").write_text("synthetic")
    hand("incoming-suffix")

    def move():
        try:
            ta.runtime.move_credentials("cedar", "worker")
            return "completed"
        except ta.runtime.ToolError as e:
            return "interrupted" if "interrupted copy" in str(e) else "other"

    log("suffix-consume", status=move())
    hand("repeat-suffix")
    log("suffix-retry", status=move())
    case.password.with_name("token.partial").unlink()
    target.with_name("token.partial").unlink()
    log(
        "consume",
        status=move(),
        source_removed=not target.exists(),
        stored=(
            case.host.lib / "cedar/state/worker/credentials/database/password"
        ).read_text()
        == sentinel,
    )
finally:
    case.doCleanups()
