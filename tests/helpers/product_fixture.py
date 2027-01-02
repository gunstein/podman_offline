"""Write a self-contained source product and drive it through the real lifecycle.

A product here is only YAML and component files: a catalog in bundles.yaml and
one directory per component. No generic Python or shell file is changed to
add, rename or remove a component, which is what these tests demonstrate.
Podman/systemd are recorded instead of run; everything else is real.
"""

import hashlib
import json
import os
import re
import shutil
import subprocess
import tarfile
import tempfile
import warnings
from pathlib import Path
from unittest import mock

import bundle
import yaml
from deployment import common, deploy

from helpers.deploy_fixture import REAL_RUN, DeployFixture
from helpers.release_names import without_content
from helpers.version_fixture import write_version

REPO = Path(__file__).resolve().parents[2]
PEM = "-----BEGIN CERTIFICATE-----\nY2VydA==\n-----END CERTIFICATE-----\n"


def pod(name, image, volumes=(), env=None, **spec):
    """A minimal Pod with one container mounting the named claims or secrets."""
    container = {"name": "main", "image": image, "imagePullPolicy": "Never"}
    if env:
        container["env"] = [{"name": key, "value": value} for key, value in env.items()]
    pod_volumes = []
    for volume in volumes:
        kind, claim = volume.split(":", 1)
        source = (
            {"persistentVolumeClaim": {"claimName": claim}}
            if kind == "pvc"
            else {"secret": {"secretName": claim}}
        )
        pod_volumes.append(dict(name=claim, **source))
    container["volumeMounts"] = [
        {"name": volume["name"], "mountPath": "/mnt/" + volume["name"]}
        for volume in pod_volumes
    ]
    body = dict(spec, containers=[container], volumes=pod_volumes)
    return {
        "apiVersion": "v1",
        "kind": "Pod",
        "metadata": {"name": name},
        "spec": body,
    }


def postgres(component):
    """A PostgreSQL Pod using the supported password/data mount layout."""
    return {
        "apiVersion": "v1",
        "kind": "Pod",
        "metadata": {"name": component + "-postgres"},
        "spec": {
            "containers": [
                {
                    "name": "db",
                    "image": "localhost/postgres:17",
                    "imagePullPolicy": "Never",
                    "env": [
                        {"name": "POSTGRES_USER", "value": "@@DB_USER@@"},
                        {
                            "name": "POSTGRES_PASSWORD_FILE",
                            "value": "/run/secrets/database/password",
                        },
                    ],
                    "volumeMounts": [
                        {"name": "data", "mountPath": "/var/lib/postgresql/data"},
                        {"name": "password", "mountPath": "/run/secrets/database"},
                    ],
                }
            ],
            "volumes": [
                {
                    "name": "data",
                    "persistentVolumeClaim": {"claimName": component + "-data"},
                },
                {
                    "name": "password",
                    "secret": {
                        "secretName": component + "-database-password",
                        "items": [{"key": "password", "path": "password"}],
                    },
                },
            ],
        },
    }


def claim(name):
    return {
        "apiVersion": "v1",
        "kind": "PersistentVolumeClaim",
        "metadata": {"name": name},
        "spec": {"accessModes": ["ReadWriteOnce"]},
    }


def route(component, path, upstream):
    return (
        f"location {path}/ {{\n"
        f"    set ${component.replace('-', '_')}_upstream {upstream};\n"
        f"    proxy_pass http://${component.replace('-', '_')}_upstream;\n"
        "}\n"
    )


# An app receives its client.yaml id and base_path through ENVIRONMENT.
CLIENT_ENVIRONMENT = {"APP_ID": "@@CLIENT_ID@@", "BASE_PATH": "@@CLIENT_BASE_PATH@@"}


def client(client_id, base_path):
    return {
        "id": client_id,
        "base_path": base_path,
        "scopes": ["openid", "profile", client_id],
        "certificate": "credentials/client/client.crt",
    }


