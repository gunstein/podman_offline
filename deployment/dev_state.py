"""Compare the user's Podman pods with the dev state before prepare writes (backlog 100).

build/install.yaml records what the last prepare rendered: `dev/dev.sh down`
stops exactly its pods, and `podman kube play --replace` replaces only the
pods (and Secrets) of the new file. Before prepare overwrites the file, it
reads the file and one `podman pod ps` snapshot and refuses a start that
would mix old and new state:

- the file is missing or unusable while a pod is on the product network or
  already has a name the new file uses (100.1);
- a pod of the previous file still exists but is no longer prepared, or is
  not on the product network alone, after a product rename for example (100.2);
- a pod has a name the new file uses but the previous file does not list
  (decision D3): --replace would remove a pod this checkout cannot claim.

The snapshot is read-only and a point in time: it cannot prevent concurrent
changes, and identical names on the product network look like an ordinary
repeat even when another checkout started them. It covers pods (with their
infra containers), not standalone containers or a Secret-only collision.
"""

import json
import re
import stat
import subprocess

from . import common
from . import render as rendering
from .output import log

RECOVERY = 'see README.md, "Recovering the dev state"'
# Podman's own rule for pod and network names (types.NameRegex, Podman 5.8.2),
# wider than the project's resource names: a foreign pod may use _ or . too.
PODMAN_NAME = re.compile(r"[a-zA-Z0-9][a-zA-Z0-9_.-]*")
DOWN = (
    "If {path} still describes your dev installation, stop it with "
    "./dev/dev.sh down and start again; otherwise " + RECOVERY
)


def check(product, pods):
    """Refuse a dev start that would mix live pods with another state; reads only.

    product is the product network's name; pods are the Pod names prepare is
    about to write. Raises DeployError with one actionable message.
    """
    path = common.BUILD / "install.yaml"
    previous = previous_pods(path)
    missing = previous is None and not path.exists()
    message = conflict(path, product, set(pods), previous, missing, live_pods())
    if message:
        raise common.DeployError(message)


def previous_pods(path):
    """The Pod names of the previous prepared file, or None without a usable list.

    Missing, empty, not YAML, without Pods, or with a duplicate or invalid Pod
    name: no usable list. A link, a special file or an unreadable file is
    refused: prepare would write through it or cannot tell what it held.
    Nothing from the file is shown; it holds Secret values.
    """
    try:
        mode = path.lstat().st_mode
    except FileNotFoundError:
        return None
    except OSError:
        raise common.DeployError(f"Cannot inspect {path}; {RECOVERY}") from None
    if not stat.S_ISREG(mode):
        raise common.DeployError(
            f"{path} is a link or not a regular file; prepare does not write "
            f"through it; {RECOVERY}"
        )
    try:
        documents = [doc for doc in rendering.load_yaml_all(path) if doc is not None]
        names = [doc["metadata"]["name"] for doc, _ in rendering.pod_specs(documents)]
    except OSError:
        raise common.DeployError(
            f"Cannot read {path}; make it readable to this user or {RECOVERY}"
        ) from None
    except Exception:  # noqa: BLE001 - a parser's message can quote a Secret value
        return None
    if not names or not all(
        isinstance(name, str) and common.ID.fullmatch(name) for name in names
    ):
        return None
    if len(set(names)) != len(names):
        return None
    return set(names)


def live_pods():
    """{name: set of networks} for this user's pods, running or stopped.

    One read-only `podman pod ps`; the networks are the infra container's
    (none without infra). A failed command or a malformed answer is refused,
    never taken as "no pods"; Podman's own output is never shown.
    """
    failed = (
        "Cannot list Podman pods to compare them with build/install.yaml; check "
        "that podman pod ps works as this user and run the command again; "
        "nothing was changed"
    )
    arguments = ["podman", "pod", "ps", "--format", "json"]
    log.debug("+ " + " ".join(arguments))
    try:
        result = subprocess.run(  # noqa: UP022 - Python 3.6
            arguments, stdout=subprocess.PIPE, stderr=subprocess.PIPE, check=False
        )
    except OSError:
        raise common.DeployError(failed) from None
    if result.returncode != 0:
        raise common.DeployError(failed)
    try:
        reports = json.loads(result.stdout.decode("utf-8"))
        if not isinstance(reports, list):
            raise TypeError
        pods = {}
        for report in reports:
            name, networks = report["Name"], report["Networks"]
            if networks is None:  # Go's empty list, as Podman may print it
                networks = []
            if not isinstance(networks, list) or not all(
                valid_name(item) for item in [name, *networks]
            ):
                raise TypeError
            if name in pods:
                raise ValueError
            pods[name] = set(networks)
    except (ValueError, KeyError, TypeError):  # JSON and UTF-8 errors are ValueErrors
        raise common.DeployError(failed) from None
    return pods


def valid_name(value):
    """A pod or network name as Podman creates it; anything else is malformed.

    Without this an empty name, a trailing space or a line break would pass
    unnoticed, or reach the one-line message.
    """
    return isinstance(value, str) and PODMAN_NAME.fullmatch(value) is not None


def conflict(path, product, new, previous, missing, live):
    """The refusal for this state as one message, or None to go on; no I/O.

    new: the Pod names about to be written; previous: previous_pods(path);
    missing: path does not exist; live: live_pods().
    """

    def listed(names):
        return ", ".join(
            f"{name} (network {', '.join(sorted(live[name])) or 'none'})"
            for name in sorted(names)
        )

    if previous is None:
        # Without a record, any pod on the product network may be this
        # checkout's, and a pod with a new name would be replaced.
        held = {name for name, networks in live.items() if product in networks}
        held |= new & set(live)
        if not held:
            return None
        state = "is missing" if missing else "is not a usable prepared file"
        return (
            f"{path} {state}, but Podman still has pods {listed(held)}; starting "
            "would mix them with a new dev state. Inspect them with podman pod ps "
            f"and {RECOVERY} before you start again"
        )
    omitted = (previous & set(live)) - new
    if omitted:
        return (
            f"Pods {listed(omitted)} from the previous {path} still exist but are "
            "no longer prepared; starting would leave them beside the new pods. "
            + DOWN.format(path=path)
        )
    moved = {name for name in previous & new & set(live) if live[name] != {product}}
    if moved:
        return (
            f"Pods {listed(moved)} from the previous {path} are not on network "
            f"{product} alone; starting would replace them across networks. "
            + DOWN.format(path=path)
        )
    unlisted = (new - previous) & set(live)
    if unlisted:
        return (
            f"Pods {listed(unlisted)} already exist but {path} does not list them; "
            "starting would replace pods this checkout cannot claim. Inspect them "
            "with podman pod ps and remove a leftover of this checkout "
            f"deliberately before you start again; {RECOVERY}"
        )
    return None
