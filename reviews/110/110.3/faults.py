"""Reproduce observed first-install, interrupted write and environment behavior in isolated releases."""

import base64
import json
import os
import shutil
import sys
from pathlib import Path

from helpers.retry_fixture import REAL_RUN
from platform_tests.test_environment_components import (
    TargetEffectTests,
    environment_file,
)

base = Path(__file__).resolve().parent


def show(*s):
    print(*s, file=sys.__stdout__, flush=True)


c = TargetEffectTests()
try:
    c.setUp()
    home = c.root / "persist"
    home.mkdir()
    (home / "prod1.yaml").write_text(
        environment_file(["accounts", "ledger"], {"Logging__Level": "Debug"})
    )
    (home / "prod1.yaml").chmod(0o600)
    rec = c.root / "result"
    output = home / ".config/containers/systemd/myproduct-accounts.yaml"

    def run(action="install", env=None, name="accounts", **opts):
        root = c.releases_built[name]
        p = dict(
            root=str(root),
            home=str(home),
            source=str(root / "deployment/deploy.py"),
            action=action,
            record=str(rec),
            environment=env,
            **opts,
        )
        r = REAL_RUN(
            [sys.executable, "-B", str(base / "driver.py")],
            input=json.dumps(p),
            env=dict(os.environ, HOME=str(home)),
            capture_output=True,
            text=True,
        )
        events = json.loads(rec.read_text())["events"]
        y = home / ".config/containers/systemd/myproduct-accounts.yaml"
        show(
            name,
            action,
            env,
            opts,
            r.returncode,
            ("Debug" if "Debug" in y.read_text() else "default") if y.exists() else "-",
            events[-1][:2]
            if r.returncode
            else [e[1:] for e in events if e[0] == "boundary"],
        )
        if r.returncode not in (0, 99) and events[-1][0] != "error":
            raise RuntimeError("Unexpected driver failure")
        return r.returncode

    assert run("init-config", "prod1") == 0
    bak = c.root / "bak"
    shutil.copytree(home, bak)

    def reset():
        shutil.rmtree(home)
        shutil.copytree(bak, home)

    assert run(env="prod1") == 0
    count = sum(e[0] == "boundary" for e in json.loads(rec.read_text())["events"])
    show("boundaries", count)

    def snap():
        return {
            str(f.relative_to(home)): (f.read_bytes(), f.stat().st_mode)
            for f in home.rglob("*")
            if f.is_file()
        }

    good = snap()
    for i in range(1, count + 1):
        reset()
        assert run(env="prod1", cut=i) == 99
        assert run(env="prod1") == 0
        assert snap() == good
    show("all match", count)
    assert run("init-config", "prod1", "ledger") == 0
    assert run(env="prod1", name="ledger", die_secret=True) == 99
    assert (home / "ledger/credentials/api-secret/value").stat().st_size == 0
    assert run(env="prod1", name="ledger") == 1
    for retry in (None, "prod1"):
        reset()
        assert run(env="prod1", record_interrupt="environment/accounts.json") == 99
        assert run(env=retry) == 0
        assert ("Debug" in output.read_text()) == bool(retry)
    assert run() == 1
    (home / "environment/accounts.json").unlink()
    assert run() == 0 and "Information" in output.read_text()
    reset()
    assert run(env="prod1", stop_at=["replace", "environment/accounts.json"]) == 99
    assert run() == 1
    assert run(env="prod1") == 0

    for fault in ("kill", "full"):
        reset()
        assert run(env="prod1", net=fault) == (99 if fault == "kill" else 1)
        assert (home / "pending-operation.json").exists() and not (
            home / "installed/accounts"
        ).exists()
        assert run(env="prod1") == 1
        assert run(env="prod1") == 1
    for part in (
        ".pending-",
        "metadata/.install-",
        "environment/.install-",
        "installed/.install-",
    ):
        reset()
        assert run(env="prod1", full=part) == 1
        assert run(env="prod1") == 0
    reset()
    assert run(env="prod1") == 0
    shutil.rmtree(bak)
    shutil.copytree(home, bak)
    for n in (0, 3, 32):
        reset()
        target = home / "ledger/credentials/api-secret/value"
        assert run("init-config", "prod1", "ledger") == 0
        assert run(env="prod1", name="ledger", short=n) == 1
        data = target.read_bytes()
        rc = run(env="prod1", name="ledger")
        y = home / ".config/containers/systemd/myproduct-ledger.yaml"
        assert rc == (1 if n == 0 else 0)
        assert target.read_bytes() == data and len(data) == n
        if n:
            assert base64.b64encode(data) in y.read_bytes()
        show(
            "credential",
            len(data),
            oct(target.stat().st_mode & 511),
            data == target.read_bytes(),
            rc,
            "in yaml",
            y.exists() and base64.b64encode(data) in y.read_bytes(),
        )
    target.unlink()
    assert run(env="prod1", name="ledger") == 1 and not target.exists()
    y.unlink()
    assert run(env="prod1", name="ledger") == 1 and not target.exists()
    reset()
    assert run("init-config", "prod1", "ledger", full="config.yaml.partial") == 1
    assert not (home / "ledger/config.yaml").exists()
    assert (
        run("init-config", "prod1", "ledger", stop_at=["link", "ledger/config.yaml"])
        == 99
    )
    cfg = home / "ledger/config.yaml"
    old = cfg.read_bytes()
    show("link count before", cfg.stat().st_nlink)
    run("init-config", "prod1", "ledger")
    assert run(env="prod1", name="ledger") == 0 and cfg.read_bytes() == old
    show("link count after", cfg.stat().st_nlink)
finally:
    c.doCleanups()
