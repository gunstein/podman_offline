"""Host preparation, the tools RPM and <product>-admin.

Host preparation has direct filesystem tests. RPM integration tests are
skipped where rpmbuild is not installed. The release and tools RPMs are
built for real and read with real rpm -qp; FakeHost stands in for everything that
reads or changes the host: the RPM database (a set of installed RPM files),
dnf, SELinux, systemd, sudo, prepare-host.sh and setpriv. The credential
writer runs for real as the test user, and dnf remove runs the package's real
%preun erase guard against the test's /run.
"""

import base64
import contextlib
import copy
import errno
import grp
import io
import itertools
import json
import os
import pwd
import resource
import shutil
import stat
import subprocess
import sys
import tempfile
import time
import typing
import unittest
from pathlib import Path
from unittest import mock

import bundle
import rpms
import yaml

from helpers.product_fixture import WORKER, ProductFixture

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "tools"))
import admin  # pyright: ignore[reportMissingImports] - tools/ is added above
import host  # pyright: ignore[reportMissingImports] - tools/ is added above
import removal_check  # pyright: ignore[reportMissingImports] - tools/ is added above
import runtime  # pyright: ignore[reportMissingImports] - tools/ is added above

from helpers.release_names import CONTENT, package_name, without_content
from helpers.version_fixture import write_version

# The real function: ProductFixture replaces subprocess.run with a recorder.
RUN = subprocess.run
ACCOUNT = pwd.struct_passwd(
    ("operator-a", "x", 1000, 1000, "", "/home/operator-a", "/bin/bash")
)
RELEASES = "/var/lib/cedar/releases"


def real(arguments, stdin=None):
    return RUN(
        arguments,
        input=stdin,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        universal_newlines=True,
        check=False,
    )


class Restarted(Exception):
    """os.execv of the new tools; the test checks its arguments."""


class FakeHost:
    """The host as admin.py sees it through its commands."""

    def __init__(self, root, build_command):
        self.build_command = build_command  # Podman for bundle builds
        self.lib = root / "var-lib"
        self.run = root / "run"
        self.run.mkdir()
        self.rpmdb = root / "rpmdb"
        self.rpmdb.mkdir()
        self.installed = {}  # package name -> installed RPM file
        self.extra_installed = []  # rpm -qa lines of packages without a file
        self.damaged = set()
        self.authorization_modes = []  # erase-authorization's mode at each guard
        self.selinux = "Enforcing"
        self.rpm_plugin = True  # rpm-plugin-fapolicyd is installed
        self.missing = set()  # executables that are not installed
        self.inactive = set()  # services that do not run
        self.journal = "#Storage=auto\n"  # journald's settings
        self.test_failure = None  # exit status when test itself cannot run
        self.sudo = "User {} is not allowed to run sudo on lab."
        self.trusted = True
        self.prepare_status = 0
        self.transactions = []
        self.prepared = []
        self.trust_runs = []
        self.read_checks = []  # test -r as the account
        # deploy.sh status --json: a report, raw text, or None for a failing status.
        self.status = None  # type: dict | str | None
        self.status_exit = 1  # type: int | None
        self.status_runs = []
        # stderr of one failing dnf remove
        self.remove_failure = None  # type: str | None
        # removal_check.py's answer instead of its real checks: (exit, stdout, stderr)
        self.check_answer = None  # type: tuple | None
        self.check_runs = []
        self.needed = ""  # what rpm -e --test says about packages needing these

    def install(self, path):
        name = real(["rpm", "-qp", "--queryformat", "%{NAME}", str(path)]).stdout
        target = self.rpmdb / Path(path).name
        shutil.copyfile(str(path), str(target))
        self.installed[name] = target
        self.damaged.discard(name)

    def command(self, arguments, **kwargs):
        args = list(map(str, arguments))
        stdin = kwargs.get("input")

        def done(stdout="", status=0, stderr=""):
            return subprocess.CompletedProcess(args, status, stdout, stderr)

        if args[0] in self.missing:
            raise AssertionError("Started a missing program: " + args[0])
        if args[0] in ("podman", "skopeo"):
            return self.build_command(arguments, **kwargs)
        if args[0] == "rpmbuild" or args[:2] == ["rpm", "-qp"]:
            return RUN(arguments, **kwargs)
        if args[:2] == ["rpm", "-qa"]:
            lines = [
                real(["rpm", "-qp", "--queryformat", args[3], str(path)]).stdout
                for path in self.installed.values()
            ]
            return done("".join(lines + self.extra_installed))
        if args[:3] == ["rpm", "-q", "--dump"]:
            return real(["rpm", "-qp", "--dump", str(self.installed[args[3]])])
        if args[:3] == ["rpm", "-q", "--queryformat"]:
            return real(["rpm", "-qp", *args[2:4], str(self.installed[args[4]])])
        if args[:2] == ["rpm", "-V"]:
            return done(status=1 if args[2] in self.damaged else 0)
        if args[:3] == ["rpm", "-e", "--test"]:
            return done(status=1 if self.needed else 0, stderr=self.needed)
        if args == ["rpm", "-q", "rpm-plugin-fapolicyd"]:
            if not self.rpm_plugin:
                return done("package rpm-plugin-fapolicyd is not installed\n", 1)
            return done("rpm-plugin-fapolicyd-1.3.3-1.el9.x86_64\n")
        if args[: len(admin.DNF)] == admin.DNF:
            operation, files = args[len(admin.DNF)], args[len(admin.DNF) + 1 :]
            self.transactions.append((operation, [Path(f).name for f in files]))
            if operation == "remove":
                return self.remove(files, done)
            for path in files:
                self.install(path)
            return done()
        if args == ["getenforce"]:
            return done(self.selinux + "\n")
        if args[:2] == ["systemctl", "is-active"]:
            if args[2] in self.inactive:
                return done("inactive\n", 3)
            return done("active\n")
        if args[:2] == ["systemd-analyze", "cat-config"]:
            if isinstance(self.journal, Exception):
                raise self.journal
            return done("# /etc/systemd/journald.conf\n[Journal]\n" + self.journal)
        if args[:3] == ["sudo", "-n", "-l"]:
            return done(self.sudo.format(args[-1]) + "\n")
        if args[0] in ("systemd-tmpfiles", "journalctl"):
            return done()
        if args[0] == "bash" and args[1].endswith("scripts/prepare-host.sh"):
            self.prepared.append(args[2:])
            if self.prepare_status == 0:
                for name in ("state", "incoming"):
                    (self.lib / "cedar" / name).mkdir(parents=True, exist_ok=True)
            return done(status=self.prepare_status)
        if args[0] == "setpriv":
            rest = args[args.index("--") + 1 :]
            if "systemd-run" in rest:
                self.check_runs.append(args)
                if self.check_answer:
                    status, out, err = self.check_answer
                    return done(out, status, err)
                out, err = io.StringIO(), io.StringIO()
                with contextlib.redirect_stdout(out), contextlib.redirect_stderr(
                    err
                ), mock.patch.object(sys, "argv", rest[-2:]):
                    status = removal_check.main()
                return done(out.getvalue(), status, err.getvalue())
            if rest[-1].endswith("removal_check.py"):
                out, err = io.StringIO(), io.StringIO()
                with contextlib.redirect_stdout(out), contextlib.redirect_stderr(
                    err
                ), mock.patch.object(sys, "argv", rest[-1:]):
                    status = removal_check.main()
                return done(out.getvalue(), status, err.getvalue())
            if rest[-2:] == ["status", "--json"]:
                self.status_runs.append(args)
                if self.status is None:
                    return done(status=1, stderr="ERROR: Missing bootstrap file\n")
                text = (
                    self.status
                    if isinstance(self.status, str)
                    else json.dumps(self.status)
                )
                # None stands for run_bounded's time limit or output cap.
                return done(text + "\n", status=typing.cast(int, self.status_exit))
            if rest[-1] == "--help":
                self.trust_runs.append(args)
                if self.trusted:
                    return done("Usage: ./deploy.sh ...\n")
                return done(status=1, stderr="PermissionError: [Errno 1] denied")
            if rest[0] == "test":
                # The tests may run as root, who can read everything.
                self.read_checks.append(args)
                if self.test_failure:
                    return done("", self.test_failure, "setpriv: failed to execute\n")
                if rest[1] != "-r" or len(rest) != 3:
                    raise AssertionError("Not a check of read access: " + str(rest))
                mode = os.stat(rest[2]).st_mode
                return done(status=0 if mode & stat.S_IROTH else 1)
            if rest[0] == "python3":
                return real(rest, stdin=stdin)
        raise AssertionError("Unexpected host command: " + str(args))

    def remove(self, names, done):
        """dnf remove: each package's real %preun decides, with this test's /run."""
        if self.remove_failure:
            stderr, self.remove_failure = self.remove_failure, None
            return done(status=1, stderr=stderr)
        for name in names:
            script = real(
                ["rpm", "-qp", "--queryformat", "%{PREUN}", str(self.installed[name])]
            ).stdout
            # The guard requires a root-owned authorization; the test user owns it here.
            owner = '"$(stat -c %u "$auth")" = 0'
            assert owner in script and "/run/cedar/" in script, script
            script = script.replace("/run/cedar", str(self.run / "cedar")).replace(
                owner, f'"$(stat -c %u "$auth")" = {os.getuid()}'
            )
            authorization = self.run / "cedar/erase-authorization"
            if authorization.exists():
                self.authorization_modes.append(
                    stat.S_IMODE(authorization.stat().st_mode)
                )
            guard = real(["sh", "-c", script, "preun", "0"])
            if guard.returncode != 0:
                return done(status=1, stderr=guard.stderr)
        for name in names:
            del self.installed[name]
        return done()


