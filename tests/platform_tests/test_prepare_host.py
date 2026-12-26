"""Test host validation and idempotent labels using shell stubs, without root."""

import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[2]
# <product>-admin's real main and prepare_host around a scripts/prepare-host.sh
# below the temporary root. Delivery handling is left out; journal lines go to a
# file, because a test environment may not allow Unix sockets.
ADMIN = """
import os, pwd, sys
from pathlib import Path
sys.path[:0] = [sys.argv[1], sys.argv[1] + "/tools"]
import admin, host
root = Path(sys.argv[2])
(root / "bundle.yaml").write_text("product: orders\\n")
host.TOOLS, host.ETC, host.ROOT_UID = root, root, os.geteuid()
admin.JOURNAL = root / "journal"
def journal(self, record):
    with open(str(root / "journal.log"), "a") as stream:
        stream.write(self.format(record) + "\\n")
admin.output.JournalHandler.emit = journal
account = pwd.struct_passwd(("operator1", "x", 4321, 4321, "", "/", "/bin/bash"))
admin.install = lambda product, args: admin.prepare_host(product, account, 8443)
os.geteuid = lambda: 0
sys.exit(admin.main(["/mnt"]))
"""


class HostLabelTests(unittest.TestCase):
    def run_labels(self, old=False, correct=False, conflict=False):
        script = (
            Path(__file__).resolve().parents[2] / "scripts/prepare-host.sh"
        ).read_text()
        block = script[
            script.index("# SELinux: Podman storage") : script.index(
                "# The user's systemd manager"
            )
        ]
        stubs = r"""
user=operator1
install_root=/var/lib/myproduct
container_home=$install_root/storage/containers
die() { echo "ERROR: $*" >&2; exit 1; }
semanage() {
    if [[ $* == 'fcontext -l -C' ]]; then
        [[ $old == 0 ]] || echo "$install_root = /home"
        [[ $correct == 0 ]] || echo "$install_root/storage/containers = /var/lib/containers"
        return 0
    fi
    echo "semanage $*"
    [[ $conflict == 0 ]] || return 1
    correct=1
}
id() { echo myproduct; }
prepare_install_directories() { echo "prepare_install_directories"; }
"""
        settings = f"old={int(old)}; correct={int(correct)}; conflict={int(conflict)}\n"
        return subprocess.run(
            ["bash", "-eu", "-c", settings + stubs + block + block],
            check=False,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            universal_newlines=True,
        )

    def test_fresh_rule_added_once_before_home_preparation(self):
        result = self.run_labels()
        self.assertEqual(result.returncode, 0, result.stdout)
        self.assertEqual(result.stdout.count("semanage fcontext -a"), 1)
        self.assertIn(
            "-e /var/lib/containers /var/lib/myproduct/storage/containers",
            result.stdout,
        )
        self.assertLess(
            result.stdout.index("fcontext -a"),
            result.stdout.index("prepare_install_directories"),
        )
        self.assertEqual(result.stdout.count("prepare_install_directories"), 2)

    def test_old_home_rule_requires_manual_removal(self):
        result = self.run_labels(old=True)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("Unexpected SELinux equivalence", result.stdout)
        self.assertIn("Remove it manually", result.stdout)
        self.assertNotIn("fcontext -d", result.stdout)
        self.assertNotIn("restorecon", result.stdout)
        self.assertNotIn("prepare_install_directories", result.stdout)

    def test_existing_rule_is_not_added_again(self):
        result = self.run_labels(correct=True)
        self.assertEqual(result.returncode, 0, result.stdout)
        self.assertNotIn("semanage fcontext", result.stdout)

    def test_conflicting_policy_stops_before_relabel(self):
        result = self.run_labels(conflict=True)
        self.assertNotEqual(result.returncode, 0)
        self.assertNotIn("restorecon", result.stdout)
        self.assertNotIn("prepare_install_directories", result.stdout)


