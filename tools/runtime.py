"""<product>: install this product's components as the runtime account.

The <product>-tools RPM installs this file as
/usr/libexec/<product>-tools/runtime.py; the command is /usr/bin/<product>.
The runtime account runs it in its own login (console or SSH), never root:

    <product> [--environment <environment>] [<component>]
              [--public-origin <url>] [--ip-address <address>]
    <product> --uninstall <component> [--delete-data]

It uses the releases <product>-admin installed, the newest of each component,
in dependency order, each through its own deploy.sh (no code is shared
across releases):

1. deploy.sh status --json: what is installed and what is pending; every
   refusal comes before anything is installed, also the port from
   /etc/<product>/host.conf (read once here, refused when it is a link or
   not root's). Only an earlier --delete-data that never began is forgotten
   first.
2. deploy.sh init-layout: the account's bootstrap file.
   Before it a warning says when the disks may be too small for the images of
   the components that are not complete.
3. A pending install is finished first and the status read again; then each
   component not installed in its release's version and build, in order; a completed
   one is skipped (with --environment, only when it already has the
   environment's effect, below). With <component>,
   only that one, also when it is complete, so a changed config.yaml takes
   effect. An uninstalled one comes back in an older delivery only when none
   of its data is left (check_not_older); with --environment, Identity gets
   the environment's settings before it.
4. A component without config.yaml gets one from deploy.sh init-config. For
   the gateway the answers (public origin and IP address, asked the first
   time; the port from /etc/<product>/host.conf) are written with it in one
   step, so an interruption before that write asks again.
5. Delivered credentials move from /var/lib/<product>/incoming/<component>/
   to state/<component>/ (the same layout): an identical file is kept, a
   different one stops before anything is copied, and the incoming copy is
   removed once the state copy is verified.
6. deploy.sh install. A failure stops; the next run resumes it first.
7. deploy.sh status.
8. A repeated delivery brings a component's credentials once more. For a
   completed component not installed now, copies that all match state/ are
   removed from incoming/. A warning names each component not installed now
   with any other file there (<product> <component> takes them), or whose
   files could not be checked.

With --environment <environment> the operator's file
/var/lib/<product>/state/<environment>.yaml decides the components: only
those listed are deployed, each with the file's overrides (init-config and
install get --environment). Before anything changes: every listed component
and every dependency of one must have an installed release package in a
compatible version, a dependency must be listed too, a listed component may
not have been uninstalled on purpose (unless named), and every listed
release checks the file (deploy.sh check-environment, also the dependencies
the environment gives it, such as Identity for an API). These checks come
before init-layout. A completed component is installed again when the
environment's effect differs from what its last install applied
(check-environment --json, at its turn: Identity's install before it can
change its API role). Components not listed are left as they are. The
selection is not remembered: the file is read again by every run and by
every deploy.sh it calls; each install records what it applied to its
own component and the environment's name (state/environment/<id>.json).
Without --environment, a component whose last install got overrides or an
API secret line from an environment stops the command before any install,
naming the environment (deploy.sh install refuses it too).

With --uninstall <component> nothing is installed: that component's newest
release removes it from the runtime with its own deploy.sh uninstall, which
keeps config, credentials and volumes unless --delete-data is given. This
command adds what an older release does not do itself (uninstall, below). The
release package stays installed.
"""

import contextlib
import errno
import fcntl
import json
import os
import re
import socket
import stat
import sys
import tempfile
from pathlib import Path

import host
import yaml
from host import ToolError, ask, run

from deployment import arguments, output

log = output.log
DIRECTORY = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC


def check_account(product):
    """The runtime account of the prepared host, in its own login."""
    if os.geteuid() == 0:
        raise ToolError(f"Run {product} as the runtime account, not as root")
    account = host.prepared_account(product)
    if account is None:
        raise ToolError(
            f"This host is not prepared for {product}; the administrator runs "
            f"sudo {product}-admin <delivery directory> first"
        )
    if account.pw_uid != os.geteuid():
        raise ToolError(
            f"{product} runs as {account.pw_name} on this host; log in as {account.pw_name}"
        )
    return account


def releases(product):
    """{component: (package, release directory, descriptor)} of the newest releases."""
    newest = host.newest_releases(host.installed(product))
    if not newest:
        raise ToolError(
            f"No {product} release is installed; the administrator runs "
            f"sudo {product}-admin <delivery directory>"
        )
    result = {}
    for component, package in newest.items():
        path = host.release_path(product, package)
        descriptor = yaml.safe_load((path / "bundle.yaml").read_text())
        result[component] = (package, path, descriptor)
    return result


def install_order(product, found):
    """Components in dependency order; a missing dependency stops.

    Identity (each descriptor names it) comes before every component it does
    not itself depend on: an environment may make any of them an API of
    Identity, whose installed mapping that component's install reads.
    """
    requires = {}
    for component, (_, _, descriptor) in found.items():
        requires[component] = set(descriptor["requires"])
        for dependency in sorted(requires[component] - set(found)):
            raise ToolError(
                f"{component} requires {dependency}, which is not installed; the "
                f"administrator delivers the {product}-{dependency} RPM"
            )
    identities = {descriptor.get("identity") for _, _, descriptor in found.values()}
    identity = next(iter(identities)) if len(identities) == 1 else None
    if identity in found:
        before, pending = set(), [identity]
        while pending:
            for dependency in requires[pending.pop()]:
                if dependency not in before:
                    before.add(dependency)
                    pending.append(dependency)
        for component, needed in requires.items():
            if component != identity and component not in before:
                needed.add(identity)
    order = []
    while len(order) < len(requires):
        ready = sorted(
            component
            for component, needed in requires.items()
            if component not in order and needed <= set(order)
        )
        if not ready:
            raise ToolError(
                "The installed releases require each other; ask the supplier"
            )
        order.append(ready[0])
    return order


def deploy(path, *command, capture=False):
    """Run one release's own deploy.sh; its messages go to the terminal."""
    return run(
        ["bash", str(path / "deploy.sh"), *command], check=False, capture=capture
    )


def deployed(path, *command):
    """deploy.sh that must succeed; its own ERROR line explains a failure."""
    if deploy(path, *command).returncode != 0:
        raise ToolError(
            f"deploy.sh {command[0]} stopped; fix what it names, then run the same "
            "command again"
        )


