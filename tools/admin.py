"""<product>-admin: install a delivery and prepare this host.

The RPMs are unsigned. The <product>-tools RPM (rpms.py) installs this file as
/usr/libexec/<product>-tools/admin.py beside bundle.yaml (the product name),
scripts/prepare-host.sh, removal_check.py and the two deployment modules it imports; the
command is /usr/sbin/<product>-admin.

    sudo <product>-admin <directory> [--user <account>] [--port <port>]
    sudo <product>-admin --remove <component>

The directory is opened once and everything in it is read through that
descriptor, so a renamed or replaced path cannot mix two deliveries within
one process. Newly installed tools (step 4) start as a new process and open
the path again, so the delivery must stay in place, unchanged, until the
command ends. A link inside it is refused. The command copies the RPM files
whose names start with <product>- into a private root-only directory and
reads from those copies which are this product's packages; an unreadable RPM
file stops it before any question. That content decides what the command
does. With this product's packages it installs them, in this order, each
step only after the previous one succeeded:

1. Ask for the runtime account and HTTPS port the first time; later they come
   from the host (the owner of /var/lib/<product>/state, /etc/<product>/host.conf).
2. Preflight: stop before any component or server setting changes, and say who
   must act. After step 4 the new tools run it again.
3. Decide from the private copies: the newest version per component; refuse
   one older than installed, or one installed under the same name and version
   with other content; reinstall an identical one that fails rpm -V.
4. Newer tools first, then start the new command again with the same answers.
5. One offline dnf transaction for the releases.
6. Host preparation: persistent journal, prepare-host.sh, host.conf.
7. Run the newest release of each component once as the runtime account, so a
   release fapolicyd does not trust stops here and not in the runtime command.
8. Credentials, when the directory holds any (below). The releases are
   installed first, so each credentials folder is checked against them; a
   stop here retires nothing.
9. Retirement: remove an older release once the runtime account
   has completed a newer version of its component and has no unfinished
   installation of it. The newest release's own deploy.sh status --json,
   run as the account, says so; root reads only that bounded JSON. Each
   release is removed in its own dnf transaction, allowed by a single-use
   authorization the package's erase guard reads (rpms.py).

Credentials: copy <directory>/<component>/credentials/... into
/var/lib/<product>/incoming/ with the same layout. Root reads the delivery; a
child process running as the runtime account writes, so root never writes
into the account's directories. A directory with credentials and no package
of this product only hands them over, on a prepared host for installed components: nothing
is installed, removed or prepared again. A directory with neither is
refused.

--remove <component>: erase every release package of one component, the newest
included, after the runtime account has uninstalled it. It needs no delivery
and keeps the tools, the prepared host and the component's kept data. Only the
administrator's argument and the RPM database decide what is erased; the
account's checks (removal_check.py) can only stop it.
"""

import base64
import grp
import ipaddress
import json
import os
import pwd
import re
import select as io_select
import shutil
import signal
import stat
import subprocess
import sys
import tempfile
import time
import typing
from pathlib import Path

import host
import yaml
from host import (
    QUERY,
    RELEASE_PATH,
    ToolError,
    ask,
    configured_port,
    delivery,
    host_conf,
    installed,
    newest_releases,
    package_key,
    port_number,
    prepared_account,
    product_name,
    run,
    version_key,
)

from deployment import arguments, output

log = output.log

# Host paths; tests point them at temporary files.
JOURNAL = Path("/var/log/journal")
RUN = Path("/run")
OS_RELEASE = Path("/etc/os-release")
FAPOLICYD_CONF = Path("/etc/fapolicyd/fapolicyd.conf")
RESOLV_CONF = Path("/etc/resolv.conf")
TCP_SOCKETS = (Path("/proc/net/tcp"), Path("/proc/net/tcp6"))
VAR_TMP = Path("/var/tmp")  # where Podman unpacks an image before storing it

DEFAULT_PORT = 8443
TRUST_WAIT = 30  # seconds for fapolicyd to learn about newly installed files
REPORT_LIMIT = 64 * 1024  # bytes read from a command run as the runtime account
STATUS_WAIT = 120  # seconds for deploy.sh status --json as the runtime account
CHECK_WAIT = 90  # seconds for removal_check.py in the account's user manager
CHECK = ["/usr/bin/python3", "-E", "-s", "-B"]  # how removal_check.py is started
CREDENTIAL_LIMIT = 1024 * 1024  # bytes per credential file
PRIVILEGED_GROUPS = {"root", "wheel", "adm", "systemd-journal"}
# Newer tools may already be installed: they are what runs this preflight.
PREFLIGHT_STOP = (
    "Preflight stopped before any component or server setting was changed:\n- "
)

# The RPMs are unsigned, so this is the one place that turns dnf's
# signature check off. No repository is contacted, and an erase never takes
# packages dnf considers unneeded with it.
DNF = [
    "dnf",
    "--disablerepo=*",
    "--setopt=localpkg_gpgcheck=0",
    "--setopt=clean_requirements_on_remove=False",
    "-y",
    "-q",
]

# Executables the product uses on the host, with the OL9 package providing each.
REQUIRED = {
    "rpm": "rpm",
    "dnf": "dnf",
    "setpriv": "util-linux",
    "getenforce": "libselinux-utils",
    "semanage": "policycoreutils-python-utils",
    "restorecon": "policycoreutils",
    "systemctl": "systemd",
    "systemd-analyze": "systemd",
    "systemd-tmpfiles": "systemd",
    "journalctl": "systemd",
    "loginctl": "systemd",
    "firewall-cmd": "firewalld",
    "fapolicyd": "fapolicyd",
    "newuidmap": "shadow-utils-subid",
    "openssl": "openssl",
    "newgidmap": "shadow-utils-subid",
    "usermod": "shadow-utils",
    "getfacl": "acl",
    "sudo": "sudo",
    "podman": "podman",
}

DIRECTORY_FLAGS = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC
# The delivery directory itself is the administrator's argument and may be a
# link; links inside it are refused.
DELIVERY_FLAGS = os.O_RDONLY | os.O_DIRECTORY | os.O_CLOEXEC
FILE_FLAGS = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC


def as_account(account):
    """Run the rest of a command as the runtime account, without any privilege."""
    return [
        "setpriv",
        f"--reuid={account.pw_uid}",
        f"--regid={account.pw_gid}",
        "--clear-groups",
        "--inh-caps=-all",
        "--ambient-caps=-all",
        "--bounding-set=-all",
        "--no-new-privs",
        "--",
    ]


def run_release(account, release, *arguments):
    """deploy.sh of an installed release as the account, in a cleared environment."""
    return as_account(account) + [
        "env",
        "-i",
        f"HOME={account.pw_dir}",
        "PATH=/usr/bin:/bin",
        "LANG=C.UTF-8",
        "bash",
        str(release / "deploy.sh"),
        *arguments,
    ]


