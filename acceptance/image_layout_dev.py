#!/usr/bin/env python3
"""Compare ways to carry several images in one RPM, built by a restricted container.

Runs on DEV in the order of ACTIONS, from the checkout, with one work directory:

    python3 acceptance/image_layout_dev.py prepare|publish|build|failures|cleanup DIRECTORY

`job` is the same file inside the builder container. It uses only the standard
library there, and the container has neither the checkout nor an engine.

The layouts, each in images/ beside images.txt:

- podman: one Docker archive, `podman save -m` on DEV. What the product shipped before.
- skopeo: one Docker archive per image, 1.tar for the first line of images.txt.
- oci: one OCI layout with all images, written by Skopeo.

Nothing here is product code, and nothing in the product uses it.
"""

import argparse
import base64
import hashlib
import json
import os
import re
import secrets
import shutil
import subprocess
import sys
import tarfile
import threading
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
LAYOUTS = ("podman", "skopeo", "oci")
PLATFORM = "linux/amd64"

REGISTRY = "registry.lab.test"
TEAM = REGISTRY + "/docker-prod/team/"
SERVER = "docker.io/library/registry:3.0.0"
NETWORK = CONTAINER = "image-layout-registry"
BUILDER = "localhost/image-layout-builder:1"
USER = "lab-builder"
CONTAINERFILE = """FROM docker.io/library/oraclelinux:9
RUN dnf -y -q --setopt=install_weak_deps=False install skopeo rpm-build && dnf clean all
"""

# Several .NET services and an init container on one base: the case where one
# archive per image repeats the most. app.bin stands for the published application;
# random bytes, so no compression makes it smaller.
BASE = "mcr.microsoft.com/dotnet/aspnet:8.0"
SYNTHETIC = "synthetic"
SERVICES = ("api", "worker", "reports", "web", "migrate")
APPLICATION_BYTES = 20_000_000
# One image in Docker's format, with what OCI's format cannot hold; the others are OCI.
DOCKER_SERVICE = "api"
HEALTHCHECK = "test -s /opt/id.txt"
DOCKER_MANIFEST = "application/vnd.docker.distribution.manifest.v2+json"
OCI_MANIFEST = "application/vnd.oci.image.manifest.v1+json"
FOREIGN = TEAM + "foreign:1"  # another architecture, without an image index

MIB = 1 << 20
OUT = Path("/out")  # the work directory's out/ in the builder
LOGIN = "/run/login/config.json"
CA = "/run/ca/ca.crt"
SKOPEO = ("skopeo", "copy", "-q", "--src-authfile", LOGIN, "--src-cert-dir", "/run/ca")

# As rpms.py: the payload, and the files byte for byte.
SPEC = """%global _binary_payload w3.zstdio
%global debug_package %{{nil}}
%global __os_install_post %{{nil}}
%global _build_id_links none
Name: {name}
Version: 1
Release: 1
Summary: Image layout experiment
License: none
BuildArch: noarch
AutoReqProv: no
%description
%install
mkdir -p %{{buildroot}}/var/lib/image-layout
cp -a {source} %{{buildroot}}/var/lib/image-layout/{name}
%files
%defattr(-,root,root,-)
/var/lib/image-layout/{name}
"""


class LayoutError(Exception):
    """A failed step, without a traceback."""


def require(condition, message):
    if not condition:
        raise LayoutError(message)


def command(*arguments, **options):
    """Run a command; its output is indented, so the harness reads no Error: in it."""
    arguments = list(map(str, arguments))
    print("+ " + " ".join(arguments), flush=True)
    result = subprocess.run(
        arguments, capture_output=True, text=True, check=False, **options
    )
    for line in (result.stdout + result.stderr).splitlines():
        print("| " + line, flush=True)
    require(result.returncode == 0, f"{arguments[0]} exited {result.returncode}")
    return result.stdout


# ---------------------------------------------------------------- in the builder


def read_json(archive, name):
    return json.load(archive.extractfile(name))


