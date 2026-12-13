"""Write build/versions/<component>_version.txt after ./dev/dev.sh up (backlog 92).

./dev/dev.sh up runs this once, after podman kube play. For each component
whose Pod names a version container (render.VERSION_CONTAINER, checked by
./deploy.sh prepare), it reads the image ID from the started container, then
that image's three OCI labels (deployment/image_labels.py), and writes the
two-line file. The ID comes from the running container, so a tag moved
after the start cannot mislead.

A missing or invalid label is a WARNING: no file for that component, the
start is not affected (exit 0). The files are written into a private
directory that then replaces build/versions/, which holds only these files;
dev/dev.sh removed it before the start, so a failed kube play or a failed
image inspection leaves none. [OK] is logged only once the files are in
place. Nothing reads the files back.
"""

import json
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from deployment import catalog, common, image_labels
from deployment import render as rendering
from deployment.output import log

REMEDY = "Rebuild the image with the three OCI labels (docs/COMPONENTS.md)."


def selections(install, components):
    """{component: (Pod, container)} from the started build/install.yaml.

    Every Pod name starts with its component's ID and "-", and no ID is
    another plus "-" (catalog.check_id_prefixes), so the owner is
    unambiguous. Only Pods are read; the file also holds Secrets.
    """
    try:
        documents = rendering.load_yaml_all(install)
    except Exception:  # noqa: BLE001 - a parser's message can quote a Secret
        raise common.DeployError(
            f"{install} cannot be read as YAML; run ./dev/dev.sh up"
        ) from None
    found = {}
    for doc in documents:
        if not (isinstance(doc, dict) and doc.get("kind") == "Pod"):
            continue
        metadata = doc.get("metadata") or {}
        container = (metadata.get("annotations") or {}).get(rendering.VERSION_CONTAINER)
        if container is None:
            continue
        pod = metadata["name"]
        owners = [c for c in components if pod.startswith(c + "-")]
        if len(owners) != 1:
            raise common.DeployError(
                f"{install}: Pod {pod} belongs to no catalog component; run "
                "./dev/dev.sh up"
            )
        found[owners[0]] = pod, container
    return found


def podman(*args):
    """stdout of a read-only podman command, or a DeployError naming it."""
    result = subprocess.run(  # noqa: UP022 - Python 3.6
        ["podman"] + list(args),
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        universal_newlines=True,  # noqa: UP021 - Python 3.6
        check=False,
    )
    if result.returncode:
        raise common.DeployError(
            f"podman {args[0]} {args[1]} {args[-1]} failed; check that "
            "./dev/dev.sh up started it"
        )
    return result.stdout


def started_image(container):
    """(image ID, image name) of a started container."""
    image_id, _, name = (
        podman(
            "container", "inspect", "--format", "{{.Image}} {{.ImageName}}", container
        )
        .strip()
        .partition(" ")
    )
    if not image_id:
        raise common.DeployError(
            f"podman container inspect {container} named no image; run ./dev/dev.sh up"
        )
    return image_id, name


def labels(image_id):
    """The image's labels; {} without labels."""
    text = podman("image", "inspect", "--format", "{{json .Labels}}", image_id)
    try:
        found = json.loads(text)
    except ValueError:
        raise common.DeployError(
            f"podman image inspect {image_id} gave no labels as JSON"
        ) from None
    return found if isinstance(found, dict) else {}


def write_versions():
    """Write the application files of the started dev installation."""
    _, _, components = catalog.catalog_components(common.ROOT)
    chosen = selections(common.BUILD / "install.yaml", components)
    target = common.BUILD / "versions"
    # A private directory next to the target, removed if anything fails.
    staging = Path(tempfile.mkdtemp(prefix=".versions-", dir=str(common.BUILD)))
    written = []
    try:
        for component in components:
            if component not in chosen:
                continue
            pod, container = chosen[component]
            image_id, name = started_image(pod + "-" + container)
            filename = component + "_version.txt"
            try:
                text = image_labels.file_text(labels(image_id))
            except image_labels.LabelError as error:
                log.warning(
                    f"WARNING: {component}: image {name} {error}; no {filename} "
                    f"was written. {REMEDY}"
                )
                continue
            (staging / filename).write_text(text, encoding="utf-8")
            written.append(filename)
        if target.is_symlink() or target.is_file():
            target.unlink()
        elif target.exists():
            shutil.rmtree(str(target))
        staging.rename(target)
    finally:
        shutil.rmtree(str(staging), ignore_errors=True)
    for filename in written:
        log.info(f"[OK] {target / filename}")


def main():
    try:
        write_versions()
    except common.DeployError as error:
        log.error(f"ERROR: {error}")
        return 1
    except OSError as error:
        log.error(
            f"ERROR: the application files in {common.BUILD / 'versions'} could "
            f"not be written ({error.strerror or error}); run ./dev/dev.sh up again"
        )
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