class HostPreparationTests(unittest.TestCase):
    """Exercise the real filesystem writes without building RPMs."""

    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        root = Path(directory.name)
        self.directory = root / "cedar"
        stack = contextlib.ExitStack()
        self.addCleanup(stack.close)
        stack.enter_context(
            mock.patch.multiple(host, ETC=root, TOOLS=root, ROOT_UID=root.stat().st_uid)
        )
        stack.enter_context(
            mock.patch.multiple(
                admin,
                JOURNAL=root / "journal",
                run=mock.Mock(return_value=mock.Mock(returncode=0)),
            )
        )

    def prepare(self):
        admin.prepare_host("cedar", ACCOUNT, 8443)

    def assert_public_host_conf(self):
        self.assertEqual(
            (self.directory.stat().st_uid, stat.S_IMODE(self.directory.stat().st_mode)),
            (host.ROOT_UID, 0o755),
        )
        conf = self.directory / "host.conf"
        self.assertEqual(stat.S_IMODE(conf.stat().st_mode), 0o644)
        self.assertEqual(host.configured_port("cedar"), 8443)

    def test_a_strict_umask_still_gives_the_runtime_account_host_conf(self):
        for mask in (0o077, 0o027):
            with self.subTest(umask=oct(mask)):
                previous = os.umask(mask)
                try:
                    self.prepare()
                    self.assert_public_host_conf()
                    shutil.rmtree(str(self.directory))
                finally:
                    os.umask(previous)

    def test_a_rerun_repairs_a_root_only_directory(self):
        self.addCleanup(os.umask, os.umask(0o077))
        self.directory.mkdir(mode=0o700)
        (self.directory / "host.conf").write_text("HTTPS_PORT=9443\n")
        self.prepare()
        self.assert_public_host_conf()

    def assert_refused(self):
        with self.assertRaises(admin.ToolError) as error:
            self.prepare()
        self.assertEqual(
            str(error.exception),
            f"{self.directory} must be a directory owned by root; "
            "inspect it, then run sudo cedar-admin again",
        )

    def test_a_link_file_or_foreign_directory_is_refused(self):
        elsewhere = self.directory.parent / "elsewhere"
        elsewhere.mkdir()
        elsewhere.chmod(0o700)
        self.directory.symlink_to(elsewhere)
        self.assert_refused()
        self.assertEqual(os.readlink(str(self.directory)), str(elsewhere))
        self.assertEqual(stat.S_IMODE(elsewhere.stat().st_mode), 0o700)
        self.assertEqual(list(elsewhere.iterdir()), [])
        self.directory.unlink()

        self.directory.write_text("not a directory\n")
        before = self.directory.stat()
        self.assert_refused()
        self.assertEqual(self.directory.read_text(), "not a directory\n")
        self.assertEqual(self.directory.stat().st_mode, before.st_mode)
        self.directory.unlink()

        self.directory.mkdir()
        self.directory.chmod(0o700)
        with mock.patch.object(host, "ROOT_UID", host.ROOT_UID + 1):
            self.assert_refused()
        self.assertEqual(stat.S_IMODE(self.directory.stat().st_mode), 0o700)
        self.assertEqual(list(self.directory.iterdir()), [])

    def plant_other(self):
        """A file of someone else's that a planted link points to."""
        other = self.directory.parent / "other"
        other.write_text("keep\n")
        other.chmod(0o600)
        return other

    def assert_other_unchanged(self, other):
        self.assertEqual(other.read_text(), "keep\n")
        self.assertEqual(stat.S_IMODE(other.stat().st_mode), 0o600)

    def test_a_stale_temporary_name_is_removed_without_touching_its_target(self):
        """Never write through a symbolic or hard link left at host.conf.partial."""
        partial = self.directory / "host.conf.partial"
        for kind in ("symbolic link", "hard link", "file"):
            with self.subTest(kind=kind):
                self.directory.mkdir()
                self.directory.chmod(0o755)
                other = self.plant_other()
                if kind == "symbolic link":
                    partial.symlink_to(other)
                elif kind == "hard link":
                    os.link(str(other), str(partial))
                else:
                    partial.write_text("HTTPS_PORT=1\n")
                self.prepare()
                self.assert_public_host_conf()
                conf = self.directory / "host.conf"
                self.assertTrue(stat.S_ISREG(conf.lstat().st_mode))
                self.assertEqual(conf.stat().st_nlink, 1)
                self.assertFalse(partial.exists() or partial.is_symlink())
                self.assert_other_unchanged(other)
                shutil.rmtree(str(self.directory))
                other.unlink()

    def test_a_directory_at_the_temporary_name_stops_the_command(self):
        partial = self.directory / "host.conf.partial"
        (partial / "inside").mkdir(parents=True)
        with self.assertRaises(admin.ToolError) as error:
            self.prepare()
        self.assertEqual(
            str(error.exception),
            f"{partial} is a directory; inspect it, then run sudo cedar-admin again",
        )
        self.assertEqual([p.name for p in partial.iterdir()], ["inside"])
        self.assertFalse((self.directory / "host.conf").exists())

    def test_a_linked_host_conf_is_replaced_not_followed(self):
        """The write never follows it; the command refuses one earlier (below)."""
        self.directory.mkdir()
        self.directory.chmod(0o755)  # a prepared host, whatever the umask
        other = self.plant_other()
        (self.directory / "host.conf").symlink_to(other)
        self.prepare()
        self.assert_public_host_conf()
        self.assertFalse((self.directory / "host.conf").is_symlink())
        self.assert_other_unchanged(other)

    def test_the_port_is_never_read_through_a_link(self):
        self.directory.mkdir()
        self.directory.chmod(0o755)  # a prepared host, whatever the umask
        other = self.plant_other()
        other.chmod(0o644)
        other.write_text("HTTPS_PORT=9443\n")
        conf = self.directory / "host.conf"
        message = (
            f"{conf} must be a regular file owned by root that only root can write; "
            "the administrator must "
            "inspect and correct it, then run sudo cedar-admin <delivery directory>"
        )
        for plant in (
            lambda: conf.symlink_to(other),
            lambda: conf.symlink_to(self.directory / "missing"),
            conf.mkdir,
        ):
            plant()
            with self.assertRaises(admin.ToolError) as error:
                host.configured_port("cedar")
            self.assertEqual(str(error.exception), message)
            if conf.is_dir() and not conf.is_symlink():
                conf.rmdir()
            else:
                conf.unlink()
        self.assertEqual(other.read_text(), "HTTPS_PORT=9443\n")
        self.assertIsNone(host.configured_port("cedar"))

    def test_the_port_is_read_only_from_a_directory_only_root_writes(self):
        """A linked or writable /etc/<product> is refused; root-only is read."""
        elsewhere = self.directory.parent / "elsewhere"
        elsewhere.mkdir()
        (elsewhere / "host.conf").write_text("HTTPS_PORT=9443\n")
        message = (
            f"{self.directory} must be a directory owned by root that only root "
            "can write in; the administrator must inspect and correct it, then "
            "run sudo cedar-admin <delivery directory>"
        )
        self.directory.symlink_to(elsewhere)
        with self.assertRaises(admin.ToolError) as error:
            host.configured_port("cedar")
        self.assertEqual(str(error.exception), message)
        self.directory.unlink()
        self.directory.write_text("HTTPS_PORT=9443\n")
        self.directory.chmod(0o644)
        with self.assertRaises(admin.ToolError) as error:
            host.configured_port("cedar")
        self.assertEqual(str(error.exception), message)
        self.directory.unlink()
        self.directory.mkdir()
        self.directory.chmod(0o755)  # a prepared host, whatever the umask
        (self.directory / "host.conf").write_text("HTTPS_PORT=8443\n")
        (self.directory / "host.conf").chmod(0o644)
        for mode in (0o775, 0o757):
            self.directory.chmod(mode)
            with self.assertRaises(admin.ToolError) as error:
                host.configured_port("cedar")
            self.assertEqual(str(error.exception), message)
        # A root-only directory, as older tools left it: read, then repaired.
        self.directory.chmod(0o700)
        self.assertEqual(host.configured_port("cedar"), 8443)
        # A FIFO is refused without waiting for a writer.
        (self.directory / "host.conf").unlink()
        os.mkfifo(str(self.directory / "host.conf"))
        with self.assertRaises(admin.ToolError):
            host.configured_port("cedar")

    def test_the_port_is_read_only_from_a_file_only_root_writes(self):
        """Another owner or a writable file is refused, and nothing stays open."""
        self.directory.mkdir()
        self.directory.chmod(0o755)  # a prepared host, whatever the umask
        conf = self.directory / "host.conf"
        conf.write_text("HTTPS_PORT=8443\n")
        conf.chmod(0o644)
        remedy = (
            "the administrator must inspect and correct it, then run "
            "sudo cedar-admin <delivery directory>"
        )
        untrusted = (
            f"{conf} must be a regular file owned by root that only root can "
            f"write; {remedy}"
        )
        directory_message = (
            f"{self.directory} must be a directory owned by root that only root "
            f"can write in; {remedy}"
        )
        open_files = len(os.listdir("/proc/self/fd"))

        def refused(message):
            with self.assertRaises(admin.ToolError) as error:
                host.configured_port("cedar")
            self.assertEqual(str(error.exception), message)
            self.assertEqual(len(os.listdir("/proc/self/fd")), open_files)

        # Another owner of the directory, or of the file only.
        with mock.patch.object(host, "ROOT_UID", host.ROOT_UID + 1):
            refused(directory_message)
        real_fstat = os.fstat

        def foreign(descriptor):
            info = list(real_fstat(descriptor))
            info[stat.ST_UID] = host.ROOT_UID + 1
            return os.stat_result(info)

        with mock.patch.object(host.os, "fstat", foreign):
            refused(untrusted)
        # A file others can write, also through a hard link to it.
        for mode in (0o664, 0o646):
            conf.chmod(mode)
            refused(untrusted)
        conf.chmod(0o600)
        self.assertEqual(host.configured_port("cedar"), 8443)
        conf.write_bytes(b"HTTPS_PORT=8443\n\xff\n")
        refused(f"{conf} is not valid UTF-8; {remedy}")
        # A failure after the open closes the descriptor too.
        with mock.patch.object(host.os, "fstat", side_effect=OSError("fstat")):
            with self.assertRaises(OSError):
                host.configured_port("cedar")
        self.assertEqual(len(os.listdir("/proc/self/fd")), open_files)

    def test_the_port_read_has_the_range_of_the_asked_port(self):
        """1024-65535: a hand-edited port outside it is refused."""
        self.directory.mkdir()
        self.directory.chmod(0o755)  # a prepared host, whatever the umask
        conf = self.directory / "host.conf"
        for port in ("1024", "8443", "65535"):
            conf.write_text(f"HTTPS_PORT={port}\n")
            conf.chmod(0o644)
            self.assertEqual(host.configured_port("cedar"), int(port))
        for port in ("0", "80", "1023", "65536", "99999", "9" * 5000):
            conf.write_text(f"HTTPS_PORT={port}\n")
            with self.assertRaises(admin.ToolError) as error:
                host.configured_port("cedar")
            self.assertEqual(
                str(error.exception),
                f"{conf} must have an HTTPS_PORT from 1024 to 65535; the administrator "
                "must inspect and correct it, then run sudo cedar-admin "
                "<delivery directory>",
            )

    def test_a_link_planted_while_the_file_is_created_is_never_opened(self):
        """Exclusive creation: another run's object at the name is refused."""
        self.directory.mkdir()
        self.directory.chmod(0o755)  # a prepared host, whatever the umask
        other = self.plant_other()
        partial = self.directory / "host.conf.partial"
        real_open = os.open

        def planted_first(path, flags, mode=0o777, **kwargs):
            if path == str(partial):
                partial.symlink_to(other)
            return real_open(path, flags, mode, **kwargs)

        with mock.patch.object(admin.os, "open", planted_first):
            with self.assertRaises(FileExistsError):
                self.prepare()
        self.assert_other_unchanged(other)
        self.assertFalse((self.directory / "host.conf").exists())
        # The next run removes the link and completes.
        self.prepare()
        self.assert_public_host_conf()
        self.assert_other_unchanged(other)

    def test_an_interrupted_write_keeps_the_published_file_and_a_repeat_completes(self):
        self.prepare()
        conf = self.directory / "host.conf"
        published = conf.read_text()
        with mock.patch.object(admin.os, "replace", side_effect=KeyboardInterrupt):
            with self.assertRaises(KeyboardInterrupt):
                admin.prepare_host("cedar", ACCOUNT, 9443)
        self.assertEqual(conf.read_text(), published)
        self.assertIn(
            "HTTPS_PORT=9443", (self.directory / "host.conf.partial").read_text()
        )
        self.prepare()
        self.assertEqual(conf.read_text(), published)
        self.assertFalse((self.directory / "host.conf.partial").exists())

    def test_the_mode_is_given_explicitly(self):
        self.addCleanup(os.umask, os.umask(0))
        self.directory.mkdir()
        self.directory.chmod(0o755)  # a prepared host, whatever the umask
        admin.publish("cedar", self.directory / "record", "text\n", 0o600)
        self.assertEqual(
            stat.S_IMODE((self.directory / "record").stat().st_mode), 0o600
        )


@unittest.skipUnless(shutil.which("rpmbuild"), "rpmbuild is not installed")
class AdminFixture(ProductFixture):
    def setUp(self):
        super().setUp()
        self.product_name = "cedar"
        product: dict = copy.deepcopy(WORKER)
        product["worker"]["files"] = {"notes.txt": "public\n"}
        self.write_product(product, version="1.2.3")
        self.host = FakeHost(self.root, self.host_command)
        self.process.side_effect = self.host.command
        self.release_rpm, self.tools_rpm = self.build_rpms()
        self.older = package_name(self.release_rpm)
        self.delivery = self.root / "mnt"
        self.delivery.mkdir()
        for path in (self.release_rpm, self.tools_rpm):
            shutil.copyfile(str(path), str(self.delivery / path.name))
        # The administrator installed the tools from the medium (bootstrap).
        self.host.install(self.tools_rpm)

        (self.root / "etc").mkdir()
        tools = self.root / "tools"
        tools.mkdir()
        (tools / "bundle.yaml").write_text("product: cedar\n")
        (self.root / "os-release").write_text('ID="ol"\nVERSION_ID="9.6"\n')
        self.fapolicyd = self.root / "fapolicyd.conf"
        self.fapolicyd.write_text("trust = rpmdb,file\nsubj_cache_size = 16381\n")
        self.stack.enter_context(
            mock.patch.multiple(
                host,
                TOOLS=tools,
                LIB=self.host.lib,
                ETC=self.root / "etc",
                VAR_TMP=self.root,
                # The test's own account stands in for root as the owner.
                ROOT_UID=self.root.stat().st_uid,
            )
        )
        self.resolv_conf = self.root / "resolv.conf"
        self.resolv_conf.write_text("")  # empty, as on a server without DNS
        self.resolv_conf.chmod(0o644)
        self.listening()
        self.stack.enter_context(
            mock.patch.multiple(
                admin,
                RESOLV_CONF=self.resolv_conf,
                TCP_SOCKETS=(self.root / "tcp", self.root / "tcp6"),
                JOURNAL=self.root / "journal",
                OS_RELEASE=self.root / "os-release",
                FAPOLICYD_CONF=self.fapolicyd,
                TRUST_WAIT=0,
                RUN=self.host.run,
                # The fake host answers every command; run_bounded has its own tests.
                run_bounded=lambda command, seconds, limit=0: self.host.command(
                    command
                ),
            )
        )
        self.euid.return_value = 0

        def getpwnam(name):
            if name != ACCOUNT.pw_name:
                raise KeyError(name)
            return ACCOUNT

        for target, name, value in (
            (admin.pwd, "getpwnam", mock.Mock(side_effect=getpwnam)),
            (admin.pwd, "getpwuid", mock.Mock(return_value=ACCOUNT)),
            (admin.os, "getgrouplist", mock.Mock(return_value=[1000])),
            (admin.grp, "getgrgid", mock.Mock(return_value=grp.struct_group(
                ("operator-a", "x", 1000, [])))),
            (admin.shutil, "which", self.which),
            (admin.os, "execv", mock.Mock(side_effect=Restarted)),
        ):  # fmt: skip
            self.stack.enter_context(mock.patch.object(target, name, value))

    def listening(self, *sockets, name="tcp"):
        """The kernel's table: (address and port in hex, state, UID) per socket."""
        lines = ["  sl  local_address rem_address   st tx_queue rx_queue tr tm->when"]
        lines += [
            f"   {n}: {local} 00000000:0000 {state} 00000000:00000000 00:00000000 "
            f"00000000  {uid}        0 20000 1 0000000000000000 100 0 0 10 0"
            for n, (local, state, uid) in enumerate(sockets)
        ]
        (self.root / name).write_text("\n".join(lines) + "\n")

    def build_rpms(self, build=1, versions=None):
        """./build-bundle.sh with the real rpmbuild: (release RPM, tools RPM)."""
        (release,) = bundle.build(build=build, versions=versions, git_hash="abc1234")
        (tools,) = set((self.source / "dist/delivery").iterdir()) - {
            self.source / "dist/delivery" / release.name
        }
        return release, tools

    def which(self, name):
        return None if name in self.host.missing else "/usr/bin/" + name

    def admin(self, *arguments):
        self.stdout.seek(0)
        self.stdout.truncate()
        self.stderr.seek(0)
        self.stderr.truncate()
        return admin.main([str(argument) for argument in arguments])

    def first_install(self):
        self.assertEqual(
            self.admin(self.delivery, "--user", "operator-a", "--port", "8443"),
            0,
            self.stderr.getvalue(),
        )