def run_bounded(command, seconds, limit=REPORT_LIMIT):
    """Run a command as the runtime account with a time limit and an output cap.

    Its output is not trusted: a child that hangs or floods stdout/stderr
    must not stall or exhaust the root command. The command runs in its own
    session; on either limit its whole process group is killed and reaped,
    and the result's returncode is None.
    """
    log.debug("+ " + " ".join(command))
    process = subprocess.Popen(
        command,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        env=dict(os.environ, LC_ALL="C"),
        start_new_session=True,
    )
    out, err = process.stdout, process.stderr
    assert out is not None and err is not None
    chunks = {out: [], err: []}
    reading = [out, err]
    deadline = time.monotonic() + seconds
    size, exceeded, status = 0, False, None
    try:
        while reading and not exceeded:
            left = deadline - time.monotonic()
            ready = io_select.select(reading, [], [], left)[0] if left > 0 else []
            if not ready:
                exceeded = True
            for stream in ready:
                data = os.read(stream.fileno(), 65536)
                if not data:
                    reading.remove(stream)
                chunks[stream].append(data)
                size += len(data)
                exceeded = exceeded or size > limit
        if not exceeded:
            try:
                status = process.wait(max(deadline - time.monotonic(), 0))
            except subprocess.TimeoutExpired:
                pass
    finally:
        # Also on an exception (Ctrl+C): the group is in its own session and
        # would outlive this command. It may be gone already.
        try:
            if status is None:
                try:
                    os.killpg(process.pid, signal.SIGKILL)
                except ProcessLookupError:
                    pass
                process.wait()
        finally:
            out.close()
            err.close()
    text = {s: b"".join(c).decode(errors="replace") for s, c in chunks.items()}
    # returncode None means a limit was reached (callers check for 0 or 1).
    return subprocess.CompletedProcess(
        command, typing.cast(int, status), text[out], text[err]
    )


def last_line(result):
    detail = (result.stderr or "").strip().splitlines()
    return detail[-1] if detail else ""


# Answers -----------------------------------------------------------------


def answers(product, args):
    """The runtime account and HTTPS port: from the host once prepared, else asked.

    The owner of state/ is the account (prepare-host.sh creates it) and
    host.conf the port; neither is changed after the first preparation.
    """
    prepared = prepared_account(product)
    account = prepared.pw_name if prepared else None
    if account and args.user and args.user != account:
        raise ToolError(
            f"{product} runs as {account} on this host; another account is not supported"
        )
    account = (
        account
        or args.user
        or ask(
            "Runtime account (an existing login account without sudo)", None, "--user"
        )
    )
    port = configured_port(product)
    if port and args.port and args.port != port:
        raise ToolError(
            f"{product} uses HTTPS port {port} on this host; changing it is not supported"
        )
    if not port and not args.port:
        try:
            args.port = port_number(ask("HTTPS port", str(DEFAULT_PORT), "--port"))
        except ValueError:
            raise ToolError("The HTTPS port must be a number 1024-65535") from None
    return account, port or args.port


# Preflight ---------------------------------------------------------------


def check_os():
    text = OS_RELEASE.read_text()
    if not (
        re.search(r"^ID=[\"']?ol[\"']?$", text, re.MULTILINE)
        and re.search(r"^VERSION_ID=[\"']?9(\.[0-9]+)?[\"']?$", text, re.MULTILINE)
    ):
        yield "This host is not Oracle Linux 9; use a supported host"


def check_selinux():
    mode = run(["getenforce"]).stdout.strip()
    if mode != "Enforcing":
        yield f"SELinux is {mode}; the system administrator sets it to Enforcing"


def check_service(service):
    state = run(["systemctl", "is-active", service], check=False).stdout.strip()
    if state != "active":
        yield (
            f"{service} is {state or 'not active'}; "
            "the system administrator starts and enables it"
        )


def check_fapolicyd():
    """What the product needs from fapolicyd: trust in RPM files."""
    try:
        # A comment in another encoding says nothing about the settings.
        text = FAPOLICYD_CONF.read_text(encoding="utf-8", errors="replace")
    except OSError as error:
        yield (
            f"{FAPOLICYD_CONF} cannot be read ({error.strerror}); "
            "the security administrator restores it"
        )
        return
    settings = {}
    for line in text.splitlines():
        match = re.fullmatch(r"\s*([a-z_]+)\s*=\s*(.*?)\s*", line)
        if match:
            settings[match.group(1)] = match.group(2)
    trust = [item.strip() for item in settings.get("trust", "rpmdb,file").split(",")]
    if "rpmdb" not in trust:
        yield (
            f"fapolicyd does not trust the RPM database (trust = {settings['trust']} "
            f"in {FAPOLICYD_CONF}); the security administrator adds rpmdb"
        )
    cache = settings.get("subj_cache_size", "")
    if not cache.isdigit() or int(cache) < 16381:
        yield (
            f"Set subj_cache_size = 16381 in {FAPOLICYD_CONF} and restart fapolicyd "
            "(security administrator); a smaller cache denies Podman at start"
        )


def check_resolv_conf(name):
    """Podman, run as the account, starts no container unless it can read the file.

    An empty file is enough, and so is a link to one.
    """
    remedy = "; Podman starts no container without it (system administrator)"
    if not RESOLV_CONF.is_file():
        yield (
            f"{RESOLV_CONF} is missing or not a file; set the server's DNS server, "
            "or create an empty file if the site has none" + remedy
        )
        return
    try:
        account = pwd.getpwnam(name)
    except KeyError:
        return  # check_account names it
    if shutil.which("setpriv") is None:
        return  # preflight names it
    result = run(
        as_account(account) + ["test", "-r", str(RESOLV_CONF)],
        check=False,
    )
    if result.returncode == 1:
        yield (
            f"{RESOLV_CONF} cannot be read by {name}; run chmod 644 {RESOLV_CONF}"
            + remedy
        )
    elif result.returncode != 0:
        yield (
            f"Could not check whether {name} can read {RESOLV_CONF} "
            f"(exit {result.returncode}): {result.stderr.strip()}"
        )


def check_journal():
    """User journals need persistent storage split per user."""
    values = {"Storage": "auto", "SplitMode": "uid"}
    section = ""
    try:
        text = run(["systemd-analyze", "cat-config", "systemd/journald.conf"]).stdout
    except UnicodeDecodeError:
        yield (
            "journald's settings are not valid UTF-8; the system administrator corrects "
            "them (systemd-analyze cat-config systemd/journald.conf shows the files)"
        )
        return
    for line in text.splitlines():
        line = line.strip()
        if line.startswith("[") and line.endswith("]"):
            section = line[1:-1]
        elif section == "Journal" and "=" in line and not line.startswith(("#", ";")):
            key, value = (part.strip() for part in line.split("=", 1))
            if key in values:
                values[key] = value
    if values["Storage"] not in ("auto", "persistent"):
        yield (
            f"journald has Storage={values['Storage']}; the system administrator "
            "allows persistent journals (Storage=auto or persistent)"
        )
    if values["SplitMode"] != "uid":
        yield (
            f"journald has SplitMode={values['SplitMode']}; "
            "the system administrator sets SplitMode=uid"
        )


