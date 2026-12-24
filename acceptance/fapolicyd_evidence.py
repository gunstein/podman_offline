"""Fapolicyd evidence from PROD, and its summary in the run's report.

main() runs on PROD as root, sent over stdin by remote.sh. It changes nothing
and gives no verdict: audit_events decides whether a run is clean. It prints

  FAPOLICYD_SAMPLE {...}  the daemon and its counters now
  FAPOLICYD_DENIAL {...}  one audit event since run start, with its journal lines

A value that could not be read is null, and "unavailable" names why. The
journal does not survive a reboot, so remote.sh runs this before each one.

report() runs on the controller and reads those lines back from the step logs.
"""

import json
import os
import pwd
import re
import subprocess
import sys
import time
from pathlib import Path

COUNTERS = {
    "cache_size": "Subject cache size",
    "evictions": "Subject evictions",
    "early_evictions": "Early subject cache evictions",
    "max_queue": "Inter-thread max queue depth",
}
# The rules fapolicyd-strict.sh removes from the default profile P1 to make P2.
P1_RULES = {
    "allow perm=any uid=0 : dir=/var/tmp/",
    "allow perm=any uid=0 trust=1 : all",
    "allow perm=any all : ftype=text/x-shellscript",
}
CONTAINER_UNIT = re.compile(r"[0-9a-f]{64}(?:-[0-9a-f]+)?(?:-startup)?\.service")
# The only journal text that is printed; other messages are counted.
MESSAGES = re.compile(
    r"Failed at step [A-Z_]+ spawning /\S+: [A-Z][a-z ]+"
    r"|Failed to execute /\S+: [A-Z][a-z ]+"
    r"|(?:Main|Control) process exited, code=\w+, status=\d+/\w+"
    r"|Failed with result '[a-z-]+'"
    r"|start failed with result '[a-z-]+'"
    r"|Scheduled restart job, restart counter is at \d+"
    r"|Triggering OnFailure= dependencies"
)
FAPOLICYD_MESSAGES = re.compile(
    r"Starting to listen for events|.*\bevict.*", re.IGNORECASE
)
MAX_DENIALS = 50


def run(arguments):
    """The finished read-only command; one that cannot run is a RuntimeError."""
    try:
        return subprocess.run(
            arguments,
            stdin=subprocess.DEVNULL,
            capture_output=True,
            encoding="utf-8",
            errors="replace",
            env=dict(os.environ, LC_ALL="C"),
            check=False,
            timeout=30,
        )
    except (OSError, subprocess.TimeoutExpired) as error:
        raise RuntimeError(f"{arguments[0]}: {type(error).__name__}") from None


def command(arguments):
    """stdout of a read-only command; a failure is a RuntimeError without output."""
    result = run(arguments)
    if result.returncode:
        raise RuntimeError(f"{arguments[0]} exit {result.returncode}")
    return result.stdout


def daemon():
    """The running daemon: its lifetime is boot, PID and start time together."""
    output = command(
        ["systemctl", "show", "fapolicyd", "--property=ActiveState"]
        + ["--property=MainPID", "--property=ExecMainStartTimestamp"]
    )
    values = dict(line.split("=", 1) for line in output.splitlines() if "=" in line)
    if values.get("ActiveState") != "active" or values.get("MainPID", "0") == "0":
        raise RuntimeError("fapolicyd is " + values.get("ActiveState", "unknown"))
    return {
        "pid": int(values["MainPID"]),
        "started": values.get("ExecMainStartTimestamp") or None,
    }


def counters():
    """(the running daemon's counters, why some are missing); never 0 for missing."""
    status = run(["fapolicyd-cli", "--check-status"])
    output = status.stdout + status.stderr
    result, missing = {}, []
    if status.returncode:
        missing.append(f"fapolicyd-cli --check-status exit {status.returncode}")
    for name, label in COUNTERS.items():
        match = re.search(rf"^{re.escape(label)}:\s*(\d+)", output, re.MULTILINE)
        if match:
            result[name] = int(match[1])
        else:
            missing.append("not reported: " + label)
    return result, missing


