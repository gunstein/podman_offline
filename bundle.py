"""Build the components' releases as RPMs and write dist/delivery/ (./build-bundle.sh).

Each release <product>-<component>-<version>-<build>-<content> is assembled in a
private stage and wrapped as dist/rpm/<release>-<rpm version>-<build>.noarch.rpm
(rpms.py); there is no archive. <product> is bundles.yaml's
product name, <version> the component version (--version, else the
version in components/<id>/component.yaml) and <build> the build number
(--build, else 1); one product, component, version and build is one
delivery with one content.
"""

import argparse
import logging
import re
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

import yaml

import rpms
from deployment import arguments, catalog, common, output
from deployment import render as rendering

# A child of the deployment logger: same handlers, streams and convention.
log = logging.getLogger("deployment.bundle")

ROOT = Path(__file__).resolve().parent
STAGE = ROOT / "build" / "bundle"
DIST = ROOT / "dist"


class BundleError(Exception):
    """Error shown as a single ERROR line without a traceback."""


# Operator documents shipped in every component bundle.
RELEASE_DOCS = ("docs/PRODUCTION-INSTALL.md", "docs/PFX-CREDENTIALS.md")


def run(*args, **options):
    """Show and run a command; stop on a failing status."""
    log.debug("+ " + " ".join(map(str, args)))
    subprocess.run(list(map(str, args)), check=True, **options)


def fetch(image, *args, **options):
    """Run a command that reads image from its registry; an error names the image.

    The command's own output stays hidden: it may contain authentication details.
    """
    try:
        run(*args, stdout=subprocess.PIPE, stderr=subprocess.PIPE, **options)
    except subprocess.CalledProcessError:
        registry = image.split("/", 1)[0]
        raise BundleError(
            f"Cannot pull image {image!r}; check podman login {registry} and the registry CA certificate"
        ) from None


def is_local(image):
    """localhost/ images are built on this machine; localhost:<port>/ is a registry."""
    return image.startswith("localhost/")


def resolved_manifests(paths, versions=None, overrides=None):
    """{path: documents} with image variables resolved (render.load_manifest).

    The component is the directory above manifests/ (components/<id>/manifests).
    versions: {component: version} of a production build, for
    @@COMPONENT_VERSION@@; a component not in it uses its component.yaml
    version.
    overrides, a set, receives the <NAME>_OVERRIDE names used.
    """
    result = {}
    try:
        for path in paths:
            component = path.parent.parent.name
            documents = rendering.load_manifest(
                path, (versions or {}).get(component), overrides
            )
            rendering.pod_specs(documents, str(path))  # Kinds, named by file.
            result[path] = documents
    except common.DeployError as error:
        raise BundleError(str(error)) from None
    return result


def manifest_images(manifests=None, versions=None):
    """Find images in the given manifests, the given versions' components or the catalog.

    Directories under components/ that the catalog does not list are never read.
    Image variables are resolved, so pull, build and bundle see the same names;
    versions as for resolved_manifests. A production build gives the versions
    of the components it builds, which name them: only their images are
    resolved.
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
    for path_documents in resolved_manifests(paths, versions).values():
        documents.extend(path_documents)
    try:
        return rendering.find_images(documents)
    except common.DeployError as error:
        raise BundleError(str(error)) from None


def pull_images(images):
    """Pull registry images into Podman's storage for local development."""
    for image in sorted(set(images)):
        if not is_local(image):
            fetch(image, "podman", "pull", "--policy=always", image)