# A product with none of the demo component names. orders and inventory are
# two independent apps; their OIDC client IDs and base paths are application
# settings, not component IDs. "role" names the catalog's gateway/identity.
RENAMED = {
    "gateway": {
        "role": "gateway",
        "defaults": {"PUBLIC_ORIGIN": "https://shop.test:9443", "HTTPS_PORT": 9443},
        "manifests": [
            pod(
                "gateway-proxy",
                "localhost/gateway:1",
                ["pvc:gateway-routes"],
                {"PORT": "@@HTTPS_PORT@@"},
                hostname="@@PUBLIC_HOSTNAME@@",
            )
        ],
    },
    "login-service": {
        "role": "identity",
        "manifests": [
            pod(
                "login-service-server",
                "localhost/login:1",
                ["pvc:login-service-clients"],
                {"ISSUER": "@@PUBLIC_ORIGIN@@"},
            )
        ],
        "route": route("login-service", "/login", "login-service-server:8080"),
    },
    "orders": {
        "defaults": {
            "DB_USER": "orders",
            "SECRET_FILES": {
                "orders-database-password": [
                    {"path": "credentials/database", "generate": ["password"]}
                ],
                "orders-client": [{"path": "credentials/client"}],
            },
        },
        "manifests": [
            claim("orders-data"),
            postgres("orders"),
            pod(
                "orders-web",
                "localhost/shop-app:1",
                ["secret:orders-client", "secret:orders-database-password"],
            ),
        ],
        "env": {"main": CLIENT_ENVIRONMENT},
        "route": route("orders", "/orders", "orders-web:8000"),
        "client": client("orders-web", "/orders"),
        "credentials": {"credentials/client/client.crt": PEM},
    },
    "inventory": {
        "defaults": {
            "SECRET_FILES": {"inventory-client": [{"path": "credentials/client"}]}
        },
        "manifests": [
            pod(
                "inventory-web",
                "localhost/shop-app:1",
                ["secret:inventory-client"],
            )
        ],
        "env": {"main": CLIENT_ENVIRONMENT},
        "route": route("inventory", "/stock", "inventory-web:8000"),
        "client": client("inventory", "/stock"),
        "credentials": {"credentials/client/client.crt": PEM},
    },
    "manual": {
        "manifests": [pod("manual-web", "registry.example.test/team/manual:2")],
        "route": route("manual", "/manual", "manual-web:8080"),
    },
}

# One worker with no gateway, Identity, public URL, database, certificates,
# config files or apps directory.
WORKER = {
    "worker": {
        "manifests": [pod("worker-job", "registry.example.test/team/worker:1")],
    }
}

DEMO_NAMES = ("platform", "identity", "app1", "app2", "help")


def write_image(layout, name, identity, platform="linux/amd64"):
    """Add one image to an OCI layout, as Skopeo and podman push write it.

    Images of one identity are the same image; the layers' own files are left out.
    """

    def blob(value):
        data = json.dumps(value).encode()
        digest = hashlib.sha256(data).hexdigest()
        path = layout / "blobs/sha256" / digest
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
        return "sha256:" + digest

    system, architecture = platform.split("/")
    config = {"os": system, "architecture": architecture, "rootfs": identity}
    manifest = blob({"config": {"digest": blob(config)}})
    index = layout / "index.json"
    entries = json.loads(index.read_text())["manifests"] if index.exists() else []
    names = {"org.opencontainers.image.ref.name": name}
    entries.append({"digest": manifest, "annotations": names})
    index.write_text(json.dumps({"manifests": entries}))


def copied_image(arguments):
    """The image a build command copies into a release's layout, or None."""
    if arguments[:2] not in (["podman", "push"], ["skopeo", "copy"]):
        return None
    transport, layout, image = arguments[-1].split(":", 2)
    assert (transport, layout) == ("oci", "images"), arguments
    return image


def stand_in_rpmbuild(arguments):
    """What rpmbuild -bb writes, without rpmbuild: the RPM is a tar of its tree.

    The spec's first `cp -a <source>` names the tree: a release directory, or
    a file of the tools tree, whose directory is then the tree. Product tests
    read the release from it (build_and_unpack); tests/platform_tests/test_rpms.py
    runs the real rpmbuild.
    """
    spec = Path(arguments[-1]).read_text()
    topdir = next(a for a in arguments if a.startswith("_topdir "))[len("_topdir ") :]
    fields = dict(re.findall(r"^(Name|Version|Release): (\S+)$", spec, re.MULTILINE))
    copy = re.search(r"^cp -a (\S+) ", spec, re.MULTILINE)
    assert copy is not None, spec
    source = Path(copy[1])
    tree = (
        source if source.is_dir() and fields["Name"] == source.name else source.parent
    )
    rpm = Path(
        topdir, "RPMS/noarch", "{Name}-{Version}-{Release}.noarch.rpm".format(**fields)
    )
    rpm.parent.mkdir(parents=True, exist_ok=True)
    with tarfile.open(str(rpm), "w") as archive:
        archive.add(str(tree), arcname=tree.name)