class AdminInstallTests(AdminFixture):
    def test_ctrl_c_names_the_next_action_without_a_traceback(self):
        with mock.patch.object(
            admin, "install", side_effect=KeyboardInterrupt
        ), mock.patch.object(admin.output, "audit") as audit:
            self.assertEqual(self.admin(self.delivery), 130)
        self.assertEqual(
            self.stderr.getvalue(),
            "ERROR: Interrupted; run the same command again to continue\n",
        )
        self.assertTrue(audit.call_args_list[-1][0][0].endswith(": interrupted"))

    def test_first_installation_then_an_unchanged_repeat(self):
        self.first_install()
        self.assertEqual(
            self.host.transactions,
            [("install", [self.release_rpm.name])],
        )
        self.assertEqual(
            self.host.prepared, [["--port", "8443", "--user", "operator-a"]]
        )
        conf = self.root / "etc/cedar/host.conf"
        self.assertIn("\nHTTPS_PORT=8443\n", conf.read_text())
        self.assertEqual(stat.S_IMODE(conf.stat().st_mode), 0o644)
        self.assertTrue((self.root / "journal").is_dir())
        (run,) = self.host.trust_runs
        self.assertEqual(
            run[:9],
            ["setpriv", "--reuid=1000", "--regid=1000", "--clear-groups",
             "--inh-caps=-all", "--ambient-caps=-all", "--bounding-set=-all",
             "--no-new-privs", "--"],
        )  # fmt: skip
        self.assertEqual(run[-2:], [f"{RELEASES}/{self.older}/deploy.sh", "--help"])
        self.assertIn(f"[OK] operator-a can run {self.older}", self.stdout.getvalue())
        # The line the production manual shows (test_manual).
        self.assertIn(
            "[OK] next: log in as operator-a (at the console, or ssh "
            "operator-a@<server>) and run cedar\n",
            self.stdout.getvalue(),
        )
        self.assertTrue(
            self.stdout.getvalue().endswith("PASS: cedar-admin completed\n")
        )
        # The repeat takes the account and port from the host and installs nothing.
        self.assertEqual(self.admin(self.delivery), 0, self.stderr.getvalue())
        self.assertEqual(len(self.host.transactions), 1)
        self.assertIn(
            f"[OK] {self.older} 1.2.3 build 1 is installed",
            self.stdout.getvalue(),
        )
        self.assertEqual(
            self.host.prepared[-1], ["--port", "8443", "--user", "operator-a"]
        )

    def test_decisions_and_the_transaction_use_the_private_copy(self):
        """A delivery changed after the copy cannot reach dnf (the copy boundary)."""
        original = (self.delivery / self.release_rpm.name).read_bytes()
        command = self.host.command

        def replace_after_copy(arguments, **kwargs):
            result = command(arguments, **kwargs)
            words = list(map(str, arguments))
            if (
                words[:2] == ["rpm", "-qp"]
                and words[-1].endswith(self.release_rpm.name)
                and (str(self.delivery) not in words[-1])
            ):
                (self.delivery / self.release_rpm.name).write_bytes(
                    b"replaced after the copy"
                )
            return result

        self.process.side_effect = replace_after_copy
        self.first_install()
        self.assertIn(
            self.older,
            self.host.installed,
            "dnf did not install the original private-copy package",
        )
        self.assertEqual(self.host.installed[self.older].read_bytes(), original)
        self.assertEqual(
            (self.delivery / self.release_rpm.name).read_bytes(),
            b"replaced after the copy",
        )

    def test_the_tools_have_one_exact_path_beside_a_component_named_like_them(self):
        """The administrator types this path; a pattern could match a release."""
        product = {"tools-api": copy.deepcopy(WORKER["worker"])}
        shutil.rmtree(str(self.source / "components"))
        self.write_product(product, version="1.2.3")
        delivery = self.source / "dist/delivery"
        archive = self.source / "dist/rpm"
        version = (self.source / "tools/VERSION").read_text().strip()
        archived = archive / f"cedar-tools-{version}-1.noarch.rpm"
        (release,) = bundle.build(git_hash="abc1234")
        self.assertEqual(
            sorted(without_content(path.name) for path in delivery.iterdir()),
            ["cedar-tools-api-1.2.3-1-1.2.3-1.noarch.rpm", "cedar-tools.rpm"],
        )
        tools = delivery / "cedar-tools.rpm"
        self.assertFalse(tools.is_symlink())
        self.assertEqual(tools.read_bytes(), archived.read_bytes())
        names = [
            real(["rpm", "-qp", "--queryformat", "%{NAME}", str(path)]).stdout
            for path in (tools, delivery / release.name)
        ]
        self.assertEqual(names, ["cedar-tools", package_name(release)])
        # The tools alone get the same path; the build still names the archive.
        self.assertEqual(bundle.build_tools(), [archived])
        self.assertEqual([path.name for path in delivery.iterdir()], [tools.name])
        self.assertEqual(tools.read_bytes(), archived.read_bytes())

    def test_the_copied_delivery_is_installed_from_its_own_directory(self):
        """The administrator stands in the copy and types a dot."""
        copied = self.root / "delivery from supplier"
        shutil.copytree(str(self.delivery), str(copied))
        here = os.getcwd()
        self.addCleanup(os.chdir, here)
        os.chdir(str(copied))
        answers = ("--user", "operator-a", "--port", "8443")
        self.assertEqual(self.admin(".", *answers), 0, self.stderr.getvalue())
        self.assertEqual(self.host.transactions, [("install", [self.release_rpm.name])])
        self.assertEqual(self.admin("."), 0, self.stderr.getvalue())
        self.assertEqual(len(self.host.transactions), 1)

    def test_newer_tools_restart_in_the_same_copied_directory(self):
        (self.source / "tools/VERSION").write_text("9.9.9\n")
        release, tools = self.build_rpms(build=2)
        copied = self.root / "delivery from supplier"
        copied.mkdir()
        for path in (release, tools):
            shutil.copyfile(str(path), str(copied / path.name))
        here = os.getcwd()
        self.addCleanup(os.chdir, here)
        os.chdir(str(copied))
        with self.assertRaises(Restarted):
            self.admin(".", "--user", "operator-a", "--port", "8443", "--verbose")
        self.assertEqual(self.host.transactions, [("install", ["cedar-tools.rpm"])])
        (command, argv), _ = admin.os.execv.call_args
        self.assertEqual(command, argv[0])
        self.assertEqual(
            argv[1:],
            [".", "--user", "operator-a", "--port", "8443", "--verbose"],
        )
        self.assertEqual(os.getcwd(), str(copied))
        # The new process continues with the release only.
        self.assertEqual(self.admin(*argv[1:]), 0, self.stderr.getvalue())
        self.assertEqual(self.host.transactions[1:], [("install", [release.name])])

    def test_an_interruption_at_any_point_is_completed_by_the_same_command(self):
        """Each point in a run that upgrades the tools first, then a clean repeat."""
        old_tools = self.tools_rpm
        kept = self.root / "old-tools.rpm"
        shutil.copyfile(str(old_tools), str(kept))
        (self.source / "tools/VERSION").write_text("9.9.9\n")
        release, tools = self.build_rpms(build=2)
        delivery = self.root / "newer"
        delivery.mkdir()
        for path in (release, tools):
            shutil.copyfile(str(path), str(delivery / path.name))
        arguments = (delivery, "--user", "operator-a", "--port", "8443")
        steps = {
            "tools": lambda args: args[-1].endswith(tools.name) and "install" in args,
            "release": lambda args: (
                args[-1].endswith(release.name) and "install" in args
            ),
            "host": lambda args: args[1:] and args[1].endswith("prepare-host.sh"),
        }
        host_conf = self.root / "etc/cedar/host.conf"

        def complete():
            """The same command in new processes until it ends."""
            try:
                return self.admin(*arguments)
            except Restarted:
                return self.admin(*arguments)

        for step, committed in (
            ("tools", False),
            ("tools", True),
            ("release", False),
            ("release", True),
            ("host", False),
            ("host", True),
        ):
            with self.subTest(step=step, committed=committed):
                self.host.installed.clear()
                self.host.transactions.clear()
                self.host.install(kept)
                shutil.rmtree(str(self.root / "etc/cedar"), ignore_errors=True)
                pending = [step]

                def command(
                    given, *, step=step, committed=committed, pending=pending, **options
                ):
                    stop = pending and steps[step](list(map(str, given)))
                    if stop:
                        pending.clear()
                        if not committed:
                            raise KeyboardInterrupt
                    result = self.host.command(given, **options)
                    if stop:
                        raise KeyboardInterrupt
                    return result

                self.process.side_effect = command
                self.assertEqual(complete(), 130, self.stderr.getvalue())
                self.assertEqual(pending, [])
                self.assertFalse(host_conf.exists())
                self.assertEqual(complete(), 0, self.stderr.getvalue())
                self.assertTrue(host_conf.exists())
                # Finished work was not repeated: each package once.
                once = [("install", [tools.name]), ("install", [release.name])]
                self.assertEqual(self.host.transactions, once)
                self.assertEqual(complete(), 0, self.stderr.getvalue())
                self.assertEqual(self.host.transactions, once)

    def test_first_run_asks_for_the_account_and_port(self):
        terminal = mock.Mock(isatty=mock.Mock(return_value=True))
        with mock.patch.object(admin.sys, "stdin", terminal), mock.patch(
            "builtins.input", side_effect=["operator-a", ""]
        ) as asked:
            self.assertEqual(self.admin(self.delivery), 0, self.stderr.getvalue())
        self.assertEqual(
            [call[0][0] for call in asked.call_args_list],
            [
                "Runtime account (an existing login account without sudo): ",
                "HTTPS port [8443]: ",
            ],
        )
        self.assertEqual(
            self.host.prepared, [["--port", "8443", "--user", "operator-a"]]
        )

    def test_without_a_terminal_the_missing_option_is_named(self):
        with mock.patch.object(admin.sys, "stdin", mock.Mock(isatty=lambda: False)):
            self.assertEqual(self.admin(self.delivery, "--port", "8443"), 1)
        self.assertIn(
            "ERROR: Give --user; there is no terminal", self.stderr.getvalue()
        )
        self.assertEqual(self.host.transactions, [])

    def test_the_account_and_port_are_not_changed_after_preparation(self):
        self.first_install()
        self.assertEqual(self.admin(self.delivery, "--port", "9443"), 1)
        self.assertIn("uses HTTPS port 8443 on this host", self.stderr.getvalue())
        self.assertEqual(self.admin(self.delivery, "--user", "operator-b"), 1)
        self.assertIn("runs as operator-a on this host", self.stderr.getvalue())

    def test_preflight_names_every_problem_before_any_change(self):
        self.host.selinux = "Permissive"
        self.host.sudo = "User {} may run the following commands on lab:\n    (ALL) ALL"
        self.fapolicyd.write_text("trust = file\nsubj_cache_size = 1549\n")
        self.assertEqual(
            self.admin(self.delivery, "--user", "operator-a", "--port", "8443"), 1
        )
        errors = self.stderr.getvalue()
        for expected in (
            "ERROR: Preflight stopped before any component or server setting was changed:",
            "- SELinux is Permissive; the system administrator sets it to Enforcing",
            "- fapolicyd does not trust the RPM database (trust = file",
            "- operator-a may use sudo",
        ):
            self.assertIn(expected, errors)
        self.assertEqual((self.host.transactions, self.host.prepared), ([], []))
        self.assertFalse((self.root / "journal").exists())

    def preflight_stop(self):
        """The lines of a stop that changed nothing."""
        self.assertEqual(
            self.admin(self.delivery, "--user", "operator-a", "--port", "8443"), 1
        )
        self.assertEqual((self.host.transactions, self.host.prepared), ([], []))
        self.assertFalse((self.root / "journal").exists())
        heading, *lines = self.stderr.getvalue().splitlines()
        self.assertIn("ERROR: Preflight stopped before any component", heading)
        return lines

    def assert_starts(self, lines, expected):
        """Exactly these lines, in this order, each by its beginning."""
        self.assertEqual(
            [line[: len(start)] for line, start in zip(lines, expected)], expected
        )
        self.assertEqual(len(lines), len(expected), lines)

    LATER = "- Checks that need a missing package were skipped; install the packages"

    def test_a_missing_package_does_not_hide_the_other_problems(self):
        self.host.missing = {"semanage"}
        self.host.selinux = "Permissive"
        self.host.inactive = {"firewalld", "fapolicyd"}
        self.fapolicyd.write_text("subj_cache_size = 4099\n")
        self.resolv_conf.unlink()
        self.host.journal = "Storage=volatile\n"
        self.host.sudo = "User {} may run the following commands on lab:\n    (ALL) ALL"
        self.assert_starts(
            self.preflight_stop(),
            [
                "- semanage is missing; install the OL9 package policycoreutils-python",
                "- SELinux is Permissive",
                "- firewalld is inactive",
                "- fapolicyd is inactive",
                "- Set subj_cache_size = 16381",
                f"- {self.resolv_conf} is missing",
                "- journald has Storage=volatile",
                "- operator-a may use sudo",
                self.LATER,
            ],
        )

    def test_missing_fapolicyd_is_named_once_among_the_other_problems(self):
        """Not also as a service to start, or as an error about its settings file."""
        self.host.missing = {"fapolicyd", "podman"}
        self.host.rpm_plugin = False
        self.host.inactive = {"fapolicyd", "firewalld"}
        self.fapolicyd.unlink()
        self.resolv_conf.unlink()
        self.assert_starts(
            self.preflight_stop(),
            [
                "- fapolicyd is missing; install the OL9 package fapolicyd",
                "- podman is missing; install the OL9 package podman",
                "- rpm-plugin-fapolicyd is missing; install this",
                "- firewalld is inactive",
                f"- {self.resolv_conf} is missing",
                self.LATER,
            ],
        )

    def test_checks_without_their_programs_are_skipped(self):
        """FakeHost refuses to start a missing program."""
        self.host.selinux = "Permissive"
        self.host.inactive = {"fapolicyd", "firewalld"}
        for name in admin.REQUIRED:
            if name in ("rpm", "dnf"):  # the tools RPM needs them itself
                continue
            with self.subTest(name):
                self.host.missing = {name}
                lines = self.preflight_stop()
                self.assertIn(f"- {name} is missing", lines[0])
                self.assertEqual(
                    "- SELinux is Permissive" in "\n".join(lines), name != "getenforce"
                )
                for service, package in (
                    ("firewalld", "firewall-cmd"),
                    ("fapolicyd", "fapolicyd"),
                ):
                    self.assertEqual(
                        f"- {service} is inactive" in "\n".join(lines),
                        name not in (package, "systemctl"),
                    )

    def test_the_part_of_a_check_without_the_missing_program_is_done(self):
        """An unknown account and a missing file are found without sudo and setpriv."""
        self.host.missing = {"sudo", "setpriv"}
        self.resolv_conf.unlink()
        with mock.patch.object(admin.pwd, "getpwnam", side_effect=KeyError):
            lines = self.preflight_stop()
        self.assert_starts(
            lines,
            [
                "- setpriv is missing",
                "- sudo is missing",
                f"- {self.resolv_conf} is missing",
                "- Account operator-a does not exist",
                self.LATER,
            ],
        )
        self.resolv_conf.write_text("")
        self.assert_starts(
            self.preflight_stop(),
            ["- setpriv is missing", "- sudo is missing", self.LATER],
        )

    def test_unreadable_settings_do_not_hide_the_other_problems(self):
        self.host.missing = {"semanage"}
        self.host.journal = UnicodeDecodeError("utf-8", b"\xf8", 0, 1, "invalid")
        self.fapolicyd.write_bytes(b"# st\xf8rrelse\nsubj_cache_size = 4099\n")
        journal = "- journald's settings are not valid UTF-8; the system administrator"
        self.assert_starts(
            self.preflight_stop(),
            [
                "- semanage is missing",
                "- Set subj_cache_size = 16381",
                journal,
                self.LATER,
            ],
        )
        self.fapolicyd.unlink()
        self.assert_starts(
            self.preflight_stop(),
            [
                "- semanage is missing",
                f"- {self.fapolicyd} cannot be read (No such file or directory); the sec",
                journal,
                self.LATER,
            ],
        )

    def test_every_problem_of_one_check_is_named(self):
        self.fapolicyd.write_text("trust = file\nsubj_cache_size = 4099\n")
        self.host.journal = "Storage=volatile\nSplitMode=none\n"
        self.host.sudo = "User {} may run the following commands on lab:\n    (ALL) ALL"
        account = pwd.struct_passwd(
            ("operator-a", "x", 990, 990, "", "/home/operator-a", "/sbin/nologin")
        )
        wheel = grp.struct_group(("wheel", "x", 10, []))
        own_problems = [
            "- operator-a has UID 990",
            "- operator-a cannot log in (shell /sbin/nologin)",
            "- operator-a is in the privileged group(s) wheel",
        ]
        with mock.patch.object(
            admin.pwd, "getpwnam", return_value=account
        ), mock.patch.object(admin.grp, "getgrgid", return_value=wheel):
            self.assert_starts(
                self.preflight_stop(),
                [
                    "- fapolicyd does not trust the RPM database",
                    "- Set subj_cache_size = 16381",
                    "- journald has Storage=volatile",
                    "- journald has SplitMode=none",
                    *own_problems,
                    "- operator-a may use sudo",
                ],
            )
            # What a check found stays when its last part cannot run.
            command = self.host.command

            def broken_sudo(arguments, **kwargs):
                if arguments[0] == "sudo":
                    raise OSError("sudo cannot be started")
                return command(arguments, **kwargs)

            self.process.side_effect = broken_sudo
            lines = self.preflight_stop()
        self.assert_starts(lines[-4:], [*own_problems, "- sudo cannot be started"])

    USED = "- HTTPS port 8443 is used by another program"

    EVERY_IPV4 = "00000000:20FB"
    EVERY_IPV6 = "0" * 32 + ":20FB"
    SERVER = "0A0200C0:20FB"  # 192.0.2.10

    def warnings(self):
        """The port and disk warnings, each shown in the preflight and at the end."""
        lines = [
            line
            for line in self.stderr.getvalue().splitlines()
            if "port 8443" in line or "disk" in line
        ]
        half = len(lines) // 2
        self.assertEqual(lines[:half], lines[half:])
        return lines[:half]

    def test_another_program_on_the_port_is_named_among_the_other_problems(self):
        self.host.selinux = "Permissive"
        self.listening((self.EVERY_IPV4, "0A", 990))
        self.assert_starts(
            self.preflight_stop(), ["- SELinux is Permissive", self.USED]
        )
        self.assertIn("sudo ss -ltnp 'sport = :8443'", self.stderr.getvalue())
        self.host.selinux = "Enforcing"
        with mock.patch.object(admin.pwd, "getpwnam", side_effect=KeyError):
            self.assert_starts(
                self.preflight_stop(),
                ["- Account operator-a does not exist", self.USED],
            )
        # Nothing of the product runs on a new server, whoever owns the program.
        self.listening((self.EVERY_IPV4, "0A", 1000))
        self.assert_starts(self.preflight_stop(), [self.USED])
        self.listening()
        self.first_install()

    def test_what_does_not_occupy_the_port_gives_no_warning(self):
        for name, socket in (
            ("another port", ("00000000:20FC", "0A", 990)),
            ("a connection, not a listener", (self.EVERY_IPV4, "01", 990)),
        ):
            with self.subTest(name):
                self.listening(socket)
                self.first_install()
                self.assertEqual(self.warnings(), [])

    def test_the_running_product_does_not_hide_another_program(self):
        self.first_install()
        product = (self.SERVER, "0A", 1000)
        self.listening(product)
        self.first_install()
        self.assertEqual(self.warnings(), [])
        self.listening(product, ("0100007F:20FB", "0A", 0))
        self.first_install()
        (warning,) = self.warnings()
        self.assertIn("another program uses port 8443 on 127.0.0.1 (", warning)
        self.listening(("0100007F:20FB", "0A", 1000), (self.SERVER, "0A", 0))
        self.first_install()
        (warning,) = self.warnings()
        self.assertIn("another program uses port 8443 on 192.0.2.10 (", warning)

    def test_a_program_that_may_be_in_the_way_gives_a_warning(self):
        self.listening()
        for address, place in (
            (self.EVERY_IPV6, "every IPv6 address, and perhaps on IPv4 too"),
            ("B80D0120000000000000000001000000:20FB", "2001:db8::1"),
        ):
            with self.subTest(place):
                self.listening((address, "0A", 0), name="tcp6")
                self.first_install()
                (warning,) = self.warnings()
                self.assertIn(f"uses port 8443 on {place} (", warning)
                # Also below the many lines of the installation.
                self.assertEqual(
                    self.stderr.getvalue().splitlines()[-1],
                    warning,
                )

    def test_a_failed_estimate_does_not_hide_the_problems(self):
        self.host.selinux = "Permissive"
        with mock.patch.object(
            admin.shutil, "disk_usage", side_effect=OSError("no answer")
        ):
            self.assertEqual(
                self.admin(self.delivery, "--user", "operator-a", "--port", "8443"), 1
            )
            errors = self.stderr.getvalue()
            self.assertIn("- SELinux is Permissive", errors)
            self.assertIn("space could not be estimated (no answer)", errors)
            self.host.selinux = "Enforcing"
            self.first_install()

    def test_a_failed_measurement_keeps_the_warning_already_found(self):
        temporary = self.root / "var-tmp"
        temporary.mkdir()
        package = host.Package("new", "1.0.0", 1, "new", self.release_rpm)
        measured = [mock.Mock(free=0), OSError("no answer")]
        with self.own_device(temporary), mock.patch.object(
            host, "VAR_TMP", temporary
        ), mock.patch.object(admin.shutil, "disk_usage", side_effect=measured):
            full, failed = admin.space_warnings("cedar", [package])
        self.assertIn(f"the disk with {self.root} has 0.0 GiB free", full)
        self.assertIn("could not be estimated (no answer)", failed)

    def test_a_refused_account_is_told_the_real_reason(self):
        for uid, gid, reason in (
            (62000, 62000, "- operator-a has UID 62000; 61184 to 65535 are reserved"),
            (1000, 0, "- operator-a has the primary group GID 0 (root)"),
        ):
            account = pwd.struct_passwd(
                ("operator-a", "x", uid, gid, "", "/home/operator-a", "/bin/bash")
            )
            with self.subTest(uid=uid, gid=gid), mock.patch.object(
                admin.pwd, "getpwnam", return_value=account
            ), mock.patch.object(
                admin.os, "getgrouplist", return_value=[gid, 10]
            ), mock.patch.object(
                admin.grp,
                "getgrgid",
                side_effect=lambda gid: grp.struct_group(
                    ({0: "root", 10: "wheel"}.get(gid, "operator-a"), "x", gid, [])
                ),
            ):
                self.assert_starts(
                    self.preflight_stop(),
                    [reason, "- operator-a is in the privileged group(s) wheel;"],
                )

    def size(self):
        """The release's size in bytes once unpacked."""
        query = ["rpm", "-qp", "--queryformat", "%{LONGSIZE}", str(self.release_rpm)]
        return int(real(query).stdout)

    def test_a_small_disk_gives_one_warning_that_counts_shared_space_once(self):
        usage = mock.Mock(return_value=mock.Mock(free=5 * self.size() - 1))
        with mock.patch.object(admin.shutil, "disk_usage", usage):
            self.host.selinux = "Permissive"
            self.assertEqual(
                self.admin(self.delivery, "--user", "operator-a", "--port", "8443"), 1
            )
            errors = self.stderr.getvalue()
            self.assertEqual(errors.count("WARNING: the disk with"), 1, errors)
            self.assertIn("- SELinux is Permissive", errors)
            self.host.selinux = "Enforcing"
            self.first_install()
            self.assertEqual(len(self.warnings()), 1)
            # The packages are installed now, and the estimate is for those that are not.
            self.first_install()
            self.assertNotIn("WARNING: the disk with", self.stderr.getvalue())

    def test_enough_space_gives_no_warning(self):
        usage = mock.Mock(return_value=mock.Mock(free=5 * self.size()))
        with mock.patch.object(admin.shutil, "disk_usage", usage):
            self.first_install()
        self.assertNotIn("WARNING: the disk with", self.stderr.getvalue())

    def own_device(self, directory):
        """directory is on another file system than everything else."""
        path_stat = Path.stat

        def own(path, **options):
            found = path_stat(path, **options)
            if path != directory:
                return found
            return os.stat_result([*found[:2], found.st_dev + 1, *found[3:]])

        return mock.patch.object(Path, "stat", own)

    def test_a_disk_of_its_own_needs_only_its_part(self):
        """/var/tmp needs room for the largest release, the product's disk for its package and its unpacked images."""
        temporary = self.root / "var-tmp"
        temporary.mkdir()
        size = self.size()
        for product_free, temporary_free, named in (
            (4 * size, size, None),
            (4 * size - 1, size, self.root),
            (4 * size, size - 1, temporary),
        ):
            free = {temporary: temporary_free}
            with self.subTest(named=named), self.own_device(
                temporary
            ), mock.patch.object(host, "VAR_TMP", temporary), mock.patch.object(
                admin.shutil,
                "disk_usage",
                side_effect=lambda path, free=free, other=product_free: mock.Mock(
                    free=free.get(Path(path), other)
                ),
            ):
                package = host.Package("new", "1.0.0", 1, "new", self.release_rpm)
                warnings = admin.space_warnings("cedar", [package])
            self.assertEqual(len(warnings), 0 if named is None else 1, warnings)
            if named:
                self.assertIn(f"the disk with {named}", warnings[0])

    def test_a_comment_in_another_encoding_does_not_stop(self):
        self.fapolicyd.write_bytes(b"# st\xf8rrelse\nsubj_cache_size = 16381\n")
        self.first_install()

    def test_a_failed_read_check_is_not_called_an_unreadable_file(self):
        self.host.test_failure = 127
        self.assert_starts(
            self.preflight_stop(),
            ["- Could not check whether operator-a can read"],
        )

    def test_an_unusable_resolv_conf_stops_before_any_change(self):
        """Podman reads it as the account; an empty file, or a link to one, is enough."""
        path, real_file = self.resolv_conf, self.root / "elsewhere"
        real_file.write_text("")
        real_file.chmod(0o644)
        self.host.selinux = "Permissive"
        missing, unreadable = "is missing or not a file", "cannot be read by operator-a"
        for name, make, expected in (
            ("missing", lambda: None, missing),
            ("broken link", lambda: path.symlink_to(self.root / "absent"), missing),
            ("directory", path.mkdir, missing),
            ("unreadable", lambda: path.touch(mode=0o600), unreadable),
        ):
            with self.subTest(name):
                if path.is_dir():
                    path.rmdir()
                elif path.exists() or path.is_symlink():
                    path.unlink()
                make()
                self.assertEqual(
                    self.admin(self.delivery, "--user", "operator-a", "--port", "8443"),
                    1,
                )
                errors = self.stderr.getvalue()
                self.assertIn(f"- {path} {expected}", errors)
                self.assertIn("- SELinux is Permissive", errors)
                self.assertEqual((self.host.transactions, self.host.prepared), ([], []))
        self.assertIn("--reuid=1000", self.host.read_checks[-1])
        path.unlink()
        path.symlink_to(real_file)
        self.host.selinux = "Enforcing"
        self.first_install()

    def test_a_preflight_stop_after_a_tools_upgrade_does_not_deny_it(self):
        """The new tools run the preflight; it may stop where the old one passed."""
        self.host.installed.clear()
        with self.assertRaises(Restarted):
            self.admin(self.delivery, "--user", "operator-a", "--port", "8443")
        self.resolv_conf.unlink()
        self.assertEqual(
            self.admin(self.delivery, "--user", "operator-a", "--port", "8443"), 1
        )
        errors = self.stderr.getvalue()
        self.assertIn("before any component or server setting was changed", errors)
        self.assertEqual(self.host.transactions, [("install", [self.tools_rpm.name])])
        self.resolv_conf.write_text("")
        self.resolv_conf.chmod(0o644)
        self.first_install()

    def test_unknown_account_and_privileged_group_are_refused(self):
        self.assertEqual(
            self.admin(self.delivery, "--user", "nobody-here", "--port", "8443"), 1
        )
        self.assertIn("Account nobody-here does not exist", self.stderr.getvalue())
        wheel = grp.struct_group(("wheel", "x", 10, []))
        with mock.patch.object(admin.grp, "getgrgid", return_value=wheel):
            self.assertEqual(
                self.admin(self.delivery, "--user", "operator-a", "--port", "8443"), 1
            )
        self.assertIn("privileged group(s) wheel", self.stderr.getvalue())

    def test_newer_tools_are_installed_first_and_started_again(self):
        self.host.installed.clear()
        with self.assertRaises(Restarted):
            self.admin(
                self.delivery, "--user", "operator-a", "--port", "8443", "--verbose"
            )
        self.assertEqual(self.host.transactions, [("install", [self.tools_rpm.name])])
        admin.os.execv.assert_called_once_with(
            "/usr/sbin/cedar-admin",
            ["/usr/sbin/cedar-admin", str(self.delivery), "--user", "operator-a",
             "--port", "8443", "--verbose"],
        )  # fmt: skip
        self.assertEqual(self.host.prepared, [])

    def test_same_version_with_other_content_is_refused(self):
        notes = self.source / "components/worker/files/notes.txt"
        notes.write_text("changed without a new build number\n")
        self.other, _ = self.build_rpms()
        self.host.install(self.other)
        self.assertEqual(
            self.admin(self.delivery, "--user", "operator-a", "--port", "8443"), 1
        )
        self.assertIn(
            "worker 1.2.3 build 1 is installed with other content; one "
            "build has one content",
            self.stderr.getvalue(),
        )
        self.assertEqual(self.host.transactions, [])

    def test_newer_tools_alone_are_installed_beside_a_conflicting_release(self):
        """The refused release must not block the tools that can remove it."""
        self.test_same_version_with_other_content_is_refused()
        # Older tools are installed; the delivery directory holds only the newer.
        version = self.source / "tools/VERSION"
        newer = version.read_text()
        version.write_text("0.0.1\n")
        (older,) = bundle.build_tools()
        version.write_text(newer)
        self.host.install(older)
        (self.delivery / self.release_rpm.name).unlink()
        with self.assertRaises(Restarted):
            self.admin(self.delivery, "--user", "operator-a", "--port", "8443")
        self.assertEqual(self.host.transactions, [("install", [self.tools_rpm.name])])
        # The started tools finish the ordinary steps with the release in place.
        self.assertEqual(
            self.admin(self.delivery, "--user", "operator-a", "--port", "8443"),
            0,
            self.stderr.getvalue(),
        )
        self.assertIn(package_name(self.other), self.host.installed)

    def test_a_damaged_identical_package_is_reinstalled(self):
        self.host.install(self.release_rpm)
        self.host.damaged.add(self.older)
        self.first_install()
        self.assertEqual(
            self.host.transactions, [("reinstall", [self.release_rpm.name])]
        )
        self.assertIn("is damaged (rpm -V); reinstalling it", self.stderr.getvalue())

    def test_an_older_release_than_installed_is_refused(self):
        self.host.extra_installed.append(
            "cedar-worker-1.3.0-1-c0c0c0c0c0c0 1.3.0 1 "
            "/var/lib/cedar/releases/cedar-worker-1.3.0-1-c0c0c0c0c0c0\n"
        )
        self.assertEqual(
            self.admin(self.delivery, "--user", "operator-a", "--port", "8443"), 1
        )
        self.assertIn(
            self.release_rpm.name
            + " is older than the installed worker 1.3.0 build 1; "
            "deliver 1.3.0 build 1 or newer",
            self.stderr.getvalue(),
        )
        self.assertEqual(self.host.transactions, [])

    def test_failed_host_preparation_writes_no_host_conf(self):
        self.host.prepare_status = 1
        self.assertEqual(
            self.admin(self.delivery, "--user", "operator-a", "--port", "8443"), 1
        )
        self.assertIn(
            "Host preparation stopped; fix what it names", self.stderr.getvalue()
        )
        self.assertFalse((self.root / "etc/cedar/host.conf").exists())

    def test_a_linked_host_conf_stops_the_command_before_any_change(self):
        self.first_install()
        conf = self.root / "etc/cedar/host.conf"
        other = self.root / "other"
        other.write_text("HTTPS_PORT=8443\n")
        conf.unlink()
        conf.symlink_to(other)
        transactions = list(self.host.transactions)
        self.assertEqual(self.admin(self.delivery), 1)
        self.assertIn(
            f"ERROR: {conf} must be a regular file owned by root that only root can write; "
            "the administrator must "
            "inspect and correct it, then run sudo cedar-admin <delivery directory>",
            self.stderr.getvalue(),
        )
        self.assertEqual(os.readlink(str(conf)), str(other))
        self.assertEqual(other.read_text(), "HTTPS_PORT=8443\n")
        self.assertEqual(self.host.transactions, transactions)

    def test_a_host_conf_port_out_of_range_stops_the_command_before_any_change(self):
        self.first_install()
        conf = self.root / "etc/cedar/host.conf"
        conf.write_text("HTTPS_PORT=80\n")
        transactions = list(self.host.transactions)
        with mock.patch.multiple(
            admin, preflight=mock.DEFAULT, install_packages=mock.DEFAULT
        ) as later:
            self.assertEqual(self.admin(self.delivery), 1)
        later["preflight"].assert_not_called()
        later["install_packages"].assert_not_called()
        self.assertIn(
            f"ERROR: {conf} must have an HTTPS_PORT from 1024 to 65535; the "
            "administrator must inspect and correct it, then run sudo cedar-admin "
            "<delivery directory>",
            self.stderr.getvalue(),
        )
        self.assertEqual(conf.read_text(), "HTTPS_PORT=80\n")
        self.assertEqual(self.host.transactions, transactions)

    def test_an_untrusted_release_stops_with_the_fapolicyd_remedy(self):
        self.host.trusted = False
        self.assertEqual(
            self.admin(self.delivery, "--user", "operator-a", "--port", "8443"), 1
        )
        self.assertIn(
            f"operator-a cannot run {RELEASES}/{self.older}/deploy.sh (PermissionError: [Errno 1] "
            "denied); fapolicyd must trust RPM-installed files",
            self.stderr.getvalue(),
        )

    def test_usage_and_root_errors(self):
        # Credentials go through the main command; the old option is unknown.
        self.assertEqual(self.admin("--credentials", self.delivery), 2)
        self.assertIn("--credentials", self.stderr.getvalue())
        self.assertEqual(self.admin(self.delivery, "--port", "80"), 2)
        self.euid.return_value = 1000
        self.assertEqual(self.admin(self.delivery), 1)
        self.assertIn(
            "ERROR: Run it as administrator: sudo cedar-admin", self.stderr.getvalue()
        )


