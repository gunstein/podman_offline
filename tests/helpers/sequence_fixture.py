"""One simulated host that runs both product commands and the real deploy.sh code.

<product>-admin, <product>, removal_check.py and each release's deployment
package run for real, in this process, on temporary directories. Only what they
start is simulated here: the RPM database and dnf, systemd's user units and
Podman's volumes and pods. The simulation keeps its own record of who started
what on which data, so a test need not ask the product.

A command can be killed before any change it makes. Nothing runs after that
point, no cleanup either, as when the process is killed or the power fails.
"""

import contextlib
import copy
import hashlib
import io
import json
import os
import pwd
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path
from unittest import mock

import yaml
from deployment import cli, common, layout, output

from helpers.deploy_fixture import REAL_RUN
from helpers.product_fixture import ProductFixture, claim, pod, postgres, route

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "tools"))
import admin  # pyright: ignore[reportMissingImports] - tools/ is added above
import host  # pyright: ignore[reportMissingImports] - tools/ is added above
import removal_check  # pyright: ignore[reportMissingImports] - tools/ is added above
import runtime  # pyright: ignore[reportMissingImports] - tools/ is added above

ACCOUNT = pwd.struct_passwd(
    ("operator-a", "x", 1000, 1000, "", "/home/operator-a", "/bin/bash")
)
# The version of each build: a new build of one version, then two newer versions.
VERSIONS = {1: "1.0.0", 2: "1.0.0", 3: "1.1.0", 4: "1.2.0"}
WORKER_KEY = b"delivered-worker-key"


class Killed(BaseException):
    """The command stopped here; BaseException, so no error handling sees it."""


def components(build):
    """A gateway, an app with a database and a worker with a delivered key.

    Every component requires the gateway in the version of its own build, or
    newer. orders-legacy is a volume only the first two builds declare.
    """
    release = {"RELEASE": f"{VERSIONS[build]}-{build}"}
    legacy = ["orders-legacy"] if build <= 2 else []
    return {
        "web": {
            "role": "gateway",
            "defaults": {
                "PUBLIC_ORIGIN": "https://shop.test:9443",
                "HTTPS_PORT": 9443,
                "IP_ADDRESS": "127.0.0.1",
            },
            "manifests": [
                pod(
                    "web-proxy",
                    "localhost/web:1",
                    ["pvc:web-routes"],
                    dict(release, PORT="@@HTTPS_PORT@@", ADDRESS="@@IP_ADDRESS@@"),
                    hostname="@@PUBLIC_HOSTNAME@@",
                )
            ],
        },
        "orders": {
            "defaults": {
                "DB_USER": "orders",
                "SECRET_FILES": {
                    "orders-database-password": [
                        {"path": "credentials/database", "generate": ["password"]}
                    ]
                },
            },
            "manifests": [
                *[claim(name) for name in ["orders-data", *legacy]],
                postgres("orders"),
                pod(
                    "orders-web",
                    "localhost/orders:1",
                    ["pvc:" + name for name in legacy],
                    release,
                ),
            ],
            "route": route("orders", "/orders", "orders-web:8000"),
        },
        "worker": {
            "defaults": {"SECRET_FILES": {"worker-key": [{"path": "credentials/key"}]}},
            "manifests": [
                claim("worker-data"),
                pod(
                    "worker-job",
                    "localhost/worker:1",
                    ["pvc:worker-data", "secret:worker-key"],
                    release,
                ),
            ],
        },
    }


def release_key(text):
    """1.0.0-2 as a sort key: version, then build."""
    version, build = text.split("-")
    return [int(number) for number in version.split(".")] + [int(build)]


