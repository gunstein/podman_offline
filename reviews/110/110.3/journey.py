"""Resume the historical RPM and removal scenarios using the fixture host across processes."""

import hashlib
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path
from unittest.mock import patch

base = Path(__file__).resolve().parent
phase = sys.argv[1]
tools = base / ("oldpkg" if phase == "old" else "newpkg") / "usr/libexec/cedar-tools"
import bundle  # noqa: F401 - load build dependencies before the packaged tools

sys.path.insert(0, str(tools))
import admin
import runtime
from platform_tests import test_admin as ta

assert Path(ta.admin.__file__) == tools / "admin.py"


def show(*s):
    print(os.getpid(), *s, file=sys.__stdout__, flush=True)


def digest(p):
    return hashlib.sha256(p.read_bytes()).hexdigest()


c = ta.AdminFixture()
transfer = base / "transfer"
old = base / "prior"
new = base / "changed"
delivery = base / "replacement"
args = ["--user", "operator-a", "--port", "8443"]


def resume():
    for d in ("var-lib", "etc", "rpmdb", "run"):
        if (c.root / d).exists():
            shutil.rmtree(c.root / d)
        shutil.copytree(transfer / d, c.root / d, symlinks=True)
    c.host.installed = {
        k: c.host.rpmdb / v
        for k, v in json.loads((transfer / "db").read_text()).items()
    }


def save():
    if transfer.exists():
        shutil.rmtree(transfer)
    for d in ("var-lib", "etc", "rpmdb", "run"):
        shutil.copytree(c.root / d, transfer / d, symlinks=True)
    (transfer / "db").write_text(
        json.dumps({k: v.name for k, v in c.host.installed.items()})
    )


def run(tree, action, rc=0, **extra):
    root = (
        tree
        / "var/lib/cedar/releases"
        / ("cedar-worker-1.2.3-2" if tree.name == "higher" else "cedar-worker-1.2.3-1")
    )
    record = c.root / "events"
    p = dict(
        root=str(root),
        home=str(state),
        source=str(root / "deployment/deploy.py"),
        action=action,
        record=str(record),
        **extra,
    )
    r = ta.RUN(
        [sys.executable, "-B", str(base / "driver.py")],
        input=json.dumps(p),
        env=dict(os.environ, HOME=str(state)),
        capture_output=True,
        text=True,
    )
    show(tree.name, action, r.returncode)
    if r.returncode != rc:
        raise RuntimeError((action, r.returncode, rc))


def snapshot():
    return {
        str(p.relative_to(state)): [digest(p), p.stat().st_mode]
        for p in state.rglob("*")
        if p.is_file()
        and ("credentials" in p.parts or p.name in ["config.yaml", "sentinel"])
    }


def check():
    assert json.loads((base / "snapshot").read_text()) == snapshot()
    assert "8443" in (c.root / "etc/cedar/host.conf").read_text()


def conflict():
    assert (
        c.admin(delivery, *args) == 1
        and "is installed with other content" in c.stderr.getvalue()
    ), c.stderr.getvalue()
    show("refusal", c.host.transactions)
    assert not c.host.transactions
    check()


