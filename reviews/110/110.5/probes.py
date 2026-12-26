"""Compare the original readers and writers on synthetic data in disposable directories."""

import errno
import json
import os
import tempfile
from pathlib import Path
from unittest.mock import patch

from helpers.retry_lifecycle import RetryFixture
from platform_tests.test_runtime import EnvironmentTests, runtime

from deployment import catalog, common, deploy, environment, registrations


def outcome(call):
    try:
        return repr(call())
    except (runtime.ToolError, common.DeployError, OSError) as error:
        return type(error).__name__


def compare_records(state):
    directory = state / "uninstalled"
    directory.mkdir()
    path = directory / "worker"
    for raw in (
        None,
        b"\n",
        b"1.2.3\n12\n",
        b"1.2.3\n12",
        b"1.2.3\n1",
        b"1.2.3\r\n12\r\n",
        b"1.2.3\n",
        b"1.2.3\n0\n",
    ):
        if raw is not None:
            path.write_bytes(raw)
        print(
            repr(raw),
            outcome(lambda: catalog.uninstalled_delivery(state, "worker")),
            outcome(lambda: runtime.uninstalled_delivery(state, "worker")),
        )


def truncated_retry():
    """Simulate damage between two real uninstall processes with host stubs."""
    test = RetryFixture()
    try:
        test.setUp()
        state = common.STATE
        metadata = catalog.metadata_path(state, "app1")
        descriptor = json.loads(metadata.read_text())
        descriptor["build"] = 12
        metadata.write_text(json.dumps(descriptor))
        marker = state / "installed/app1"
        marker.write_text(descriptor["version"] + "\n12\n")
        test.attempt("uninstall", expected=1, clear_failure=True)
        test.assertFalse(marker.exists())
        test.assertEqual(test.pending()["operation"], "uninstall")
        path = state / "uninstalled/app1"
        test.assertTrue(path.read_bytes().endswith(b"\n12\n"))
        path.write_bytes(path.read_bytes()[:-2])
        events = test.attempt("uninstall", report_removed=True)
        result = (
            "retry after truncation",
            events[-1],
            "pending",
            (state / "pending-operation.json").exists(),
            "tools",
            outcome(lambda: runtime.uninstalled_delivery(state, "app1")),
        )
        test.assertEqual(test.protected(), test.before)
    finally:
        test.doCleanups()
    print(*result)


def compare_selection(root):
    state = root / "cedar/state"
    state.mkdir(parents=True)
    path = state / "prod1.yaml"
    with patch.object(runtime.host, "LIB", root):
        for raw in (
            None,
            "components: [worker]",
            "components: [worker",
            "components: [worker]\ncomponents: [ledger]",
        ):
            if raw is not None:
                path.write_text(raw)
            print(
                repr(raw),
                outcome(lambda: runtime.environment_components("cedar", "prod1")[1]),
                outcome(
                    lambda: environment.read_environment_file(state, "prod1").selected
                ),
            )


def fail_sync(state):
    path = state / "pending-operation.json"
    for write in (
        deploy.write_install_record,
        runtime.write_record,
        registrations.save_pending,
    ):
        path.write_text("old")
        before = set(state.iterdir())
        failure = OSError(errno.ENOSPC, "simulated")
        with patch.object(common, "STATE", state), patch.object(
            os, "fsync", side_effect=failure
        ):
            try:
                if write == registrations.save_pending:
                    write({})
                else:
                    write(path, "new")
            except OSError as error:
                if error.errno != errno.ENOSPC:
                    raise
            else:
                raise RuntimeError("Expected failure at file sync")
        print(
            write.__name__,
            "old intact",
            path.read_text() == "old",
            "temporary files left",
            len(set(state.iterdir()) - before),
        )


def refused_retry():
    """The fake release fails before starting the requested deletion."""
    test = EnvironmentTests()
    try:
        test.setUp()
        test.place("prod1", "components: [web, api, worker]\n")
        test.assertEqual(test.environment_run(), 0)
        state = test.lib / "cedar/state"
        record = state / runtime.DELETION
        directory = state / "environment"
        directory.mkdir()
        (directory / "worker.json").write_text(
            json.dumps(
                {
                    "environment": "prod1",
                    "api_secret": None,
                    "overrides": {"main": {"MODE": "fast"}},
                }
            )
        )
        test.releases.fail.add("worker")
        test.assertEqual(test.run_command("--uninstall", "worker", "--delete-data"), 1)
        test.assertTrue(record.is_file())
        test.releases.fail.clear()
        test.assertEqual(test.run_command("worker"), 1)
        log = test.stderr.getvalue()
        test.assertIn("Run cedar --environment prod1 worker", log)
        result = (
            record.exists(),
            "nothing was changed" in log,
            test.releases.commands(),
        )
    finally:
        test.doCleanups()
    print("stale marker present, no-change claim, release calls", result)


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as folder:
        base = Path(folder)
        compare_records(base)
        compare_selection(base)
        fail_sync(base)
    refused_retry()
    truncated_retry()