def found_images(directory):
    """Every image in a layout's directory: its name, ID, configuration and manifest type
    (an OCI layout's only), and a file that it needs and that loads after other images'."""
    found = []
    if (directory / "index.json").is_file():
        blobs = directory / "blobs/sha256"
        for entry in json.loads((directory / "index.json").read_text())["manifests"]:
            manifest = json.loads((blobs / entry["digest"].split(":")[1]).read_text())
            image = manifest["config"]["digest"].split(":")[1]
            found.append({
                "name": entry["annotations"]["org.opencontainers.image.ref.name"],
                "id": image,
                "config": json.loads((blobs / image).read_text()),
                "manifest": entry["mediaType"],
                # The top layer: here it holds the image's own files, not the base's.
                "file": "blobs/sha256/" + manifest["layers"][-1]["digest"].split(":")[1],
            })  # fmt: skip
        return found
    for path in sorted(directory.glob("*.tar")):
        with tarfile.open(path) as archive:
            for entry in read_json(archive, "manifest.json"):
                config = read_json(archive, entry["Config"])
                for name in entry["RepoTags"] or [f"{path.name} without a name"]:
                    found.append({"name": name, "id": entry["Config"][: -len(".json")],
                                  "config": config, "manifest": None, "file": path.name})  # fmt: skip
    return found


def check_images(directory, images):
    """{name: image}, when the directory holds exactly these images for PLATFORM."""
    found = found_images(directory)
    names = sorted(image["name"] for image in found)
    require(names == sorted(images), f"expected {sorted(images)}, found {names}")
    for image in found:
        platform = "{os}/{architecture}".format(**image["config"])
        require(
            platform == PLATFORM, f"{image['name']} is for {platform}, not {PLATFORM}"
        )
    return {image["name"]: image for image in found}


def transfer(layout, images, directory):
    """Copy the images from the registry into the layout's files."""
    if layout == "skopeo":
        for number, image in enumerate(images, 1):
            command(
                *SKOPEO,
                "docker://" + image,
                f"docker-archive:{directory}/{number}.tar:{image}",
            )
    elif layout == "oci":
        for image in images:
            # Without --preserve-digests Skopeo converts an image in Docker's format
            # to OCI's: another image ID, and a HEALTHCHECK is lost without a message.
            source, target = "docker://" + image, f"oci:{directory}:{image}"
            command(*SKOPEO, "--preserve-digests", source, target)


def check_restrictions():
    """Prove what the builder cannot do, and that it reaches the registry."""
    status = Path("/proc/self/status").read_text()
    require(os.getuid() != 0, "the builder runs as root")
    require(
        re.search(r"^CapEff:\s+0+$", status, re.MULTILINE),
        "the builder has capabilities",
    )
    require(
        re.search(r"^NoNewPrivs:\s+1$", status, re.MULTILINE), "NoNewPrivs is not set"
    )
    for name in ("podman", "docker", "buildah"):
        require(not shutil.which(name), f"{name} is in the builder")
    for path in ("/run/podman", "/var/run/docker.sock", "/var/lib/containers/storage"):
        require(not os.path.exists(path), f"{path} is in the builder")
    try:
        (Path("/") / "probe").write_text("")
    except OSError:
        pass
    else:
        raise LayoutError("the builder's root is writable")
    probe = ["curl", "-sS", "-m", "5", "-o", "/dev/null", "-w", "%{http_code}"]
    outside = subprocess.run([*probe, "https://registry-1.docker.io/v2/"], check=False,
                             capture_output=True)  # fmt: skip
    require(
        outside.returncode in (6, 7, 28), f"internet: curl exited {outside.returncode}"
    )
    inside = command(*probe, "--cacert", CA, f"https://{REGISTRY}/v2/")
    require(inside == "401", f"the registry answered {inside} without a login")
    print(
        "PASS: not root, no capabilities, no engine, no internet; the registry needs a login"
    )


def job(layout, component, images):
    """Fetch, check and pack one component; only a complete RPM is delivered."""
    name = f"image-layout-{layout}-{component}"
    work = OUT / "work" / name
    shutil.rmtree(work, ignore_errors=True)
    (work / "images").mkdir(parents=True)
    images = sorted(set(images))
    started = time.monotonic()
    if layout == "podman":
        os.replace(OUT / f"podman/{component}.tar", work / "images/images.tar")
    else:
        transfer(layout, images, work / "images")
    seconds = time.monotonic() - started
    found = check_images(work / "images", images)
    files = sum(p.stat().st_size for p in (work / "images").rglob("*") if p.is_file())
    (work / "images/images.txt").write_text("\n".join(images) + "\n")
    command("chmod", "-R", "a+rX", work / "images")
    spec = work / (name + ".spec")
    spec.write_text(SPEC.format(name=name, source=work / "images"))
    command("rpmbuild", "-bb", "--quiet", "--define", f"_topdir {work}/rpmbuild",
            "--define", "_tmppath " + os.environ["TMPDIR"], spec)  # fmt: skip
    (rpm,) = (work / "rpmbuild/RPMS").rglob("*.rpm")
    result = {
        "layout": layout,
        "component": component,
        "images": {name: image["id"] for name, image in found.items()},
        "manifests": {name: image["manifest"] for name, image in found.items()},
        "healthchecks": {
            name: image["config"]["config"]["Healthcheck"]["Test"]
            for name, image in found.items()
            if "Healthcheck" in image["config"].get("config", {})
        },
        "last_file": found[max(found)]["file"],
        "fetch_seconds": round(seconds, 1),
        "files_mib": round(files / MIB),
        "rpm_mib": round(rpm.stat().st_size / MIB, 1),
    }
    os.replace(rpm, OUT / f"delivery/{name}.rpm")
    shutil.rmtree(work)
    print("RESULT " + json.dumps(result), flush=True)


