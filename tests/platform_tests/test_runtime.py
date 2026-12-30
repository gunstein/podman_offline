"""<product>, the runtime command, against a fake host.

The installed releases are directories with a real descriptor in
bundle.yaml and lines of rpm -qa; FakeReleases plays each release's deploy.sh
(init-layout, status --json, init-config, install, status) and remembers what
it installed. The credential move runs for real on temporary directories.
"""

import contextlib
import errno
import fcntl
import io
import itertools
import json
import os
import pwd
import re
import shutil
import stat
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import yaml
from deployment import catalog, common, environment, output

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "tools"))
import host  # pyright: ignore[reportMissingImports] - tools/ is added above
import runtime  # pyright: ignore[reportMissingImports] - tools/ is added above

ACCOUNT = pwd.struct_passwd(
    ("operator-a", "x", 1000, 1000, "", "/home/operator-a", "/bin/bash")
)
# The gateway's new config, written with the answers in one step.
WEB_INIT = (
    "init-config web --set PUBLIC_ORIGIN=https://shop.example:9443 "
    "--set HTTPS_PORT=9443 --set IP_ADDRESS=10.0.0.5"
)
# A gateway, an app that needs it and a worker that needs nothing.
ROOT = Path(__file__).resolve().parents[2]
DESCRIPTORS = {
    "web": {"requires": {}, "accepts": {"routes": "web-routes"}},
    "api": {"requires": {"web": {"min": "1.0.0", "before": "2.0.0"}}, "accepts": {}},
    "worker": {"requires": {}, "accepts": {}},
}
IMAGES = {"web": 100, "api": 30, "worker": 20}  # bytes in images.tar


class FakeReleases:
    """The installed releases and their deploy.sh, as the runtime command sees them."""

    def __init__(self, lib):
        self.lib = lib
        self.rpm_lines = []
        self.releases = {}  # release directory name -> (component, version, build)
        self.installed = {}  # component -> (version, build) completed
        self.pending = None
        self.fail = set()  # components whose install fails
        self.check_fail = set()  # components whose check-environment fails
        self.overrides = {}  # component -> what an environment gives it
        self.changed = set()  # completed components whose environment changed
        self.calls = []
        self.volumes = []  # Podman volumes in the product's own storage
        self.declared = {}  # component -> volumes its installed manifests declare
        self.running = set()  # components whose unit and pod run
        self.stuck = set()  # components whose pod survives the unit's stop
        self.busy = set()  # volumes podman cannot delete
        self.query_fails = None  # "systemctl" or "podman": every query fails
        self.host_calls = []
        self.used = []  # the release directory of each deploy.sh call

    def service_command(self, args, env, done):
        """systemctl --user and podman, which need the product's own paths."""
        self.host_calls.append(args)
        if args[0] == self.query_fails:
            return done(status=125, stderr="cannot connect\n")
        root = self.lib / "cedar"
        if (
            env.get("XDG_DATA_HOME") != str(root / "storage")
            or env.get("XDG_CONFIG_HOME") != str(root / "config")
            or env.get("XDG_RUNTIME_DIR") != "/run/user/1000"
            or "CONTAINER_HOST" in env
            or "CONTAINERS_STORAGE_CONF" in env
        ):
            return done()  # Another storage and no manager: nothing is there.
        if args[:3] == ["systemctl", "--user", "show"]:
            name = args[-1][len("cedar-") : -len(".service")]
            state = "active" if name in self.running else "inactive"
            loaded = "loaded" if name in self.installed else "not-found"
            return done(f"LoadState={loaded}\nActiveState={state}\n")
        if args[:3] == ["systemctl", "--user", "stop"]:
            self.running.discard(args[-1][len("cedar-") : -len(".service")])
            return done()
        if args[:3] == ["podman", "pod", "ps"]:
            return done("".join(f"{c}-pod\n" for c in self.running | self.stuck))
        if args[:3] == ["podman", "volume", "ls"]:
            return done("".join(name + "\n" for name in self.volumes))
        if args[:3] == ["podman", "volume", "rm"]:
            if args[3] in self.busy:
                return done(status=2, stderr="volume is being used\n")
            self.volumes.remove(args[3])
            return done(args[3] + "\n")
        raise AssertionError("Unexpected host command: " + str(args))

    def uninstall(self, component, version, delete_data):
        """What every release's deploy.sh uninstall leaves behind."""
        state = self.lib / "cedar/state"
        if delete_data:
            for name in self.declared.get(component, []):
                self.volumes.remove(name)
            shutil.rmtree(str(state / component))
        record = state / "uninstalled" / component
        record.parent.mkdir(exist_ok=True)
        record.write_text(f"{version[0]}\n{version[1]}\n")
        del self.installed[component]
        self.pending = None
        for relative in (
            f"installed/{component}",
            f"environment/{component}.json",
            "pending-operation.json",
        ):
            with contextlib.suppress(FileNotFoundError):
                (state / relative).unlink()

    def add(self, component, version, descriptor=None, build=1):
        name = f"cedar-{component}-{version}-{build}"
        release = self.lib / "cedar/releases" / name
        release.mkdir(parents=True)
        (release / "bundle.yaml").write_text(
            yaml.safe_dump(descriptor or DESCRIPTORS[component])
        )
        (release / "images").mkdir()
        (release / "images/images.tar").write_bytes(b"x" * IMAGES.get(component, 10))
        self.releases[name] = (component, version, build)
        rpm_version = version.replace("-", "~")
        self.rpm_lines.append(
            f"{name} {rpm_version} {build} /var/lib/cedar/releases/{name}\n"
        )

    def command(self, arguments, **kwargs):
        args = list(map(str, arguments))

        def done(stdout="", status=0, stderr=""):
            return subprocess.CompletedProcess(args, status, stdout, stderr)

        if args[:2] == ["rpm", "-qa"]:
            return done("".join(self.rpm_lines))
        if args[:2] == ["ip", "-4"]:
            return done("192.0.2.1 via 10.0.0.1 dev eth0 src 10.0.0.5 uid 1000\n")
        if args[0] in ("systemctl", "podman"):
            return self.service_command(args, kwargs["env"], done)
        if args[0] != "bash" or not args[1].endswith("/deploy.sh"):
            raise AssertionError("Unexpected host command: " + str(args))
        component, *delivery = self.releases[Path(args[1]).parent.name]
        delivery = tuple(delivery)
        command = args[2:]
        self.calls.append((component, command))
        self.used.append(Path(args[1]).parent.name)
        assert "CONTAINER_HOST" not in os.environ, "deploy.sh asks another Podman"
        if command == ["status", "--json"]:
            return done(
                json.dumps(
                    {
                        "product": "cedar",
                        "components": [
                            {
                                "name": name,
                                "version": completed[0],
                                "build": completed[1],
                                "complete": True,
                            }
                            for name, completed in self.installed.items()
                            if not self.pending or self.pending["component"] != name
                        ],
                        "pending": self.pending,
                    }
                )
            )
        if command[0] == "check-environment":
            if component in self.check_fail:
                return done(status=1)
            if command[-1] == "--json":
                applied = (
                    self.installed.get(component) == delivery
                    and component not in self.changed
                )
                return done(json.dumps({"applied": applied, "component": component}))
            return done()
        if command[0] == "init-config":
            config = self.lib / "cedar/state" / command[1] / "config.yaml"
            config.parent.mkdir(parents=True, exist_ok=True)
            settings = dict(
                command[index + 1].split("=", 1)
                for index, item in enumerate(command)
                if item == "--set"
            )
            config.write_text(yaml.safe_dump(settings))
        if command[:1] == ["uninstall"]:
            if component in self.fail:
                return done(status=1)
            self.uninstall(component, delivery, "--delete-data" in command)
        if command[:1] == ["install"]:
            if component in self.fail:
                self.pending = {"operation": "install", "component": component}
                return done(status=1)
            self.installed[component] = delivery
            self.changed.discard(component)
            # deploy.sh install records the environment's effect, then the marker.
            state = self.lib / "cedar/state"
            environment = command[-1] if "--environment" in command else None
            for path, text in (
                (
                    state / "environment" / (component + ".json"),
                    json.dumps(
                        {
                            "environment": environment,
                            "overrides": self.overrides.get(component, {}),
                            "api_secret": None,
                        }
                    ),
                ),
                (
                    state / "installed" / component,
                    "{}\n{}\n".format(*delivery),
                ),
            ):
                path.parent.mkdir(exist_ok=True)
                path.write_text(text)
            # deploy.sh install removes the uninstall record.
            record = self.lib / "cedar/state/uninstalled" / component
            if record.is_file():
                record.unlink()
            if self.pending and self.pending["component"] == component:
                self.pending = None
        return done()

    def commands(self, component=None):
        return [
            " ".join(command)
            for name, command in self.calls
            if component is None or name == component
        ]