def check_account(name):
    """An ordinary login account without sudo rights or privileged groups."""
    try:
        account = pwd.getpwnam(name)
    except KeyError:
        yield (
            f"Account {name} does not exist; create it with the organisation's "
            "normal procedure first"
        )
        return
    if account.pw_uid < 1000:
        yield (
            f"{name} has UID {account.pw_uid}, a system account's; use an ordinary "
            "login account (UID 1000 or higher)"
        )
    if 61184 <= account.pw_uid <= 65535:
        yield (
            f"{name} has UID {account.pw_uid}; 61184 to 65535 are reserved for the "
            "system, so use an account with another UID from 1000 up"
        )
    if account.pw_gid == 0:
        yield f"{name} has the primary group GID 0 (root); use an account without it"
    if account.pw_shell.endswith(("/nologin", "/false")):
        yield f"{name} cannot log in (shell {account.pw_shell}); use a login account"
    groups = set()
    for gid in os.getgrouplist(name, account.pw_gid):
        try:
            groups.add(grp.getgrgid(gid).gr_name)
        except KeyError:
            groups.add(str(gid))
    if account.pw_gid == 0:
        groups.discard("root")  # named above
    privileged = sorted(groups & PRIVILEGED_GROUPS)
    if privileged:
        yield (
            f"{name} is in the privileged group(s) {', '.join(privileged)}; "
            "use an account without them"
        )
    if shutil.which("sudo") is None:
        return  # preflight names it
    result = run(["sudo", "-n", "-l", "-U", name], check=False)
    # Only the complete denial proves no grants; OL9 may exit 0 either way.
    denial = r"User " + re.escape(name) + r" is not allowed to run sudo on [^\n]+\."
    if not re.fullmatch(denial, (result.stdout + result.stderr).strip()):
        yield (
            f"{name} may use sudo, or its sudo rights could not be read "
            f"(sudo -l -U {name}); the runtime account must have no sudo rights"
        )


def listeners(port):
    """(address, UID) of each program that listens on this TCP port."""
    found = []
    for table in TCP_SOCKETS:
        if not table.exists():  # a server without IPv6 has no tcp6
            continue
        for line in table.read_text().splitlines()[1:]:
            fields = line.split()
            address, number = fields[1].split(":")
            if fields[3] != "0A" or int(number, 16) != port:  # 0A: listening
                continue
            # The kernel writes each group of four bytes in reverse order.
            groups = [address[i : i + 8] for i in range(0, len(address), 8)]
            raw = b"".join(bytes.fromhex(group)[::-1] for group in groups)
            found.append((ipaddress.ip_address(raw), int(fields[7])))
    return found


def check_port(product, port, warnings):
    """Another program on the HTTPS port can keep the gateway from starting.

    The runtime user chooses the product's address later, normally an IPv4 one.
    Only a program on every IPv4 address is certain to be in the way; others are
    added to warnings. The kernel does not say whether one on every IPv6 address
    takes the IPv4 ones too. On a prepared host the runtime account's own
    listeners are the running product.
    """
    prepared = prepared_account(product)
    own = prepared.pw_uid if prepared else None
    others = [address for address, uid in listeners(port) if uid != own]
    find = f"sudo ss -ltnp 'sport = :{port}' shows it"
    if ipaddress.ip_address("0.0.0.0") in others:
        yield (
            f"HTTPS port {port} is used by another program ({find}); the system "
            "administrator asks its owner to free the port, or on a new server "
            "choose another port"
        )
        return
    for address in others:
        if address.is_unspecified:
            warnings.append(
                f"another program uses port {port} on every IPv6 address, and perhaps "
                f"on IPv4 too ({find}); the system administrator asks its owner before "
                "the runtime user installs components"
            )
        else:
            warnings.append(
                f"another program uses port {port} on {address} ({find}); no action is "
                f"needed if {product} uses another address, otherwise the system "
                "administrator asks its owner to free the port"
            )


def space_warnings(product, packages):
    """Warnings when the disks may be too small for the releases not yet installed.

    An estimate, so it never stops, also when it cannot be made: images can share
    layers with each other and with installed ones. dnf itself refuses packages
    that do not fit. A release is almost only its images, so they take about its
    size once more in Podman's storage, and the largest one again while Podman
    unpacks it.
    """
    warnings = []
    try:
        present = {package.name for package in installed(product)}
        query = ["rpm", "-qp", "--queryformat", "%{LONGSIZE}"]
        sizes = [
            int(run([*query, str(package.file)]).stdout)
            for package in newest_releases(packages).values()
            if package.name not in present
        ]
        if not sizes:
            return warnings
        root = host.LIB / product
        file_systems = {}  # device: [a directory on it, bytes needed]
        for path, size in (
            (root / "releases", sum(sizes)),
            (root / "storage", sum(sizes)),
            (VAR_TMP, max(sizes)),
        ):
            while not path.exists():  # a new server: the nearest directory there is
                path = path.parent
            file_systems.setdefault(path.stat().st_dev, [path, 0])[1] += size
        for path, needed in file_systems.values():
            free = shutil.disk_usage(str(path)).free
            if free < needed:
                warnings.append(
                    f"the disk with {path} has {free / 2**30:.1f} GiB free; this "
                    f"delivery may need about {needed / 2**30:.1f} GiB there. The "
                    "system administrator makes room before the runtime user "
                    "installs components"
                )
    except (ToolError, OSError, ValueError) as error:
        warnings.append(
            f"the free disk space could not be estimated ({error}); the system "
            "administrator checks it before the runtime user installs components"
        )
    return warnings


def show_warnings(warnings):
    for warning in warnings:
        log.warning(f"WARNING: {warning}")


def preflight(product, account, port, packages):
    """Every check before a component or server setting changes, naming who acts.

    A check that needs a missing executable is skipped: it could only fail
    because of the package that is already named. Two checks need one only
    for their last part and leave that part out themselves. Each check yields
    its problems, so the ones it found stay when a later part of it fails.
    Returns the warnings, already shown once, for the end of the command.
    """
    warnings = space_warnings(product, packages)
    missing = [name for name in REQUIRED if shutil.which(name) is None]
    errors = [
        f"{name} is missing; install the OL9 package {REQUIRED[name]} from the OS media"
        for name in missing
    ]
    # This package has no executable to look for.
    if run(["rpm", "-q", "rpm-plugin-fapolicyd"], check=False).returncode != 0:
        errors.append(
            "rpm-plugin-fapolicyd is missing; install this OL9 package from the OS "
            "media (without it fapolicyd does not trust newly installed RPM files)"
        )
    for needed, check in (
        ((), check_os),
        (("getenforce",), check_selinux),
        (("systemctl", "firewall-cmd"), lambda: check_service("firewalld")),
        (("systemctl", "fapolicyd"), lambda: check_service("fapolicyd")),
        (("fapolicyd",), check_fapolicyd),
        ((), lambda: check_resolv_conf(account)),
        (("systemd-analyze",), check_journal),
        ((), lambda: check_account(account)),
        ((), lambda: check_port(product, port, warnings)),
    ):
        if any(name in missing for name in needed):
            continue
        try:
            errors.extend(check())
        except (ToolError, OSError) as error:
            errors.append(str(error))
    if missing:
        errors.append(
            "Checks that need a missing package were skipped; install the packages "
            "and run this command again"
        )
    show_warnings(warnings)
    if errors:
        raise ToolError(PREFLIGHT_STOP + "\n- ".join(errors))
    log.info("[OK] preflight")
    return warnings


# Packages ----------------------------------------------------------------


def copy_regular(top, entry, source, target):
    """Copy top/entry (shown as source) without following a link or opening a device."""
    try:
        descriptor = os.open(entry, FILE_FLAGS, dir_fd=top)
    except OSError as error:
        raise ToolError(
            f"Cannot read {source} ({error.strerror}); deliver regular files"
        ) from None
    with os.fdopen(descriptor, "rb") as stream:
        if not stat.S_ISREG(os.fstat(stream.fileno()).st_mode):
            raise ToolError(f"{source} is not a regular file; deliver regular files")
        with open(str(target), "xb") as copy:
            shutil.copyfileobj(stream, copy)


