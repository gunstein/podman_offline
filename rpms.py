"""Release and tools RPMs: dist/rpm/<name>-<rpm version>-<build>.noarch.rpm.

./build-bundle.sh assembles each release and calls this module to build its
RPM (release_rpm), the tools RPM (tools_rpm) and dist/delivery/
(write_delivery); there is no archive between the two.

The RPMs are unsigned.
Each RPM installs one release unchanged under
/var/lib/<product>/releases/<name>/, where the target expects its releases;
<name> is the release's <product>-<component>-<version>-<build>-<content>.
They are part of the package name, so builds install side by
side and the running one keeps its release tree. The RPM's Version is the
component version with a prerelease's "-" written "~" (1.2.1~rc.2, which RPM
sorts before 1.2.1, as catalog.version_number does) and its Release the build
number. The administrator command decides the order itself (tools/host.py).
fapolicyd trusts the files through the RPM database.

An installed release can be erased only by the administrator command:
the package's %preun refuses an erase unless
/run/<product>/erase-authorization names exactly this package and the live
administrator command that wrote it, and consumes it.

The tools RPM, dist/rpm/<product>-tools-<version>-1.noarch.rpm, carries the
administrator command /usr/sbin/<product>-admin (tools/admin.py) and the
runtime command /usr/bin/<product> (tools/runtime.py), with the host
preparation script and the two deployment modules they import, under
/usr/libexec/<product>-tools/. Its version is tools/VERSION: raise it whenever
one of TOOLS_FILES changes. It has the same erase guard; an upgrade replaces it.

A component's version and build can be built again with other content: the
release's name ends with the first digits of its content ID (bundle_content), so
each content has its own RPM and directory, and no earlier RPM is needed to
build. The tools RPM has one content per tools/VERSION: an existing one is
reused when it holds the same files and refused otherwise (built_or_reused).
Every run writes dist/delivery/ with exactly its RPMs, the directory to deliver;
releases and RPMs are environment-neutral, and the target applies its environment
file at deployment.
"""

import hashlib
import json
import logging
import os
import shutil
import stat
import subprocess
import tempfile
from pathlib import Path

import yaml

from deployment import catalog, common

log = logging.getLogger("deployment.rpms")


# The customers' servers; every image of a release must be for it.
PLATFORM = "linux/amd64"

# %preun of every release RPM. $1 is the number of instances left after the
# transaction: 0 for an erase. Plain sh, so it needs nothing from the product.
# The authorization (tools/admin.py remove) is root-owned and names exactly
# this package and the live administrator process (PID and start time); the
# guard consumes it, so it is used once and never outlives its command.
GUARD = """\
authorized() {{
    auth=/run/{product}/erase-authorization
    [ ! -L "$auth" ] && [ -f "$auth" ] && [ "$(stat -c %u "$auth")" = 0 ] || return 1
    read -r identity owner started extra < "$auth" || return 1
    [ "$identity" = "%{{name}}-%{{version}}-%{{release}}" ] && [ -z "$extra" ] || return 1
    case "$owner$started" in ''|*[!0-9]*) return 1;; esac
    process=$(cat "/proc/$owner/stat" 2>/dev/null) || return 1
    set -- ${{process##*) }}
    case "$1" in Z|X|x) return 1;; esac
    [ "${{20}}" = "$started" ] || return 1
    rm -f -- "$auth"
}}
if [ "$1" -eq 0 ] && ! authorized; then
    echo "{product}: removing %{{name}} is refused; use: sudo {product}-admin" >&2
    exit 1
fi
"""

# rpmbuild must install the files byte for byte: no shebang rewriting,
# bytecode, stripping or generated dependencies. The payload is zstd level 3:
# OL9's default level 19 takes minutes for a
# release's image archive; level 3 builds many times faster for somewhat
# larger files.
HEADER = """\
%global _binary_payload w3.zstdio
%global debug_package %{{nil}}
%global __os_install_post %{{nil}}
%global __brp_mangle_shebangs %{{nil}}
%global _build_id_links none
"""

SPEC = (
    HEADER
    + """\
Name: {name}
Version: {rpm_version}
Release: {build}
Summary: {product} {component} {version} build {build} release
License: Proprietary
BuildArch: noarch
AutoReqProv: no
%description
The {product} release {component} {version} build {build}, installed unchanged under
/var/lib/{product}/releases/{name}/.
%install
mkdir -p %{{buildroot}}/var/lib/{product}/releases
cp -a {tree} %{{buildroot}}/var/lib/{product}/releases/{name}
%preun
{guard}
%files
%defattr(-,root,root,-)
/var/lib/{product}/releases/{name}
"""
)

