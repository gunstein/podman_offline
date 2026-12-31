"""Run one real deploy invocation in a fresh interpreter with only host transport stubbed."""

import builtins
import errno
import importlib
import io
import json
import os
import re
import subprocess
import sys
from pathlib import Path


def fail_writing(die, pattern, length, end):
    """The first text matching pattern is cut off after length characters."""
    original = io.open

    def opened(*args, **kwargs):
        stream = original(*args, **kwargs)
        if isinstance(stream, io.TextIOWrapper) and stream.writable():
            write = stream.write

            def short(text):
                if not re.fullmatch(pattern, text, re.DOTALL):
                    return write(text)
                write(text[:length])
                stream.flush()
                if end == "exit":
                    die()
                raise OSError(errno.ENOSPC, "No space left on device")

            vars(stream)["write"] = short
        return stream

    io.open = opened


def exit_at_link(die, name, side):
    """Die just before or just after a file is published as name."""
    original = os.link

    def link(source, destination, **kwargs):
        if Path(destination).name != name:
            return original(source, destination, **kwargs)
        if side == "after":
            original(source, destination, **kwargs)
        die()

    os.link = link


def main():
    parameters = json.loads(sys.stdin.read())
    root = Path(parameters["root"])
    sys.path.insert(0, str(Path(parameters["source"]).parent.parent))
    lifecycle = importlib.import_module("deployment.deploy")
    common = importlib.import_module("deployment.common")
    rendering = importlib.import_module("deployment.render")
    state = vars(lifecycle)
    # deploy.py calls these through the registrations module, so patch them there.
    registration_state = vars(importlib.import_module("deployment.registrations"))
    # An unpacked release may live outside the persistent home it installs into.
    home = Path(parameters.get("home", str(root / "home")))
    vars(common).update(
        ROOT=root,
        HOME=home,
        STATE=home,
        BUILD=root / "build",
        QUADLET_DIR=home / ".config/containers/systemd",
        QUADLET_TEMPLATE=root / "quadlet/template.kube",
    )
    # Identity/layout guards have separate tests; retry uses the paths above.
    state.update(
        production_environment=lambda root: None,
        service_user=lambda: None,
        service_identity=lambda: None,
    )
    # status selects the state directory without the bootstrap (layout.select_state).
    vars(importlib.import_module("deployment.layout")).update(
        select_state=lambda product: None
    )
    os.environ["XDG_RUNTIME_DIR"] = str(root)
    events = []
    record = Path(parameters["record"])
    volumes = root / "host-volumes.json"
    service = root / "host-service-active"  # there while app1's unit runs

    def record_event(event):
        events.append(event)
        record.write_text(json.dumps({"pid": os.getpid(), "events": events}))

    def command(arguments, check=False, **kwargs):
        args = list(map(str, arguments))
        record_event(args)
        if args == parameters.get("interrupt"):
            os._exit(99)
        status, output = 0, ""
        if args == parameters.get("failure"):
            status = 125
        elif args[:3] == ["podman", "volume", "exists"]:
            names = json.loads(volumes.read_text()) if volumes.exists() else []
            status = 0 if args[-1] in names else 1
        elif args[:3] == ["podman", "volume", "ls"]:
            names = json.loads(volumes.read_text()) if volumes.exists() else []
            output = "".join(name + "\n" for name in names)
        elif args[:3] == ["systemctl", "--user", "show"]:
            state = "active" if service.exists() else parameters.get("down", "inactive")
            output = f"ActiveState={state}\n"
        elif args[:3] == ["systemctl", "--user", "stop"]:
            # The unit of a component whose files are gone is not loaded.
            if service.exists():
                service.unlink()
            elif not list((home / ".config/containers/systemd").glob("*app1.kube")):
                status = 5
        elif args[:3] == ["systemctl", "--user", "is-active"]:
            output = "active\n"
        elif args[:3] == ["podman", "volume", "rm"]:
            names = json.loads(volumes.read_text())
            names.remove(args[-1])
            volumes.write_text(json.dumps(names))
        if check and status:
            raise subprocess.CalledProcessError(status, args)
        return subprocess.CompletedProcess(args, status, output, "")

    subprocess.run = command

    # Containers are healthy at once; the health wait itself has its own tests.
    def container_state(name):
        # Containers of the component named by "unhealthy" fail their check.
        if name.startswith(parameters.get("unhealthy", "\0") + "-"):
            return ("running", "unhealthy")
        return ("running", "healthy")

    vars(importlib.import_module("deployment.health"))["container_state"] = (
        container_state
    )
    archives = rendering.write_file_archives

    def write_archives(groups, directory):
        record_event(["archives", str(directory)])
        if directory.parent.name == parameters.get("archive_failure"):
            raise OSError("Injected import failure")
        return archives(groups, directory)

    vars(rendering)["write_file_archives"] = write_archives
    private = rendering.write_private

    def relative(path):
        """The path below the home, or None: staging lives in the runtime directory."""
        try:
            return str(Path(path).relative_to(home))
        except ValueError:
            return None

    def write_private(path, text, work=None):
        failure = parameters.get("write_failure")
        if failure and relative(path) == failure:
            raise OSError("Injected registration failure")
        return private(path, text, work)

    vars(rendering)["write_private"] = write_private
    replace = os.replace

    def replace_record(source, destination):
        below = relative(destination) or ""
        if parameters.get("observe_completion") and below.startswith("installed/"):
            record_event(
                [
                    "before-marker",
                    json.loads((home / "pending-operation.json").read_text()),
                ]
            )
        if below == parameters.get("record_failure"):
            raise OSError("Injected install record failure")
        if below == parameters.get("record_interrupt"):
            # Simulate a process dying with an incompletely written temporary file.
            Path(source).write_text("partial")
            os._exit(99)
        return replace(source, destination)

    os.replace = replace_record
    clear = registration_state["clear_pending"]

    def clear_pending():
        if parameters.get("observe_completion"):
            pending = json.loads((home / "pending-operation.json").read_text())
            record_event(
                [
                    "before-clear",
                    pending,
                    (home / "installed" / pending["component"]).read_text().strip(),
                ]
            )
        if parameters.get("clear_failure"):
            raise OSError("Injected completion cleanup failure")
        return clear()

    registration_state["clear_pending"] = clear_pending
    registrations = registration_state["write_registrations"]

    def write_registrations(updates, directory=None, removals=()):
        # Die after deleting only the first removal, as a crash mid-removal would.
        if parameters.get("removal_interrupt") and removals:
            registrations(updates, directory, sorted(removals)[:1])
            os._exit(99)
        return registrations(updates, directory, removals)

    registration_state["write_registrations"] = write_registrations

    def die():
        record_event(["interrupted"])
        os._exit(99)

    if parameters.get("short_write"):
        fail_writing(die, *parameters["short_write"])
    if parameters.get("link_exit"):
        exit_at_link(die, *parameters["link_exit"])
    try:
        if parameters["action"] == "install":
            state["install"]()
        elif parameters["action"] == "init-config":
            state["init_config"](state["bundle_descriptor"]()["name"])
        elif parameters["action"] == "status":
            # Status must not open config/credentials, even in the real retry flow.
            def guarded_open(original):
                def checked(file, *args, **kwargs):
                    if not isinstance(file, int):
                        path = Path(file)
                        if path.name == "config.yaml" or "credentials" in path.parts:
                            raise AssertionError("status read config or credentials")
                    return original(file, *args, **kwargs)

                return checked

            builtins.open = guarded_open(builtins.open)
            io.open = guarded_open(io.open)
            sys.argv = ["deploy.sh", "status", "--json"]
            return importlib.import_module("deployment.cli").main()
        else:
            removed = state["uninstall"](
                delete_data=parameters.get("delete_data", False)
            )
            if parameters.get("report_removed"):
                # What deploy.sh uninstall names in its journal line.
                record_event(["removed"] + [str(part) for part in removed or ()])
    except (common.DeployError, OSError, subprocess.CalledProcessError) as error:
        record_event(["error", type(error).__name__, str(error)])
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
