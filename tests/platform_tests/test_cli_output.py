"""deploy.sh's argparse command line and operator messages."""

import contextlib
import copy
import io
import logging
import socket
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import bundle
from deployment import cli, common, deploy, output

from helpers.deploy_fixture import DeployFixture
from helpers.product_fixture import REPO, ProductFixture, pod


class ParserTests(DeployFixture):
    """Every accepted form, refusals and help, without running a command."""

    def parse(self, *arguments):
        return cli.parser().parse_args(list(arguments))

    def test_accepted_forms_keep_their_meaning(self):
        for arguments, expected in (
            (["validate"], {"command": "validate"}),
            (["prepare"], {"command": "prepare"}),
            (["install"], {"command": "install"}),
            (["init-layout"], {"command": "init-layout"}),
            (["init-config", "app1"], {"command": "init-config", "component": "app1"}),
            (
                [
                    "init-config",
                    "app1",
                    "--set",
                    "IP_ADDRESS=192.0.2.1",
                    "--set",
                    "X=a=b",
                ],
                {"set": [("IP_ADDRESS", "192.0.2.1"), ("X", "a=b")]},
            ),
            (["uninstall"], {"component": None, "delete_data": False}),
            (["uninstall", "app1"], {"component": "app1", "delete_data": False}),
            (["uninstall", "--delete-data"], {"component": None, "delete_data": True}),
            (
                ["uninstall", "app1", "--delete-data"],
                {"component": "app1", "delete_data": True},
            ),
            (
                ["uninstall", "--delete-data", "app1"],
                {"component": "app1", "delete_data": True},
            ),
            (["status"], {"command": "status", "json": False}),
            (["status", "--json"], {"command": "status", "json": True}),
            (["install", "--verbose"], {"command": "install", "verbose": True}),
            (["--verbose", "install"], {"command": "install", "verbose": True}),
            (["install"], {"verbose": False}),
        ):
            with self.subTest(arguments=arguments):
                parsed = vars(self.parse(*arguments))
                for key, value in expected.items():
                    self.assertEqual(parsed[key], value)

    def test_refused_forms_exit_two_on_stderr_without_running(self):
        for arguments in (
            [],
            ["unknown"],
            ["prepare", "extra"],
            ["install", "prepare"],
            ["init-config"],
            ["init-config", "app1", "app2"],
            ["init-config", "my_identity"],
            ["init-config", "app1", "--set", "lower=1"],
            ["init-config", "app1", "--set", "NOVALUE"],
            ["uninstall", "app1", "app2"],
            ["uninstall", "--delete-data", "--delete-data"],
            ["uninstall", "--delete"],
            ["status", "worker"],
            ["status", "--js"],
            ["status", "--json", "--json"],
            ["status", "--delete-data"],
            ["--verb", "install"],
            # Subparsers fill their own namespace; repeats count over the line.
            ["--verbose", "validate", "--verbose"],
            # No accepted form needs the separator (component IDs never start with -).
            ["--"],
            ["uninstall", "--"],
            ["init-config", "--", "app1"],
            ["install", "--verbose", "--verbose"],
        ):
            with self.subTest(arguments=arguments):
                self.stdout.truncate(0)
                self.stderr.truncate(0)
                with mock.patch.object(deploy, "install") as install:
                    self.assertEqual(cli.main(arguments), 2)
                install.assert_not_called()
                self.assertEqual(self.stdout.getvalue(), "")
                self.assertIn("Usage: ./deploy.sh ", self.stderr.getvalue())
                self.assertIn("ERROR: ", self.stderr.getvalue())
        self.process.assert_not_called()

    def test_a_refused_setting_is_never_repeated(self):
        """The message shows the form, not the value the operator typed."""
        for value in (
            "lower=SYNTHETIC-MARKER",
            "SYNTHETIC-MARKER",
            "=SYNTHETIC-MARKER",
        ):
            with self.subTest(value=value):
                self.stderr.seek(0)
                self.stderr.truncate()
                self.assertEqual(cli.main(["init-config", "app1", "--set", value]), 2)
                self.assertIn(
                    "ERROR: argument --set: expected KEY=VALUE, with KEY in capital "
                    "letters, digits and underscores",
                    self.stderr.getvalue(),
                )
                for stream in (self.stdout, self.stderr):
                    self.assertNotIn("SYNTHETIC", stream.getvalue())
                    self.assertNotIn("lower", stream.getvalue())

    def test_help_per_command_exits_zero_on_stdout(self):
        for command, usage in (
            (None, cli.USAGE),
            ("validate", "./deploy.sh validate"),
            ("prepare", "./deploy.sh prepare"),
            ("install", "./deploy.sh install"),
            ("init-layout", "./deploy.sh init-layout"),
            (
                "init-config",
                "./deploy.sh init-config <component> [--set KEY=VALUE ...]",
            ),
            ("uninstall", "./deploy.sh uninstall [<component>] [--delete-data]"),
            ("status", "./deploy.sh status [--json]"),
        ):
            with self.subTest(command=command):
                self.stdout.truncate(0)
                self.stdout.seek(0)
                arguments = ([command] if command else []) + ["--help"]
                self.assertEqual(cli.main(arguments), 0)
                self.assertTrue(self.stdout.getvalue().startswith("Usage: " + usage))
                self.assertIn(
                    "--verbose" if command else "init-config", self.stdout.getvalue()
                )
        self.process.assert_not_called()

    def test_build_bundle_arguments(self):
        with mock.patch.object(bundle, "build") as build:
            self.assertEqual(bundle.main(["--help"]), 0)
            self.assertTrue(
                self.stdout.getvalue().startswith(
                    "Usage: ./build-bundle.sh [<component> ...] [--build <number>] "
                    "[--version <component>=<version> ...] [--git-hash <hash>] "
                    "[--verbose]"
                )
            )
            self.assertIn("(default 1)", " ".join(self.stdout.getvalue().split()))
            # Bundles are environment-neutral: no --environment.
            build_1 = ["--build", "1"]
            for refused in (
                ["--verb"] + build_1,
                ["--verbose", "--verbose"] + build_1,
                ["--", "app1"] + build_1,
                ["--environment", "prod1"] + build_1,
                build_1 + ["--build=2"],
                build_1 + ["--git-hash", "a", "--git-hash", "b"],
                build_1 + ["--version", "identity"],
                build_1 + ["--version", "=1.2.3"],
                build_1 + ["--version", "app1=1.0.0", "--version", "app1=1.0.1"],
            ):
                with self.subTest(refused=refused):
                    self.stderr.truncate(0)
                    self.stderr.seek(0)
                    self.assertEqual(bundle.main(refused), 2)
                    errors = self.stderr.getvalue()
                    self.assertTrue(errors.startswith("Usage: ./build-bundle.sh "))
                    self.assertIn("\nERROR: ", errors)
                    self.assertNotIn("usage:", errors)
                    self.assertNotIn("error:", errors)
            build.assert_not_called()
            self.assertEqual(
                bundle.main(
                    ["app1", "help", "--verbose", "--build", "42", "--git-hash",
                     "a1b2c3d", "--version", "identity=1.2.1-rc.2"]
                ),
                0,
            )  # fmt: skip
            build.assert_called_once_with(
                ["app1", "help"], "42", {"identity": "1.2.1-rc.2"}, "a1b2c3d"
            )
            # An omitted --build reaches bundle.build as None; it picks the default.
            build.reset_mock()
            self.assertEqual(bundle.main(["app1", "--verbose"]), 0)
            build.assert_called_once_with(["app1"], None, {}, None)
        self.assertTrue(output.log.isEnabledFor(logging.DEBUG))
        self.assertIn("PASS: ./build-bundle.sh completed", self.stdout.getvalue())

    def test_deploy_environment_option(self):
        """install, validate and init-config take --environment once."""
        for line, expected in (
            (["install", "--environment", "prod1"], "prod1"),
            (["validate", "--environment=prod1"], "prod1"),
            (["init-config", "app", "--environment", "prod1"], "prod1"),
            (["check-environment", "prod1"], "prod1"),
            (["install"], None),
        ):
            with self.subTest(line=line):
                args = cli.parse(
                    cli.parser(), line, flags=("--verbose", "--environment")
                )
                self.assertEqual(args.environment, expected)
        for refused in (
            ["install", "--environment", "a", "--environment=b"],
            ["uninstall", "--environment", "a"],
            ["status", "--environment", "a"],
            ["check-environment"],
        ):
            with self.subTest(refused=refused):
                self.assertEqual(cli.main(refused), 2)