class HostBoundaryTests(unittest.TestCase):
    """The real shell functions delegate every descendant mutation unprivileged."""

    def run_home(self, failure=0):
        script = Path(__file__).resolve().parents[2] / "scripts/prepare-host.sh"
        return subprocess.run(
            [
                "bash",
                "-eu",
                "-c",
                r"""
source "$1"
service_uid=12345
service_gid=12346
install_root=/var/lib/orders
container_home=$install_root/storage/containers
calls=0
failure=$2
# The function's arguments are independent of this shell's positional args.
setpriv() {
    calls=$((calls + 1))
    printf '%s\n' "setpriv $*"
    [[ $calls != "$failure" ]]
}
prepare_install_directories
echo later-host-actions
""",
                "probe",
                str(script),
                str(failure),
            ],
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            universal_newlines=True,
            check=False,
        )

    def test_all_home_commands_drop_identity_groups_and_capabilities(self):
        result = self.run_home()
        self.assertEqual(result.returncode, 0, result.stdout)
        lines = result.stdout.splitlines()
        prefix = (
            "setpriv --reuid=12345 --regid=12346 --clear-groups "
            "--inh-caps=-all --ambient-caps=-all --bounding-set=-all --no-new-privs -- "
        )
        self.assertEqual(
            lines,
            [
                prefix + "python3 -B - /var/lib/orders",
                prefix
                + "restorecon -R -e /var/lib/orders/storage/containers/storage "
                + "/var/lib/orders/state /var/lib/orders/config /var/lib/orders/storage",
                prefix + "restorecon /var/lib/orders/storage/containers/storage",
                "later-host-actions",
            ],
        )

    def test_each_failure_stops_without_root_retry_or_later_actions(self):
        for failure in (1, 2, 3):
            with self.subTest(failure=failure):
                result = self.run_home(failure)
                self.assertNotEqual(result.returncode, 0)
                self.assertEqual(result.stdout.count("setpriv --"), failure)
                self.assertIn("inspect /var/lib/orders", result.stdout)
                self.assertNotIn("later-host-actions", result.stdout)

    def run_root_block(self, prepare, getfacl=":", foreign=""):
        """Run the root/account-directory checks against a disposable anchor.

        getfacl is the shell command that answers for the host's getfacl.
        foreign names the directory whose owner is reported as another account.
        """
        script = (
            Path(__file__).resolve().parents[2] / "scripts/prepare-host.sh"
        ).read_text()
        block = script[
            script.index("if [[ ! -e $install_root") : script.index(
                "# Keep ID mappings"
            )
        ]
        with tempfile.TemporaryDirectory() as directory:
            base = Path(directory)
            root = base / "orders"
            outside = base / "outside"
            outside.mkdir(mode=0o755)
            prepare(root, outside)
            result = subprocess.run(
                [
                    "bash",
                    "-eu",
                    "-c",
                    "install_root=$1\nservice_uid=$2\nservice_gid=$2\nforeign=$3\nuser=operator1\nproduct=orders\n"
                    'die() { echo "ERROR: $*"; exit 1; }\n'
                    'stat() { if [[ $1 == -c && $2 == %u && $3 == "$install_root" ]]; then echo 0; elif [[ $1 == -c && $2 == %u && $3 == "$install_root/$foreign" ]]; then echo $((service_uid + 1)); else command stat "$@"; fi; }\n'
                    "getfacl() { "
                    + getfacl
                    + '; }\nchown() { echo "chown $*"; }\nchmod() { echo "chmod $*"; }\n'
                    + block.replace("/etc/systemd/system", str(base / "etc")),
                    "probe",
                    str(root),
                    str(os.geteuid()),
                    foreign,
                ],
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                universal_newlines=True,
                check=False,
            )
            return result, sorted(path.name for path in outside.iterdir())

    def test_a_linked_root_or_state_is_refused_before_changes(self):
        def link(root, outside):
            root.symlink_to(outside)

        def linked_state(root, outside):
            root.mkdir(mode=0o755)
            (root / "state").symlink_to(outside)

        for prepare, message in (
            (link, "must be a root-owned directory"),
            (linked_state, "belongs to another account"),
        ):
            with self.subTest(case=prepare.__name__):
                result, outside = self.run_root_block(prepare)
                self.assertNotEqual(result.returncode, 0)
                self.assertIn(message, result.stdout)
                self.assertNotIn("chown", result.stdout)
                self.assertNotIn("chmod", result.stdout)
                self.assertEqual(outside, [])

    def test_a_directory_of_another_account_is_refused_before_changes(self):
        names = ("state", "incoming", "config", "storage")

        def existing(root, outside):
            root.mkdir(mode=0o755)
            for name in names:
                (root / name).mkdir(mode=0o755)

        # The account's own directories are accepted.
        result, _ = self.run_root_block(existing)
        self.assertEqual(result.returncode, 0, result.stdout)
        self.assertEqual(result.stdout.count("chmod 0700 "), len(names))
        for name in names:
            with self.subTest(name):
                result, _ = self.run_root_block(existing, foreign=name)
                self.assertNotEqual(result.returncode, 0)
                self.assertIn(
                    f"/orders/{name} belongs to another account", result.stdout
                )
                self.assertNotIn("chown", result.stdout)
                self.assertNotIn("chmod", result.stdout)

    def test_an_acl_or_a_failed_acl_check_stops_before_changes(self):
        """No output means no ACL only when getfacl itself succeeded."""

        def existing(root, outside):
            root.mkdir(mode=0o755)
            (root / "state").mkdir(mode=0o755)

        result, _ = self.run_root_block(existing)
        self.assertEqual(result.returncode, 0, result.stdout)
        self.assertIn("chmod 0700 ", result.stdout)
        for getfacl, message in (
            ("echo user:1234:rwx", "Remove the ACL on "),
            ("return 1", "Cannot read the ACL on "),
            ("echo user:1234:rwx; return 1", "Cannot read the ACL on "),
        ):
            with self.subTest(getfacl=getfacl):
                result, _ = self.run_root_block(existing, getfacl)
                self.assertNotEqual(result.returncode, 0)
                self.assertIn("ERROR: " + message, result.stdout)
                self.assertIn("/orders", result.stdout)
                self.assertNotIn("chown", result.stdout)
                self.assertNotIn("chmod", result.stdout)

    def test_fresh_root_creates_only_the_four_account_directories(self):
        def fresh(root, outside):
            pass

        result, _ = self.run_root_block(fresh)
        self.assertEqual(result.returncode, 0, result.stdout)
        for name in ("state", "incoming", "config", "storage"):
            self.assertIn("chown -h ", result.stdout)
            self.assertIn("chmod 0700 ", result.stdout)
            self.assertIn("/orders/" + name, result.stdout)