def status_report(path):
    """The release's status --json, with its list of components as {name: item}."""
    result = deploy(path, "status", "--json", capture=True)
    try:
        report = json.loads(result.stdout)
    except ValueError:
        detail = (result.stderr or "").strip().splitlines()
        raise ToolError(
            "deploy.sh status failed" + (": " + detail[-1] if detail else "")
        ) from None
    report["components"] = {item["name"]: item for item in report["components"]}
    return report


def uninstalled(state):
    """Components the runtime user removed on purpose.

    Read from state/uninstalled/ itself, the one record deploy.sh uninstall
    writes, not from a status report: the report comes from one release,
    which may be older than the record and not know it. Links and other
    files are refused, as deployment.catalog.uninstalled_components does.
    """
    directory = state / "uninstalled"
    if directory.is_symlink():
        raise ToolError(f"Refuse symlinked uninstall records: {directory}")
    if not directory.exists():
        return []
    names = []
    for record in sorted(directory.iterdir()):
        if record.name.startswith("."):
            continue  # An interrupted atomic write leaves only a temporary file.
        if (
            not host.ID.fullmatch(record.name)
            or record.is_symlink()
            or not record.is_file()
        ):
            raise ToolError(f"Invalid uninstall record {record}")
        names.append(record.name)
    return names


def uninstalled_delivery(state, name):
    """(version, build) that name's uninstall removed, or None.

    The two lines deploy.sh uninstall writes. Its other form, one empty line,
    names no delivery. Anything else is refused.
    """
    record = state / "uninstalled" / name
    text = read_bytes(str(record)).decode("utf-8", "replace")
    if text == "\n":
        return None
    version, _, build = text.rstrip("\n").partition("\n")
    if (
        text != f"{version}\n{build}\n"
        or not host.VERSION.fullmatch(version)
        or not host.BUILD.fullmatch(build)
    ):
        raise ToolError(f"Invalid uninstall record {record}; ask for help")
    return version, int(build)


def check_not_older(product, package):
    """An older delivery comes back only when none of the component's data is left.

    Its data can be kept while its release packages are gone; then neither the
    administrator command nor deploy.sh knows the earlier version, and an
    older release would start with a newer release's database. When the record
    names no delivery, data that was kept is of an unknown version.

    What is there now decides, not a record that it was deleted: an uninstall
    that keeps the data always leaves state/<component>, and an older
    release's uninstall can leave volumes. A failed query refuses too.

    Return whether this delivery takes the uninstalled one's place, which
    accept_older records once nothing else refuses.
    """
    removed = uninstalled_delivery(host.LIB / product / "state", package.component)
    if removed and host.package_key(package) >= (
        host.version_key(removed[0]),
        removed[1],
    ):
        return False
    kept = kept_data(product, package.component)
    if not kept:
        return True
    if removed is None:
        raise ToolError(
            f"The version of {package.component} uninstalled here is unknown and "
            f"its data was kept ({', '.join(kept)}); no component was "
            "installed. Ask for help"
        )
    needed = f"{removed[0]} build {removed[1]}"
    raise ToolError(
        f"{package.component} {host.delivery(package)} is older than {needed}, which "
        f"was uninstalled here, and its data is still here ({', '.join(kept)}); "
        f"no component was installed. The administrator delivers {package.component} "
        f"{needed} or newer"
    )


def accept_older(product, package):
    """The uninstall record names package from now on, before any of its data exists.

    An interrupted installation leaves new data of this version. The same
    command must then continue, and a still older delivery must be refused.
    The component stays uninstalled until its install completes.
    """
    record = host.LIB / product / "state/uninstalled" / package.component
    write_record(record, f"{package.version}\n{package.build}\n")
    log.info(
        f"[OK] {package.component} {host.delivery(package)} can be installed: the "
        "data of the uninstalled version is deleted"
    )


def exists(path):
    """Whether path is there, also as a broken link.

    A path that cannot be examined raises OSError: it is not known to be gone.
    """
    try:
        os.lstat(str(path))
    except FileNotFoundError:
        return False
    return True


# state/<this>: the component whose data --delete-data is deleting, from before
# the first change until the last volume is gone. deploy.sh forgets the choice
# when it is done, before this command deletes the volumes it left.
DELETION = "pending-deletion.txt"


def write_record(path, text):
    """Durable when this returns, and never written through a link."""
    descriptor, partial = tempfile.mkstemp(prefix=".record-", dir=str(path.parent))
    try:
        with os.fdopen(descriptor, "w", encoding="utf-8") as stream:
            stream.write(text)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(partial, str(path))
    finally:
        with contextlib.suppress(FileNotFoundError):
            os.unlink(partial)
    sync_directory(path.parent)


def forget_deletion(state):
    (state / DELETION).unlink()
    sync_directory(state)


def sync_directory(path):
    directory = os.open(str(path), os.O_RDONLY | os.O_DIRECTORY)
    try:
        os.fsync(directory)
    finally:
        os.close(directory)


def deletion_begun(state, component, report, removed):
    """Whether the state shows that deleting component's data has begun.

    Either deploy.sh's uninstall that deletes data is unfinished, or it is
    done: then the uninstall is recorded and the data directory is gone, which
    deploy.sh deletes before the record.
    """
    pending = report["pending"]
    if (
        pending
        and pending["operation"] == "uninstall"
        and pending["component"] == component
    ):
        return pending_deletes_data(state)
    if component in report["components"]:
        return False
    return component in removed and not exists(state / component)


def resolve_deletion(state, report, removed):
    """The component whose data deletion must be finished, or None.

    A record the state does not support is dropped: the deletion never began,
    or a release's own deploy.sh uninstalled or installed the component since.
    It must not turn data that was kept into data to delete.
    """
    path = state / DELETION
    if not exists(path):
        return None
    text = read_bytes(str(path)).decode("utf-8", "replace")
    component = text[:-1]
    if text != component + "\n" or not host.ID.fullmatch(component):
        raise ToolError(f"Invalid deletion record {path}; ask for help")
    if deletion_begun(state, component, report, removed):
        return component
    forget_deletion(state)
    log.warning(
        f"WARNING: an earlier --delete-data of {component} did not begin or was "
        "replaced by another command; its remaining data is kept"
    )
    return None


