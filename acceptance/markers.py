"""Authenticated persistence checks, executed only in VM-1's smoke-test venv."""

import importlib.util
import json
import os
import ssl
import sys
from pathlib import Path

spec = importlib.util.spec_from_file_location(
    "smoke", Path(__file__).resolve().parent.parent / "dev/smoke-test.py"
)
assert spec is not None and spec.loader is not None
smoke = importlib.util.module_from_spec(spec)
spec.loader.exec_module(smoke)


USERS = ("alice", "bob")


def expected_title(run_id, user):
    """Name the one Todo this run created for a user in the selected app."""
    return f"Acceptance {run_id} {smoke.BASE_PATH} {user}"


def read_markers(path, run_id):
    """Return both users' saved markers; anything but this run's is refused."""
    markers = json.loads(path.read_text())
    if set(markers) != set(USERS):
        raise RuntimeError("The marker file does not hold exactly the two users")
    for user in USERS:
        if markers[user]["title"] != expected_title(run_id, user):
            raise RuntimeError("The marker file belongs to another run or app")
        if not markers[user]["id"]:
            raise RuntimeError("The marker file has no Todo id")
    return markers


def prepare():
    """Create the markers when asked, and return them once all that a check reads is there."""
    action, filename, run_id = sys.argv[1:]
    for user in USERS:
        (Path(os.environ["SMOKE_PASSWORD_DIR"]) / (user + "-password")).read_text()
    ssl.create_default_context(cafile=os.environ["SMOKE_CA_FILE"])
    path = Path(filename)
    if action == "create":
        if path.exists():
            raise RuntimeError("Markers already created")
        created = {}
        for user in USERS:
            session = smoke.login(user)
            title = expected_title(run_id, user)
            response = session.post(
                smoke.app_url("/api/todos"), json={"title": title}, timeout=10
            )
            response.raise_for_status()
            created[user] = {"id": response.json()["id"], "title": title}
        path.write_text(json.dumps(created))
    return read_markers(path, run_id)


def check(markers):
    """Verify persistent Todo markers and per-user access separation."""
    for user in USERS:
        session = smoke.login(user)
        response = smoke.get(session, "/api/todos")
        response.raise_for_status()
        rows = response.json()
        marker = markers[user]
        if not any(
            r["id"] == marker["id"] and r["title"] == marker["title"] for r in rows
        ):
            raise RuntimeError("A saved marker is missing")
        for other in USERS:
            if other != user and any(r["id"] == markers[other]["id"] for r in rows):
                raise RuntimeError("Another user's marker is visible")
        print(
            "PASS marker {} id={} title={}".format(user, marker["id"], marker["title"])
        )


def main():
    """Exit 1 when the check could not begin, 3 when the app did not pass it."""
    status = 1
    try:
        markers = prepare()
        status = 3
        check(markers)
    except Exception:  # noqa: BLE001 - never expose auth response bodies
        print(
            "FAIL: authenticated marker operation; see preceding step", file=sys.stderr
        )
        raise SystemExit(status)


if __name__ == "__main__":
    main()