def report(completed, recorded=None, pending=None, build=1, recorded_build=1):
    """deploy.sh status --json for the worker, as the runtime account would print it."""
    return {
        "product": "cedar",
        "components": [
            {
                "name": "worker",
                "version": completed,
                "build": build if completed else None,
                "recorded_version": recorded or completed or "1.2.3",
                "recorded_build": recorded_build,
                "unit": "cedar-worker.service",
                "complete": completed is not None and pending is None,
                "state": "unavailable",
            }
        ],
        "pending": pending
        and {"operation": "install", "component": pending, "owners": []},
    }


class AdminRetirementTests(AdminFixture):
    """Step 8, retirement: worker 1.2.3 is installed, 1.3.0 delivered."""

    def setUp(self):
        super().setUp()
        self.first_install()
        write_version(self.source / "components/worker", "1.3.0")
        self.newer_rpm, _ = self.build_rpms()
        self.newer = package_name(self.newer_rpm)
        shutil.copyfile(str(self.newer_rpm), str(self.delivery / self.newer_rpm.name))
        self.record = self.host.run / "cedar/erase-authorization"

    def removals(self):
        return [
            names
            for operation, names in self.host.transactions
            if operation == "remove"
        ]

    def installed(self):
        return sorted(self.host.installed)

    def test_an_older_release_is_removed_once_the_newer_one_is_completed(self):
        self.host.status = report("1.2.3")
        self.assertEqual(self.admin(self.delivery), 0, self.stderr.getvalue())
        # The operator's environment file is in state/, which the
        # upgrade and the retirement below never touch.
        environment = self.host.lib / "cedar/state/prod1.yaml"
        environment.write_text("components: [worker]\n")
        self.assertEqual(self.host.transactions[-1], ("install", [self.newer_rpm.name]))
        self.assertIn(
            f"[OK] {self.older} kept: worker 1.2.3 build 1 is the installed version",
            self.stdout.getvalue(),
        )
        # The runtime account has installed 1.3.0; the next run removes 1.2.3.
        self.host.status = report("1.3.0")
        self.assertEqual(self.admin(self.delivery), 0, self.stderr.getvalue())
        self.assertEqual(self.removals(), [[self.older]])
        self.assertEqual(self.installed(), ["cedar-tools", self.newer])
        self.assertIn(
            f"[OK] removed {self.older}, which operator-a no longer uses",
            self.stdout.getvalue(),
        )
        self.assertFalse(self.record.exists())
        status = self.host.status_runs[-1]
        self.assertEqual(status[:3], ["setpriv", "--reuid=1000", "--regid=1000"])
        self.assertEqual(
            status[status.index("--") + 1 :],
            ["env", "-i", "HOME=/home/operator-a", "PATH=/usr/bin:/bin", "LANG=C.UTF-8",
             "bash", f"/var/lib/cedar/releases/{self.newer}/deploy.sh",
             "status", "--json"],
        )  # fmt: skip
        # Nothing older is left: a repeat asks the account nothing.
        runs = len(self.host.status_runs)
        self.assertEqual(self.admin(self.delivery), 0, self.stderr.getvalue())
        self.assertEqual(len(self.host.status_runs), runs)
        self.assertEqual(environment.read_text(), "components: [worker]\n")

    def test_an_unfinished_or_missing_installation_keeps_the_older_release(self):
        for status, reason in (
            (report("1.3.0", pending="worker"), "an installation of worker is unfinished"),
            (report(None), "worker is not installed"),
            (report("1.3.0", recorded="1.2.3"),
             "worker 1.2.3 build 1 is the installed version"),
            (report("1.1.0"), "it is newer than the installed worker 1.1.0 build 1"),
            ({"product": "cedar", "components": [], "pending": None}, "worker is not installed"),
        ):  # fmt: skip
            with self.subTest(reason=reason, status=status):
                self.host.status = status
                self.assertEqual(self.admin(self.delivery), 0, self.stderr.getvalue())
                self.assertIn(
                    f"[OK] {self.older} kept: {reason}", self.stdout.getvalue()
                )
                self.assertEqual(self.removals(), [])

    def test_an_unreadable_state_keeps_every_older_release(self):
        other_product = dict(report("1.3.0"), product="oak")
        # A first row would allow the removal; a duplicate must not override it.
        duplicate = report("1.3.0")
        duplicate["components"] = [
            dict(duplicate["components"][0], version="1.2.3", recorded_version="1.2.3")
        ] + duplicate["components"]
        empty_pending = dict(
            report("1.3.0"),
            pending={"operation": "install", "component": "", "owners": []},
        )
        twice_owned = dict(
            report("1.3.0"),
            pending={
                "operation": "install",
                "component": "worker",
                "owners": ["gw", "gw"],
            },
        )
        self_owned = dict(
            report("1.3.0"),
            pending={
                "operation": "install",
                "component": "worker",
                "owners": ["worker"],
            },
        )
        nested = "[" * 20000 + "]" * 20000
        odd_pending = dict(
            report("1.3.0"),
            pending={"operation": "rotate", "component": "worker", "owners": []},
        )
        invalid = "no valid status --json output"
        for status, exit_status, detail in (
            (None, 1, "ERROR: Missing bootstrap file"),
            ("not json", 1, invalid),
            (report("1.3.0; rm -rf /"), 1, invalid),
            ({"product": "cedar", "components": [{"name": "../worker", "version": "1.3.0",
              "recorded_version": "1.3.0"}], "pending": None}, 1, invalid),
            ({"product": "cedar", "components": [], "pending": "worker"}, 1, invalid),
            (other_product, 1, invalid),
            (duplicate, 1, invalid),
            (empty_pending, 1, invalid),
            (odd_pending, 1, invalid),
            (twice_owned, 1, invalid),
            (self_owned, 1, invalid),
            (nested, 1, invalid),
            # Killed after printing valid JSON, or stopped by the time limit.
            (report("1.3.0"), 137, invalid),
            (report("1.3.0"), None, invalid),
        ):  # fmt: skip
            with self.subTest(detail=detail, exit=exit_status, status=str(status)[:60]):
                self.host.status, self.host.status_exit = status, exit_status
                self.assertEqual(self.admin(self.delivery), 0, self.stderr.getvalue())
                self.assertIn(
                    f"WARNING: older releases kept ({self.older}): the installation "
                    f"state of operator-a could not be read ({detail}); a later sudo "
                    "cedar-admin removes them once operator-a has run cedar",
                    self.stderr.getvalue(),
                )
                self.assertEqual(self.removals(), [])

    def retire_older(self, expect=0):
        """Install 1.3.0, then the run whose retirement removes 1.2.3."""
        self.host.status = report("1.2.3")
        self.assertEqual(self.admin(self.delivery), 0, self.stderr.getvalue())
        self.host.status = report("1.3.0")
        self.assertEqual(self.admin(self.delivery), expect, self.stderr.getvalue())

    def test_a_stale_authorization_name_is_removed_without_touching_its_target(self):
        """The authorization is written as host.conf is: never through a link."""
        partial = self.record.with_name("erase-authorization.partial")
        other = self.root / "other"
        other.write_text("keep\n")
        other.chmod(0o600)
        partial.parent.mkdir(mode=0o700)
        self.host.status = report("1.2.3")
        self.assertEqual(self.admin(self.delivery), 0, self.stderr.getvalue())
        self.host.status = report("1.3.0")
        for kind in ("symbolic link", "hard link", "file"):
            with self.subTest(kind=kind):
                # 1.2.3 installed again: each run retires it once more.
                self.host.install(self.release_rpm)
                self.host.transactions.clear()
                if kind == "symbolic link":
                    partial.symlink_to(other)
                elif kind == "hard link":
                    os.link(str(other), str(partial))
                else:
                    partial.write_text(f"{self.older} 1 1\n")
                self.assertEqual(self.admin(self.delivery), 0, self.stderr.getvalue())
                self.assertEqual(self.removals(), [[self.older]])
                self.assertFalse(partial.exists() or partial.is_symlink())
                self.assertFalse(self.record.exists())
                self.assertEqual(other.read_text(), "keep\n")
                self.assertEqual(stat.S_IMODE(other.stat().st_mode), 0o600)

    def test_a_directory_at_the_authorization_name_stops_the_retirement(self):
        partial = self.record.with_name("erase-authorization.partial")
        (partial / "inside").mkdir(parents=True)
        self.retire_older(expect=1)
        self.assertIn(
            f"ERROR: {partial} is a directory; inspect it, then run sudo cedar-admin again",
            self.stderr.getvalue(),
        )
        self.assertEqual(self.removals(), [])
        self.assertEqual([p.name for p in partial.iterdir()], ["inside"])

    def test_the_authorization_directory_is_root_only(self):
        directory = self.record.parent
        elsewhere = self.root / "elsewhere"
        elsewhere.mkdir()
        directory.symlink_to(elsewhere)
        self.retire_older(expect=1)
        self.assertIn(
            f"ERROR: {directory} must be a directory owned by root; inspect it",
            self.stderr.getvalue(),
        )
        self.assertEqual(self.removals(), [])
        self.assertEqual(list(elsewhere.iterdir()), [])
        directory.unlink()
        directory.write_text("not a directory\n")
        self.assertEqual(self.admin(self.delivery), 1)
        self.assertIn(
            f"ERROR: {directory} must be a directory owned by root; inspect it",
            self.stderr.getvalue(),
        )
        self.assertEqual(directory.read_text(), "not a directory\n")
        directory.unlink()
        directory.mkdir(mode=0o755)
        directory.chmod(0o755)
        # Another owner of /run/cedar only: remove() itself, after /etc/cedar
        # was checked with the real owner.
        (package,) = [p for p in admin.installed("cedar") if p.version == "1.2.3"]
        with mock.patch.object(host, "ROOT_UID", host.ROOT_UID + 1):
            with self.assertRaises(admin.ToolError) as error:
                admin.remove("cedar", package, "sudo cedar-admin")
        self.assertEqual(
            str(error.exception),
            f"{directory} must be a directory owned by root; inspect it, "
            "then run sudo cedar-admin again",
        )
        self.assertEqual(stat.S_IMODE(directory.stat().st_mode), 0o755)
        self.assertEqual(list(directory.iterdir()), [])
        self.assertEqual(self.removals(), [])
        # The same directory, now owned by root: made root-only again.
        self.assertEqual(self.admin(self.delivery), 0, self.stderr.getvalue())
        self.assertEqual(self.removals(), [[self.older]])
        self.assertEqual(stat.S_IMODE(directory.stat().st_mode), 0o700)

    def test_the_authorization_is_root_only_under_a_strict_umask(self):
        """The guard reads an authorization of mode 0600 in a 0700 directory."""
        self.host.status = report("1.2.3")
        self.assertEqual(self.admin(self.delivery), 0, self.stderr.getvalue())
        self.host.status = report("1.3.0")
        for mask in (0o077, 0o027):
            with self.subTest(umask=oct(mask)):
                self.host.install(self.release_rpm)
                self.host.transactions.clear()
                previous = os.umask(mask)
                try:
                    self.assertEqual(
                        self.admin(self.delivery), 0, self.stderr.getvalue()
                    )
                finally:
                    os.umask(previous)
                self.assertEqual(self.removals(), [[self.older]])
                self.assertEqual(self.host.authorization_modes[-1], 0o600)
                self.assertEqual(stat.S_IMODE(self.record.parent.stat().st_mode), 0o700)
                self.assertFalse(self.record.exists())

    def test_the_newest_release_is_never_removed(self):
        # The account's own state claims a version newer than any release.
        self.host.status = report("9.0.0")
        self.assertEqual(self.admin(self.delivery), 0, self.stderr.getvalue())
        self.assertEqual(self.installed(), ["cedar-tools", self.newer])

    def test_the_guard_refuses_an_authorization_for_another_package(self):
        self.host.status = report("1.3.0")
        real_run = admin.run

        def run(command, **kwargs):
            result = real_run(command, **kwargs)
            if command[:3] == ["rpm", "-q", "--queryformat"]:
                result.stdout = f"{self.newer}-1.3.0-1"
            return result

        with mock.patch.object(admin, "run", side_effect=run):
            self.assertEqual(self.admin(self.delivery), 1)
        self.assertIn(
            f"ERROR: dnf remove {self.older} failed (exit 1): cedar: removing "
            f"{self.older} is refused; use: sudo cedar-admin",
            self.stderr.getvalue(),
        )
        self.assertIn(self.older, self.installed())
        self.assertFalse(self.record.exists())

    def test_an_interrupted_removal_is_completed_by_a_repeat(self):
        self.host.status = report("1.3.0")
        self.host.remove_failure = "error: transaction interrupted\n"
        self.assertEqual(self.admin(self.delivery), 1)
        self.assertIn(f"dnf remove {self.older} failed (exit 1): error: transaction "
                      "interrupted; run sudo cedar-admin again",
                      self.stderr.getvalue())  # fmt: skip
        self.assertFalse(self.record.exists())
        self.assertIn(self.older, self.installed())
        self.assertEqual(self.admin(self.delivery), 0, self.stderr.getvalue())
        self.assertEqual(self.installed(), ["cedar-tools", self.newer])

    def test_files_left_in_the_release_tree_stop_the_command(self):
        self.host.status = report("1.3.0")
        left = self.host.lib / f"cedar/releases/{self.older}"
        left.mkdir(parents=True)
        (left / "unowned.txt").write_text("not from the package\n")
        self.assertEqual(self.admin(self.delivery), 1)
        self.assertIn(
            f"ERROR: {left} is left after removing {self.older}: no package owns "
            "its files. Ask the supplier before deleting anything",
            self.stderr.getvalue(),
        )
        self.assertNotIn("PASS:", self.stdout.getvalue())
        # A new process no longer finds the package, but still stops on the tree,
        # also when the first run was killed before its own check.
        self.assertEqual(self.admin(self.delivery), 1)
        self.assertIn(
            f"ERROR: {left} has no installed release package: no package owns its "
            "files. Ask the supplier before deleting anything",
            self.stderr.getvalue(),
        )
        self.assertTrue((left / "unowned.txt").exists())

    def test_an_authorization_of_a_finished_command_is_refused(self):
        """A killed admin command leaves its record; a plain erase must not use it."""
        dead = subprocess.Popen(["true"])
        dead.wait()
        started = Path("/proc/self/stat").read_text().rsplit(")", 1)[1].split()[19]
        self.record.parent.mkdir(parents=True)
        self.record.write_text(f"{self.older}-1.2.3-1 {dead.pid} {started}\n")
        refused = self.host.remove(
            [self.older],
            lambda stdout="", status=0, stderr="": subprocess.CompletedProcess(
                [], status, stdout, stderr
            ),
        )
        self.assertEqual(refused.returncode, 1)
        self.assertIn(f"removing {self.older} is refused", refused.stderr)
        self.assertIn(self.older, self.installed())