def pending_deletes_data(state):
    """The --delete-data choice of the unfinished uninstall; status omits it."""
    path = state / "pending-operation.json"
    try:
        choice = json.loads(read_bytes(str(path)).decode("utf-8"))["delete_data"]
    except (OSError, ValueError, KeyError, TypeError):
        choice = None
    if not isinstance(choice, bool):
        raise ToolError(f"{path} could not be read; nothing was changed. Ask for help")
    return choice


def deletion_message(product, component):
    return (
        f"Deleting the data of {component} is unfinished. Nothing was changed. Run "
        f"{product} --uninstall {component} --delete-data to finish it; this deletes "
        "all its data. If its data was moved or restored since, or a release's own "
        "deploy.sh was used, ask for help first"
    )


def environment_installs(state):
    """{component: environment} of every record; None when it changed nothing.

    Read from state/environment/<id>.json, which deploy.sh install writes
    with the environment's name and what it applied, as uninstalled() reads
    state/uninstalled/. The environment is named for a component whose last
    install got overrides or an API secret line from it. The same contract as
    deployment/deploy.py environment_records: only a missing directory
    means no records; one that is not a directory, a link, or cannot be
    read is refused; every name but a dot file is <component>.json, a
    regular file with exactly "environment" (text or null), "overrides" (a
    mapping) and "api_secret" (a mapping or null).
    """
    directory = state / "environment"
    try:
        info = os.lstat(str(directory))
        if not stat.S_ISDIR(info.st_mode):
            raise ValueError("directory required")
        entries = sorted(os.listdir(str(directory)))
    except FileNotFoundError:
        return {}
    except (OSError, ValueError):
        raise ToolError(
            f"Invalid environment records {directory}; no component was installed"
        ) from None
    result = {}
    for entry in entries:
        if entry.startswith("."):
            continue  # An interrupted atomic write leaves only a temporary file.
        record = directory / entry
        name = entry[: -len(".json")] if entry.endswith(".json") else ""
        try:
            if not host.ID.fullmatch(name):
                raise ValueError("name")
            if not stat.S_ISREG(os.lstat(str(record)).st_mode):
                raise ValueError("regular file required")
            data = json.loads(record.read_text(encoding="utf-8"))
            if (
                not isinstance(data, dict)
                or set(data) != {"environment", "overrides", "api_secret"}
                or not isinstance(data["environment"], (str, type(None)))
                or not isinstance(data["overrides"], dict)
                or not isinstance(data["api_secret"], (dict, type(None)))
            ):
                raise ValueError("fields")
        except (OSError, UnicodeError, ValueError):
            raise ToolError(
                f"Invalid environment record {record}; no component was installed"
            ) from None
        applied = data["overrides"] or data["api_secret"]
        result[name] = data["environment"] if applied else None
    return result


def complete(report, name, package):
    """Whether the status report has name's install completed in package's version and build."""
    item = report["components"].get(name)
    return bool(
        item
        and item["complete"]
        and (item["version"], item["build"]) == (package.version, package.build)
    )


def check_no_pending_uninstall(product, report):
    """An unfinished uninstall is finished with its own command, never reinstalled."""
    pending = report["pending"]
    if pending and pending["operation"] == "uninstall":
        raise ToolError(
            f"The uninstall of {pending['component']} is unfinished; run {product} "
            f"--uninstall {pending['component']} again (with --delete-data if you "
            'gave it), see "Remove a component" in the manual'
        )


def unfinished_install(product, pending):
    """The refusal of anything that must wait for an unfinished install."""
    return ToolError(
        f"The install of {pending['component']} is unfinished; finish it first "
        f"with {product} without a component name (with the same --environment if you "
        f"used one), or give it up with {product} --uninstall {pending['component']}. "
        "Nothing was changed"
    )


def selected(
    report, order, packages, component, product, removed, environment=None, say=True
):
    """The components to install, in order: the named one, or the incomplete ones.

    A pending install is incomplete in report, so it is included.
    removed (uninstalled()) stays out until <product> <component> installs
    it again. With an environment a completed component stays in the list:
    install decides at its turn whether it already has the environment's
    effect (applied). say=False only computes the list (the check before
    the first change); the run itself says what it leaves out.
    """
    if component:
        return [component]
    targets = []
    for name in order:
        if name in removed and name not in report["components"]:
            if say:
                log.info(
                    f"[OK] {name} was uninstalled; run {product} {name} to install "
                    "it again"
                )
        elif complete(report, name, packages[name]) and not environment:
            if say:
                log.info(f"[OK] {name} {host.delivery(packages[name])} is installed")
        else:
            targets.append(name)
    return targets


def with_identity(targets, report, found, component):
    """targets, with the installed Identity before a component that comes back.

    The environment file can make the component an API again. Its install registers
    it only when the installed Identity lists it, and Identity cannot be installed
    by name while the file lists an uninstalled component.
    """
    identity = found[component][2].get("identity")
    installed = report["components"]
    if identity in found and identity in installed and identity not in targets:
        return [identity, *targets]
    return targets


def warn_space(product, paths):
    """Warn when the disks may be too small for the images of these releases.

    An estimate, so it never stops, also when it cannot be made: images can share
    layers with each other and with loaded ones. images.tar holds the layers
    unpacked, so they take about its size in Podman's storage, and the largest one
    once more while Podman unpacks it.
    """
    stopped = (
        "If this command stops because a disk is full, the system administrator makes "
        "room; then run it again"
    )
    try:
        # Podman unpacks there. deploy.sh changes directory, so where a relative
        # TMPDIR leads is not known here.
        temporary = Path(os.environ.get("TMPDIR", ""))
        if not temporary.is_absolute():
            temporary = host.VAR_TMP
        sizes = [(path / "images/images.tar").stat().st_size for path in paths]
        if not sizes:
            return
        places = (
            (host.LIB / product / "storage", sum(sizes)),
            (temporary, max(sizes)),
        )
        for disk in host.small_disks(places):
            log.warning(f"WARNING: {disk}. {stopped}")
    except OSError as error:
        log.warning(
            f"WARNING: the free disk space could not be estimated ({error}). {stopped}"
        )