class HostUserManagerTests(unittest.TestCase):
    """The persistent drop-in is the one place services get their storage.

    The systemctl stub models a user manager: start/restart reread the drop-in
    unless broken, and show-environment reports what the manager carries.
    """

    EXPECTED = "XDG_CONFIG_HOME=/var/lib/orders/config\nXDG_DATA_HOME=/var/lib/orders/storage\n"

    def run_dropin(
        self,
        existing=None,
        other=False,
        active=False,
        current="",
        broken=False,
        arrange=lambda etc: None,
        admin=False,
    ):
        """Run the drop-in steps; with admin, as <product>-admin runs them."""
        script = (ROOT / "scripts/prepare-host.sh").read_text()
        journal = script[script.index("audit() {") : script.index("[[ $port -ge 1024")]
        guard = script[
            script.index("dropin_dir=/etc") : script.index(
                "# The root creates the account's directories"
            )
        ]
        function = script[
            script.index("write_unit_settings() {") : script.index(
                "# Also used by the disposable"
            )
        ]
        block = script[
            script.index("# The user's systemd manager") : script.index(
                "printf 'HOST-PHASE: firewall"
            )
        ]
        stubs = r"""
die() { echo "ERROR: $*"; exit 1; }
loginctl() { echo "loginctl $*"; }
systemctl() {
    echo "systemctl $*" >> "$state/calls"
    case "$*" in
        "is-active --quiet user@4321.service") [[ -f $state/active ]];;
        "start user@4321.service"|"restart user@4321.service")
            touch "$state/active"
            if [[ $broken == 0 && -f $dropin ]]; then
                printf 'XDG_CONFIG_HOME=/var/lib/orders/config
XDG_DATA_HOME=/var/lib/orders/storage
' > "$state/env"
            fi;;
        "--user -M operator1@ show-environment") cat "$state/env";;
        *) :;;
    esac
}
"""
        with tempfile.TemporaryDirectory() as directory:
            etc = Path(directory) / "etc"
            state = Path(directory) / "manager"
            state.mkdir()
            (state / "env").write_text(current)
            (state / "calls").write_text("")
            if active:
                (state / "active").write_text("")
            dropins = etc / "user@4321.service.d"
            dropins.mkdir(parents=True)
            if existing is not None:
                (dropins / "podman-offline-orders.conf").write_text(existing)
            if other:
                (dropins / "podman-offline-shop.conf").write_text("")
            arrange(etc)
            steps = (
                "service_uid=4321\nuser=operator1\nproduct=orders\nport=8443\n"
                "install_root=/var/lib/orders\n"
                f"state='{state}'\nbroken={int(broken)}\n"
                + stubs
                + (function + guard + (journal if admin else "") + block).replace(
                    "/etc/systemd/system", str(etc)
                )
            )
            command = ["bash", "-eu", "-c", steps]
            environment = dict(os.environ)
            if admin:
                programs = Path(directory) / "bin"
                programs.mkdir(exist_ok=True)
                for name, action in (
                    ("logger", f'printf "%s\\n" "$*" >> \'{directory}/journal.log\''),
                    ("systemd-tmpfiles", ":"),
                    ("journalctl", ":"),
                ):
                    (programs / name).write_text(f"#!/bin/sh\n{action}\n")
                    (programs / name).chmod(0o755)
                environment["PATH"] = f"{programs}:{environment['PATH']}"
                (Path(directory) / "scripts").mkdir()
                (Path(directory) / "scripts/prepare-host.sh").write_text(
                    "set -euo pipefail\n" + steps
                )
                command = [sys.executable, "-B", "-c", ADMIN, str(ROOT), directory]
            result = subprocess.run(
                command,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                universal_newlines=True,
                check=False,
                env=environment,
            )
            log = Path(directory) / "journal.log"
            self.journal = log.read_text() if log.exists() else ""
            written = dropins / "podman-offline-orders.conf"
            runtime = etc / "user-runtime-dir@4321.service.d/podman-offline-orders.conf"
            self.runtime_text = runtime.read_text() if runtime.exists() else None
            self.modes = [
                path.stat().st_mode & 0o777
                for path in (written, runtime, runtime.parent)
                if path.exists()
            ]
            self.assertEqual(list(etc.rglob("*.tmp")), [])
            calls = (state / "calls").read_text().splitlines()
            return (
                result,
                written.read_text() if written.exists() else None,
                calls,
            )

    def dropin_text(self):
        result, text, _ = self.run_dropin()
        self.assertEqual(result.returncode, 0, result.stdout)
        assert text is not None
        return text

    def test_fresh_dropin_sets_both_variables_and_restarts_a_running_manager(self):
        result, text, calls = self.run_dropin(active=True, current="PATH=/usr/bin\n")
        self.assertEqual(result.returncode, 0, result.stdout)
        assert text is not None
        self.assertIn(
            "Environment=XDG_CONFIG_HOME=/var/lib/orders/config "
            "XDG_DATA_HOME=/var/lib/orders/storage",
            text,
        )
        self.assertIn("systemctl restart user@4321.service", calls)

    def test_every_run_lets_the_account_start_at_boot_without_a_login(self):
        """A running manager hides a missing linger until the next restart."""
        current = self.EXPECTED
        for label, options in (
            ("first run", {}),
            ("first run in a login", {"active": True, "current": "PATH=/usr/bin\n"}),
            (
                "repeat",
                {"existing": self.dropin_text(), "active": True, "current": current},
            ),
        ):
            with self.subTest(label):
                result, _, _ = self.run_dropin(**options)
                self.assertEqual(result.returncode, 0, result.stdout)
                self.assertEqual(
                    [
                        line
                        for line in result.stdout.splitlines()
                        if line.startswith("loginctl")
                    ],
                    ["loginctl enable-linger operator1"],
                )

    def test_repeat_after_interrupted_activation_restarts_the_manager(self):
        """The drop-in exists, but the manager still has the old environment."""
        result, _, calls = self.run_dropin(
            existing=self.dropin_text(), active=True, current="PATH=/usr/bin\n"
        )
        self.assertEqual(result.returncode, 0, result.stdout)
        self.assertIn("systemctl restart user@4321.service", calls)

    def test_active_manager_with_the_settings_is_not_restarted(self):
        result, _, calls = self.run_dropin(
            existing=self.dropin_text(), active=True, current=self.EXPECTED
        )
        self.assertEqual(result.returncode, 0, result.stdout)
        self.assertFalse(
            [call for call in calls if "restart" in call or " start " in call]
        )

    def test_stopped_manager_is_started_not_restarted(self):
        result, _, calls = self.run_dropin()
        self.assertEqual(result.returncode, 0, result.stdout)
        self.assertIn("systemctl start user@4321.service", calls)
        self.assertNotIn("systemctl restart user@4321.service", calls)

    def test_manager_without_the_settings_after_activation_fails(self):
        result, _, _ = self.run_dropin(active=True, broken=True)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("does not use /var/lib/orders/config", result.stdout)

    def test_a_denied_start_at_boot_is_followed_by_a_new_one(self):
        """Either of the manager's two units can fail while fapolicyd starts."""
        text = self.dropin_text()
        self.assertIn("[Service]\n", text)
        self.assertEqual(text.splitlines()[-1], "Restart=on-failure")
        assert self.runtime_text is not None
        self.assertEqual(
            self.runtime_text.splitlines()[1:],
            [
                "[Unit]",
                "After=fapolicyd.service",
                "OnFailure=user@4321.service",
            ],
        )
        self.assertEqual(self.modes, [0o644, 0o644, 0o755])

    def test_other_settings_beside_the_same_directories_are_written_again(self):
        """Settings of another tools version; the manager is not restarted."""
        text = self.dropin_text()
        result, now, calls = self.run_dropin(
            existing=text.replace("Restart=on-failure\n", ""),
            active=True,
            current=self.EXPECTED,
        )
        self.assertEqual(result.returncode, 0, result.stdout)
        self.assertEqual(now, text)
        self.assertIn("systemctl daemon-reload", calls)
        self.assertNotIn("systemctl restart user@4321.service", calls)

    def test_a_line_of_someone_else_is_refused_and_kept(self):
        text = self.dropin_text()
        extra = text + "Environment=XDG_DATA_HOME=/other\n"
        result, now, calls = self.run_dropin(existing=extra)
        self.assertNotEqual(result.returncode, 0)
        self.assertNotIn("/other", result.stdout)
        self.assertIn("user@4321.service.d/podman-offline-orders.conf", result.stdout)
        self.assertEqual((now, calls), (extra, []))

        def runtime(etc):
            directory = etc / "user-runtime-dir@4321.service.d"
            directory.mkdir()
            (directory / "podman-offline-orders.conf").write_text("[Unit]\nWants=x\n")

        result, _, calls = self.run_dropin(arrange=runtime)
        self.assertNotEqual(result.returncode, 0)
        self.assertNotIn("Wants=x", result.stdout)
        self.assertEqual(self.runtime_text, "[Unit]\nWants=x\n")
        self.assertEqual(calls, [])

    def test_admin_refuses_unexpected_settings_without_showing_them(self):
        """A drop-in can hold a private value, and the output is sent for help."""
        text = self.dropin_text()
        runtime_text = self.runtime_text
        assert runtime_text is not None
        marker = "synthetic-marker-5f1c"
        private = f"Environment=PROXY=https://user:{marker}@proxy\n"

        def runtime(etc, content=runtime_text + private):
            directory = etc / "user-runtime-dir@4321.service.d"
            directory.mkdir()
            (directory / "podman-offline-orders.conf").write_text(content)

        for unit, existing, arrange in (
            ("user@4321", text + private, lambda etc: None),
            ("user-runtime-dir@4321", None, runtime),
        ):
            with self.subTest(unit=unit):
                result, now, calls = self.run_dropin(
                    existing, arrange=arrange, admin=True
                )
                self.assertEqual(result.returncode, 1, result.stdout)
                self.assertNotIn(marker, result.stdout + self.journal)
                self.assertIn(
                    f"{unit}.service.d/podman-offline-orders.conf has settings",
                    result.stdout,
                )
                self.assertIn("Host preparation stopped", result.stdout)
                self.assertIn("8443: failed (exit 1)", self.journal)
                self.assertIn("orders-admin /mnt: failed", self.journal)
                self.assertEqual(calls, [])
                if unit == "user@4321":
                    self.assertEqual((now, self.runtime_text), (text + private, None))
                else:
                    self.assertEqual(self.runtime_text, runtime_text + private)
        # Both files as written, and a valid subset of each, are accepted.
        for existing, runtime_now in (
            (text, runtime_text),
            (
                text.replace("Restart=on-failure\n", ""),
                runtime_text.replace("After=fapolicyd.service\n", ""),
            ),
        ):
            result, now, calls = self.run_dropin(
                existing=existing,
                arrange=lambda etc, content=runtime_now: runtime(etc, content),
                admin=True,
            )
            self.assertEqual(result.returncode, 0, result.stdout)
            self.assertEqual((now, self.runtime_text), (text, runtime_text))
            self.assertIn("systemctl start user@4321.service", calls)
            self.assertIn("orders-admin /mnt: completed", self.journal)

    def test_an_unreadable_dropin_is_not_reported_as_a_difference(self):
        text = self.dropin_text()

        def failing(etc):
            """grep's exit status and message for an input/output error."""
            program = etc.parent / "bin/grep"
            program.parent.mkdir(exist_ok=True)
            program.write_text(
                "#!/bin/sh\necho 'synthetic-marker-5f1c'\n"
                "echo 'grep: read error' >&2\nexit 2\n"
            )
            program.chmod(0o755)

        result, now, calls = self.run_dropin(existing=text, arrange=failing, admin=True)
        self.assertEqual(result.returncode, 1, result.stdout)
        self.assertIn("orders.conf could not be read", result.stdout)
        self.assertNotIn("has settings", result.stdout)
        self.assertNotIn("synthetic-marker", result.stdout + self.journal)
        self.assertEqual((now, calls), (text, []))

    def test_nothing_is_written_through_a_leftover_and_modes_are_repaired(self):
        text = self.dropin_text()
        for link in (os.symlink, os.link):
            with self.subTest(link=link.__name__):

                def leftover(etc, link=link):
                    victim = etc / "victim"
                    victim.write_text("kept")
                    dropins = etc / "user@4321.service.d"
                    link(victim, dropins / "podman-offline-orders.conf.tmp")
                    (dropins / "podman-offline-orders.conf").chmod(0o666)
                    self.victim = os.open(str(victim), os.O_RDONLY)

                result, now, _ = self.run_dropin(existing=text, arrange=leftover)
                self.assertEqual(result.returncode, 0, result.stdout)
                self.assertEqual(os.read(self.victim, 99), b"kept")
                os.close(self.victim)
                self.assertEqual(now, text)
                self.assertEqual(self.modes, [0o644, 0o644, 0o755])

    def test_traces_of_another_product_are_refused(self):
        def beside(etc):
            directory = etc / "user-runtime-dir@4321.service.d"
            directory.mkdir()
            (directory / "podman-offline-shop.conf").write_text("")

        def dangling(etc):
            (etc / "user@4321.service.d/podman-offline-shop.conf").symlink_to("gone")

        for arrange in (beside, dangling):
            with self.subTest(arrange=arrange.__name__):
                result, text, calls = self.run_dropin(arrange=arrange)
                self.assertNotEqual(result.returncode, 0)
                self.assertIn("already runs another product", result.stdout)
                self.assertEqual((text, calls), (None, []))

    def test_changed_dropin_or_second_product_is_refused(self):
        result, text, calls = self.run_dropin(existing="[Service]\nEnvironment=X=1\n")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("has settings this command does not write", result.stdout)
        self.assertEqual(text, "[Service]\nEnvironment=X=1\n")
        self.assertIsNone(self.runtime_text)
        self.assertEqual(calls, [])
        result, text, calls = self.run_dropin(other=True)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("already runs another product", result.stdout)
        self.assertIsNone(text)
        self.assertEqual(calls, [])