def delivered(product, top, directory, private, entries):
    """Copy the RPM files entries into private; this product's packages in them."""
    packages = []
    for entry in entries:
        copy = private / entry
        copy_regular(top, entry, directory / entry, copy)
        result = run(["rpm", "-qp", "--queryformat", QUERY, str(copy)], check=False)
        if result.returncode != 0:
            # rpm names the private copy; the operator knows the delivered file.
            detail = last_line(result).replace(str(copy), entry)
            raise ToolError(
                f"{directory / entry} is not a readable RPM package"
                + (f" ({detail})" if detail else "")
                + "; ask the supplier for a new copy of the delivery"
            )
        package = host.package(product, result.stdout.strip(), copy)
        if package is None:
            log.warning(f"WARNING: {entry} is not a {product} package; ignored")
            continue
        packages.append(package)
    return packages


def content(query, target):
    """Each file's path, size, digest, mode, owner, group and link; not mtime."""
    lines = run(["rpm", query, "--dump", target]).stdout.splitlines()
    return [line.split(" ")[:2] + line.split(" ")[3:] for line in lines]


def select(product, delivered_packages, packages):
    """Return (install, reinstall): newest delivered build per component, checked.

    One build has one content: two delivered files of one
    package, or a delivered package installed under the same name, must have
    the same files. A delivery older than the newest installed build of its
    component is refused, so a downgrade never reaches the runtime command;
    one that is itself still installed is reported as installed, and the runtime
    command never activates it.
    """

    def identity(package):
        # A release's name holds its version and build; the tools' does not.
        return package.name, package.version, package.build

    by_identity = {}
    for package in delivered_packages:
        first = by_identity.setdefault(identity(package), package)
        if first is not package and content("-qp", str(first.file)) != content(
            "-qp", str(package.file)
        ):
            raise ToolError(
                f"{first.file.name} and {package.file.name} are both {package.name} "
                f"{delivery(package)}, with different content; the delivery itself is "
                "wrong, so ask the supplier for a corrected one"
            )
    # Every delivered build that is installed, not only the newest one chosen
    # below: a changed copy of an installed build is refused even beside a
    # newer build.
    installed = {identity(p) for p in packages}
    for package in by_identity.values():
        if identity(package) in installed and content(
            "-qp", str(package.file)
        ) != content("-q", package.name):
            raise ToolError(
                f"{package.file.name}: {package.name} {delivery(package)} is "
                "installed with other content; one build has one content, so "
                "ask the supplier for a new build"
            )
    newest = {}
    for package in by_identity.values():
        current = newest.get(package.component)
        if current is None or package_key(package) > package_key(current):
            newest[package.component] = package
    install, reinstall = [], []
    for component, package in sorted(newest.items()):
        latest = max(
            (p for p in packages if p.component == component),
            key=package_key,
            default=None,
        )
        if identity(package) in installed:
            if run(["rpm", "-V", package.name], check=False).returncode != 0:
                log.warning(
                    f"WARNING: installed {package.name} {delivery(package)} is "
                    "damaged (rpm -V); reinstalling it"
                )
                reinstall.append(package)
            else:
                log.info(f"[OK] {package.name} {delivery(package)} is installed")
        elif latest and package_key(latest) > package_key(package):
            raise ToolError(
                f"{package.file.name} is older than the installed "
                f"{component or 'tools'} {delivery(latest)}; deliver "
                f"{delivery(latest)} or newer"
            )
        else:
            install.append(package)
    return install, reinstall


def restart(product, args, account, port):
    """Run the newly installed tools with the same delivery path and answers.

    They open the path again and read the packages and credentials from what
    they find there; nothing carries the first process's directory over.
    """
    command = f"/usr/sbin/{product}-admin"
    argv = [command, str(args.directory), "--user", account, "--port", str(port)]
    if args.verbose:
        argv.append("--verbose")
    sys.stdout.flush()
    os.execv(command, argv)


def check_new_names(product, install, delivered_packages):
    """Refuse a new component whose name overlaps with an earlier one's.

    Before its package is installed: the runtime command would refuse it, and
    --remove removes only what was once installed. The account names the
    components it uninstalled; it can only make this refuse.
    """
    before = {package.component for package in installed(product)}
    known = before | {package.component for package in delivered_packages}
    known.discard("")  # the tools
    new = sorted({p.component for p in install} - before)
    account = prepared_account(product)
    if new and account and account.pw_uid != 0:
        result = run_bounded(
            as_account(account)
            + ["env", "-i", "PATH=/usr/bin:/bin", "LANG=C.UTF-8"]
            + CHECK
            + [str(host.TOOLS / "removal_check.py")],
            CHECK_WAIT,
        )
        names = result.stdout.splitlines()
        if result.returncode != 0 or not all(host.ID.fullmatch(n) for n in names):
            raise ToolError(
                f"The components {account.pw_name} uninstalled could not be read from "
                f"{host.LIB / product / 'state/uninstalled'}; no release was "
                "installed. Ask for help"
            )
        known.update(names)
    host.check_names(new, sorted(known))


def install_packages(product, args, account, port, packages, private):
    """Steps 3 to 5; returns only when the newest tools are running."""
    install, reinstall = select(product, packages, installed(product))
    tools = [package for package in install if not package.component]
    if tools:
        run(DNF + ["install", str(tools[0].file)])
        log.info(f"[OK] installed {tools[0].name} {tools[0].version}; starting it")
        # execv replaces this process, so nothing after it removes the copies.
        shutil.rmtree(str(private))
        restart(product, args, account, port)
    check_new_names(product, install, packages)
    if reinstall:
        run(DNF + ["reinstall"] + [str(package.file) for package in reinstall])
    if install:
        run(DNF + ["install"] + [str(package.file) for package in install])
    for package in reinstall + install:
        log.info(f"[OK] installed {package.name}")


# Host --------------------------------------------------------------------


def prepare_host(product, account, port):
    """Step 6: persistent journal, prepare-host.sh, then host.conf."""
    # A volatile journal is not split per user: the runtime account could not
    # read its own service logs. OL9's default Storage=auto keeps the journal
    # persistent once this directory exists.
    if not JOURNAL.is_dir():
        JOURNAL.mkdir(mode=0o755)
        log.info(f"[OK] persistent journal enabled for the whole host ({JOURNAL})")
    run(["systemd-tmpfiles", "--create", "--prefix", str(JOURNAL)])
    run(["journalctl", "--flush"])
    script = host.TOOLS / "scripts/prepare-host.sh"
    command = ["bash", str(script), "--port", str(port), "--user", account.pw_name]
    if run(command, check=False, capture=False).returncode != 0:
        raise ToolError(
            f"Host preparation stopped; fix what it names, then run sudo {product}-admin again"
        )
    # The one source of the port for the runtime command; public, root-owned.
    directory = host.ETC / product
    root_directory(product, directory, 0o755)
    publish(
        product,
        host_conf(product),
        f"# Written by {product}-admin: the HTTPS port opened in the firewall.\n"
        f"HTTPS_PORT={port}\n",
        0o644,
    )


def root_directory(product, directory, mode):
    """Create or repair a root-owned directory with mode.

    0755 for /etc/<product>, which the runtime account reads; 0700 for
    /run/<product>, which only root uses. The mode is set explicitly, also
    on an existing directory: mkdir's mode is reduced by the umask, and
    sudo keeps a stricter one of the administrator (077 would make
    /etc/<product> root-only, so the runtime account could not read
    host.conf). A link, a non-directory or another owner is refused
    before anything changes there.
    """
    try:
        directory.mkdir(mode=mode)
    except FileExistsError:
        pass
    info = directory.lstat()
    if not stat.S_ISDIR(info.st_mode) or info.st_uid != host.ROOT_UID:
        raise ToolError(
            f"{directory} must be a directory owned by root; inspect it, "
            f"then run sudo {product}-admin again"
        )
    directory.chmod(mode)