def applied(path, environment):
    """deploy.sh check-environment --json: the install already has the environment."""
    result = deploy(path, "check-environment", environment, "--json", capture=True)
    try:
        return json.loads(result.stdout)["applied"] is True and result.returncode == 0
    except (ValueError, KeyError, TypeError):
        detail = (result.stderr or "").strip().splitlines()
        raise ToolError(
            "deploy.sh check-environment failed" + (": " + detail[-1] if detail else "")
        ) from None


def suggested_address():
    """The local address of the default route, or None without a clear one."""
    try:
        result = run(["ip", "-4", "-o", "route", "get", "192.0.2.1"], check=False)
    except OSError:
        return None
    match = re.search(r"\bsrc (\S+)", result.stdout or "")
    return match.group(1) if result.returncode == 0 and match else None


def gateway_answers(product, args, port):
    """Settings for the gateway's new config: asked, or from the options.

    port is host.conf's, read before the first change.
    """
    origin = args.public_origin or ask(
        "Public address (https://<host name>:<port>)",
        f"https://{socket.getfqdn()}:{port}",
        "--public-origin",
    )
    address = args.ip_address or ask(
        "IP address the server listens on", suggested_address(), "--ip-address"
    )
    return [f"PUBLIC_ORIGIN={origin}", f"HTTPS_PORT={port}", f"IP_ADDRESS={address}"]


@contextlib.contextmanager
def open_directory(top, *parts, create=False):
    """Hold top/parts open, one level at a time; None when a level is absent.

    A link or another file type at any level below top is refused. Files are
    then reached through the held directory, so a path that changes meanwhile
    cannot lead anywhere else.
    """
    held = os.open(str(top), DIRECTORY)
    path = str(top)
    try:
        for part in parts:
            path = os.path.join(path, part)
            if create:
                with contextlib.suppress(FileExistsError):
                    os.mkdir(part, 0o700, dir_fd=held)
            try:
                child = os.open(part, DIRECTORY, dir_fd=held)
            except FileNotFoundError:
                if create:
                    raise
                yield None
                return
            except NotADirectoryError:
                raise ToolError(
                    f"{path} is a link or not a directory and was left as it is. Put "
                    "an ordinary directory back, then run the same command again"
                ) from None
            os.close(held)
            held = child
        yield held
    finally:
        os.close(held)


def read_bytes(path, directory=None):
    """Read without following a link or opening a device; directory holds path open."""
    name = path if directory is None else os.path.basename(path)
    descriptor = os.open(
        name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=directory
    )
    with os.fdopen(descriptor, "rb") as stream:
        if not stat.S_ISREG(os.fstat(stream.fileno()).st_mode):
            raise ToolError(f"{path} is not a regular file; inspect it")
        return stream.read()


def read_credential(path, directory):
    """The bytes of path in its open directory, or None when absent."""
    try:
        info = os.stat(path.name, dir_fd=directory, follow_symlinks=False)
    except FileNotFoundError:
        return None
    if not stat.S_ISREG(info.st_mode):
        raise ToolError(
            f"{path} is a link or special file and was left as it is. "
            "Replace it with the regular file, then run the same command again"
        )
    return read_bytes(str(path), directory)


def credential_files(directory, path):
    """{relative path: bytes} below the open directory; links are refused."""

    def refuse(error):
        raise error

    files = {}
    for relative, names, filenames, held in os.fwalk(
        ".", onerror=refuse, dir_fd=directory
    ):
        for name in names + filenames:
            inner = os.path.normpath(os.path.join(relative, name))
            shown = path / inner
            if name.endswith(".partial"):
                # <product>-admin renames a copy to its final name last, so an
                # interrupted one is a file and stands without that name.
                if name in filenames and name[: -len(".partial")] not in filenames:
                    raise ToolError(
                        f"{shown} is an unfinished copy; the administrator runs the "
                        "same admin command with the delivery again, which replaces "
                        "it. If it is still there afterwards, remove it"
                    )
                raise ToolError(
                    f"{shown} is not a credential: names ending in .partial are "
                    "reserved for unfinished copies. Remove it, then run the same "
                    "command again"
                )
            info = os.stat(name, dir_fd=held, follow_symlinks=False)
            if not stat.S_ISDIR(info.st_mode):
                files[inner] = read_credential(shown, held)
    return files


# The copy being written, directly in state/: every name in state/<component>/
# can be a file the release generates. The next move or uninstall removes a leftover.
COPY = ".credential-copy"


def move_credentials(product, component):
    """Step 5: incoming/<component>/ to state/<component>/, one move at a time.

    The lock lets one move of this account finish before the next reads
    anything; it ends with the process.
    """
    with open_directory(host.LIB / product, "incoming") as locked:
        if locked is not None:
            fcntl.flock(locked, fcntl.LOCK_EX)
            move_delivered(product, component)


def remove_credential_copy(product):
    """Remove what an interrupted move left: it can hold any component's credential."""
    top = host.LIB / product
    with open_directory(top, "incoming") as locked:
        if locked is not None:
            fcntl.flock(locked, fcntl.LOCK_EX)
        with open_directory(top, "state") as state:
            if state is not None:
                with contextlib.suppress(FileNotFoundError):
                    os.unlink(COPY, dir_fd=state)


def place_credential(top, directory, name, data):
    """Create name in the open directory, complete; a file that is there is kept."""
    with open_directory(top, "state", create=True) as state:
        with contextlib.suppress(FileNotFoundError):
            os.unlink(COPY, dir_fd=state)
        descriptor = os.open(
            COPY,
            os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW,
            0o600,
            dir_fd=state,
        )
        with os.fdopen(descriptor, "wb") as stream:
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())
        with contextlib.suppress(FileExistsError):
            os.link(COPY, name, src_dir_fd=state, dst_dir_fd=directory)
        os.unlink(COPY, dir_fd=state)


def remove_folders(top, component, source):
    """Remove incoming/<component>, open as source, when it holds only folders."""
    for _, names, _, held in os.fwalk(".", topdown=False, dir_fd=source):
        for name in names:
            os.rmdir(name, dir_fd=held)
    with open_directory(top, "incoming") as directory:
        if directory is not None:
            with contextlib.suppress(FileNotFoundError):
                os.rmdir(component, dir_fd=directory)