# ------------------------------------------------------------------------ on DEV


def builder(directory, *arguments, network=NETWORK, login="login", ca="ca"):
    """The one way the builder is started: same image, entry point and limits."""
    return [
        "podman", "run", "--rm", "--network", network, "--userns=keep-id",
        "--cap-drop=all", "--security-opt=no-new-privileges", "--read-only",
        "--tmpfs=/tmp", "-e", "HOME=/tmp", "-e", f"TMPDIR={OUT}/tmp",
        "-v", f"{directory}/out:{OUT}:z",
        "-v", f"{directory}/private/{login}:{os.path.dirname(LOGIN)}:ro,z",
        "-v", f"{directory}/private/{ca}:{os.path.dirname(CA)}:ro,z",
        "-v", f"{directory}/program:/program:ro,z",
        BUILDER, *arguments,
    ]  # fmt: skip


def run_job(directory, layout, component, images, **options):
    return builder(directory, "python3", "-I", "-B", "/program/job.py", "job",
                   layout, component, *images, **options)  # fmt: skip


def registry_name(image):
    """The image's name in the lab registry: a path with several parts."""
    return TEAM + image.rsplit("/", 1)[1]


def components(directory):
    return json.loads((directory / "components.json").read_text())


def demo_components():
    """{component: images} of the demo catalog, init containers included."""
    sys.path.insert(0, str(ROOT))
    import bundle
    from deployment import catalog

    return {
        name: bundle.manifest_images(ROOT / "components" / name / "manifests")
        for name in catalog.load_catalog(ROOT)
    }


def certificates(private):
    """A lab CA and a certificate for the registry's name, signed by it."""
    (private / "ca").mkdir()
    (private / "other-ca").mkdir()
    (private / "tls").mkdir()
    for name in ("ca", "other-ca"):
        command("openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-days", "1",
                "-subj", "/CN=Lab " + name, "-addext", "keyUsage=critical,keyCertSign",
                "-keyout", private / (name + ".key"), "-out", private / name / "ca.crt")  # fmt: skip
    command("openssl", "req", "-newkey", "rsa:2048", "-nodes", "-subj", "/CN=" + REGISTRY,
            "-keyout", private / "tls/server.key", "-out", private / "server.csr")  # fmt: skip
    (private / "san").write_text("subjectAltName=DNS:" + REGISTRY + "\n")
    command("openssl", "x509", "-req", "-in", private / "server.csr", "-days", "1",
            "-CA", private / "ca/ca.crt", "-CAkey", private / "ca.key", "-CAcreateserial",
            "-extfile", private / "san", "-out", private / "tls/server.crt")  # fmt: skip


def logins(private):
    """Registry accounts: the right password, a wrong one and none at all."""
    # Python 3.9 on DEV has it; the controller's Python may not.
    import crypt  # pyright: ignore[reportMissingImports]

    password = secrets.token_hex(16)
    hashed = crypt.crypt(password, crypt.mksalt(crypt.METHOD_BLOWFISH))
    (private / "tls/htpasswd").write_text(f"{USER}:{hashed}\n")
    for name, value in (
        ("login", password),
        ("wrong-login", "wrong"),
        ("no-login", None),
    ):
        entry = {}
        if value is not None:
            token = base64.b64encode(f"{USER}:{value}".encode()).decode()
            entry = {REGISTRY: {"auth": token}}
        (private / name).mkdir()
        (private / name / "config.json").write_text(json.dumps({"auths": entry}))