# What the administrator command needs on the host before it can say what is
# missing; dnf names a missing one when the tools are installed.
TOOLS_SPEC = (
    HEADER
    + """\
Name: {product}-tools
Version: {version}
Release: 1
Summary: {product} administrator and runtime commands
License: Proprietary
BuildArch: noarch
AutoReqProv: no
Requires: python3, python3-pyyaml, util-linux, rpm, dnf
%description
sudo {product}-admin installs delivered {product} RPMs and prepares the host;
{product}, run by the runtime account, installs the {product} components.
%install
mkdir -p %{{buildroot}}/usr/sbin %{{buildroot}}/usr/bin %{{buildroot}}/usr/libexec
cp -a {tree}/{product}-admin %{{buildroot}}/usr/sbin/{product}-admin
cp -a {tree}/{product} %{{buildroot}}/usr/bin/{product}
cp -a {tree}/{product}-tools %{{buildroot}}/usr/libexec/{product}-tools
%preun
{guard}
%files
%defattr(-,root,root,-)
/usr/sbin/{product}-admin
/usr/bin/{product}
/usr/libexec/{product}-tools
"""
)

# Source files of the tools RPM, below /usr/libexec/<product>-tools/.
TOOLS_FILES = {
    "admin.py": "tools/admin.py",
    "host.py": "tools/host.py",
    "runtime.py": "tools/runtime.py",
    "removal_check.py": "tools/removal_check.py",
    "scripts/prepare-host.sh": "scripts/prepare-host.sh",
    "deployment/__init__.py": "deployment/__init__.py",
    "deployment/arguments.py": "deployment/arguments.py",
    "deployment/output.py": "deployment/output.py",
}

# /usr/sbin/<product>-admin and /usr/bin/<product>. -E -s keep the
# environment and user site out; -B writes no bytecode next to the RPM's files.
WRAPPER = """\
#!/bin/sh
exec /usr/bin/python3 -E -s -B /usr/libexec/{product}-tools/{script} "$@"
"""


class RpmError(Exception):
    """Error shown as a single ERROR line without a traceback."""


def sha256(path):
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def rpm_version(version):
    """The RPM Version of a component version: 1.2.1-rc.2 is 1.2.1~rc.2."""
    return version.replace("-", "~")


def rpm_file(descriptor):
    """The file rpmbuild writes for a release: <name>-<rpm version>-<build>.noarch.rpm."""
    return (
        f"{catalog.release_name(descriptor)}-{rpm_version(descriptor['version'])}-"
        f"{descriptor['build']}.noarch.rpm"
    )


def normalize_modes(release):
    """Directories and executables 0755, other files 0644, as installed releases."""
    for path in [release] + sorted(release.rglob("*")):
        mode = path.stat().st_mode
        executable = stat.S_ISDIR(mode) or mode & 0o111
        path.chmod(0o755 if executable else 0o644)


def rpmbuild(work, spec_name, text, target):
    """Build the spec text in work; copy the one RPM to target."""
    spec = work / spec_name
    spec.write_text(text)
    log.debug("+ rpmbuild -bb " + spec.name)
    subprocess.run(
        [
            "rpmbuild",
            "-bb",
            "--quiet",
            "--define",
            f"_topdir {work}/rpmbuild",
            str(spec),
        ],
        check=True,
    )
    target.parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(str(work / "rpmbuild/RPMS/noarch" / target.name), str(target))
    return target


def tools_rpm_file(product, root):
    """The tools RPM's file name; tools/VERSION must be one final version."""
    version = (root / "tools/VERSION").read_text().strip()
    match = common.VERSION.fullmatch(version)
    if match is None or match.group(4) is not None:
        raise RpmError("tools/VERSION must hold one major.minor.patch version")
    return f"{product}-tools-{version}-1.noarch.rpm"


def prepare_tools(product, root, work, out):
    """Lay out the tools RPM's tree in work; return what builds it into out."""
    version = (root / "tools/VERSION").read_text().strip()
    target = out / tools_rpm_file(product, root)
    tree = work / "tree"
    libexec = tree / f"{product}-tools"
    for installed, source in TOOLS_FILES.items():
        (libexec / installed).parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(str(root / source), str(libexec / installed))
    # admin.py and prepare-host.sh read the product name here.
    (libexec / "bundle.yaml").write_text(yaml.safe_dump({"product": product}))
    for command, script in (
        (f"{product}-admin", "admin.py"),
        (product, "runtime.py"),
    ):
        (tree / command).write_text(WRAPPER.format(product=product, script=script))
        (tree / command).chmod(0o755)
    (libexec / "scripts/prepare-host.sh").chmod(0o755)
    normalize_modes(tree)
    text = TOOLS_SPEC.format(
        product=product,
        version=version,
        tree=tree,
        guard=GUARD.format(product=product),
    )
    return lambda: rpmbuild(work, product + "-tools.spec", text, target)