class AdminRemovalTests(AdminFixture):
    """--remove worker: 1.2.3 and 1.3.0 are installed; the account's checks are real."""

    def setUp(self):
        super().setUp()
        self.first_install()
        write_version(self.source / "components/worker", "1.3.0")
        newer, _ = self.build_rpms()
        self.newer = package_name(newer)
        self.host.install(newer)
        self.host.transactions.clear()
        self.state = self.host.lib / "cedar/state"
        self.uninstalled = self.write_state("uninstalled/worker", "1.3.0\n1\n")
        self.write_state("worker/config.yaml", "KEPT: 1\n")
        self.unit = "LoadState=not-found\nActiveState=inactive\n"
        self.pods = ""
        self.stack.enter_context(
            mock.patch.object(runtime, "service_run", side_effect=self.service)
        )

    def service(self, product, *command):
        answer = self.unit if command[0] == "systemctl" else self.pods
        if answer is None:
            raise host.ToolError(command[0] + " failed (exit 125)")
        return subprocess.CompletedProcess(command, 0, answer, "")

    def write_state(self, relative, text):
        path = self.state / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)
        return path

    def remove(self, component="worker"):
        return self.admin("--remove", component)

    def descriptor(self, tree, requires):
        """api 1.0.0 build 1's bundle.yaml, as required() reads it."""
        text = yaml.safe_dump(
            {
                "product": "cedar",
                "name": "api",
                "version": "1.0.0",
                "build": 1,
                "requires": requires,
            }
        )
        (tree / "bundle.yaml").write_text(text)
        (tree / "bundle.yaml").chmod(0o644)
        return text

    def assert_kept(self, message, code=1):
        before = dict(self.host.installed)
        self.host.transactions.clear()
        self.assertEqual(self.remove(), code)
        self.assertIn(message, self.stderr.getvalue())
        self.assertEqual(self.host.installed, before)
        self.assertEqual(self.host.transactions, [])
        self.assertNotIn("PASS", self.stdout.getvalue())

    def test_every_release_is_erased_oldest_first_and_a_repeat_is_harmless(self):
        conf = (self.root / "etc/cedar/host.conf").read_text()
        with mock.patch.object(admin.output, "audit") as audit:
            self.assertEqual(self.remove(), 0, self.stderr.getvalue())
        self.assertEqual(
            self.host.transactions,
            [
                ("remove", [self.older]),
                ("remove", [self.newer]),
            ],
        )
        self.assertEqual(list(self.host.installed), ["cedar-tools"])
        self.assertEqual(
            audit.call_args_list[-1],
            mock.call("cedar-admin --remove worker: completed"),
        )
        self.assertFalse((self.host.run / "cedar/erase-authorization").exists())
        # The account's state, the kept data and the prepared host are untouched.
        self.assertTrue(self.uninstalled.is_file())
        self.assertTrue((self.state / "worker/config.yaml").is_file())
        self.assertEqual((self.root / "etc/cedar/host.conf").read_text(), conf)
        # As the unprivileged account, in its own user manager, before each erase.
        # A last one confirms the end.
        self.assertEqual(len(self.host.check_runs), 3)
        command = self.host.check_runs[0]
        self.assertEqual(command[:3], ["setpriv", "--reuid=1000", "--regid=1000"])
        self.assertIn("XDG_RUNTIME_DIR=/run/user/1000", command)
        self.assertEqual(command[-2:], [str(host.TOOLS / "removal_check.py"), "worker"])
        self.assertEqual(self.remove(), 0, self.stderr.getvalue())
        self.assertIn(
            "no cedar release package of worker is installed; nothing was removed. "
            "Installed: none",
            self.stdout.getvalue(),
        )

    def test_the_same_build_with_other_content_is_installed_after_removal(self):
        notes = self.source / "components/worker/files/notes.txt"
        notes.write_text("changed\n")
        other, _ = self.build_rpms()
        (self.delivery / self.release_rpm.name).unlink()
        shutil.copyfile(str(other), str(self.delivery / other.name))
        self.assertEqual(self.admin(self.delivery), 1)
        self.assertIn("is installed with other content", self.stderr.getvalue())
        self.assertEqual(self.remove(), 0, self.stderr.getvalue())
        self.assertEqual(self.admin(self.delivery), 0, self.stderr.getvalue())
        self.assertEqual(
            self.host.installed[package_name(other)].read_bytes(), other.read_bytes()
        )

    def test_a_name_overlapping_an_earlier_component_is_never_installed(self):
        self.assertEqual(self.remove(), 0, self.stderr.getvalue())
        self.host.transactions.clear()
        delivery = [str(self.delivery)]
        for name in ("worker-extra", "work", "wor"):
            record = self.write_state("uninstalled/" + name, "1.0.0\n1\n")
            with self.subTest(name=name):
                expected = 1 if name == "worker-extra" else 0
                self.assertEqual(self.admin(*delivery), expected)
            record.unlink()
        self.assertIn(self.older, self.host.installed)
        # Known now, so an ordinary repeat does not ask the account.
        self.write_state("uninstalled/worker-extra", "1.0.0\n1\n")
        self.assertEqual(self.admin(*delivery), 0, self.stderr.getvalue())

    def test_unreadable_uninstall_records_stop_a_new_component(self):
        self.assertEqual(self.remove(), 0, self.stderr.getvalue())
        self.host.transactions.clear()
        self.write_state("uninstalled/Not-an-ID", "")
        self.assertEqual(self.admin(str(self.delivery)), 1)
        self.assertIn("no release was installed", self.stderr.getvalue())
        self.assertEqual(self.host.transactions, [])

    def test_a_component_that_is_not_uninstalled_keeps_its_packages(self):
        self.uninstalled.unlink()
        self.assert_kept("no record that it was installed")
        marker = self.write_state("installed/worker", "1.3.0\n1\n")
        self.assert_kept("The runtime user first runs cedar --uninstall worker")
        marker.unlink()
        self.write_state("pending-operation.json", "{}\n")
        self.assert_kept("an operation of the runtime user is unfinished")

    def test_what_cannot_be_examined_is_not_taken_as_absent(self):
        self.write_state("metadata/worker.json", "{}\n")
        lstat = os.lstat

        def denied(path, *arguments, **options):
            if str(path).endswith("metadata/worker.json"):
                raise PermissionError(13, "Permission denied")
            return lstat(path, *arguments, **options)

        with mock.patch.object(os, "lstat", denied):
            self.assert_kept("could not be checked as operator-a")
        # A link on the way hides what it does not lead to.
        shutil.rmtree(str(self.state / "metadata"))
        (self.root / "empty").mkdir()
        (self.state / "metadata").symlink_to(self.root / "empty")
        self.assert_kept("could not be checked as operator-a")

    def test_a_component_installed_during_the_removal_is_reported(self):
        def service(product, *command):
            if not any("worker" in name for name in self.host.installed):
                self.write_state("installed/worker", "1.3.0\n1\n")
            return self.service(product, *command)

        with mock.patch.object(runtime, "service_run", side_effect=service):
            for _ in range(2):  # Also when nothing is left to remove.
                self.assertEqual(self.remove(), 1)
                self.assertIn(
                    "No cedar release package of worker is installed, but it is "
                    "installed. If the runtime user works on worker, install its "
                    "package again first",
                    self.stderr.getvalue(),
                )
                self.assertNotIn("PASS", self.stdout.getvalue())

    def test_the_end_of_a_removal_needs_the_uninstall_record(self):
        real_remove = admin.remove

        def remove(product, package, again):
            real_remove(product, package, again)
            if package.version == "1.3.0":
                self.uninstalled.unlink()

        with mock.patch.object(admin, "remove", remove):
            self.assertEqual(self.remove(), 1)
        self.assertIn("there is no record", self.stderr.getvalue())

    def test_a_failed_last_check_is_repeated_without_packages(self):
        real_remove = admin.remove

        def remove(*arguments):
            real_remove(*arguments)
            if not any("worker" in name for name in self.host.installed):
                self.host.check_answer = (1, "", "")

        with mock.patch.object(admin, "remove", remove):
            self.assertEqual(self.remove(), 1)
        self.assertIn("could not be checked as operator-a", self.stderr.getvalue())
        self.host.check_answer = None
        self.assertEqual(self.remove(), 0, self.stderr.getvalue())

    def test_dnf_erases_without_unneeded_dependencies(self):
        self.assertIn("--setopt=clean_requirements_on_remove=False", admin.DNF)

    def test_root_reads_only_a_safe_release_descriptor(self):
        name = "cedar-api-1.0.0-1-c0c0c0c0c0c0"
        tree = self.host.lib / "cedar/releases" / name
        tree.mkdir(parents=True)
        descriptor = tree / "bundle.yaml"
        self.host.extra_installed.append(
            f"{name} 1.0.0 1 /var/lib/cedar/releases/{name}\n"
        )
        account_file = self.write_state("api/file.yaml", "requires: {}\n")
        self.assert_kept("is missing, unsafe or invalid")
        descriptor.symlink_to(account_file)
        self.assert_kept("is missing, unsafe or invalid")
        descriptor.unlink()
        good = self.descriptor(tree, {})
        for text in (
            "{}\n",
            "[]\n",
            "a: [\n",
            good.replace("requires: {}", "requires: worker"),
            good.replace("name: api", "name: web"),
            good.replace("product: cedar", "product: other"),
            good.replace("build: 1", "build: 2"),
            good.replace("build: 1", "build: true"),
        ):
            with self.subTest(text=text):
                self.assertNotEqual(text, good)
                descriptor.write_text(text)
                self.assert_kept("is missing, unsafe or invalid")
        descriptor.write_text(good)
        descriptor.chmod(0o666)
        self.assert_kept("is missing, unsafe or invalid")
        descriptor.chmod(0o644)
        releases = self.host.lib / "cedar/releases"
        releases.rename(self.root / "moved")
        releases.symlink_to(self.root / "moved")
        self.assert_kept("releases is a link, or not root's own")
        self.host.extra_installed.clear()  # Also without another component.
        shutil.rmtree(str(self.root / "moved" / name))
        self.assert_kept("releases is a link, or not root's own")
        self.assertEqual(self.host.check_runs, [])

    def test_an_invalid_uninstall_record_keeps_the_packages(self):
        for text in (
            "",
            "1.3.0\n",
            "1.3.0\n0\n",
            "x\n1\n",
            "1.3.0\n1\n\n",
            "1.3.0\n1",  # build 12, cut off
        ):
            with self.subTest(text=text):
                self.uninstalled.write_text(text)
                self.assert_kept("could not be checked")
        self.uninstalled.unlink()
        self.uninstalled.symlink_to(self.state / "worker/config.yaml")
        self.assert_kept("could not be checked")

    def test_anything_left_of_the_installation_keeps_the_packages(self):
        for relative in (
            "state/pending-operation.json",
            "state/installed/worker",
            "state/metadata/worker.json",
            "state/environment/worker.json",
            "state/routes/worker.conf",
            "state/clients/worker",
            "state/apis/worker",
            "config/containers/systemd/cedar-worker.yaml",
            "config/containers/systemd/cedar-worker.kube",
        ):
            with self.subTest(relative=relative):
                path = self.write_state("../" + relative, "left\n")
                self.assert_kept("packages are kept: ")
                path.unlink()
                path.symlink_to("nowhere")
                self.assert_kept("packages are kept: ")
                path.unlink()

    def test_a_service_that_exists_or_cannot_be_queried_keeps_the_packages(self):
        gone = self.unit
        for unit, pods in (
            ("LoadState=not-found\nActiveState=active\n", ""),
            ("LoadState=loaded\nActiveState=inactive\n", ""),
            ("", ""),
            (None, ""),
            (gone, "worker-pod\n"),
            (gone, None),
        ):
            with self.subTest(unit=unit, pods=pods):
                self.unit, self.pods = unit, pods
                self.assert_kept("worker", 1)
        # Another component's pod is no reason.
        self.unit, self.pods = gone, "workers-pod\nweb-pod\n"
        self.assertEqual(self.remove(), 0, self.stderr.getvalue())

    def test_an_account_answer_can_only_stop_the_removal(self):
        for answer in (
            (None, "uninstalled\n", ""),  # the time limit or too much output
            (0, "", ""),
            (0, "uninstalled\ncedar-tools\n", ""),
            (0, "yes\n", ""),
            (1, "uninstalled\n", "ERROR: stop\x1b[2Jnow\n"),
        ):
            with self.subTest(answer=answer):
                self.host.check_answer = answer
                self.assert_kept("worker", 1)
                self.assertNotIn("\x1b", self.stderr.getvalue())
                self.assertNotIn("stop", self.stderr.getvalue())

    def test_a_reinstall_between_two_erases_keeps_the_newest_release(self):
        real_remove = admin.remove

        def remove(*arguments):
            real_remove(*arguments)
            self.uninstalled.unlink()

        with mock.patch.object(admin, "remove", remove):
            self.assertEqual(self.remove(), 1)
        self.assertEqual(sorted(self.host.installed), ["cedar-tools", self.newer])
        self.assertIn(f"[OK] removed {self.older}", self.stdout.getvalue())

    def test_an_interrupted_removal_is_finished_by_the_same_command(self):
        self.host.remove_failure = "error: transaction interrupted\n"
        self.assertEqual(self.remove(), 1)
        self.assertIn(
            "transaction interrupted; run sudo cedar-admin --remove worker again",
            self.stderr.getvalue(),
        )
        self.assertEqual(self.remove(), 0, self.stderr.getvalue())
        self.assertEqual(list(self.host.installed), ["cedar-tools"])

    def test_a_package_that_needs_the_component_keeps_it(self):
        """Also when that component is uninstalled: its package is still ordered."""
        name = "cedar-api-1.0.0-1-c0c0c0c0c0c0"
        tree = self.host.lib / "cedar/releases" / name
        tree.mkdir(parents=True)
        self.descriptor(tree, {"worker": {}})
        self.host.extra_installed.append(
            f"{name} 1.0.0 1 /var/lib/cedar/releases/{name}\n"
        )
        self.assert_kept(
            "worker is required by api, whose packages are still installed"
        )
        self.assertEqual(self.host.check_runs, [])
        self.descriptor(tree, {})
        self.host.needed = "\tcedar-worker is needed by (installed) other-1\n"
        self.assert_kept(f"rpm refuses to erase {self.older}, ")
        self.host.needed = ""
        self.assertEqual(self.remove(), 0, self.stderr.getvalue())

    def test_only_the_exact_component_is_selected(self):
        for name in ("work", "tools"):
            with self.subTest(name=name):
                self.assertEqual(self.remove(name), 0, self.stderr.getvalue())
                self.assertIn(
                    "nothing was removed. Installed: worker", self.stdout.getvalue()
                )
        for name in ("*", "../worker", "worker-1.2.3", ""):
            with self.subTest(name=name):
                self.assertEqual(self.remove(name), 1)
        self.assertEqual(self.host.transactions, [])

    def test_a_tree_without_its_package_stops_before_the_first_erase(self):
        (self.host.lib / "cedar/releases/cedar-worker-1.0.0-1").mkdir(parents=True)
        self.assert_kept("has no installed release package")

    def test_options_are_checked_before_anything_runs(self):
        for arguments in (
            [],
            ["--remove"],
            ["--remove", "worker", "/mnt"],
            ["--remove", "worker", "--remove", "web"],
            ["--remove", "worker", "--user", "operator-a"],
            ["--remove", "worker", "--port", "8443"],
        ):
            with self.subTest(arguments=arguments):
                self.assertEqual(self.admin(*arguments), 2)
        self.assertEqual(self.host.transactions, [])
        self.assertEqual(admin.parse("cedar", ["remove"]).directory, "remove")


