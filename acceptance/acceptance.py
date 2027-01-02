#!/usr/bin/env python3
"""One immutable run, ordered steps, first failure stops. Controller: stdlib only."""

import argparse
import contextlib
import datetime
import gzip
import hashlib
import ipaddress
import json
import os
import re
import shlex
import shutil
import signal
import subprocess
import sys
import tempfile
import time
from pathlib import Path

import catalog_run
import fapolicyd_evidence
import image_layout
import install_probe
import manual_run
import recovery_run
import upgrade_run
from manual_run import COMPONENT_VERSION
from pve import Proxmox, env_file

ROOT = Path(__file__).resolve().parent.parent
RUNS = Path.home() / "podman-offline-acceptance-runs"
# Identity's persistent config, changed only by the explicit template addition.
# product: in bundles.yaml; acceptance/renamed_product.py declares RENAMED_PRODUCT.
DEMO_PRODUCT = "myproduct"
# What app3 on PROD may hold after each --whoami fault-injection phase.
WHOAMI_INJECTED = {
    "chain": "an unrelated CA in app3's trust chain (public variant)",
    "internal": "an unrelated CA in app3's trust chain and IDENTITY_INTERNAL_URL set",
    "restored": "none: public variant and the environment's CA restored",
}
RENAMED_PRODUCT = "shop"
# The build number of every release this harness builds, except
# Identity's builds 41 and 42 (upgrade_identity).
HARNESS_BUILD = 1


# The product's grammar (deployment.common.ID and deployment.common.VERSION,
# test_renamed checks they agree); the controller does not import the product.
COMPONENT_ID = r"[a-z0-9](?:[a-z0-9-]*[a-z0-9])?"


def bundle_versions(listing, product=DEMO_PRODUCT, build=HARNESS_BUILD):
    """Map each component to its built version, in the order listed.

    Each line is a release RPM of dist/delivery/ (remote.sh
    delivered_releases): <product>-<id>-<version>-<build>-<content ID>-<rpm version>-<build>.noarch.rpm,
    with build the one this harness gave and the RPM version the
    version with "~" for "-". The step prints that listing alone: every
    other nonempty line, and a component listed twice, is an error, never
    skipped.
    """
    rpm = re.compile(
        re.escape(product)
        + "-(" + COMPONENT_ID + ")-(" + COMPONENT_VERSION + ")-"
        + str(build) + r"-[0-9a-f]{12}-(\S+)-" + str(build)
        + r"\.noarch\.rpm"
    )  # fmt: skip
    versions = {}
    for line in filter(None, (line.strip() for line in listing.splitlines())):
        match = rpm.fullmatch(line)
        if not match or match.group(3) != match.group(2).replace("-", "~"):
            raise RuntimeError("Unexpected line in the build list: " + line)
        if match.group(1) in versions:
            raise RuntimeError("Component listed twice in the build list: " + line)
        versions[match.group(1)] = match.group(2)
    if not versions:
        raise RuntimeError("No release RPMs listed in dist/delivery/")
    return versions


SSH = [
    "ssh",
    "-o",
    "BatchMode=yes",
    "-o",
    "StrictHostKeyChecking=yes",
    "-o",
    "ConnectTimeout=8",
]
SCP = [
    "scp",
    "-o",
    "BatchMode=yes",
    "-o",
    "StrictHostKeyChecking=yes",
    "-o",
    "ConnectTimeout=8",
]


def stamp():
    """Return the current UTC time in ISO format for the logs."""
    return datetime.datetime.now(datetime.UTC).isoformat()


def say(text, stream=None):
    """Show text; a terminal that was closed must not stop the run's cleanup."""
    with contextlib.suppress(OSError):
        print(text, file=stream or sys.stdout, flush=True)


def terminated(*_):
    """End as after Ctrl+C, with the cleanup; a repeated signal must not stop that."""
    signal.signal(signal.SIGTERM, signal.SIG_IGN)
    raise KeyboardInterrupt("Terminated")


def validate(config):
    """Validate the lab VMs, addresses, subnet, names and HTTPS port."""
    for role in ("DEV", "PROD"):
        ipaddress.IPv4Address(config[role + "_IP"])
        if not re.fullmatch(r"[1-9][0-9]*", config[role + "_VMID"]):
            raise ValueError("Invalid VM ID")
        if not re.fullmatch(r"[A-Za-z0-9_-]+", config[role + "_SNAPSHOT"]):
            raise ValueError("Invalid snapshot name")
    network = ipaddress.IPv4Network(config["LAB_CIDR"])
    if network.prefixlen < 24:
        raise ValueError("LAB_CIDR must be /24 or narrower")
    if any(
        ipaddress.IPv4Address(config[r + "_IP"]) not in network for r in ("DEV", "PROD")
    ):
        raise ValueError("Both VMs must belong to LAB_CIDR")
    if (
        config["DEV_VMID"] == config["PROD_VMID"]
        or config["DEV_IP"] == config["PROD_IP"]
    ):
        raise ValueError("Two distinct VMs required")
    if not re.fullmatch(r"[a-z_][a-z0-9_-]*", config["SSH_USER"]):
        raise ValueError("Invalid SSH user")
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9.-]*", config["PROD_HOST"]):
        raise ValueError("Invalid application hostname")
    if not 1024 <= int(config["HTTPS_PORT"]) <= 65535:
        raise ValueError("HTTPS_PORT must be 1024..65535")