def bundle_content(release, descriptor):
    """The content ID: SHA256 of what the release does, from the assembled tree.

    Three parts:

    - every file of the release with its SHA256 and whether it is executable: the
      component's manifests and declarations, and the release's own deploy.sh,
      deployment/, scripts/, quadlet/ and documents, which the release runs or
      ships; except bundle.yaml and images/, which follow, and the build time, the
      second line of <component>_version.txt: the same content built again has
      another time. Its first line, with the Git hash, counts;
    - its descriptor, with its dependency version ranges, without the content ID;
    - its images: their names and image IDs (image_identity), so the same tag
      with other content is a change, and another compression is not.
    """
    stamp = release / (descriptor["name"] + "_version.txt")
    files = []
    for path in sorted(release.rglob("*")):
        relative = str(path.relative_to(release))
        if relative == "bundle.yaml" or relative.startswith("images/"):
            continue
        if not path.is_file():
            continue
        if path == stamp:
            first = path.read_text(encoding="utf-8").splitlines()[:1]
            digest = hashlib.sha256("".join(first).encode()).hexdigest()
        else:
            digest = sha256(path)
        files.append([relative, digest, bool(path.stat().st_mode & 0o111)])
    content = {
        "files": files,
        "descriptor": {k: v for k, v in descriptor.items() if k != "content"},
        "images": image_identity(release / "images"),
    }
    return hashlib.sha256(json.dumps(content, sort_keys=True).encode()).hexdigest()


def image_identity(layout):
    """[name, image ID] of every image in the release's OCI layout.

    An image ID is the digest of the image's configuration, which lists the digest of
    every unpacked layer. So other content has another ID, and the same content
    compressed in another way has the same. An image for another platform is refused:
    Skopeo accepts one without a message when its registry has no other. So is a layout
    that does not hold exactly the images of images.txt: the build number would be used
    for a release that cannot be installed.
    """

    def read(digest):
        path = layout / "blobs" / digest.replace(":", "/")
        return json.loads(path.read_text(encoding="utf-8"))

    found = []
    try:
        index = json.loads((layout / "index.json").read_text(encoding="utf-8"))
        for entry in index["manifests"]:
            name = entry["annotations"]["org.opencontainers.image.ref.name"]
            image_id = read(entry["digest"])["config"]["digest"]
            config = read(image_id)
            platform = f"{config['os']}/{config['architecture']}"
            if platform != PLATFORM:
                raise RpmError(f"Image {name} is for {platform}, not {PLATFORM}")
            found.append([name, image_id])
        found.sort()
        names = [name for name, _ in found]
        text = (layout / "images.txt").read_text(encoding="utf-8")
        expected = sorted(text.splitlines())
        if names != expected:
            raise RpmError(
                f"The copied images are {', '.join(names) or 'none'}, "
                f"not {', '.join(expected)}"
            )
    # Also a value of another type than the one expected.
    except (OSError, ValueError, KeyError, TypeError, AttributeError) as error:
        raise RpmError(
            f"Cannot read the copied images: {type(error).__name__}: {error}"
        ) from None
    return found


def tools_content(root):
    """SHA256 of the tools RPM's files and tools/VERSION, as bundle_content for a release."""
    digest = hashlib.sha256((root / "tools/VERSION").read_bytes())
    for installed, source in sorted(TOOLS_FILES.items()):
        digest.update(installed.encode() + b"\0" + (root / source).read_bytes())
    return digest.hexdigest()


# Beside the tools RPM: tools_content() of the files it holds.
BUNDLE_SUFFIX = ".bundle.sha256"


def built_or_reused(rpm, content, prepare):
    """Build the tools RPM, or reuse it when it holds the same content.

    content is recorded beside the RPM (BUNDLE_SUFFIX). An existing RPM with
    its record of the same content is reused, reading only. Otherwise
    prepare(work) checks the input in the private directory work and returns
    the function that builds the RPM into it; only then is the record
    published, and the RPM after it, each complete and with a hard link that
    never replaces a file. The record claims the version for one content, also
    against a concurrent run, and an interrupted run leaves a claim the same
    content completes. Other or unknown content is refused: it would give one
    version of the tools two contents.
    """
    record = Path(str(rpm) + BUNDLE_SUFFIX)
    if rpm.exists():
        same_content(rpm, record, content)
        log.info(f"[OK] {shown(rpm)} (built before, same content)")
        return rpm
    rpm.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix=".partial-", dir=str(rpm.parent)) as work:
        work = Path(work)
        finish = prepare(work)  # An invalid input claims nothing.
        claim = work / record.name
        claim.write_text(content + "\n", encoding="utf-8")
        publish(claim, record)
        same_content(rpm, record, content)
        publish(finish(), rpm)
    log.info(f"[OK] {shown(rpm)}")
    return rpm


