"""Observe how the smoke checks handle bad responses without calling a server."""

import runpy
from types import SimpleNamespace
from unittest.mock import Mock

for name, fn in [
    ("smoke-test", "check_help"),
    ("whoami-smoke-test", "check_error_response"),
]:
    target = runpy.run_path("dev/" + name + ".py")[fn]
    fake = SimpleNamespace(
        status_code=200,
        text="",
        headers={"Location": "https://example.invalid/?state=synthetic"},
    )
    session = Mock()
    session.get.return_value = session.post.return_value = fake
    try:
        target(session)
    except AssertionError:
        print(fn, "rejected bad response")
    else:
        print(fn, "accepted bad response")