class Run:
    """Perform one immutable acceptance run with logs and stop at the first failure."""

    def __init__(self, run_id, config, first_app="app1"):
        """Create a new, private run folder and initialize the run state."""
        self.id = run_id
        self.first_app = first_app
        self.help_only = False
        self.identity_only = False
        self.platform_help_only = False
        self.renamed_product = False
        self.status_retry = False
        self.whoami = False
        self.rpm_manual = False
        self.install_probe = False
        self.image_layout = False
        self.upgrade_from = None
        self.walkthrough = False
        self.two_certificates = False
        self.recovery = False
        self.whole_catalog = False
        self.strict_fapolicyd = False
        self.config_file = config
        self.folder = RUNS / run_id
        self.folder.mkdir(parents=True, mode=0o700, exist_ok=False)
        (self.folder / "logs").mkdir(mode=0o700)
        self.meta = {}
        self.log = None
        self.private = None
        self.dev_private = None
        self.reviewer_key = None  # a copy of the runtime key outside private
        self.redactions = []
        self.finished = False
        self.revision = ""
        self.cfg = {}
        self.started_epoch = str(int(time.time()))
        self.prod_ready = False
        self.persistent_before = None
        self.warnings = set()

    def write(self, text):
        """Write to the step log after masking known secrets."""
        for value in self.redactions:
            text = text.replace(value, "[REDACTED]")
        if self.log:
            self.log.write(text)
            self.log.flush()

    def log_streams(self, stdout, stderr, log_stdout=True):
        """Log separate streams and name warnings without showing private hash values."""
        stdout, stderr = stdout or "", stderr or ""
        if isinstance(stdout, bytes):
            stdout = stdout.decode(errors="replace")
        if isinstance(stderr, bytes):
            stderr = stderr.decode(errors="replace")
        for line in stderr.splitlines():
            if re.match(r"^(?:\*\* )?WARNING|^Warning:", line):
                for value in self.redactions:
                    line = line.replace(value, "[REDACTED]")
                self.warnings.add("stderr warning: " + line)
        self.write(
            "[stdout]\n" + (stdout if log_stdout else "[private hash data omitted]\n")
        )
        self.write("\n[stderr]\n" + stderr + "\n")

    def command(self, args, script=None, timeout=3600, log_stdout=True):
        """Log separate streams, reject a failing status and return only stdout."""
        self.write("$ " + " ".join(shlex.quote(str(a)) for a in args) + "\n")
        if script:
            self.write("# stdin script:\n" + script + "\n")
        try:
            result = subprocess.run(
                list(map(str, args)),
                check=False,
                input=script,
                capture_output=True,
                text=True,
                timeout=timeout,
            )
        except subprocess.TimeoutExpired as error:
            self.log_streams(error.stdout, error.stderr, log_stdout)
            raise RuntimeError("Command timed out") from None
        self.log_streams(result.stdout, result.stderr, log_stdout)
        self.write(f"exit={result.returncode}\n")
        if result.returncode:
            raise RuntimeError(f"Command exited {result.returncode}")
        if any(
            re.search(r"(?m)^Error:|^FAIL:", stream or "")
            for stream in (result.stdout, result.stderr)
        ):
            raise RuntimeError("Command reported an error despite exit 0")
        return result.stdout or ""

    def host(self, role):
        """Return the SSH user and address for the chosen VM role."""
        return self.cfg["SSH_USER"] + "@" + self.cfg[role + "_IP"]

    def ssh(self, role, script, timeout=3600, log_stdout=True):
        """Run a script over SSH and collect its output in the step log."""
        return self.command(
            SSH + [self.host(role), "bash -se"], script, timeout, log_stdout
        )

    @property
    def product(self):
        """The product name under test: the service user, units and archives."""
        return RENAMED_PRODUCT if self.renamed_product else DEMO_PRODUCT

    def guest(
        self,
        role,
        action,
        version="",
        log_stdout=True,
        old_version="",
        bundle="app1",
        build=None,
        old_build=HARNESS_BUILD,
    ):
        """Run a fixed VM step over SSH with this run's parameters.

        build is version's build number (None: build 1, or what
        publish-release recorded); old_build is old_version's.
        """
        args = [
            action,
            self.id,
            self.cfg["LAB_CIDR"],
            self.cfg["PROD_IP"],
            self.cfg["PROD_HOST"],
            self.cfg["HTTPS_PORT"],
            self.revision,
            role,
            self.started_epoch,
            version,
            old_version,
            bundle,
            self.product,
            "" if build is None else str(build),
            str(old_build),
        ]
        script = (ROOT / "acceptance/remote.sh").read_text()
        script = script.replace(
            "# STATUS_RETRY_BODY",
            "printf '%s\\n' "
            + shlex.quote((ROOT / "acceptance/status_retry_test.py").read_text()),
        )
        script = script.replace(
            "# FAPOLICYD_EVIDENCE_BODY",
            "printf '%s\\n' "
            + shlex.quote((ROOT / "acceptance/fapolicyd_evidence.py").read_text()),
        )
        prefix = "set -- " + " ".join(map(shlex.quote, args)) + "\n"
        return self.ssh(role, prefix + script, log_stdout=log_stdout)

    def step(self, name, action):
        """Run one step once, log the outcome and stop at the first failure."""
        say("START " + name)
        started = stamp()
        clock = time.monotonic()
        result, exit_code = "PASS", 0
        error = None
        with (self.folder / "logs" / (name + ".log")).open("x") as log:
            self.log = log
            self.write(f"start={started}\nstep={name}\n")
            try:
                action()
            except (Exception, KeyboardInterrupt) as failure:  # noqa: BLE001 - record every failed step
                result, exit_code = "FAIL", 1
                error = failure
                self.write("FAIL: " + str(failure) + "\n")
            seconds = round(time.monotonic() - clock, 3)
            self.write(f"end={stamp()}\nexit={exit_code}\nseconds={seconds}\n")
            self.log = None
        record = {
            "step": name,
            "start": started,
            "seconds": seconds,
            "result": result,
            "exit": exit_code,
            "log": "logs/" + name + ".log",
        }
        with (self.folder / "record.jsonl").open("a") as stream:
            stream.write(json.dumps(record) + "\n")
        say(f"{result} {name} ({seconds:.1f}s)")
        if error is not None:
            raise RuntimeError("STOP at " + name) from None

    def readiness(self):
        """Check a clean checkout, lab access and profiles before the VMs change."""
        self.cfg = env_file(self.config_file)
        validate(self.cfg)
        programs = ("git", "ssh", "scp") + (
            ("ssh-keygen",)
            if self.rpm_manual
            or self.recovery
            or self.whole_catalog
            or self.upgrade_from is not None
            else ()
        )
        for program in programs:
            if not shutil.which(program):
                raise RuntimeError("Missing controller tool: " + program)
        self.revision = self.command(["git", "-C", ROOT, "rev-parse", "HEAD"]).strip()
        clean = not self.command(["git", "-C", ROOT, "status", "--porcelain"]).strip()
        self.meta.update(
            revision=self.revision,
            clean=clean,
            version=manual_run.demo_version("app1"),
            platform_version=manual_run.demo_version("platform"),
            first_app=self.first_app,
            status_retry=self.status_retry,
            whoami=self.whoami,
            rpm_manual=self.rpm_manual,
            recovery=self.recovery,
            install_probe=self.install_probe,
            image_layout=self.image_layout,
            strict_fapolicyd=self.strict_fapolicyd,
            dev=self.cfg["DEV_IP"],
            prod=self.cfg["PROD_IP"],
            start_epoch=self.started_epoch,
            dev_snapshot=self.cfg["DEV_SNAPSHOT"],
            prod_snapshot=self.cfg["PROD_SNAPSHOT"],
        )
        if not clean:
            raise RuntimeError(
                "Checkout is dirty; commit the test harness before running"
            )
        if self.upgrade_from is not None:
            self.earlier = upgrade_run.baseline(self, self.upgrade_from)
        runtime = Path(os.environ["XDG_RUNTIME_DIR"])
        if (
            not runtime.is_dir()
            or runtime.stat().st_uid != os.getuid()
            or runtime.stat().st_mode & 0o077
        ):
            raise RuntimeError("XDG_RUNTIME_DIR must be an owned private directory")
        self.pve = Proxmox(self.cfg["PVE_ENV"])
        self.redactions.append(self.pve.config["PVE_TOKEN_SECRET"])
        managed = self.pve.request("GET", "/cluster/ha/resources")
        if any(
            row.get("sid")
            in ("vm:" + self.cfg["DEV_VMID"], "vm:" + self.cfg["PROD_VMID"])
            for row in managed
        ):
            raise RuntimeError("Lab VM is managed by Proxmox HA")
        for role in ("DEV", "PROD"):
            endpoint = "/nodes/{node}/qemu/" + self.cfg[role + "_VMID"]
            config = self.pve.request("GET", endpoint + "/config")
            if any(
                "link_down=1" in v for k, v in config.items() if k.startswith("net")
            ):
                raise RuntimeError("Proxmox NIC is disconnected: " + role)
            if self.pve.request("GET", endpoint + "/firewall/options").get("enable", 0):
                raise RuntimeError(
                    "VM Proxmox firewall enabled; prepare the lab baseline first"
                )
            names = [s["name"] for s in self.pve.request("GET", endpoint + "/snapshot")]
            if self.cfg[role + "_SNAPSHOT"] not in names:
                raise RuntimeError("Missing snapshot for " + role)
            self.write(
                "{}: VM {} snapshots={}\n".format(role, self.cfg[role + "_VMID"], names)
            )
            self.meta[role.lower() + "_readiness_profile"] = self.guest(
                role, "readiness"
            )
        self.private = Path(
            tempfile.mkdtemp(prefix="podman-offline-", dir=str(runtime))
        )

    def wait_ssh(self, role, old_boot=None):
        """Wait for SSH and, if given, a boot ID that differs from the previous one."""
        deadline = time.monotonic() + 240
        while time.monotonic() < deadline:
            args = SSH + [self.host(role), "cat /proc/sys/kernel/random/boot_id"]
            self.write("$ " + " ".join(map(shlex.quote, args)) + "\n")
            result = subprocess.run(
                args,
                check=False,
                capture_output=True,
                text=True,
                timeout=15,
            )
            self.log_streams(result.stdout, result.stderr)
            self.write(f"exit={result.returncode}\n")
            if result.returncode == 0:
                boot = self.boot_id(result.stdout)
                if boot != old_boot:
                    return boot
            time.sleep(3)
        raise RuntimeError("SSH/new boot did not become ready: " + role)

    def reset(self, role):
        """Roll a VM back to its snapshot and record the clean state after boot."""
        endpoint = "/nodes/{node}/qemu/" + self.cfg[role + "_VMID"]
        status = self.pve.request("GET", endpoint + "/status/current")["status"]
        if status != "stopped":
            self.write("Proxmox POST " + endpoint + "/status/stop\n")
            self.pve.task(endpoint + "/status/stop")
        rollback = endpoint + "/snapshot/" + self.cfg[role + "_SNAPSHOT"] + "/rollback"
        self.write("Proxmox POST " + rollback + "\n")
        self.pve.task(rollback)
        self.write("Proxmox POST " + endpoint + "/status/start\n")
        self.pve.task(endpoint + "/status/start")
        self.meta[role.lower() + "_boot_before"] = self.wait_ssh(role)
        if role == "PROD":
            self.prod_ready = True
        self.meta[role.lower() + "_facts"] = self.guest(role, "clean")

    def source(self):
        """Send a Git bundle of the chosen HEAD to the dev VM and clone it there."""
        source = self.folder / "source.bundle"
        self.command(["git", "-C", ROOT, "bundle", "create", source, "HEAD"])
        base = "podman-offline-acceptance/" + self.id
        self.ssh("DEV", "mkdir -p " + shlex.quote(base))
        self.command(SCP + [source, self.host("DEV") + ":" + base + "/source.bundle"])
        self.guest("DEV", "clone")

    def transfer(
        self, version=None, bundle="app1", tree="src", publish=True, build=HARNESS_BUILD
    ):
        """Transfer the chosen bundle's release RPM through the controller; record SHA256."""
        base = "podman-offline-acceptance/" + self.id
        version = version or self.meta["bundles_built"][bundle]
        release = f"{self.product}-{bundle}-{version}-{build}"
        self.ssh("PROD", "mkdir -p " + shlex.quote(base))
        # Demo provisioning is not in product bundles.
        self.command(
            SCP
            + [
                str(ROOT / "dev/generate-certificates.sh"),
                self.host("PROD") + ":" + base + "/generate-certificates.sh",
            ]
        )
        # Compressed: PROD's fapolicyd denies every process opening an untrusted
        # Python file (%languages), including scp overwriting it. remote.sh
        # pipes the decompressed probe to python3 instead of opening a .py file.
        probe = self.folder / "prepare_host_test.py.gz"
        probe.write_bytes(
            gzip.compress(
                (ROOT / "acceptance/prepare_host_test.py").read_bytes(), mtime=0
            )
        )
        self.command(
            SCP + [probe, self.host("PROD") + ":" + base + "/prepare_host_test.py.gz"]
        )
        # The release RPM of this bundle, built on DEV, in its own
        # delivery directory, and the tools RPM of the same tree.
        self.guest("DEV", "release-rpm", version, bundle=bundle, build=build)
        # release-rpm's directory holds this RPM and the tree's own tools RPM.
        source = f"{base}/{tree}/dist/release-{bundle}-{version}-{build}"
        # RPM Version spells a prerelease with ~; Release is the build.
        rpm_version = re.escape(version.replace("-", "~"))
        patterns = (
            re.escape(release) + rf"-[0-9a-f]{{12}}-{rpm_version}-{build}\.noarch\.rpm",
            re.escape(self.product) + r"-tools-[0-9.]+-1\.noarch\.rpm",
        )
        found = self.ssh("DEV", "cd " + shlex.quote(source) + " && ls").split()
        matches = [[n for n in found if re.fullmatch(p, n)] for p in patterns]
        if len(found) != 2 or [len(names) for names in matches] != [1, 1]:
            raise RuntimeError("Unexpected RPMs on DEV: " + repr(found))
        (rpm,), tools = matches
        delivery = f"{base}/rpm-{bundle}-{version}-{build}"
        self.ssh(
            "PROD",
            "mkdir -p " + shlex.quote(delivery) + " " + shlex.quote(base + "/tools"),
        )
        for name, target in ((rpm, delivery), (tools[0], base + "/tools")):
            local = self.folder / name
            self.command(
                SCP
                + [
                    self.host("DEV") + ":" + source + "/" + name,
                    local,
                ]
            )
            self.command(SCP + [local, self.host("PROD") + ":" + target + "/" + name])
        with (self.folder / rpm).open("rb") as stream:
            digest = hashlib.sha256()
            for chunk in iter(lambda: stream.read(1024 * 1024), b""):
                digest.update(chunk)
        self.meta.setdefault("rpms_sha256", {})[rpm] = digest.hexdigest()
        self.write("rpm_sha256=" + digest.hexdigest() + "\n")
        if publish:
            self.guest("PROD", "publish-release", version, bundle=bundle, build=build)

    def record_bundles(self, action):
        """Read the components and versions the last build produced on DEV."""
        self.meta["bundles_built"] = bundle_versions(
            self.guest("DEV", action), self.product
        )
        self.write("bundles_built=" + json.dumps(self.meta["bundles_built"]) + "\n")

    def transfer_bundles(self):
        """Transfer only the bundles selected for this fresh-install scenario."""
        bundles = (
            ("platform", "identity", "app1", "help")
            if self.help_only
            else ("platform", "identity", "app1", "app2", "help")
        )
        if self.platform_help_only:
            bundles = ("platform", "help")
        for bundle in bundles:
            self.transfer(bundle=bundle)

    def boot_id(self, output):
        """Validate a boot ID from stdout without accepting warnings or empty output."""
        boot = output.strip()
        if not re.fullmatch(r"[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}", boot):
            raise RuntimeError("Invalid or empty boot-ID on stdout")
        return boot

    def registry_transfer(self):
        """Transfer the registry fixture release's images and their checksums.

        acceptance/registry_test.py IMAGES: read from the fixture's RPM on DEV.
        """
        base = "podman-offline-acceptance/" + self.id
        folder = self.folder / "registry"
        folder.mkdir(mode=0o700)
        self.ssh("PROD", "mkdir -p " + shlex.quote(base + "/registry"))
        for name in ("image-id", "images.tar", "SHA256SUMS"):
            local = folder / name
            self.command(
                SCP
                + [
                    self.host("DEV")
                    + ":"
                    + base
                    + "/registry-fixture/registry-images/"
                    + name,
                    local,
                ]
            )
            self.command(
                SCP + [local, self.host("PROD") + ":" + base + "/registry/" + name]
            )
        self.meta["registry_images_sha256"] = hashlib.sha256(
            (folder / "images.tar").read_bytes()
        ).hexdigest()

    def persistent_state(self, phase, allowed_changes=()):
        """Compare private hash values and log only file names and same/changed.

        allowed_changes names files an earlier, separately verified step may
        change on purpose; every other file and the CA must stay identical.
        A passing check moves those allowed files into the baseline, so a later
        upgrade accepts the verified state but still detects new changes.
        """
        try:
            state = json.loads(self.guest("PROD", "persistent-state", log_stdout=False))
        except (ValueError, TypeError):
            raise RuntimeError(
                "Invalid or empty persistent-state JSON on stdout"
            ) from None
        if (
            not isinstance(state, dict)
            or set(state) != {"ca_der_sha256", "files_sha256"}
            or not isinstance(state["files_sha256"], dict)
            or not state["files_sha256"]
            or any(
                not isinstance(value, str) or not re.fullmatch(r"[0-9a-f]{64}", value)
                for value in [state["ca_der_sha256"]]
                + list(state["files_sha256"].values())
            )
            or any(
                not isinstance(name, str)
                or "\n" in name
                or name.startswith("/")
                or ".." in Path(name).parts
                for name in state["files_sha256"]
            )
        ):
            raise RuntimeError("Invalid persistent-state schema on stdout")
        if phase == "before":
            self.persistent_before = state
        if self.persistent_before is None:
            raise RuntimeError("Missing persistent-state baseline")
        before = self.persistent_before
        comparisons = {}
        for name in sorted(set(before["files_sha256"]) | set(state["files_sha256"])):
            same = before["files_sha256"].get(name) == state["files_sha256"].get(name)
            if name == "PKI/private/ca.crt":
                same = same and before["ca_der_sha256"] == state["ca_der_sha256"]
            comparisons[name] = "same" if same else "changed"
            self.write(name + ": " + comparisons[name] + "\n")
        self.meta["persistent_" + phase] = comparisons
        unexpected = [
            name
            for name, result in comparisons.items()
            if result == "changed" and name not in allowed_changes
        ]
        if before["ca_der_sha256"] != state["ca_der_sha256"]:
            unexpected.append("CA certificate")
        if phase == "after" and unexpected:
            raise RuntimeError(
                "Persistent config, certificates or CA changed during upgrade"
            )
        for name in allowed_changes:
            if name in state["files_sha256"]:
                before["files_sha256"][name] = state["files_sha256"][name]
            else:
                before["files_sha256"].pop(name, None)

    def upgrade(self):
        """Build and install a new version, and check persistent state and e2e."""
        version = self.meta["version"]
        if not re.fullmatch(r"[0-9]+\.[0-9]+\.[0-9]+", version):
            raise RuntimeError(
                "Upgrade test requires a three-part numeric app1 version"
            )
        parts = version.split(".")
        parts[-1] = str(int(parts[-1]) + 1)
        new_version = ".".join(parts)
        self.meta["upgrade_version"] = new_version
        self.step("10-siblings-before", lambda: self.guest("PROD", "siblings-before"))
        self.step(
            "10-build-upgrade", lambda: self.guest("DEV", "upgrade-bundle", new_version)
        )
        self.step("10-transfer-upgrade", lambda: self.transfer(new_version))
        self.step(
            "10-install-upgrade",
            lambda: self.guest("PROD", "upgrade", old_version=version),
        )
        self.step("10-siblings-after", lambda: self.guest("PROD", "siblings-after"))
        self.step("10-check-upgrade", lambda: self.guest("PROD", "check"))
        # Public seed bytes intentionally change; config and credentials may not.
        self.step(
            "10-persistent-after",
            lambda: self.persistent_state(
                "after", allowed_changes=("app1/files/app1-seed.tar",)
            ),
        )
        self.step("10-e2e-upgrade", lambda: self.guest("DEV", "prod-e2e"))
        self.step("10-markers-upgrade", lambda: self.guest("DEV", "markers-check"))
        self.step(
            "10-retire-app",
            lambda: self.guest("PROD", "app-retire", new_version, old_version=version),
        )

    def upgrade_platform(self):
        """Verify a newer shared platform and reject an older platform before persistent changes."""
        parts = self.meta["platform_version"].split(".")
        parts[-1] = str(int(parts[-1]) + 1)
        version = ".".join(parts)
        self.meta["platform_upgrade_release"] = version
        self.step(
            "10-platform-siblings-before",
            lambda: self.guest("PROD", "platform-siblings-before", bundle="platform"),
        )
        self.step(
            "10-platform-before",
            lambda: self.guest("PROD", "platform-before", bundle="platform"),
        )
        self.step(
            "10-platform-build",
            lambda: self.guest(
                "DEV", "platform-upgrade-bundle", version, bundle="platform"
            ),
        )
        self.step(
            "10-platform-transfer", lambda: self.transfer(version, bundle="platform")
        )
        self.step(
            "10-platform-install",
            lambda: self.guest("PROD", "platform-upgrade", version, bundle="platform"),
        )
        self.step(
            "10-platform-after",
            lambda: self.guest("PROD", "platform-after", version, bundle="platform"),
        )
        self.step(
            "10-platform-siblings-after",
            lambda: self.guest("PROD", "platform-siblings-after", bundle="platform"),
        )
        self.step("10-platform-persistent", lambda: self.persistent_state("after"))
        self.step("10-platform-e2e", lambda: self.guest("DEV", "prod-e2e"))
        self.step("10-platform-markers", lambda: self.guest("DEV", "markers-check"))
        self.step(
            "10-platform-downgrade",
            lambda: self.guest(
                "PROD",
                "platform-downgrade",
                version,
                old_version=self.meta["platform_version"],
                bundle="platform",
            ),
        )
        self.step(
            "10-platform-e2e-after-refusal", lambda: self.guest("DEV", "prod-e2e")
        )
        self.step(
            "10-platform-retire",
            lambda: self.guest(
                "PROD",
                "platform-retire",
                version,
                old_version=self.meta["platform_version"],
                bundle="platform",
            ),
        )
        self.step(
            "10-platform-final-siblings",
            lambda: self.guest("PROD", "platform-siblings-after", bundle="platform"),
        )

    def upgrade_identity(self):
        """Identity builds 41 and 42 of the installed version.

        The baseline Identity is build 1 of a version the build gave with
        --version (the bundle step). Builds 41 and 42 of that same version
        have their own payload and Git hash; 41 is installed with deploy.sh,
        42 through the ordinary flow (<product>-admin, then <product>).
        Identity's data, credentials and siblings (app1's delivery and
        containers among them) stay unchanged; other content under build 42
        is another release, which is not delivered; build 41 delivered again is "already installed" until it
        is retired, then refused.
        """
        version = self.meta["bundles_built"]["identity"]
        self.meta["identity_builds"] = {"version": version, "builds": [41, 42]}
        self.step(
            "10-identity-siblings-before",
            lambda: self.guest("PROD", "identity-siblings-before", bundle="identity"),
        )
        self.step(
            "10-identity-before",
            lambda: self.guest("PROD", "identity-before", bundle="identity"),
        )
        for build, install in (
            (41, "identity-upgrade"),
            (42, "identity-build-upgrade"),
        ):
            self.step(
                f"10-identity-build-{build}",
                lambda b=build: self.guest(
                    "DEV",
                    "identity-upgrade-bundle",
                    version,
                    bundle="identity",
                    build=b,
                ),
            )
            self.step(
                f"10-identity-transfer-{build}",
                lambda b=build: self.transfer(version, bundle="identity", build=b),
            )
            self.step(
                f"10-identity-install-{build}",
                lambda b=build, a=install: self.guest(
                    "PROD",
                    a,
                    version,
                    bundle="identity",
                    build=b,
                    # 42 keeps 41 while it is interrupted (identity-build-upgrade).
                    **({"old_version": version, "old_build": 41} if b == 42 else {}),
                ),
            )
            self.step(
                f"10-identity-image-data-{build}",
                lambda b=build: self.guest(
                    "PROD", "identity-after", version, bundle="identity", build=b
                ),
            )
            self.step(
                f"10-identity-siblings-after-{build}",
                lambda: self.guest(
                    "PROD", "identity-siblings-after", bundle="identity"
                ),
            )
        self.step(
            "10-identity-other-content",
            lambda: self.guest(
                "DEV", "identity-other-content", version, bundle="identity", build=42
            ),
        )
        self.step("10-identity-persistent", lambda: self.persistent_state("after"))
        self.step("10-identity-e2e", lambda: self.guest("DEV", "prod-e2e"))
        self.step("10-identity-markers", lambda: self.guest("DEV", "markers-check"))
        self.step("10-identity-database", lambda: self.guest("PROD", "database-auth"))
        self.step("10-identity-audit", lambda: self.guest("PROD", "audit-digest"))
        self.step(
            "10-identity-old-build",
            lambda: self.guest(
                "PROD",
                "identity-old-build",
                version,
                old_version=version,
                bundle="identity",
                build=42,
                old_build=41,
            ),
        )
        self.step(
            "10-identity-final-siblings",
            lambda: self.guest("PROD", "identity-siblings-after", bundle="identity"),
        )

    def upgrade_help(self):
        """Transfer only a new help image/content release; unchanged route forbids platform restart."""
        version = self.meta["version"]
        parts = version.split(".")
        parts[-1] = str(int(parts[-1]) + 2)
        new_version = ".".join(parts)
        self.meta["help_upgrade_version"] = new_version
        self.step(
            "10-help-before",
            lambda: self.guest("PROD", "help-siblings-before", bundle="help"),
        )
        self.step(
            "10-help-build",
            lambda: self.guest(
                "DEV", "help-upgrade-bundle", new_version, bundle="help"
            ),
        )
        self.step("10-help-transfer", lambda: self.transfer(new_version, bundle="help"))
        self.step(
            "10-help-install",
            lambda: self.guest("PROD", "help-upgrade", new_version, bundle="help"),
        )
        self.step(
            "10-help-content",
            lambda: self.guest("PROD", "help-content", new_version, bundle="help"),
        )
        self.step(
            "10-help-after",
            lambda: self.guest("PROD", "help-siblings-after", bundle="help"),
        )
        self.step("10-help-persistent", lambda: self.persistent_state("after"))
        e2e = "app1-e2e" if self.help_only else "prod-e2e"
        markers = "app1-markers-check" if self.help_only else "markers-check"
        self.step("10-help-e2e", lambda: self.guest("DEV", e2e))
        self.step("10-help-markers", lambda: self.guest("DEV", markers))
        self.step(
            "10-help-retire",
            lambda: self.guest(
                "PROD", "help-retire", new_version, old_version=version, bundle="help"
            ),
        )
        self.step(
            "10-help-retired-siblings",
            lambda: self.guest("PROD", "help-siblings-after", bundle="help"),
        )

    def credentials(self, component="identity", directory="credentials"):
        """Move the CA and demo passwords through private runtime files without logging content."""
        assert self.private is not None
        output = self.ssh("DEV", 'printf "%s" "${XDG_RUNTIME_DIR:?}"')
        runtime = output.strip()
        if not re.fullmatch(r"/run/user/[0-9]+", runtime):
            raise RuntimeError("Unexpected VM runtime path")
        self.dev_private = runtime + "/podman-offline-" + self.id
        self.ssh("DEV", "mkdir -m 700 " + shlex.quote(self.dev_private))
        # Mirrors remote.sh: the runtime account is not named after the product.
        base = "/var/lib/" + self.product + "/state/"
        files = {
            "ca.crt": "PKI/private/ca.crt",
            "alice-password": component + "/" + directory + "/users/alice-password",
            "bob-password": component + "/" + directory + "/users/bob-password",
        }
        for name, relative in files.items():
            local = self.private / name
            # Secret bytes go straight to a private file, never through command logs.
            args = SSH + [
                self.host("PROD"),
                "sudo -n -H -u "
                + self.product[:27]
                + "-ops cat "
                + shlex.quote(base + relative),
            ]
            self.write("$ " + shlex.join(args) + " > [private runtime file]\n")
            with local.open("xb") as stream:
                result = subprocess.run(
                    args, check=False, stdout=stream, stderr=subprocess.PIPE, timeout=30
                )
            self.log_streams("", result.stderr)
            self.write(f"secret transfer exit={result.returncode}\n")
            if result.returncode:
                raise RuntimeError("Unable to read product credentials")
            local.chmod(0o600)
            if name.endswith("-password"):
                self.redactions.append(local.read_text().strip())
            self.command(
                SCP + [local, self.host("DEV") + ":" + self.dev_private + "/" + name]
            )

    def cleanup(self):
        """Delete transferred runtime secrets, even when the remote cleanup fails.

        Can be repeated: what is already deleted is left out.
        """
        try:
            if self.dev_private:
                self.guest("DEV", "cleanup")
                self.dev_private = None
        finally:
            try:
                if self.private:
                    shutil.rmtree(str(self.private))
                    self.private = None
                    self.write("Controller runtime secrets removed\n")
            finally:
                if self.reviewer_key:
                    self.reviewer_key.unlink(missing_ok=True)
                    self.reviewer_key = None

    def finalize(self):
        # Read-only audit evidence is required even after a failed prod step.
        """Collect read-only prod audit and clean up secrets, also after the first failure."""
        if self.prod_ready:
            try:
                # The install probe tries commands that may be denied and records
                # that per case, so it collects the audit without the check.
                checked = self.finished and not self.install_probe
                action = "audit-check" if checked else "audit"
                self.step("11-prod-audit", lambda: self.guest("PROD", action))
            except Exception as error:  # noqa: BLE001 - preserve original failure and still clean up
                say(str(error), sys.stderr)
        try:
            self.step("11-cleanup", self.cleanup)
        except Exception as error:  # noqa: BLE001 - cleanup failure must affect verdict
            say(str(error), sys.stderr)
            self.finished = False
            # The step may have failed on its log, on a full disk, before the cleanup.
            self.log = None
            with contextlib.suppress(Exception):
                self.cleanup()

    def reboot(self):
        """Schedule a prod reboot and record that SSH returns with a new boot ID.

        fapolicyd's evidence is recorded on both sides: its counters and the
        journal do not survive the reboot.
        """
        old = self.boot_id(self.guest("PROD", "boot"))
        self.meta["prod_boot_before_reboot"] = old
        self.guest("PROD", "reboot")
        self.meta["prod_boot_after_reboot"] = self.wait_ssh("PROD", old)
        self.guest("PROD", "fapolicyd-evidence")

    def dev_actions(self):
        """The DEV steps before the bundle in the fixed flow.

        The source checks on DEV (unit tests, host path safety, database
        runtime, dev up with its end-to-end test) do not depend on the
        scenario, so only the plain normal run performs them, once per
        commit; it also bundles after dev up, so its PROD checks prove that
        dev state stays out of the bundle. After the plain dev run it starts
        dev again from a copy without Git, application sources or component
        versions, reusing the same images, smoke tests and
        seed check. The other scenarios build only
        what PROD and the later DEV steps use: the images, the smoke-test
        venv and the registry fixture.
        """
        if (
            self.first_app == "app1"
            and not self.help_only
            and not self.identity_only
            and not self.platform_help_only
            and not self.status_retry
        ):
            return [
                "host-path-safety",
                "unit",
                "build-images",
                "pull-images",
                "database-runtime",
                "dev-up",
                "venv",
                "dev-e2e",
                "audit-digest",
                # The explicit dev seeding command.
                "dev-seed",
                # Refusals of an inconsistent dev state.
                "dev-state",
                "registry-test",
                "dev-down",
                # Dev without component versions.
                "versionless-generate",
                "versionless-dev-up",
                "versionless-dev-e2e",
                "versionless-dev-whoami-e2e",
                "versionless-dev-seed",
                "versionless-refusal",
                "versionless-version-variable",
                "versionless-image-override",
                "versionless-dev-down",
            ]
        return ["build-images", "pull-images", "venv", "registry-test"]

    def execute(self):
        """Run the whole acceptance flow in a fixed order without repeating failed steps."""
        self.step("00-readiness", self.readiness)
        for role in ("DEV", "PROD"):
            self.step("01-reset-" + role.lower(), lambda r=role: self.reset(r))
        self.step("02-isolate-prod", lambda: self.guest("PROD", "isolate"))
        self.step("03-source", self.source)
        if self.renamed_product:
            self.execute_renamed()
            return
        if self.whoami:
            self.execute_whoami()
            return
        if self.rpm_manual:
            manual_run.execute(self, strict=self.strict_fapolicyd)
            return
        if self.install_probe:
            install_probe.execute(self, SCP, strict=self.strict_fapolicyd)
            return
        if self.image_layout:
            image_layout.execute(self, SCP)
            return
        if self.upgrade_from is not None:
            upgrade_run.execute(self, self.earlier)
            return
        if self.recovery:
            recovery_run.execute(self)
            return
        if self.whole_catalog:
            catalog_run.execute(self)
            return
        for action in self.dev_actions():
            self.step("03-" + action, lambda a=action: self.guest("DEV", a))
        self.step("04-bundle", lambda: self.guest("DEV", "bundle"))
        self.step("04-bundle-list", lambda: self.record_bundles("bundle-list"))
        self.step("05-transfer", self.transfer_bundles)
        self.step("05-registry-transfer", self.registry_transfer)
        self.step(
            "06-prepare-host", lambda: self.guest("PROD", "prepare-host", bundle="help")
        )
        self.step(
            "06-help-alone", lambda: self.guest("PROD", "help-alone", bundle="help")
        )
        order = [self.first_app, "app2" if self.first_app == "app1" else "app1", "help"]
        if self.help_only:
            order = ["app1", "help"]
        if self.platform_help_only:
            order = ["help"]
        else:
            order.insert(0, "identity")
        order.insert(0, "platform")
        for bundle in order:
            self.step(
                "06-install-" + bundle,
                lambda b=bundle: self.guest("PROD", "install", bundle=b),
            )
            self.step("06-healthy-" + bundle, lambda: self.guest("PROD", "health"))
        self.step(
            "07-host-path-safety",
            lambda: self.guest("PROD", "host-path-safety", bundle="help"),
        )
        self.step(
            "07-release-protection",
            lambda: self.guest("PROD", "rpm-release-protection", bundle="platform"),
        )
        self.step("07-healthy-host-repeat", lambda: self.guest("PROD", "health"))
        if self.status_retry:
            self.step(
                "07-status-retry",
                lambda: self.guest("PROD", "status-retry", bundle="app1"),
            )
        if self.platform_help_only:
            self.step(
                "07-proxy-help-without-identity",
                lambda: self.guest("PROD", "help-without-identity", bundle="help"),
            )
            self.finished = True
            return
        self.step("07-registry-offline", lambda: self.guest("PROD", "registry-offline"))
        self.step("07-check", lambda: self.guest("PROD", "check"))
        self.step("07-database-auth", lambda: self.guest("PROD", "database-auth"))
        self.step("07-audit-digest", lambda: self.guest("PROD", "audit-digest"))
        if not self.help_only:
            # app2's database password is a MOUNTS secret file.
            self.step(
                "07-password-guard",
                lambda: self.guest("PROD", "password-guard", bundle="app2"),
            )
        self.step("07-persistent-before", lambda: self.persistent_state("before"))
        self.step("08-credentials", self.credentials)
        if self.help_only:
            self.step("08-app1-e2e", lambda: self.guest("DEV", "app1-e2e"))
            self.step(
                "08-app1-markers", lambda: self.guest("DEV", "app1-markers-create")
            )
            self.upgrade_help()
            self.finished = True
            return
        self.step("08-e2e", lambda: self.guest("DEV", "prod-e2e"))
        self.step("08-shared-login", lambda: self.guest("DEV", "shared-login"))
        self.step("08-markers", lambda: self.guest("DEV", "markers-create"))
        if self.identity_only:
            self.upgrade_identity()
            self.finished = True
            return
        self.step("09-stop", lambda: self.guest("PROD", "stop"))
        for action in ("start", "restart", "crash", "hang"):
            self.step("09-" + action, lambda a=action: self.guest("PROD", a))
            if action in ("crash", "hang"):
                self.step(
                    "09-launch-audit-" + action,
                    lambda: self.guest("PROD", "launch-audit-check"),
                )
            self.step(
                "09-markers-" + action, lambda: self.guest("DEV", "markers-check")
            )
        self.step("09-reboot", self.reboot)
        self.step(
            "09-wait-boot-service", lambda: self.guest("PROD", "wait-boot-service")
        )
        self.step("09-offline-after-reboot", lambda: self.guest("PROD", "offline"))
        self.step("09-check-after-reboot", lambda: self.guest("PROD", "check"))
        self.step("09-audit-digest", lambda: self.guest("PROD", "audit-digest"))
        self.step("09-e2e-after-reboot", lambda: self.guest("DEV", "prod-e2e"))
        self.step("09-database-auth", lambda: self.guest("PROD", "database-auth"))
        self.step("09-markers-after-reboot", lambda: self.guest("DEV", "markers-check"))
        self.step("09-home-unchanged", lambda: self.guest("PROD", "home-unchanged"))
        self.upgrade_help()
        self.upgrade()
        self.upgrade_platform()
        self.upgrade_identity()
        self.step("10-database-auth", lambda: self.guest("PROD", "database-auth"))
        self.step("10-uninstall-app1", lambda: self.guest("PROD", "uninstall"))
        self.step("10-check-uninstall", lambda: self.guest("PROD", "check"))
        self.step("10-e2e-uninstall", lambda: self.guest("DEV", "survivor-e2e"))
        self.step("10-markers-uninstall", lambda: self.guest("DEV", "survivor-markers"))
        self.step(
            "10-older-app1",
            lambda: self.guest(
                "PROD", "app1-older-release", old_version=self.meta["version"]
            ),
        )
        self.step("10-older-e2e", lambda: self.guest("DEV", "prod-e2e"))
        self.step("10-home-unchanged", lambda: self.guest("PROD", "home-unchanged"))
        self.finished = True

    def execute_renamed(self):
        """Run the renamed product from generated declarations through dev and offline prod."""
        for action in ("build-images", "pull-images", "renamed-generate"):
            self.step("03-" + action, lambda a=action: self.guest("DEV", a))
        for action in ("renamed-dev-up", "venv", "renamed-dev-e2e", "renamed-dev-down"):
            self.step("03-" + action, lambda a=action: self.guest("DEV", a))
        self.step("04-renamed-bundle", lambda: self.guest("DEV", "renamed-bundle"))
        # Recorded before manual leaves the source: prod installs every built bundle.
        self.step(
            "04-renamed-bundle-list",
            lambda: self.record_bundles("renamed-bundle-list"),
        )
        # Remove manual from the source product; prod still installs its retained bundle.
        self.step(
            "04-renamed-remove-manual",
            lambda: self.guest("DEV", "renamed-remove-manual"),
        )
        order = list(self.meta["bundles_built"])
        for name in order:
            self.step(
                "05-transfer-" + name,
                lambda n=name: self.transfer(bundle=n, tree="renamed"),
            )
        self.step(
            "06-prepare-host",
            lambda: self.guest("PROD", "prepare-host", bundle="gateway"),
        )
        # The target never has the source checkout or the renamed tree.
        for name in order:
            self.step(
                "06-install-" + name,
                lambda n=name: self.guest("PROD", "install", bundle=n),
            )
            self.step("06-healthy-" + name, lambda: self.guest("PROD", "health"))
        self.step(
            "07-host-path-safety",
            lambda: self.guest("PROD", "host-path-safety", bundle="gateway"),
        )
        self.step(
            "07-release-protection",
            lambda: self.guest("PROD", "rpm-release-protection", bundle="gateway"),
        )
        self.step("07-healthy-host-repeat", lambda: self.guest("PROD", "health"))
        self.step("07-init-check", lambda: self.guest("PROD", "renamed-init-check"))
        self.step("07-audit-digest", lambda: self.guest("PROD", "audit-digest"))
        if self.status_retry:
            self.step(
                "07-status-retry",
                lambda: self.guest("PROD", "status-retry", bundle="orders"),
            )
        self.step("08-credentials", lambda: self.credentials("login-service"))
        self.step("08-e2e", lambda: self.guest("DEV", "renamed-e2e"))
        self.step("08-markers", lambda: self.guest("DEV", "renamed-markers-create"))
        self.step("09-restart", lambda: self.guest("PROD", "restart"))
        self.step(
            "09-markers-restart", lambda: self.guest("DEV", "renamed-markers-check")
        )
        self.step(
            "09-redeploy-orders",
            lambda: self.guest("PROD", "install", bundle="orders"),
        )
        self.step("09-healthy-redeploy", lambda: self.guest("PROD", "health"))
        self.step(
            "09-markers-redeploy", lambda: self.guest("DEV", "renamed-markers-check")
        )
        # A newer inventory release without route and client removes both.
        self.step(
            "10-inventory-drop-registrations",
            self.inventory_without_registrations,
        )
        self.step(
            "10-transfer-inventory-without-registrations",
            lambda: self.transfer(
                version=self.meta["inventory_without_registrations"],
                bundle="inventory",
                tree="renamed",
            ),
        )
        self.step(
            "10-install-inventory-without-registrations",
            lambda: self.guest("PROD", "install", bundle="inventory"),
        )
        self.step(
            "10-healthy-without-registrations", lambda: self.guest("PROD", "health")
        )
        self.step(
            "10-registrations-removed",
            lambda: self.guest(
                "PROD", "renamed-registrations-removed", bundle="inventory"
            ),
        )
        self.step(
            "10-survivor-after-removal", lambda: self.guest("DEV", "renamed-survivor")
        )
        self.step(
            "10-uninstall-inventory",
            lambda: self.guest("PROD", "renamed-uninstall", bundle="inventory"),
        )
        self.step("10-survivor", lambda: self.guest("DEV", "renamed-survivor"))
        self.step(
            "10-uninstall-manual-from-retained-bundle",
            lambda: self.guest("PROD", "renamed-uninstall", bundle="manual"),
        )
        self.step(
            "10-survivor-after-manual", lambda: self.guest("DEV", "renamed-survivor")
        )
        self.step("10-home-unchanged", lambda: self.guest("PROD", "home-unchanged"))
        self.finished = True

    def transfer_image(self, name):
        """Copy the delivery image media/<name>.iso from DEV through the controller to PROD.

        The controller's copy is removed once PROD has it.
        """
        base = "podman-offline-acceptance/" + self.id
        path = base + "/media/" + name + ".iso"
        local = self.folder / (name + ".iso")
        # The image holds the private key: private on every host it passes.
        self.ssh("PROD", "install -d -m 0700 " + shlex.quote(base + "/media"))
        try:
            self.command(SCP + [self.host("DEV") + ":" + path, local])
            local.chmod(0o600)
            self.command(SCP + [local, self.host("PROD") + ":" + path])
            self.ssh("PROD", "chmod 0600 " + shlex.quote(path))
        finally:
            local.unlink(missing_ok=True)
        self.write("image=" + name + "\n")

    def transfer_ca(self):
        """The demo supplier's public CA certificate: DEV to PROD's private medium/.

        For PROD's own HTTPS checks; the CA key stays on DEV.
        """
        assert self.private is not None
        base = "podman-offline-acceptance/" + self.id
        local = self.private / "medium"
        (local / "PKI/private").mkdir(parents=True, mode=0o700)
        self.command(
            SCP
            + [
                self.host("DEV") + ":" + base + "/medium/PKI/private/ca.crt",
                local / "PKI/private/ca.crt",
            ]
        )
        self.ssh("PROD", "mkdir -m 700 " + shlex.quote(base + "/medium"))
        self.command(
            SCP + ["-r", local / "PKI", self.host("PROD") + ":" + base + "/medium/"]
        )

    def transfer_medium(self):
        """transfer_ca, and platform/credentials/ in the delivery layout beside it.

        The harness compares PROD's copy with what was handed over; the delivery
        media themselves are images (transfer_image). The controller keeps its
        copy in the private directory (the runtime user's laptop, for scp) until
        cleanup.
        """
        self.transfer_ca()
        assert self.private is not None
        base = "podman-offline-acceptance/" + self.id
        local = self.private / "medium"
        self.command(
            SCP + ["-r", self.host("DEV") + ":" + base + "/medium/platform", local]
        )
        self.command(
            SCP
            + ["-r", local / "platform", self.host("PROD") + ":" + base + "/medium/"]
        )

    def transfer_whoami_environment(self):
        """The demo's environment file to PROD's run directory, as delivered."""
        base = "podman-offline-acceptance/" + self.id
        self.command(
            SCP
            + [
                str(ROOT / "config/whoami.yaml"),
                self.host("PROD") + ":" + base + "/whoami.yaml",
            ]
        )

    def execute_whoami(self):
        """Install the .NET/TypeScript demo app3 offline and check its conversion risks.

        A focused scenario outside the fixed matrix. PROD gets only
        platform, identity and app3. The checks cover sign-in through Duende,
        the trust chain's subPath files in the running backend, a session kept
        across a restart and a reboot (Data Protection keys), the certificate
        error without the environment's CA, the internal variant without the
        chain, and the restored public variant.
        """
        for action in (
            "build-images",
            "pull-images",
            "dev-up",
            "venv",
            "dev-whoami-e2e",
            "dev-down",
        ):
            self.step("03-" + action, lambda a=action: self.guest("DEV", a))
        # Neutral bundles; the target's environment file registers app3.
        self.step("04-bundle", lambda: self.guest("DEV", "bundle"))
        self.step("04-bundle-list", lambda: self.record_bundles("bundle-list"))
        order = ["platform", "identity", "app3"]
        for name in order:
            self.step("05-transfer-" + name, lambda n=name: self.transfer(bundle=n))
        self.step(
            "06-prepare-host",
            lambda: self.guest("PROD", "prepare-host", bundle="platform"),
        )
        # The demo's environment file, placed on the target, decides
        # app3's registration; every install below deploys with it.
        self.step("06-environment-file", self.transfer_whoami_environment)
        self.step(
            "06-whoami-environment",
            lambda: self.guest("PROD", "whoami-environment", bundle="app3"),
        )
        for name in order:
            self.step(
                "06-install-" + name,
                lambda n=name: self.guest("PROD", "install", bundle=n),
            )
            self.step("06-healthy-" + name, lambda: self.guest("PROD", "health"))
        self.step(
            "06-whoami-api-registration",
            lambda: self.guest("PROD", "whoami-api-registration", bundle="app3"),
        )
        self.step("07-check", lambda: self.guest("PROD", "check"))
        self.step(
            "07-release-protection",
            lambda: self.guest("PROD", "rpm-release-protection", bundle="platform"),
        )
        self.step(
            "07-whoami-chain-mounts",
            lambda: self.guest("PROD", "whoami-chain-mounts", bundle="app3"),
        )
        self.step("08-credentials", self.credentials)
        self.step("08-whoami-e2e", lambda: self.guest("DEV", "whoami-e2e"))
        self.step(
            "08-whoami-log-safety",
            lambda: self.guest("PROD", "whoami-log-safety", bundle="app3"),
        )
        self.step(
            "08-whoami-session-create",
            lambda: self.guest("DEV", "whoami-session-create"),
        )
        self.step(
            "09-whoami-restart",
            lambda: self.guest("PROD", "whoami-restart", bundle="app3"),
        )
        self.step(
            "09-whoami-session-restart",
            lambda: self.guest("DEV", "whoami-session-check"),
        )
        self.step("09-reboot", self.reboot)
        self.step(
            "09-wait-boot-service", lambda: self.guest("PROD", "wait-boot-service")
        )
        self.step("09-check-after-reboot", lambda: self.guest("PROD", "check"))
        self.step(
            "09-whoami-session-reboot",
            lambda: self.guest("DEV", "whoami-session-logout"),
        )
        # Fault injection. As in every scenario, nothing changes PROD after a
        # failed step: app3 keeps the injected state as evidence until the next
        # run resets the VM, and the report names that state (WHOAMI_INJECTED).
        self.meta["whoami_injected"] = WHOAMI_INJECTED["chain"]
        self.step(
            "10-whoami-chain-break",
            lambda: self.guest("PROD", "whoami-chain-break", bundle="app3"),
        )
        self.meta["whoami_injected"] = WHOAMI_INJECTED["internal"]
        self.step(
            "10-whoami-internal",
            lambda: self.guest("PROD", "whoami-internal", bundle="app3"),
        )
        self.step("10-whoami-internal-e2e", lambda: self.guest("DEV", "whoami-e2e"))
        self.step(
            "10-whoami-restore",
            lambda: self.guest("PROD", "whoami-restore", bundle="app3"),
        )
        self.meta["whoami_injected"] = WHOAMI_INJECTED["restored"]
        self.step("10-whoami-restored-e2e", lambda: self.guest("DEV", "whoami-e2e"))
        self.step("10-check-restored", lambda: self.guest("PROD", "check"))
        # Target environments, app3 being Identity's API through the file:
        # an install without the environment, invalid records, another secret
        # line for the same version, a pending app3 with a changed file, and app3
        # taken out of the file and put back.
        for name in ("plain", "records", "rotate", "pending", "remove", "return"):
            self.step(
                "10-environment-" + name,
                lambda n=name: self.guest(
                    "PROD", "whoami-environment-" + n, bundle="app3"
                ),
            )
            if name in ("rotate", "pending", "return"):
                self.step(
                    "10-environment-" + name + "-e2e",
                    lambda: self.guest("DEV", "whoami-e2e"),
                )
        # An exported variable and escaped text in app3's
        # overrides, through the running container.
        self.step(
            "10-variables",
            lambda: self.guest("PROD", "whoami-variables", bundle="app3"),
        )
        self.step("10-variables-e2e", lambda: self.guest("DEV", "whoami-e2e"))
        # The same through MOUNTS: a newer app3 that mounts such a file.
        parts = self.meta["bundles_built"]["app3"].split(".")
        mounts_version = ".".join(parts[:-1] + [str(int(parts[-1]) + 1)])
        self.step(
            "10-mounts-build",
            lambda: self.guest(
                "DEV", "app3-upgrade-bundle", mounts_version, bundle="app3"
            ),
        )
        self.step(
            "10-mounts-transfer", lambda: self.transfer(mounts_version, bundle="app3")
        )
        self.step(
            "10-mounts",
            lambda: self.guest("PROD", "whoami-mounts", mounts_version, bundle="app3"),
        )
        self.step("10-mounts-e2e", lambda: self.guest("DEV", "whoami-e2e"))
        self.step("10-check-environment", lambda: self.guest("PROD", "check"))
        self.step("10-home-unchanged", lambda: self.guest("PROD", "home-unchanged"))
        self.finished = True

    def inventory_without_registrations(self):
        """Build a newer inventory without route and client on DEV; record its version."""
        versions = bundle_versions(
            self.guest("DEV", "renamed-inventory-drop"), self.product
        )
        version = versions["inventory"]
        if version == self.meta["bundles_built"]["inventory"]:
            raise RuntimeError(
                "The inventory release without registrations is not newer"
            )
        self.meta["inventory_without_registrations"] = version
        self.write("inventory_without_registrations=" + version + "\n")

    def report(self):
        """Generate report and evidence; only a complete, error-free run gives CLEAN PASS."""
        records = [
            json.loads(line)
            for line in (self.folder / "record.jsonl").read_text().splitlines()
        ]
        evidence_logs = (
            (record["step"], (self.folder / record["log"]).read_text(errors="replace"))
            for record in records
        )
        fapolicyd = fapolicyd_evidence.read(evidence_logs)
        # The install probe tries commands that may be denied; it records them itself.
        denied = fapolicyd[1] and not self.install_probe
        verdict = (
            "CLEAN PASS"
            if self.finished
            and all(r["result"] == "PASS" for r in records)
            and not denied
            else "NOT CLEAN"
        )
        fence = chr(96) * 3
        lines = [
            "# Acceptance " + self.id,
            "",
            "**" + verdict + "**",
            "",
            "Warnings: " + ("; ".join(sorted(self.warnings)) or "none recorded"),
            "",
            "Persistent files: only names and same/changed are recorded; hashes remain in memory.",
            "",
            "Metadata recorded by the runner:",
            fence + "json",
            json.dumps(self.meta, indent=2),
            fence,
            "",
            "| Step | Result | Seconds | Log |",
            "| --- | --- | ---: | --- |",
        ]
        for record in records:
            lines.append(
                "| {step} | {result} | {seconds} | [{log}]({log}) |".format(**record)
            )
        lines += [
            "",
            "A failed step stops execution. Later steps were NOT TESTED.",
            "Only read-only prod launch diagnostics, audit collection and secret cleanup may run after a failed step. No automatic step retries or repairs.",
            "The opt-in status-retry probe performs its controlled retry and config restoration inside that step.",
        ]
        injected = self.meta.get("whoami_injected")
        if injected and injected != WHOAMI_INJECTED["restored"]:
            lines.append(
                "--whoami stopped during fault injection: app3 on PROD may still hold "
                + injected
                + ". It is not restored after a failure; the next run resets the VM."
            )
        lines += fapolicyd_evidence.report(*fapolicyd)
        lines.append("")
        report = "\n".join(lines)
        (self.folder / "REPORT.md").write_text(report)
        evidence = [report, "\n# Evidence excerpts (full output in linked logs)\n"]
        for record in records:
            path = self.folder / record["log"]
            data = path.read_bytes()
            evidence += [
                "\n## " + record["step"],
                "Log SHA256: " + hashlib.sha256(data).hexdigest(),
                fence + "text",
                data.decode()
                if record["step"]
                in ("11-prod-audit", "11-launch-audit", "12-prod-audit")
                or record["step"].startswith("09-launch-audit-")
                else "\n".join(data.decode().splitlines()[-65:]),
                fence,
            ]
        (self.folder / "EVIDENCE.md").write_text("\n".join(evidence) + "\n")
        say(verdict + ": " + str(self.folder / "EVIDENCE.md"))
        return verdict == "CLEAN PASS"