def publish(product, path, text, mode):
    """Replace path with text in one rename, never writing through an existing object.

    The text is written to <path>.partial first. One left by an interrupted
    run is removed, whether a file, a symbolic link or a hard link
    (removing a name never follows it); a directory there stops the
    command and is left as it is. The new file is created exclusively
    (O_EXCL also refuses a symbolic link at the name), so nothing that
    already exists is opened, and it gets its mode explicitly (the umask
    must not reduce it). The complete, atomic replacement requires one
    admin command at a time, as the manual has it; there is no lock. Two
    runs at the same time still never write through a link, but one can
    publish the other's unfinished file. If that leaves an invalid
    host.conf, the administrator inspects and corrects it before running
    the command again.
    """
    partial = path.with_name(path.name + ".partial")
    try:
        if stat.S_ISDIR(partial.lstat().st_mode):
            raise ToolError(
                f"{partial} is a directory; inspect it, then run sudo {product}-admin again"
            )
        partial.unlink()
    except FileNotFoundError:
        pass
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_CLOEXEC
    with os.fdopen(os.open(str(partial), flags, mode), "w", encoding="utf-8") as stream:
        os.fchmod(stream.fileno(), mode)
        stream.write(text)
        stream.flush()
        os.fsync(stream.fileno())
    os.replace(str(partial), str(path))


def check_trust(product, account, packages):
    """Step 7: run the newest release of each component as the runtime account.

    deploy.sh --help imports the release's Python modules, which fapolicyd
    denies to a non-root account unless it trusts the files. fapolicyd learns
    about new RPM files shortly after the transaction, so retry for a while.
    """
    newest = newest_releases(packages)
    if not newest:
        log.warning(
            f"WARNING: no {product} release is installed yet; deliver the release RPMs"
        )
    for _, package in sorted(newest.items()):
        release = Path(RELEASE_PATH.format(product=product, name=package.name))
        command = run_release(account, release, "--help")
        deadline = time.monotonic() + TRUST_WAIT
        while True:
            result = run_bounded(command, TRUST_WAIT)
            if result.returncode == 0:
                break
            if time.monotonic() >= deadline:
                detail = last_line(result)
                raise ToolError(
                    f"{account.pw_name} cannot run {release}/deploy.sh"
                    + (f" ({detail})" if detail else "")
                    + "; fapolicyd must trust RPM-installed files: the security "
                    "administrator checks fapolicyd-cli --list and the audit log, "
                    f"then run sudo {product}-admin again"
                )
            time.sleep(1)
        log.info(f"[OK] {account.pw_name} can run {package.name}")


# Retirement --------------------------------------------------------------


def runtime_report(product, account, release):
    """{component: (completed, recorded)} and the pending component.

    completed is the (version, build) of the completed install or None;
    recorded the (version, build) of the installed descriptor.

    From the release's own deploy.sh status --json as the account: it reads
    the installed markers, installed metadata and pending record (and refuses
    links or invalid markers), so root never opens the account's files. The
    JSON comes from the account and is checked before any decision; it is the
    account's report, not proof, so the newest release is never removed
    whatever it says. Exit 1 only says that a unit is not active, which
    retirement ignores; anything else, a time limit or too much output keeps
    every release.
    """
    result = run_bounded(run_release(account, release, "status", "--json"), STATUS_WAIT)
    try:
        if result.returncode not in (0, 1):
            raise ValueError("no complete status run")
        report = json.loads(result.stdout)
        if report["product"] != product or not isinstance(report["components"], list):
            raise ValueError("another product or no component list")
        versions = {}
        for item in report["components"]:
            name = item["name"]
            completed = (item["version"], item["build"])
            recorded = (item["recorded_version"], item["recorded_build"])
            if not (
                isinstance(name, str)
                and host.ID.fullmatch(name)
                and name not in versions
                and (completed == (None, None) or valid_delivery(completed))
                and valid_delivery(recorded)
            ):
                raise ValueError("invalid component")
            versions[name] = (
                None if completed == (None, None) else completed,
                recorded,
            )
        pending = report["pending"]
        if pending is not None and not (
            isinstance(pending, dict)
            and pending.get("operation") in ("install", "uninstall")
            and isinstance(pending.get("component"), str)
            and host.ID.fullmatch(pending["component"])
            and isinstance(pending.get("owners"), list)
            and all(
                isinstance(o, str) and host.ID.fullmatch(o) for o in pending["owners"]
            )
            # As registrations.load_pending: unique owners, not the component.
            and len(set(pending["owners"])) == len(pending["owners"])
            and pending["component"] not in pending["owners"]
        ):
            raise ValueError("invalid pending record")
    except (ValueError, TypeError, KeyError, RecursionError):
        detail = last_line(result) or "no valid status --json output"
        raise ToolError(
            f"the installation state of {account.pw_name} could not be read ({detail})"
        ) from None
    return versions, pending and pending["component"]


def valid_delivery(value):
    """A (version, build) pair from a status report: a version and a positive int."""
    version, build = value
    return (
        isinstance(version, str)
        and bool(host.VERSION.fullmatch(version))
        and isinstance(build, int)
        and not isinstance(build, bool)
        and build > 0
    )


def keep_reason(package, versions, pending):
    """Why an older release stays, or None when it may be removed.

    Deliveries are compared by version, then build.
    """
    component = package.component
    if component == pending:
        return f"an installation of {component} is unfinished"
    completed, recorded = versions.get(component, (None, None))
    if completed is None:
        return f"{component} is not installed"
    for version, build in (completed, recorded):
        text = f"{version} build {build}"
        if (package.version, package.build) == (version, build):
            return f"{component} {text} is the installed version"
        if package_key(package) > (version_key(version), build):
            return f"it is newer than the installed {component} {text}"
    return None


def remove(product, package, again):
    """Remove one release package: authorize exactly it, dnf, then check the result.

    The authorization is the package's name-version-release with this
    process's PID and start time, in a root-only file under /run. The
    package's %preun allows the erase only for that content while this
    process is alive, and deletes it (rpms.GUARD); this command deletes it
    too when dnf returns. A killed command therefore leaves nothing a later
    plain erase could use. After an interruption the package is either gone
    or still installed; a repeat checks it again and removes it, also with
    files already missing, and a tree left without its package stops every
    later run (check_trees). again is the command to repeat in messages.
    """
    others = {p.name for p in installed(product)} - {package.name}
    identity = run(
        ["rpm", "-q", "--queryformat", "%{NAME}-%{VERSION}-%{RELEASE}", package.name]
    ).stdout.strip()
    record = RUN / product / "erase-authorization"
    root_directory(product, record.parent, 0o700)
    # Field 22 of /proc/<pid>/stat, the start time: a reused PID differs.
    started = Path("/proc/self/stat").read_text().rsplit(")", 1)[1].split()[19]
    publish(product, record, f"{identity} {os.getpid()} {started}\n", 0o600)
    try:
        result = run(DNF + ["remove", package.name], check=False)
    finally:
        try:
            record.unlink()
        except FileNotFoundError:
            pass
    if result.returncode != 0:
        detail = last_line(result)
        raise ToolError(
            f"dnf remove {package.name} failed (exit {result.returncode})"
            + (f": {detail}" if detail else "")
            + f"; run {again} again"
        )
    left = {p.name for p in installed(product)}
    if package.name in left:
        raise ToolError(
            f"{package.name} is still installed after dnf remove; run {again} again"
        )
    if left != others:
        raise ToolError(
            f"dnf remove {package.name} also removed {', '.join(sorted(others - left))}; "
            f"deliver them again with sudo {product}-admin <delivery directory>"
        )
    tree = host.release_path(product, package)
    if tree.exists() or tree.is_symlink():
        raise ToolError(
            f"{tree} is left after removing {package.name}: no package owns its "
            "files. Ask the supplier before deleting anything"
        )


