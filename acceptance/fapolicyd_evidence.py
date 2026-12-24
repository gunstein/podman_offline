"""Fapolicyd evidence from PROD, and its summary in the run's report.

main() runs on PROD as root, sent over stdin by remote.sh. It writes no file,
but asking the daemon for its status gives it a little work, takes a second or
more and uses some PIDs. It prints

  FAPOLICYD_SAMPLE {...}  the daemon and its counters now
  FAPOLICYD_DENIAL {...}  one audit event since run start, with its journal lines

A value that could not be read is null, and "unavailable" names why. The
journal does not survive a reboot, so remote.sh runs this before each one.
Text a process chose itself is not copied: see MESSAGES and system_path.

read() and report() run on the controller, on those lines in the step logs.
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
LD_SO_RULE = "deny_audit perm=any pattern=ld_so : all"  # In both profiles.
CONTAINER_UNIT = re.compile(r"[0-9a-f]{64}(?:-[0-9a-f]+)?(?:-startup)?\.service")
UNIT_NAME = re.compile(r"[\w@:.\\-]+\.[a-z]+")
SYSTEM_PATH = r"/usr/(?:bin|sbin|lib|lib64|libexec)/[\w./+-]+"
EXEC_FAILURE = re.compile(
    r"Failed (?:at step [A-Z_]+ spawning|to execute) " + SYSTEM_PATH + ": "
    r"(?:Operation not permitted|Permission denied|No such file or directory)"
)
# The only parts of a systemd message that are printed; others are counted.
MESSAGES = re.compile(
    EXEC_FAILURE.pattern + r"|(?:Main|Control) process exited, code=\w+, status=\d+/\w+"
    r"|Failed with result '[a-z-]+'"
    r"|start failed with result '[a-z-]+'"
    r"|Scheduled restart job, restart counter is at \d+"
    r"|Triggering OnFailure= dependencies"
    r"|^(?:Started|Finished|Stopped)\b"
)
# Journal lookups per collection. The newest events of this boot come first:
# an earlier boot's were looked up before its reboot.
MAX_JOURNAL = 50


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
    names = ("ActiveState", "MainPID", "ExecMainStartTimestamp")
    names += ("ExecMainStartTimestampMonotonic",)
    output = command(
        ["systemctl", "show", "fapolicyd"] + ["--property=" + name for name in names]
    )
    values = dict(line.split("=", 1) for line in output.splitlines() if "=" in line)
    if values.get("ActiveState") != "active" or values.get("MainPID", "0") == "0":
        raise RuntimeError("fapolicyd is not active")
    return {
        "pid": int(values["MainPID"]),
        "started": values[names[2]] or None,
        "started_usec": int(values[names[3]]),
    }


def counters(before):
    """(counters of the daemon `before`, the labels it did not report)."""
    output = command(["fapolicyd-cli", "--check-status"])
    if COUNTERS["evictions"] not in output:
        # fapolicyd 2.0 reports the cache size there and the activity here.
        output += "\n" + command(["fapolicyd-cli", "--check-metrics"])
    if daemon() != before:
        raise RuntimeError("counters: fapolicyd was restarted while they were read")
    result, missing = {}, []
    for name, label in COUNTERS.items():
        # Totals only: a single worker's counters are indented.
        pattern = rf"^(?:Per worker )?{re.escape(label)}:\s*(\d+)"
        match = re.search(pattern, output, re.MULTILINE)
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
    """P1 holds every rule that P2 lacks; None for any other rules."""
    present = P1_RULES & set(rules.values())
    if LD_SO_RULE not in rules.values() or present not in (set(), P1_RULES):
        return None
    return "P1" if present else "P2"


SAMPLE_KEYS = ("boot", "pid", "started", "started_usec", "version", "profile")
SAMPLE_KEYS += (*COUNTERS, "last_pid")  # last_pid: the newest PID, not a maximum.


def sample(rules):
    """One FAPOLICYD_SAMPLE; each part that fails leaves null and a reason."""
    result = dict.fromkeys(SAMPLE_KEYS)
    unavailable = []

    def part(read):
        try:
            result.update(read())
        except (RuntimeError, OSError, ValueError, KeyError) as error:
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
            names = ("pid", "started", "started_usec")
            values, missing = counters({name: result[name] for name in names})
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
    for event in events.values():
        event["exe"] = system_path(event["exe"])
    return sorted(events.values(), key=lambda event: event["time"])


def system_path(path):
    """A program of the operating system by name; any other path is withheld."""
    if path is None or re.fullmatch(SYSTEM_PATH, path):
        return path
    return "withheld: not a system program"


def journal(event):
    """(units, lines, withheld count) systemd and fapolicyd logged about the event.

    The process systemd starts for a unit logs its own failed exec, under the
    PID and UID in the audit event, before it is replaced by the program. Only
    such a line names the unit: a PID alone can have been used again.
    """
    output = command(
        ["journalctl", "--output=json", "--all", "--no-pager"]
        + [f"--since=@{int(event['time']) - 2}", f"--until=@{int(event['time']) + 8}"]
    )
    rows = [json.loads(line) for line in output.splitlines()]
    rows = [row for row in rows if isinstance(row.get("MESSAGE"), str)]

    def unit(row):
        for key, manager in (("USER_UNIT", "user"), ("UNIT", "system")):
            name = row.get(key)
            if isinstance(name, str) and UNIT_NAME.fullmatch(name):
                return manager, name
        return None

    def names_the_unit(row):
        moment = int(row["__REALTIME_TIMESTAMP"]) / 1e6
        return (
            unit(row)
            and EXEC_FAILURE.search(row["MESSAGE"])
            and row.get("_PID") == str(event["pid"])
            and row.get("_UID") == str(event["uid"])
            and row.get("_COMM", event["comm"]) == event["comm"]
            and abs(moment - event["time"]) < 2
        )

    def keep(row, message):
        return {
            "time": int(row["__REALTIME_TIMESTAMP"]) / 1e6,
            "pid": row.get("_PID"),
            "message": message,
        }

    units = {unit(row) for row in rows if names_the_unit(row)}
    lines, withheld = [], 0
    for row in rows:
        text = row["MESSAGE"]
        if row.get("_SYSTEMD_UNIT") == "fapolicyd.service":
            if "Starting to listen for events" in text:
                lines.append(keep(row, "fapolicyd: Starting to listen for events"))
            elif re.search(r"\bevict", text, re.IGNORECASE):
                # The warning also holds a path, which is left out.
                numbers = re.findall(r"\b(pid|state)\b\W{0,3}(\d+)", text)
                shown = "".join(f" {name} {number}" for name, number in numbers)
                lines.append(keep(row, "fapolicyd: eviction warning" + shown))
        elif unit(row) in units:
            match = MESSAGES.search(text)
            if match:
                lines.append(keep(row, match[0]))
            else:
                withheld += 1
    return sorted(units), lines, withheld


def owner(event, units, account, uids):
    """Whose activity was denied; "unknown" unless the evidence names it.

    account is (name, UID) of the runtime account, or None before it exists.
    uids are the host's accounts: a container's UID is not among them. Without
    a SYSCALL record the UID can be of the process that reported the event.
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
    if "SYSCALL" not in event["types"]:
        return "unknown"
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
    # No matches: with --raw both streams are empty, unlike with -i.
    if found.returncode == 1 and not found.stdout.strip() and not found.stderr.strip():
        return [], None
    events = audit_events(found.stdout)
    if found.returncode or not events:
        return [], f"ausearch exit {found.returncode} without readable events"
    boot = next(
        int(line.split()[1])
        for line in Path("/proc/stat").read_text().splitlines()
        if line.startswith("btime ")
    )
    this_boot = [event["id"] for event in events if event["time"] >= boot]
    looked_up = set(this_boot[-MAX_JOURNAL:])
    result = []
    for event in events:
        entry = dict(event, units=[], journal=[], unavailable=[])
        entry["owner"] = owner(event, [], account, uids)
        entry["rule_text"] = rules.get(event["rule"])
        if event["time"] < boot:
            entry["unavailable"].append("journal and processes: an earlier boot")
        elif event["id"] not in looked_up:
            entry["unavailable"].append(
                f"journal and processes: only looked up for the newest {MAX_JOURNAL}"
            )
        else:
            try:
                units, lines, withheld = journal(event)
                entry.update(
                    units=[f"{manager} {name}" for manager, name in units],
                    journal=lines,
                    withheld=withheld,
                    owner=owner(event, units, account, uids),
                )
            except (RuntimeError, ValueError, KeyError) as error:
                known = isinstance(error, RuntimeError)
                reason = str(error) if known else type(error).__name__
                entry["unavailable"].append("journal: " + reason)
            if size and event["pid"] is not None:
                entry["same_slot_now"] = same_slot(event["pid"], size)
        result.append(entry)
    return result, None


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