class MessageTests(DeployFixture):
    """One convention: INFO to stdout, WARNING/ERROR to stderr, DEBUG with --verbose."""

    def test_streams_per_message_class_and_unchanged_text(self):
        output.configure()
        output.log.info("[OK] step")
        output.log.info("PASS: done")
        output.log.debug("+ podman ps")
        output.log.warning("WARNING: careful; do this next")
        output.log.error("ERROR: failed; do that next")
        self.assertEqual(self.stdout.getvalue(), "[OK] step\nPASS: done\n")
        self.assertEqual(
            self.stderr.getvalue(),
            "WARNING: careful; do this next\nERROR: failed; do that next\n",
        )

    def test_handlers_follow_a_later_redirect(self):
        later = io.StringIO()
        with contextlib.redirect_stdout(later):
            output.log.info("[OK] redirected")
        self.assertEqual(later.getvalue(), "[OK] redirected\n")
        self.assertEqual(self.stdout.getvalue(), "")

    def test_host_commands_show_only_with_verbose(self):
        output.configure()
        deploy.run("podman", "ps")
        self.assertNotIn("+ podman ps", self.stdout.getvalue())
        output.configure(verbose=True)
        deploy.run("podman", "ps")
        self.assertIn("+ podman ps\n", self.stdout.getvalue())
        self.assertEqual(self.process.call_count, 2)