class RunBoundedTests(unittest.TestCase):
    """The runtime account's commands cannot stall or flood the root command."""

    def test_output_and_status_of_a_finished_command(self):
        result = admin.run_bounded(["sh", "-c", "echo out; echo err >&2; exit 3"], 5)
        self.assertEqual(
            (result.returncode, result.stdout, result.stderr), (3, "out\n", "err\n")
        )

    def test_a_hanging_command_and_its_children_are_killed(self):
        with tempfile.TemporaryDirectory() as directory:
            marker = Path(directory) / "survived"
            started = time.monotonic()
            result = admin.run_bounded(
                ["sh", "-c", f"(sleep 3; touch {marker}) & sleep 30"], 1
            )
            self.assertIsNone(result.returncode)
            self.assertLess(time.monotonic() - started, 10)
            time.sleep(3.5)
            self.assertFalse(marker.exists())

    def test_too_much_output_is_cut_off(self):
        started = time.monotonic()
        result = admin.run_bounded(["sh", "-c", "yes flood"], 30, limit=64 * 1024)
        self.assertIsNone(result.returncode)
        self.assertLess(time.monotonic() - started, 10)
        self.assertLess(len(result.stdout), 64 * 1024 + 65536 + 1)

    def test_a_group_already_gone_is_still_a_limit_result(self):
        """The cap is reached after the child was reaped elsewhere (SIGCHLD ignored)."""
        with mock.patch.object(admin.os, "killpg", side_effect=ProcessLookupError):
            # A write this small fits in any pipe: the child exits on its own
            # after the cap, so nothing waits on a process the test kept alive.
            result = admin.run_bounded(["sh", "-c", "printf overflow"], 30, limit=1)
        self.assertIsNone(result.returncode)

    def test_an_interrupted_read_kills_the_command_and_closes_its_pipes(self):
        with tempfile.TemporaryDirectory() as directory:
            marker = Path(directory) / "survived"
            started, processes = [], []
            popen = subprocess.Popen

            def recorded(*arguments, **options):
                processes.append(popen(*arguments, **options))
                return processes[-1]

            def interrupted(*arguments):
                started.append(True)
                raise KeyboardInterrupt

            with mock.patch.object(
                admin.subprocess, "Popen", side_effect=recorded
            ), mock.patch.object(
                admin.io_select, "select", side_effect=interrupted
            ), self.assertRaises(KeyboardInterrupt):
                admin.run_bounded(["sh", "-c", f"sleep 2; touch {marker}"], 30)
            self.assertEqual(started, [True])
            (process,) = processes
            self.assertIsNotNone(process.returncode)
            self.assertTrue(process.stdout.closed and process.stderr.closed)
            time.sleep(2.5)
            self.assertFalse(marker.exists())