def move_delivered(product, component):
    """Move the files with the lock held, never printing contents.

    Everything on both sides is read and compared before the first copy.
    A program without the lock can still write here, so a copy never replaces
    a file, and a delivered file is removed only while it holds exactly what
    state/ now holds.
    """
    top = host.LIB / product
    incoming = top / "incoming" / component
    state = top / "state" / component
    with open_directory(top, "incoming", component) as source:
        if source is None:
            return
        files = credential_files(source, incoming)
        different = []
        for relative, data in sorted(files.items()):
            *parents, name = relative.split("/")
            with open_directory(top, "state", component, *parents) as directory:
                if directory is not None and read_credential(
                    state / relative, directory
                ) not in (None, data):
                    different.append(relative)
        if different:
            raise ToolError(
                f"{', '.join(different)} in {incoming} differ from the files in {state}; "
                "nothing was copied. If the delivered files are wrong, remove them from "
                f"{incoming}. If they are a new certificate, see "
                '"Replace a certificate" in the manual. Then run the same command again'
            )
        for relative, data in sorted(files.items()):
            *parents, name = relative.split("/")
            with open_directory(
                top, "state", component, *parents, create=True
            ) as directory:
                place_credential(top, directory, name, data)
                installed = read_credential(state / relative, directory)
            sync_directory((state / relative).parent)
            with open_directory(top, "incoming", component, *parents) as directory:
                # Without a directory the name would mean the caller's own.
                if directory is None:
                    delivered = None
                else:
                    delivered = read_credential(incoming / relative, directory)
                if installed != data or delivered not in (None, data):
                    raise ToolError(
                        f"{relative} in {incoming} changed during the move and may "
                        f"differ from the files in {state}; both were kept. Run the "
                        "same command again and follow what it says"
                    )
                if delivered is not None:
                    os.unlink(name, dir_fd=directory)
        try:
            remove_folders(top, component, source)
        except OSError as error:
            if error.errno != errno.ENOTEMPTY:
                raise
            raise ToolError(
                f"New files arrived during the move and were kept in {incoming}. Wait "
                "until the delivery is finished, then run the same command again"
            ) from None
    if files:
        log.info(
            f"[OK] {component}: {len(files)} delivered credential file(s) in {state}"
        )


def files_waiting(product, component, completed):
    """Whether incoming/ holds files that an install of the component would take.

    For a completed component, copies that all match state/ are removed first.
    Nothing is written in state/, and a copy is removed only while it holds
    exactly what state/ holds.
    """
    top = host.LIB / product
    incoming = top / "incoming" / component
    state = top / "state" / component

    def in_state(relative):
        *parents, _ = relative.split("/")
        with open_directory(top, "state", component, *parents) as directory:
            if directory is None:
                return None
            return read_credential(state / relative, directory)

    with open_directory(top, "incoming") as locked:
        if locked is None:
            return False
        fcntl.flock(locked, fcntl.LOCK_EX)
        with open_directory(top, "incoming", component) as source:
            if source is None:
                return False
            files = credential_files(source, incoming)
            if not completed:
                return bool(files)
            if any(in_state(relative) != data for relative, data in files.items()):
                return True
            for relative in sorted(files):
                *parents, name = relative.split("/")
                kept = in_state(relative)
                with open_directory(top, "incoming", component, *parents) as directory:
                    if directory is None:
                        continue
                    delivered = read_credential(incoming / relative, directory)
                    if delivered is None:
                        continue
                    if delivered != kept:
                        return True
                    os.unlink(name, dir_fd=directory)
            try:
                remove_folders(top, component, source)
            except OSError as error:
                if error.errno != errno.ENOTEMPTY:
                    raise
                return True  # New files arrived meanwhile.
    if files:
        log.info(
            f"[OK] {component}: the delivered credential files match those in {state}; "
            f"removed the extra copies from {incoming}"
        )
    return False


def environment_components(product, name):
    """components: of state/<name>.yaml; each listed release checks the rest.

    Only the list is read here, to know which releases to use; the file's
    structure and overrides are the releases' to check (check-environment).
    """
    path = host.LIB / product / "state" / (name + ".yaml")
    if not host.ENVIRONMENT.fullmatch(name):
        raise ToolError(
            f"--environment {name!r}: use lowercase letters, digits and inner hyphens"
        )
    if path.is_symlink() or not path.is_file():
        raise ToolError(
            f"Missing {path}; place the environment file there as {product}'s "
            'runtime user, see "Place the environment file" in the manual'
        )
    try:
        # Every value as written text, as the releases read the file: no
        # date, number or tag is converted, so a value only a release checks
        # cannot stop this command or reach its message.
        document = yaml.load(path.read_text(encoding="utf-8"), Loader=yaml.BaseLoader)
    except (OSError, UnicodeError, yaml.YAMLError):
        raise ToolError(f"{path} is not valid YAML; correct it and run again") from None
    components = document.get("components") if isinstance(document, dict) else None
    if (
        not isinstance(components, list)
        or not components
        or not all(isinstance(c, str) and host.ID.fullmatch(c) for c in components)
        or len(set(components)) != len(components)
    ):
        raise ToolError(
            f"{path}: components: must list the components of this installation, "
            "each once"
        )
    return path, components


def compatible(version, requirement):
    """version within requirement's inclusive min and exclusive before."""
    key = host.version_key
    return key(requirement["min"]) <= key(version) < key(requirement["before"])


def environment_releases(product, args, found):
    """The listed components' releases, checked before anything changes."""
    path, components = environment_components(product, args.environment)
    missing = sorted(name for name in components if name not in found)
    problems = []
    for name in components:
        if name not in found:
            continue
        for dependency, requirement in sorted(found[name][2]["requires"].items()):
            if dependency not in components:
                raise ToolError(
                    f"{path}: {name} requires {dependency}; add {dependency} to "
                    "components:, then run the same command again"
                )
            if dependency in found and not compatible(
                found[dependency][0].version, requirement
            ):
                problems.append(
                    f"{name} needs {dependency} {requirement['min']} or newer before "
                    f"{requirement['before']}, installed: {found[dependency][0].version}"
                )
    if missing or problems:
        named = ["no release package of " + ", ".join(missing)] if missing else []
        raise ToolError(
            "; ".join(named + problems)
            + f". Nothing was changed. The administrator installs the {product} "
            f"release packages (sudo {product}-admin <delivery directory>); then run "
            "the same command again"
        )
    if args.component and args.component not in components:
        raise ToolError(f"{args.component} is not in components: of {path}")
    return {name: found[name] for name in components}