def prepare(directory):
    """Build the builder and every image, and start the private registry."""
    private = directory / "private"
    for name in (
        "out/tmp",
        "out/work",
        "out/delivery",
        "out/podman",
        "program",
        "context",
    ):
        (directory / name).mkdir(parents=True)
    private.mkdir(mode=0o700)
    shutil.copy2(__file__, directory / "program/job.py")
    certificates(private)
    logins(private)
    context = directory / "context"
    (context / "Containerfile").write_text(CONTAINERFILE)
    command("podman", "build", "-q", "-t", BUILDER, context)
    command("podman", "run", "--rm", BUILDER, "sh", "-c",
            "cat /etc/oracle-release; rpm -q skopeo rpm-build")  # fmt: skip
    command("podman", "image", "inspect", "-f", "builder {{.Id}}", BUILDER)
    wanted = demo_components()
    wanted[SYNTHETIC] = []
    for service in SERVICES:
        # The application differs in every image; id.txt is what PROD reads.
        (context / "app.bin").write_bytes(os.urandom(APPLICATION_BYTES))
        (context / "id.txt").write_text(f"content of {service}\n")
        recipe, form = f"FROM {BASE}\nCOPY id.txt app.bin /opt/\n", "oci"
        if service == DOCKER_SERVICE:
            recipe, form = f"{recipe}HEALTHCHECK CMD {HEALTHCHECK}\n", "docker"
        (context / "Containerfile").write_text(recipe)
        image = f"localhost/{service}:1.2.3"
        command("podman", "build", "-q", "--format", form, "-t", image, context)
        wanted[SYNTHETIC].append(image)
    named = {}
    for component, images in wanted.items():
        named[component] = sorted(map(registry_name, images))
        for image in images:
            command("podman", "tag", image, registry_name(image))
    (directory / "components.json").write_text(json.dumps(named))
    command("podman", "network", "create", "--internal", NETWORK)
    command("podman", "run", "-d", "-q", "--name", CONTAINER, "--network", NETWORK,
            "--network-alias", REGISTRY, "-v", f"{private}/tls:/tls:ro,z",
            "-e", "REGISTRY_HTTP_ADDR=:443", "-e", "REGISTRY_HTTP_TLS_CERTIFICATE=/tls/server.crt",
            "-e", "REGISTRY_HTTP_TLS_KEY=/tls/server.key", "-e", "REGISTRY_AUTH=htpasswd",
            "-e", "REGISTRY_AUTH_HTPASSWD_REALM=lab", "-e", "REGISTRY_AUTH_HTPASSWD_PATH=/tls/htpasswd",
            "-e", "OTEL_TRACES_EXPORTER=none", SERVER)  # fmt: skip


def publish(directory):
    """Push every image, as an application pipeline would before the build."""
    seed = directory / "out/seed"
    seed.mkdir()
    images = sorted(
        {image for group in components(directory).values() for image in group}
    )
    command(
        "podman", "pull", "-q", "--arch", "arm64", "docker.io/library/busybox:1.37.0"
    )
    command("podman", "tag", "docker.io/library/busybox:1.37.0", FOREIGN)
    for image in [*images, FOREIGN]:
        # Each in its own format, as its pipeline would have pushed it.
        kind = command("podman", "image", "inspect", "-f", "{{.ManifestType}}", image)
        form = "docker-archive" if kind.strip() == DOCKER_MANIFEST else "oci-archive"
        command(
            "podman", "save", "-q", "--format", form, "-o", seed / "image.tar", image
        )
        command(*builder(directory, "skopeo", "copy", "-q", "--retry-times", "5",
                         "--dest-authfile", LOGIN, "--dest-cert-dir", "/run/ca",
                         f"{form}:{OUT}/seed/image.tar", "docker://" + image))  # fmt: skip
        (seed / "image.tar").unlink()
    shutil.rmtree(seed)
    command(
        *builder(directory, "python3", "-I", "-B", "/program/job.py", "restrictions")
    )


MEASURED = (
    "layout",
    "component",
    "fetch_seconds",
    "files_mib",
    "rpm_mib",
    "highest_use_mib",
)


class LowestFree:
    """The least free space on a directory's disk while a block runs, in MiB used."""

    def __init__(self, directory):
        self.directory, self.stop = directory, threading.Event()
        self.before = self.lowest = self.free()
        self.thread = threading.Thread(target=self.watch, daemon=True)

    def free(self):
        return shutil.disk_usage(self.directory).free

    def watch(self):
        while not self.stop.wait(0.05):
            self.lowest = min(self.lowest, self.free())

    def __enter__(self):
        self.thread.start()
        return self

    def __exit__(self, *_):
        self.stop.set()
        self.thread.join()

    def used(self):
        return round((self.before - self.lowest) / MIB)


