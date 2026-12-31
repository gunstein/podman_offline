"""What <product>-admin asks about the runtime account's state.

    /usr/bin/python3 -E -s -B removal_check.py [<component>]

The administrator command runs this as the runtime account: root never opens
the account's files. Without <component> it prints the uninstalled components,
one per line, before new ones are installed.

With <component>: is it completely uninstalled? Asked before a release package
is erased, inside the account's own systemd user manager. It changes nothing and prints one word, which
the administrator command explains; a check that failed prints none. It does
not ask the release itself: its status report may come from an older release
that checks less.
"""

import os
import stat
import sys

import host
import runtime
from host import ToolError


def present(root, relative):
    """Whether root/relative is there; a link on the way could hide it."""
    path = root / relative
    for parent in reversed(path.relative_to(root).parents):
        try:
            mode = os.lstat(str(root / parent)).st_mode
        except FileNotFoundError:
            return False
        if not stat.S_ISDIR(mode):
            raise ToolError(f"{root / parent} is not a directory")
    return runtime.exists(path)


# The ActiveState values of a unit that does not run.
DOWN = ("inactive", "failed")


def unit_properties(product, unit):
    """(LoadState, ActiveState) of a user unit; a missing unit is not-found."""
    result = runtime.service_run(
        product, "systemctl", "--user", "show", "--property=LoadState,ActiveState", unit
    )
    values = dict(
        line.split("=", 1) for line in result.stdout.splitlines() if "=" in line
    )
    if not values.get("LoadState") or not values.get("ActiveState"):
        raise ToolError(f"The state of {unit} could not be read")
    return values["LoadState"], values["ActiveState"]


def component_pods(product, component):
    """The component's pods, running or not; every pod name starts with its ID."""
    pods = runtime.service_run(product, "podman", "pod", "ps", "--format", "{{.Name}}")
    return [name for name in pods.stdout.split() if name.startswith(component + "-")]


def check(product, component):
    """One word for what is left of component:

    unfinished   an operation of the runtime user is not finished
    installed    it is installed, or its first install stopped
    leftover     it is not installed, but a file, unit or pod remains
    uninstalled  its uninstall is recorded and nothing remains; data may
    never        nothing of it is here and no uninstall is recorded

    systemd and Podman are asked first, so an install that begins meanwhile is
    seen in the files, which it writes before it starts anything.
    """
    root = host.LIB / product
    state = root / "state"
    unit = f"{product}-{component}"
    loaded, active = unit_properties(product, unit + ".service")
    pods = component_pods(product, component)
    recorded = component in runtime.uninstalled(state)
    if recorded:
        runtime.uninstalled_delivery(state, component)  # refuses an invalid record
    if present(root, "state/pending-operation.json"):
        return "unfinished"
    if present(root, "state/installed/" + component) or present(
        root, f"state/metadata/{component}.json"
    ):
        return "installed"
    left = any(
        present(root, relative)
        for relative in (
            f"state/environment/{component}.json",
            f"state/routes/{component}.conf",
            f"state/clients/{component}",
            f"state/apis/{component}",
            f"config/containers/systemd/{unit}.yaml",
            f"config/containers/systemd/{unit}.kube",
        )
    )
    if left or loaded != "not-found" or active not in DOWN or pods:
        return "leftover"
    return "uninstalled" if recorded else "never"


def main():
    host.local_podman()
    try:
        product = host.product_name()
        if len(sys.argv) == 1:
            for name in runtime.uninstalled(host.LIB / product / "state"):
                print(name)
        else:
            print(check(product, sys.argv[1]))
    except (ToolError, OSError, UnicodeError) as error:
        print(f"ERROR: {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