def check_none_uninstalled(product, args, order, removed):
    """A listed component the operator uninstalled comes back only by its own name.

    order: the environment file's components, in installation order.
    """
    path = host.LIB / product / "state" / (args.environment + ".yaml")
    listed = [name for name in order if name in removed]
    if len(listed) > 1:
        # Each one's own command would stop on the others.
        first, *others = listed
        raise ToolError(
            f"{', '.join([first] + others)} were uninstalled but are in components: of "
            f"{path}; remove them there, with their overrides and the API lines that "
            f"name them (step 9 in the manual). To install them again, put back {first} "
            "alone, with what you removed for it, and run "
            f"{product} --environment {args.environment} {first}, then do the same for "
            f"{', then '.join(others)}"
        )
    for name in listed:
        if name != args.component:
            raise ToolError(
                f"{name} was uninstalled but is in components: of {path}; remove it "
                f"there, or run {product} --environment {args.environment} {name} to "
                "install it again"
            )


def resumed_release(product, component, found, report):
    """The release that finishes component's stopped install: (package, path, descriptor).

    Normally the newest one. When that one needs a newer version of what is
    installed, neither can go first: the stopped install blocks every other
    component. The release that began it still fits, and <product>-admin keeps
    its package until the install is finished.
    """
    newest = found[component]
    versions = {name: item["version"] for name, item in report["components"].items()}
    if all(
        versions.get(name) and compatible(versions[name], requirement)
        for name, requirement in newest[2]["requires"].items()
    ):
        return newest
    path = host.LIB / product / "state/pending-operation.json"
    pending = json.loads(read_bytes(str(path)).decode("utf-8"))
    began = component, pending["version"], pending["build"]
    for package in host.installed(product):
        if (package.component, package.version, package.build) == began:
            release = host.release_path(product, package)
            descriptor = yaml.safe_load((release / "bundle.yaml").read_text())
            return package, release, descriptor
    return newest  # Its deploy.sh names the dependency.


def check_environment_kept(product, component, planned):
    """Refuse, before the first change, an install without --environment that drops one.

    It would remove what the environment gave a planned component. deploy.sh
    install refuses it too, but only at that component's turn: earlier ones are
    then installed, and its delivered credentials are moved. component is the
    one the operator named, if any.
    """
    state = host.LIB / product / "state"
    recorded = environment_installs(state)
    for name in planned:
        named = f" {name}" if component else ""
        # Every completed install has a record, also without an environment.
        if name not in recorded and os.path.lexists(str(state / "installed" / name)):
            raise ToolError(
                f"{name} is installed, but {state}/environment/{name}.json is "
                "missing, so what an environment gave it is unknown; no component "
                "was installed. If it was installed with --environment, run "
                f"{product} --environment <name>{named}. Otherwise restore the "
                "file from the same backup as the rest of the state, or ask for help"
            )
        if recorded.get(name):
            raise ToolError(
                f"{name} was installed with --environment {recorded[name]}, which "
                "gave it overrides or an API secret line; no component was "
                "installed. "
                f"Run {product} --environment {recorded[name]}{named}"
            )