class SequenceFixture(ProductFixture):
    def setUp(self):
        super().setUp()
        self.product_name = "cedar"
        self.trees = {}  # (component, build, changed) -> unpacked release
        for build, version in VERSIONS.items():
            shutil.rmtree(str(self.source), ignore_errors=True)
            self.write_product(components(build), version=version)
            for name, tree in self.build_and_unpack(build=build).items():
                self.trees[name, build, False] = tree
                changed = self.root / "changed" / tree.name
                shutil.copytree(str(tree), str(changed))
                (changed / "notes.txt").write_text("built again\n")
                self.trees[name, build, True] = changed
        self.dumps = {}  # tree -> its rpm --dump, computed once
        self.lib = self.root / "var-lib"
        self.product = self.lib / "cedar"
        self.quadlets = self.product / "config/containers/systemd"
        self.etc = self.root / "etc"
        self.reset()
        self.patch_host()

    def reset(self):
        """A host where only the tools are installed."""
        for path in (self.lib, self.etc, self.root / "home/.cedar"):
            shutil.rmtree(str(path), ignore_errors=True)
        self.lib.mkdir()
        self.etc.mkdir()
        self.rpms = {}  # installed package name -> its fake RPM file's content
        self.loaded = set()  # units systemd knows since its last reload
        self.running = {}  # component -> (release, pod names)
        self.deploy_stdout = io.StringIO()  # of every deploy.sh in the last command
        self.left_pods = []  # pods that outlive their unit
        self.volumes = {}  # name -> None for generated content, else a data record
        self.serial = 0  # numbers each data volume ever created
        self.violations = []  # what the simulated services found wrong
        self.broken = set()  # (component, build) that never starts
        self.kill_at = None  # the change to be killed at, counted from 1
        self.changes = 0
        self.armed = False  # a product command runs; its changes are counted
        self.dead = False

    def patch_host(self):
        tools = self.root / "tools"
        tools.mkdir()
        (tools / "bundle.yaml").write_text("product: cedar\n")
        temporary = self.root / "tmp"
        temporary.mkdir()
        (self.root / "run").mkdir()
        self.process.side_effect = self.command
        for patch in (
            mock.patch.multiple(
                host,
                TOOLS=tools,
                LIB=self.lib,
                ETC=self.etc,
                VAR_TMP=self.root,
                ROOT_UID=self.root.stat().st_uid,
            ),
            mock.patch.multiple(
                admin,
                JOURNAL=self.root / "journal",
                RUN=self.root / "run",
                TRUST_WAIT=0,
                # Reads only, and has its own tests; so has run_bounded.
                preflight=lambda *arguments: [],
                run_bounded=lambda command, seconds: self.command(
                    command, universal_newlines=True
                ),
            ),
            mock.patch.multiple(
                common, STATE=self.product / "state", QUADLET_DIR=self.quadlets
            ),
            mock.patch.object(layout, "initialize"),
            mock.patch.object(pwd, "getpwnam", return_value=ACCOUNT),
            mock.patch.object(pwd, "getpwuid", return_value=ACCOUNT),
            mock.patch.object(host, "small_disks", return_value=[]),
            mock.patch.object(tempfile, "tempdir", str(temporary)),
        ):
            self.stack.enter_context(patch)
        for name in ("replace", "unlink", "rmdir", "mkdir", "link"):
            self.stack.enter_context(
                mock.patch.object(os, name, self.counted(getattr(os, name)))
            )
        self.stack.enter_context(
            mock.patch.object(Path, "write_text", self.counted(Path.write_text))
        )
        # Older Pythons bind os.unlink here before it is replaced above.
        self.stack.enter_context(
            mock.patch.object(Path, "unlink", lambda path: os.unlink(str(path)))
        )

    # Killing ------------------------------------------------------------

    def counted(self, function):
        def change(*arguments, **options):
            self.change()
            return function(*arguments, **options)

        return change

    def change(self):
        """Called before every change; the command can end here."""
        if not self.armed:
            return
        self.changes += 1
        if self.changes == self.kill_at:
            self.dead = True
        if self.dead:
            raise Killed

    @contextlib.contextmanager
    def unarmed(self):
        """What the host itself does is not the command's own change."""
        armed, self.armed = self.armed, False
        try:
            yield
        finally:
            self.armed = armed

    def run_product(self, main, arguments, euid, kill_at=None):
        """The exit code of one product command, or None when it was killed."""
        for stream in (self.stdout, self.stderr, self.deploy_stdout):
            stream.seek(0)
            stream.truncate()
        self.euid.return_value = euid
        self.kill_at, self.changes, self.dead = kill_at, 0, False
        self.armed = True
        try:
            with mock.patch.dict(os.environ):
                return main([str(argument) for argument in arguments])
        except Killed:
            return None
        finally:
            self.armed = self.dead = False

    def cedar_admin(self, *arguments, kill_at=None):
        return self.run_product(admin.main, arguments, 0, kill_at)

    def cedar(self, *arguments, kill_at=None):
        return self.run_product(runtime.main, arguments, 1000, kill_at)

    # Commands -----------------------------------------------------------

    def command(self, arguments, **options):
        """What subprocess.run gives the product."""
        args = list(map(str, arguments))
        if self.dead:
            raise Killed
        status, out, err = self.answer(args, options)
        if options.get("check") and status:
            raise subprocess.CalledProcessError(status, args)
        if not options.get("universal_newlines"):
            out, err = out.encode(), err.encode()
        return subprocess.CompletedProcess(args, status, out, err)

    def answer(self, args, options):
        """(exit code, stdout, stderr) of one host command."""
        if args[0] == "setpriv":
            args = args[args.index("--") + 1 :]
            if args[0] == "env":
                program = next(
                    i for i, a in enumerate(args) if i > 1 and "=" not in a
                )  # after env -i NAME=value...
                args = args[program:]
            if args[0] == "python3":  # writes delivered credentials
                self.change()
                with self.unarmed():
                    result = REAL_RUN(args, **options)
                return result.returncode, result.stdout, result.stderr
            return self.as_account(args)
        if args[0] == "bash" and args[1].endswith("/deploy.sh"):
            return self.deploy(args)
        if args[0] == "bash" and args[1].endswith("/prepare-host.sh"):
            self.change()
            with self.unarmed():
                for name in ("releases", "state", "incoming"):
                    (self.product / name).mkdir(parents=True, exist_ok=True)
                    (self.product / name).chmod(0o755 if name == "releases" else 0o700)
                self.product.chmod(0o755)
            return 0, "", ""
        if args[0] in ("systemd-tmpfiles", "journalctl"):
            return 0, "", ""
        if args[0] == "rpm":
            return 0, self.rpm(args[1:]), ""
        if args[: len(admin.DNF)] == admin.DNF:
            return self.dnf(*args[len(admin.DNF) :])
        if args[:2] == ["systemctl", "--user"]:
            return self.systemctl(args[2], args[-1], args[3:-1])
        if args[0] == "podman":
            return self.podman(args[1:])
        raise AssertionError("Unexpected host command: " + " ".join(args))

    def as_account(self, args):
        """A command the administrator runs as the runtime account."""
        self.euid.return_value = 1000
        try:
            if args[0] == "bash":
                return self.deploy(args)
            position = next(
                i for i, a in enumerate(args) if a.endswith("removal_check.py")
            )
            return self.captured(
                lambda: removal_check.main(),
                mock.patch.object(sys, "argv", args[position:]),
            )
        finally:
            self.euid.return_value = 0

    def deploy(self, args):
        """deploy.sh of one installed release: the real code on the release's tree."""
        if args[2] == "--help":
            return 0, "", ""
        release = self.product / "releases" / Path(args[1]).parent.name
        if not release.is_dir():
            return 127, "", f"{args[1]}: No such file or directory\n"
        self.use_root(release)
        try:
            return self.captured(
                lambda: cli.main(args[2:]), mock.patch.dict(os.environ)
            )
        finally:
            output.configure()

    def captured(self, function, context):
        out, err = io.StringIO(), io.StringIO()
        with context, contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            status = function()
        # A failing sequence shows them; the product sees only its own copy.
        self.stderr.write(err.getvalue())
        self.deploy_stdout.write(out.getvalue())
        return status, out.getvalue(), err.getvalue()

    # RPM ----------------------------------------------------------------

    def write_rpm(self, directory, name, build, changed=False):
        """A fake RPM file: only what rpm is asked about it."""
        tree = self.trees[name, build, changed]
        (directory / f"{tree.name}{'-changed' if changed else ''}.rpm").write_text(
            json.dumps(
                {
                    "NAME": tree.name,
                    "VERSION": VERSIONS[build],
                    "RELEASE": str(build),
                    "tree": str(tree),
                }
            )
        )

    def rpm(self, args):
        if args[0] == "-qp":
            packages = [json.loads(Path(args[-1]).read_text())]
        elif args[0] == "-qa":
            packages = list(self.rpms.values())
        elif args[0] == "-q":
            packages = [self.rpms[args[-1]]]
        else:
            assert args[0] in ("-V", "-e"), args  # undamaged; nothing else needs it
            return ""
        if args[1] == "--dump":
            return self.dump(packages[0]["tree"])
        text = ""
        for package in packages:
            line = args[2]
            for key in ("NAME", "VERSION", "RELEASE"):
                line = line.replace("%{" + key + "}", package[key])
            text += line.replace(
                "%{FILENAMES}", "/var/lib/cedar/releases/" + package["NAME"]
            )
        return text

    def dump(self, tree):
        if tree not in self.dumps:
            self.dumps[tree] = "".join(
                f"{path} 1 0 {hashlib.sha256((Path(tree) / path).read_bytes()).hexdigest()}\n"
                for path in self.files_under(Path(tree))
            )
        return self.dumps[tree]

    def dnf(self, operation, *targets):
        """One package at a time, so a kill can leave a transaction half done."""
        for target in targets:
            package = (
                json.loads(Path(target).read_text())
                if operation == "install"
                else self.rpms[target]
            )
            self.change()
            with self.unarmed():
                release = self.product / "releases" / package["NAME"]
                if operation == "install":
                    release.parent.mkdir(parents=True, exist_ok=True)
                    self.product.chmod(0o755)
                    release.parent.chmod(0o755)
                    shutil.copytree(package["tree"], str(release))
                    self.rpms[package["NAME"]] = package
                else:
                    shutil.rmtree(str(release))
                    del self.rpms[target]
        return 0, "", ""

    # systemd and Podman -------------------------------------------------

    def systemctl(self, operation, unit, options=()):
        name = unit[len("cedar-") : -len(".service")]
        if operation == "show":
            values = {
                "LoadState": "loaded" if name in self.loaded else "not-found",
                "ActiveState": "active" if name in self.running else "inactive",
            }
            (properties,) = options
            asked = properties[len("--property=") :].split(",")
            return 0, "".join(f"{key}={values[key]}\n" for key in asked), ""
        if operation == "is-active":
            active = name in self.running
            return (0, "active\n", "") if active else (3, "inactive\n", "")
        self.change()
        if operation == "daemon-reload":
            self.loaded = {
                path.stem[len("cedar-") :] for path in self.quadlets.glob("*.kube")
            }
            return 0, "", ""
        if name not in self.loaded and name not in self.running:
            return 5, "", f"Unit {unit} not loaded.\n"
        self.running.pop(name, None)
        if operation == "restart":
            return self.start(name)
        assert operation == "stop", operation
        return 0, "", ""

    def reboot(self):
        """systemd generates its units again and starts every one."""
        self.running.clear()
        self.systemctl("daemon-reload", "")
        for name in sorted(self.loaded):
            self.start(name)

    def start(self, name):
        """podman kube play: create what is missing, then run on the data there is."""
        path = self.quadlets / f"cedar-{name}.yaml"
        if not path.is_file():
            return 1, "", f"{path} is missing\n"
        documents = [doc for doc in yaml.safe_load_all(path.read_text()) if doc]
        pods = [doc for doc in documents if doc["kind"] == "Pod"]
        (release,) = {
            item["value"]
            for doc in pods
            for item in doc["spec"]["containers"][0].get("env", [])
            if item["name"] == "RELEASE"
        }
        password = None
        for doc in documents:
            if doc["kind"] == "Secret":
                self.volumes[doc["metadata"]["name"]] = None
                password = doc["data"].get("password", password)
        for doc in documents:
            if doc["kind"] != "PersistentVolumeClaim":
                continue
            volume = doc["metadata"]["name"]
            if common.IMPORT_SOURCE in doc["metadata"].get("annotations", {}):
                self.volumes[volume] = None
                continue
            if volume not in self.volumes:
                self.serial += 1
                self.volumes[volume] = {
                    "number": self.serial,
                    "release": release,
                    "password": password,
                }
            data = self.volumes[volume]
            if release_key(release) < release_key(data["release"]):
                self.violations.append(
                    f"{name} {release} started on {volume}, written by "
                    f"{data['release']}"
                )
            if password != data["password"]:
                self.violations.append(
                    f"{name} started on {volume} with another password"
                )
            data["release"] = release
        if (name, release_key(release)[-1]) in self.broken:
            return 1, "", f"{name} {release} did not start\n"
        self.running[name] = (release, [doc["metadata"]["name"] for doc in pods])
        return 0, "", ""

    def podman(self, args):
        if args[:2] == ["pod", "ps"]:
            pods = [name for _, names in self.running.values() for name in names]
            pods += self.left_pods
            return 0, "".join(name + "\n" for name in pods), ""
        if args[:2] == ["volume", "ls"]:
            return 0, "".join(name + "\n" for name in sorted(self.volumes)), ""
        if args[:2] == ["volume", "exists"]:
            return (0 if args[2] in self.volumes else 1), "", ""
        if args[:2] == ["volume", "rm"]:
            self.change()
            if args[2].split("-")[0] in self.running:
                return 2, "", "volume is being used\n"
            del self.volumes[args[2]]
            return 0, "", ""
        assert args[0] in ("pull", "ps") or args[:2] == ["image", "exists"], args
        return 0, "", ""

    # Snapshots ----------------------------------------------------------

    def save_host(self):
        """The whole host, to start again from."""
        saved = Path(tempfile.mkdtemp())
        for path in (self.lib, self.etc):
            shutil.copytree(str(path), str(saved / path.name), symlinks=True)
        fields = ("rpms", "loaded", "running", "volumes", "serial")
        return saved, copy.deepcopy({name: getattr(self, name) for name in fields})

    def restore_host(self, host_state):
        saved, fields = host_state
        for path in (self.lib, self.etc):
            shutil.rmtree(str(path))
            shutil.copytree(str(saved / path.name), str(path), symlinks=True)
        for name, value in copy.deepcopy(fields).items():
            setattr(self, name, value)