def check_root_owned(path, kind):
    """Root reads and erases only below what no other account can replace.

    kind is stat.S_ISDIR or stat.S_ISREG; a link is neither.
    """
    info = os.lstat(str(path))
    if not kind(info.st_mode) or info.st_uid != host.ROOT_UID or info.st_mode & 0o022:
        raise ToolError(
            f"{path} is a link, or not root's own; nothing was removed. Ask for help"
        )


def check_trees(product, packages):
    """Stop at a release tree without its package until someone inspects it.

    Files left by a removal, or by one interrupted before its check.
    """
    owned = {package.name for package in packages if package.component}
    releases = host.LIB / product / "releases"
    for path in (releases.parent, releases):
        if path.exists() or path.is_symlink():
            check_root_owned(path, stat.S_ISDIR)
    for tree in sorted(releases.iterdir()) if releases.is_dir() else ():
        if tree.name not in owned:
            raise ToolError(
                f"{tree} has no installed release package: no package owns its files. "
                "Ask the supplier before deleting anything"
            )


def retire(product, account):
    """Step 9: remove the releases the runtime account no longer needs."""
    packages = installed(product)
    check_trees(product, packages)
    newest = newest_releases(packages)
    older = sorted(
        (p for p in packages if p.component and p != newest[p.component]),
        key=lambda p: (p.component, package_key(p)),
    )
    if not older:
        return
    release = Path(
        RELEASE_PATH.format(product=product, name=newest[older[0].component].name)
    )
    try:
        versions, pending = runtime_report(product, account, release)
    except ToolError as error:
        log.warning(
            f"WARNING: older releases kept ({', '.join(p.name for p in older)}): "
            f"{error}; a later sudo {product}-admin removes them once "
            f"{account.pw_name} has run {product}"
        )
        return
    for package in older:
        reason = keep_reason(package, versions, pending)
        if reason:
            log.info(f"[OK] {package.name} kept: {reason}")
        else:
            remove(product, package, f"sudo {product}-admin")
            log.info(
                f"[OK] removed {package.name}, which {account.pw_name} no longer uses"
            )


# Requested removal -------------------------------------------------------


# removal_check.py's answers: what each means, and what must happen before the
# packages can be removed.
ANSWERS = {
    "uninstalled": ("its uninstall is complete", ""),
    "never": (
        "there is no record that it was installed or uninstalled",
        (
            "The runtime user first installs it ({again}), then runs {product} "
            "--uninstall {component}"
        ),
    ),
    "installed": (
        "it is installed",
        "The runtime user first runs {product} --uninstall {component}",
    ),
    "unfinished": (
        "an operation of the runtime user is unfinished",
        (
            "The runtime user first repeats the command that was interrupted, with "
            "the same --environment or --delete-data"
        ),
    ),
    "leftover": (
        "it is not installed, but a part of it still exists",
        "Ask for help",
    ),
}


def runtime_state(account, component):
    """What removal_check.py answers as the account: a key of ANSWERS, or None.

    It runs in the account's own systemd user manager, as the product's
    services do: that gives Podman the product's storage, and the user
    namespace it needs even when none of the account's containers run.
    as_account's --no-new-privs could deny it that. The manager stops the
    check itself at its own, earlier limit, also when this command is gone;
    until then a check that only reads can still run. The answer is the account's
    word: it can stop the removal, never choose what is removed, and nothing
    else the account wrote is shown.
    """
    command = as_account(account) + [
        "env",
        "-i",
        "PATH=/usr/bin:/bin",
        "LANG=C.UTF-8",
        f"XDG_RUNTIME_DIR=/run/user/{account.pw_uid}",
        "systemd-run",
        "--user",
        "--quiet",
        "--pipe",
        "--wait",
        "--collect",
        f"--property=RuntimeMaxSec={CHECK_WAIT}",
        "--property=TimeoutStopSec=10",
        *CHECK,
        str(host.TOOLS / "removal_check.py"),
        component,
    ]
    result = run_bounded(command, CHECK_WAIT + 30)
    answer = result.stdout[:-1]
    if result.returncode == 0 and result.stdout == answer + "\n" and answer in ANSWERS:
        return answer
    return None


def not_checked(product, account, component, packages):
    """packages: what is true of the component's packages now."""
    return ToolError(
        f"The state of {component} could not be checked as {account.pw_name}; "
        f"{packages}. Check that the account's user manager runs "
        f"(systemctl status user@{account.pw_uid}), then run sudo {product}-admin "
        f"--remove {component} again; if it stays, ask for help"
    )


def check_uninstalled(product, account, component):
    """Refuse to erase a package unless the account's checks all passed."""
    answer = runtime_state(account, component)
    if answer is None:
        raise not_checked(
            product, account, component, "the remaining packages are kept"
        )
    if answer != "uninstalled":
        meaning, action = ANSWERS[answer]
        raise ToolError(
            f"The remaining {component} packages are kept: {meaning}. "
            + action.format(
                product=product,
                component=component,
                again=host.install_again(product, component),
            )
        )


def check_removed(product, account, component, erased):
    """No package is left: the runtime user has not installed it meanwhile.

    There is no lock against the runtime account's own commands. A component
    without its release package cannot even be uninstalled, so the package
    must come back first. erased: this command removed the last package, so
    the uninstall record it was allowed by must still be there.
    """
    answer = runtime_state(account, component)
    if answer is None:
        raise not_checked(product, account, component, "no package of it is installed")
    if answer != "uninstalled" and (erased or answer != "never"):
        raise ToolError(
            f"No {product} release package of {component} is installed, but "
            f"{ANSWERS[answer][0]}. If the runtime user works on {component}, install "
            f"its package again first: sudo {product}-admin <delivery directory>. The "
            "runtime user then repeats the last command"
        )


def required(product, package):
    """The components a release requires, from its bundle.yaml, read as root.

    check_trees has checked the directories above it.
    """
    tree = host.release_path(product, package)
    path = tree / "bundle.yaml"
    try:
        check_root_owned(tree, stat.S_ISDIR)
        check_root_owned(path, stat.S_ISREG)
        data = yaml.safe_load(path.read_text(encoding="utf-8"))
        if data["build"] is True:
            raise TypeError("build")  # equal to 1 in Python
        if (data["product"], data["name"], data["version"], data["build"]) != (
            product,
            package.component,
            package.version,
            package.build,
        ):
            raise ValueError("another release")
        requires = data["requires"]
        if not isinstance(requires, dict):
            raise TypeError("requires")
    except (ToolError, OSError, ValueError, KeyError, TypeError, yaml.YAMLError):
        raise ToolError(
            f"{path} is missing, unsafe or invalid. Nothing was removed. Repeat sudo "
            f"{product}-admin with the delivery that holds {package.name}, or ask for "
            "help"
        ) from None
    return requires


