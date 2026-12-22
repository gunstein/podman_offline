"""Is a component completely uninstalled? Run by <product>-admin --remove.

    /usr/bin/python3 -E -s -B removal_check.py <component>

The administrator command runs this as the runtime account, inside that
account's own systemd user manager, before it erases a release package: root
never opens the account's files. It changes nothing. Exit 0 with the line
"uninstalled" means every check passed; anything else, also a query that
failed, means the packages must stay. It does not ask the release itself: its
status report may come from an older release that checks less.
"""

import os
import sys

import host
import runtime
from host import ToolError


def check(product, component):
    """Refuse unless an uninstall of component is recorded and nothing is left."""
    root = host.LIB / product
    state = root / "state"
    if component not in runtime.uninstalled(state):
        raise ToolError(
            f"{component} is still installed or was never installed by the runtime "
            f"user. The runtime user first runs {product} --uninstall {component}; if "
            f"it was never installed, {product} {component} before that"
        )
    runtime.uninstalled_delivery(state, component)  # refuses an invalid record
    unit = f"{product}-{component}"
    quadlets = root / "config/containers/systemd"
    # What an install writes and a completed uninstall removes; data, config
    # and credentials (state/<component>, volumes) may stay.
    left = [
        str(path)
        for path in (
            state / "pending-operation.json",
            state / "installed" / component,
            state / "metadata" / (component + ".json"),
            state / "environment" / (component + ".json"),
            state / "routes" / (component + ".conf"),
            state / "clients" / component,
            state / "apis" / component,
            quadlets / (unit + ".yaml"),
            quadlets / (unit + ".kube"),
        )
        if os.path.lexists(str(path))
    ]
    if left:
        raise ToolError(
            f"an operation is unfinished or {component} is not completely uninstalled "
            f"({', '.join(left)}). The runtime user runs {product} and finishes what it "
            "names; if that does not help, ask for help"
        )
    loaded, active = runtime.unit_properties(product, unit + ".service")
    pods = runtime.component_pods(product, component)
    if loaded != "not-found" or active not in runtime.DOWN or pods:
        raise ToolError(
            f"{component} is recorded as uninstalled but its service still exists "
            f"({', '.join([unit + '.service is ' + active] + pods)}); ask for help"
        )


def main():
    try:
        check(host.product_name(), sys.argv[1])
    except (ToolError, OSError, UnicodeError) as error:
        print(f"ERROR: {error}", file=sys.stderr)
        return 1
    print("uninstalled")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
