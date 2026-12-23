"""Lab probe on PROD, as root: how --remove asks the runtime account.

    sudo -n python3 -I -B - <product> <component> <answer> <login>

The controller sends it on stdin (manual_run.py), so nothing is installed. It
calls the installed administrator tools: runtime_state() with its real
setpriv and systemd-run command line. First the real check, which must give
answer. Then the same command line with other Python code instead of
removal_check.py: STORAGE must print login, what it printed in the runtime
user's own login. Last, code that only waits: after the time limit and after
Ctrl+C neither its process nor its unit may be left. It changes nothing.
"""

import signal
import subprocess
import sys
import time

MARKER = "removal-probe-wait"
WAIT = f"import time; marker='{MARKER}'; time.sleep(300)"
# Podman's storage and pods, asked as the product's commands ask. {tools} is the
# installed tools directory. No "$": systemd would expand it.
STORAGE = (
    "import sys; sys.path.insert(0, '{tools}'); import host, runtime; "
    "host.local_podman(); ask = lambda *a: runtime.service_run("
    "host.product_name(), 'podman', *a).stdout.split(); "
    "print(*ask('info', '--format', '{{{{.Store.GraphRoot}}}}'), "
    "*sorted(ask('pod', 'ps', '--format', '{{{{.Name}}}}')))"
)
LIMIT = 5  # seconds, instead of the 90 of the real check
GRACE = 10  # admin.runtime_state's TimeoutStopSec


def storage_code(product):
    return STORAGE.format(tools=f"/usr/libexec/{product}-tools")


def units(account):
    """The waiting check's units; systemd-run describes a unit by its command."""
    listed = subprocess.run(
        ["systemctl", "--user", "-M", account.pw_name + "@", "list-units", "--all",
         "--full", "--plain", "--no-legend"],
        stdout=subprocess.PIPE, text=True, check=True,
    )  # fmt: skip
    return "".join(line + "\n" for line in listed.stdout.splitlines() if MARKER in line)


def left(account):
    """The waiting check's processes and units of the account, as text."""
    processes = subprocess.run(
        ["pgrep", "-u", str(account.pw_uid), "-af", MARKER],
        stdout=subprocess.PIPE, text=True, check=False,
    )  # fmt: skip
    if processes.returncode not in (0, 1):
        raise SystemExit("FAIL: pgrep failed")
    return processes.stdout + units(account)


def require(condition, message):
    if not condition:
        raise SystemExit("FAIL: " + message)


def ended(account, seconds, what):
    deadline = time.monotonic() + seconds
    while left(account):
        require(time.monotonic() < deadline, f"after {what} is left: {left(account)}")
        time.sleep(0.5)


def main():
    product, component, answer, login = sys.argv[1:]
    sys.path.insert(0, f"/usr/libexec/{product}-tools")
    import admin

    account = admin.prepared_account(product)
    found = admin.runtime_state(account, component)
    require(found == answer, f"the check of {component} says {found}, not {answer}")
    print(f"PASS: the check of {component} says {answer}")

    results = []
    bounded = admin.run_bounded

    def recorded(*arguments):
        results.append(bounded(*arguments))
        return results[-1]

    admin.run_bounded = recorded
    start = admin.CHECK[:]
    # The code goes before the script's own arguments, which it then ignores.
    admin.CHECK = start + ["-c", storage_code(product)]
    admin.runtime_state(account, component)
    require(
        results[-1].returncode == 0, "Podman failed in the check: " + results[-1].stderr
    )
    seen = results[-1].stdout.strip()
    require(seen == login, f"the check sees {seen!r}, the login {login!r}")
    print("PASS: the check and the runtime login see the same storage and pods")

    admin.CHECK = start + ["-c", WAIT]
    admin.CHECK_WAIT = LIMIT
    began = time.monotonic()
    found = admin.runtime_state(account, component)
    lasted = time.monotonic() - began
    require(found is None, f"a check past its time limit says {found}")
    require(results[-1].returncode is not None and LIMIT - 1 <= lasted <= LIMIT + GRACE + 5,
            f"systemd did not end the check at its limit ({lasted:.0f} s)")  # fmt: skip
    ended(account, 2, "the time limit")
    print(f"PASS: the time limit ended the check after {lasted:.0f} s; nothing is left")

    admin.CHECK_WAIT = 3 * LIMIT
    running = []

    def interrupt(_signal, _frame):
        running.append(units(account))
        raise KeyboardInterrupt

    signal.signal(signal.SIGALRM, interrupt)
    signal.alarm(3)
    try:
        admin.runtime_state(account, component)
    except KeyboardInterrupt:
        pass
    else:
        raise SystemExit("FAIL: the check was not interrupted")
    require(running[0], "no check ran when it was interrupted")
    ended(account, 3 * LIMIT + GRACE + 5, "Ctrl+C")
    print("PASS: nothing is left after Ctrl+C")


if __name__ == "__main__":
    main()