def check_not_required(product, component, packages):
    """No remaining release package may need component.

    The runtime command orders all installed releases, also of uninstalled
    components, and stops when a dependency's package is missing.
    """
    needing = []
    for name, package in sorted(newest_releases(packages).items()):
        if name != component and component in required(product, package):
            needing.append(name)
    if needing:
        raise ToolError(
            f"{component} is required by {', '.join(needing)}, whose packages are still "
            "installed. Nothing was removed. Uninstall and remove those components "
            f"first, then run sudo {product}-admin --remove {component} again"
        )


def remove_component(product, component):
    """--remove: erase every release package of an uninstalled component.

    Everything is checked before the first erase; the account's state is
    checked again right before each one, since there is no lock against the
    runtime account's own commands. Oldest first, so an interruption leaves
    the newest release, which can uninstall the component. A repeat reads
    the RPM database again and continues.
    """
    again = f"sudo {product}-admin --remove {component}"
    if not host.ID.fullmatch(component):
        raise ToolError(f"--remove {component!r} is not a component name")
    packages = installed(product)
    check_trees(product, packages)
    targets = sorted((p for p in packages if p.component == component), key=package_key)
    account = prepared_account(product)
    if account is None or account.pw_uid == 0:
        raise ToolError(
            f"This host is not prepared for {product}; run sudo {product}-admin "
            "<delivery directory> first. Nothing was removed"
        )
    if not targets:
        check_removed(product, account, component, erased=False)
        others = sorted(newest_releases(packages))
        log.info(
            f"[OK] no {product} release package of {component} is installed; nothing "
            f"was removed. Installed: {', '.join(others) or 'none'}"
        )
        return
    check_not_required(product, component, packages)
    for package in targets:
        tree = host.release_path(product, package)
        if tree.exists() or tree.is_symlink():  # gone after an interrupted erase
            check_root_owned(tree, stat.S_ISDIR)
    names = [package.name for package in targets]
    # All at once: a package outside the product that needs one of them would
    # be removed with it by dnf.
    test = run(["rpm", "-e", "--test"] + names, check=False)
    if test.returncode != 0:
        raise ToolError(
            f"Nothing was removed: rpm refuses to erase {', '.join(names)} "
            f"({last_line(test)})"
        )
    log.info(f"[OK] to remove, all of {component} and nothing else: {', '.join(names)}")
    for package in targets:
        check_uninstalled(product, account, component)
        remove(product, package, again)
        log.info(f"[OK] removed {package.name}")
    check_removed(product, account, component, erased=True)
    log.info(
        f"[OK] {component} has no release package left; the tools, the prepared host "
        f"and data kept by {account.pw_name} are unchanged. To install it again: sudo "
        f"{product}-admin <delivery directory>, then as {account.pw_name} "
        + host.install_again(product, component)
    )


def open_delivery(directory):
    """The delivery directory, opened once; every later read goes through it."""
    try:
        return os.open(str(directory), DELIVERY_FLAGS)
    except (FileNotFoundError, NotADirectoryError):
        raise ToolError(
            f"{directory} is not a directory; mount the medium or give the delivery "
            "directory"
        ) from None


def scan(product, top, directory):
    """(RPM file names starting with <product>-, components with credentials/).

    A link at the top of the delivery is refused: a linked component folder
    would otherwise be passed over without its credentials.
    """
    rpms, folders = [], []
    for entry in sorted(os.listdir(top)):
        info = os.stat(entry, dir_fd=top, follow_symlinks=False)
        if stat.S_ISLNK(info.st_mode):
            raise ToolError(
                f"{directory / entry} is a link; deliver the files and folders "
                "themselves"
            )
        if stat.S_ISDIR(info.st_mode):
            inner = os.open(entry, DIRECTORY_FLAGS, dir_fd=top)
            try:
                if "credentials" in os.listdir(inner):
                    folders.append(entry)
            finally:
                os.close(inner)
        elif entry.startswith(product + "-") and entry.endswith(".rpm"):
            rpms.append(entry)
    return rpms, folders


def install(product, args):
    directory = Path(args.directory)
    top = open_delivery(directory)
    try:
        private = Path(tempfile.mkdtemp(prefix=product + "-admin-"))  # 0700, root
        try:
            install_delivery(product, args, directory, top, private)
        finally:
            shutil.rmtree(str(private), ignore_errors=True)
    finally:
        os.close(top)


def install_delivery(product, args, directory, top, private):
    """Carry out the delivery open as top; private holds the RPM copies."""
    rpms, credentials = scan(product, top, directory)
    packages = delivered(product, top, directory, private, rpms)
    if not packages and not credentials:
        raise ToolError(
            f"{directory} holds no {product} RPM file and no "
            '<component>/credentials/ directory; see "Before you begin" in the '
            "manual for the layout of a delivery"
        )
    if not packages:
        if args.user is not None or args.port is not None:
            raise ToolError(
                f"{directory} holds only credentials, which go to the account "
                f"already prepared; run it without --user and --port"
            )
        hand_over_credentials(product, top, directory, credentials)
        return
    account_name, port = answers(product, args)
    warnings = preflight(product, account_name, port, packages)
    account = pwd.getpwnam(account_name)
    install_packages(product, args, account_name, port, packages, private)
    prepare_host(product, account, port)
    check_trust(product, account, installed(product))
    if credentials:
        hand_over_credentials(product, top, directory, credentials)
    retire(product, account)
    log.info(
        f"[OK] next: log in as {account_name} (at the console, or ssh "
        f"{account_name}@<server>) and run {product}"
    )
    # Again, because many lines have passed since the preflight.
    show_warnings(warnings)


# Credentials -------------------------------------------------------------


def read_file(parent, name, path):
    try:
        descriptor = os.open(name, FILE_FLAGS, dir_fd=parent)
    except OSError as error:
        raise ToolError(f"Cannot read {path} ({error.strerror})") from None
    with os.fdopen(descriptor, "rb") as stream:
        info = os.fstat(stream.fileno())
        if not stat.S_ISREG(info.st_mode):
            raise ToolError(f"{path} is not a regular file; deliver regular files only")
        if info.st_size > CREDENTIAL_LIMIT:
            raise ToolError(
                f"{path} is larger than {CREDENTIAL_LIMIT} bytes; is it a credential?"
            )
        return stream.read()


def read_tree(parent, name, path, relative, files):
    """Add every regular file below parent/name to files; refuse links and specials.

    WRITE_INCOMING copies through <name>.partial, so a delivered name with that
    ending would look like an interrupted copy to the runtime command.
    """
    descriptor = os.open(name, DIRECTORY_FLAGS, dir_fd=parent)
    try:
        for entry in sorted(os.listdir(descriptor)):
            if entry.endswith(".partial"):
                raise ToolError(
                    f"{path}/{entry}: names ending in .partial are reserved for "
                    "unfinished copies; nothing was copied. Remove or rename it in "
                    "the delivery"
                )
            info = os.stat(entry, dir_fd=descriptor, follow_symlinks=False)
            if stat.S_ISDIR(info.st_mode):
                read_tree(
                    descriptor, entry, f"{path}/{entry}", f"{relative}/{entry}", files
                )
            elif stat.S_ISREG(info.st_mode):
                files[f"{relative}/{entry}"] = read_file(
                    descriptor, entry, f"{path}/{entry}"
                )
            else:
                raise ToolError(
                    f"{path}/{entry} is a link or special file; deliver regular files only"
                )
    finally:
        os.close(descriptor)