def active_rules():
    """{number: rule} as the running policy lists them."""
    output = command(["fapolicyd-cli", "--list"])
    return {
        int(match[1]): match[2].strip()
        for match in re.finditer(r"^(\d+)\.\s*(.+)$", output, re.MULTILINE)
    }


def profile(rules):
    """P1 holds every rule that P2 lacks."""
    present = P1_RULES & set(rules.values())
    if not rules or (present and present != P1_RULES):
        return None
    return "P1" if present else "P2"


def sample(rules):
    """One FAPOLICYD_SAMPLE; each part that fails leaves null and a reason."""
    result = dict.fromkeys(
        ["boot", "pid", "started", "version", "profile", *COUNTERS, "last_pid"]
    )
    unavailable = []

    def part(read):
        try:
            result.update(read())
        except (RuntimeError, OSError, ValueError, IndexError) as error:
            unavailable.append(str(error))

    part(lambda: {"boot": boot_id()})
    part(lambda: {"last_pid": int(Path("/proc/loadavg").read_text().split()[-1])})
    part(
        lambda: {
            "version": command(
                ["rpm", "-q", "--qf", "%{VERSION}-%{RELEASE}", "fapolicyd"]
            )
        }
    )
    result["profile"] = profile(rules)
    if result["profile"] is None:
        unavailable.append("profile: rules not read, or neither P1's nor P2's")
    part(daemon)
    if result["pid"] is not None:

        def read_counters():
            values, missing = counters()
            unavailable.extend(missing)
            return values

        part(read_counters)
    result["unavailable"] = unavailable
    return result


def boot_id():
    return Path("/proc/sys/kernel/random/boot_id").read_text().strip()


def audit_events(output):
    """Events of raw ausearch output: one dict per msg=audit(time:serial)."""
    events = {}
    for line in output.splitlines():
        header = re.search(r"type=(\w+) msg=audit\((\d+\.\d+):(\d+)\)", line)
        if not header:
            continue
        kind, moment, serial = header.groups()
        event = events.setdefault(
            f"{moment}:{serial}",
            dict.fromkeys(["pid", "ppid", "uid", "comm", "exe", "rule"])
            | {"id": f"{moment}:{serial}", "time": float(moment), "types": []},
        )
        event["types"].append(kind)
        raw = line.split("\x1d")[0]  # Without the appended interpreted fields.
        for name in ("pid", "ppid", "uid"):
            match = re.search(rf"\b{name}=(\d+)\b", raw)
            if match and event[name] is None:
                event[name] = int(match[1])
        for name in ("comm", "exe"):
            match = re.search(rf'\b{name}=(?:"([^"]*)"|(\S+))', raw)
            if match and event[name] is None:
                event[name] = match[1] if match[1] is not None else match[2]
        match = re.search(r"\bfan_info=([0-9A-Fa-f]+)\b", raw)
        if kind == "FANOTIFY" and match:
            event["rule"] = int(match[1], 16)  # The kernel prints it as hexadecimal.
    return sorted(events.values(), key=lambda event: event["time"])