def install(product, args):
    check_account(product)
    found = releases(product)
    option = []
    if args.environment:
        found = environment_releases(product, args, found)
        option = ["--environment", args.environment]
    # The command to repeat in messages, with the environment it ran with.
    again = " ".join([product] + option)
    order = install_order(product, found)
    if args.component and args.component not in found:
        raise ToolError(
            f"No {product} release of {args.component} is installed; installed: "
            + ", ".join(order)
        )
    first = found[order[0]][1]
    removed = uninstalled(host.LIB / product / "state")
    # status needs no bootstrap file: every refusal comes before init-layout.
    report = status_report(first)
    pending = report["pending"]
    # First: nothing another message asks for can be done before it.
    check_no_pending_uninstall(product, report)
    if args.environment:
        # One whose install is unfinished is being installed again. Its uninstall
        # record stays until then, but must not stop the command that finishes it.
        away = [n for n in removed if not (pending and n == pending["component"])]
        check_none_uninstalled(product, args, order, away)
        # Every listed release checks the file before the first change, even
        # before init-layout writes the bootstrap file.
        for component in order:
            deployed(found[component][1], "check-environment", args.environment)
    packages = {name: found[name][0] for name in order}
    deleting = resolve_deletion(host.LIB / product / "state", report, removed)
    if deleting:
        raise ToolError(deletion_message(product, deleting))
    # <product>-admin refuses such a package already. A component that is
    # installed or half installed is not stopped: only this can finish it.
    present = set(report["components"])
    if pending:
        present.add(pending["component"])
    asked = {args.component} if args.component else set(order) - set(removed)
    host.check_names(sorted(asked - present), removed)
    returning = args.component in removed
    older = returning and check_not_older(product, packages[args.component])
    if args.environment and pending and pending["component"] not in order:
        raise ToolError(
            f"The {pending['operation']} of {pending['component']} is unfinished, and "
            f"{pending['component']} is not in this environment; finish it first"
        )
    planned = selected(
        report, order, packages, args.component, product, removed, say=False
    )
    if not args.environment:
        check_environment_kept(product, args.component, planned)
    # host.conf is read now, before init-layout, also when no new
    # gateway config needs the port: a missing, linked or invalid file
    # stops here.
    port = host.configured_port(product)
    if port is None:
        raise ToolError(
            f"{host.host_conf(product)} is missing. The administrator must run "
            f"sudo {product}-admin <delivery directory> with the original HTTPS "
            "port. Then retry this command as the runtime user"
        )
    # The install finished first below; selected leaves out one that still has
    # its uninstall record.
    resumed = None
    if (
        pending
        and pending["operation"] == "install"
        and pending["component"] in order
        and not args.component
    ):
        resumed = pending["component"]
    if args.environment and returning:
        planned = with_identity(planned, report, found, args.component)

    def up_to_date(component):
        """Whether the environment leaves nothing to do for a component not named."""
        package, path, _ = found[component]
        return (
            args.environment
            and component != args.component
            and complete(report, component, package)
            and applied(path, args.environment)
        )

    # Before the first change: deploy.sh refuses the same, but only after the
    # delivered credentials of the component that comes first were moved.
    if pending and not resumed:
        first_change = next((n for n in planned if not up_to_date(n)), None)
        if first_change not in (None, pending["component"]):
            raise unfinished_install(product, pending)
    # A complete component's images are loaded already, also when it is named.
    loading = {name for name in planned if not complete(report, name, packages[name])}
    if resumed:
        loading.add(resumed)
    warn_space(product, [found[name][1] for name in sorted(loading)])
    if older:
        accept_older(product, packages[args.component])
    deployed(first, "init-layout")
    done = []

    def install_component(component, release):
        package, path, descriptor = release
        config = host.LIB / product / "state" / component / "config.yaml"
        if not config.exists():
            settings = []
            if "routes" in descriptor["accepts"]:
                settings = gateway_answers(product, args, port)
            command = ["init-config", component] + option
            for setting in settings:
                command += ["--set", setting]
            deployed(path, *command)
        elif "routes" in descriptor["accepts"] and (
            args.public_origin or args.ip_address
        ):
            log.warning(
                f"WARNING: {config} exists; --public-origin and --ip-address apply only "
                f"to a new config. Edit it, then run {again} {component}"
            )
        move_credentials(product, component)
        deployed(path, "install", *option)
        done.append(component)
        log.info(f"[OK] {component} {host.delivery(package)} installed")

    # An unfinished install is finished first, then the status is read again,
    # so every component is then decided in order (Identity before its APIs),
    # the resumed one included.
    if resumed:
        install_component(resumed, resumed_release(product, resumed, found, report))
        report = status_report(first)
    targets = selected(
        report, order, packages, args.component, product, removed, args.environment
    )
    if args.environment and returning:
        targets = with_identity(targets, report, found, args.component)
    for component in targets:
        # At its turn: an install before it (Identity) can change its API role.
        if up_to_date(component):
            log.info(
                f"[OK] {component} {host.delivery(packages[component])} is installed with environment "
                f"{args.environment}"
            )
            continue
        install_component(component, found[component])
    shown = deploy(found[order[-1]][1], "status")
    # Delivered credentials are taken only by an install of their component;
    # say so last, below the status table, where PASS would otherwise read as done.
    for component in order:
        if component in done:
            continue
        incoming = host.LIB / product / "incoming" / component
        completed = complete(report, component, packages[component])
        try:
            waiting = files_waiting(product, component, completed)
        except (ToolError, OSError) as error:
            # Nothing here needs these files, so they do not make the command fail.
            cause = error.strerror if isinstance(error, OSError) else error
            log.warning(
                f"WARNING: the delivered files in {incoming} could not be checked: {cause}"
            )
            continue
        if waiting:
            log.warning(
                f"WARNING: {incoming} holds delivered files that {component} does not "
                f"use yet; run {again} {component} to install it with them"
            )
    if shown.returncode != 0:
        raise ToolError(
            f"status reports an incomplete or inactive component; run {again} again, "
            'or see "If a command stops" in the manual'
        )


def service_run(product, *command):
    """Run systemctl --user or podman against the product's own user services.

    The login shell does not have the two XDG paths deploy.sh and the user
    manager use. Without them Podman reads the account's default storage,
    which is empty: every pod and volume would seem to be gone.
    """
    root = host.LIB / product
    return run(
        list(command),
        env={
            "XDG_CONFIG_HOME": str(root / "config"),
            "XDG_DATA_HOME": str(root / "storage"),
            "XDG_RUNTIME_DIR": f"/run/user/{os.geteuid()}",
        },
    )


# The ActiveState values of a unit that does not run.
DOWN = ("inactive", "failed")


def unit_properties(product, unit):
    """(LoadState, ActiveState) of a user unit; a missing unit is not-found."""
    result = service_run(
        product, "systemctl", "--user", "show", "--property=LoadState,ActiveState", unit
    )
    values = dict(
        line.split("=", 1) for line in result.stdout.splitlines() if "=" in line
    )
    if not values.get("LoadState") or not values.get("ActiveState"):
        raise ToolError(f"The state of {unit} could not be read")
    return values["LoadState"], values["ActiveState"]


def component_pods(product, component):
    """The component's pods, running or not; every pod name starts with its ID."""
    pods = service_run(product, "podman", "pod", "ps", "--format", "{{.Name}}")
    return [name for name in pods.stdout.split() if name.startswith(component + "-")]


def stop_resumed(product, component):
    """Before an uninstall is resumed: the component's unit and pods are down.

    The pending record can say the service was stopped while its Quadlet file
    still exists, so a reboot has started it again. deploy.sh uninstall skips
    the stop then and would remove the files of a running service.
    """
    unit = f"{product}-{component}.service"
    loaded, active = unit_properties(product, unit)
    # A running unit without its file is not-found too, and can be stopped.
    if loaded != "not-found" or active not in DOWN:
        service_run(product, "systemctl", "--user", "stop", unit)
        active = unit_properties(product, unit)[1]
    pods = component_pods(product, component)
    if active not in DOWN or pods:
        raise ToolError(
            f"{component} is still running ({', '.join([unit] + pods)}); nothing more "
            "was removed. Run the same command again; if it stays, ask for help"
        )


def component_volumes(product, component):
    """The component's volumes; check_names keeps the prefix unambiguous."""
    volumes = service_run(product, "podman", "volume", "ls", "--format", "{{.Name}}")
    return [name for name in volumes.stdout.split() if name.startswith(component + "-")]


def kept_data(product, component):
    """What an uninstall that keeps the data leaves: its directory and volumes."""
    directory = host.LIB / product / "state" / component
    return ([str(directory)] if exists(directory) else []) + component_volumes(
        product, component
    )


def delete_volumes(product, component):
    """Delete the component's volumes that its uninstall left, naming each one.

    deploy.sh uninstall --delete-data deletes the volumes of the installed
    manifests. One that only an earlier release declared is still there, and
    that release would start with its old data.
    """
    volumes = component_volumes(product, component)
    for index, name in enumerate(volumes):
        try:
            service_run(product, "podman", "volume", "rm", name)
        except ToolError as error:
            raise ToolError(
                f"{error}. {component} is uninstalled, but these volumes remain: "
                f"{', '.join(volumes[index:])}. Run the same command again"
            ) from None
        log.info(f"[OK] deleted volume {name} of an earlier {component} release")


