"""The authenticated HTTPS checks must fail when the app gives a wrong answer.

Each case starts the real program in a new interpreter. A small stand-in for the
requests package plays the app, with one named fault, and records every request.
"""

import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
RUN = "20260102-030405-abcd"

SITE = r"""
import json, os
from pathlib import Path
from urllib.parse import urlparse

FAULT = os.environ.get("FAULT", "")
BASE = os.environ["APP_BASE_PATH"]
STATE = Path(os.environ["SITE_STATE"])
PAGES = ["", "login.html", "tasks.html", "troubleshooting.html"]
HEADINGS = ["Todo help", "Signing in and out", "Using the task list",
            "When something does not work"]

class RequestException(Exception):
    pass

class Response:
    def __init__(self, url, status=200, body=None, text="", headers=None):
        self.url, self.status_code, self.body = url, status, body
        self.text, self.headers = text, headers or {}
    def json(self):
        return self.body
    def raise_for_status(self):
        if self.status_code >= 400:
            raise RequestException("HTTP error")

class Session:
    def __init__(self):
        self.headers, self.user = {}, None
        self.cookies = self
    def set(self, name, value, **scope):
        self.user = value
    def get(self, url, **options):
        return self.answer("GET", url, options)
    def post(self, url, **options):
        return self.answer("POST", url, options)
    def answer(self, method, url, options):
        path = urlparse(url).path
        with open(os.environ["SITE_LOG"], "a") as log:
            log.write(method + " " + path + "\n")
        form = options.get("data") or {}
        if path == BASE + "/auth/login" and options.get("allow_redirects") is False:
            return Response(url, 302, headers={"Location": url + "?state=s"})
        if path == BASE + "/auth/login":
            return Response("https://proxy/identity/account/login",
                text='<input type="hidden" name="__RequestVerificationToken" value="t">')
        if path == "/identity/account/login":
            self.user = form["username"]
            return Response("https://proxy" + BASE + "/")
        if path == BASE + "/auth/callback":
            return Response(url, 200 if FAULT == "error-accepted" else 400)
        if path == BASE + "/auth/me":
            user = "mallory" if FAULT == "wrong-user" else self.user
            return Response(url, body={"user": {"sub": user}, "csrf": "c"})
        if path == BASE + "/auth/logout":
            if FAULT == "logout-refused":
                return Response(url, 403)
            if FAULT != "logout-ignored":
                self.user = None
            return Response(url, 204)
        if path == BASE + "/api/claims":
            user = "mallory" if FAULT == "wrong-claims" else self.user
            return Response(url, 200 if self.user else 401,
                            [{"type": "sub", "value": user}])
        if path == BASE + "/api/todos":
            rows = json.loads(STATE.read_text()) if STATE.exists() else []
            if method == "POST":
                row = {"id": len(rows) + 1, "title": options["json"]["title"],
                       "user": self.user}
                STATE.write_text(json.dumps(rows + [row]))
                return Response(url, 201, row)
            if FAULT != "shared-rows":
                rows = [row for row in rows if row["user"] == self.user]
            if FAULT in ("no-rows", "no-rows-" + self.user):
                rows = []
            return Response(url, body=rows)
        links = "".join('<a href="%s"></a>' % link for link in
            ["/help/" + page for page in PAGES] + ["/app1/", "/app2/"])
        if path == "/help/help.css":
            return Response(url, headers={"Content-Type": "text/css"})
        if path == "/help" and options.get("allow_redirects") is False:
            return Response(url, 308, headers={"Location": "/help/"})
        if path == "/help":
            return Response(url + "/")
        if FAULT == "empty-help" and path.startswith("/help/"):
            return Response(url)
        for page, heading in zip(PAGES, HEADINGS):
            if path == "/help/" + page:
                return Response(url, text="<h1>" + heading + "</h1>" + links)
        if path == BASE + "/":
            return Response(url, text=links)
        return Response(url, 404)
"""

# One function of a shared module, for the checks a short stand-in can answer.
CALL = """
import importlib.util, sys
spec = importlib.util.spec_from_file_location("smoke", sys.argv[1])
smoke = importlib.util.module_from_spec(spec)
spec.loader.exec_module(smoke)
getattr(smoke, sys.argv[2])(smoke.client())
print("PASS: " + sys.argv[2])
"""

HELP = ["-c", CALL, "dev/smoke-test.py", "check_help"]
ERROR = ["-c", CALL, "dev/whoami-smoke-test.py", "check_error_response"]


def write_ca(path):
    """A certificate that a TLS client can load; its key is not kept."""
    subprocess.run(
        ["openssl", "req", "-x509", "-newkey", "ec", "-pkeyopt",
         "ec_paramgen_curve:prime256v1", "-nodes", "-subj", "/CN=test",
         "-keyout", os.devnull, "-out", str(path)],
        check=True, capture_output=True,
    )  # fmt: skip


class SmokeCheckTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        (self.root / "requests.py").write_text(SITE)
        for user in ("alice", "bob"):
            (self.root / (user + "-password")).write_text("synthetic\n")
        write_ca(self.root / "ca.crt")
        self.markers = self.root / "markers.json"
        self.session = self.root / "session.json"
        self.session.write_text(
            json.dumps(
                [{"name": "app3-session", "value": "alice", "domain": "", "path": "/"}]
            )
        )

    def run_check(self, arguments, fault="", optimize=False, base_path="/app1"):
        """Run one program; return its result and the requests it made."""
        log = self.root / "requests.log"
        log.write_text("")
        environment = {
            name: value
            for name, value in os.environ.items()
            if name != "PYTHONOPTIMIZE"
        }
        environment.update(
            PYTHONPATH=str(self.root),
            PYTHONDONTWRITEBYTECODE="1",
            PUBLIC_ORIGIN="https://proxy",
            APP_BASE_PATH=base_path,
            SMOKE_PASSWORD_DIR=str(self.root),
            SMOKE_CA_FILE=str(self.root / "ca.crt"),
            SITE_STATE=str(self.root / "state.json"),
            SITE_LOG=str(log),
            FAULT=fault,
        )
        if optimize:
            environment["PYTHONOPTIMIZE"] = "1"
        result = subprocess.run(
            [sys.executable, *arguments],
            cwd=str(ROOT),
            env=environment,
            capture_output=True,
            text=True,
            check=False,
            timeout=60,
        )
        return result, log.read_text().splitlines()

    def marker_check(self, operation="check", run=RUN, **options):
        return self.run_check(
            ["acceptance/markers.py", operation, str(self.markers), run], **options
        )

    def assert_refused(self, result):
        self.assertNotEqual(result.returncode, 0, result.stdout)
        self.assertNotIn("PASS", result.stdout)

    def test_right_answers_pass(self):
        for name, arguments in (("help", HELP), ("OIDC error", ERROR)):
            with self.subTest(name):
                result, _ = self.run_check(arguments)
                self.assertEqual(result.returncode, 0, result.stderr)
        for operation in ("create", "check"):
            with self.subTest(markers=operation):
                result, _ = self.marker_check(operation)
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertEqual(result.stdout.count("PASS marker"), 2)
        for operation in ("check", "logout"):
            with self.subTest(session=operation):
                result, _ = self.run_check(
                    ["acceptance/whoami_session.py", operation, str(self.session)],
                    base_path="/app3",
                )
                self.assertEqual(result.returncode, 0, result.stderr)

    def test_wrong_answers_fail_without_pass(self):
        self.assertEqual(self.marker_check("create")[0].returncode, 0)
        for fault in ("no-rows", "shared-rows", "wrong-user"):
            with self.subTest(markers=fault):
                self.assert_refused(self.marker_check(fault=fault)[0])
        self.assert_refused(self.run_check(HELP, fault="empty-help")[0])
        self.assert_refused(self.run_check(ERROR, fault="error-accepted")[0])
        for fault in ("wrong-claims", "logout-refused", "logout-ignored"):
            with self.subTest(session=fault):
                self.assert_refused(
                    self.run_check(
                        ["acceptance/whoami_session.py", "logout", str(self.session)],
                        fault=fault,
                        base_path="/app3",
                    )[0]
                )

    def test_an_incomplete_marker_file_is_refused_before_any_request(self):
        """The check never decides by itself which users to look at."""
        self.assertEqual(self.marker_check("create")[0].returncode, 0)
        saved = json.loads(self.markers.read_text())
        wrong_title = dict(saved, bob=dict(saved["bob"], title="Another todo"))
        for name, content in (
            ("nobody", {}),
            ("alice only", {"alice": saved["alice"]}),
            ("a third user", dict(saved, carol=saved["bob"])),
            ("another title", wrong_title),
            ("no id", dict(saved, bob={"title": saved["bob"]["title"]})),
        ):
            with self.subTest(name):
                self.markers.write_text(json.dumps(content))
                result, requests = self.marker_check()
                self.assert_refused(result)
                self.assertEqual(requests, [])
        self.markers.write_text(json.dumps(saved))
        with self.subTest("another run"):
            self.assert_refused(self.marker_check(run="another-run")[0])
        with self.subTest("another app"):
            self.assert_refused(self.marker_check(base_path="/app2")[0])
        result, requests = self.marker_check()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(requests.count("GET /app1/api/todos"), 2)

    def test_a_marker_missing_for_the_last_user_only_fails(self):
        self.assertEqual(self.marker_check("create")[0].returncode, 0)
        result, requests = self.marker_check(fault="no-rows-bob")
        self.assertNotEqual(result.returncode, 0, result.stdout)
        self.assertNotIn("marker bob", result.stdout)
        self.assertEqual(requests.count("GET /app1/api/todos"), 2)

    def test_optimized_python_is_refused_before_any_request(self):
        """Optimized Python drops assert statements, so a check would do nothing."""
        self.assertEqual(self.marker_check("create")[0].returncode, 0)
        markers = ["acceptance/markers.py", "check", str(self.markers), RUN]
        session = ["acceptance/whoami_session.py", "check", str(self.session)]
        for arguments in (
            markers,
            session,
            ["acceptance/shared_login.py"],
            ["dev/smoke-test.py"],
            ["dev/whoami-smoke-test.py"],
            HELP,
            ERROR,
        ):
            with self.subTest(arguments=arguments[-2:]):
                result, requests = self.run_check(
                    arguments, fault="no-rows", optimize=True
                )
                self.assert_refused(result)
                self.assertIn("PYTHONOPTIMIZE", result.stderr)
                self.assertEqual(requests, [])


if __name__ == "__main__":
    unittest.main()