class WriteIncomingTests(unittest.TestCase):
    def test_a_failed_copy_names_the_file_and_the_repeat_completes_it(self):
        """The file size limit makes a real write fail, as a full disk does."""
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        incoming = Path(directory.name)
        files = {"web/credentials/a": b"ok\n", "web/credentials/b": b"x" * 100}
        payload = json.dumps(
            {path: base64.b64encode(data).decode() for path, data in files.items()}
        )

        def copy(limit):
            maximum = resource.getrlimit(resource.RLIMIT_FSIZE)[1]
            return subprocess.run(
                [sys.executable, "-I", "-B", "-c", admin.WRITE_INCOMING]
                + [str(incoming)],
                input=payload,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                universal_newlines=True,
                check=False,
                preexec_fn=lambda: resource.setrlimit(
                    resource.RLIMIT_FSIZE, (limit or maximum, maximum)
                ),
            )

        stopped = copy(10)
        self.assertEqual(stopped.returncode, 1)
        self.assertEqual(
            stopped.stderr,
            "ERROR: incoming/web/credentials/b could not be copied (File too large). "
            "Files copied before it are kept. Fix the cause, then run the same command "
            "again\n",
        )
        self.assertEqual(stopped.stdout, "[OK] incoming/web/credentials/a\n")
        self.assertFalse((incoming / "web/credentials/b").exists())
        repeated = copy(None)
        self.assertEqual(repeated.returncode, 0, repeated.stderr)
        for path, data in files.items():
            self.assertEqual((incoming / path).read_bytes(), data)
        self.assertEqual(list(incoming.rglob("*.partial")), [])


class AdminSelectionTests(unittest.TestCase):
    def test_packages_of_this_product_are_recognised_by_name_and_path(self):
        # A rpm -q QUERY line: name, Version, Release, first file.
        worker = "cedar-worker-1.2.3-1-c0c0c0c0c0c0"
        path = f"{RELEASES}/{worker}"
        x_worker = "cedar-x-worker-1.2.1-rc.2-42-c0c0c0c0c0c0"
        for line, expected in (
            ("cedar-tools 0.1.0 1 /usr/libexec/cedar-tools", ("", "0.1.0", 1)),
            (f"{worker} 1.2.3 1 {path}", ("worker", "1.2.3", 1)),
            # A hyphenated component and a prerelease written 1.2.1~rc.2.
            (f"{x_worker} 1.2.1~rc.2 42 {RELEASES}/{x_worker}",
             ("x-worker", "1.2.1-rc.2", 42)),
            ((f"{x_worker} 1.2.1~rc.2 42 /var/lib/cedar-x/releases/{x_worker}"), None),
            (f"{worker} 1.2.4 1 {path}", None),
            (f"{worker} 1.2.3 2 {path}", None),
            (("cedar-worker-1.2.3-01-c0c0c0c0c0c0 1.2.3 01 "
              f"{RELEASES}/cedar-worker-1.2.3-01-c0c0c0c0c0c0"), None),
            (f"{worker} 1.2.3 1 /opt/elsewhere", None),
            # Without a content ID, or with something else in its place.
            (f"cedar-worker-1.2.3-1 1.2.3 1 {RELEASES}/cedar-worker-1.2.3-1", None),
            (f"{worker}0 1.2.3 1 {path}0", None),
            ("cedarx-tools 0.1.0 1 /usr/libexec/cedarx-tools", None),
        ):  # fmt: skip
            with self.subTest(line=line):
                package = host.package("cedar", line)
                self.assertEqual(
                    package and (package.component, package.version, package.build),
                    expected,
                )

    def package(self, component, version, build=1, content=CONTENT[:12]):
        name = "cedar-tools"
        if component:
            name = f"cedar-{component}-{version}-{build}-{content}"
        return host.Package(name, version, build, component, Path(name + ".rpm"))

    def test_the_newest_delivered_build_of_each_component_is_chosen(self):
        delivery = [
            self.package("worker", "1.2.3"),
            self.package("worker", "1.10.0"),
            self.package("worker", "1.9.0"),
            self.package("worker", "1.10.0", 9),
            self.package("worker", "1.10.0", 10),
            self.package("worker", "1.10.0-rc.20", 99),
            self.package("", "0.2.0"),
            self.package("", "0.1.0"),
        ]
        installed = [host.Package("cedar-tools", "0.0.9", 1, "", None)]
        with mock.patch.object(admin, "run") as run:
            install, reinstall = admin.select("cedar", delivery, installed)
        self.assertEqual(
            [(p.component, p.version, p.build) for p in install],
            [("", "0.2.0", 1), ("worker", "1.10.0", 10)],
        )
        self.assertEqual(reinstall, [])
        run.assert_not_called()  # Nothing of the same version and build is installed.

    def test_one_build_delivered_twice_with_other_content_is_refused(self):
        """Whatever the order, and also beside a newer build that would be chosen."""
        first = self.package("worker", "1.2.1-rc.2", 42)
        copy_of_first = first._replace(file=Path("copy-of-" + first.file.name))
        other = self.package("worker", "1.2.1-rc.2", 42, "0123456789ab")
        newer = self.package("worker", "1.2.1-rc.2", 43)
        message = (
            "are both worker 1.2.1-rc.2 build 42, with different "
            "content; the delivery itself is wrong, so ask the supplier"
        )
        for files, same_name in ((lambda q, f: f, copy_of_first), (None, other)):
            for delivery in itertools.permutations([newer, first, same_name]):
                with self.subTest(delivery=[p.file.name for p in delivery]):
                    # Another content ID is enough, even with the same files listed.
                    with mock.patch.object(
                        admin, "content", side_effect=files, return_value=[]
                    ), self.assertRaisesRegex(host.ToolError, message):
                        admin.select("cedar", list(delivery), [])
        # The same content twice is one package.
        with mock.patch.object(admin, "content", return_value=[]):
            install, _ = admin.select("cedar", [first, copy_of_first], [])
        self.assertEqual(install, [first])

    def test_a_changed_installed_build_is_refused_beside_a_newer_build(self):
        """The changed copy of 41 is not the newest, but it is still checked."""
        build_41 = self.package("worker", "1.2.1-rc.2", 41)
        build_42 = self.package("worker", "1.2.1-rc.2", 42)
        installed = [build_41._replace(file=None)]

        def content(query, target):
            return ["changed"] if target == str(build_41.file) else ["installed"]

        with mock.patch.object(admin, "content", side_effect=content):
            with self.assertRaisesRegex(
                host.ToolError,
                "worker 1.2.1-rc.2 build 41 is installed with other content",
            ):
                admin.select("cedar", [build_41, build_42], installed)
        # The genuine 41 beside 42: 42 is installed.
        with mock.patch.object(admin, "content", return_value=["same"]):
            install, _ = admin.select("cedar", [build_41, build_42], installed)
        self.assertEqual(install, [build_42])
        # Another content ID of 41 has another package name.
        other_41 = self.package("worker", "1.2.1-rc.2", 41, "0123456789ab")
        with mock.patch.object(admin, "content", return_value=["same"]):
            with self.assertRaisesRegex(host.ToolError, "installed with other content"):
                admin.select("cedar", [other_41, build_42], installed)

    def test_an_older_build_is_installed_only_while_it_is_still_installed(self):
        """A delivered older build is accepted only while it is still installed."""
        build_41 = self.package("worker", "1.2.1-rc.2", 41)
        build_42 = self.package("worker", "1.2.1-rc.2", 42)
        installed = [build_42._replace(file=None), build_41._replace(file=None)]
        with mock.patch.object(admin, "content", return_value=[]), mock.patch.object(
            admin, "run", return_value=subprocess.CompletedProcess([], 0)
        ):
            self.assertEqual(admin.select("cedar", [build_41], installed), ([], []))
            with self.assertRaisesRegex(
                host.ToolError,
                "older than the installed worker 1.2.1-rc.2 build 42; deliver "
                "1.2.1-rc.2 build 42 or newer",
            ):
                admin.select("cedar", [build_41], installed[:1])
            self.assertEqual(
                admin.select("cedar", [build_42], installed[1:]), ([build_42], [])
            )


