"""Build the offline bundles: dist/<product>-<component>-<version>-<build>-offline.tar.gz (+ .sha256).

<product> is bundles.yaml's product name. <version> is the component version
(--version, else components/<id>/VERSION) and <build> the build number
(--build); one product, component, version and build is one delivery, so an
existing archive is never replaced.
"""

import argparse
import hashlib
import logging
import os
import re
import shutil
import subprocess
import sys
import tarfile
import tempfile
import time
from pathlib import Path

import yaml

from deployment import arguments, catalog, common, output
from deployment import render as rendering

# A child of the deployment logger: same handlers, streams and convention.
log = logging.getLogger("deployment.bundle")

ROOT = Path(__file__).resolve().parent
STAGE = ROOT / "build" / "bundle"
DIST = ROOT / "dist"
# OpenPGP key (ID or fingerprint) that signs each archive (<archive>.asc). The
# target verifies it with gpgv before unpacking; see README, "Signed bundles".
SIGNING_KEY = "BUNDLE_SIGNING_KEY"


class BundleError(Exception):
    """Error shown as a single ERROR line without a traceback."""


# Operator documents shipped in every component bundle.
RELEASE_DOCS = ("docs/PRODUCTION-INSTALL.md", "docs/PFX-CREDENTIALS.md")


def run(*args):
    """Show and run a command; stop on a failing status."""
    log.debug("+ " + " ".join(map(str, args)))
    subprocess.run(list(map(str, args)), check=True)