class RuntimeTests(unittest.TestCase):
    def setUp(self):
        self.stack = contextlib.ExitStack()
        self.addCleanup(self.stack.close)
        self.root = Path(self.stack.enter_context(tempfile.TemporaryDirectory()))
        lib = self.root / "var-lib"
        (lib / "cedar/state").mkdir(parents=True)
        (lib / "cedar/incoming").mkdir()
        etc = self.root / "etc"
        (etc / "cedar").mkdir(parents=True)
        (etc / "cedar/host.conf").write_text(
            "# Written by cedar-admin\nHTTPS_PORT=9443\n"
        )
        # As cedar-admin leaves them, whatever the test's umask.
        (etc / "cedar").chmod(0o755)
        (etc / "cedar/host.conf").chmod(0o644)
        tools = self.root / "tools"
        tools.mkdir()
        (tools / "bundle.yaml").write_text("product: cedar\n")
        self.releases = FakeReleases(lib)
        for component in ("web", "api", "worker"):
            self.releases.add(component, "1.0.0")
        self.stack.enter_context(
            mock.patch.multiple(
                host,
                LIB=lib,
                ETC=etc,
                VAR_TMP=self.root,
                TOOLS=tools,
                ROOT_UID=self.root.stat().st_uid,
            )
        )
        self.stack.enter_context(
            mock.patch.object(subprocess, "run", side_effect=self.releases.command)
        )
        self.stack.enter_context(mock.patch.object(os, "geteuid", return_value=1000))
        self.stack.enter_context(mock.patch.dict(os.environ))
        os.environ.pop("TMPDIR", None)  # the one the tests themselves run with
        self.stack.enter_context(
            mock.patch.object(pwd, "getpwuid", return_value=ACCOUNT)
        )
        self.stack.enter_context(
            mock.patch.object(output, "SYSLOG", str(self.root / "no-journal"))
        )
        self.addCleanup(output.configure)
        self.stack.enter_context(
            mock.patch.object(runtime.socket, "getfqdn", return_value="shop.example")
        )
        self.lib = lib
        self.stdout = self.stack.enter_context(
            contextlib.redirect_stdout(io.StringIO())
        )
        self.stderr = self.stack.enter_context(
            contextlib.redirect_stderr(io.StringIO())
        )

    def run_command(self, *arguments):
        for stream in (self.stdout, self.stderr):
            stream.seek(0)
            stream.truncate()
        self.releases.calls.clear()
        return runtime.main(list(arguments))

    def first_run(self):
        code = self.run_command(
            "--public-origin", "https://shop.example:9443", "--ip-address", "10.0.0.5"
        )
        self.assertEqual(code, 0, self.stderr.getvalue())

    def deliver(self, component, relative, text):
        path = self.lib / "cedar/incoming" / component / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)
        return path

    def test_ctrl_c_names_the_next_action_without_a_traceback(self):
        with mock.patch.object(
            runtime, "install", side_effect=KeyboardInterrupt
        ), mock.patch.object(runtime.output, "audit") as audit:
            self.assertEqual(self.run_command(), 130)
        self.assertEqual(
            self.stderr.getvalue(),
            "ERROR: Interrupted; run the same command again to continue\n",
        )
        self.assertEqual(audit.call_args_list[-1], mock.call("cedar: interrupted"))

    def disk(self, free):
        """Every file system has this many bytes free, or raises this error."""
        answer = free if isinstance(free, OSError) else mock.Mock(free=free)
        usage = mock.Mock(side_effect=itertools.repeat(answer))
        return mock.patch.object(host.shutil, "disk_usage", usage)

    SMALL = "WARNING: the disk with "

    def test_a_small_disk_is_named_until_the_images_are_loaded(self):
        """150 bytes of images, and the largest archive's 100 while it is unpacked."""
        with self.disk(249):
            self.releases.fail = {"web"}
            self.assertEqual(self.run_command("--ip-address", "10.0.0.5",
                "--public-origin", "https://shop.example:9443"), 1)  # fmt: skip
            self.assertEqual(self.stderr.getvalue().count(self.SMALL), 1)
            # Nothing was loaded, so a repeat says it again.
            self.releases.fail = set()
            self.first_run()
            self.assertEqual(self.stderr.getvalue().count(self.SMALL), 1)
        with self.disk(0):
            for arguments in ((), ("api",)):
                self.assertEqual(self.run_command(*arguments), 0)
                self.assertNotIn("WARNING", self.stderr.getvalue())

    def test_only_the_images_still_to_be_loaded_are_counted(self):
        with self.disk(250):
            self.first_run()
            self.assertNotIn("WARNING", self.stderr.getvalue())
        self.releases.add("api", "1.1.0")
        for free, warnings in ((59, 1), (60, 0)):
            del self.releases.installed["api"]
            with self.subTest(free=free), self.disk(free):
                self.assertEqual(self.run_command(), 0, self.stderr.getvalue())
                self.assertEqual(self.stderr.getvalue().count(self.SMALL), warnings)

    def test_a_failed_estimate_does_not_stop_the_installation(self):
        with self.disk(OSError("no answer")):
            self.first_run()
        self.assertIn("could not be estimated (no answer)", self.stderr.getvalue())

    def test_a_resumed_component_with_an_uninstall_record_is_counted(self):
        """Its record goes away late in the install, so an interruption leaves it."""
        self.first_run()
        del self.releases.installed["worker"]
        record = self.lib / "cedar/state/uninstalled/worker"
        record.parent.mkdir(exist_ok=True)
        for free, warnings in ((39, 1), (40, 0)):
            record.write_text("1.0.0\n1\n")
            self.releases.installed.pop("worker", None)
            self.releases.pending = {"operation": "install", "component": "worker"}
            with self.subTest(free=free), self.disk(free):
                self.assertEqual(self.run_command(), 0, self.stderr.getvalue())
                self.assertIn("install", self.releases.commands("worker"))
                self.assertEqual(self.stderr.getvalue().count(self.SMALL), warnings)

    def test_an_absolute_tmpdir_is_where_podman_unpacks(self):
        for value, expected in (
            (str(self.root / "own"), self.root / "own"),
            ("own", host.VAR_TMP),
            ("", host.VAR_TMP),
        ):
            with self.subTest(value), mock.patch.dict(
                os.environ, TMPDIR=value
            ), mock.patch.object(host, "small_disks", return_value=[]) as disks:
                runtime.warn_space(
                    "cedar", [self.lib / "cedar/releases/cedar-web-1.0.0-1"]
                )
                self.assertEqual(
                    disks.call_args[0][0],
                    ((self.lib / "cedar/storage", 100), (expected, 100)),
                )

    def test_a_refusal_before_the_installation_gives_no_disk_warning(self):
        (self.root / "etc/cedar/host.conf").unlink()
        with self.disk(0):
            self.assertEqual(self.run_command(), 1)
        self.assertNotIn(self.SMALL, self.stderr.getvalue())

    def test_first_run_installs_every_component_in_dependency_order(self):
        self.deliver("web", "credentials/web/web.key", "private-key-text\n")
        self.first_run()
        self.assertEqual(
            self.releases.commands(),
            [
                # The status needs no bootstrap: refusals come before init-layout.
                "status --json",
                "init-layout",
                WEB_INIT,
                "install",
                "init-config api",
                "install",
                "init-config worker",
                "install",
                "status",
            ],
        )
        self.assertEqual([name for name, _ in self.releases.calls[2:4]], ["web", "web"])
        key = self.lib / "cedar/state/web/credentials/web/web.key"
        self.assertEqual(key.read_text(), "private-key-text\n")
        self.assertEqual(stat.S_IMODE(key.stat().st_mode), 0o600)
        self.assertEqual(stat.S_IMODE(key.parent.stat().st_mode), 0o700)
        self.assertEqual(list((self.lib / "cedar/incoming").iterdir()), [])
        self.assertIn(
            "[OK] web: 1 delivered credential file(s)", self.stdout.getvalue()
        )
        self.assertNotIn(
            "private-key-text", self.stdout.getvalue() + self.stderr.getvalue()
        )
        self.assertTrue(self.stdout.getvalue().endswith("PASS: cedar completed\n"))

    def test_an_unchanged_repeat_installs_nothing_and_asks_nothing(self):
        self.first_run()
        with mock.patch.object(runtime.sys, "stdin", mock.Mock(isatty=lambda: False)):
            self.assertEqual(self.run_command(), 0, self.stderr.getvalue())
        self.assertEqual(
            self.releases.commands(), ["status --json", "init-layout", "status"]
        )
        for name in ("web", "api", "worker"):
            self.assertIn(
                f"[OK] {name} 1.0.0 build 1 is installed", self.stdout.getvalue()
            )

    def test_the_first_run_asks_with_suggestions(self):
        terminal = mock.Mock(isatty=mock.Mock(return_value=True))
        with mock.patch.object(host.sys, "stdin", terminal), mock.patch(
            "builtins.input", side_effect=["", ""]
        ) as asked:
            self.assertEqual(self.run_command(), 0, self.stderr.getvalue())
        self.assertEqual(
            [call[0][0] for call in asked.call_args_list],
            [
                "Public address (https://<host name>:<port>) [https://shop.example:9443]: ",
                "IP address the server listens on [10.0.0.5]: ",
            ],
        )
        self.assertIn(
            WEB_INIT,
            self.releases.commands(),
        )

    def test_without_a_terminal_the_missing_answer_is_named(self):
        with mock.patch.object(host.sys, "stdin", mock.Mock(isatty=lambda: False)):
            self.assertEqual(self.run_command("--ip-address", "10.0.0.5"), 1)
        self.assertIn("ERROR: Give --public-origin", self.stderr.getvalue())
        self.assertFalse((self.lib / "cedar/state/web/config.yaml").exists())
        self.assertNotIn("install", self.releases.commands())

    def test_a_linked_host_conf_stops_before_the_first_change(self):
        """Read before init-layout, a resumed install and any new config."""
        conf = self.root / "etc/cedar/host.conf"
        other = self.root / "other"
        other.write_text("HTTPS_PORT=9443\n")
        message = (
            f"ERROR: {conf} must be a regular file owned by root that only root can write; "
            "the administrator must inspect "
            "and correct it, then run sudo cedar-admin <delivery directory>"
        )

        def linked():
            conf.unlink()
            conf.symlink_to(other)

        def restored():
            conf.unlink()
            conf.write_text("HTTPS_PORT=9443\n")
            conf.chmod(0o644)

        # A first installation.
        linked()
        self.assertEqual(self.first_run_code(), 1)
        self.assertIn(message, self.stderr.getvalue())
        self.assertEqual(self.releases.commands(), ["status --json"])
        # An unfinished install, which a run would otherwise finish first.
        restored()
        self.releases.fail.add("api")
        self.assertEqual(self.first_run_code(), 1)
        self.releases.fail.clear()
        linked()
        self.assertEqual(self.run_command(), 1)
        self.assertIn(message, self.stderr.getvalue())
        self.assertEqual(self.releases.commands(), ["status --json"])
        self.assertEqual(other.read_text(), "HTTPS_PORT=9443\n")
        restored()
        self.assertEqual(self.run_command(), 0, self.stderr.getvalue())

    def test_a_missing_host_conf_stops_before_the_first_change(self):
        """Also when no new gateway config needs the port."""
        conf = self.root / "etc/cedar/host.conf"
        message = (
            f"ERROR: {conf} is missing. The administrator must run sudo cedar-admin "
            "<delivery directory> with the original HTTPS port. Then retry this "
            "command as the runtime user"
        )

        def restored():
            conf.write_text("HTTPS_PORT=9443\n")
            conf.chmod(0o644)

        def refused(*arguments):
            conf.unlink()
            self.assertEqual(self.run_command(*arguments), 1)
            self.assertIn(message, self.stderr.getvalue())
            # Only the read-only checks ran.
            self.assertEqual(
                {command.split()[0] for command in self.releases.commands()},
                {"status"}
                | ({"check-environment"} if "--environment" in arguments else set()),
            )
            restored()

        # A first installation.
        refused(
            "--public-origin", "https://shop.example:9443", "--ip-address", "10.0.0.5"
        )
        # An unfinished install, which a run would otherwise finish first.
        self.releases.fail.add("api")
        self.assertEqual(self.first_run_code(), 1)
        self.releases.fail.clear()
        refused()
        self.assertEqual(self.run_command(), 0, self.stderr.getvalue())
        # A named component and an environment, with every config in place.
        refused("worker")
        (self.lib / "cedar/state/prod1.yaml").write_text("components: [web, api]\n")
        refused("--environment", "prod1")
        self.assertEqual(
            self.run_command("--environment", "prod1"), 0, self.stderr.getvalue()
        )

    def test_a_host_conf_port_out_of_range_stops_before_the_first_change(self):
        conf = self.root / "etc/cedar/host.conf"
        conf.write_text("HTTPS_PORT=99999\n")
        self.assertEqual(self.first_run_code(), 1)
        self.assertIn(
            f"ERROR: {conf} must have an HTTPS_PORT from 1024 to 65535; the "
            "administrator must inspect and correct it, then run sudo cedar-admin "
            "<delivery directory>",
            self.stderr.getvalue(),
        )
        self.assertEqual(self.releases.commands(), ["status --json"])

    def first_run_code(self):
        return self.run_command(
            "--public-origin", "https://shop.example:9443", "--ip-address", "10.0.0.5"
        )

    def test_a_failed_install_stops_and_the_next_run_resumes_it_first(self):
        self.releases.fail.add("api")
        self.assertEqual(
            self.run_command(
                "--public-origin",
                "https://shop.example:9443",
                "--ip-address",
                "10.0.0.5",
            ),
            1,
        )
        self.assertIn(
            "deploy.sh install stopped; fix what it names", self.stderr.getvalue()
        )
        self.assertEqual(self.releases.commands("worker"), [])
        self.releases.fail.clear()
        self.assertEqual(self.run_command(), 0, self.stderr.getvalue())
        installs = [
            name for name, command in self.releases.calls if command == ["install"]
        ]
        self.assertEqual(installs, ["api", "worker"])
        # api has its config from the first run; it is not initialised again.
        self.assertNotIn("init-config api", self.releases.commands())

    def test_an_upgrade_installs_only_the_newer_release_without_new_config(self):
        self.first_run()
        self.releases.add("api", "1.1.0")
        self.assertEqual(self.run_command(), 0, self.stderr.getvalue())
        self.assertEqual(self.releases.commands("api"), ["install"])
        installs = [
            name for name, command in self.releases.calls if command == ["install"]
        ]
        self.assertEqual(installs, ["api"])
        self.assertEqual(self.releases.installed["api"], ("1.1.0", 1))

    def test_a_new_build_of_the_same_version_is_an_upgrade(self):
        """Identity build 41, then build 42 of 1.2.1-rc.2."""
        self.releases.add("api", "1.2.1-rc.2", build=41)
        self.first_run()
        self.assertEqual(self.releases.installed["api"], ("1.2.1-rc.2", 41))
        self.releases.add("api", "1.2.1-rc.2", build=42)
        self.assertEqual(self.run_command(), 0, self.stderr.getvalue())
        self.assertEqual(self.releases.commands("api"), ["install"])
        self.assertEqual(self.releases.installed["api"], ("1.2.1-rc.2", 42))
        self.assertIn("api 1.2.1-rc.2 build 42 installed", self.stdout.getvalue())
        # Complete now: a repeat installs nothing.
        self.assertEqual(self.run_command(), 0, self.stderr.getvalue())
        self.assertNotIn("install", self.releases.commands("api"))

    def test_an_uninstalled_component_stays_out_until_it_is_named(self):
        """Its release stays installed, but the runtime user removed it."""
        self.first_run()
        del self.releases.installed["worker"]
        # The record deploy.sh uninstall writes; the status report comes from
        # web's release and does not name it.
        record = self.root / "var-lib/cedar/state/uninstalled/worker"
        record.parent.mkdir(parents=True)
        record.write_text("1.0.0\n1\n")
        self.releases.calls.clear()
        self.assertEqual(self.run_command(), 0, self.stderr.getvalue())
        self.assertNotIn("install", self.releases.commands("worker"))
        self.assertIn(
            "[OK] worker was uninstalled; run cedar worker to install it again",
            self.stdout.getvalue(),
        )
        # A later run still leaves it out; naming it installs it again.
        self.assertEqual(self.run_command(), 0, self.stderr.getvalue())
        self.assertNotIn("worker", self.releases.installed)
        self.assertEqual(self.run_command("worker"), 0, self.stderr.getvalue())
        self.assertEqual(self.releases.installed["worker"], ("1.0.0", 1))
        self.assertFalse(record.exists())

    def test_an_unfinished_uninstall_is_never_installed_again(self):
        self.first_run()
        self.releases.pending = {
            "operation": "uninstall",
            "component": "worker",
            "owners": [],
        }
        self.releases.calls.clear()
        self.assertEqual(self.run_command(), 1)
        self.assertRegex(
            self.stderr.getvalue(),
            "The uninstall of worker is unfinished; run cedar --uninstall worker "
            "again .with --delete-data if you gave it.",
        )
        self.assertNotIn(("worker", ["install"]), self.releases.calls)

    def test_a_named_component_still_finishes_a_pending_uninstall_first(self):
        self.first_run()
        self.releases.pending = {
            "operation": "uninstall",
            "component": "worker",
            "owners": [],
        }
        self.assertEqual(self.run_command("worker"), 1)
        self.assertIn("The uninstall of worker is unfinished", self.stderr.getvalue())

    def interrupted_uninstall(self, delete_data=False):
        self.first_run()
        (self.lib / "cedar/state/pending-operation.json").write_text(
            json.dumps({"delete_data": delete_data})
        )
        self.releases.pending = {
            "operation": "uninstall",
            "component": "worker",
            "owners": [],
        }
        self.releases.host_calls.clear()

    def test_uninstall_uses_only_the_components_own_newest_release(self):
        self.first_run()
        self.releases.add("worker", "1.1.0")
        self.releases.volumes = ["worker-old", "worker-data", "api-data"]
        self.deliver("worker", "credentials/key", "secret-text\n")
        with mock.patch.object(runtime.output, "audit") as audit:
            self.assertEqual(self.run_command("--uninstall", "worker"), 0)
        self.assertEqual(
            self.releases.calls,
            [("worker", ["status", "--json"]), ("worker", ["uninstall"])],
        )
        self.assertEqual(set(self.releases.used[-2:]), {"cedar-worker-1.1.0-1"})
        # Data is kept, also a volume the installed release does not declare.
        self.assertEqual(self.releases.host_calls, [])
        self.assertTrue((self.lib / "cedar/state/worker/config.yaml").is_file())
        self.assertEqual(
            audit.call_args_list[-1], mock.call("cedar --uninstall worker: completed")
        )
        self.assertIn("incoming/worker holds delivered files", self.stderr.getvalue())
        self.assertNotIn("secret-text", self.stderr.getvalue())
        # Repeating it is harmless, and an ordinary run leaves it out.
        self.assertEqual(self.run_command("--uninstall", "worker"), 0)
        self.assertEqual(self.releases.commands(), ["status --json"])
        self.assertIn("[OK] worker was already uninstalled", self.stdout.getvalue())
        self.assertEqual(self.run_command(), 0, self.stderr.getvalue())
        self.assertNotIn("worker", self.releases.installed)

    def test_the_last_component_is_uninstalled_and_the_repeat_is_harmless(self):
        self.releases.rpm_lines = [
            line for line in self.releases.rpm_lines if "cedar-web-" in line
        ]
        self.first_run()
        self.assertEqual(self.run_command("--uninstall", "web"), 0)
        self.assertEqual(self.releases.installed, {})
        self.assertEqual(self.run_command("--uninstall", "web"), 0)

    def test_delete_data_also_deletes_volumes_of_earlier_releases(self):
        self.first_run()
        kept = ["api-data", "workers"]
        self.releases.volumes = ["worker-data", "worker-old"] + kept
        self.releases.declared["worker"] = ["worker-data"]
        code = self.run_command("--uninstall", "worker", "--delete-data")
        self.assertEqual(code, 0, self.stderr.getvalue())
        self.assertEqual(self.releases.commands()[1:], ["uninstall --delete-data"])
        self.assertEqual(self.releases.volumes, kept)
        self.assertIn("[OK] deleted volume worker-old", self.stdout.getvalue())
        self.assertNotIn("deleted volume worker-data", self.stdout.getvalue())

    def test_a_failed_volume_deletion_is_finished_by_the_same_command(self):
        self.first_run()
        self.releases.volumes = ["worker-a", "worker-b"]
        self.releases.busy.add("worker-b")
        command = ("--uninstall", "worker", "--delete-data")
        self.assertEqual(self.run_command(*command), 1)
        self.assertIn(
            "volume is being used. worker is uninstalled, but these volumes remain: "
            "worker-b. Run the same command again",
            self.stderr.getvalue(),
        )
        self.assertNotIn("PASS", self.stdout.getvalue())
        # A failed query is no absence.
        self.releases.query_fails = "podman"
        self.assertEqual(self.run_command(*command), 1)
        self.releases.query_fails = None
        self.releases.busy.clear()
        self.assertEqual(self.run_command(*command), 0, self.stderr.getvalue())
        self.assertEqual(self.releases.commands(), ["status --json"])
        self.assertEqual(self.releases.volumes, [])

    def test_a_begun_deletion_blocks_everything_until_it_is_finished(self):
        self.first_run()
        self.releases.volumes = ["worker-a"]
        self.releases.busy.add("worker-a")
        command = ("--uninstall", "worker", "--delete-data")
        self.assertEqual(self.run_command(*command), 1)
        for other in (
            (),
            ("worker",),
            ("--uninstall", "worker"),
            ("--uninstall", "api"),
        ):
            with self.subTest(other=other):
                self.assertEqual(self.run_command(*other), 1)
                self.assertIn(
                    "Deleting the data of worker is unfinished. Nothing was changed. Run "
                    "cedar --uninstall worker --delete-data to finish it",
                    self.stderr.getvalue(),
                )
                self.assertEqual(self.releases.commands(), ["status --json"])
        self.releases.busy.clear()
        self.assertEqual(self.run_command(*command), 0, self.stderr.getvalue())
        self.assertFalse((self.lib / "cedar/state" / runtime.DELETION).exists())
        # Finished: a repeat is harmless and the component can come back.
        self.assertEqual(self.run_command(*command), 0, self.stderr.getvalue())
        self.assertEqual(self.run_command("worker"), 0, self.stderr.getvalue())

    def test_a_component_that_was_never_installed_leaves_no_deletion_behind(self):
        self.first_run()
        del self.releases.installed["worker"]
        for option in ([], ["--delete-data"]):
            self.assertEqual(self.run_command("--uninstall", "worker", *option), 1)
            self.assertIn("worker is not installed", self.stderr.getvalue())
            self.assertEqual(self.releases.commands(), ["status --json"])
        self.assertEqual(self.run_command(), 0, self.stderr.getvalue())

    def test_the_deletion_record_is_never_written_through_a_link(self):
        self.first_run()
        config = self.lib / "cedar/state/api/config.yaml"
        before = config.read_text()
        for name in (runtime.DELETION, "." + runtime.DELETION):
            (self.lib / "cedar/state" / name).symlink_to(config)
        runtime.write_record(self.lib / "cedar/state" / runtime.DELETION, "worker\n")
        self.assertEqual(config.read_text(), before)
        self.assertFalse((self.lib / "cedar/state" / runtime.DELETION).is_symlink())

    def test_a_failed_record_leaves_no_temporary_file(self):
        """Both callers: before the new record is in place, and just after it."""
        self.first_run()
        state = self.lib / "cedar/state"
        code = (
            "import errno, os, stat, sys; from pathlib import Path\n"
            "sys.path[:0] = sys.argv[1:3]\n"
            "import host, runtime\n"
            "host.LIB, fail, caller = Path(sys.argv[3]), sys.argv[4], sys.argv[5]\n"
            "original = os.fsync\n"
            "def fsync(descriptor):\n"
            "    directory = stat.S_ISDIR(os.fstat(descriptor).st_mode)\n"
            "    if fail == ('directory' if directory else 'file'):\n"
            "        raise OSError(errno.ENOSPC, 'No space left on device')\n"
            "    original(descriptor)\n"
            "os.fsync = fsync\n"
            "try:\n"
            "    if caller == 'uninstall':\n"
            "        path = host.LIB / 'cedar/state' / runtime.DELETION\n"
            "        runtime.write_record(path, 'worker\\n')\n"
            "    else:\n"
            "        package = host.Package('n', '1.5.0', 1, 'worker', None)\n"
            "        runtime.accept_older('cedar', package)\n"
            "except OSError:\n"
            "    sys.exit(9)\n"
        )
        (state / "uninstalled").mkdir(exist_ok=True)
        for caller, record, new in (
            ("uninstall", state / runtime.DELETION, "worker\n"),
            ("accept_older", state / "uninstalled/worker", "1.5.0\n1\n"),
        ):
            for fail in ("file", "directory", "none"):
                with self.subTest(caller=caller, fail=fail):
                    record.write_text("earlier\n")
                    unrelated = record.parent / ".record-of-another-writer"
                    unrelated.write_text("kept")
                    before = sorted(record.parent.iterdir())
                    status = subprocess.Popen(
                        [sys.executable, "-B", "-c", code]
                        + [str(ROOT), str(ROOT / "tools"), str(self.lib)]
                        + [fail, caller],
                        stdout=subprocess.DEVNULL,
                    ).wait()
                    self.assertEqual(status, 0 if fail == "none" else 9)
                    # A directory that cannot be synced already has the new name;
                    # it is never rolled back.
                    self.assertEqual(
                        record.read_text(), "earlier\n" if fail == "file" else new
                    )
                    self.assertEqual(sorted(record.parent.iterdir()), before)
                    unrelated.unlink()
            record.unlink()

    def test_a_refused_deletion_does_not_make_a_later_uninstall_delete(self):
        self.first_run()
        self.releases.volumes = ["worker-data"]
        self.releases.fail.add("worker")
        command = ("--uninstall", "worker", "--delete-data")
        self.assertEqual(self.run_command(*command), 1)
        self.releases.fail.clear()
        self.assertEqual(self.run_command("--uninstall", "worker"), 0)
        self.assertEqual(self.run_command(*command), 1)
        self.assertIn("its data kept", self.stderr.getvalue())
        self.assertEqual(self.releases.volumes, ["worker-data"])

    def test_nothing_to_uninstall_does_not_deny_the_dropped_choice(self):
        marker = self.lib / "cedar/state" / runtime.DELETION
        marker.write_text("web\n")
        self.assertEqual(self.run_command("--uninstall", "worker"), 1)
        self.assertFalse(marker.exists())
        self.assertIn("nothing to uninstall", self.stderr.getvalue())
        self.assertNotIn("nothing was changed", self.stderr.getvalue().lower())

    def test_another_data_choice_is_refused_before_the_service_is_stopped(self):
        for begun in (False, True):
            with self.subTest(begun=begun):
                self.interrupted_uninstall(delete_data=begun)
                self.releases.running.add("worker")
                option = [] if begun else ["--delete-data"]
                self.assertEqual(self.run_command("--uninstall", "worker", *option), 1)
                self.assertIn("finish it with the same command", self.stderr.getvalue())
                self.assertEqual(self.releases.host_calls, [])
                self.assertIn("worker", self.releases.running)
                self.releases.pending = None

    def test_components_with_overlapping_names_never_share_a_host(self):
        """A kept volume of one could be deleted with the other's data."""
        self.first_run()
        records = self.lib / "cedar/state/uninstalled"
        records.mkdir()
        self.releases.volumes = ["worker-extra-db"]
        for other in ("worker-extra", "work"):
            if other == "work":
                self.releases.add("work-er", "1.0.0", DESCRIPTORS["worker"])
            record = records / other
            record.write_text("1.0.0\n1\n")
            commands = (
                [("--uninstall", "worker", "--delete-data")]
                if other == "worker-extra"
                else [("work-er",)]
            )
            for command in commands:
                with self.subTest(other=other, command=command):
                    self.assertEqual(self.run_command(*command), 1)
                    self.assertIn("cannot be told apart", self.stderr.getvalue())
            self.assertEqual(self.releases.volumes, ["worker-extra-db"])
            self.assertFalse(
                {"install", "uninstall --delete-data"} & set(self.releases.commands())
            )
            if other == "worker-extra":
                record.unlink()
        # Stopped before anything is done; one already begun can be finished.
        self.assertEqual(self.run_command(), 1)
        self.assertEqual(self.releases.commands(), ["status --json"])
        self.releases.pending = {"operation": "install", "component": "work-er"}
        self.assertEqual(self.run_command(), 0, self.stderr.getvalue())
        self.assertIn("work-er", self.releases.installed)
        self.assertEqual(self.run_command("work-er"), 0, self.stderr.getvalue())

    def test_the_logins_podman_settings_never_choose_the_storage(self):
        self.first_run()
        self.releases.volumes = ["worker-data"]
        with mock.patch.dict(
            os.environ,
            {
                "CONTAINER_HOST": "ssh://other",
                "CONTAINERS_STORAGE_CONF": "/other",
                # An environment file may use any other exported name.
                "STORAGE_ACCOUNT": "shop",
            },
        ):
            code = self.run_command("--uninstall", "worker", "--delete-data")
            self.assertEqual(os.environ["STORAGE_ACCOUNT"], "shop")
        self.assertEqual(code, 0, self.stderr.getvalue())
        self.assertEqual(self.releases.volumes, [])

    def test_kept_data_without_its_directory_is_still_kept(self):
        self.first_run()
        self.releases.volumes = ["worker-data"]
        self.assertEqual(self.run_command("--uninstall", "worker"), 0)
        shutil.move(str(self.lib / "cedar/state/worker"), str(self.root / "backup"))
        self.assertEqual(self.run_command("--uninstall", "worker", "--delete-data"), 1)
        self.assertIn("its data kept (worker-data)", self.stderr.getvalue())
        self.assertEqual(self.releases.volumes, ["worker-data"])

    def test_a_kept_data_uninstall_never_becomes_a_deletion(self):
        self.first_run()
        self.releases.volumes = ["worker-data"]
        self.assertEqual(self.run_command("--uninstall", "worker"), 0)
        self.assertEqual(self.run_command("--uninstall", "worker", "--delete-data"), 1)
        self.assertIn("already uninstalled and its data kept", self.stderr.getvalue())
        self.assertEqual(self.releases.volumes, ["worker-data"])
        self.assertTrue((self.lib / "cedar/state/worker/config.yaml").is_file())

    def test_an_uninstalled_component_never_comes_back_older(self):
        """Its packages are gone, so only the uninstall record knows the version."""
        self.first_run()
        record = self.lib / "cedar/state/uninstalled/worker"
        record.parent.mkdir()
        lines = [line for line in self.releases.rpm_lines if "-worker-" not in line]
        for version, build, accepted in (
            ("1.9.0", 9, False),
            ("2.0.0-rc.1", 9, False),
            ("2.0.0", 2, False),
            ("2.0.0", 3, True),
            ("2.0.0", 4, True),
            ("2.0.1", 1, True),
        ):
            with self.subTest(version=version, build=build):
                self.releases.installed.pop("worker", None)
                record.write_text("2.0.0\n3\n")
                self.releases.rpm_lines = list(lines)
                self.releases.add("worker", version, build=build)
                code = self.run_command("worker")
                if accepted:
                    self.assertEqual(code, 0, self.stderr.getvalue())
                    continue
                self.assertEqual(code, 1)
                self.assertIn(
                    "The administrator delivers worker 2.0.0 build 3 or newer",
                    self.stderr.getvalue(),
                )
                self.assertIn("its data is still here", self.stderr.getvalue())
                self.assertEqual(self.releases.commands(), ["status --json"])
                self.assertEqual(record.read_text(), "2.0.0\n3\n")
        # Kept data of an unknown version is no permission; without data it is.
        self.releases.installed.pop("worker", None)
        record.write_text("\n")
        self.assertEqual(self.run_command("worker"), 1)
        self.assertIn("uninstalled here is unknown", self.stderr.getvalue())
        shutil.rmtree(str(self.lib / "cedar/state/worker"))
        self.assertEqual(self.run_command("worker"), 0, self.stderr.getvalue())
        # A record that cannot be read as a version is no permission.
        self.releases.installed.pop("worker", None)
        record.write_text("2.0.0\n")
        self.assertEqual(self.run_command("worker"), 1)
        self.assertIn("Invalid uninstall record", self.stderr.getvalue())

    def test_both_readers_of_the_uninstall_record_accept_the_same_bytes(self):
        """The release and the tools must agree on which delivery was removed."""
        state = self.lib / "cedar/state"
        record = state / "uninstalled/worker"
        record.parent.mkdir(exist_ok=True)
        refused = "refused"
        for content, expected in (
            (b"\n", None),
            (b"1.2.3\n12\n", ("1.2.3", 12)),
            (b"1.2.3-rc.2\n1\n", ("1.2.3-rc.2", 1)),
            (b"1.2.3\n12", refused),
            (b"1.2.3\n1", refused),  # build 12, cut off
            (b"1.2.3\r\n12\r\n", refused),
            (b"\r\n", refused),
            (b"1.2.3\n12\n\n", refused),
            (b"1.2.3\n0\n", refused),
            (b"1.2.3\n012\n", refused),
            (b"1.2.3\n\n", refused),
            (b"1.2.3\n", refused),
            (b"1.2\n12\n", refused),
            (b"1.2.3\x0b12\n", refused),
            (b"\xff\n12\n", refused),
            (b"", refused),
        ):
            record.write_bytes(content)
            for reader, error in (
                (catalog.uninstalled_delivery, common.DeployError),
                (runtime.uninstalled_delivery, runtime.ToolError),
            ):
                with self.subTest(content=content, reader=reader.__module__):
                    if expected == refused:
                        with self.assertRaisesRegex(
                            error, f"Invalid uninstall record {record}; ask for help"
                        ):
                            reader(state, "worker")
                    else:
                        self.assertEqual(reader(state, "worker"), expected)
                    self.assertEqual(record.read_bytes(), content)

    def removed_worker(self, version="2.0.0", build=3, delete_data=True):
        """worker ran in this delivery; it is uninstalled and its packages erased."""
        releases = self.releases
        kept = [line for line in releases.rpm_lines if "-worker-" not in line]
        releases.add("worker", version, build=build)
        releases.declared["worker"] = ["worker-data"]
        releases.volumes = ["worker-data"]
        self.assertEqual(self.run_command("worker"), 0, self.stderr.getvalue())
        option = ["--delete-data"] if delete_data else []
        self.assertEqual(self.run_command("--uninstall", "worker", *option), 0)
        releases.rpm_lines = kept
        return self.lib / "cedar/state/uninstalled/worker"

    def test_an_older_delivery_comes_back_once_the_data_is_deleted(self):
        self.first_run()
        for version, build in (("1.0.1", 1), ("2.0.0", 2)):
            with self.subTest(version=version, build=build):
                record = self.removed_worker()
                kept = list(self.releases.rpm_lines)
                self.releases.add("worker", version, build=build)
                # An ordinary run still leaves the component out.
                self.assertEqual(self.run_command(), 0, self.stderr.getvalue())
                self.assertEqual(record.read_text(), "2.0.0\n3\n")
                self.assertEqual(self.run_command("worker"), 0, self.stderr.getvalue())
                self.assertIn(
                    "the data of the uninstalled version", self.stdout.getvalue()
                )
                self.assertEqual(self.releases.installed["worker"], (version, build))
                self.assertFalse(record.exists())
                self.releases.rpm_lines = kept
                shutil.rmtree(
                    str(self.lib / f"cedar/releases/cedar-worker-{version}-{build}")
                )
                shutil.rmtree(str(self.lib / "cedar/releases/cedar-worker-2.0.0-3"))
                self.releases.installed.pop("worker")

    def test_any_data_or_doubt_keeps_an_older_delivery_out(self):
        self.first_run()
        record = self.removed_worker()
        self.releases.add("worker", "1.5.0")
        state = self.lib / "cedar/state"

        def refused(message):
            self.assertEqual(self.run_command("worker"), 1)
            self.assertIn(message, self.stderr.getvalue())
            self.assertEqual(record.read_text(), "2.0.0\n3\n")
            self.assertEqual(self.releases.commands(), ["status --json"])

        # A volume an older release's own uninstall did not know.
        self.releases.volumes = ["worker-old"]
        refused("its data is still here (worker-old)")
        self.releases.volumes = ["workers-data"]  # another component's
        (state / "worker").mkdir()
        refused("its data is still here")
        (state / "worker").rmdir()
        self.releases.query_fails = "podman"
        refused("podman volume failed")
        self.releases.query_fails = None
        # Unfinished work is named, not the version.
        (state / runtime.DELETION).write_text("worker\n")
        refused("Deleting the data of worker is unfinished")
        (state / runtime.DELETION).unlink()
        self.releases.pending = {"operation": "uninstall", "component": "worker"}
        refused("The uninstall of worker is unfinished")
        self.releases.pending = None
        # A refusal after the version check changes nothing either.
        port = self.root / "etc/cedar/host.conf"
        port.rename(port.with_name("moved"))
        refused("host.conf is missing")
        port.with_name("moved").rename(port)
        self.assertEqual(self.run_command("worker"), 0, self.stderr.getvalue())

    def test_an_interrupted_older_installation_continues(self):
        """After init-config there is data again, now of the accepted version."""
        self.first_run()
        for text in ("2.0.0\n3\n", "\n"):  # also a record that names no delivery
            with self.subTest(record=text):
                record = self.removed_worker()
                record.write_text(text)
                kept = list(self.releases.rpm_lines)
                self.releases.add("worker", "1.5.0")
                # move_credentials stops here, right after init-config.
                partial = self.deliver("worker", "credentials/key.partial", "x")
                self.assertEqual(self.run_command("worker"), 1)
                self.assertTrue((self.lib / "cedar/state/worker/config.yaml").is_file())
                # deploy.sh reads the record as one of its own.
                self.assertEqual(
                    catalog.uninstalled_delivery(self.lib / "cedar/state", "worker"),
                    ("1.5.0", 1),
                )
                partial.unlink()
                # A still older one is refused: this version's data has begun.
                newer = self.releases.rpm_lines
                self.releases.rpm_lines = list(kept)
                self.releases.add("worker", "1.4.0")
                self.assertEqual(self.run_command("worker"), 1)
                self.assertIn(
                    "worker 1.4.0 build 1 is older than 1.5.0 build 1",
                    self.stderr.getvalue(),
                )
                self.releases.rpm_lines = newer
                self.assertEqual(self.run_command("worker"), 0, self.stderr.getvalue())
                self.assertFalse(record.exists())
                # The earlier deletion is no permission after a kept-data uninstall.
                self.assertEqual(self.run_command("--uninstall", "worker"), 0)
                self.releases.rpm_lines = list(kept)
                for name in ("1.4.0-1", "1.5.0-1", "2.0.0-3"):
                    shutil.rmtree(str(self.lib / f"cedar/releases/cedar-worker-{name}"))
                self.releases.add("worker", "1.4.0")
                self.assertEqual(self.run_command("worker"), 1)
                self.assertIn("is older than 1.5.0 build 1", self.stderr.getvalue())
                shutil.rmtree(str(self.lib / "cedar/releases/cedar-worker-1.4.0-1"))
                shutil.rmtree(str(self.lib / "cedar/state/worker"))
                self.releases.volumes = []
                self.releases.rpm_lines = kept

    def test_a_resumed_uninstall_stops_a_service_the_reboot_started(self):
        self.interrupted_uninstall()
        self.releases.running.add("worker")
        self.assertEqual(self.run_command("--uninstall", "worker"), 0)
        self.assertNotIn("worker", self.releases.running)
        self.assertEqual(self.releases.commands()[1:], ["uninstall"])

    def test_a_resumed_uninstall_continues_after_its_unit_is_gone(self):
        self.interrupted_uninstall()
        with mock.patch.object(
            runtime, "unit_properties", return_value=("not-found", "inactive")
        ):
            self.assertEqual(self.run_command("--uninstall", "worker"), 0)
        self.assertFalse(any("stop" in call for call in self.releases.host_calls))

    def test_a_resumed_uninstall_removes_nothing_while_in_doubt(self):
        for case in ("systemctl", "podman", "pod"):
            with self.subTest(case=case):
                self.interrupted_uninstall()
                self.releases.query_fails = case if case != "pod" else None
                if case == "pod":
                    self.releases.stuck.add("worker")
                self.assertEqual(self.run_command("--uninstall", "worker"), 1)
                self.assertEqual(self.releases.commands(), ["status --json"])
                self.assertIsNotNone(self.releases.pending)
                self.releases.query_fails = None
                self.releases.stuck.clear()
                self.releases.pending = None

    def test_uninstall_refusals_stop_no_service(self):
        self.first_run()
        self.assertEqual(self.run_command("--uninstall", "unknown"), 1)
        self.assertIn(
            "No cedar release of unknown is installed; installed: api, web, worker",
            self.stderr.getvalue(),
        )
        self.assertEqual(self.releases.commands(), [])
        # deploy.sh itself refuses, for example while another component needs it.
        self.releases.fail.add("web")
        self.assertEqual(self.run_command("--uninstall", "web", "--delete-data"), 1)
        self.assertIn("deploy.sh uninstall stopped", self.stderr.getvalue())
        for operation in ("install", "uninstall"):
            self.releases.pending = {"operation": operation, "component": "api"}
            self.assertEqual(self.run_command("--uninstall", "worker"), 1)
            self.assertIn(
                f"The {operation} of api is unfinished", self.stderr.getvalue()
            )
            self.assertEqual(self.releases.commands(), ["status --json"])
        self.assertEqual(self.releases.host_calls, [])

    def test_uninstall_options_are_checked_before_anything_runs(self):
        for arguments in (
            ["--uninstall"],
            ["--uninstall", "--delete-data"],
            ["--uninstall", "worker", "api"],
            ["--uninstall", "worker", "--uninstall", "api"],
            ["--uninstall", "worker", "--delete-data", "--delete-data"],
            ["--uninstall", "worker", "--environment", "prod1"],
            ["--uninstall", "worker", "--ip-address", "10.0.0.5"],
            ["--uninstall", "worker", "--public-origin", "https://a.example"],
            ["--delete-data"],
            ["worker", "--delete-data"],
        ):
            with self.subTest(arguments=arguments):
                self.assertEqual(self.run_command(*arguments), 2)
                self.assertEqual(self.releases.calls, [])
        # The positional form still names a component, whatever it is called.
        self.assertEqual(runtime.parse("cedar", ["uninstall"]).component, "uninstall")

    def test_a_named_component_is_installed_again_with_its_current_config(self):
        self.first_run()
        self.assertEqual(self.run_command("worker"), 0, self.stderr.getvalue())
        self.assertEqual(
            self.releases.commands(),
            ["status --json", "init-layout", "install", "status"],
        )
        self.assertEqual(self.run_command("reports"), 1)
        self.assertIn(
            "No cedar release of reports is installed; installed: web, api, worker",
            self.stderr.getvalue(),
        )

    def test_options_for_an_existing_gateway_config_are_not_applied_silently(self):
        self.first_run()
        self.assertEqual(
            self.run_command("web", "--public-origin", "https://other.example:9443"), 0
        )
        self.assertIn("apply only to a new config", self.stderr.getvalue())
        self.assertNotIn("init-config", " ".join(self.releases.commands()))

    def test_a_different_credential_stops_before_anything_is_copied(self):
        self.first_run()
        existing = self.lib / "cedar/state/web/credentials/web/web.key"
        existing.parent.mkdir(parents=True)
        existing.write_text("installed-key\n")
        self.deliver("web", "credentials/web/web.key", "another-key\n")
        new = self.deliver("web", "credentials/web/web.crt", "certificate\n")
        self.assertEqual(self.run_command("web"), 1)
        self.assertIn("credentials/web/web.key in", self.stderr.getvalue())
        self.assertIn("nothing was copied", self.stderr.getvalue())
        self.assertNotIn("another-key", self.stderr.getvalue())
        self.assertFalse((existing.parent / "web.crt").exists())
        self.assertTrue(new.exists())
        self.assertNotIn("install", self.releases.commands())

    # The manual's component, the one that plays it here, and the files it replaces.
    CERTIFICATES = (
        ("platform", "web", ("web/web.crt", "web/web.key")),
        (
            "identity",
            "api",
            ("signing/signing-cert.pfx", "signing/pfx-password"),
        ),
        ("app1", "worker", ("todo/todo-client.crt", "todo/todo-client.key")),
    )

    def typed(self, block, component, played):
        """The manual's lines in an ordinary shell, which goes on after an error."""
        manual = (ROOT / "docs/PRODUCTION-INSTALL.md").read_text()
        lines = re.search(
            rf"<!-- operator: {block} -->\n```sh\n(.*?)\n```", manual, re.DOTALL
        ).group(1)
        for folder in ("state", "incoming"):
            for name in ("platform", component):
                lines = lines.replace(
                    f"/var/lib/myproduct/{folder}/{name}",
                    str(self.lib / "cedar" / folder / played),
                )
        self.assertNotIn("/var/lib/myproduct", lines)
        # Not subprocess.run, which is the fake host here.
        with subprocess.Popen(
            ["bash", "-c", lines], cwd=str(self.root), stderr=subprocess.PIPE
        ) as shell:
            error = shell.communicate()[1]
        return shell.returncode, error

    def certificate_in_use(self, played, files):
        """An installed component with these files and one more; new ones delivered."""
        credentials = self.lib / "cedar/state" / played / "credentials"
        for name in (*files, "other/key"):
            (credentials / name).parent.mkdir(parents=True, exist_ok=True)
            (credentials / name).write_text("old " + name)
        for name in files:
            self.deliver(played, "credentials/" + name, "new " + name)
        self.assertEqual(self.run_command(played), 1)
        self.assertIn(
            "ERROR: " + ", ".join(sorted("credentials/" + n for n in files)) + " in",
            self.stderr.getvalue(),
        )
        self.assertIn(
            'see "Replace a certificate" in the manual', self.stderr.getvalue()
        )
        return credentials

    def check_certificate(self, credentials, files, age):
        for name in files:
            self.assertEqual((credentials / name).read_text(), f"{age} {name}")
        self.assertEqual((credentials / "other/key").read_text(), "old other/key")

    def test_the_manuals_lines_replace_a_certificate_and_go_back(self):
        self.first_run()
        self.assertEqual(self.run_command("worker"), 0)
        for component, played, files in self.CERTIFICATES:
            with self.subTest(component=component):
                credentials = self.certificate_in_use(played, files)
                self.check_certificate(credentials, files, "old")
                move = "certificate-move-" + component
                self.assertEqual(self.typed(move, component, played), (0, b""))
                self.assertEqual(self.run_command(played), 0, self.stderr.getvalue())
                self.check_certificate(credentials, files, "new")
                # Typed once more: the only copy of the old files stays.
                old = credentials.parent / "old"
                kept = {path.name: path.read_text() for path in old.iterdir()}
                self.assertIn(b"exist", self.typed(move, component, played)[1])
                self.assertEqual(
                    {path.name: path.read_text() for path in old.iterdir()}, kept
                )
                self.check_certificate(credentials, files, "new")

                back = "certificate-back-" + component
                self.assertEqual(self.typed(back, component, played), (0, b""))
                self.check_certificate(credentials, files, "old")
                self.assertFalse(old.exists())
                self.assertEqual(self.run_command(played), 0, self.stderr.getvalue())
                self.check_certificate(credentials, files, "old")

                old.mkdir()
                self.assertEqual(
                    self.typed("certificate-delete", component, played), (0, b"")
                )
                self.assertFalse(old.exists())

    def test_a_second_certificate_can_wait_behind_a_pass(self):
        """A component that needs no upgrade is passed over; only the WARNING tells."""
        self.first_run()
        (component, played, files), (other, waits, other_files), _ = self.CERTIFICATES
        waiting = self.certificate_in_use(waits, other_files)
        self.releases.add(played, "1.1.0")
        credentials = self.certificate_in_use(played, files)
        self.typed("certificate-move-" + component, component, played)
        self.assertEqual(self.run_command(played), 0, self.stderr.getvalue())
        self.check_certificate(credentials, files, "new")
        # The whole product, as the manual's last point says.
        self.assertEqual(self.run_command(), 0, self.stderr.getvalue())
        self.assertIn(
            f"incoming/{waits} holds delivered files that {waits} does not use yet; "
            f"run cedar {waits}",
            self.stderr.getvalue(),
        )
        self.check_certificate(waiting, other_files, "old")
        # From the second point again, for the component it named.
        self.assertEqual(self.run_command(waits), 1)
        self.typed("certificate-move-" + other, other, waits)
        self.assertEqual(self.run_command(waits), 0, self.stderr.getvalue())
        self.check_certificate(waiting, other_files, "new")
        self.assertEqual(self.run_command(), 0)
        self.assertNotIn("WARNING", self.stderr.getvalue())

    def test_a_replacement_stopped_at_any_file_is_repeated_or_taken_back(self):
        """The disk is full at the first or the second file."""
        self.first_run()
        component, played, files = self.CERTIFICATES[0]
        place = runtime.place_credential
        for full_at in range(len(files)):
            for way in ("repeat", "back"):
                with self.subTest(full_at=full_at, way=way):
                    credentials = self.certificate_in_use(played, files)
                    move = "certificate-move-" + component
                    self.assertEqual(self.typed(move, component, played)[0], 0)
                    full = OSError(errno.ENOSPC, "No space left on device")
                    steps = iter([place] * full_at)

                    def stopped(*arguments, steps=steps, full=full):
                        step = next(steps, None)
                        if step is None:
                            raise full
                        step(*arguments)

                    with mock.patch.object(runtime, "place_credential", stopped):
                        self.assertEqual(self.run_command(played), 1)
                    self.assertNotIn("install", self.releases.commands())
                    if way == "back":
                        back = "certificate-back-" + component
                        self.assertEqual(self.typed(back, component, played), (0, b""))
                        # What is left of the delivery is named, never deleted unseen.
                        self.assertEqual(self.run_command(played), 1)
                        left = files[full_at:]
                        self.assertIn(
                            "ERROR: "
                            + ", ".join("credentials/" + name for name in left)
                            + " in",
                            self.stderr.getvalue(),
                        )
                        for name in left:
                            delivered = self.lib / "cedar/incoming" / played
                            (delivered / "credentials" / name).unlink()
                    self.assertEqual(
                        self.run_command(played), 0, self.stderr.getvalue()
                    )
                    age = {"repeat": "new", "back": "old"}[way]
                    self.check_certificate(credentials, files, age)
                    if way == "repeat":
                        shutil.rmtree(str(credentials.parent / "old"))

    def test_going_back_changes_nothing_when_its_directory_is_wrong(self):
        elsewhere = self.root / "old"  # in the directory the operator stands in
        elsewhere.mkdir()
        for component, played, _ in self.CERTIFICATES:
            with self.subTest(component=component):
                status, error = self.typed(
                    "certificate-back-" + component, component, played + "-mistyped"
                )
                self.assertNotEqual(status, 0)
                self.assertIn(b"cd:", error)
                self.assertTrue(elsewhere.is_dir())

    def test_going_back_is_repeated_from_any_point_and_deletes_no_delivery(self):
        self.first_run()
        component, played, files = self.CERTIFICATES[0]
        back = "certificate-back-" + component
        for moved in range(len(files) + 1):
            with self.subTest(moved=moved):
                credentials = self.certificate_in_use(played, files)
                move = "certificate-move-" + component
                self.assertEqual(self.typed(move, component, played), (0, b""))
                self.assertEqual(self.run_command(played), 0)
                waiting = self.deliver(played, "credentials/later/key", "later")
                # An earlier attempt was closed after this many files.
                old = credentials.parent / "old"
                for name in files[:moved]:
                    (old / Path(name).name).replace(credentials / name)
                status, error = self.typed(back, component, played)
                self.assertEqual(status, 0)
                self.assertEqual(b"cannot stat" in error, moved == len(files))
                self.check_certificate(credentials, files, "old")
                self.assertFalse(old.exists())
                self.assertEqual(waiting.read_text(), "later")
                self.assertEqual(self.run_command(played), 0)

    def test_another_components_unfinished_install_comes_first(self):
        """Refused before this component's delivered credentials are moved."""
        self.first_run()
        delivered = self.deliver("web", "credentials/web/web.crt", "certificate")
        self.releases.pending = {"operation": "install", "component": "api"}
        self.assertEqual(self.run_command("web"), 1)
        self.assertIn(
            "ERROR: The install of api is unfinished; finish it first with cedar "
            "without a component name (with the same --environment if you used one), or "
            "give it up with cedar --uninstall api. Nothing was changed",
            self.stderr.getvalue(),
        )
        self.assertTrue(delivered.exists())
        self.assertEqual(self.releases.commands(), ["status --json"])

    def test_files_for_a_component_not_installed_now_are_named(self):
        self.first_run()
        self.deliver("worker", "credentials/token/value", "token\n")
        said = []

        def message(text, *_):
            said.append((self.releases.commands()[-1], text))

        with mock.patch.object(runtime.log, "warning", side_effect=message):
            with mock.patch.object(runtime.log, "info", side_effect=message):
                self.assertEqual(self.run_command(), 0)
        # Below the status table, right above PASS.
        (command, warning), (_, last) = said[-2:]
        self.assertEqual((command, last), ("status", "PASS: cedar completed"))
        self.assertIn(
            "holds delivered files that worker does not use yet; run cedar worker",
            warning,
        )
        self.assertTrue(
            (self.lib / "cedar/incoming/worker/credentials/token/value").exists()
        )
        # cedar worker takes them; then nothing is waiting and nothing is said.
        self.assertEqual(self.run_command("worker"), 0)
        self.assertFalse((self.lib / "cedar/incoming/worker").exists())
        self.assertEqual(self.run_command(), 0)
        self.assertNotIn("does not use yet", self.stderr.getvalue())

    def delivered_worker(self):
        """worker installed with a credential; its state/ folder."""
        self.first_run()
        self.deliver("worker", "credentials/token/value", "token\n")
        self.assertEqual(self.run_command("worker"), 0)
        return self.lib / "cedar/state/worker/credentials/token"

    def repeat(self):
        """Plain cedar, which installs nothing; its errors and warnings."""
        self.assertEqual(self.run_command(), 0, self.stderr.getvalue())
        self.assertNotIn("install", self.releases.commands())
        return self.stderr.getvalue()

    WAITING = "does not use yet; run cedar worker"

    def test_a_repeated_delivery_of_the_same_files_asks_for_nothing(self):
        state = self.delivered_worker()
        self.deliver("worker", "credentials/token/value", "token\n")
        before = os.stat(str(state / "value"))
        # Nothing is written in state/, not even for a moment.
        with mock.patch.object(runtime, "place_credential") as place:
            self.assertEqual(self.repeat(), "")
        place.assert_not_called()
        self.assertEqual(os.stat(str(state / "value")), before)
        self.assertFalse((self.lib / "cedar/incoming/worker").exists())
        self.assertIn("match those in", self.stdout.getvalue())

    def test_one_new_or_different_file_keeps_the_whole_delivery_waiting(self):
        state = self.delivered_worker()
        for name, text in (("value", "other\n"), ("extra", "new\n")):
            with self.subTest(name=name):
                value = self.deliver("worker", "credentials/token/value", "token\n")
                waiting = self.deliver("worker", "credentials/token/" + name, text)
                self.assertIn(self.WAITING, self.repeat())
                self.assertEqual(waiting.read_text(), text)
                self.assertTrue(value.exists())
                self.assertEqual([path.name for path in state.iterdir()], ["value"])
                self.assertEqual((state / "value").read_text(), "token\n")

    def test_files_for_an_uninstalled_component_wait_for_its_next_install(self):
        self.delivered_worker()
        self.releases.uninstall("worker", ("1.0.0", 1), delete_data=False)
        value = self.deliver("worker", "credentials/token/value", "token\n")
        self.assertIn(self.WAITING, self.repeat())
        self.assertTrue(value.exists())
        self.assertNotIn("match those in", self.stdout.getvalue())

    def test_a_file_that_changes_while_copies_are_removed_is_kept(self):
        state = self.delivered_worker()
        read = runtime.credential_files
        for changed in ("delivered", "state"):
            with self.subTest(changed):
                value = self.deliver("worker", "credentials/token/value", "token\n")

                def then_change(directory, path, changed=changed, value=value):
                    files = read(directory, path)

                    class Files(dict):
                        def __iter__(self):
                            # Between the comparison and the first removal.
                            if changed == "delivered":
                                value.write_text("new\n")
                            else:
                                (state / "value").unlink()
                            return super().__iter__()

                    return Files(files)

                with mock.patch.object(runtime, "credential_files", then_change):
                    self.assertIn(self.WAITING, self.repeat())
                self.assertTrue(value.exists())
                # A file lost from state/ is not made again without an install.
                self.assertEqual((state / "value").exists(), changed == "delivered")

    def test_delivered_files_that_cannot_be_checked_are_named_with_the_cause(self):
        state = self.delivered_worker()
        folder = self.lib / "cedar/incoming/worker"
        value = folder / "credentials/token/value"

        def partial():
            self.deliver("worker", "credentials/token/value.partial", "token\n")

        def link():
            value.parent.mkdir(parents=True)
            value.symlink_to(state / "value")

        def broken_folder():
            folder.symlink_to(self.root / "nowhere")

        for make, cause in (
            (partial, "is an unfinished copy"),
            (link, "is a link or special file"),
            (broken_folder, "is a link or not a directory"),
        ):
            with self.subTest(cause):
                make()
                message = self.repeat()
                self.assertIn(f"files in {folder} could not be checked: ", message)
                self.assertIn(cause, message)
                self.assertNotIn(self.WAITING, message)
                self.assertTrue(folder.is_symlink() or any(folder.rglob("value*")))
                if folder.is_symlink():
                    folder.unlink()
                else:
                    shutil.rmtree(str(folder))
        # What the system refuses: reading a folder, or removing a copy.
        for function in ("open", "unlink"):
            with self.subTest(function):
                self.deliver("worker", "credentials/token/value", "token\n")
                real = getattr(os, function)
                refused = {"open": "worker", "unlink": "value"}[function]

                def denied(path, *args, real=real, refused=refused, **options):
                    if path == refused and options.get("dir_fd") is not None:
                        raise PermissionError(errno.EACCES, "Permission denied", path)
                    return real(path, *args, **options)

                with mock.patch.object(os, function, denied):
                    message = self.repeat()
                self.assertIn("could not be checked: Permission denied", message)
                self.assertNotIn(self.WAITING, message)
                self.assertTrue(value.exists())

    def test_identical_credentials_are_kept_and_links_and_partial_copies_refused(self):
        self.first_run()
        self.deliver("worker", "credentials/token/value", "token\n")
        self.assertEqual(self.run_command("worker"), 0)
        self.deliver("worker", "credentials/token/value", "token\n")
        self.assertEqual(self.run_command("worker"), 0)
        self.assertFalse((self.lib / "cedar/incoming/worker").exists())
        for name, make in (
            ("linked", lambda path: path.symlink_to(self.root / "elsewhere")),
            ("value.partial", lambda path: path.write_text("half")),
        ):
            with self.subTest(name=name):
                path = self.lib / "cedar/incoming/worker/credentials/token" / name
                path.parent.mkdir(parents=True, exist_ok=True)
                make(path)
                self.assertEqual(self.run_command("worker"), 1)
                self.assertIn(name, self.stderr.getvalue())
                self.assertNotIn("--credentials", self.stderr.getvalue())
                path.unlink()

    def test_a_wrongly_packed_name_is_told_from_an_interrupted_copy(self):
        """A copy gets its final name last, so both never come from an interruption."""
        self.first_run()
        directory = self.lib / "cedar/incoming/worker/credentials/token"
        directory.mkdir(parents=True)
        partial = directory / "value.partial"
        interrupted = (
            f"{partial} is an unfinished copy; the administrator runs the same admin "
            "command with the delivery again, which replaces it. If it is still "
            "there afterwards, remove it"
        )
        packed = (
            f"{partial} is not a credential: names ending in .partial are reserved "
            "for unfinished copies. Remove it, then run the same command again"
        )

        def beside():
            partial.write_text("synthetic")
            (directory / "value").write_text("token\n")

        for label, make, message in (
            ("alone", lambda: partial.write_text("half"), interrupted),
            ("beside the file", beside, packed),
            ("directory", partial.mkdir, packed),
        ):
            with self.subTest(label):
                make()
                self.assertEqual(self.run_command("worker"), 1)
                self.assertIn(message, self.stderr.getvalue())
                self.assertNotIn("synthetic", self.stderr.getvalue())
                self.assertNotIn("install", self.releases.commands())
                self.assertTrue(partial.exists())
                if partial.is_dir():
                    partial.rmdir()
                else:
                    partial.unlink()
        self.assertEqual(self.run_command("worker"), 0, self.stderr.getvalue())
        target = self.lib / "cedar/state/worker/credentials/token/value"
        self.assertEqual(target.read_text(), "token\n")

    def test_no_link_or_other_file_type_is_followed_on_the_way_to_a_credential(self):
        """Each level below the product directory, on both sides, is refused alike."""
        self.first_run()
        product, control = self.lib / "cedar", self.root / "control"
        relative = "worker/credentials/token/value"
        self.deliver("worker", "credentials/token/value", "synthetic\n")
        (product / "state/worker").mkdir(exist_ok=True)
        (product / "state/worker/config.yaml").write_text("{}\n")
        saved = self.root / "saved"
        shutil.copytree(str(product), str(saved))

        def tree(top):
            return sorted(
                (str(path.relative_to(top)), path.is_file() and path.read_bytes())
                for path in top.rglob("*")
            )

        levels = [relative] + [str(p) for p in Path(relative).parents]
        for side, level, kind in itertools.product(
            ("incoming", "state"), levels, ("link", "dangling link", "other type")
        ):
            if (side, level) == ("state", "."):
                continue  # Refused before anything else: the host is not prepared.
            with self.subTest(side=side, level=level, kind=kind):
                shutil.rmtree(str(product))
                shutil.copytree(str(saved), str(product))
                shutil.rmtree(str(control), ignore_errors=True)
                control.mkdir()
                place, moved = product / side / level, control / "moved"
                place.parent.mkdir(parents=True, exist_ok=True)
                if place.exists():
                    place.rename(moved)
                elif place.name == "value":
                    moved.write_text("synthetic\n")
                else:
                    moved.mkdir()
                if kind == "link":
                    place.symlink_to(moved)
                elif kind == "dangling link":
                    place.symlink_to(control / "absent")
                elif side == "incoming" and level not in (".", "worker"):
                    os.mkfifo(str(place))  # Any directory or file may be delivered.
                elif place.name == "value":
                    place.mkdir()
                else:
                    place.write_text("not a directory")
                before = tree(control)
                self.assertEqual(self.run_command("worker"), 1)
                self.assertIn(str(place), self.stderr.getvalue())
                self.assertNotIn("synthetic", self.stderr.getvalue())
                self.assertNotIn("install", self.releases.commands())
                self.assertEqual(tree(control), before)
                if side == "state":
                    source = product / "incoming" / relative
                    self.assertEqual(source.read_text(), "synthetic\n")
                # Put back, the same command completes.
                if place.is_dir() and not place.is_symlink():
                    place.rmdir()
                else:
                    place.unlink()
                moved.rename(place)
                code = self.run_command("worker")
                self.assertEqual(code, 0, self.stderr.getvalue())
                target = product / "state" / relative
                self.assertEqual(target.read_text(), "synthetic\n")
                self.assertFalse((product / "incoming/worker").exists())

    def test_a_delivered_directory_that_disappears_never_leads_to_another_file(self):
        """Another process may finish the same move first."""
        source = self.deliver("worker", "credentials/token/value", "synthetic")
        (self.lib / "cedar/state/worker").mkdir()
        elsewhere = self.root / "elsewhere"
        elsewhere.mkdir()
        (elsewhere / "value").write_text("unrelated")
        self.addCleanup(os.chdir, os.getcwd())
        os.chdir(str(elsewhere))
        replace = os.replace

        def finished_by_another(*args, **options):
            replace(*args, **options)
            shutil.rmtree(str(source.parent))

        with mock.patch.object(os, "replace", finished_by_another):
            runtime.move_credentials("cedar", "worker")
        self.assertEqual((elsewhere / "value").read_text(), "unrelated")
        target = self.lib / "cedar/state/worker/credentials/token/value"
        self.assertEqual(target.read_text(), "synthetic")
        self.assertFalse((self.lib / "cedar/incoming/worker").exists())

    def test_a_missing_incoming_never_leads_to_another_directory(self):
        self.deliver("worker", "credentials/token/value", "synthetic")
        (self.lib / "cedar/state/worker").mkdir()
        unrelated = self.root / "elsewhere/worker"
        unrelated.mkdir(parents=True)
        self.addCleanup(os.chdir, os.getcwd())
        os.chdir(str(unrelated.parent))
        unlink = os.unlink

        def gone(name, *args, **options):
            unlink(name, *args, **options)
            if name == "value":
                shutil.rmtree(str(self.lib / "cedar/incoming"))

        with mock.patch.object(os, "unlink", gone):
            runtime.move_credentials("cedar", "worker")
        self.assertTrue(unrelated.is_dir())
        target = self.lib / "cedar/state/worker/credentials/token/value"
        self.assertEqual(target.read_text(), "synthetic")

    def test_a_credential_that_changes_during_the_move_keeps_both_values(self):
        """Neither a new delivered value nor a new installed one is lost."""
        self.first_run()
        target = self.lib / "cedar/state/worker/credentials/token/value"
        target.parent.mkdir(parents=True)
        link, replace = os.link, os.replace
        for changed in ("source", "target"):
            with self.subTest(changed):
                source = self.deliver("worker", "credentials/token/value", "delivered")

                def before_publishing(publish, changed=changed, source=source):
                    def published(*args, **options):
                        if args[1] == "value":
                            (source if changed == "source" else target).write_text(
                                "new"
                            )
                        return publish(*args, **options)

                    return published

                with mock.patch.object(
                    os, "link", before_publishing(link)
                ), mock.patch.object(os, "replace", before_publishing(replace)):
                    self.assertEqual(self.run_command("worker"), 1)
                kept = ("new", "delivered")
                self.assertEqual(
                    (source.read_text(), target.read_text()),
                    kept if changed == "source" else kept[::-1],
                )
                message = self.stderr.getvalue()
                self.assertIn("changed during the move", message)
                self.assertIn("both were kept", message)
                self.assertNotIn("delivered\n", message)
                self.assertNotIn("install", self.releases.commands())
                self.assertEqual(os.listdir(str(target.parent)), ["value"])
                # Still refused by the next run, until the wrong one is removed.
                self.assertEqual(self.run_command("worker"), 1)
                self.assertIn("nothing was copied", self.stderr.getvalue())
                target.unlink()
        self.assertEqual(self.run_command("worker"), 0, self.stderr.getvalue())
        self.assertEqual(target.read_text(), "delivered")

    def test_a_generated_file_with_a_partial_name_is_kept(self):
        """A release may generate such a name; it is no leftover of a move."""
        directory = self.lib / "cedar/state/worker/credentials"
        directory.mkdir(parents=True)
        generated = directory / "value.partial"
        generated.write_text("generated")
        for delivered in ("new", "identical"):
            with self.subTest(delivered):
                self.deliver("worker", "credentials/value", "synthetic")
                runtime.move_credentials("cedar", "worker")
                self.assertEqual((directory / "value").read_text(), "synthetic")
                self.assertEqual(generated.read_text(), "generated")
                self.assertFalse((self.lib / "cedar/incoming/worker").exists())

    def test_a_stop_after_the_first_file_claims_only_what_is_true(self):
        self.deliver("worker", "credentials/a", "first")
        second = self.deliver("worker", "credentials/b", "second")
        state = self.lib / "cedar/state/worker/credentials"
        state.mkdir(parents=True)
        unlink = os.unlink

        def linked(name, *args, **options):
            unlink(name, *args, **options)
            if name == "a":
                (state / "b").symlink_to("a")

        with mock.patch.object(os, "unlink", linked), self.assertRaises(
            host.ToolError
        ) as stopped:
            runtime.move_credentials("cedar", "worker")
        self.assertIn("state/worker/credentials/b is a link", str(stopped.exception))
        self.assertNotIn("no delivered file was moved", str(stopped.exception))
        self.assertEqual((state / "a").read_text(), "first")
        self.assertEqual(second.read_text(), "second")
        (state / "b").unlink()
        runtime.move_credentials("cedar", "worker")
        self.assertEqual((state / "b").read_text(), "second")

    def test_a_file_that_arrives_during_the_move_is_kept_and_named(self):
        self.first_run()
        self.deliver("worker", "credentials/a", "first")
        unlink = os.unlink

        def arriving(name, *args, **options):
            unlink(name, *args, **options)
            if name == "a":
                self.deliver("worker", "credentials/late", "second")

        with mock.patch.object(os, "unlink", arriving):
            self.assertEqual(self.run_command("worker"), 1)
        self.assertIn("arrived during the move", self.stderr.getvalue())
        self.assertIn("run the same command again", self.stderr.getvalue())
        self.assertEqual(self.run_command("worker"), 0, self.stderr.getvalue())
        state = self.lib / "cedar/state/worker/credentials"
        self.assertEqual((state / "a").read_text(), "first")
        self.assertEqual((state / "late").read_text(), "second")

    def test_a_second_move_waits_for_the_first(self):
        self.deliver("worker", "credentials/token/value", "synthetic")
        (self.lib / "cedar/state/worker").mkdir()
        code = (
            "import sys; from pathlib import Path\n"
            "sys.path[:0] = sys.argv[1:3]\n"
            "import host, runtime\n"
            "host.LIB = Path(sys.argv[3])\n"
            "runtime.move_credentials('cedar', 'worker')\n"
        )
        held = os.open(str(self.lib / "cedar/incoming"), os.O_RDONLY)
        try:
            fcntl.flock(held, fcntl.LOCK_EX)
            second = subprocess.Popen(
                [sys.executable, "-B", "-c", code]
                + [str(ROOT), str(ROOT / "tools"), str(self.lib)],
                stdout=subprocess.DEVNULL,
            )
            with self.assertRaises(subprocess.TimeoutExpired):
                second.wait(timeout=1)
            self.assertTrue((self.lib / "cedar/incoming/worker").exists())
        finally:
            os.close(held)
        self.assertEqual(second.wait(timeout=30), 0)
        target = self.lib / "cedar/state/worker/credentials/token/value"
        self.assertEqual(target.read_text(), "synthetic")

    def test_uninstall_removes_the_copy_an_interrupted_move_left(self):
        self.first_run()
        left = self.lib / "cedar/state" / runtime.COPY
        left.write_text("synthetic")
        self.assertEqual(
            self.run_command("--uninstall", "worker", "--delete-data"),
            0,
            self.stderr.getvalue(),
        )
        self.assertFalse(left.exists())

    def test_an_interrupted_move_is_completed_by_a_new_process(self):
        """Stopped before or after the copy gets its name, with the source kept.

        partial: the copy has its name, and the temporary name is still there.
        """
        code = (
            "import os, sys; from pathlib import Path\n"
            "sys.path[:0] = sys.argv[1:3]\n"
            "import host, runtime\n"
            "host.LIB = Path(sys.argv[3])\n"
            "stop = sys.argv[4]\n"
            "call = 'unlink' if stop == 'partial' else stop\n"
            "original = getattr(os, call) if stop else None\n"
            "def leave(*args, **options):\n"
            "    temporary = args[0] == runtime.COPY\n"
            "    if call != 'unlink' or temporary == (stop == 'partial'):\n"
            "        if stop != 'partial' or args[0] in os.listdir(options['dir_fd']):\n"
            "            os._exit(99)\n"
            "    return original(*args, **options)\n"
            "if stop: setattr(os, call, leave)\n"
            "runtime.move_credentials('cedar', 'worker')\n"
        )
        for stop in ("fsync", "link", "partial", "unlink", "rmdir"):
            with self.subTest(stop):
                source = self.deliver("worker", "credentials/token/value", "synthetic")
                (self.lib / "cedar/state/worker").mkdir(exist_ok=True)

                def move(point):
                    # setUp replaces subprocess.run with the host's commands.
                    return subprocess.Popen(
                        [sys.executable, "-B", "-c", code]
                        + [str(ROOT), str(ROOT / "tools"), str(self.lib), point],
                        stdout=subprocess.DEVNULL,
                    ).wait()

                self.assertEqual(move(stop), 99)
                target = self.lib / "cedar/state/worker/credentials/token/value"
                self.assertEqual(source.exists(), stop != "rmdir")
                self.assertEqual(
                    target.exists(), stop in ("partial", "unlink", "rmdir")
                )
                self.assertEqual(move(""), 0)
                self.assertFalse((self.lib / "cedar/state" / runtime.COPY).exists())
                self.assertEqual(target.read_text(), "synthetic")
                self.assertEqual(target.stat().st_mode & 0o777, 0o600)
                self.assertEqual(
                    [path.name for path in target.parent.iterdir()], ["value"]
                )
                self.assertFalse((self.lib / "cedar/incoming/worker").exists())
                shutil.rmtree(str(self.lib / "cedar/state/worker"))

    def test_root_another_account_and_missing_releases_are_refused(self):
        with mock.patch.object(os, "geteuid", return_value=0):
            self.assertEqual(self.run_command(), 1)
        self.assertIn("not as root", self.stderr.getvalue())
        other = pwd.struct_passwd(
            ("operator-b", "x", 2000, 2000, "", "/home/b", "/bin/bash")
        )
        with mock.patch.object(pwd, "getpwuid", return_value=other):
            self.assertEqual(self.run_command(), 1)
        self.assertIn("cedar runs as operator-b on this host; log in as operator-b",
                      self.stderr.getvalue())  # fmt: skip
        self.releases.rpm_lines.clear()
        self.assertEqual(self.run_command(), 1)
        self.assertIn("No cedar release is installed; the administrator runs",
                      self.stderr.getvalue())  # fmt: skip
        self.assertEqual(self.releases.calls, [])

    def test_a_missing_dependency_is_named_before_any_step(self):
        self.releases.rpm_lines = [
            line for line in self.releases.rpm_lines if "-web-" not in line
        ]
        self.assertEqual(self.run_command(), 1)
        self.assertIn(
            "api requires web, which is not installed; the administrator delivers "
            "the cedar-web RPM",
            self.stderr.getvalue(),
        )
        self.assertEqual(self.releases.calls, [])