class HostPortTests(unittest.TestCase):
    def run_arguments(self, args, product=None):
        """Run only the argument block, as scripts/prepare-host.sh of a release."""
        script = (
            Path(__file__).resolve().parents[2] / "scripts/prepare-host.sh"
        ).read_text()
        block = script[script.index("# Arguments:") : script.index("for command in")]
        with tempfile.TemporaryDirectory() as directory:
            release = Path(directory)
            (release / "scripts").mkdir()
            if product:
                # Serialized like bundle.py, which quotes values such as 'on'.
                (release / "bundle.yaml").write_text(
                    yaml.safe_dump(
                        {"name": "app", "product": product, "version": "1.0.0"},
                        sort_keys=False,
                    )
                )
            return subprocess.run(
                [
                    "bash",
                    "-eu",
                    "-c",
                    'die() { echo "ERROR: $*"; exit 1; }\n'
                    + block
                    + 'echo "user=$user port=$port product=$product"\n',
                    str(release / "scripts/prepare-host.sh"),
                ]
                + args,
                check=False,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                universal_newlines=True,
            )

    def test_required_port_account_and_bounds(self):
        for args, valid in (
            ([], False),
            (["--port", "8443"], False),
            (["--user", "operator1"], False),
            (["--port", "1024"], True),
            (["--port", "65535"], True),
            (["--port", "8443"], True),
            (["--port", "1023"], False),
            (["--port", "65536"], False),
            (["--port", "999999999999999999"], False),
            (["--port", "abc"], False),
            (["config.yaml"], False),
            (["--port", "8443", "extra"], False),
            (["--port"], False),
            (["--port", "8443", "--user"], False),
            (["--port", "8443", "--port", "9443"], False),
            (["--port", "8443", "--user", "a", "--user", "b"], False),
        ):
            with self.subTest(args=args):
                if valid:
                    args = args + ["--user", "operator1"]
                result = self.run_arguments(args)
                self.assertEqual(result.returncode == 0, valid, result.stdout)
                if not valid:
                    self.assertIn("ERROR:", result.stdout)

    def test_account_is_explicit_and_independent_of_the_product(self):
        """The product names the root; the account is any existing login name."""
        cases = (
            (
                ["--user", "operator1"],
                None,
                "user=operator1 port=8443 product=myproduct",
            ),
            (
                ["--user", "Ops.User"],
                "hubbabubba",
                "user=Ops.User port=8443 product=hubbabubba",
            ),
            (["--user", "svc-shop"], "on", "user=svc-shop port=8443 product=on"),
        )
        for extra, product, expected in cases:
            with self.subTest(extra=extra, product=product):
                result = self.run_arguments(["--port", "8443"] + extra, product)
                self.assertEqual(result.returncode, 0, result.stdout)
                self.assertEqual(result.stdout.strip(), expected)
        for user in ("1shop", "a" * 33, "shop;id", "../x", ""):
            with self.subTest(user=user):
                result = self.run_arguments(["--port", "8443", "--user", user])
                self.assertNotEqual(result.returncode, 0)
                self.assertIn("ERROR", result.stdout)

    def test_an_open_port_is_not_added_again(self):
        """firewalld warns ALREADY_ENABLED on a repeated add; query first."""
        script = (
            Path(__file__).resolve().parents[2] / "scripts/prepare-host.sh"
        ).read_text()
        start = script.index("printf 'HOST-PHASE: firewall")
        block = script[start : script.index("firewall-cmd --reload", start)]
        query, add = (
            "--permanent --query-port=8443/tcp",
            "--permanent --add-port=8443/tcp",
        )
        for already_open, calls in ((True, [query]), (False, [query, add])):
            with self.subTest(already_open=already_open):
                # The stub logs each call; a query answers whether the port is open.
                stub = (
                    'firewall-cmd() { echo "$*"; '
                    "[[ $2 != --query-port=* || $open == 1 ]]; }\n"
                    "port=8443\nopen=" + ("1" if already_open else "0") + "\n"
                )
                result = subprocess.run(
                    ["bash", "-eu", "-c", stub + block.replace(" >/dev/null", "")],
                    check=False,
                    stdout=subprocess.PIPE,
                    stderr=subprocess.DEVNULL,
                    universal_newlines=True,
                )
                self.assertEqual(result.returncode, 0)
                self.assertEqual(result.stdout.splitlines(), calls)