def sha256(path):
    """Compute a file's SHA256 without reading the whole file into memory."""
    digest = hashlib.sha256()
    with path.open("rb") as f:
        for block in iter(lambda: f.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def owner_root(info):
    """Set the tar member's owner to root without changing the file mode."""
    info.uid = 0
    info.gid = 0
    info.uname = "root"
    info.gname = "root"
    return info


def resolved_manifests(paths, versions=None):
    """{path: documents} with image variables resolved (render.load_manifest).

    The component is the directory above manifests/ (components/<id>/manifests).
    versions: {component: version} of a production build, for
    @@COMPONENT_VERSION@@; a component not in it uses its VERSION file.
    """
    result = {}
    try:
        for path in paths:
            component = path.parent.parent.name
            documents = rendering.load_manifest(path, (versions or {}).get(component))
            rendering.pod_specs(documents, str(path))  # Kinds, named by file.
            result[path] = documents
    except common.DeployError as error:
        raise BundleError(str(error)) from None
    return result


def manifest_images(manifests=None, versions=None):
    """Find images in the given manifests, or in every catalog component.

    Directories under components/ that the catalog does not list are never read.
    Image variables are resolved, so pull, build and bundle see the same names;
    versions as for resolved_manifests. A production build gives the versions
    of every catalog component it already resolved, which name them.
    """
    documents = []
    if manifests:
        paths = sorted(manifests.glob("*.yaml"))
    else:
        if versions is not None:
            names = list(versions)
        else:
            try:
                names = catalog.load_catalog(ROOT)
            except common.DeployError as error:
                raise BundleError(str(error)) from None
        paths = [
            path
            for name in names
            for path in sorted(
                (ROOT / "components" / name / "manifests").glob("*.yaml")
            )
        ]
    by_component = {}
    for path, path_documents in resolved_manifests(paths, versions).items():
        documents.extend(path_documents)
        by_component.setdefault(path.parent.parent.name, []).extend(path_documents)
    try:
        # Each component's version container (backlog 92), as validate checks it.
        for component, component_documents in by_component.items():
            rendering.version_container(component_documents, component)
        return rendering.find_images(documents)
    except common.DeployError as error:
        raise BundleError(str(error)) from None


def pull_images(images):
    """Pull registry images afresh; localhost/ names must already exist locally."""
    for image in sorted(set(images)):
        registry = image.split("/", 1)[0]
        if registry == "localhost":
            continue
        args = ["podman", "pull", "--policy=always", image]
        log.debug("+ " + " ".join(args))
        try:
            # Registry errors may contain authentication details; report only the image and hint.
            subprocess.run(  # noqa: UP022 - Python 3.6 lacks capture_output
                args, check=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE
            )
        except subprocess.CalledProcessError:
            raise BundleError(
                f"Cannot pull image {image!r}; check podman login {registry} and the registry CA certificate"
            ) from None


def generated_secret_guard(config_dirs=None):
    """Reject copies of declared local secrets, including symlink aliases."""
    secrets = set()
    directories = list(config_dirs or [ROOT])
    credential_roots = {(ROOT / "credentials").resolve()}
    for directory in directories:
        if directory != ROOT:
            credential_roots.add((directory / "credentials").resolve())
            credential_roots.add(
                (ROOT / "build/dev" / directory.name / "credentials").resolve()
            )
    sources = []
    for directory in directories:
        if directory == ROOT:
            continue
        base = ROOT / "build/dev" / directory.name
        sources.append((directory / "config.defaults.yaml", base, directory.name))
        # A local complete config is private state, not a configuration layer.
        sources.append((directory / "config.yaml", directory, directory.name))
        sources.append((base / "config.yaml", base, directory.name))
        sources.append((ROOT / "config/dev.yaml", base, directory.name))
    for path, base, component in sources:
        if path.exists():
            try:
                config = rendering.config_layer(path)
                secrets.update(rendering.generated_secret_paths(config, base))
                for group in (common.SECRET_FILES, common.VOLUME_FILES):
                    for entries in rendering.file_group_sources(config, group).values():
                        for entry in entries:
                            if "component_file" in entry:
                                # Explicit public release content may be delivered as a
                                # Secret. Ordinary private declarations still protect
                                # that same file, even when an alias names it.
                                rendering.resolve_file_source(
                                    entry, base, component, ROOT
                                )
                            elif group == common.SECRET_FILES:
                                secrets.add(
                                    rendering.resolve_file_source(entry, base).resolve()
                                )
            except (common.DeployError, yaml.YAMLError):
                raise BundleError(
                    f"Cannot validate generated secret paths in {path}"
                ) from None

    def guard(directory, names):
        """Fail before copying a secret file or a directory containing one."""
        for name in names:
            path = (Path(directory) / name).resolve()
            for private in credential_roots:
                if (
                    path == private
                    or private in path.parents
                    or path in private.parents
                ):
                    raise BundleError(
                        f"Cannot bundle credentials via {Path(directory) / name}"
                    )
            for secret in secrets:
                if path == secret or path in secret.parents or secret in path.parents:
                    raise BundleError(
                        f"Cannot bundle generated secret via {Path(directory) / name}"
                    )
        return [
            name
            for name in names
            if name == "__pycache__" or name.endswith((".pyc", ".pyo"))
        ]

    return guard


def guarded_directories():
    """Directories whose private files must never enter any archive.

    A product guards every catalog component, not only the bundled one.
    """
    names = list(catalog.load_catalog(ROOT))
    return [ROOT] + [ROOT / "components" / name for name in names]


def build_release(descriptor, git_hash, built_at, stage):
    """Package one compiled component descriptor with its build number set.

    stage is this invocation's private directory under STAGE.
    """
    component = str(descriptor["name"])
    version = descriptor["version"]
    name = catalog.release_name(descriptor)
    target = stage / name

    directory = ROOT / "components" / component
    # One resolution for the image list and the shipped manifests.
    manifests = resolved_manifests(
        sorted((directory / "manifests").glob("*.yaml")), {component: version}
    )
    try:
        images = rendering.find_images(
            [doc for documents in manifests.values() for doc in documents]
        )
    except common.DeployError as error:
        raise BundleError(str(error)) from None
    guard = generated_secret_guard(guarded_directories())
    guard(ROOT, ["deploy.sh", "deployment", "README.md", "scripts", "quadlet"])

    target.mkdir(parents=True)
    for filename in ("deploy.sh", "README.md"):
        shutil.copy2(ROOT / filename, target / filename)
    shutil.copytree(ROOT / "deployment", target / "deployment", ignore=guard)
    # Informational copy of the descriptor's version for operators.
    (target / "VERSION").write_text(version + "\n", encoding="utf-8")
    # Traceability in the offline environment's format: the
    # version and Git hash, then the build time as date +"%Y-%m-%dT%T".
    (target / f"{component}_version.txt").write_text(
        f"{version}.{git_hash}\n{built_at}\n", encoding="utf-8"
    )

    destination = target / "components" / component
    destination.mkdir(parents=True)
    guard(directory, ["manifests"])
    (destination / "manifests").mkdir()
    for path, documents in manifests.items():
        # Literal images only; config/images.yaml is not shipped.
        (destination / "manifests" / path.name).write_text(
            yaml.safe_dump_all(
                [doc for doc in documents if doc is not None], sort_keys=False
            ),
            encoding="utf-8",
        )
    for entry in (
        "config.defaults.yaml",
        "route.conf",
        "client.yaml",
        "files",
    ):
        source = directory / entry
        if not source.exists():
            continue
        guard(directory, [entry])
        if entry == "files":
            # Release files are copied, not followed: no links, no special files.
            try:
                rendering.check_component_file_tree(source)
            except common.DeployError as error:
                raise BundleError(str(error)) from None
        if source.is_dir():
            shutil.copytree(source, destination / entry, ignore=guard)
        else:
            shutil.copy2(source, destination / entry)
    # The operator guide and the documents it links travel with every release;
    # the guide links nothing else except README.md.
    for document in RELEASE_DOCS:
        if (ROOT / document).is_file():
            (target / "docs").mkdir(exist_ok=True)
            shutil.copy2(ROOT / document, target / document)
    # The compiled descriptor lets the target work without bundles.yaml.
    (target / "bundle.yaml").write_text(
        yaml.safe_dump(descriptor, sort_keys=False), encoding="utf-8"
    )
    for dirname in ("scripts", "quadlet"):
        shutil.copytree(ROOT / dirname, target / dirname, ignore=guard)

    (target / "deploy.sh").chmod(0o755)
    for script in (target / "scripts").glob("*.sh"):
        script.chmod(0o755)

    image_dir = target / "images"
    image_dir.mkdir()
    pull_images(images)
    run("podman", "save", "-m", "-o", image_dir / "images.tar", *images)
    (image_dir / "images.txt").write_text("\n".join(images) + "\n", encoding="utf-8")

    checksums = [
        f"{sha256(path)}  {path.relative_to(target)}"
        for path in sorted(target.rglob("*"))
        # Only the list itself; a component file may have the same name.
        if path.is_file() and path != target / "checksums.sha256"
    ]
    (target / "checksums.sha256").write_text(
        "\n".join(checksums) + "\n",
        encoding="utf-8",
    )

    DIST.mkdir(exist_ok=True)
    archive = DIST / f"{name}-offline.tar.gz"
    # The archive and its .sha256 and .asc are written privately in dist/.
    # The archive is published with a hard link, which never replaces one
    # another run published meanwhile, and its files follow it; an
    # interruption before the link leaves nothing, one after it leaves an
    # archive whose files the next run completes (completed_publication).
    with tempfile.TemporaryDirectory(prefix=".partial-", dir=str(DIST)) as private:
        partial = Path(private) / archive.name
        # gzip level 6 compresses about three times faster than tarfile's
        # default 9, for archives under 1 % larger (measured on 3 GB of binaries).
        with tarfile.open(partial, "w:gz", compresslevel=6) as tar:
            tar.add(target, arcname=name, filter=owner_root)
        write_checksum(partial)
        sign(partial)
        try:
            os.link(str(partial), str(archive))
        except FileExistsError:
            raise BundleError(existing(archive)) from None
        for suffix in (".sha256", ".asc"):
            sidecar, published = (
                Path(str(partial) + suffix),
                Path(str(archive) + suffix),
            )
            if sidecar.exists():
                os.replace(str(sidecar), str(published))
            elif published.exists():
                published.unlink()  # Never an earlier archive's signature.

    log.info(f"[OK] {archive}")
    return archive


def write_checksum(archive):
    """<archive>.sha256 beside it, naming it as sha256sum -c expects."""
    Path(str(archive) + ".sha256").write_text(
        f"{sha256(archive)}  {archive.name}\n", encoding="utf-8"
    )


def completed_publication(archive):
    """Write the .sha256 and .asc an interrupted run left out after publishing archive.

    The archive is published only complete (build_release), so its files can
    be made from it. Returns whether anything was missing.
    """
    signature = Path(str(archive) + ".asc")
    unsigned = os.environ.get(SIGNING_KEY, "").strip() and not signature.exists()
    if Path(str(archive) + ".sha256").exists() and not unsigned:
        return False
    write_checksum(archive)
    sign(archive)
    return True


def sign(archive):
    """Write a detached OpenPGP signature beside the archive, or say it is unsigned.

    The checksum only detects corruption; whoever can replace the archive can
    replace it too. The signature, checked with the organisation's public key on
    the target, shows who built it. An old signature is removed first, so a
    rebuilt archive is never left beside a signature of an earlier one.
    """
    signature = archive.with_name(archive.name + ".asc")
    if signature.exists():
        signature.unlink()
    key = os.environ.get(SIGNING_KEY, "").strip()
    if not key:
        log.warning(
            f"WARNING: {archive.name} is unsigned; set {SIGNING_KEY} to sign bundles"
        )
        return None
    run(
        "gpg",
        "--batch",
        "--yes",
        "--local-user",
        key,
        "--armor",
        "--output",
        signature,
        "--detach-sign",
        archive,
    )
    return signature


def checkout_hash():
    """The short Git hash of the checkout's HEAD, when --git-hash is not given."""
    try:
        result = subprocess.run(  # noqa: UP022 - Python 3.6 lacks capture_output
            ["git", "-C", str(ROOT), "rev-parse", "--short", "HEAD"],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            universal_newlines=True,  # noqa: UP021 - text= needs Python 3.7
            check=False,
        )
    except OSError:
        result = None
    if result is None or result.returncode != 0:
        raise BundleError(
            f"Cannot read the Git hash of {ROOT}; give it with --git-hash <hash>"
        )
    return result.stdout.strip()


def build(selected=(), build=None, versions=None, git_hash=None):
    """Build one bundle per selected catalog component, all of them by default.

    build is the build number of every bundle built (required); versions
    gives {component: version} for any catalog component, built or a
    dependency, and every other one uses its VERSION file; git_hash defaults
    to the checkout's HEAD. The whole catalog is still validated. A partial
    build leaves dist/current-bundles.txt unchanged, because that list names
    the complete current product; it returns the archives it wrote.
    """
    if not (ROOT / "bundles.yaml").exists():
        raise BundleError(f"Missing {ROOT / 'bundles.yaml'}")
    try:
        build = catalog.build_number(build, "--build")
    except common.DeployError as error:
        raise BundleError(str(error)) from None
    # Validate the whole catalog and its selected images before any output.
    descriptors = catalog.source_descriptors(ROOT, versions=versions)
    unknown = sorted(set(selected) - set(descriptors))
    if unknown:
        raise BundleError(
            "Unknown component " + ", ".join(unknown) + "; see bundles.yaml"
        )
    effective = {name: d["version"] for name, d in descriptors.items()}
    manifest_images(versions=effective)
    git_hash = git_hash or checkout_hash()
    if not re.fullmatch(r"[0-9a-f]{4,40}", git_hash):
        raise BundleError(f"Invalid Git hash {git_hash!r}: use lowercase hex digits")
    chosen = [
        dict(descriptor, build=build)
        for name, descriptor in descriptors.items()
        if not selected or name in selected
    ]
    for descriptor in chosen:
        archive = DIST / f"{catalog.release_name(descriptor)}-offline.tar.gz"
        if archive.exists():
            note = ""
            if completed_publication(archive):
                note = "; its interrupted publication was completed now"
            raise BundleError(existing(archive) + note)
    guard = generated_secret_guard(guarded_directories())
    guard(ROOT, ["scripts", "quadlet"])
    # Local time, as date +"%Y-%m-%dT%T" in the offline environment.
    built_at = time.strftime("%Y-%m-%dT%H:%M:%S")
    STAGE.mkdir(parents=True, exist_ok=True)
    # Private to this invocation, so concurrent builds never share a tree.
    with tempfile.TemporaryDirectory(prefix="run-", dir=str(STAGE)) as stage:
        current = [
            build_release(descriptor, git_hash, built_at, Path(stage))
            for descriptor in chosen
        ]
    if selected:
        log.info(
            "[OK] wrap them as RPMs with: ./build-rpms.sh "
            + " ".join(str(path.relative_to(ROOT)) for path in current)
        )
        return current
    # dist/ also keeps earlier archives, for example of a removed component that
    # is still installed somewhere; this list names only the current product.
    # Replaced whole, so ./build-rpms.sh never reads a partly written list.
    partial = DIST / f".current-bundles.txt.{os.getpid()}"
    partial.write_text("".join(path.name + "\n" for path in current), encoding="utf-8")
    os.replace(str(partial), str(DIST / "current-bundles.txt"))
    return current


def existing(archive):
    """The refusal for an archive that is already published."""
    return (
        f"{archive.name} already exists: one build number has one content. "
        f"Give a new --build, or wrap it: ./build-rpms.sh dist/{archive.name}"
    )


def version_option(value):
    """--version <component>=<version>: the effective version of one component."""
    component, separator, version = value.partition("=")
    if not separator or not component or not version:
        raise argparse.ArgumentTypeError(
            f"expected <component>=<version>, got {value!r}"
        )
    return component, version


USAGE = (
    "./build-bundle.sh [<component> ...] --build <number> "
    "[--version <component>=<version> ...] [--git-hash <hash>] [--verbose]"
)


def parser():
    """./build-bundle.sh and its options."""
    result = arguments.Parser(
        prog="./build-bundle.sh",
        usage=USAGE,
        description="Build offline bundles; without components, every catalog component.",
        allow_abbrev=False,
    )
    result.add_argument(
        "--build",
        required=True,
        metavar="<number>",
        help="the build number of these bundles: CI's run number, or the next "
        "unused number",
    )
    result.add_argument(
        "--version",
        type=version_option,
        action="append",
        default=[],
        metavar="<component>=<version>",
        help="a component's version instead of its VERSION file; give it for "
        "the built components and their dependencies",
    )
    result.add_argument(
        "--git-hash",
        metavar="<hash>",
        help="the Git hash in <component>_version.txt (default: the checkout's HEAD)",
    )
    result.add_argument(
        "--verbose",
        action=arguments.Once,
        default=False,
        help="also show each host command",
    )
    result.add_argument("components", nargs="*", metavar="<component>")
    return result


def main(command_line=None):
    """Build the bundle and return an exit code without traceback for expected errors.

    command_line is the argument list (default: sys.argv[1:]): optional
    component names and the options of USAGE. Usage errors exit 2 and --help 0.
    """
    command = parser()
    try:
        args = arguments.parse(
            command,
            sys.argv[1:] if command_line is None else command_line,
            flags=("--build", "--git-hash"),
        )
        versions = dict(args.version)
        if len(versions) != len(args.version):
            command.error("--version names a component more than once")
    except arguments.UsageError as error:
        return error.code
    output.configure(verbose=args.verbose)
    try:
        build(args.components, args.build, versions, args.git_hash)
    except (
        OSError,
        BundleError,
        common.DeployError,
        yaml.YAMLError,
        subprocess.CalledProcessError,
    ) as error:
        log.error(f"ERROR: {error}")
        return 1
    log.info("PASS: ./build-bundle.sh completed")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
