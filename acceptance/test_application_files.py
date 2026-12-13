"""acceptance/application_files.py: the lab's check of build/versions (backlog 92).

Each defect the check exists for is planted in otherwise correct files.
"""

import tempfile
import unittest
from pathlib import Path

import application_files
from test_acceptance import shell_code

REVISION = "eaa4e0f342253ee8578b017862d395ca1ad5503b"
STARTED = 1797141800  # 2026-12-13T06:03:20Z
IMAGES = {"TODO_BACKEND_VER": "0.2.2", "WHOAMI_BACKEND_VER": "0.1.1"}
BUILT = "2026-12-13T06:05:00"
GOOD = {
    "identity": f"0.4.15.eaa4e0f34225\n{BUILT}\n",
    "app1": f"0.2.2.eaa4e0f34225\n{BUILT}\n",
    "app2": f"0.2.2.eaa4e0f34225\n{BUILT}\n",
    "app3": f"0.1.1.eaa4e0f34225\n{BUILT}\n",
    "help": f"0.4.13.eaa4e0f34225\n{BUILT}\n",
}


class ApplicationFilesTests(unittest.TestCase):
    def setUp(self):
        self.directory = Path(self.enterContext(tempfile.TemporaryDirectory()))

    def check(self, files):
        for component, text in files.items():
            path = self.directory / f"{component}_version.txt"
            if isinstance(text, bytes):
                path.write_bytes(text)
            else:
                path.write_bytes(text.encode())
        return application_files.check(
            self.directory, IMAGES, REVISION, STARTED, "0.4.13", "0.4.15", STARTED + 600
        )

    def test_the_expected_files_pass(self):
        self.assertEqual(self.check(GOOD), [])

    def test_each_defect_fails(self):
        cases = (
            ("platform", f"1.28.eaa4e0f34225\n{BUILT}\n", "build/versions holds"),
            ("help", None, "build/versions holds"),
            (
                "help",
                f"0.4.12.eaa4e0f34225\n{BUILT}\n",
                "help_version.txt does not start",
            ),
            (
                "app3",
                f"0.1.1.000000000000\n{BUILT}\n",
                "app3_version.txt does not start",
            ),
            (
                "identity",
                "0.4.15.eaa4e0f34225\n",
                "identity_version.txt does not start",
            ),
            ("identity", f"0.4.15.eaa4e0f34225\n{BUILT}Z\n", "has no UTC build time"),
            (
                "identity",
                "0.4.15.eaa4e0f34225\n2026-12-13T6:5:0\n",
                "has no UTC build time",
            ),
            (
                "identity",
                "0.4.15.eaa4e0f34225\n2026-12-13T06:05:61\n",
                "has no UTC build time",
            ),
            (
                "identity",
                f"0.4.15.eaa4e0f34225\r\n{BUILT}\r\n",
                "identity_version.txt does not start",
            ),
            (
                "identity",
                f"0.4.15.eaa4e0f34225\n{BUILT}\r\n",
                "has no UTC build time",
            ),
            (
                "identity",
                b"0.4.15.eaa4e0f34225\n\xff\n",
                "identity_version.txt is not UTF-8",
            ),
            (
                "identity",
                "0.4.15.eaa4e0f34225\n2026-12-13T05:50:00\n",
                "outside this run",
            ),
            (
                "identity",
                "0.4.15.eaa4e0f34225\n2026-12-13T06:20:00\n",
                "outside this run",
            ),
            ("app2", "0.2.2.eaa4e0f34225\n2026-12-13T06:06:00\n", "their files differ"),
        )
        for component, text, message in cases:
            with self.subTest(component=component, text=text):
                for path in self.directory.iterdir():
                    path.unlink()
                files: dict[str, str | bytes] = dict(GOOD)
                if text is None:
                    del files[component]
                else:
                    files[component] = text
                failures = self.check(files)
                self.assertTrue(failures)
                self.assertIn(message, failures[0])

    def test_no_directory_fails(self):
        failures = application_files.check(
            self.directory / "versions",
            IMAGES,
            REVISION,
            STARTED,
            "0.4.13",
            "0.4.15",
            STARTED,
        )
        self.assertIn("build/versions holds []", failures[0])

    def test_both_dev_starts_run_the_check_after_the_start(self):
        remote = Path(__file__).with_name("remote.sh").read_text()
        for action, call in (
            ("dev-up", "python3 acceptance/application_files.py build/versions"),
            ("versionless-dev-up", 'python3 "$src/acceptance/application_files.py"'),
        ):
            with self.subTest(action=action):
                body = shell_code(remote, action=action)
                self.assertLess(body.index("./dev/dev.sh up"), body.index(call))


if __name__ == "__main__":
    unittest.main()