def journal(event):
    """(units, lines, withheld count) systemd and fapolicyd logged about the event.

    systemd's own lines about a unit say which unit the denied process was
    starting: the child logs its failed exec under the PID in the audit event.
    """
    output = command(
        ["journalctl", "--output=json", "--all", "--no-pager"]
        + [f"--since=@{int(event['time']) - 2}", f"--until=@{int(event['time']) + 8}"]
    )
    rows = [json.loads(line) for line in output.splitlines()]
    rows = [row for row in rows if isinstance(row.get("MESSAGE"), str)]

    def unit(row):
        for key, manager in (("USER_UNIT", "user"), ("UNIT", "system")):
            if isinstance(row.get(key), str):
                return manager, row[key]
        return None

    def keep(row, message):
        return {
            "time": int(row["__REALTIME_TIMESTAMP"]) / 1e6,
            "pid": row.get("_PID"),
            "comm": row.get("_COMM"),
            "exe": row.get("_EXE"),
            "message": message,
        }

    units = {
        unit(row)
        for row in rows
        if row.get("_PID") == str(event["pid"])
        and unit(row)
        and abs(int(row["__REALTIME_TIMESTAMP"]) / 1e6 - event["time"]) < 2
    }
    lines, withheld = [], 0
    for row in rows:
        if row.get("_SYSTEMD_UNIT") == "fapolicyd.service":
            match = FAPOLICYD_MESSAGES.search(row["MESSAGE"])
            if match:
                lines.append(keep(row, match[0]))
        elif unit(row) in units:
            match = MESSAGES.search(row["MESSAGE"])
            if match:
                lines.append(keep(row, match[0]))
            else:
                withheld += 1
    return sorted(units), lines, withheld


def owner(event, units, account, uids):
    """Whose activity was denied; "unknown" unless the evidence names it.

    account is (name, UID) of the runtime account, or None before it exists.
    uids are the host's accounts: a container's UID is not among them.
    """
    if account is not None and len(units) == 1:
        manager, name = units[0]
        if manager == "system":
            if name in (
                f"user@{account[1]}.service",
                f"user-runtime-dir@{account[1]}.service",
            ):
                return "systemd unit for the runtime account"
            return "other host activity"
        if event["uid"] == account[1]:
            if CONTAINER_UNIT.fullmatch(name):
                return "product process"
            return "user unit of the runtime account"
    if event["uid"] in uids - {0} and (account is None or event["uid"] != account[1]):
        return "other host activity"
    return "unknown"


def same_slot(pid, size):
    """Processes that now share the PID's subject cache slot (PID modulo size)."""
    result = []
    for path in Path("/proc").iterdir():
        if path.name.isdigit() and int(path.name) != pid:
            other = int(path.name)
            if other % size == pid % size:
                try:
                    comm = (path / "comm").read_text().strip()
                except OSError:
                    continue  # It ended meanwhile.
                result.append({"pid": other, "comm": comm})
    return result


def denials(since, rules, size, account, uids):
    """The FAPOLICYD_DENIAL entries, and why some are missing, if any are."""
    moment = time.localtime(since)  # ausearch takes the VM's local time.
    arguments = ["ausearch", "--input-logs", "--raw", "-m", "FANOTIFY,AVC,USER_AVC"]
    arguments += [
        "-ts",
        time.strftime("%m/%d/%y", moment),
        time.strftime("%H:%M:%S", moment),
    ]
    try:
        found = run(arguments)
    except RuntimeError as error:
        return [], str(error)
    if found.returncode == 1 and found.stderr.strip() == "<no matches>":
        return [], None
    events = audit_events(found.stdout)
    if found.returncode or not events:
        return [], f"ausearch exit {found.returncode} without readable events"
    boot = next(
        int(line.split()[1])
        for line in Path("/proc/stat").read_text().splitlines()
        if line.startswith("btime ")
    )
    result = []
    for event in events[:MAX_DENIALS]:
        entry = dict(event, units=[], journal=[], unavailable=[])
        entry["rule_text"] = rules.get(event["rule"])
        if event["time"] < boot:
            entry["unavailable"].append("journal and processes: an earlier boot")
        else:
            try:
                units, lines, withheld = journal(event)
                entry.update(
                    units=[f"{manager} {name}" for manager, name in units],
                    journal=lines,
                    withheld=withheld,
                )
                entry["owner"] = owner(event, units, account, uids)
            except (RuntimeError, ValueError, KeyError) as error:
                entry["unavailable"].append(f"journal: {error}")
            if size and event["pid"] is not None:
                entry["same_slot_now"] = same_slot(event["pid"], size)
        entry.setdefault("owner", owner(event, [], account, uids))
        result.append(entry)
    left = len(events) - len(result)
    return result, f"{left} more events are not listed" if left else None


