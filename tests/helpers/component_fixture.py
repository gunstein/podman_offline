"""Test component namespace and rootless isolation without Podman or systemd."""

from pathlib import Path

import yaml
from deployment import catalog, common, deploy

from helpers.catalog_fixture import (
    DEMO,
    mark_installed,
    write_descriptor,
)
from helpers.deploy_fixture import DeployFixture, document
from helpers.version_fixture import write_version


class ComponentFixture(DeployFixture):
    """Exercise independent component services with temporary persistent state."""

    def setUp(self):
        """Create a minimal app1 release and two persistent configs."""
        super().setUp()
        for component in ("app1", "app2", "help"):
            write_version(self.root / "components" / component, "1.2.3")
        write_version(self.root / "components/platform", "1.0.0")
        write_version(self.root / "components/identity", "1.0.0")
        self.write(
            "quadlet/template.kube",
            "[Kube]\nYaml=@@UNIT_NAME@@.yaml\nNetwork=@@PRODUCT_NAME@@.network\n",
        )
        self.write(
            "quadlet/template.network", "[Network]\nNetworkName=@@PRODUCT_NAME@@\n"
        )
        self.write("images/images.tar")
        # Only the gateway's config holds the public settings; the others read
        # them from it.
        self.write(
            "home/platform/config.yaml",
            "HTTPS_PORT: 8443\nPUBLIC_ORIGIN: https://example.test:8443\n",
        )
        for component in ("identity", "app1"):
            self.write("home/" + component + "/config.yaml", "{}\n")
        for component in ("platform", "identity", "app1"):
            self.component_manifest(component)

        self.select("platform")
        deploy.install()
        self.select("identity")
        deploy.install()
        self.select("app1")
        self.process.reset_mock()

    def select(self, component, **changes):
        """Unpack the demo component's compiled descriptor as this release's bundle.yaml."""
        return write_descriptor(self.root, component, **changes)

    def mark_installed(self, component, version):
        """Record a completed install of a component this test does not install."""
        mark_installed(self.root, common.STATE, component, version)
        return common.STATE / "installed" / component

    def known(self):
        """Installed metadata plus the selected bundle, as install_components builds it."""
        known = catalog.load_installed_metadata(common.STATE)
        descriptor = deploy.bundle_descriptor()
        known[descriptor["name"]] = descriptor
        return known

    def component_manifest(self, component, name=None):
        """Write a prefixed Pod with one prepared image; owners mount their imports."""
        spec = {
            "containers": [
                {
                    "name": "app",
                    "image": "localhost/" + component + ":1",
                    "imagePullPolicy": "Never",
                }
            ]
        }
        if component in ("app1", "app2"):
            # Matches the demo client.yaml, which names APP_ID and BASE_PATH.
            spec["containers"][0]["env"] = [
                {"name": "APP_ID", "value": component},
                {"name": "BASE_PATH", "value": "/" + component},
            ]
        accepts = DEMO.get(component, {}).get("accepts", {})
        if accepts:
            spec["volumes"] = [
                {"name": role, "persistentVolumeClaim": {"claimName": volume}}
                for role, volume in sorted(accepts.items())
            ]
            spec["containers"][0]["volumeMounts"] = [
                {"name": role, "mountPath": "/" + role} for role in sorted(accepts)
            ]
        return self.write(
            "components/" + component + "/manifests/10-pod.yaml",
            yaml.safe_dump(document("Pod", name or component + "-worker", spec=spec)),
        )

    def imports_fixture(self):
        """Reinstall both owners in a newer version; they import current registrations."""
        for component in ("platform", "identity"):
            write_version(self.root / "components" / component, "1.1.0")
            self.select(component)
            deploy.install()
        self.select("app1")

    def registration_fixture(self):
        """Create matching origins, a public client descriptor and a synthetic PEM."""
        self.write(
            "home/platform/config.yaml",
            "HTTPS_PORT: 8443\nPUBLIC_ORIGIN: https://example.test:8443\n",
        )
        self.write("home/app1/config.yaml", "{}\n")
        source = (
            Path(__file__).resolve().parents[1] / "fixtures/catalog/components/app1"
        )
        for name in ("route.conf", "client.yaml"):
            self.write("components/app1/" + name, (source / name).read_bytes())
        self.select("app1")
        self.write(
            "home/app1/credentials/todo/todo-client.crt",
            "-----BEGIN CERTIFICATE-----\nY2VydA==\n-----END CERTIFICATE-----\n",
        )
        work = self.root / "registration-stage"
        work.mkdir()
        return work
