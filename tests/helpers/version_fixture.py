"""A fixture component's version: the version key of its component.yaml (backlog 99)."""

import yaml


def write_version(component, version):
    """Set components/<id>/component.yaml's version, keeping its images."""
    path = component / "component.yaml"
    data = yaml.safe_load(path.read_text(encoding="utf-8")) if path.exists() else {}
    data["version"] = version
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(yaml.safe_dump(data, sort_keys=False), encoding="utf-8")
    return path


def read_version(component):
    """The version components/<id>/component.yaml declares."""
    path = component / "component.yaml"
    return yaml.safe_load(path.read_text(encoding="utf-8"))["version"]


def drop_version(component):
    """Remove the version key; a component.yaml left empty is deleted."""
    path = component / "component.yaml"
    data = yaml.safe_load(path.read_text(encoding="utf-8"))
    del data["version"]
    if data:
        path.write_text(yaml.safe_dump(data, sort_keys=False), encoding="utf-8")
    else:
        path.unlink()