def main():
    since, name = int(sys.argv[1]), sys.argv[2]
    accounts = {entry.pw_name: entry.pw_uid for entry in pwd.getpwall()}
    account = (name, accounts[name]) if name in accounts else None
    try:
        rules = active_rules()
    except RuntimeError:
        rules = {}
    status = sample(rules)
    print("FAPOLICYD_SAMPLE " + json.dumps(status, sort_keys=True))
    entries, reason = denials(
        since, rules, status["cache_size"], account, set(accounts.values())
    )
    for entry in entries:
        print("FAPOLICYD_DENIAL " + json.dumps(entry, sort_keys=True))
    if reason:
        print("FAPOLICYD_DENIALS unavailable: " + reason)


def lifetime(entry):
    """The daemon a sample's counters belong to; None when it is not known."""
    values = (entry["boot"], entry["pid"], entry["started"])
    return None if None in values else values


def report(logs):
    """Report lines from [(step name, log text)], in the order of the run."""
    samples, found, unavailable, incomplete = [], {}, [], ""
    for step, text in logs:
        for line in text.splitlines():
            word, _, content = line.partition(" ")
            if word == "FAPOLICYD_SAMPLE" and content.startswith("{"):
                samples.append((step, json.loads(content)))
            elif word == "FAPOLICYD_DENIAL" and content.startswith("{"):
                entry = json.loads(content)
                # Listed again by later steps; the first with journal lines is kept.
                old = found.get(entry["id"])
                if old is None or (entry["journal"] and not old["journal"]):
                    found[entry["id"]] = dict(entry, step=step)
            elif word in ("FAPOLICYD_SAMPLE", "FAPOLICYD_DENIALS"):
                unavailable.append(f"- {step}: {line}")
                incomplete = " (incomplete, see below)"
    if not samples and not unavailable:
        return []

    def show(value):
        return "unavailable" if value is None else str(value)

    lines = [
        "",
        "## fapolicyd on PROD",
        "",
        "A counter's change (+n) is since the previous sample of the same daemon.",
        "",
        "| Step | Boot | Daemon | Version | Profile | Cache | Evictions | Early | Max queue | Last PID |",
        "| --- | --- | --- | --- | --- | ---: | ---: | ---: | ---: | ---: |",
    ]
    before = None
    for step, entry in samples:
        same = before and lifetime(entry) and lifetime(entry) == lifetime(before)

        def counter(name, entry=entry, before=before if same else None):
            text = show(entry[name])
            if before and None not in (entry[name], before[name]):
                text += f" (+{entry[name] - before[name]})"
            return text

        cells = [
            step,
            show(entry["boot"])[:11],
            f"{show(entry['pid'])}, {show(entry['started'])}",
            *(show(entry[name]) for name in ("version", "profile", "cache_size")),
            counter("evictions"),
            counter("early_evictions"),
            show(entry["max_queue"]),
            show(entry["last_pid"]),
        ]
        lines.append("| " + " | ".join(cells) + " |")
        unavailable += [f"- {step}: {reason}" for reason in entry["unavailable"]]
        before = entry
    lines += [
        "",
        f"Audit events (FANOTIFY, AVC, USER_AVC) listed: {len(found)}{incomplete}.",
    ]
    if found:
        lines.append(
            "Each one makes the run NOT CLEAN, also when the product recovered."
        )
    for entry in sorted(found.values(), key=lambda entry: entry["time"]):
        fence = chr(96) * 3
        units = ", ".join(entry["units"]) or "unit unknown"
        lines += [
            "",
            f"### {entry['owner']}: PID {show(entry['pid'])}, {units}",
            "",
            fence + "json",
            json.dumps(entry, indent=2, sort_keys=True),
            fence,
        ]
    if unavailable:
        lines += ["", "Not available:", "", *unavailable]
    return lines


if __name__ == "__main__":
    main()