try:
    c.setUp()
    state = c.host.lib / "cedar/state"
    if phase == "old":
        c.host.installed.clear()
        c.host.install(next(old.glob("*tools-0.3.24*")))
        prior = base / "oldmedia"
        prior.mkdir(exist_ok=True)
        shutil.copy2(next(old.glob("*worker*")), prior)
        assert c.admin(prior, *args) == 0, c.stderr.getvalue()
        show("baseline", list(c.host.installed))
        c.host.transactions.clear()
        run(base / "prior", "init-config")
        for s in [
            "worker/credentials/sample",
            "worker/data/sentinel",
            "other/credentials/sample",
        ]:
            p = state / s
            p.parent.mkdir(exist_ok=True, parents=True)
            p.write_bytes(os.urandom(48))
            p.chmod(0o600)
        run(base / "prior", "install")
        (base / "snapshot").write_text(json.dumps(snapshot()))
        conflict()
        try:
            c.admin(base / "only", *args)
        except ta.Restarted:
            show("tools upgrade", c.host.transactions)
            assert c.host.transactions == [
                ("install", [next((base / "only").iterdir()).name])
            ]
            assert admin.os.execv.call_args.args[1][1:] == [str(base / "only"), *args]
            check()
            save()
        else:
            raise ValueError(c.stderr.getvalue())
    else:
        resume()
        check()

        def service(product, *command):
            return subprocess.CompletedProcess(
                command,
                0,
                "LoadState=not-found\nActiveState=inactive\n"
                if command[0] == "systemctl"
                else "",
                "",
            )

        c.stack.enter_context(patch.object(runtime, "service_run", side_effect=service))
        if phase == "upgrade":
            assert c.admin(base / "only", *args) == 0
            assert c.admin(base / "change2", *args) == 0, c.stderr.getvalue()
            show("upgrade", c.host.transactions, list(c.host.installed))
            marker = state / "installed/worker"
            assert marker.read_text().splitlines() == ["1.2.3", "1"]
            bk = c.root / "saved"
            shutil.copytree(state, bk)
            for where in (
                "metadata/worker.json",
                "environment/worker.json",
                "installed/worker",
            ):
                shutil.rmtree(state)
                shutil.copytree(bk, state)
                run(base / "higher", "install", 99, stop_at=["replace", where])
                p = json.loads((state / "pending-operation.json").read_text())
                show(where, marker.read_text().splitlines(), p["build"])
                assert p["build"] == 2 and marker.read_text().splitlines() == [
                    "1.2.3",
                    ("2" if where == "installed/worker" else "1"),
                ]
                check()
                run(base / "higher", "install")
                assert not (
                    state / "pending-operation.json"
                ).exists() and marker.read_text().splitlines() == ["1.2.3", "2"]
                check()
        elif phase == "continue":
            for _ in range(2):
                assert c.admin(base / "only", *args) == 0, c.stderr.getvalue()
            conflict()
            run(
                base / "prior",
                "uninstall",
                99,
                stop_at=["replace", "uninstalled/worker"],
            )
            assert c.admin("--remove", "worker") == 1 and not c.host.transactions, (
                c.stderr.getvalue()
            )
            show("pending removal refused", c.stderr.getvalue()[-165:])
            run(base / "prior", "uninstall")
            check()
            conflict()
            save()
        elif phase in ("pre", "post"):
            auth = c.host.run / "cedar/erase-authorization"
            real = c.host.remove

            def stop(names, done):
                assert auth.is_file()
                if phase == "post":
                    status = real(names, done)
                    assert status.returncode == 0
                show("kill", phase, auth.exists(), list(c.host.installed))
                check()
                save()
                os._exit(99)

            c.host.remove = stop
            c.admin("--remove", "worker")
            raise RuntimeError(c.stderr.getvalue())
        elif phase == "finish":
            assert c.admin("--remove", "worker") == 0, c.stderr.getvalue()
            assert list(c.host.installed) == ["cedar-tools"]
            assert not (c.host.run / "cedar/erase-authorization").exists()
            show("zero releases", c.host.transactions)
            check()
            assert c.admin(delivery, *args) == 0, c.stderr.getvalue()
            assert digest(c.host.installed["cedar-worker-1.2.3-1"]) == digest(
                next(delivery.iterdir())
            )
            run(new, "install", 99, stop_at=["replace", "installed/worker"])
            run(new, "install")
            check()
            assert (state / "installed/worker").read_text().splitlines() == [
                "1.2.3",
                "1",
            ]
            assert (
                not (state / "uninstalled/worker").exists()
                and not (state / "pending-operation.json").exists()
            )
            show("done", c.host.transactions, list(c.host.installed))
finally:
    c.doCleanups()