def valid(word, entry):
    """Whether report() can use a line that was read back from a log."""

    def number(value):
        return value is None or isinstance(value, int)

    if not isinstance(entry, dict) or not isinstance(entry.get("unavailable"), list):
        return False
    if word == "FAPOLICYD_SAMPLE":
        return set(SAMPLE_KEYS) <= set(entry) and all(
            number(entry[name]) for name in COUNTERS
        )
    return (
        {"pid", "id", "owner"} <= set(entry)
        and isinstance(entry.get("time"), float)
        and isinstance(entry.get("journal"), list)
        and isinstance(entry.get("units"), list)
        and all(isinstance(unit, str) for unit in entry["units"])
    )


def read(logs):
    """(samples, events, unavailable) from [(step name, log text)] in run order.

    A line cut short or redacted is reported as unreadable, without its text;
    every other line still counts.
    """
    samples, found, unavailable = [], {}, []

    def informative(entry):
        return len(entry["units"]), len(entry["journal"])

    for step, text in logs:
        for line in text.splitlines():
            word, _, content = line.partition(" ")
            if not word.startswith("FAPOLICYD_"):
                continue
            if content.startswith("unavailable: "):
                unavailable.append(f"{step}: {line}")
                continue
            try:
                entry = json.loads(content)
            except ValueError:
                entry = None
            if not valid(word, entry):
                unavailable.append(f"{step}: an unreadable evidence line")
                if word == "FAPOLICYD_DENIAL":  # Still an event that was seen.
                    name = f"unreadable {len(unavailable)}"
                    found[name] = {
                        "id": name,
                        "time": 0.0,
                        "pid": None,
                        "owner": "unknown",
                        "units": [],
                        "journal": [],
                        "step": step,
                    }
            elif word == "FAPOLICYD_SAMPLE":
                samples.append((step, entry))
                unavailable += [f"{step}: {reason}" for reason in entry["unavailable"]]
            else:
                # Later steps list it again, perhaps after the journal was lost.
                old = found.get(entry["id"])
                if old is None or informative(entry) > informative(old):
                    found[entry["id"]] = dict(entry, step=step)
    events = sorted(found.values(), key=lambda entry: entry["time"])
    return samples, events, unavailable


def report(samples, events, unavailable):
    """The report section for what read() found; empty when it found nothing."""
    if not (samples or events or unavailable):
        return []

    def show(value):
        return "unavailable" if value is None else str(value)

    def lifetime(entry):
        values = (entry["boot"], entry["pid"], entry["started_usec"])
        return None if None in values else values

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
                change = entry[name] - before[name]
                text += f" (+{change})" if change >= 0 else " (lower than before)"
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
        before = entry
    incomplete = " The evidence is incomplete, see below." if unavailable else ""
    lines += [
        "",
        f"Audit events (FANOTIFY, AVC, USER_AVC) listed: {len(events)}.{incomplete}",
    ]
    for entry in events:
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
        lines += ["", "Not available:", ""]
        lines += ["- " + reason for reason in unavailable]
    return lines


if __name__ == "__main__":
    main()