def copy_images(images, release):
    """Write the release's images/: one OCI layout, with each layer once.

    Every image keeps its image ID and is stored under its name, which the release
    loads it by. Registry images come from the registry itself, never from Podman's
    storage. --preserve-digests stops Skopeo from converting Docker's image format
    to OCI's, which gives another ID and loses a health check.
    """
    system, architecture = rpms.PLATFORM.split("/")
    for image in images:
        # A relative path: Skopeo and Podman end the layout's path at the first colon.
        target = "oci:images:" + image
        if is_local(image):
            run("podman", "push", "--quiet", "--format", "v2s2", image, target,
                cwd=str(release))  # fmt: skip
        else:
            fetch(image, "skopeo", "copy", "--quiet", "--preserve-digests",
                  "--override-os", system, "--override-arch", architecture,
                  "docker://" + image, target, cwd=str(release))  # fmt: skip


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
    """Assemble one release from its compiled descriptor (build number set).

    stage is this invocation's private directory under STAGE. Returns the
    release directory, stage/<product>-<component>-<version>-<build>-<content>, and
    the descriptor with its content ID.
    """
    component = str(descriptor["name"])
    version = descriptor["version"]
    target = stage / component

    directory = ROOT / "components" / component
    # One resolution for the image list and the shipped manifests.
    overrides = set()
    manifests = resolved_manifests(
        sorted((directory / "manifests").glob("*.yaml")),
        {component: version},
        overrides,
    )
    # A leftover export changes a release, so it is named.
    for name in sorted(overrides):
        log.info(f"{component}: image override {name} used")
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
    for dirname in ("scripts", "quadlet"):
        shutil.copytree(ROOT / dirname, target / dirname, ignore=guard)

    (target / "deploy.sh").chmod(0o755)
    for script in (target / "scripts").glob("*.sh"):
        script.chmod(0o755)

    image_dir = target / "images"
    image_dir.mkdir()
    copy_images(images, target)
    (image_dir / "images.txt").write_text("\n".join(images) + "\n", encoding="utf-8")

    # Last: the content ID covers every other file.
    descriptor = dict(descriptor, content=rpms.bundle_content(target, descriptor))
    # The compiled descriptor lets the target work without bundles.yaml.
    (target / "bundle.yaml").write_text(
        yaml.safe_dump(descriptor, sort_keys=False), encoding="utf-8"
    )
    release = stage / catalog.release_name(descriptor)
    target.rename(release)
    return release, descriptor