def main():
    """Start a new run ID and produce report and cleanup even on failure."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--run", required=True)
    parser.add_argument(
        "--config", default="~/.config/podman-offline-acceptance/lab.env"
    )
    parser.add_argument("--first-app", choices=["app1", "app2"], default="app1")
    parser.add_argument(
        "--help-only",
        action="store_true",
        help="Install app1/platform then help and upgrade only help",
    )
    parser.add_argument(
        "--identity-only",
        action="store_true",
        help="Install all components and verify only the independent Identity upgrade",
    )
    parser.add_argument(
        "--platform-help-only",
        action="store_true",
        help="Verify platform/help without Identity or apps",
    )
    parser.add_argument(
        "--renamed-product",
        action="store_true",
        help="Generate the renamed product from the demo and run its dev and offline lifecycle",
    )
    parser.add_argument("action", choices=["run"])
    parser.add_argument(
        "--status-retry",
        action="store_true",
        help="Inject a same-version install failure and verify status/retry on disposable PROD",
    )
    parser.add_argument(
        "--whoami",
        action="store_true",
        help="Install platform, identity and the .NET/TypeScript app3 and check them offline",
    )
    parser.add_argument(
        "--rpm-manual",
        action="store_true",
        help="Run the production manual's commands for the RPM delivery",
    )
    parser.add_argument(
        "--install-probe",
        action="store_true",
        help="Probe the first administrator commands from a noexec ISO medium",
    )
    parser.add_argument(
        "--image-layout",
        action="store_true",
        help="Compare ways to carry several images in an RPM built by a restricted container",
    )
    parser.add_argument(
        "--upgrade-from",
        metavar="COMMIT",
        help="Install the delivery of an earlier commit and upgrade it to this checkout's",
    )
    parser.add_argument(
        "--walkthrough",
        action="store_true",
        help="With --upgrade-from: leave the upgrade to a reviewer, then check it",
    )
    parser.add_argument(
        "--two-certificates",
        action="store_true",
        help="With --walkthrough: Identity's signing certificate is replaced too",
    )
    parser.add_argument(
        "--recovery",
        action="store_true",
        help="Follow the manual from each refusal, a full disk included, to a working end",
    )
    parser.add_argument(
        "--whole-catalog",
        action="store_true",
        help="Deliver every catalog component together and follow the manual with an environment file",
    )
    parser.add_argument(
        "--strict-fapolicyd",
        action="store_true",
        help="With --rpm-manual or --install-probe: apply the strict fapolicyd profile P2 first",
    )
    args = parser.parse_args()
    if args.whoami and args.status_retry:
        parser.error("--whoami is a separate focused scenario")
    if args.rpm_manual and args.status_retry:
        parser.error("--rpm-manual is a separate focused scenario")
    if args.install_probe and args.status_retry:
        parser.error("--install-probe is a separate focused scenario")
    if args.image_layout and (args.status_retry or args.first_app != "app1"):
        parser.error("--image-layout is a separate focused scenario")
    if args.upgrade_from is not None and (
        args.status_retry or args.first_app != "app1"
    ):
        parser.error("--upgrade-from is a separate focused scenario with app1")
    if args.walkthrough and args.upgrade_from is None:
        parser.error("--walkthrough needs --upgrade-from")
    if args.two_certificates and not args.walkthrough:
        parser.error("--two-certificates needs --walkthrough")
    if args.walkthrough and not sys.stdin.isatty():
        parser.error("--walkthrough waits for an answer: run it in a terminal")
    if args.recovery and (args.status_retry or args.first_app != "app1"):
        parser.error("--recovery is a separate focused scenario with app1")
    if args.whole_catalog and (args.status_retry or args.first_app != "app1"):
        parser.error("--whole-catalog installs every component at once")
    if args.strict_fapolicyd and not (args.rpm_manual or args.install_probe):
        parser.error(
            "--strict-fapolicyd applies only to --rpm-manual or --install-probe"
        )
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_-]{0,79}", args.run):
        parser.error("Invalid run ID")
    if (
        sum(
            (
                args.help_only,
                args.identity_only,
                args.platform_help_only,
                args.renamed_product,
                args.whoami,
                args.rpm_manual,
                args.install_probe,
                args.image_layout,
                args.upgrade_from is not None,
                args.recovery,
                args.whole_catalog,
            )
        )
        > 1
    ):
        parser.error("Choose only one focused scenario")
    os.umask(0o077)
    if args.status_retry and args.platform_help_only:
        parser.error("--status-retry requires app1 or the renamed orders component")
    run = Run(args.run, args.config, args.first_app)
    run.help_only = args.help_only
    run.identity_only = args.identity_only
    run.platform_help_only = args.platform_help_only
    run.renamed_product = args.renamed_product
    run.status_retry = args.status_retry
    run.whoami = args.whoami
    run.rpm_manual = args.rpm_manual
    run.install_probe = args.install_probe
    run.image_layout = args.image_layout
    run.upgrade_from = args.upgrade_from
    run.walkthrough = args.walkthrough
    run.two_certificates = args.two_certificates
    run.recovery = args.recovery
    run.whole_catalog = args.whole_catalog
    run.strict_fapolicyd = args.strict_fapolicyd
    if args.walkthrough:
        # Closing the terminal must not end the run with its secrets left. Without the
        # signal, the wait for an answer ends in an error, and the cleanup follows.
        signal.signal(signal.SIGHUP, signal.SIG_IGN)
        signal.signal(signal.SIGTERM, terminated)
    try:
        run.execute()
    except (Exception, KeyboardInterrupt) as error:  # noqa: BLE001 - always produce evidence
        say(str(error), sys.stderr)
    finally:
        if args.walkthrough:
            signal.signal(signal.SIGTERM, signal.SIG_IGN)  # the cleanup is under way
        run.finalize()
    return 0 if run.report() else 1


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except (OSError, ValueError) as error:
        print("ERROR: " + str(error), file=sys.stderr)
        raise SystemExit(1)