def read_credentials(product, top, directory, names, components):
    """{<component>/credentials/...: bytes} from each names/credentials/ under top."""
    files = {}
    for entry in names:
        if entry not in components:
            raise ToolError(
                f"{directory / entry}/credentials: no {product} release of "
                f"{entry} is installed; check the directory name"
            )
        inner = os.open(entry, DIRECTORY_FLAGS, dir_fd=top)
        try:
            read_tree(
                inner,
                "credentials",
                f"{directory / entry}/credentials",
                f"{entry}/credentials",
                files,
            )
        finally:
            os.close(inner)
    return files


# Runs as the runtime account through python3 -c, so no Python file is opened:
# fapolicyd denies an account untrusted Python files. stdin: {path: base64}.
# Stops before writing anything when a delivered file differs from one already
# in incoming/; writes each new file through a .partial name, so an interrupted
# copy is replaced by the next run.
WRITE_INCOMING = r"""
import base64, json, os, stat, sys

DIRECTORY = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC
files = {k: base64.b64decode(v) for k, v in json.load(sys.stdin).items()}


def directory(path, create):
    fd = os.open(sys.argv[1], DIRECTORY)
    for part in path.split("/"):
        try:
            if create:
                try:
                    os.mkdir(part, 0o700, dir_fd=fd)
                except FileExistsError:
                    pass
            child = os.open(part, DIRECTORY, dir_fd=fd)
        finally:
            os.close(fd)
        fd = child
        if os.fstat(fd).st_uid != os.geteuid():
            os.close(fd)
            raise SystemExit("ERROR: incoming/" + path + " belongs to another account; inspect it")
    return fd


def existing(path):
    parent, name = path.rsplit("/", 1)
    try:
        fd = directory(parent, create=False)
    except FileNotFoundError:
        return None
    try:
        try:
            handle = os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=fd)
        except FileNotFoundError:
            return None
        with os.fdopen(handle, "rb") as stream:
            if not stat.S_ISREG(os.fstat(stream.fileno()).st_mode):
                raise SystemExit("ERROR: incoming/" + path + " is not a regular file; inspect it")
            return stream.read()
    finally:
        os.close(fd)


current = {}
try:
    for path in sorted(files):
        current[path] = existing(path)
    different = [p for p, data in current.items() if data is not None and data != files[p]]
    if different:
        raise SystemExit(
            "ERROR: incoming/" + ", incoming/".join(different) + " already exist with "
            "other content; nothing was copied. Remove them as the runtime account if "
            "the delivered files are right, then run again"
        )
    for path, data in sorted(files.items()):
        if current[path] is not None:
            print("[OK] incoming/" + path + " is already there")
            continue
        parent, name = path.rsplit("/", 1)
        fd = directory(parent, create=True)
        try:
            try:
                os.unlink(name + ".partial", dir_fd=fd)
            except FileNotFoundError:
                pass
            handle = os.open(
                name + ".partial",
                os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW,
                0o600,
                dir_fd=fd,
            )
            with os.fdopen(handle, "wb") as stream:
                stream.write(data)
                stream.flush()
                os.fsync(stream.fileno())
            os.rename(name + ".partial", name, src_dir_fd=fd, dst_dir_fd=fd)
        finally:
            os.close(fd)
        print("[OK] incoming/" + path)
except OSError as error:
    raise SystemExit(
        "ERROR: incoming/" + path + " could not be copied (" + str(error.strerror) + "). "
        "Files copied before it are kept. Fix the cause, then run the same command again"
    )
"""


def hand_over_credentials(product, top, directory, names):
    """Copy names/credentials/ under top into incoming/ as the runtime account."""
    incoming = host.LIB / product / "incoming"
    account = prepared_account(product)
    if account is None or account.pw_uid == 0 or not incoming.is_dir():
        raise ToolError(
            f"{incoming} is not prepared; first run sudo {product}-admin <delivery directory>"
        )
    components = {package.component for package in installed(product)}
    files = read_credentials(product, top, directory, names, components - {""})
    if not files:
        raise ToolError(
            f"The <component>/credentials/ directories in {directory} hold no "
            'files; see "Before you begin" in the manual for the layout'
        )
    payload = json.dumps(
        {path: base64.b64encode(data).decode("ascii") for path, data in files.items()}
    )
    command = as_account(account) + [
        "python3", "-I", "-B", "-c", WRITE_INCOMING, str(incoming),
    ]  # fmt: skip
    result = run(command, check=False, stdin=payload)
    for line in result.stdout.splitlines():
        log.info(line)
    if result.returncode != 0:
        raise ToolError(
            result.stderr.strip().replace("ERROR: ", "", 1)
            or f"Copying into {incoming} failed (exit {result.returncode})"
        )
    log.info(f"[OK] credentials are in {incoming} for {account.pw_name}")


# Command line ------------------------------------------------------------


def parser(product):
    command = f"sudo {product}-admin"
    result = arguments.Parser(
        prog=command,
        usage=f"{command} <directory> [--user <account>] [--port <port>] [--verbose]\n"
        f"       {command} --remove <component> [--verbose]",
        description=(
            f"Install the {product} RPMs in a delivery directory, prepare this "
            "host and copy delivered credentials for the runtime account. "
            "With --remove, erase every release package of one component the "
            "runtime user has uninstalled. Repeat the same command after a stop."
        ),
        allow_abbrev=False,
    )
    result.add_argument(
        "directory",
        nargs="?",
        metavar="<directory>",
        help="a mounted medium or a copied delivery",
    )
    result.add_argument(
        "--remove",
        metavar="<component>",
        help="erase all release packages of this uninstalled component",
    )
    result.add_argument(
        "--user",
        metavar="<account>",
        help="the runtime account, asked if missing the first time",
    )
    result.add_argument(
        "--port",
        type=port_number,
        metavar="<port>",
        help=f"the HTTPS port, asked (default {DEFAULT_PORT}) if missing the first time",
    )
    result.add_argument(
        "--verbose", action=arguments.Once, default=False, help="also show each command"
    )
    return result


def parse(product, command_line):
    command = parser(product)
    args = arguments.parse(command, command_line, flags=("--remove",))
    if args.remove is None:
        if args.directory is None:
            command.error("the following arguments are required: <directory>")
    elif any(value is not None for value in (args.directory, args.user, args.port)):
        command.error("--remove takes one component and no delivery options")
    return args


def main(command_line=None):
    product = product_name()
    try:
        args = parse(product, sys.argv[1:] if command_line is None else command_line)
    except arguments.UsageError as error:
        return error.code
    output.configure(verbose=args.verbose, product=product)
    if os.geteuid() != 0:
        log.error(f"ERROR: Run it as administrator: sudo {product}-admin")
        return 1
    action = f"{product}-admin " + (
        args.directory if args.remove is None else f"--remove {args.remove}"
    )
    output.audit(action + ": started")
    try:
        if args.remove is None:
            install(product, args)
        else:
            remove_component(product, args.remove)
    except (ToolError, OSError, yaml.YAMLError) as error:
        log.error(f"ERROR: {error}")
        output.audit(action + ": failed")
        return 1
    except KeyboardInterrupt:
        # Ctrl+C: finished work is kept, so the same command continues.
        log.error("ERROR: Interrupted; run the same command again to continue")
        output.audit(action + ": interrupted")
        return 130
    output.audit(action + ": completed")
    log.info(f"PASS: {product}-admin completed")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