def checkout_hash():
    """The checkout's HEAD as `git rev-parse --short=8`, when --git-hash is not given.

    At least 8 characters, as the offline copy's scripts write it; Git
    lengthens it only when 8 are ambiguous.
    """
    try:
        result = subprocess.run(  # noqa: UP022 - Python 3.6 lacks capture_output
            ["git", "-C", str(ROOT), "rev-parse", "--short=8", "HEAD"],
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
    """Build the RPMs of the selected catalog components, all of them by default.

    build is the build number of every release built, 1 when it is None
    (an explicit value is always validated, never replaced); versions
    gives {component: version} for any catalog component; a built component
    or a direct dependency of one without it uses its component.yaml
    version, and
    other components need no version and no image variables;
    git_hash defaults to the checkout's HEAD. The whole catalog's structure
    is still validated. Each release is assembled in a private stage and
    wrapped as its RPM in dist/rpm/ (rpms.release_rpm); the tools RPM
    follows, and dist/delivery/ then holds exactly this run's RPMs. Returns
    the release RPMs, in build order.
    """
    # Removed first: after a refused run there is no delivery that looks current.
    rpms.clear_delivery(DIST)
    if not (ROOT / "bundles.yaml").exists():
        raise BundleError(f"Missing {ROOT / 'bundles.yaml'}")
    try:
        # The one default: omitting --build means build 1.
        build = catalog.build_number(1 if build is None else build, "--build")
    except common.DeployError as error:
        raise BundleError(str(error)) from None
    rpms.require_command("rpmbuild", "rpm-build")
    rpms.require_command("skopeo", "skopeo")
    # Validate the whole catalog, and the built components' versions and
    # images, before any output.
    descriptors = catalog.source_descriptors(ROOT, versions, selected)
    # Each built component on its own: one without images, or with an
    # invalid one, stops the build before the first release is assembled.
    for name, descriptor in descriptors.items():
        for image in manifest_images(versions={name: descriptor["version"]}):
            if is_local(image) and shutil.which("podman") is None:
                raise BundleError(
                    f"{name}: image {image!r} is only in Podman's storage on the machine "
                    "that made it, and podman is missing here. Push it to a registry and "
                    "use its name there, or build directly on that machine"
                )
    git_hash = git_hash or checkout_hash()
    if not re.fullmatch(r"[0-9a-f]{4,40}", git_hash):
        raise BundleError(f"Invalid Git hash {git_hash!r}: use lowercase hex digits")
    chosen = [dict(descriptor, build=build) for descriptor in descriptors.values()]
    guard = generated_secret_guard(guarded_directories())
    guard(ROOT, ["scripts", "quadlet"])
    # Local time, as date +"%Y-%m-%dT%T" in the offline environment.
    built_at = time.strftime("%Y-%m-%dT%H:%M:%S")
    STAGE.mkdir(parents=True, exist_ok=True)
    built = []
    # Private to this invocation, so concurrent builds never share a tree.
    with tempfile.TemporaryDirectory(prefix="run-", dir=str(STAGE)) as stage:
        for descriptor in chosen:
            release, finished = build_release(
                descriptor, git_hash, built_at, Path(stage)
            )
            built.append(rpms.release_rpm(release, finished, DIST))
    product = catalog.product_name(ROOT)
    tools = rpms.tools_rpm(product, ROOT, DIST)
    rpms.write_delivery(
        [(path, path.name) for path in built] + [(tools, product + "-tools.rpm")], DIST
    )
    return built


def build_tools():
    """./build-bundle.sh --tools: only the tools RPM, and dist/delivery/ with it."""
    rpms.clear_delivery(DIST)
    rpms.require_command("rpmbuild", "rpm-build")
    product = catalog.product_name(ROOT)
    tools = rpms.tools_rpm(product, ROOT, DIST)
    rpms.write_delivery([(tools, product + "-tools.rpm")], DIST)
    return [tools]


def version_option(value):
    """--version <component>=<version>: the effective version of one component."""
    component, separator, version = value.partition("=")
    if not separator or not component or not version:
        raise argparse.ArgumentTypeError(
            f"expected <component>=<version>, got {value!r}"
        )
    return component, version


USAGE = (
    "./build-bundle.sh [<component> ...] [--build <number>] "
    "[--version <component>=<version> ...] [--git-hash <hash>] [--verbose]\n"
    "       ./build-bundle.sh --tools [--verbose]"
)


def parser():
    """./build-bundle.sh and its options."""
    result = arguments.Parser(
        prog="./build-bundle.sh",
        usage=USAGE,
        description=(
            "Build the components' release RPMs, without components every catalog "
            "component, and the tools RPM; dist/delivery/ then holds exactly "
            "this run's RPMs: deliver it. --tools builds only the tools RPM."
        ),
        allow_abbrev=False,
    )
    result.add_argument(
        "--build",
        metavar="<number>",
        help="the build number of these bundles (default 1); within one version, "
        "a server upgrades to a higher number and refuses a lower one",
    )
    result.add_argument(
        "--version",
        type=version_option,
        action="append",
        default=[],
        metavar="<component>=<version>",
        help="a component's version instead of the version in its "
        "component.yaml; give it for the built components and their dependencies",
    )
    result.add_argument(
        "--git-hash",
        metavar="<hash>",
        help="the Git hash in <component>_version.txt (default: the checkout's HEAD)",
    )
    result.add_argument(
        "--tools",
        action=arguments.Once,
        default=False,
        help="build only the tools RPM (the administrator and runtime commands)",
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
        if args.tools and (args.components or args.build or versions or args.git_hash):
            command.error(
                "--tools takes no components, --build, --version or --git-hash"
            )
    except arguments.UsageError as error:
        if error.code:
            # A refused command leaves no delivery that looks current either;
            # --help changes nothing.
            try:
                rpms.clear_delivery(DIST)
            except rpms.RpmError as clear_error:
                log.error(f"ERROR: {clear_error}")
        return error.code
    output.configure(verbose=args.verbose)
    try:
        if args.tools:
            build_tools()
        else:
            build(args.components, args.build, versions, args.git_hash)
    except (
        OSError,
        BundleError,
        rpms.RpmError,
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
