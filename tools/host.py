"""What <product>-admin and <product> both read from the host.

The installed releases come from the RPM database; the runtime account is the
owner of /var/lib/<product>/state (prepare-host.sh creates it); the HTTPS port
is /etc/<product>/host.conf (written by <product>-admin). Nothing here is
stored twice.
"""

import errno
import os
import pwd
import re
import shutil
import stat
import subprocess
import sys
from collections import namedtuple
from pathlib import Path

import yaml

from deployment import output

log = output.log

TOOLS = Path(__file__).resolve().parent
# Host paths; tests point them at temporary directories.
LIB = Path("/var/lib")
ETC = Path("/etc")
VAR_TMP = Path("/var/tmp")  # where Podman copies an image before storing it
# A release holds its images compressed. Podman stores them unpacked, which takes up to
# about this many times the space; the disk warnings are estimates.
UNPACKED = 3
ROOT_UID = 0  # the owner of /etc/<product> and /run/<product>
# Where a release RPM installs its tree (rpms.py); release RPMs are recognised by it.
RELEASE_PATH = "/var/lib/{product}/releases/{name}"

ID = re.compile(r"[a-z0-9]([a-z0-9-]*[a-z0-9])?")
# A component version, as deployment.common.VERSION: 1.2.1 or a
# prerelease such as 1.2.1-rc.2; the tools RPM does not ship common.py.
# Each number without leading zeros, so one version has one spelling.
NUMBER = "(0|[1-9][0-9]*)"
VERSION = re.compile(rf"{NUMBER}\.{NUMBER}\.{NUMBER}(?:-([a-z]+)\.{NUMBER})?")
# A build number, as deployment.catalog.BUILD: the release RPM's Release.
BUILD = re.compile(r"[1-9][0-9]*")
# The end of a release's name: the first digits of its content ID
# (deployment.catalog.release_name).
CONTENT = re.compile(r"[0-9a-f]{12}")
# An environment file's name, state/<name>.yaml: deployment.common.PRODUCT's rule.
ENVIRONMENT = re.compile(r"[a-z]([a-z0-9-]{0,30}[a-z0-9])?")

# One RPM file or installed package of this product. component is "" for the
# tools package; version is the component version (1.2.1-rc.2, written
# 1.2.1~rc.2 in the RPM's Version) and build the RPM's Release as a number.
# Releases with one version and build but other content have different names.
# file is a private copy of a delivered RPM, or None.
Package = namedtuple("Package", "name version build component file")
QUERY = "%{NAME} %{VERSION} %{RELEASE} %{FILENAMES}\n"


class ToolError(Exception):
    """Error shown as a single ERROR line without a traceback."""


def run(command, check=True, capture=True, stdin=None, env=None):
    """Run a host command in the C locale, with env added; return the CompletedProcess."""
    log.debug("+ " + " ".join(command))
    pipe = subprocess.PIPE if capture else None
    result = subprocess.run(
        command,
        input=stdin,
        stdout=pipe,
        stderr=pipe,
        universal_newlines=True,  # noqa: UP021 - text= needs Python 3.7
        env=dict(os.environ, LC_ALL="C", **(env or {})),
        check=False,
    )
    if check and result.returncode != 0:
        detail = (result.stderr or "").strip().splitlines()
        raise ToolError(
            f"{command[0]} {command[1]} failed (exit {result.returncode})"
            + (": " + detail[-1] if detail else "")
        )
    return result


# What a login can export to point Podman at another service or storage. Other
# variables stay: an environment file may use any exported name.
PODMAN_VARIABLES = (
    "CONTAINER_CONNECTION",
    "CONTAINER_HOST",
    "CONTAINERS_CONF",
    "CONTAINERS_CONF_OVERRIDE",
    "CONTAINERS_STORAGE_CONF",
    "PODMAN_CONNECTIONS_CONF",
    "STORAGE_DRIVER",
    "STORAGE_OPTS",
)


def local_podman():
    """Drop PODMAN_VARIABLES for this command and every deploy.sh it starts.

    Both must ask, and delete from, the product's own storage only.
    """
    for name in PODMAN_VARIABLES:
        os.environ.pop(name, None)


def check_names(names, others):
    """Refuse an ID that is another ID plus "-", also one uninstalled long ago.

    Every volume name starts with its component's ID, so orders-data-db could
    belong to orders and to orders-data. deploy.sh refuses such a pair while
    both are installed; an uninstalled component's volumes can still be here
    after its packages are gone.
    """
    for name in names:
        for other in others:
            if name.startswith(other + "-") or other.startswith(name + "-"):
                raise ToolError(
                    f"The data of {name} and {other} cannot be told apart, because one "
                    f"name is the beginning of the other. Nothing was changed; ask the "
                    f"supplier for {name} under another name"
                )


def install_again(product, component):
    """How the runtime user installs an uninstalled component, for messages."""
    return (
        f"{product} {component}, or with an environment file first put its entries "
        f"back there, then {product} --environment <environment> {component}"
    )


def product_name():
    """The product the tools RPM was built for (bundle.yaml beside this file)."""
    return yaml.safe_load((TOOLS / "bundle.yaml").read_text())["product"]


def version_key(version):
    """Sort key of a version, as deployment.catalog.version_number: rc.2 < rc.10 < final."""
    match = VERSION.fullmatch(version)
    if match is None:  # package() accepts only versions that match
        raise ToolError(f"Invalid version {version!r}")
    major, minor, patch, label, number = match.groups()
    numbers = (int(major), int(minor), int(patch))
    return numbers + ((1, "", 0) if label is None else (0, label, int(number)))


def package_key(package):
    """Version first, then build number."""
    return version_key(package.version), package.build