def read_requests(since):
    """{(repository, manifests|blobs)} the registry served since that moment."""
    result = subprocess.run(["podman", "logs", "--since", since, CONTAINER], check=True,
                            stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)  # fmt: skip
    return served(result.stdout)


def served(log):
    """Successful GETs in the registry's access lines."""
    return set(
        re.findall(r'"GET /v2/(\S+)/(manifests|blobs)/\S+ HTTP/[0-9.]+" 200 ', log)
    )


def growth(results):
    """What each layout costs beside the one archive, per component and for all of them."""
    sizes = {}
    for result in results:
        sizes.setdefault(result["component"], {})[result["layout"]] = result["rpm_mib"]
    demo = [row for name, row in sizes.items() if name != SYNTHETIC]
    sizes["all demo components"] = {n: sum(row[n] for row in demo) for n in LAYOUTS}
    sizes["whole delivery"] = {
        n: sum(row[n] for row in [*demo, sizes[SYNTHETIC]]) for n in LAYOUTS
    }
    return {
        name: {
            layout: {
                "rpm_mib": round(row[layout], 1),
                "more_mib": round(row[layout] - row["podman"], 1),
                "more_percent": round(100 * (row[layout] / row["podman"] - 1)),
            }
            for layout in LAYOUTS
        }
        for name, row in sizes.items()
    }


def layers(images):
    """Distinct and repeated uncompressed layer sizes of a component, from DEV's storage."""
    seen = {}
    for image in images:
        data = json.loads(subprocess.run(["podman", "image", "inspect", image], check=True,
                                         stdout=subprocess.PIPE, text=True).stdout)[0]  # fmt: skip
        history = json.loads(subprocess.run(["podman", "image", "history", "--format", "json", image],
                                            check=True, stdout=subprocess.PIPE, text=True).stdout)  # fmt: skip
        sizes = [row["size"] for row in reversed(history) if row["size"]]
        for digest, size in zip(data["RootFS"]["Layers"], sizes):
            seen.setdefault(digest, [size, 0])[1] += 1
    return {
        "images": len(images),
        "layers_mib": round(sum(size for size, _ in seen.values()) / MIB),
        "shared_layers_mib": round(
            sum(size for size, count in seen.values() if count > 1) / MIB
        ),
    }


def check_synthetic(results):
    """The health check is in every layout, and both manifest types in the OCI layout."""
    docker = registry_name(f"localhost/{DOCKER_SERVICE}:1.2.3")
    for result in results:
        require(
            result["healthchecks"] == {docker: ["CMD-SHELL", HEALTHCHECK]},
            f"{result['layout']}: health checks {result['healthchecks']}",
        )
    (oci,) = [r["manifests"] for r in results if r["layout"] == "oci"]
    wanted = {n: DOCKER_MANIFEST if n == docker else OCI_MANIFEST for n in oci}
    require(oci == wanted, f"the OCI layout's manifests are {oci}")
    print(
        "PASS: the health check in every layout; Docker and OCI manifests kept as they were"
    )


def build(directory):
    """Every component in every layout, each by a fresh builder container."""
    results, names = [], components(directory)
    since = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
    for component, images in names.items():
        for layout in LAYOUTS:
            with LowestFree(directory) as disk:
                saved = 0.0
                if layout == "podman":
                    started = time.monotonic()
                    command("podman", "save", "-q", "-m", "-o",
                            directory / f"out/podman/{component}.tar", *images)  # fmt: skip
                    saved = time.monotonic() - started
                output = command(*run_job(directory, layout, component, images))
            (line,) = [row for row in output.splitlines() if row.startswith("RESULT ")]
            result = json.loads(line[len("RESULT ") :])
            result["fetch_seconds"] = round(result["fetch_seconds"] + saved, 1)
            result["highest_use_mib"] = disk.used()
            results.append(result)
        first, *others = [r["images"] for r in results if r["component"] == component]
        require(
            all(other == first for other in others),
            f"{component}: the layouts hold different images",
        )
    requests = read_requests(since)
    for image in {image for group in names.values() for image in group}:
        repository = image[len(REGISTRY) + 1 :].rsplit(":", 1)[0]
        for kind in ("manifests", "blobs"):
            require(
                (repository, kind) in requests,
                f"the registry served no {kind} of {repository}",
            )
    print("PASS: the registry served manifests and blobs of every image")
    synthetic = [r for r in results if r["component"] == SYNTHETIC]
    check_synthetic(synthetic)
    expected = {
        "images": synthetic[0]["images"],
        "last_files": {r["layout"]: r["last_file"] for r in synthetic},
    }
    (directory / "expected.json").write_text(json.dumps(expected))
    no_secrets(directory, "\n".join(map(str, results)))
    print("LAYOUTS " + json.dumps({
        "components": {name: layers(images) for name, images in names.items()},
        "growth": growth(results),
        "jobs": [{k: r[k] for k in MEASURED} for r in results],
    }))  # fmt: skip


