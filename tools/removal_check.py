"""Is a component completely uninstalled? Run by <product>-admin --remove.

    /usr/bin/python3 -E -s -B removal_check.py <component>

The administrator command runs this as the runtime account, inside that
account's own systemd user manager, before it erases a release package: root
never opens the account's files. It changes nothing and prints one word, which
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


def check(product, component):
    """One word for what is left of component:

    unfinished   an operation of the runtime user is not finished
    installed    it is installed, or its first install stopped
    never        nothing of it is here and no uninstall is recorded
    leftover     recorded as uninstalled, but a file, unit or pod remains
    uninstalled  recorded as uninstalled and nothing remains; data may
    """
    root = host.LIB / product
    state = root / "state"
    recorded = component in runtime.uninstalled(state)
    if recorded:
        runtime.uninstalled_delivery(state, component)  # refuses an invalid record
    if present(root, "state/pending-operation.json") or present(
        root, "state/" + runtime.DELETION
    ):
        return "unfinished"
    if present(root, "state/installed/" + component) or present(
        root, f"state/metadata/{component}.json"
    ):
        return "installed"
    unit = f"{product}-{component}"
    left = [
        relative
        for relative in (
            f"state/environment/{component}.json",
            f"state/routes/{component}.conf",
            f"state/clients/{component}",
            f"state/apis/{component}",
            f"config/containers/systemd/{unit}.yaml",
            f"config/containers/systemd/{unit}.kube",
        )
        if present(root, relative)
    ]
    loaded, active = runtime.unit_properties(product, unit + ".service")
    pods = runtime.component_pods(product, component)
    if left or loaded != "not-found" or active not in runtime.DOWN or pods:
        return "leftover"
    return "uninstalled" if recorded else "never"


def main():
    host.local_podman()
    try:
        print(check(host.product_name(), sys.argv[1]))
    except (ToolError, OSError, UnicodeError) as error:
        print(f"ERROR: {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
