"""Observe argument handling and credential moves in temporary directories."""

import contextlib
import io
import json
import os
import sys
from unittest import mock

from platform_tests import test_runtime as tr

from deployment import cli

sentinel = "fixture-" + os.urandom(12).hex()


def log(case, **fields):
    print(json.dumps(dict(case=case, **fields)), file=sys.__stdout__)


for key in ("db_password", "DB_PASSWORD"):
    out = io.StringIO()
    err = io.StringIO()
    with (
        contextlib.redirect_stdout(out),
        contextlib.redirect_stderr(err),
        mock.patch.object(
            cli.deploy,
            "init_config",
            side_effect=cli.common.DeployError("simulated refusal"),
        ),
        mock.patch.object(cli, "audit") as journal,
    ):
        rc = cli.main(["init-config", "worker", "--set", key + "=" + sentinel])
    log(
        "set-" + key,
        status=rc,
        stdout=sentinel in out.getvalue(),
        stderr=sentinel in err.getvalue(),
        audit=sentinel in str(journal.call_args_list),
        records=journal.call_count,
    )
for kind in (
    "ordinary",
    "source-link",
    "target-file-link",
    "target-parent-link",
    "source-component-link",
):
    case = tr.RuntimeTests(
        "test_a_different_credential_stops_before_anything_is_copied"
    )
    try:
        case.setUp()
        case.first_run()
        source = case.deliver("worker", "credentials/token/value", sentinel)
        component = case.lib / "cedar/incoming/worker"
        destination = case.lib / "cedar/state/worker/credentials/token/value"
        destination.parent.parent.mkdir(parents=True, exist_ok=True)
        alt = case.root / "other-private"
        alt.mkdir(mode=0o700)
        if kind == "target-parent-link":
            destination.parent.symlink_to(alt)
        if kind == "target-file-link":
            destination.parent.mkdir(exist_ok=True)
            destination.symlink_to(alt / "value")
        if kind == "source-link":
            source.rename(alt / "value")
            source.symlink_to(alt / "value")
        if kind == "source-component-link":
            component.rename(alt / "worker")
            component.symlink_to(alt / "worker")
        result = case.run_command("worker")
        log(
            kind,
            status=result,
            source_left=source.exists(),
            reached_install="install" in case.releases.commands(),
            in_alt=(alt / "value").is_file(),
            target_present=destination.is_file(),
            moved_to_other=kind == "target-parent-link"
            and (alt / "value").read_text() == sentinel
            if (alt / "value").exists()
            else False,
            output=sentinel in case.stdout.getvalue() + case.stderr.getvalue(),
        )
    finally:
        case.doCleanups()