def shown(rpm):
    """dist/rpm/<file>, as the operator finds it."""
    return rpm.relative_to(rpm.parents[2])


def same_content(rpm, record, content):
    """Refuse rpm unless its published record names content."""
    if not record.is_file() or record.read_text(encoding="utf-8") != content + "\n":
        raise RpmError(
            f"{rpm.name} already exists with other content; one version of the tools "
            "has one content, so give tools a new tools/VERSION instead of rebuilding it"
        )


def publish(source, target):
    """Hard-link the complete file source as target; an existing target stays.

    Used only where an existing target is the same content or is checked next.
    """
    try:
        os.link(str(source), str(target))
    except FileExistsError:
        pass


def require_command(name, package):
    """Refuse before any pull or publication when a build command is missing."""
    if shutil.which(name) is None:
        raise RpmError(f"{name} is missing; install the {package} package")


def clear_delivery(dist):
    """Remove dist/delivery/ first: a refused run leaves no delivery that looks current.

    Only a missing delivery is fine; one that cannot be removed stops the run
    before any pull or RPM build.
    """
    delivery = dist / "delivery"
    try:
        shutil.rmtree(str(delivery))
    except FileNotFoundError:
        pass
    except OSError as error:
        raise RpmError(
            f"Cannot remove {delivery} of an earlier run ({error}); "
            "remove it and run again"
        ) from None


def check_release_tree(release):
    """Only regular files and directories, as an installed release holds."""
    for path in [release] + sorted(release.rglob("*")):
        mode = path.lstat().st_mode
        if not (stat.S_ISREG(mode) or stat.S_ISDIR(mode)):
            raise RpmError(
                f"{path.relative_to(release.parent)}: a release may hold only "
                "regular files and directories"
            )


def release_rpm(release, descriptor, dist):
    """Build the RPM of one assembled release into dist/rpm/; return its path.

    release is the directory ./build-bundle.sh assembled in its private
    stage, named catalog.release_name(descriptor). Its bundle.yaml, the
    finished descriptor and its file types are checked before the build. The RPM
    appears under its name only when complete. It may replace one with the same
    content, which differs only in the build time.
    """
    name = catalog.release_name(descriptor)
    where = f"{name}: bundle.yaml"
    written = yaml.safe_load((release / "bundle.yaml").read_text(encoding="utf-8"))
    catalog.check_descriptor(written, where)
    if release.name != name or written != descriptor:
        raise RpmError(f"{where} names another release")
    check_release_tree(release)
    normalize_modes(release)
    text = SPEC.format(
        name=name,
        version=descriptor["version"],
        rpm_version=rpm_version(descriptor["version"]),
        build=descriptor["build"],
        product=descriptor["product"],
        component=descriptor["name"],
        tree=release,
        guard=GUARD.format(product=descriptor["product"]),
    )
    rpm = dist / "rpm" / rpm_file(descriptor)
    rpm.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix=".partial-", dir=str(rpm.parent)) as work:
        built = rpmbuild(Path(work), name + ".spec", text, Path(work) / rpm.name)
        os.replace(str(built), str(rpm))
    log.info(f"[OK] {shown(rpm)}")
    return rpm


def tools_rpm(product, root, dist):
    """Build or reuse the tools RPM from root's TOOLS_FILES and tools/VERSION."""
    return built_or_reused(
        dist / "rpm" / tools_rpm_file(product, root),
        tools_content(root),
        lambda work: prepare_tools(product, root, work, work),
    )


def write_delivery(files, dist):
    """dist/delivery/: exactly the RPMs of this run, published only when complete.

    files: (RPM, its name in the delivery) pairs. The tools RPM gets a name without
    a version, so the first command of an installation can be printed once and names
    one file; a component can be called tools-api, which a pattern would match too.

    The administrator command installs every product RPM of the directory it
    is given, so the supplier delivers this one, never dist/rpm/, which also
    holds the RPMs of earlier runs. It is filled beside it and renamed when complete,
    so a failed copy never leaves a smaller delivery that looks intended.
    """
    delivery = dist / "delivery"  # Removed at the start of the run (clear_delivery).
    # Private to this run (mkdtemp: 0700), so a concurrent run never removes
    # it and nobody else reads it while it is filled; once complete it gets
    # the mode a directory made by the caller would have.
    partial = Path(tempfile.mkdtemp(prefix=".delivery-", dir=str(dist)))
    umask = os.umask(0)
    os.umask(umask)
    try:
        for rpm, name in files:
            shutil.copy2(str(rpm), str(partial / name))
        partial.chmod(0o777 & ~umask)
        partial.rename(delivery)
    finally:
        shutil.rmtree(str(partial), ignore_errors=True)
    log.info(f"[OK] {delivery.relative_to(dist.parent)}: deliver this directory")
