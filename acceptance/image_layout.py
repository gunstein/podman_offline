"""Lab experiment: how an RPM should carry several images (--image-layout).

DEV runs acceptance/image_layout_dev.py from the checkout: a private registry with
TLS and a login, and a restricted builder container that packs the same images in three
layouts. Offline PROD then installs the RPMs of the synthetic component and loads each
layout with its own rootless Podman, as the lab user: image IDs, time, disk use, an
older image under the same tag, a damaged file, and a Pod with an init container.

It changes no product code and verifies no product change: the release's own
`deploy.sh` is not involved. The numbers go into the report's metadata
(image_layout_results).
"""

import json
import re
import shlex

import disk_use
from image_layout_dev import DOCKER_SERVICE, HEALTHCHECK, LAYOUTS, SYNTHETIC
from manual_run import require

INSTALLED = "/var/lib/image-layout"

# $1 is the layout's directory: the customer's command for each layout.
LOAD = {
    "podman": 'podman load -q -i "$1/images.tar"',
    "skopeo": """number=0
    while read -r image; do
        number=$((number + 1))
        podman load -q -i "$1/$number.tar" || return
    done < "$1/images.txt\"""",
    "oci": """while read -r image; do
        podman pull -q "oci:$1:$image" || return
    done < "$1/images.txt\"""",
}


def installed(layout):
    return f"{INSTALLED}/image-layout-{layout}-{SYNTHETIC}"


def functions(layout, expected):
    """Shell functions every PROD script of a layout starts with.

    Podman's own output is indented, so the harness reads no Error: in it.
    """
    wanted = "".join(
        f"{image} {identity}\n" for image, identity in sorted(expected.items())
    )
    return f"""set -euo pipefail
fail() {{ echo "FAIL: $*"; exit 1; }}
load() {{
    {LOAD[layout]}
}}
check_ids() {{
    while read -r image identity; do
        found=$(podman image inspect -f '{{{{.Id}}}}' "$image" 2>/dev/null) || fail "$image is not loaded"
        [[ $found == "$identity" ]] || fail "$image has ID $found, not $identity"
    done
}}
# The first N images by name have the right IDs; without N all of them.
loaded() {{
    head -n "${{1:-{len(expected)}}}" <<'EXPECTED' | check_ids
{wanted}EXPECTED
}}
empty() {{
    podman rmi --all --force >/dev/null 2>&1 || true
    [[ -z $(podman images -q) ]] || fail "images remain"
}}
directory={shlex.quote(installed(layout))}
"""


def docker_image(expected):
    """The image in Docker's format, with the health check."""
    (image,) = [image for image in expected if f"/{DOCKER_SERVICE}:" in image]
    return image


def load_script(layout, expected):
    """Load into empty storage; measure the time and the highest disk use."""
    return (
        functions(layout, expected)
        + f"""
getenforce
podman version -f '{{{{.Client.Version}}}}'
empty
{disk_use.watch_script(["$HOME/.local/share/containers", "/var/tmp"])}
started=$(date +%s%N)
load "$directory" 2>&1 | sed 's/^/| /'
finished=$(date +%s%N)
loaded
health=$(podman image inspect -f '{{{{json .HealthCheck}}}}' {shlex.quote(docker_image(expected))})
[[ $health == *{shlex.quote(HEALTHCHECK)}* ]] || fail "the health check is $health"
echo "PASS: every image ID, and the health check"
sudo -n systemctl stop {disk_use.UNIT}
echo "LOADED $(((finished - started) / 1000000)) $(sudo -n cat {disk_use.ANSWER})"
"""
    )


def defects_script(layout, expected, last_file):
    """An older image under a tag; then a damaged file and a retry after a partial load.

    last_file is needed by the last image alone, so the earlier images load first. Today's
    single archive has no such file: nothing of it loads.
    """
    first, last = min(expected), max(expected)
    partial = 0 if layout == "podman" else len(expected) - 1
    return (
        functions(layout, expected)
        + f"""
podman tag {shlex.quote(last)} {shlex.quote(first)}
podman image exists {shlex.quote(first)} || fail "the other image has no tag"
if (loaded) >/dev/null; then fail "the wrong image was not noticed"; fi
load "$directory" >/dev/null
loaded
echo "PASS: another image under the tag is noticed and replaced"
empty
damaged=$(mktemp -d -p /var/tmp)
trap 'rm -rf "$damaged"' EXIT
cp -r "$directory/." "$damaged"
file="$damaged"/{shlex.quote(last_file)}
chmod u+w "$file"
truncate -s -1M "$file"
if load "$damaged" 2>&1 | sed 's/^/| /'; then fail "a truncated file was loaded"; fi
if podman image exists {shlex.quote(last)}; then fail "the damaged image is loaded"; fi
count=$(podman images -q | wc -l)
[[ $count == {partial} ]] || fail "$count images after the damaged file, not {partial}"
loaded {partial}
load "$directory" >/dev/null
loaded
echo "PASS: a damaged file stopped after $count images; the same command finished with the good one"
"""
    )