if __name__ == "__main__":
    unittest.main()


class EnvironmentTests(RuntimeTests):
    """cedar --environment <name>: the operator's file decides."""

    def place(self, name, text):
        path = self.lib / "cedar/state" / (name + ".yaml")
        path.write_text(text)
        return path

    def environment_run(self, *arguments):
        return self.run_command(
            "--environment",
            "prod1",
            "--public-origin",
            "https://shop.example:9443",
            "--ip-address",
            "10.0.0.5",
            *arguments,
        )

    def test_only_the_listed_components_are_deployed_with_the_file(self):
        self.place("prod1", "components: [web, api]\n")
        self.assertEqual(self.environment_run(), 0, self.stderr.getvalue())
        self.assertEqual(
            self.releases.commands(),
            [
                # The status needs no bootstrap: refusals come before init-layout.
                "status --json",
                "check-environment prod1",
                "check-environment prod1",
                "init-layout",
                WEB_INIT.replace(
                    "init-config web", "init-config web --environment prod1"
                ),
                "install --environment prod1",
                "init-config api --environment prod1",
                "install --environment prod1",
                "status",
            ],
        )
        self.assertNotIn("worker", [name for name, _ in self.releases.calls])
        self.assertEqual(sorted(self.releases.installed), ["api", "web"])

    def test_override_values_are_read_as_the_releases_read_them(self):
        """Only components: is read here; values stay text for the releases.

        safe_load typed them: a date that does not exist or an explicit tag
        stopped the command with an unhandled error showing the value.
        """
        for value in ("2026-02-30", "!!int PRIVATE_MARKER", "!!timestamp x"):
            with self.subTest(value):
                self.releases.calls.clear()
                self.place(
                    "prod1",
                    "components: [web, api]\noverrides:\n  web:\n    ENVIRONMENT:\n"
                    f"      main:\n        RELEASE_LABEL: {value}\n",
                )
                self.assertEqual(self.environment_run(), 0, self.stderr.getvalue())
                self.assertEqual(
                    self.releases.commands()[1:3],
                    ["check-environment prod1", "check-environment prod1"],
                )
                self.assertNotIn("PRIVATE_MARKER", self.stderr.getvalue())

    def test_a_file_runtime_cannot_read_is_named_without_its_text(self):
        for text in (
            "components: [web]\nkey: [PRIVATE_MARKER\n",
            "components: [web]\n? [PRIVATE_MARKER, x]\n: y\n",
        ):
            with self.subTest(text):
                self.releases.calls.clear()
                path = self.place("prod1", text)
                self.assertEqual(self.environment_run(), 1)
                self.assertIn(
                    f"{path} is not valid YAML; correct it and run again",
                    self.stderr.getvalue(),
                )
                self.assertNotIn("PRIVATE_MARKER", self.stderr.getvalue())
                self.assertEqual(self.releases.calls, [])

    def test_missing_packages_and_dependencies_change_nothing(self):
        self.releases.add("web", "2.0.0")
        for label, text, pattern in (
            ("missing package", "components: [web, api, reports]\n",
             "no release package of reports"),
            ("incompatible", "components: [web, api]\n",
             "api needs web 1.0.0 or newer before 2.0.0, installed: 2.0.0"),
            ("dependency not listed", "components: [api]\n",
             "api requires web; add web to components:"),
            ("no components", "overrides: {}\n", "components: must list"),
            ("repeated", "components: [web, web]\n", "components: must list"),
        ):  # fmt: skip
            with self.subTest(label):
                self.place("prod1", text)
                self.assertEqual(self.environment_run(), 1)
                self.assertRegex(self.stderr.getvalue(), pattern)
                self.assertEqual(self.releases.calls, [])
                if label in ("missing package", "incompatible"):
                    self.assertIn(
                        "Nothing was changed. The administrator installs the cedar "
                        "release packages (sudo cedar-admin <delivery directory>); "
                        "then run the same command again",
                        self.stderr.getvalue(),
                    )
        self.assertEqual(self.run_command("--environment", "absent"), 1)
        self.assertIn("Missing", self.stderr.getvalue())
        self.assertIn(
            "absent.yaml; place the environment file there", self.stderr.getvalue()
        )

    def test_a_refused_check_stops_before_any_install(self):
        self.place("prod1", "components: [web, api]\n")
        self.releases.check_fail.add("api")
        self.assertEqual(self.environment_run(), 1)
        # Not even the bootstrap file is written (init-layout).
        self.assertEqual(
            self.releases.commands(),
            ["status --json", "check-environment prod1", "check-environment prod1"],
        )
        self.assertEqual(self.releases.installed, {})

    def test_without_the_environment_its_components_are_not_installed(self):
        """Plain cedar stops before the first install."""
        self.place("prod1", "components: [web, api, worker]\n")
        self.releases.overrides["worker"] = {"main": {"MODE": "fast"}}
        self.assertEqual(self.environment_run(), 0, self.stderr.getvalue())
        # Nothing to do: nothing is refused.
        self.assertEqual(self.run_command(), 0, self.stderr.getvalue())
        self.releases.add("worker", "1.1.0")
        self.releases.add("web", "1.1.0")
        for arguments, command in (
            ((), "Run cedar --environment prod1"),
            (("worker",), "Run cedar --environment prod1 worker"),
        ):
            with self.subTest(arguments):
                self.releases.calls.clear()
                self.assertEqual(self.run_command(*arguments), 1)
                self.assertIn(
                    "worker was installed with --environment prod1, which gave it "
                    "overrides or an API secret line; no component was installed. "
                    + command,
                    self.stderr.getvalue(),
                )
                self.assertNotIn("install", self.releases.commands())
                # Not even the bootstrap file is written.
                self.assertNotIn("init-layout", self.releases.commands())
        # An unfinished uninstall is named first: that is the next step.
        self.releases.pending = {
            "operation": "uninstall",
            "component": "worker",
            "owners": [],
        }
        self.assertEqual(self.run_command(), 1)
        self.assertIn("The uninstall of worker is unfinished", self.stderr.getvalue())
        self.assertNotIn("installed with --environment", self.stderr.getvalue())
        self.releases.pending = None
        # With the environment it proceeds.
        self.assertEqual(self.environment_run(), 0, self.stderr.getvalue())
        self.assertEqual(self.releases.installed["worker"], ("1.1.0", 1))

    def test_a_refusal_after_dropping_an_old_deletion_claims_only_what_is_true(self):
        """The deletion that never began is forgotten; nothing is installed."""
        self.place("prod1", "components: [web, api, worker]\n")
        self.releases.overrides["worker"] = {"main": {"MODE": "fast"}}
        self.assertEqual(self.environment_run(), 0, self.stderr.getvalue())
        self.releases.volumes = ["worker-data"]
        # A --delete-data command was killed before its deploy.sh changed anything.
        marker = self.lib / "cedar/state" / runtime.DELETION
        marker.write_text("worker\n")
        config = self.lib / "cedar/state/worker/config.yaml"
        kept = config.read_bytes()
        self.assertEqual(self.run_command("worker"), 1)
        error = self.stderr.getvalue()
        self.assertFalse(marker.exists())
        self.assertIn("its remaining data is kept", error)
        self.assertIn(
            "overrides or an API secret line; no component was installed. "
            "Run cedar --environment prod1 worker",
            error,
        )
        self.assertNotIn("nothing was changed", error)
        self.assertEqual(self.releases.commands(), ["status --json"])
        self.assertEqual(config.read_bytes(), kept)
        self.assertEqual(self.releases.volumes, ["worker-data"])
        # The command it names continues; the dropped choice deletes nothing.
        self.releases.changed.add("worker")
        self.assertEqual(self.environment_run("worker"), 0, self.stderr.getvalue())
        self.assertIn("worker 1.0.0 build 1 installed", self.stdout.getvalue())
        self.assertEqual(self.releases.volumes, ["worker-data"])

    def test_a_lost_environment_record_stops_an_install_without_environment(self):
        """A record always exists beside the marker; without it nothing is assumed."""
        self.place("prod1", "components: [web, api, worker]\n")
        self.releases.overrides["worker"] = {"main": {"MODE": "fast"}}
        self.assertEqual(self.environment_run(), 0, self.stderr.getvalue())
        records = self.lib / "cedar/state/environment"
        record = records / "worker.json"
        for label, damage in (
            ("file", record.unlink),
            ("directory", lambda: shutil.rmtree(str(records))),
        ):
            with self.subTest(label):
                damage()
                before = sorted((self.lib / "cedar/state").rglob("*"))
                self.releases.calls.clear()
                self.assertEqual(self.run_command("worker"), 1)
                error = self.stderr.getvalue()
                self.assertIn(f"worker is installed, but {record} is missing", error)
                self.assertIn("no component was installed", error)
                self.assertIn("run cedar --environment <name> worker", error)
                self.assertIn("same backup", error)
                self.assertEqual(self.releases.commands(), ["status --json"])
                self.assertEqual(sorted((self.lib / "cedar/state").rglob("*")), before)
                # Nothing is planned for it, so nothing can be dropped.
                self.assertEqual(self.run_command(), 0, self.stderr.getvalue())
        # An upgrade plans it without naming it.
        self.releases.add("worker", "1.1.0")
        self.assertEqual(self.run_command(), 1)
        self.assertIn(f"{record} is missing", self.stderr.getvalue())
        self.assertIn("run cedar --environment <name>.", self.stderr.getvalue())
        self.assertEqual(self.releases.installed["worker"], ("1.0.0", 1))
        # An unfinished uninstall is finished with its own command.
        self.releases.pending = {
            "operation": "uninstall",
            "component": "worker",
            "owners": [],
        }
        self.assertEqual(self.run_command("worker"), 1)
        self.assertIn("The uninstall of worker is unfinished", self.stderr.getvalue())
        self.assertNotIn("is missing", self.stderr.getvalue())
        self.releases.pending = None
        # Naming the environment writes the record again.
        self.assertEqual(self.environment_run("worker"), 0, self.stderr.getvalue())
        self.assertTrue(record.is_file())

    def test_a_recorded_empty_effect_allows_an_install_without_environment(self):
        self.assertEqual(
            self.run_command(
                "--public-origin",
                "https://shop.example:9443",
                "--ip-address",
                "10.0.0.5",
            ),
            0,
            self.stderr.getvalue(),
        )
        self.assertEqual(self.run_command("worker"), 0, self.stderr.getvalue())

    def test_messages_name_the_command_with_its_environment(self):
        self.place("prod1", "components: [web, api]\n")
        self.assertEqual(self.environment_run(), 0, self.stderr.getvalue())
        incoming = self.lib / "cedar/incoming/api"
        incoming.mkdir(parents=True)
        (incoming / "token").write_text("delivered")
        self.assertEqual(self.environment_run(), 0, self.stderr.getvalue())
        self.assertIn(
            "use yet; run cedar --environment prod1 api to install it with them",
            self.stderr.getvalue(),
        )

    def test_a_changed_environment_installs_only_the_changed_components(self):
        """The same versions: only what the file now changes is installed again."""
        self.place("prod1", "components: [web, api, worker]\n")
        self.assertEqual(self.environment_run(), 0, self.stderr.getvalue())
        self.releases.calls.clear()
        self.releases.changed.add("worker")
        self.assertEqual(self.environment_run(), 0, self.stderr.getvalue())
        self.assertEqual(
            [name for name, command in self.releases.calls if command[0] == "install"],
            ["worker"],
        )
        self.assertIn(
            "[OK] web 1.0.0 build 1 is installed with environment prod1",
            self.stdout.getvalue(),
        )
        # Asked at each component's turn, after the installs before it.
        self.assertEqual(
            self.releases.commands("worker"),
            [
                "check-environment prod1",
                "check-environment prod1 --json",
                "install --environment prod1",
                "status",
            ],
        )
        # Nothing changed: nothing is installed, and a named one always is.
        self.releases.calls.clear()
        self.assertEqual(self.environment_run(), 0, self.stderr.getvalue())
        self.assertNotIn("install --environment prod1", self.releases.commands())
        self.assertEqual(self.environment_run("api"), 0, self.stderr.getvalue())
        self.assertEqual(
            self.releases.commands("api")[-1], "install --environment prod1"
        )

    def test_an_uninstalled_listed_component_stops_until_it_is_named(self):
        self.place("prod1", "components: [web, api, worker]\n")
        self.assertEqual(self.environment_run(), 0, self.stderr.getvalue())
        del self.releases.installed["worker"]
        record = self.lib / "cedar/state/uninstalled/worker"
        record.parent.mkdir()
        record.write_text("1.0.0\n1\n")
        self.assertEqual(self.environment_run(), 1)
        self.assertIn(
            "worker was uninstalled but is in components: of "
            + str(self.lib / "cedar/state/prod1.yaml")
            + "; remove it there, or run cedar --environment prod1 worker to install "
            "it again",
            self.stderr.getvalue(),
        )
        self.assertEqual(self.releases.commands(), ["status --json"])
        self.assertEqual(self.environment_run("worker"), 0, self.stderr.getvalue())
        self.assertFalse(record.exists())
        self.assertIn(
            ("worker", ["install", "--environment", "prod1"]), self.releases.calls
        )

    def test_several_uninstalled_components_come_back_one_at_a_time(self):
        """Followed literally, the message never leads to the same refusal again."""
        self.place("prod1", "components: [worker, api, web]\n")
        self.assertEqual(self.environment_run(), 0, self.stderr.getvalue())
        directory = self.lib / "cedar/state/uninstalled"
        directory.mkdir()
        for name in ("api", "web"):
            del self.releases.installed[name]
            (directory / name).write_text("1.0.0\n1\n")
        self.releases.calls.clear()
        for named in ([], ["web"], ["api"]):
            with self.subTest(named=named):
                self.assertEqual(self.environment_run(*named), 1)
                self.assertIn(
                    "web, api were uninstalled but are in components: of "
                    + str(self.lib / "cedar/state/prod1.yaml")
                    + "; remove them there, with their overrides and the API lines "
                    "that name them (step 9 in the manual). To install them again, put "
                    "back web alone, with what you removed for it, and run cedar "
                    "--environment prod1 web, then do the same for api",
                    self.stderr.getvalue(),
                )
                self.assertEqual(self.releases.commands(), ["status --json"])
        # The releases read the file with this reader: an override of a component
        # that was taken out stops it, so the message names the overrides too.
        overrides = "overrides:\n  api:\n    ENVIRONMENT:\n      main:\n        A: b\n"
        self.place("prod1", "components: [worker, web]\n" + overrides)
        with self.assertRaisesRegex(common.DeployError, "remove its overrides"):
            environment.read_environment_file(self.lib / "cedar/state", "prod1")
        for name, text in (
            ("web", "components: [worker, web]\n"),
            ("api", "components: [worker, api, web]\n" + overrides),
        ):
            self.place("prod1", text)
            environment.read_environment_file(self.lib / "cedar/state", "prod1")
            self.assertEqual(self.environment_run(name), 0, self.stderr.getvalue())
        self.assertEqual(list(directory.iterdir()), [])

    def test_a_pending_operation_outside_the_environment_stops(self):
        self.place("prod1", "components: [web, api]\n")
        self.releases.pending = {
            "operation": "install",
            "component": "worker",
            "owners": [],
        }
        self.assertEqual(self.environment_run(), 1)
        self.assertIn(
            "The install of worker is unfinished, and worker is not in this environment",
            self.stderr.getvalue(),
        )
        self.assertNotIn("install --environment prod1", self.releases.commands())

    def test_only_an_installed_identity_comes_before_a_returning_component(self):
        self.releases.add(
            "zed", "1.0.0", {"requires": {}, "accepts": {}, "identity": "zed"}
        )
        self.releases.add(
            "alpha", "1.0.0", {"requires": {}, "accepts": {}, "identity": "zed"}
        )
        self.place("prod1", "components: [alpha, zed]\n")
        record = self.lib / "cedar/state/uninstalled/alpha"
        record.parent.mkdir()

        def installs():
            record.write_text("1.0.0\n1\n")
            self.releases.installed.pop("alpha", None)
            self.assertEqual(self.environment_run("alpha"), 0, self.stderr.getvalue())
            return [
                name for name, command in self.releases.calls if command[0] == "install"
            ]

        self.assertEqual(installs(), ["alpha"])  # zed was never installed
        self.releases.installed["zed"] = ("1.0.0", 1)
        self.assertEqual(installs(), ["alpha"])  # zed has the environment
        self.releases.changed.add("zed")
        self.assertEqual(installs(), ["zed", "alpha"])
        # An installed component named again is installed alone, as before.
        self.releases.changed.add("zed")
        self.assertEqual(self.environment_run("alpha"), 0, self.stderr.getvalue())
        self.assertNotIn(
            ("zed", ["install", "--environment", "prod1"]), self.releases.calls
        )

    def test_an_identity_upgrade_before_a_returning_component_is_counted(self):
        for name, version in (("zed", "1.0.0"), ("zed", "1.1.0"), ("alpha", "1.0.0")):
            self.releases.add(
                name, version, {"requires": {}, "accepts": {}, "identity": "zed"}
            )
        self.place("prod1", "components: [alpha, zed]\n")
        record = self.lib / "cedar/state/uninstalled/alpha"
        record.parent.mkdir()
        for free, warnings in ((29, 1), (30, 0)):  # 10 bytes each, and one unpacked
            record.write_text("1.0.0\n1\n")
            self.releases.installed.pop("alpha", None)
            self.releases.installed["zed"] = ("1.0.0", 1)
            with self.subTest(free=free), self.disk(free):
                self.assertEqual(
                    self.environment_run("alpha"), 0, self.stderr.getvalue()
                )
                self.assertEqual(self.releases.installed["zed"], ("1.1.0", 1))
                self.assertEqual(self.stderr.getvalue().count(self.SMALL), warnings)

    def test_identity_comes_before_the_components_it_may_register(self):
        identity = {"requires": {}, "accepts": {}, "identity": "zed"}
        for name in ("alpha", "zed"):
            self.releases.add(name, "1.0.0", identity)
        self.place("prod1", "components: [alpha, zed]\n")
        self.assertEqual(self.environment_run(), 0, self.stderr.getvalue())
        installs = [
            name for name, command in self.releases.calls if command[0] == "install"
        ]
        self.assertEqual(installs, ["zed", "alpha"])
