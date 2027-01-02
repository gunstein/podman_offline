"""The highest disk use on PROD while one of the manual's commands runs.

    run.step("06-disk-watch", lambda: disk_use.start(run))
    ... the command, a step of its own ...
    run.step("06-disk-use", lambda: disk_use.record(run, "06-manual-admin", "packages", names))

Podman and dnf remove their temporary files before they end, so values from before and
after the command miss the peak. The product's own warnings are estimates that never
stop, so a use above the estimate is recorded for people to judge and fails nothing.
"""

import json
import shlex

from manual_run import require

# The product's own factor, tools/host.py. Not imported: that needs PyYAML, and the
# controller has only Python's standard library.
UNPACKED = 3
UNIT = "podman-offline-lab-disk"
ANSWER = f"/run/{UNIT}.json"
# Where dnf and Podman write large files besides the product's own directory; /tmp
# holds the administrator command's private copy of the delivery.
TEMPORARY = ("/var/tmp", "/tmp")
MIB = 1 << 20

# Runs as root until the unit is stopped. Everything on one file system is one disk; a
# directory that does not exist yet is on the disk of the nearest one that does. The
# answer is replaced in one step, so it is complete whenever it is read.
# No "$": systemd would expand it.
WATCHER = """
import os, json, sys, time
answer, places = sys.argv[1], sys.argv[2:]
disks = {}
for place in places:
    path = place
    while not os.path.exists(path):
        path = os.path.dirname(path)
    disk = disks.setdefault(os.stat(path).st_dev, {"path": path, "places": []})
    disk["places"].append(place)
while True:
    for disk in disks.values():
        now = os.statvfs(disk["path"])
        free = now.f_bfree * now.f_frsize
        disk["now"] = free
        disk["lowest"] = min(free, disk.get("lowest", free))
        disk.setdefault("before", free)
    with open(answer + ".new", "w") as stream:
        json.dump(list(disks.values()), stream)
    os.replace(answer + ".new", answer)
    time.sleep(0.05)
"""


def watch_script(places):
    """Start the watcher on these paths, which are shell words; systemd ends it if the
    run stops first."""
    return f"""sudo -n rm -f {ANSWER}
sudo -n systemd-run --quiet --collect --unit={UNIT} -p RuntimeMaxSec=7200 \\
    /usr/bin/python3 -I -B -c {shlex.quote(WATCHER)} {ANSWER} {" ".join(places)}
for _ in {{1..50}}; do
    if sudo -n test -s {ANSWER}; then break; fi
    sleep 0.1
done
sudo -n test -s {ANSWER} || {{ echo "FAIL: the disk use is not watched"; exit 1; }}
"""


def start_script(product):
    """Watch the product's directory and where dnf and Podman write beside it."""
    places = map(shlex.quote, (f"/var/lib/{product}", *TEMPORARY))
    return "set -euo pipefail\n" + watch_script(places)


def stop_script(product, releases):
    """Stop the watcher; print its answer and the two sizes the estimates are made of."""
    names = " ".join(map(shlex.quote, releases))
    return f"""set -euo pipefail
sudo -n systemctl is-active --quiet {UNIT} || {{ echo "FAIL: the disk use was not watched to the end"; exit 1; }}
sudo -n systemctl stop {UNIT}
disks=$(sudo -n cat {ANSWER})
echo "DISKS $disks"
for release in {names}; do
    # The package's whole name, with its content ID.
    name=$(rpm -qa "$release-*" --queryformat '%{{NAME}}\n')
    package=$(rpm -q --queryformat '%{{LONGSIZE}}' "$name")
    images=$(sudo -n find "/var/lib/{product}/releases/$name/images" -type f -printf '%s\\n' | awk '{{n += $1}} END {{print n}}')
    [[ $images ]] || {{ echo "FAIL: $name has no images"; exit 1; }}
    echo "RELEASE $release $package $images"
done
"""


def estimates(command, product, sizes):
    """{place: bytes} the product expects one command to need.

    sizes: (package, images) of each release, both compressed. The administrator
    command's warning adds up "packages" and "images", since the runtime user's command
    follows it.
    """
    packages, images = zip(*sizes)
    return {
        "packages": {f"/var/lib/{product}": sum(packages)},
        "images": {
            f"/var/lib/{product}": sum(images) * UNPACKED,
            "/var/tmp": max(images),
        },
        # A complete component's images are loaded already.
        "images again": {},
    }[command]


def measured(output, command, product, releases):
    """What stop_script printed, as the report has it, in MiB."""
    disks, sizes = [], {}
    for line in output.splitlines():
        kind, _, rest = line.partition(" ")
        if kind == "DISKS":
            disks = json.loads(rest)
        elif kind == "RELEASE":
            name, package, images = rest.split()
            sizes[name] = int(package), int(images)
    require(set(sizes) == set(releases), "the sizes of the releases are not known")
    require(any(disk["lowest"] < disk["before"] for disk in disks),
            "no disk use was measured")  # fmt: skip
    needs = estimates(command, product, list(sizes.values()))
    return {
        "loads": command,
        "releases_mib": {name: [round(size / MIB) for size in pair] for name, pair in sizes.items()},
        "disks": [
            {
                "places": disk["places"],
                "free_before_mib": round(disk["before"] / MIB),
                "highest_use_mib": round((disk["before"] - disk["lowest"]) / MIB),
                "kept_mib": round((disk["before"] - disk["now"]) / MIB),
                "estimate_mib": round(sum(needs.get(place, 0) for place in disk["places"]) / MIB),
            }
            for disk in disks
        ],
    }  # fmt: skip


def start(run):
    run.ssh("PROD", start_script(run.product))


def record(run, step, command, releases):
    """Stop watching and keep the numbers in the report under the command's step.

    command: "packages", "images" or, for a repeated installation, "images again".
    releases: the names of the releases the command installed.
    """
    output = run.ssh("PROD", stop_script(run.product, releases))
    found = measured(output, command, run.product, releases)
    run.meta.setdefault("disk_use", {})[step] = found