class ProductFixture(DeployFixture):
    """A source checkout, its dist/ output, unpacked releases and a target home."""

    def setUp(self):
        super().setUp()
        self.source = self.root / "source"
        self.releases = self.root / "releases"
        self.product_name = "myproduct"  # product: in the generated bundles.yaml
        self.volumes = set()
        # Pod name -> its networks, as `podman pod ps --format json` lists them.
        self.pods = {}
        # image -> its content, which gives its ID; a test may change one.
        self.image_ids = {}
        self.process.side_effect = self.host_command
        temporary_directory = tempfile.TemporaryDirectory

        def staging(*args, **kwargs):
            if kwargs.get("dir") == "/run/user/1000":
                kwargs["dir"] = str(self.root)
            return temporary_directory(*args, **kwargs)

        self.stack.enter_context(
            mock.patch.object(tempfile, "TemporaryDirectory", side_effect=staging)
        )
        # The build's check of its commands finds these last on PATH: the real ones
        # come first where they are installed (test_rpms.py runs rpmbuild).
        bin_directory = self.root / "stand-in-bin"
        bin_directory.mkdir()
        for name in ("podman", "rpmbuild", "skopeo"):
            (bin_directory / name).write_text("#!/bin/sh\nexit 1\n")
            (bin_directory / name).chmod(0o755)
        path = os.environ.get("PATH", "") + os.pathsep + str(bin_directory)
        self.stack.enter_context(mock.patch.dict(os.environ, PATH=path))

    def host_command(self, arguments, **kwargs):
        """Record Podman/systemd; images go into the layout, volumes and pods come from self."""
        args = list(map(str, arguments))
        if args[0] == "openssl":  # Reads and writes only the fixture's files.
            return REAL_RUN(arguments, **kwargs)
        status = 0
        image = copied_image(args)
        if image:
            layout = Path(kwargs["cwd"], "images")
            write_image(layout, image, self.image_ids.get(image, image))
        elif args[:3] == ["podman", "volume", "exists"]:
            status = 0 if args[-1] in self.volumes else 1
        elif args[:3] == ["podman", "volume", "ls"]:
            return subprocess.CompletedProcess(args, 0, "\n".join(self.volumes), "")
        elif args[:3] == ["systemctl", "--user", "show"]:
            return subprocess.CompletedProcess(args, 0, "ActiveState=inactive\n", "")
        elif args == ["podman", "pod", "ps", "--format", "{{.Name}}"]:
            return subprocess.CompletedProcess(args, 0, "\n".join(self.pods), "")
        elif args[:3] == ["podman", "pod", "ps"]:
            listing = [
                {"Name": name, "Networks": networks}
                for name, networks in self.pods.items()
            ]
            return subprocess.CompletedProcess(
                args, 0, json.dumps(listing).encode(), b""
            )
        elif args[:1] == ["rpmbuild"]:
            stand_in_rpmbuild(args)
        return subprocess.CompletedProcess(args, status, b"", b"")

    def commands(self):
        return [list(map(str, call[0][0])) for call in self.process.call_args_list]

    def restarts(self):
        return [
            args[-1][len(self.product_name + "-") : -len(".service")]
            for args in self.commands()
            if args[:3] == ["systemctl", "--user", "restart"]
        ]

    def use_root(self, root):
        """Point the deploy package at a source checkout or an unpacked release."""
        common.ROOT = root
        common.BUILD = root / "build"
        common.QUADLET_TEMPLATE = root / "quadlet/template.kube"
        bundle.ROOT = root
        bundle.STAGE = root / "build/bundle"
        bundle.DIST = root / "dist"

    def write_product(self, product, version="1.0.0"):
        """Write the generic tool files plus only YAML/component files for a product."""
        self.source.mkdir(exist_ok=True)
        for name in ("deploy.sh", "README.md"):
            shutil.copy2(REPO / name, self.source / name)
        for name in ("deployment", "scripts", "quadlet", "tools"):
            if not (self.source / name).exists():
                shutil.copytree(
                    REPO / name,
                    self.source / name,
                    ignore=shutil.ignore_patterns("__pycache__", "*.pyc"),
                )
        roles = {spec["role"]: name for name, spec in product.items() if "role" in spec}
        self.write_catalog(list(product), **roles)
        for name, spec in product.items():
            self.write_component(name, spec)
            write_version(self.source / "components" / name, version)
        self.use_root(self.source)

    def write_catalog(self, names, gateway=None, identity=None):
        """Write bundles.yaml in the source form: a list of component IDs.

        Without gateway/identity arguments the current file's gateway and
        identity are kept, so a test can edit only the component list.
        """
        path = self.source / "bundles.yaml"
        document = {"product": self.product_name}
        roles = {"gateway": gateway, "identity": identity}
        if gateway is None and identity is None and path.is_file():
            current = yaml.safe_load(path.read_text())
            roles = {key: current.get(key) for key in roles}
        document.update({key: value for key, value in roles.items() if value})
        document["components"] = list(names)
        path.write_text(yaml.safe_dump(document, sort_keys=False))

    def write_component(self, name, spec):
        directory = self.source / "components" / name
        (directory / "manifests").mkdir(parents=True, exist_ok=True)
        if not (directory / "component.yaml").exists():
            write_version(directory, "1.0.0")
        (directory / "manifests/10-resources.yaml").write_text(
            yaml.safe_dump_all(spec["manifests"], sort_keys=False)
        )
        defaults = dict(spec.get("defaults", {}))
        if "env" in spec:
            defaults["ENVIRONMENT"] = spec["env"]
        if "mounts" in spec:
            defaults["MOUNTS"] = spec["mounts"]
        for relative, text in spec.get("files", {}).items():
            path = directory / "files" / relative
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(text)
        if defaults:
            (directory / "config.defaults.yaml").write_text(
                yaml.safe_dump(defaults, sort_keys=False)
            )
        if "route" in spec:
            (directory / "route.conf").write_text(spec["route"])
        if "client" in spec:
            (directory / "client.yaml").write_text(yaml.safe_dump(spec["client"]))

    def provide_credentials(self, product, base):
        """Externally prepared credentials; generic tools never create these."""
        for name, spec in product.items():
            for relative, text in spec.get("credentials", {}).items():
                path = base / name / relative
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text(text)

    def build_and_unpack(self, build=1, versions=None):
        """Build every catalog component's RPM, then unpack each release as installed.

        The stand-in rpmbuild's RPM is a tar of the release tree, which is what
        the RPM installs under /var/lib/<product>/releases/; here it lands
        where no source exists.
        """
        self.use_root(self.source)
        built = bundle.build(build=build, versions=versions, git_hash="abc1234")
        return self.unpack_rpms(built)

    def delivered(self):
        """The file names in dist/delivery/: exactly the last build's RPMs.

        Without their content IDs.
        """
        return sorted(
            without_content(path.name) for path in (bundle.DIST / "delivery").iterdir()
        )

    def tools_version(self):
        return (self.source / "tools/VERSION").read_text().strip()

    def unpack_rpms(self, rpms):
        """{component: release directory} of stand-in RPMs (stand_in_rpmbuild)."""
        self.releases.mkdir(exist_ok=True)
        unpacked = {}
        for rpm in rpms:
            # RPMs built by this test; keep the Python 3.6 extract API.
            with tarfile.open(str(rpm)) as archive:
                top = archive.getnames()[0].split("/")[0]
                shutil.rmtree(str(self.releases / top), ignore_errors=True)
                with warnings.catch_warnings():
                    warnings.simplefilter("ignore", DeprecationWarning)
                    archive.extractall(str(self.releases))
            release = self.releases / top
            unpacked[deploy.catalog.load_bundle_descriptor(release)["name"]] = release
        return unpacked

    def install(self, release, configure=None, environment_name=None):
        """init-config, optional operator edit, then install from an unpacked release.

        environment_name deploys with the target environment file
        state/<environment_name>.yaml (place_environment).
        """
        self.use_root(release)
        name = deploy.bundle_descriptor()["name"]
        deploy.init_config(name, environment_name=environment_name)
        if configure:
            configure(common.STATE / name)
        self.process.reset_mock()
        deploy.install(environment_name)
        return self.restarts()

    def place_environment(self, name, text):
        """The operator's environment file on the target, state/<name>.yaml (0600)."""
        path = common.STATE / (name + ".yaml")
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)
        path.chmod(0o600)
        return path

    def files_under(self, directory):
        return sorted(
            str(path.relative_to(directory))
            for path in directory.rglob("*")
            if path.is_file()
        )

    def environment(self):
        """Keep HOME consistent with the patched service-user home."""
        return mock.patch.dict(os.environ, {"HOME": str(common.HOME)})