class HostFapolicydTests(unittest.TestCase):
    """Only a warning: fapolicyd's settings belong to the host's baseline."""

    def run_check(self, content):
        script = (
            Path(__file__).resolve().parents[2] / "scripts/prepare-host.sh"
        ).read_text()
        block = script[
            script.index("# fapolicyd:") : script.index(
                "# The account must already exist"
            )
        ]
        with tempfile.TemporaryDirectory() as directory:
            conf = Path(directory) / "fapolicyd.conf"
            if content is not None:
                conf.write_text(content)
            block = block.replace("/etc/fapolicyd/fapolicyd.conf", str(conf))
            return subprocess.run(
                ["bash", "-eu", "-c", block],
                check=False,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                universal_newlines=True,
            )

    def test_small_or_missing_subject_cache_warns_without_failing(self):
        for content, shown in (
            ("permissive = 0\nsubj_cache_size = 4099\n", "4099"),
            ("permissive = 0\n", "unset"),
            ("subj_cache_size = 16381\nsubj_cache_size = 8191\n", "8191"),
        ):
            with self.subTest(content=content):
                result = self.run_check(content)
                self.assertEqual(result.returncode, 0, result.stdout)
                self.assertIn(
                    "WARNING: fapolicyd subj_cache_size is " + shown, result.stdout
                )

    def test_large_cache_or_no_fapolicyd_is_silent(self):
        for content in ("subj_cache_size = 16381\n", " subj_cache_size=32749 \n", None):
            with self.subTest(content=content):
                result = self.run_check(content)
                self.assertEqual(result.returncode, 0, result.stdout)
                self.assertEqual(result.stdout, "")