def uninstall(product, component, delete_data):
    """Remove one component from the runtime with its own release's deploy.sh.

    An unfinished install of the component is given up by it too; one of another
    component is not touched. deploy.sh decides and refuses (dependents, another
    --delete-data choice) before it stops anything; it may be an older release, so a resumed
    uninstall is stopped here and leftover volumes are deleted here.
    """
    check_account(product)
    packages = host.newest_releases(host.installed(product))
    if component not in packages:
        raise ToolError(
            f"No {product} release of {component} is installed; installed: "
            + (", ".join(sorted(packages)) or "none")
            + f". If its package was removed too early, the administrator installs it "
            f"again first (sudo {product}-admin <delivery directory>)"
        )
    path = host.release_path(product, packages[component])
    state = host.LIB / product / "state"
    removed = uninstalled(state)
    report = status_report(path)
    pending = report["pending"]
    if pending and pending["component"] != component:
        check_no_pending_uninstall(product, report)
        raise unfinished_install(product, pending)
    resumed = bool(pending and pending["operation"] == "uninstall")
    installed = report["components"]
    deleting = resolve_deletion(state, report, removed)
    if deleting and (deleting != component or not delete_data):
        raise ToolError(deletion_message(product, deleting))
    if resumed and pending_deletes_data(state) != delete_data:
        raise ToolError(
            f"The uninstall of {component} was started "
            f"{'without' if delete_data else 'with'} --delete-data; finish it with the "
            "same command. Nothing was deleted"
        )
    if delete_data:
        host.check_names([component], sorted(set(removed) | set(installed)))
    remove_credential_copy(product)
    if component in removed and component not in installed and not pending:
        # deploy.sh has finished. Without a deletion in progress, whatever is
        # left was kept on purpose.
        kept = kept_data(product, component) if delete_data and not deleting else []
        if kept:
            raise ToolError(
                f"{component} was already uninstalled and its data kept "
                f"({', '.join(kept)}); nothing was deleted. To delete it, install the "
                f"component again ({host.install_again(product, component)}). Then run "
                "this command again"
            )
        log.info(f"[OK] {component} was already uninstalled")
    elif component not in installed and not pending:
        # Before anything is recorded: deploy.sh would refuse it as well.
        raise ToolError(
            f"{component} is not installed, so there is nothing to uninstall"
        )
    else:
        if delete_data:
            write_record(state / DELETION, component + "\n")
        if resumed:
            stop_resumed(product, component)
        try:
            deployed(path, "uninstall", *(["--delete-data"] if delete_data else []))
        except ToolError:
            # Refused before the first change, by a dependent component: nothing
            # is unfinished, and the record would stop <product>-admin --remove.
            if delete_data and not deletion_begun(
                state, component, status_report(path), uninstalled(state)
            ):
                forget_deletion(state)
            raise
    if delete_data and exists(state / DELETION):
        delete_volumes(product, component)
        forget_deletion(state)
    incoming = host.LIB / product / "incoming" / component
    if incoming.is_dir() and any(incoming.iterdir()):
        log.warning(
            f"WARNING: {incoming} holds delivered files that the next install of "
            f"{component} uses; remove them if they are not meant for it"
        )
    log.info(
        f"[OK] next: if you use an environment file, keep a copy, then remove "
        f"{component} from it, unless it is the only component there. To install it "
        f"again: {host.install_again(product, component)}"
    )


def parser(product):
    result = arguments.Parser(
        prog=product,
        usage=(
            f"{product} [--environment <environment>] [<component>] "
            "[--public-origin <url>] [--ip-address <address>] [--verbose]\n"
            f"       {product} --uninstall <component> [--delete-data] [--verbose]"
        ),
        description=(
            f"Install the installed {product} releases as the runtime account, in "
            "dependency order; with --environment, the components and overrides of "
            f"/var/lib/{product}/state/<environment>.yaml; with <component>, install "
            "that one again with its current config; with --uninstall, stop and "
            "unregister one component. Repeat the same command after a stop."
        ),
        allow_abbrev=False,
    )
    result.add_argument(
        "--environment",
        metavar="<environment>",
        help=f"deploy the environment file /var/lib/{product}/state/<environment>.yaml",
    )
    result.add_argument("component", nargs="?", metavar="<component>")
    result.add_argument(
        "--public-origin",
        metavar="<url>",
        help="the gateway's public address, asked if missing",
    )
    result.add_argument(
        "--ip-address",
        metavar="<address>",
        help="the address to listen on, asked if missing",
    )
    result.add_argument(
        "--uninstall",
        metavar="<component>",
        help="stop and unregister this component; its data and credentials are kept",
    )
    result.add_argument(
        "--delete-data",
        action=arguments.Once,
        default=False,
        help="with --uninstall: also delete its volumes, config and credentials",
    )
    result.add_argument(
        "--verbose", action=arguments.Once, default=False, help="also show each command"
    )
    return result


def parse(product, command_line):
    command = parser(product)
    args = arguments.parse(
        command, command_line, flags=("--environment", "--uninstall")
    )
    if args.uninstall is None:
        if args.delete_data:
            command.error("--delete-data is used only with --uninstall")
    elif any(
        value is not None
        for value in (
            args.component,
            args.environment,
            args.public_origin,
            args.ip_address,
        )
    ):
        command.error("--uninstall takes one component and only --delete-data")
    return args


def main(command_line=None):
    product = host.product_name()
    try:
        args = parse(product, sys.argv[1:] if command_line is None else command_line)
    except arguments.UsageError as error:
        return error.code
    output.configure(verbose=args.verbose, product=product)
    action = " ".join(
        [product]
        + (["--environment", args.environment] if args.environment else [])
        + ([args.component] if args.component else [])
        + (["--uninstall", args.uninstall] if args.uninstall is not None else [])
        + (["--delete-data"] if args.delete_data else [])
    )
    output.audit(action + ": started")
    host.local_podman()
    try:
        if args.uninstall is None:
            install(product, args)
        else:
            uninstall(product, args.uninstall, args.delete_data)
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
    log.info(f"PASS: {product} completed")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