class AdminCredentialTests(AdminFixture):
    """Credentials in the directory given to the one admin command."""

    def setUp(self):
        super().setUp()
        self.first_install()
        self.incoming = self.host.lib / "cedar/incoming"
        self.media = self.root / "usb"
        self.password = self.media / "worker/credentials/database/password"
        self.password.parent.mkdir(parents=True)
        self.password.write_text("delivered-secret-value\n")
        (self.media / "cedar-notes.txt").write_text("not a credential\n")
        (self.media / "photos").mkdir()

    def host_changes(self):
        """What a run may change on the host besides incoming/."""
        return (
            list(self.host.transactions),
            list(self.host.prepared),
            list(self.host.trust_runs),
            list(self.host.status_runs),
        )

    def test_files_are_copied_with_the_same_layout_and_kept_on_a_repeat(self):
        before = self.host_changes()
        self.assertEqual(self.admin(self.media), 0, self.stderr.getvalue())
        target = self.incoming / "worker/credentials/database/password"
        self.assertEqual(target.read_text(), "delivered-secret-value\n")
        self.assertEqual(stat.S_IMODE(target.stat().st_mode), 0o600)
        self.assertEqual(stat.S_IMODE(target.parent.stat().st_mode), 0o700)
        self.assertEqual(sorted(p.name for p in self.incoming.iterdir()), ["worker"])
        self.assertIn(
            "[OK] incoming/worker/credentials/database/password\n",
            self.stdout.getvalue(),
        )
        # Credentials only: nothing installed or removed, no host
        # preparation, no trust run, no retirement, no next line.
        self.assertEqual(self.host_changes(), before)
        self.assertNotIn("[OK] next:", self.stdout.getvalue())
        self.assertIn("PASS: cedar-admin completed", self.stdout.getvalue())
        self.assertEqual(self.admin(self.media), 0, self.stderr.getvalue())
        self.assertIn("password is already there", self.stdout.getvalue())
        for stream in (self.stdout, self.stderr):
            self.assertNotIn("delivered-secret-value", stream.getvalue())

    def test_a_different_existing_file_stops_before_any_copy(self):
        self.assertEqual(self.admin(self.media), 0)
        self.password.write_text("another-secret\n")
        (self.password.parent / "user").write_text("reports\n")
        self.assertEqual(self.admin(self.media), 1)
        self.assertIn(
            "ERROR: incoming/worker/credentials/database/password already exist with other "
            "content; nothing was copied",
            self.stderr.getvalue(),
        )
        self.assertNotIn("PASS", self.stdout.getvalue())
        self.assertNotIn("another-secret", self.stderr.getvalue())
        database = self.incoming / "worker/credentials/database"
        self.assertEqual(
            (database / "password").read_text(), "delivered-secret-value\n"
        )
        self.assertFalse((database / "user").exists())

    def test_the_name_of_an_unfinished_copy_is_refused_in_a_delivery(self):
        """Such a name would stop the runtime command as an interrupted copy."""
        reserved = self.password.parent / "token.partial"
        for kind, make, remove in (
            ("file", lambda: reserved.write_text("synthetic\n"), reserved.unlink),
            ("directory", reserved.mkdir, reserved.rmdir),
        ):
            with self.subTest(kind):
                make()
                self.assertEqual(self.admin(self.media), 1)
                self.assertIn(
                    f"ERROR: {reserved}: names ending in .partial are reserved for "
                    "unfinished copies; nothing was copied",
                    self.stderr.getvalue(),
                )
                self.assertNotIn("synthetic", self.stderr.getvalue())
                self.assertEqual(list(self.incoming.iterdir()), [])
                remove()
        # The corrected delivery is accepted.
        self.assertEqual(self.admin(self.media), 0, self.stderr.getvalue())
        self.assertEqual(
            [p.name for p in (self.incoming / "worker/credentials/database").iterdir()],
            ["password"],
        )

    def test_links_unknown_components_and_unprepared_hosts_are_refused(self):
        outside = self.root / "outside"
        outside.write_text("not delivered\n")
        link = self.password.parent / "linked"
        link.symlink_to(outside)
        self.assertEqual(self.admin(self.media), 1)
        self.assertIn("linked is a link or special file", self.stderr.getvalue())
        link.unlink()
        (self.media / "reports/credentials").mkdir(parents=True)
        self.assertEqual(self.admin(self.media), 1)
        self.assertIn(
            "no cedar release of reports is installed", self.stderr.getvalue()
        )
        self.assertFalse((self.incoming / "worker").exists())
        shutil.rmtree(str(self.media / "reports"))
        shutil.rmtree(str(self.host.lib / "cedar/state"))
        self.assertEqual(self.admin(self.media), 1)
        self.assertIn(
            "is not prepared; first run sudo cedar-admin", self.stderr.getvalue()
        )

    def test_a_credentials_only_directory_takes_no_installation_answers(self):
        self.assertEqual(self.admin(self.media, "--user", "operator-a"), 1)
        self.assertIn(
            "holds only credentials, which go to the account already prepared; run "
            "it without --user and --port",
            self.stderr.getvalue(),
        )
        self.assertFalse(self.incoming.joinpath("worker").exists())

    def test_an_empty_user_is_refused_for_credentials_only(self):
        self.assertEqual(self.admin(self.media, "--user", ""), 1)
        self.assertIn("run it without --user and --port", self.stderr.getvalue())
        self.assertFalse(self.incoming.joinpath("worker").exists())

    def retirement_ready(self):
        """worker 1.2.3 and 1.3.0 installed, 1.3.0 completed: 1.2.3 can go."""
        write_version(self.source / "components/worker", "1.3.0")
        newer_rpm, _ = self.build_rpms()
        self.newer = package_name(newer_rpm)
        shutil.copyfile(str(newer_rpm), str(self.delivery / newer_rpm.name))
        self.host.status = report("1.2.3")
        self.assertEqual(self.admin(self.delivery), 0, self.stderr.getvalue())
        self.host.status = report("1.3.0")
        self.assertIn(self.older, self.host.installed)

    def foreign_rpm(self, name):
        """A real noarch RPM of another product whose name starts with cedar-."""
        top = self.root / "rpmbuild"
        spec = self.root / f"{name}.spec"
        spec.write_text(
            f"Name: {name}\nVersion: 0.3.14\nRelease: 1\nSummary: other\n"
            "License: none\nBuildArch: noarch\n%description\nother\n%files\n"
        )
        result = real(["rpmbuild", "-bb", "--define", f"_topdir {top}", str(spec)])
        self.assertEqual(result.returncode, 0, result.stderr)
        return top / f"RPMS/noarch/{name}-0.3.14-1.noarch.rpm"

    def test_another_products_rpm_with_this_prefix_installs_and_retires_nothing(self):
        self.retirement_ready()
        other = self.root / "other"
        other.mkdir()
        rpm = self.foreign_rpm("cedar-extra-tools")
        shutil.copyfile(str(rpm), str(other / rpm.name))
        before = self.host_changes()
        self.assertEqual(self.admin(other), 1)
        self.assertIn(
            f"ERROR: {other} holds no cedar RPM file and no "
            "<component>/credentials/ directory",
            self.stderr.getvalue(),
        )
        self.assertIn("is not a cedar package; ignored", self.stderr.getvalue())
        self.assertEqual(self.host_changes(), before)
        # With credentials it is a credentials-only delivery: no retirement.
        shutil.copytree(str(self.media / "worker"), str(other / "worker"))
        self.assertEqual(self.admin(other), 0, self.stderr.getvalue())
        self.assertEqual(self.host_changes(), before)
        self.assertIn(self.older, self.host.installed)
        self.assertNotIn("[OK] removed", self.stdout.getvalue())
        self.assertIn("[OK] credentials are in", self.stdout.getvalue())

    def test_a_linked_component_folder_is_refused_before_any_change(self):
        self.retirement_ready()
        elsewhere = self.root / "elsewhere"
        shutil.copytree(str(self.media / "worker"), str(elsewhere / "worker"))
        for delivery in (self.delivery, self.media):
            with self.subTest(delivery=delivery.name):
                shutil.rmtree(str(delivery / "worker"), ignore_errors=True)
                (delivery / "worker").symlink_to(elsewhere / "worker")
                before = self.host_changes()
                self.assertEqual(self.admin(delivery), 1)
                self.assertEqual(
                    self.stderr.getvalue().splitlines(),
                    [
                        (
                            f"ERROR: {delivery}/worker is a link; deliver the files "
                            "and folders themselves"
                        )
                    ],
                )
                self.assertEqual(self.host_changes(), before)
                self.assertIn(self.older, self.host.installed)
                self.assertFalse(self.incoming.joinpath("worker").exists())
                self.assertNotIn("PASS", self.stdout.getvalue())

    def test_a_delivery_path_changed_during_the_run_is_not_read_again(self):
        shutil.copytree(str(self.media / "worker"), str(self.delivery / "worker"))
        swapped = self.root / "swapped"
        shutil.copytree(str(self.delivery), str(swapped))
        (swapped / "worker/credentials/database/password").write_text("other\n")
        link = self.root / "delivery"
        link.symlink_to(self.delivery)
        original = admin.check_trust

        def check_trust(*args):
            # Another delivery takes the path after the RPMs were read.
            link.unlink()
            link.symlink_to(swapped)
            return original(*args)

        self.stack.enter_context(mock.patch.object(admin, "check_trust", check_trust))
        self.assertEqual(self.admin(link), 0, self.stderr.getvalue())
        self.assertEqual(
            (self.incoming / "worker/credentials/database/password").read_text(),
            "delivered-secret-value\n",
        )

    def test_restarted_tools_read_the_path_again_from_one_directory(self):
        # The path must stay in place over the restart; if it does not, the new
        # process still takes its packages and credentials from one directory.
        swapped = self.root / "swapped"
        shutil.copytree(str(self.delivery), str(swapped))
        write_version(self.source / "components/worker", "1.3.0")
        newer_rpm, _ = self.build_rpms()
        self.newer = package_name(newer_rpm)
        shutil.copyfile(str(newer_rpm), str(swapped / newer_rpm.name))
        shutil.copytree(str(self.media / "worker"), str(swapped / "worker"))
        (swapped / "worker/credentials/database/password").write_text("other\n")
        shutil.copytree(str(self.media / "worker"), str(self.delivery / "worker"))
        link = self.root / "delivery"
        link.symlink_to(self.delivery)
        self.host.installed.clear()
        with self.assertRaises(Restarted):
            self.admin(link)
        link.unlink()
        link.symlink_to(swapped)
        (_, argv), _ = admin.os.execv.call_args
        self.assertEqual(self.admin(*argv[1:]), 0, self.stderr.getvalue())
        self.assertIn(self.newer, self.host.installed)
        self.assertEqual(
            (self.incoming / "worker/credentials/database/password").read_text(),
            "other\n",
        )

    def test_the_delivery_is_closed_when_the_private_directory_cannot_be_made(self):
        before = os.listdir("/proc/self/fd")
        full = OSError(errno.ENOSPC, "No space left on device")
        with mock.patch.object(admin.tempfile, "mkdtemp", side_effect=full):
            self.assertEqual(self.admin(self.delivery), 1)
        self.assertIn("No space left on device", self.stderr.getvalue())
        self.assertEqual(os.listdir("/proc/self/fd"), before)

    def test_a_damaged_rpm_is_named_as_delivered_before_any_question(self):
        damaged = self.delivery / self.release_rpm.name
        damaged.write_bytes(b"not an rpm")
        before = self.host_changes()
        with mock.patch.object(admin, "answers") as answers:
            self.assertEqual(self.admin(self.delivery), 1)
        answers.assert_not_called()
        error = self.stderr.getvalue()
        self.assertIn(f"ERROR: {damaged} is not a readable RPM package (", error)
        self.assertIn("ask the supplier for a new copy of the delivery", error)
        self.assertNotIn("cedar-admin-", error)  # the private directory
        self.assertEqual(self.host_changes(), before)

    def test_a_directory_without_rpms_or_credentials_is_refused(self):
        shutil.rmtree(str(self.media / "worker"))
        # Another product's RPM is not a delivery for this one.
        (self.media / "maple-tools-1.0.0-1.noarch.rpm").write_text("")
        before = self.host_changes()
        self.assertEqual(self.admin(self.media), 1)
        self.assertEqual(
            self.stderr.getvalue().splitlines(),
            [
                (
                    f"ERROR: {self.media} holds no cedar RPM file and no "
                    '<component>/credentials/ directory; see "Before you begin" in '
                    "the manual for the layout of a delivery"
                )
            ],
        )
        self.assertEqual(self.host_changes(), before)
        (self.media / "worker/credentials").mkdir(parents=True)
        self.assertEqual(self.admin(self.media), 1)
        self.assertIn("credentials/ directories in", self.stderr.getvalue())
        self.assertIn("hold no files", self.stderr.getvalue())

    def test_an_rpm_delivery_hands_its_credentials_over_before_retirement(self):
        shutil.copytree(str(self.media / "worker"), str(self.delivery / "worker"))
        write_version(self.source / "components/worker", "1.3.0")
        newer_rpm, _ = self.build_rpms()
        self.newer = package_name(newer_rpm)
        shutil.copyfile(str(newer_rpm), str(self.delivery / newer_rpm.name))
        self.host.status = report("1.3.0")  # 1.2.3 could be retired
        order = []
        for name in ("check_trust", "hand_over_credentials", "retire"):
            original = getattr(admin, name)

            def traced(*args, _name=name, _original=original):
                order.append(_name)
                return _original(*args)

            self.stack.enter_context(mock.patch.object(admin, name, traced))
        # A delivered file that differs from the one in incoming/: the newer
        # release stays installed, nothing is retired, no PASS.
        existing = self.incoming / "worker/credentials/database/password"
        existing.parent.mkdir(parents=True)
        existing.write_text("an-older-delivery\n")
        self.assertEqual(self.admin(self.delivery), 1)
        self.assertIn("already exist with other content", self.stderr.getvalue())
        self.assertEqual(order, ["check_trust", "hand_over_credentials"])
        self.assertIn(self.newer, self.host.installed)
        self.assertIn(self.older, self.host.installed)
        self.assertNotIn("PASS", self.stdout.getvalue())
        # After the fix the same command continues: credentials, retirement.
        existing.unlink()
        order.clear()
        self.assertEqual(self.admin(self.delivery), 0, self.stderr.getvalue())
        self.assertEqual(order, ["check_trust", "hand_over_credentials", "retire"])
        self.assertEqual(existing.read_text(), "delivered-secret-value\n")
        self.assertNotIn(self.older, self.host.installed)
        out = self.stdout.getvalue()
        self.assertLess(
            out.index("[OK] credentials are in"), out.index("[OK] removed cedar-worker")
        )
        self.assertTrue(out.endswith("PASS: cedar-admin completed\n"), out)

    def test_a_delivery_given_through_a_link_is_read(self):
        shutil.copytree(str(self.media / "worker"), str(self.delivery / "worker"))
        link = self.root / "delivery"
        link.symlink_to(self.delivery)
        self.assertEqual(self.admin(link), 0, self.stderr.getvalue())
        self.assertEqual(
            (self.incoming / "worker/credentials/database/password").read_text(),
            "delivered-secret-value\n",
        )

    def test_an_interrupted_copy_of_several_files_is_completed(self):
        (self.password.parent / "user").write_text("reports\n")
        # The state an interruption leaves: the first file copied, the second
        # only as a partial file.
        database = self.incoming / "worker/credentials/database"
        database.mkdir(parents=True)
        (database / "password").write_text("delivered-secret-value\n")
        (database / "user.partial").write_text("rep")
        self.assertEqual(self.admin(self.media), 0, self.stderr.getvalue())
        self.assertIn("password is already there", self.stdout.getvalue())
        self.assertIn(
            "[OK] incoming/worker/credentials/database/user\n", self.stdout.getvalue()
        )
        self.assertEqual(
            sorted(p.name for p in database.iterdir()), ["password", "user"]
        )
        self.assertEqual((database / "user").read_text(), "reports\n")

    def test_a_repeat_after_the_runtime_took_the_files_leaves_state_alone(self):
        self.assertEqual(self.admin(self.media), 0, self.stderr.getvalue())
        # The runtime command moved them from incoming/ to state/.
        state = self.host.lib / "cedar/state/worker/credentials/database/password"
        state.parent.mkdir(parents=True)
        shutil.move(
            str(self.incoming / "worker/credentials/database/password"), str(state)
        )
        self.assertEqual(self.admin(self.media), 0, self.stderr.getvalue())
        # The delivery is handed over again; the runtime command finds it
        # identical to state/ and names the component to run.
        self.assertEqual(state.read_text(), "delivered-secret-value\n")
        self.assertEqual(
            (self.incoming / "worker/credentials/database/password").read_text(),
            "delivered-secret-value\n",
        )

    def test_the_restarted_tools_hand_the_credentials_over(self):
        shutil.copytree(str(self.media / "worker"), str(self.delivery / "worker"))
        self.host.installed.clear()
        with self.assertRaises(Restarted):
            self.admin(self.delivery)
        self.assertFalse(self.incoming.joinpath("worker").exists())
        # The new process: the same delivery and the answers the first one read.
        (_, argv), _ = admin.os.execv.call_args
        self.assertEqual(self.admin(*argv[1:]), 0, self.stderr.getvalue())
        self.assertIn("[OK] credentials are in", self.stdout.getvalue())
        self.assertTrue(
            self.stdout.getvalue().endswith("PASS: cedar-admin completed\n")
        )

    def test_an_rpm_delivery_without_credentials_says_nothing_about_them(self):
        self.assertEqual(self.admin(self.delivery), 0, self.stderr.getvalue())
        self.assertNotIn("credentials", self.stdout.getvalue() + self.stderr.getvalue())
        self.assertFalse(self.incoming.joinpath("worker").exists())


@unittest.skipUnless(shutil.which("rpmbuild"), "rpmbuild is not installed")
class ToolsRpmTests(ProductFixture):
    def setUp(self):
        super().setUp()
        self.product_name = "cedar"
        self.write_product(copy.deepcopy(WORKER), version="1.2.3")
        self.process.side_effect = RUN

    def query(self, rpm, *args):
        return real(["rpm", "-qp", *args, str(rpm)]).stdout

    def test_tools_package_holds_the_command_and_what_it_imports(self):
        (rpm,) = bundle.build_tools()
        version = (self.source / "tools/VERSION").read_text().strip()
        self.assertEqual(rpm.name, f"cedar-tools-{version}-1.noarch.rpm")
        requires = self.query(rpm, "--requires").split()
        for package in ("python3", "python3-pyyaml", "util-linux", "rpm", "dnf"):
            self.assertIn(package, requires)
        self.assertIn(
            "removing cedar-tools is refused",
            self.query(rpm, "--queryformat", "%{PREUN}"),
        )
        dump = {
            line.split()[0]: line.split()
            for line in self.query(rpm, "--dump").splitlines()
        }
        libexec = "/usr/libexec/cedar-tools/"
        for installed, source in rpms.TOOLS_FILES.items():
            self.assertEqual(
                dump[libexec + installed][3], rpms.sha256(self.source / source)
            )
        self.assertEqual(dump["/usr/sbin/cedar-admin"][4], "0100755")
        self.assertEqual(dump["/usr/bin/cedar"][4], "0100755")
        self.assertEqual(dump[libexec + "scripts/prepare-host.sh"][4], "0100755")
        self.assertEqual(dump[libexec + "admin.py"][4], "0100644")
        self.assertIn(libexec + "bundle.yaml", dump)
        # The same content again is reused; other content needs a new tools/VERSION.
        self.assertEqual(bundle.build_tools(), [rpm])
        admin_py = self.source / "tools/admin.py"
        admin_py.write_text(admin_py.read_text() + "# changed\n")
        with self.assertRaisesRegex(rpms.RpmError, "give tools a new tools/VERSION"):
            bundle.build_tools()

    def test_the_packaged_files_are_enough_to_run_the_command(self):
        """The same layout as /usr/libexec/<product>-tools, run the way the wrapper runs it."""
        libexec = self.root / "libexec"
        for installed, source in rpms.TOOLS_FILES.items():
            (libexec / installed).parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(str(self.source / source), str(libexec / installed))
        (libexec / "bundle.yaml").write_text("product: cedar\n")
        for script, usage in (
            ("admin.py", "Usage: sudo cedar-admin <directory>"),
            ("runtime.py", "Usage: cedar [--environment <environment>] [<component>]"),
        ):
            with self.subTest(script=script):
                result = real(
                    [sys.executable, "-E", "-s", "-B", str(libexec / script), "--help"],
                )
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertTrue(result.stdout.startswith(usage), result.stdout)
        # removal_check.py as --remove starts it; no such component exists here.
        script = str(libexec / "removal_check.py")
        # This machine's own user manager must not decide the answer.
        failing = self.root / "failing"
        failing.mkdir()
        (failing / "systemctl").write_text("#!/bin/sh\nexit 1\n")
        (failing / "systemctl").chmod(0o755)
        with mock.patch.dict(os.environ, {"PATH": f"{failing}:{os.environ['PATH']}"}):
            result = real([sys.executable, "-E", "-s", "-B", script, "no-such"])
        self.assertEqual((result.returncode, result.stdout), (1, ""))
        self.assertIn("ERROR: systemctl --user failed", result.stderr)


if __name__ == "__main__":
    unittest.main()