def delivery(package):
    """How a delivery is named to the operator: 1.2.1-rc.2 build 42; the tools by version."""
    if not package.component:
        return package.version
    return f"{package.version} build {package.build}"


def ask(question, default, option):
    """Ask on the terminal; without one, name the option that gives the value."""
    if not sys.stdin.isatty():
        raise ToolError(f"Give {option}; there is no terminal to ask")
    prompt = f"{question} [{default}]: " if default else f"{question}: "
    answer = input(prompt).strip() or default
    if not answer:
        raise ToolError(f"No answer; run again and answer, or give {option}")
    return answer


def host_conf(product):
    return ETC / product / "host.conf"


def configured_port(product):
    """The HTTPS port from host.conf, or None before the first preparation.

    The port must come from the file the administrator command wrote, so
    it is read only from a root-owned /etc/<product> that no other account
    can write in, and never through a link: a link (also a dangling one)
    or any other non-regular file at host.conf is refused, and so is a file
    that another account owns or can write. The port must be 1024-65535,
    as when it is first asked. Nothing is created or repaired here.
    """
    path = host_conf(product)
    remedy = (
        "the administrator must inspect and correct it, then run "
        f"sudo {product}-admin <delivery directory>"
    )
    try:
        directory = path.parent.lstat()
    except FileNotFoundError:
        return None
    if (
        not stat.S_ISDIR(directory.st_mode)
        or directory.st_uid != ROOT_UID
        or directory.st_mode & 0o022
    ):
        raise ToolError(
            f"{path.parent} must be a directory owned by root that only root "
            f"can write in; {remedy}"
        )
    untrusted = (
        f"{path} must be a regular file owned by root that only root can "
        f"write; {remedy}"
    )
    flags = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC
    try:
        descriptor = os.open(str(path), flags)
    except FileNotFoundError:
        return None
    except OSError as error:
        if error.errno == errno.ELOOP:  # a link, not followed
            raise ToolError(untrusted) from None
        raise
    try:
        info = os.fstat(descriptor)
        if (
            not stat.S_ISREG(info.st_mode)
            or info.st_uid != ROOT_UID
            or info.st_mode & 0o022
        ):
            raise ToolError(untrusted)
        with os.fdopen(descriptor, encoding="utf-8", closefd=False) as stream:
            text = stream.read()
    except UnicodeDecodeError:
        raise ToolError(f"{path} is not valid UTF-8; {remedy}") from None
    finally:
        os.close(descriptor)
    match = re.search(r"^HTTPS_PORT=([0-9]+)$", text, re.MULTILINE)
    if not match:
        raise ToolError(f"{path} has no HTTPS_PORT line; {remedy}")
    try:
        return port_number(match.group(1))
    except ValueError:
        raise ToolError(
            f"{path} must have an HTTPS_PORT from 1024 to 65535; {remedy}"
        ) from None


def port_number(value):
    """argparse type: an unprivileged TCP port."""
    if not value.isdigit() or not 1024 <= int(value) <= 65535:
        raise ValueError(value)
    return int(value)


def prepared_account(product):
    """The runtime account of a prepared host: the owner of state/, else None."""
    state = LIB / product / "state"
    if not state.is_dir() or state.is_symlink():
        return None
    return pwd.getpwuid(state.lstat().st_uid)


def package(product, line, file=None):
    """A Package from one QUERY line, or None when it is not this product's.

    The tools package is <product>-tools. A release is
    <product>-<component>-<version>-<build>-<content> (rpms.py) with Version the
    component version ("~" for its prerelease "-"), Release the build and
    its tree at RELEASE_PATH; anything else is not this product's release.
    """
    name, rpm_version, release, first_file = (line.split(" ", 3) + ["", "", ""])[:4]
    version = rpm_version.replace("~", "-")
    if not VERSION.fullmatch(version) or not BUILD.fullmatch(release):
        return None
    if name == product + "-tools":
        return Package(name, version, int(release), "", file)
    prefix, suffix = product + "-", f"-{version}-{release}"
    release_name, _, content = name.rpartition("-")
    if not (
        CONTENT.fullmatch(content)
        and release_name.startswith(prefix)
        and release_name.endswith(suffix)
    ):
        return None
    component = release_name[len(prefix) : -len(suffix)]
    if ID.fullmatch(component) and first_file == RELEASE_PATH.format(
        product=product, name=name
    ):
        return Package(name, version, int(release), component, file)
    return None


def installed(product):
    """This product's installed packages, from the RPM database."""
    lines = run(["rpm", "-qa", "--queryformat", QUERY]).stdout.splitlines()
    return [p for p in (package(product, line) for line in lines) if p is not None]


def newest_releases(packages):
    """{component: package} with the newest installed release of each component."""
    newest = {}
    for package in packages:
        current = newest.get(package.component)
        if package.component and (
            current is None or package_key(package) > package_key(current)
        ):
            newest[package.component] = package
    return newest


def release_path(product, package):
    return LIB / product / "releases" / package.name


def small_disks(places):
    """Describe each file system with less free space than the places on it need.

    places: (path, bytes needed) pairs; what one file system holds is added up.
    """
    file_systems = {}  # device: [a directory on it, bytes needed]
    for path, size in places:
        while not path.exists():  # a new server: the nearest directory there is
            path = path.parent
        file_systems.setdefault(path.stat().st_dev, [path, 0])[1] += size
    for path, needed in file_systems.values():
        free = shutil.disk_usage(str(path)).free
        if free < needed:
            yield (
                f"the disk with {path} has {free / 2**30:.1f} GiB free, and about "
                f"{needed / 2**30:.1f} GiB may be needed there"
            )
