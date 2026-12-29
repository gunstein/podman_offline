"""Print what a delivery of the whole catalog must hold, read on DEV before a build.

One JSON object: the product, {component: version} of every component in
bundles.yaml, the settings (overrides) of config/whoami.yaml, and the text of an
environment file that lists all the components with those settings. Run in the
checkout under test.
"""

import json
from pathlib import Path

import yaml


def main():
    catalog = yaml.safe_load(Path("bundles.yaml").read_text())
    versions = {
        name: yaml.safe_load(Path("components", name, "component.yaml").read_text())[
            "version"
        ]
        for name in catalog["components"]
    }
    # That file lists only the components app3 needs; its settings are kept.
    environment = yaml.safe_load(Path("config/whoami.yaml").read_text())
    environment["components"] = catalog["components"]
    print(
        json.dumps(
            {
                "product": catalog["product"],
                "versions": versions,
                "overrides": environment["overrides"],
                "environment": yaml.safe_dump(environment, sort_keys=False),
            }
        )
    )


if __name__ == "__main__":
    main()