class Journal:
    """A fake /dev/log: a datagram socket that collects audit lines."""

    def __init__(self, directory):
        self.path = str(Path(directory) / "log")
        self.socket = socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM)
        self.socket.bind(self.path)
        self.socket.settimeout(0)

    def lines(self):
        found = []
        with contextlib.suppress(BlockingIOError):
            while True:
                found.append(self.socket.recv(65536).decode("utf-8"))
        return found

    def close(self):
        self.socket.close()


class AuditTests(ProductFixture):
    """Operator actions reach the journal; no secret value reaches any handler."""

    def setUp(self):
        super().setUp()
        directory = tempfile.TemporaryDirectory(prefix="journal-")
        self.addCleanup(directory.cleanup)
        self.journal = Journal(directory.name)
        self.addCleanup(self.journal.close)
        self.stack.enter_context(mock.patch.object(output, "SYSLOG", self.journal.path))

    def product(self):
        worker = {
            "defaults": {
                "SECRET_FILES": {
                    "worker-token": [
                        {"path": "credentials/token", "generate": ["value"]}
                    ]
                }
            },
            "manifests": [
                pod(
                    "worker-job",
                    "registry.example.test/team/worker:1",
                    ["secret:worker-token"],
                )
            ],
        }
        return {"worker": copy.deepcopy(worker)}

    def test_lifecycle_actions_are_audited_without_secret_values(self):
        self.write_product(self.product())
        releases = self.build_and_unpack()
        self.use_root(releases["worker"])
        self.assertEqual(cli.main(["init-config", "worker"]), 0)
        self.assertEqual(cli.main(["install", "--verbose"]), 0)
        # Read-only commands are not audited (the stubbed unit is not active).
        cli.main(["status"])
        self.assertEqual(cli.main(["uninstall", "--bad"]), 2)
        self.assertEqual(cli.main(["uninstall", "other"]), 1)
        lines = self.journal.lines()
        self.assertEqual(
            [line.split(": ", 1)[1] for line in lines],
            [
                "init-config worker (bundle 1.0.0 build 1): started",
                "init-config worker (bundle 1.0.0 build 1): completed",
                "install worker (bundle 1.0.0 build 1): started",
                "install worker (bundle 1.0.0 build 1): completed",
                "uninstall other (bundle 1.0.0 build 1): started",
                "uninstall other (bundle 1.0.0 build 1): failed (exit 1)",
            ],
        )
        for line in lines:
            self.assertRegex(line, r"^<14>myproduct\[[0-9]+\]: ")
        token = (common.STATE / "worker/credentials/token/value").read_text()
        self.assertTrue(token)
        self.assertIn("+ podman pull", self.stdout.getvalue())
        self.assertIn(
            "[OK] Loaded image registry.example.test/team/worker:1\n",
            self.stdout.getvalue(),
        )
        for text in (self.stdout.getvalue(), self.stderr.getvalue(), "".join(lines)):
            self.assertNotIn(token, text)

    def test_ctrl_c_is_a_short_error_and_a_failed_journal_line(self):
        self.write_product(self.product())
        self.use_root(self.build_and_unpack()["worker"])
        self.assertEqual(cli.main(["init-config", "worker"]), 0)
        self.stderr.seek(0)
        self.stderr.truncate()
        with mock.patch.object(cli.deploy, "install", side_effect=KeyboardInterrupt):
            self.assertEqual(cli.main(["install"]), 130)
        self.assertEqual(
            self.stderr.getvalue(),
            "ERROR: Interrupted; run the same command again to continue\n",
        )
        self.assertEqual(
            self.journal.lines()[-1].split(": ", 1)[1],
            "install worker (bundle 1.0.0 build 1): failed (exit 130)",
        )

    def test_uninstall_records_the_removed_installed_version(self):
        """An older bundle may uninstall a newer install; the journal says both."""
        self.write_product(self.product())
        old = self.build_and_unpack()["worker"]
        self.write_product(self.product(), version="1.1.0")
        new = self.build_and_unpack()["worker"]
        self.install(new)
        self.journal.lines()
        self.use_root(old)
        self.assertEqual(cli.main(["uninstall"]), 0)
        self.assertEqual(
            [line.split(": ", 1)[1] for line in self.journal.lines()],
            [
                "uninstall worker (bundle 1.0.0 build 1): started",
                (
                    "uninstall worker (bundle 1.0.0 build 1): completed; "
                    "removed 1.1.0 build 1"
                ),
            ],
        )

    def test_commands_work_without_a_journal(self):
        self.journal.close()
        self.write_product(self.product())
        releases = self.build_and_unpack()
        self.use_root(releases["worker"])
        for _ in range(3):  # Repeated configuration in one process.
            self.assertEqual(cli.main(["init-config", "worker"]), 0)
        output.audit("install worker 1.0.0: started")
        self.assertNotIn("Logging error", self.stderr.getvalue())
        self.assertNotIn("Traceback", self.stderr.getvalue())


class JournalShutdownTests(unittest.TestCase):
    """A missing or refusing journal leaves nothing to fail at interpreter exit."""

    def test_unreachable_journal_in_a_fresh_interpreter(self):
        with tempfile.TemporaryDirectory(prefix="journal-") as directory:
            refusing = Path(directory) / "log"
            # A bound socket path whose owner has gone: connections are refused.
            with socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM) as gone:
                gone.bind(str(refusing))
            for address in (str(refusing), str(Path(directory) / "missing")):
                with self.subTest(address=address):
                    code = (
                        "import sys\n"
                        "sys.path.insert(0, sys.argv[1])\n"
                        "from deployment import output\n"
                        "for _ in range(3):\n"
                        "    output.configure(product='shop', address=sys.argv[2])\n"
                        "    output.audit('install shop: started')\n"
                    )
                    result = subprocess.run(
                        [sys.executable, "-I", "-c", code, str(REPO), address],
                        stdout=subprocess.PIPE,
                        stderr=subprocess.PIPE,
                        universal_newlines=True,
                        check=False,
                        timeout=30,
                    )
                    self.assertEqual((result.returncode, result.stderr), (0, ""))