def no_secrets(directory, text):
    """The password is in no output and in no file the jobs left."""
    token = json.loads((directory / "private/login/config.json").read_text())
    token = token["auths"][REGISTRY]["auth"]
    password = base64.b64decode(token).decode().split(":", 1)[1]
    for path in (directory / "out").rglob("*"):
        if path.is_file() and path.suffix != ".rpm":
            text += path.read_text(errors="replace")
    require(token not in text and password not in text, "the registry password leaked")


def failures(directory):
    """Each failure stops the job with a reason and delivers nothing."""
    good = components(directory)[SYNTHETIC][:2]
    cases = (
        ("no login", good, {"login": "no-login"}, "authentication required"),
        ("wrong password", good, {"login": "wrong-login"}, "authentication required"),
        ("unknown CA", good, {"ca": "other-ca"}, "certificate"),
        ("missing tag", [good[0], good[1] + "-missing"], {}, "manifest unknown"),
        (
            "wrong architecture",
            [good[0], FOREIGN],
            {},
            f"{FOREIGN} is for linux/arm64, not {PLATFORM}",
        ),
        ("stopped registry", good, {}, "dial tcp"),
    )
    delivered = delivery(directory)
    for title, images, options, reason in cases:
        if title == "stopped registry":
            command("podman", "stop", "-t", "2", CONTAINER)
        for layout in ("skopeo", "oci"):
            arguments = run_job(directory, layout, "failure", images, **options)
            result = subprocess.run(arguments, check=False, text=True,
                                    stdout=subprocess.PIPE, stderr=subprocess.STDOUT)  # fmt: skip
            for line in result.stdout.splitlines():
                print("| " + line)
            no_secrets(directory, result.stdout)
            require(
                result.returncode == 1, f"{title}, {layout}: exit {result.returncode}"
            )
            require(
                reason in result.stdout, f"{title}, {layout}: not the reason {reason!r}"
            )
            require(
                delivery(directory) == delivered,
                f"{title}, {layout}: the delivery changed",
            )
            print(f"PASS: {title}, {layout}: stopped, nothing delivered", flush=True)


def delivery(directory):
    """{name: SHA256} of the delivered RPMs."""
    found = {}
    for path in sorted((directory / "out/delivery").iterdir()):
        digest = hashlib.sha256()
        with path.open("rb") as stream:
            for chunk in iter(lambda: stream.read(MIB), b""):
                digest.update(chunk)
        found[path.name] = digest.hexdigest()
    return found


def cleanup(directory):
    """Remove the registry, its network, the login and the certificates; repeatable."""
    command("podman", "rm", "--force", "--ignore", "--volumes", "-t", "2", CONTAINER)
    command("podman", "network", "rm", "--force", NETWORK)
    shutil.rmtree(directory / "private", ignore_errors=True)
    require(not (directory / "private").exists(), "the private files remain")


ACTIONS = {
    "prepare": prepare,
    "publish": publish,
    "build": build,
    "failures": failures,
    "cleanup": cleanup,
}


def main():
    parser = argparse.ArgumentParser(description=(__doc__ or "").splitlines()[0])
    commands = parser.add_subparsers(dest="action", required=True)
    for action in ACTIONS:
        commands.add_parser(action).add_argument("directory", type=Path)
    commands.add_parser("restrictions")
    inside = commands.add_parser("job")
    inside.add_argument("layout", choices=LAYOUTS)
    inside.add_argument("component")
    inside.add_argument("images", nargs="+")
    arguments = parser.parse_args()
    if arguments.action == "job":
        job(arguments.layout, arguments.component, arguments.images)
    elif arguments.action == "restrictions":
        check_restrictions()
    else:
        ACTIONS[arguments.action](arguments.directory.absolute())


if __name__ == "__main__":
    os.umask(0o077)
    try:
        main()
    except (LayoutError, OSError, ValueError, KeyError) as error:
        raise SystemExit(f"FAIL: {error}") from None