class HostAuditTests(unittest.TestCase):
    """prepare-host.sh records its start and result with logger."""

    def run_audit(self, body):
        script = (
            Path(__file__).resolve().parents[2] / "scripts/prepare-host.sh"
        ).read_text()
        block = script[
            script.index("audit() {") : script.index("trap audit_result EXIT")
        ]
        block += "trap audit_result EXIT\n"
        with tempfile.TemporaryDirectory() as directory:
            stub = Path(directory) / "logger"
            stub.write_text('#!/bin/sh\necho "$*" >> "$LOGGER_OUT"\n')
            stub.chmod(0o755)
            out = Path(directory) / "out"
            subprocess.run(
                ["bash", "-c", "product=shop user=ops port=9443\n" + block + body],
                check=False,
                env=dict(
                    os.environ,
                    PATH=directory + ":" + os.environ["PATH"],
                    LOGGER_OUT=str(out),
                ),
            )
            return out.read_text().splitlines()

    def test_start_and_result_reach_the_journal(self):
        for body, result in (("true", "completed"), ("exit 3", "failed (exit 3)")):
            with self.subTest(result=result):
                self.assertEqual(
                    self.run_audit(body),
                    [
                        "-t shop -- prepare-host --user ops --port 9443: started",
                        "-t shop -- prepare-host --user ops --port 9443: " + result,
                    ],
                )

    def test_missing_logger_does_not_stop_preparation(self):
        script = (
            Path(__file__).resolve().parents[2] / "scripts/prepare-host.sh"
        ).read_text()
        block = script[script.index("audit() {") : script.index("audit_result() {")]
        result = subprocess.run(
            [
                shutil.which("bash"),
                "-euc",
                "product=shop\n" + block + 'audit "x"; echo done',
            ],
            check=False,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            universal_newlines=True,
            env=dict(os.environ, PATH="/nonexistent"),
        )
        self.assertEqual(
            (result.returncode, result.stdout, result.stderr), (0, "done\n", "")
        )
