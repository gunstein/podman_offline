"""Compare interrupted operations with a matching, uninterrupted run."""

import json
import shutil
import sys
from pathlib import Path

from helpers import retry_lifecycle as rl

base = Path(__file__).resolve().parent
rl.DRIVER = base / "driver.py"


def show(*s):
    print(*s, file=sys.__stdout__, flush=True)


def run_phase(phase):
    c = rl.RetryFixture()
    try:
        c.setUp()
        home = c.root / "home"
        if phase == "return":
            c.attempt("uninstall")
        if phase == "update":
            c.changed()
        action = "uninstall" if phase in ("uninstall", "delete") else "install"
        delete = phase == "delete"

        def run(**kwargs):
            return c.attempt(action, delete_data=delete, **kwargs)

        vols = c.root / "host-volumes.json"
        volumes = ["app1-data", "app1-session", "app2-data"]

        def reset():
            shutil.rmtree(home)
            shutil.copytree(c.root / "bak", home, symlinks=True)
            vols.write_text(json.dumps(volumes))

        shutil.copytree(home, c.root / "bak", symlinks=True)
        reset()
        steps = [e[1:] for e in run() if e[0] == "boundary"]
        show(phase, len(steps), steps)

        def check():
            assert not (home / "pending-operation.json").exists()
            assert (home / "installed/app1").exists() == (action == "install")
            assert (home / "uninstalled/app1").exists() == (action == "uninstall")
            assert c.protected() == {
                k: v
                for k, v in c.before.items()
                if not (delete and k.startswith("app1/"))
            }
            assert json.loads(vols.read_text()) == (
                ["app2-data"] if delete else volumes
            )

        check()
        for i, step in enumerate(steps, 1):
            reset()
            try:
                run(expected=99, cut=i)
                if (
                    step == ["unlink", "pending-operation.json"]
                    and action == "uninstall"
                ):
                    check()
                    show(i, "already finished", run(expected=1)[-1])
                    continue
                run()
                check()
                show(i, "ok")
            except Exception as ex:
                raise RuntimeError((phase, i, step)) from ex
    finally:
        c.doCleanups()


for phase in ["update", "uninstall", "return", "delete"]:
    run_phase(phase)