def pod_script(layout, expected):
    """A Pod whose init container and application are two of the loaded images."""
    (init,) = [image for image in expected if "/migrate:" in image]
    app = docker_image(expected)
    return (
        functions(layout, expected)
        + f"""
podman kube play --network none - >/dev/null <<'POD'
apiVersion: v1
kind: Pod
metadata: {{name: layout}}
spec:
  restartPolicy: Never
  initContainers:
  - name: migrate
    image: {init}
    imagePullPolicy: Never
    command: [sh, -c, "cp /opt/id.txt /shared/"]
    volumeMounts: [{{name: shared, mountPath: /shared}}]
  containers:
  - name: api
    image: {app}
    imagePullPolicy: Never
    command: [sh, -c, "cat /shared/id.txt /opt/id.txt; exec sleep 60"]
    volumeMounts: [{{name: shared, mountPath: /shared}}]
  volumes: [{{name: shared, emptyDir: {{}}}}]
POD
for _ in {{1..30}}; do
    output=$(podman logs layout-api 2>&1)
    if [[ $output == $'content of migrate\\ncontent of api' ]]; then break; fi
    sleep 1
done
podman pod rm --force --time 2 layout >/dev/null
[[ $output == $'content of migrate\\ncontent of api' ]] || fail "the Pod wrote: $output"
echo "PASS: the init container and the application started without a pull"
empty
"""
    )


def measured(output):
    """Seconds and MiB from load_script's LOADED line."""
    ((milliseconds, disks),) = re.findall(r"(?m)^LOADED (\d+) (\[.*\])$", output)
    return {
        "load_seconds": round(int(milliseconds) / 1000, 1),
        "disks": [
            {
                "places": disk["places"],
                "highest_use_mib": round(
                    (disk["before"] - disk["lowest"]) / disk_use.MIB
                ),
                "kept_mib": round((disk["before"] - disk["now"]) / disk_use.MIB),
            }
            for disk in json.loads(disks)
        ],
    }


def execute(run, scp):
    """The --image-layout scenario. scp is the harness's scp command with its options."""
    base = "podman-offline-acceptance/" + run.id
    directory = base + "/layout"
    rpms = {layout: f"image-layout-{layout}-{SYNTHETIC}.rpm" for layout in LAYOUTS}
    expected = {}  # {image: ID}, from DEV
    last_files = {}  # {layout: the file only the last image needs}, from DEV
    found = run.meta.setdefault("image_layout_results", {})

    def dev(action):
        return run.ssh("DEV", f"cd {base}/src && python3 -B acceptance/image_layout_dev.py "
                              f"{action} \"$HOME/{directory}\"")  # fmt: skip

    def build():
        (line,) = re.findall(r"(?m)^LAYOUTS (.*)$", dev("build"))
        found.update(json.loads(line))
        answer = json.loads(run.ssh("DEV", f"cat {directory}/expected.json"))
        expected.update(answer["images"])
        last_files.update(answer["last_files"])

    def transfer():
        """DEV to PROD through the controller."""
        run.ssh("PROD", "mkdir -p " + directory)
        for name in rpms.values():
            run.command(
                [
                    *scp,
                    f"{run.host('DEV')}:{directory}/out/delivery/{name}",
                    run.folder / name,
                ]
            )
            run.command(
                [*scp, run.folder / name, f"{run.host('PROD')}:{directory}/{name}"]
            )

    def remove_copies():
        for name in rpms.values():
            (run.folder / name).unlink(missing_ok=True)

    def install():
        names = " ".join(f"{directory}/{name}" for name in rpms.values())
        run.ssh("PROD", f"""set -euo pipefail
[[ $(getenforce) == Enforcing ]] || {{ echo "FAIL: SELinux is not Enforcing"; exit 1; }}
[[ -z $(podman images -q) ]] || {{ echo "FAIL: the lab user has images already"; exit 1; }}
sudo -n dnf --disablerepo='*' --setopt=localpkg_gpgcheck=0 -y -q install {names}
rpm -V {" ".join(name[: -len(".rpm")] for name in rpms.values())}
""")  # fmt: skip

    def load(layout):
        output = run.ssh("PROD", load_script(layout, expected))
        found.setdefault("loads", {})[layout] = measured(output)

    try:
        run.step("03-build-images", lambda: run.guest("DEV", "build-images"))
        run.step("03-pull-images", lambda: run.guest("DEV", "pull-images"))
        for action in ("prepare", "publish"):
            run.step("04-" + action, lambda a=action: dev(a))
        run.step("04-build", build)
        run.step("04-failures", lambda: dev("failures"))
        run.step("05-transfer", transfer)
        run.step("05-install", install)
        for layout in LAYOUTS:
            run.step("06-load-" + layout, lambda n=layout: load(n))
            run.step(
                "06-defects-" + layout,
                lambda n=layout: run.ssh(
                    "PROD", defects_script(n, expected, last_files[n])
                ),
            )
            run.step(
                "06-pod-" + layout,
                lambda n=layout: run.ssh("PROD", pod_script(n, expected)),
            )
        require(set(found["loads"]) == set(LAYOUTS), "a layout was not loaded")
    finally:
        # Also after a failure; a failed removal makes the run NOT CLEAN.
        try:
            run.step("11-remove-copies", remove_copies)
        finally:
            run.step("11-dev-cleanup", lambda: dev("cleanup"))
    run.finished = True
