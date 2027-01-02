#!/usr/bin/env bash
# Run fixed acceptance steps on the VMs without logging secrets.
set -euo pipefail
action=$1
run=$2
lab=$3
prod_ip=$4
prod_host=$5
port=$6
revision=$7
role=$8
run_started=$9
requested_version=${10:-}
old_version=${11:-}
bundle=${12:-app1}
# product: in the bundles.yaml under test; it names the installation root.
product_name=${13:-myproduct}
# The build numbers of requested_version and old_version. The
# harness builds every release as build 1 except Identity's builds 41 and 42.
requested_build=${14:-}
old_build=${15:-1}
# Any component ID; the bundle's own descriptor decides what it may do.
[[ $bundle =~ ^[a-z0-9]([a-z0-9-]*[a-z0-9])?$ ]] || exit 2
[[ $product_name =~ ^[a-z]([a-z0-9-]{0,30}[a-z0-9])?$ ]] || exit 2
[[ -z $requested_build || $requested_build =~ ^[1-9][0-9]*$ ]] || exit 2
[[ $old_build =~ ^[1-9][0-9]*$ ]] || exit 2
# The runtime login account deliberately differs from the product name and has
# an ordinary home and shell; product files live under the root.
service_user="${product_name:0:27}-ops"
install_root=/var/lib/$product_name
state=$install_root/state
# Python steps read these from the environment; sudo passes them with env.
export PRODUCT_NAME=$product_name SERVICE_USER=$service_user PRODUCT_ROOT=$install_root PRODUCT_STATE=$state
as_root_env=(env PRODUCT_NAME="$product_name" SERVICE_USER="$service_user" PRODUCT_ROOT="$install_root" PRODUCT_STATE="$state")
# The lab's config/dev.yaml takes the dev public host from this
# exported variable (dev-up), so every DEV action exports it the same way.
export DEV_PUBLIC_HOST=myproduct-proxy
# dev-up's certificate check exports this name instead, once.
dev_check_host=exported-dev-host.test
base="$HOME/podman-offline-acceptance/$run"
src="$base/src"
# The renamed product generated from $src by acceptance/renamed_product.py.
renamed="$base/renamed"
# A copy of $src without Git, application sources or component
# versions (versionless-generate). The versionless-* steps run dev
# there; the steps they share with the plain dev steps run in $dev_tree.
versionless="$base/versionless"
dev_tree=$src
if [[ $action == versionless-* ]]; then dev_tree=$versionless; fi
version=$requested_version
build=${requested_build:-1}
# publish-release records "<version> <build>" for the steps that follow.
if [[ -z $version && -f $base/version-$bundle ]]; then read -r version build < "$base/version-$bundle"; fi
release_root="$install_root/releases"
erase_authorization="/run/$product_name/erase-authorization"
# The directory of an installed release: <component> <version> <build>. Its name ends
# with digits of its content, which only the build knows; without that release it is
# the pattern itself, which no file has as its name.
release_tree() {
    local trees=("$release_root/$product_name-$1-$2-$3-"*)
    [[ ${#trees[@]} == 1 ]] || { echo "FAIL: more than one release of $1 $2 build $3" >&2; return 1; }
    printf '%s\n' "${trees[0]}"
}
product=$(release_tree "$bundle" "${version:-RELEASE}" "$build")
# The release delivered with old_version (app-retire, platform-downgrade).
old_release=$(release_tree "$bundle" "$old_version" "$old_build")
# This release's two-line installed marker, as $(cat) reads it.
installed_marker="$version"$'\n'"$build"
private="${XDG_RUNTIME_DIR:-/run/user/$(id -u)}/podman-offline-$run"
# Run commands as the runtime account from its login home with the right
# runtime and the documented production Podman settings (docs/PRODUCTION-INSTALL.md).
# The target environment this run deploys: the name the step that
# placed its file recorded (place_environment), or none.
environment_option=()
if [[ -f $base/environment ]]; then environment_option=(--environment "$(cat "$base/environment")"); fi
# A component directory's version as its component.yaml declares it.
# The harness reads it itself, so the product resolver never computes
# the value a step expects.
component_version() {
    python3 -c 'import sys, yaml; print(yaml.safe_load(open(sys.argv[1]))["version"])' \
        "$1/component.yaml"
}
# Whether answer $1 (curl's --write-out '\n%{http_code}' after the page) is a 200
# with exactly the help release $2: one marker, compared to its closing tag, so
# 0.4.140 or 0.4.14-rc.1 is not taken for 0.4.14. curl --fail accepts a redirect.
serves_help_release() {
    [[ ${1##*$'\n'} == 200 && $(grep -o 'help-release-' <<< "$1" | wc -l) == 1 ]] \
        && grep -Fq "<p>help-release-$2</p>" <<< "$1"
}
# Place a target environment file (stdin) as the runtime account, as step 6
# of the manual does, and record its name for this run's later installs.
place_environment() {
    as_product sh -c 'umask 077 && cat > "$1"' - "$state/$1.yaml"
    printf '%s\n' "$1" > "$base/environment"
    environment_option=(--environment "$1")
}
as_product() {
    sudo -n -H -u "$service_user" "${as_root_env[@]}" bash -c '
        cd "$HOME" || exit
        export XDG_RUNTIME_DIR="/run/user/$(id -u)"
        export XDG_CONFIG_HOME="$PRODUCT_ROOT/config" XDG_DATA_HOME="$PRODUCT_ROOT/storage"
        exec "$@"
    ' bash "$@"
}
# Control the product service in the runtime account's systemd instance.
user_service() { sudo -n systemctl --user -M "$service_user@" "$@"; }
# Capture deploy diagnostics before evidence; fail closed if a DB password leaks.
install_checked() {
    if as_product python3 - "$product" "${environment_option[@]}" <<'PRIVATE_INSTALL'
import os
from pathlib import Path
import subprocess
import sys

release = Path(sys.argv[1])
result = subprocess.run(["bash", "./deploy.sh", "install"] + sys.argv[2:], cwd=str(release),
                        stdout=subprocess.PIPE, stderr=subprocess.PIPE, universal_newlines=True, check=False)
credentials = [path.read_text().rstrip("\n") for name in ("password", "pfx-password", "audit/key")
               for path in Path(os.environ["PRODUCT_STATE"]).glob("*/credentials/" + ("" if "/" in name else "*/") + name)
               if path.is_file()]
if any(value and value in result.stdout + result.stderr for value in credentials):
    raise SystemExit("FAIL: deploy output contains a password or key (content withheld)")
sys.stdout.write(result.stdout)
sys.stderr.write(result.stderr)
raise SystemExit(result.returncode)
PRIVATE_INSTALL
    then
        status_release
    else
        return "$?"
    fi
}
# Controller-supplied test source, executed over stdin without changing release trust.
status_retry_source() {
    # STATUS_RETRY_BODY
    :
}
# Controller-supplied source, as above: acceptance/fapolicyd_evidence.py.
fapolicyd_evidence_source() {
    # FAPOLICYD_EVIDENCE_BODY
    :
}
# Print the daemon's counters and the audit events so far. A failure here is
# reported and stops nothing.
fapolicyd_evidence() {
    fapolicyd_evidence_source | sudo -n python3 -I -B - "$run_started" "$service_user" \
        || echo "FAPOLICYD_SAMPLE unavailable: the collection failed"
}
# Query the actual CLI after install; expected version comes from transferred release.
status_release() {
    as_product python3 - "$product" "$product_name" "$bundle" "$version" "$build" <<'STATUS_REPORT'
import json
from pathlib import Path
import re
import subprocess
import sys


def main():
    release, product, selected, version, build = sys.argv[1:]
    result = subprocess.run(
        ["bash", str(Path(release) / "deploy.sh"), "status", "--json"],
        stdout=subprocess.PIPE, stderr=subprocess.PIPE, universal_newlines=True,
        check=False, timeout=90,
    )
    if result.returncode:
        raise ValueError("status failed")
    data = json.loads(result.stdout)
    if data["product"] != product or data["pending"] is not None or not data["components"]:
        raise ValueError("product/pending/empty status")
    rows = data["components"]
    seen = set()
    for row in rows:
        name = row["name"]
        if (not re.fullmatch(r"[a-z0-9]([a-z0-9-]*[a-z0-9])?", name)
                or name in seen or row["unit"] != product + "-" + name + ".service"
                or not re.fullmatch(r"[0-9]+\.[0-9]+\.[0-9]+(-[a-z]+\.[0-9]+)?", row["version"])
                or type(row["build"]) is not int or row["build"] < 1
                or (row["recorded_version"], row["recorded_build"]) != (row["version"], row["build"])
                or row["complete"] is not True or row["state"] != "active"):
            raise ValueError("incomplete or inactive status")
        seen.add(name)
    if not any(row["name"] == selected and (row["version"], row["build"]) == (version, int(build)) for row in rows):
        raise ValueError("installed version differs from transferred release")
    public = [{key: row[key] for key in ("name", "version", "build", "unit", "state")} for row in rows]
    print("PASS: installed component status " + json.dumps(public, sort_keys=True))


try:
    main()
except (OSError, ValueError, TypeError, KeyError, subprocess.TimeoutExpired):
    raise SystemExit("FAIL: installed component status check; details withheld") from None
STATUS_REPORT
}
# List only validated installed component markers, never their private state.
installed_components() {
    as_product python3 - <<'INSTALLED'
import os
import pathlib
import re


def main():
    """Return installed component names after strict name, version and metadata validation."""
    names = []
    home = pathlib.Path(os.environ["PRODUCT_STATE"])
    for path in sorted((home / "installed").glob("*")):
        if (
            not re.fullmatch(r"[a-z0-9]([a-z0-9-]*[a-z0-9])?", path.name)
            or not re.fullmatch(r"[0-9]+\.[0-9]+\.[0-9]+(-[a-z]+\.[0-9]+)?\n[1-9][0-9]*\n", path.read_text())
            or not (home / "metadata" / (path.name + ".json")).is_file()
        ):
            raise SystemExit("FAIL: invalid installed component marker")
        names.append(path.name)
    if not names:
        raise SystemExit("FAIL: no installed component")
    print("\n".join(names))


main()
INSTALLED
}
# Releases reach PROD as RPMs (built on DEV by release-rpm) and
# are installed by the administrator command, as in the production manual;
# the account and port are given as options instead of typed.
tools_installed() {
    rpm -q "$product_name-tools" >/dev/null 2>&1 && return 0
    local tools=("$base/tools/$product_name"-tools-*.noarch.rpm)
    [[ ${#tools[@]} == 1 && -f ${tools[0]} ]]
    sudo -n dnf --disablerepo='*' --setopt=localpkg_gpgcheck=0 -y -q install "${tools[0]}"
}
prepare_release() {
    tools_installed
    sudo -n "$product_name-admin" "$base/rpm-$bundle-$version-$build" \
        --user "$service_user" --port "$port" </dev/null
    product=$(release_tree "$bundle" "$version" "$build")
    test -d "$product"
}
# The administrator command removes a release once a newer one is completed.
retire_release() {
    sudo -n "$product_name-admin" "$base/rpm-$bundle-$version-$build" </dev/null
}
# ./deploy.sh validate must pass for this release before it is installed.
validate_release() {
    local output
    output=$(sudo -n -H -u "$service_user" bash -c 'cd "$1" && exec bash ./deploy.sh validate "${@:2}"' bash "$product" "${environment_option[@]}")
    printf '%s\n' "$output"
    [[ $output == *"[OK] validated $bundle;"* ]] || { echo "FAIL: validate did not pass for $bundle" >&2; return 1; }
}
# Create only missing component configs and credentials; upgrades reuse them.
install_configuration() {
    local component components existing
    components=$bundle
    for component in $components; do
        existing=0
        if sudo -n test -e "$state/$component/config.yaml"; then existing=1; fi
        as_product bash "$product/deploy.sh" init-config "$component" "${environment_option[@]}"
        # The component that accepts routes is the gateway; edit its new config first.
        if [[ $existing == 0 ]] && as_product python3 -c 'import sys, yaml; sys.exit("routes" not in yaml.safe_load(open(sys.argv[1]))["accepts"])' "$product/bundle.yaml"; then
        as_product python3 - "$state/$component/config.yaml" "$prod_ip" "$prod_host" "$port" <<'CONFIG'
import pathlib
import sys
import yaml


def main():
    """Edit the newly initialized gateway explicitly before initializing dependents."""
    path = pathlib.Path(sys.argv[1])
    with path.open() as stream:
        config = yaml.safe_load(stream)
    config.update(IP_ADDRESS=sys.argv[2], PUBLIC_ORIGIN="https://{}:{}".format(sys.argv[3], sys.argv[4]), HTTPS_PORT=int(sys.argv[4]))
    with path.open("w") as stream:
        yaml.safe_dump(config, stream)
    print("PASS: initial gateway settings edited: " + str(path))


main()
CONFIG
        fi
        demo_credentials "$component"
    done
}
# Demo provisioning on the target. The demo script is not in product bundles;
# the runner copies dev/generate-certificates.sh to $base and it runs on stdin.
# The renamed product reuses the demo script
# under the demo name, then moves the result; mirrors renamed_product.NAMES.
demo_credentials() {
    local component=$1 demo
    case "$component" in
        gateway) demo=platform;;
        login-service) demo=identity;;
        orders) demo=app1;;
        inventory) demo=app2;;
        manual) demo=help;;
        *) demo=$component;;
    esac
    if [[ $demo == "$component" ]]; then
        as_product bash -s -- --root "$state" "$component" "$prod_host" < "$base/generate-certificates.sh"
        return
    fi
    if sudo -n test -e "$state/$demo/credentials"; then
        echo "FAIL: unexpected demo credential directory for $component" >&2; return 1
    fi
    # Move existing credentials back so the script preserves them byte-for-byte.
    if sudo -n test -e "$state/$component/credentials"; then
        as_product mkdir -m 700 -p "$state/$demo"
        as_product mv "$state/$component/credentials" "$state/$demo/credentials"
    fi
    as_product bash -s -- --root "$state" "$demo" "$prod_host" < "$base/generate-certificates.sh"
    as_product mkdir -m 700 -p "$state/$component"
    as_product mv "$state/$demo/credentials" "$state/$component/credentials"
    as_product rmdir "$state/$demo"
}
# Replace the CA in the two public files app3's backend trusts the proxy through.
whoami_trust_chain() {
    local name
    for name in root.crt ca.crt; do
        as_product install -m 0600 "$1" "$state/app3/credentials/trust-chain/$name"
    done
}
# app3's answer to a sign-in start from PROD itself: HTTP status and redirect target.
whoami_login() {
    as_product curl --noproxy '*' --cacert "$state/PKI/private/ca.crt" \
        --resolve "$prod_host:$port:$prod_ip" --silent --show-error --max-time 30 \
        --output /dev/null --write-out '%{http_code} %{redirect_url}' "https://$prod_host:$port/app3/auth/login"
}
# Set app3's IDENTITY_INTERNAL_URL and trust-chain source, then reinstall its release.
# whoami_since marks where the new backend's log starts.
whoami_configure() {
    as_product python3 - "$state/app3/config.yaml" "$1" <<'WHOAMI_CONFIG'
import sys
import yaml

path, value = sys.argv[1:]
with open(path) as stream:
    config = yaml.safe_load(stream)
config["IDENTITY_INTERNAL_URL"] = value
with open(path, "w") as stream:
    yaml.safe_dump(config, stream)
print("PASS: app3 IDENTITY_INTERNAL_URL set to " + (value or "empty (public origin)"))
WHOAMI_CONFIG
    whoami_trust_chain "$2"
    whoami_since=$(date -u +%Y-%m-%dT%H:%M:%SZ)
    install_checked
    healthy
}
# Read the current backend's log (since whoami_since when set) into whoami_output,
# bounded and never printed; a failed read stops the step.
whoami_backend_log() {
    local -a since=()
    if [[ -n ${whoami_since:-} ]]; then since=(--since "$whoami_since"); fi
    if ! whoami_output=$(as_product podman logs "${since[@]}" --tail 5000 app3-whoami-backend 2>&1); then
        echo 'FAIL: could not read the app3 backend log' >&2
        exit 1
    fi
}
# Print the first match of a fixed pattern in the backend log; no match prints nothing.
whoami_log() {
    whoami_backend_log
    grep -o -m1 -E "$1" <<< "$whoami_output" || true
}
# The smoke test's last request is an OIDC error response with whoami_marker in
# error_description and error_uri (dev/whoami-smoke-test.py LOG_MARKER). The
# backend must log it only as its fixed failure line.
whoami_marker=whoami-log-marker-7f3c
whoami_log_safety() {
    grep -q 'OIDC sign-in failed: OpenIdConnectProtocolException' <<< "$1" \
        || { echo 'FAIL: the OIDC error response was not logged as a fixed line'; exit 1; }
    if grep -q -F "$whoami_marker" <<< "$1"; then
        echo 'FAIL: protocol error text reached the app3 backend log'; exit 1
    fi
    echo 'PASS: the OIDC error response is logged without its error_description or error_uri'
}
# Collect audit with separate streams and accept only the documented empty result.
audit_events() {
    sudo -n python3 - "$start_date" "$start_time" "$1" <<'AUDIT'
import os
import subprocess
import sys


def collect():
    """Log the audit streams and reject errors or denials in check mode."""
    result = subprocess.run(
        ["ausearch", "--input-logs", "-m", "FANOTIFY,AVC,USER_AVC", "-ts",
         sys.argv[1], sys.argv[2], "-i"],
        stdout=subprocess.PIPE, stderr=subprocess.PIPE, universal_newlines=True,
        check=False, env=dict(os.environ, LC_ALL="C"))
    print(result.stdout, end="")
    print(result.stderr, end="", file=sys.stderr)
    if result.returncode == 1 and not result.stdout.strip() and result.stderr.strip() == "<no matches>":
        print("PASS: no FANOTIFY/AVC events since run start")
        return
    if result.returncode or not result.stdout.strip():
        raise SystemExit("FAIL: audit lookup failed or returned empty stdout")
    if sys.argv[3] == "check":
        raise SystemExit("FAIL: FANOTIFY/AVC events recorded since run start")


collect()
AUDIT
}
# The evidence comes first, so it exists when the check fails, and the check
# sees every event the evidence saw. audit_events' status is the result.
audit_with_evidence() {
    # Use VM local time for ausearch, derived from the recorded controller epoch.
    start_date=$(LC_ALL=C date -d "@$run_started" +%x)
    start_time=$(date -d "@$run_started" +%H:%M:%S)
    if [[ $role == PROD ]]; then fapolicyd_evidence; fi
    printf 'FANOTIFY/AVC evidence since %s %s (VM local time)\n' "$start_date" "$start_time"
    audit_events "$1"
}
# Preserve safe launcher evidence before reboot discards the volatile journal.
health_launch_diagnostics() {
    sudo -n "${as_root_env[@]}" python3 - "$run_started" <<'LAUNCH_DIAGNOSTICS'
import json
import os
import pathlib
import pwd
import re
import subprocess
import sys

UNIT = re.compile(r"\b[0-9a-f]{64}(?:-[0-9a-f]+)?(?:-startup)?\.service\b")
PROPERTIES = ("LoadState", "ActiveState", "SubState", "Result", "MainPID",
              "ExecMainPID", "ExecMainCode", "ExecMainStatus", "ExecStart")
EXEC_ERROR = re.compile(
    r"Failed (?:at step [A-Z_]+ spawning|to execute) /usr/bin/podman: "
    r"(?:Operation not permitted|Permission denied|No such file or directory)")
EXIT_ERROR = re.compile(r"Main process exited, code=exited, status=\d+/[A-Z_]+")
RESULT_ERROR = re.compile(r"Failed with result '(?:exit-code|signal|core-dump|timeout|resources|protocol)'")


def command(arguments):
    """Read separate streams without printing unfiltered journal or unit data."""
    result = subprocess.run(arguments, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                            universal_newlines=True, check=False, timeout=30)
    print(result.stderr or "", end="", file=sys.stderr)
    if result.returncode:
        raise RuntimeError("Launch diagnostics command failed: " + arguments[0]
                           + " exit " + str(result.returncode))
    return result.stdout


def journal_events(output):
    """Keep only recognized systemd failures and safe identifiers from journal JSON."""
    events, units = [], set()
    for line in output.splitlines():
        try:
            row = json.loads(line)
            if not isinstance(row, dict) or not isinstance(row.get("MESSAGE"), str):
                raise ValueError("Invalid journal fields")
        except (TypeError, ValueError):
            raise RuntimeError("Invalid journal JSON in launch diagnostics") from None
        names = set()
        for key in ("USER_UNIT", "UNIT", "_SYSTEMD_USER_UNIT", "OBJECT_SYSTEMD_USER_UNIT", "MESSAGE"):
            if isinstance(row.get(key), str):
                names.update(UNIT.findall(row[key]))
        units.update(names)
        errors = [match.group(0) for pattern in (EXEC_ERROR, EXIT_ERROR, RESULT_ERROR)
                  for match in [pattern.search(row["MESSAGE"])] if match]
        if not errors:
            continue
        event = {"units": sorted(names), "errors": errors}
        for key in ("__REALTIME_TIMESTAMP", "_PID", "OBJECT_PID"):
            value = row.get(key)
            if isinstance(value, str) and value.isdigit():
                event[key] = value
        for key, allowed in (("_EXE", ("/usr/lib/systemd/systemd", "/usr/bin/podman")),
                             ("_COMM", ("systemd", "(podman)", "podman"))):
            if row.get(key) in allowed:
                event[key] = row[key]
        events.append(event)
    return events, units


def unit_state(name, output):
    """Project loaded launcher state or mark removed transient units unavailable."""
    values = {}
    for line in output.splitlines():
        key, separator, value = line.partition("=")
        if not separator or key not in PROPERTIES or key in values:
            raise RuntimeError("Invalid systemd properties in launch diagnostics")
        values[key] = value
    missing = set(PROPERTIES) - set(values)
    if missing and not (values.get("LoadState") == "not-found" and missing == {"ExecStart"}):
        raise RuntimeError("Missing systemd properties in launch diagnostics")
    result = {"unit": name}
    for key, value in values.items():
        if key == "ExecStart":
            match = re.search(r"path=/usr/bin/podman ; argv\[\]=/usr/bin/podman healthcheck run ([0-9a-f]{64}) ;", value)
            result[key] = ("/usr/bin/podman healthcheck run " + match.group(1)
                           if match else "withheld: not the expected healthcheck command")
        elif re.fullmatch(r"[A-Za-z0-9_-]*", value):
            result[key] = value
        else:
            raise RuntimeError("Invalid systemd state value in launch diagnostics")
    if result["LoadState"] == "not-found":
        return {"unit": name, "LoadState": "not-found",
                "evidence": "unavailable: transient unit removed"}
    return result


def main():
    """Collect read-only launcher state and failures without application messages or environments."""
    try:
        user = pwd.getpwnam(os.environ["SERVICE_USER"])
    except KeyError:
        print("LAUNCH_DIAGNOSTICS: service user absent; no product launcher to inspect")
        return
    print("LAUNCH_DIAGNOSTICS boot_id=" + pathlib.Path("/proc/sys/kernel/random/boot_id").read_text().strip())
    print(command(["journalctl", "--list-boots", "--no-pager"]), end="")
    # Without --all, journalctl replaces fields over 4096 bytes with JSON null.
    # Keep complete input private; journal_events prints only safe projections.
    output = command(["journalctl", "--since", "@" + sys.argv[1],
                      "_UID=" + str(user.pw_uid), "--output=json", "--all", "--no-pager"])
    events, units = journal_events(output)
    print("LAUNCH_JOURNAL records=" + str(len(output.splitlines())))
    for event in events:
        print("LAUNCH_EVENT " + json.dumps(event, sort_keys=True))
    print("LAUNCH_EVENTS count=" + str(len(events)))
    listing = command(["systemctl", "--user", "-M", os.environ["SERVICE_USER"] + "@", "list-units",
                       "--all", "--type=service", "--plain", "--no-legend", "--no-pager"])
    units.update(UNIT.findall(listing))
    print("LAUNCH_UNITS count=" + str(len(units)))
    for name in sorted(units):
        output = command(["systemctl", "--user", "-M", os.environ["SERVICE_USER"] + "@", "show", name]
                         + ["--property=" + key for key in PROPERTIES])
        print("LAUNCH_UNIT " + json.dumps(unit_state(name, output), sort_keys=True))
    print("PASS: read-only launcher diagnostics collected; unrecognized messages and arguments withheld")


if __name__ == "__main__":
    try:
        main()
    except (OSError, RuntimeError, subprocess.TimeoutExpired) as error:
        raise SystemExit("FAIL: " + str(error))
LAUNCH_DIAGNOSTICS
}
# Name, type, size and mode of every login-home entry; never file contents.
home_inventory() {
    local home
    home=$(getent passwd "$service_user" | cut -d: -f6)
    sudo -n find "$home" -xdev -printf '%P %y %s %m\n' | LC_ALL=C sort
}

# Validate the VM role's fapolicyd, SELinux and firewalld profile.
profile() {
    selinux=$(getenforce)
    firewall=$(systemctl show firewalld -p ActiveState --value)
    policy=$(systemctl show fapolicyd -p ActiveState --value)
    enabled=$(systemctl show fapolicyd -p UnitFileState --value)
    printf 'PROFILE %s fapolicyd=%s unit=%s SELinux=%s firewalld=%s\n' "$role" "$policy" "$enabled" "$selinux" "$firewall"
    test "$selinux" = Enforcing
    test "$firewall" = active
    if [[ $role == DEV ]]; then
        test "$policy" = inactive
        test "$enabled" = disabled
    else
        test "$role" = PROD
        test "$policy" = active
    fi
}
# Log OS, tool and boot data after the profile check.
facts() {
    profile
    cat /etc/os-release
    podman --version
    systemctl --version
    python3 -c 'import yaml; print("PyYAML", yaml.__version__)'
    printf 'boot_id='; cat /proc/sys/kernel/random/boot_id
    getenforce
    test "$(getenforce)" = Enforcing
    sudo -n systemctl is-active firewalld
    df -h "$HOME"
}
# Wait for automatic start after reboot without starting or restarting the service.
wait_boot_service() {
    # The components in $1, or all that are installed.
    local component components
    components=${1:-$(installed_components)}
    for component in $components; do
    for _ in {1..120}; do
        status=0
        service=$(user_service is-active "$product_name-$component.service") || status=$?
        printf 'boot-service state=%s exit=%s\n' "$service" "$status"
        case "$service:$status" in
            active:0) break;;
            failed:*)
                user_service status --no-pager "$product_name-$component.service" || true
                echo 'FAIL: product service failed after reboot'; return 1;;
            activating:3|inactive:3) sleep 2;;
            *) echo 'FAIL: unexpected service state or command failure'; return 1;;
        esac
    done
    if [[ $service != active || $status != 0 ]]; then
        user_service status --no-pager "$product_name-$component.service" || true
        echo 'FAIL: product service did not become active within 240s'; return 1
    fi
    done
}
# Confirm blocked internet without accepting missing tools as network evidence.
offline() {
    sudo -n systemctl is-active podman-offline-isolation.service
    sudo -n nft list table inet podman_offline
    # Require the expected network failure, never missing tools, auth errors or success.
    if curl --noproxy '*' -m5 -sS https://registry-1.docker.io/v2/; then
        echo 'FAIL: registry reachable'; exit 1
    else
        status=$?
        case "$status" in 5|6|7|28) echo "PASS: registry blocked (exit $status)";;
            *) echo "FAIL: unexpected curl exit $status"; exit 1;; esac
    fi
    python3 - <<'PY'
import socket
socket.setdefaulttimeout(5)
try:
    socket.getaddrinfo("registry-1.docker.io", 443)
except socket.gaierror:
    print("PASS: public DNS lookup failed")
else:
    raise SystemExit("FAIL: public DNS resolved")
PY
    # Check prerequisites separately: a missing binary is not proof of isolation.
    sudo -n podman version >/dev/null
    status=0
    # FD 3 keeps stdout; only stderr is captured to validate the network error.
    { probe_error=$(timeout 20 sudo -n podman pull docker.io/library/busybox 2>&1 1>&3) || status=$?; } 3>&1
    printf '%s\n' "$probe_error" | sed 's/^/pull-probe: /' >&2
    case "$status" in
        124) ;;
        125)
            if ! grep -Eqi 'lookup|dial tcp|i/o timeout|connection refused|network is unreachable|no such host' <<< "$probe_error"; then
                echo 'FAIL: pull failed for a reason other than network isolation'; exit 1
            fi;;
        0) echo 'FAIL: public image pulled'; exit 1;;
        *) echo "FAIL: unexpected pull exit $status"; exit 1;;
    esac
    echo "PASS: public pull failed (exit $status)"
}
# Check only the demo's public layer marker, never a complete environment.
config_layers() {
    local mode=$1 expected=defaults
    local -a run_python=(python3)
    if [[ $mode == prod ]]; then run_python=(as_product python3); fi
    # Scenario input written by the app1 upgrade step: that release is deployed
    # with a target environment file that overrides the marker.
    if [[ $mode == prod && -f $base/expected-app1-layer ]]; then
        expected=$(cat "$base/expected-app1-layer")
    fi
    "${run_python[@]}" - "$mode" "$expected" <<'CONFIG_LAYERS'
import os
from pathlib import Path
import subprocess
import sys
import yaml


def check_layers(paths, mode, first, second, installed=(), expected="defaults"):
    """Check selected layer and sibling isolation in rendered and running containers.

    In prod only components without a completion marker may lack a consumer, so a
    missing or misnamed installed app cannot pass without being checked.
    expected is the first component's marker: the release default, or the
    scenario's environment override after the app1 upgrade.
    """
    docs = []
    for path in paths:
        docs.extend(doc for doc in yaml.safe_load_all(path.read_text()) if doc)
    maps = {doc["metadata"]["name"]: doc.get("data", {}) for doc in docs if doc.get("kind") == "ConfigMap"}
    pods = {doc["metadata"]["name"]: doc for doc in docs if doc.get("kind") == "Pod"}
    # There is no per-component dev layer: dev and prod use the
    # release default (or a build environment's override), and the sibling must
    # not receive the setting.
    for component in (first, second):
        pod = pods.get(component + "-todo")
        if pod is None:
            if mode == "dev":
                raise RuntimeError("Missing dev layer consumer: " + component)
            if component in installed:
                raise RuntimeError("Missing installed layer consumer: " + component)
            continue  # PROD owner/help-only scenarios have no app containers.
        consumers = [item for item in pod["spec"]["containers"] if item["name"] == "backend"]
        if len(consumers) != 1:
            raise RuntimeError("Missing layer consumer: " + component)
        container = consumers[0]
        data = {}
        for source in container.get("envFrom", []):
            data.update(maps.get(source.get("configMapRef", {}).get("name"), {}))
        if component == first:
            if data.get("DEMO_CONFIG_LAYER") != expected:
                raise RuntimeError("Wrong rendered config layer: " + component)
            command = ["printenv", "DEMO_CONFIG_LAYER"]
        else:
            if "DEMO_CONFIG_LAYER" in data:
                raise RuntimeError("Component dev setting leaked to sibling")
            command = ["sh", "-c", 'test "${DEMO_CONFIG_LAYER+x}" != x']
        result = subprocess.run(["podman", "exec", component + "-todo-backend"] + command,
                                stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                universal_newlines=True, check=False, timeout=10)
        if result.returncode or (component == first and result.stdout.rstrip("\n") != expected):
            raise RuntimeError("Wrong running config layer or sibling leakage: " + component)
    print("PASS: component dev layer and sibling isolation (" + mode + ")")


def main():
    mode, expected = sys.argv[1:3]
    if mode not in ("dev", "prod"):
        raise RuntimeError("Unknown config layer mode")
    paths = ([Path("build/install.yaml")] if mode == "dev" else
             sorted(Path(os.environ["PRODUCT_ROOT"], "config/containers/systemd").glob(os.environ["PRODUCT_NAME"] + "-*.yaml")))
    if not paths:
        raise RuntimeError("Missing rendered config layer inputs")
    first, second = (("orders", "inventory") if os.environ["PRODUCT_NAME"] == "shop" else ("app1", "app2"))
    installed = ({path.name for path in (Path(os.environ["PRODUCT_STATE"]) / "installed").glob("*")} if mode == "prod" else ())
    if first != "app1":
        expected = "defaults"
    check_layers(paths, mode, first, second, installed, expected)


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, KeyError, TypeError, RuntimeError, yaml.YAMLError, subprocess.TimeoutExpired):
        raise SystemExit("FAIL: component config layer check (details withheld)")
CONFIG_LAYERS
}
# The audit key handoff: a running Identity has a nonempty Audit__Key, and the
# running app1 backend's AUDIT_KEY_SHA256 is the SHA-256 of exactly those
# bytes, as 64 lowercase hexadecimal characters. Reads what the containers got
# at their ordinary start (podman exec printenv), prints only a verdict, never
# a value.
audit_digest() {
    local mode=$1
    local -a run_python=(python3)
    if [[ $mode == prod ]]; then run_python=(as_product python3); fi
    "${run_python[@]}" - "$mode" <<'AUDIT_DIGEST'
import hashlib
import os
from pathlib import Path
import subprocess
import sys


def value(container, name):
    """The variable as the running container has it; printenv adds one newline."""
    result = subprocess.run(["podman", "exec", container, "printenv", name],
                            stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                            check=False, timeout=15)
    if result.returncode == 1:  # printenv: the variable is not set
        raise RuntimeError(name + " is not set in " + container
                           + "; this revision's components do not deliver it")
    if result.returncode:
        raise RuntimeError("Cannot read " + name + " in " + container
                           + " (exit " + str(result.returncode) + ")")
    return result.stdout[:-1] if result.stdout.endswith(b"\n") else result.stdout


def main():
    mode = sys.argv[1]
    identity, app = (("login-service", "orders") if os.environ["PRODUCT_NAME"] == "shop"
                     else ("identity", "app1"))
    if mode == "prod":
        installed = {path.name for path in (Path(os.environ["PRODUCT_STATE"]) / "installed").glob("*")}
        if app not in installed:
            print("PASS: audit key digest not applicable; " + app + " is not installed")
            return
    key = value(identity + "-server-app", "Audit__Key")
    if not key:
        raise RuntimeError(identity + "'s Audit__Key is empty")
    digest = value(app + "-todo-backend", "AUDIT_KEY_SHA256")
    if digest != hashlib.sha256(key).hexdigest().encode("ascii"):
        raise RuntimeError(app + "'s AUDIT_KEY_SHA256 is not the lowercase SHA-256 of "
                           + identity + "'s Audit__Key")
    received = subprocess.run(["podman", "exec", app + "-todo-backend", "printenv"],
                              stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                              check=False, timeout=15)
    if received.returncode or key in received.stdout:
        raise RuntimeError(app + "'s environment holds the audit key itself, or cannot be read")
    print("PASS: " + app + " has the SHA-256 of " + identity + "'s audit key, not the key (" + mode + ")")


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, KeyError, RuntimeError, subprocess.TimeoutExpired) as error:
        raise SystemExit("FAIL: " + str(error))
AUDIT_DIGEST
}
seed_content() {
    local mode=$1
    local -a run_python=(python3)
    if [[ $mode == prod ]]; then run_python=(as_product python3); fi
    "${run_python[@]}" - "$mode" "${2:-}" <<'SEED_CONTENT'
import os
from pathlib import Path
import re
import subprocess
import sys


def check_rows(output, mode, expected):
    rows = ["reference|" + expected]
    if output.splitlines() != rows:
        raise RuntimeError("Missing, stale or unexpected demo seed rows")
    for row in rows:
        print("SEED " + row)


def check_report_login(component, password_file, expected):
    """MOUNTS: the seed SQL file, rendered with the generated password, made the login.

    The password goes to psql on stdin, never in argv; a wrong password must fail,
    so the login proves the substituted value, not a trust rule. Each failure
    names its cause with a fixed message, never a value.
    """
    if not password_file.is_file():
        raise RuntimeError("Report login: generated password file is missing")
    password = password_file.read_bytes().decode("utf-8").rstrip("\n")
    seed = component + "-todo-seed-database"
    mounts = subprocess.run(["podman", "inspect", "--format", "{{range .Mounts}}{{.Destination}}\n{{end}}", seed],
                            stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                            universal_newlines=True, check=False, timeout=15)
    if mounts.returncode:
        raise RuntimeError("Report login: cannot inspect " + seed)
    if "/seed-secret/020-report-role.sql" not in mounts.stdout.splitlines():
        raise RuntimeError("Report login: " + seed + " has no /seed-secret/020-report-role.sql mount; mounts: "
                           + " ".join(sorted(mounts.stdout.split())))
    role = 'exec psql -X -A -t -U "$POSTGRES_USER" -d "$POSTGRES_DB" -v ON_ERROR_STOP=1 -c "SELECT count(*) FROM pg_roles WHERE rolname = \'todo_report\'"'
    result = subprocess.run(["podman", "exec", component + "-postgres-db", "sh", "-ec", role],
                            stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                            universal_newlines=True, check=False, timeout=15)
    if result.returncode or result.stdout.strip() != "1":
        raise RuntimeError("Report login: role todo_report does not exist (the mounted SQL did not run)")
    # The postgres image trusts 127.0.0.1 and ::1 (initdb's default), so a login
    # there accepts any password. Connect to the container's own address, where
    # the image's last pg_hba.conf line requires scram-sha-256.
    script = ('address=$(hostname -i | tr " " "\\n" | grep -v -e "^127\\." -e "^::1$" | head -n 1); '
              '[ -n "$address" ] || exit 97; '
              'PGPASSWORD="$(cat)"; export PGPASSWORD; exec psql -X -A -t -h "$address" -U todo_report -d "$POSTGRES_DB" -v ON_ERROR_STOP=1 -c "SELECT value FROM demo_seed WHERE name = \'reference\'"')
    for value, accepted in ((password, True), ("wrong-" + password, False)):
        result = subprocess.run(["podman", "exec", "-i", component + "-postgres-db", "sh", "-ec", script],
                                input=value, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                universal_newlines=True, check=False, timeout=15)
        if password in result.stdout + result.stderr:
            raise RuntimeError("Report login: output contains the password")
        if result.returncode == 97:
            raise RuntimeError("Report login: the database container has no non-loopback address")
        if accepted and result.returncode:
            raise RuntimeError("Report login: the generated password was refused (exit "
                               + str(result.returncode) + ")")
        if accepted and result.stdout.strip() != expected:
            raise RuntimeError("Report login: unexpected query result")
        if not accepted and result.returncode == 0:
            raise RuntimeError("Report login: a wrong password was accepted (no password check)")
        # Only PostgreSQL's own refusal proves the password was checked; a stopped
        # container, a missing psql or a refused connection must not count.
        if not accepted and 'password authentication failed for user "todo_report"' not in result.stderr:
            raise RuntimeError("Report login: the wrong password failed for another reason (exit "
                               + str(result.returncode) + "), not a password check")
    print("PASS: MOUNTS SQL file created todo_report with the generated password (" + component + ")")


def installed_release(state, product_root, product, component):
    """The installed release tree named by the two-line marker (version, build), or None."""
    marker = state / "installed" / component
    if not marker.exists():
        return None
    match = re.fullmatch(r"([0-9]+\.[0-9]+\.[0-9]+(?:-[a-z]+\.[0-9]+)?)\n([1-9][0-9]*)\n", marker.read_text())
    if not match:
        raise RuntimeError("Invalid installed seed component version")
    return product_root / "releases" / (product + "-" + component + "-" + match.group(1) + "-" + match.group(2))


def main():
    mode, forced = sys.argv[1:]
    component = "orders" if os.environ["PRODUCT_NAME"] == "shop" else "app1"
    if mode == "prod":
        root = installed_release(Path(os.environ["PRODUCT_STATE"]), Path(os.environ["PRODUCT_ROOT"]),
                                 os.environ["PRODUCT_NAME"], component)
        if root is None:
            return
    elif mode == "dev":
        root = Path.cwd()
    else:
        raise RuntimeError("Invalid seed check mode")
    text = (root / "components" / component / "files/sql/010-reference.sql").read_text()
    values = re.findall(r"'reference', '(release-v[12])'", text)
    if len(values) != 1 or (forced and values[0] != forced):
        raise RuntimeError("Wrong selected release seed content")
    script = 'export PGPASSWORD="$(cat "$POSTGRES_PASSWORD_FILE")"; exec psql -X -A -t -F "|" -h 127.0.0.1 -U "$POSTGRES_USER" -d "$POSTGRES_DB" -v ON_ERROR_STOP=1 -c "SELECT name, value FROM demo_seed WHERE name IN (\'reference\', \'dev-sample\') ORDER BY name"'
    result = subprocess.run(["podman", "exec", component + "-postgres-db", "sh", "-ec", script],
                            stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                            universal_newlines=True, check=False, timeout=15)
    if result.returncode:
        raise RuntimeError("Demo seed query failed")
    check_rows(result.stdout, mode, values[0])
    print("PASS: current release seed rows (" + mode + ")")
    state = Path(os.environ["PRODUCT_STATE"]) if mode == "prod" else Path("build/dev")
    check_report_login(component, state / component / "credentials/report/password", values[0])


if __name__ == "__main__":
    try:
        main()
    except RuntimeError as error:
        # Only fixed messages; values never reach them.
        raise SystemExit("FAIL: demo seed content check: " + str(error))
    except (OSError, ValueError, KeyError, TypeError, subprocess.TimeoutExpired):
        raise SystemExit("FAIL: demo seed content check (details withheld)")
SEED_CONTENT
}
# Wait for all manifest-defined app containers and their Podman health status.
healthy() {
    local component components
    components=$(installed_components)
    for component in $components; do user_service is-active "$product_name-$component.service"; done
    # The scenario's own public address: the expected value never comes from
    # what the product rendered.
    as_product python3 - "https://$prod_host:$port" <<'HEALTHY'
import json
import os
import pathlib
import subprocess
import sys
import time
import yaml


def podman(arguments):
    """Read Podman stdout without private inspect content, and log stderr on every outcome."""
    result = subprocess.run(["podman"] + arguments, stdout=subprocess.PIPE,
                            stderr=subprocess.PIPE, universal_newlines=True,
                            check=False, timeout=10)
    print(result.stderr or "", end="", file=sys.stderr)
    if result.returncode:
        raise RuntimeError("Podman check failed: exit " + str(result.returncode))
    return result.stdout


def expected_containers(path):
    """Read unique app and init-container names from the installed Pod YAML."""
    expected, init = set(), set()
    with path.open() as stream:
        for doc in yaml.safe_load_all(stream):
            if not isinstance(doc, dict) or doc.get("kind") != "Pod":
                continue
            pod = doc["metadata"]["name"]
            for group, target in (("containers", expected), ("initContainers", init)):
                for container in doc["spec"].get(group, []):
                    name = pod + "-" + container["name"]
                    if name in expected or name in init:
                        raise RuntimeError("Duplicate expected container name: " + name)
                    target.add(name)
    if not expected:
        raise RuntimeError("No app containers in the installed YAML")
    return expected, init


def states(expected, init):
    """Require the exact container inventory and return only public health fields."""
    ids = podman(["ps", "-aq"]).splitlines()
    if not ids or any(not value.strip() for value in ids):
        raise RuntimeError("Missing container inventory")
    rows = json.loads(podman(["inspect", "--format", "json"] + ids))
    if not isinstance(rows, list) or not rows:
        raise RuntimeError("Invalid inspect list")
    found = {}
    for row in rows:
        if type(row["IsInfra"]) is not bool or type(row["IsService"]) is not bool:
            raise RuntimeError("Invalid inventory flags")
        if row["IsInfra"] or row["IsService"]:
            continue
        name = row["Name"]
        if name in init:
            continue
        if name not in expected or name in found:
            raise RuntimeError("Unknown or duplicate container: " + str(name))
        state = row["State"]
        running, health = state["Status"], state["Health"]["Status"]
        if not isinstance(running, str) or health not in ("starting", "healthy", "unhealthy"):
            raise RuntimeError("Invalid health status: " + name)
        found[name] = (running, health)
    if set(found) != expected:
        raise RuntimeError("Missing containers: " + ", ".join(sorted(expected - set(found))))
    return found


def check_images(paths):
    """Each app container runs the image its installed YAML names."""
    expected = {}
    for path in paths:
        for doc in yaml.safe_load_all(path.read_text()):
            if not isinstance(doc, dict) or doc.get("kind") != "Pod":
                continue
            for container in doc["spec"].get("containers", []):
                expected[doc["metadata"]["name"] + "-" + container["name"]] = container["image"]
    # Only Name and ImageName are read; inspect output is never printed.
    rows = json.loads(podman(["inspect", "--format", "json"] + sorted(expected)))
    running = {row["Name"]: row["ImageName"] for row in rows}
    for name, image in sorted(expected.items()):
        if running.get(name) != image:
            raise RuntimeError("Container " + name + " does not run " + image)
    print("PASS: each of {} app containers runs the image its installed YAML names".format(len(expected)))


def check_configmap_inline(paths):
    """Verify the demo's public inline value inside its actual consumer container.

    The expected value is the scenario's public endpoint (argument 1,
    https://<host>:<port>), never one derived from the rendered ConfigMap: a
    consistently wrong rendering would otherwise match itself.
    """
    expected = sys.argv[1]
    checked = 0
    for path in paths:
        docs = list(yaml.safe_load_all(path.read_text()))
        maps = {doc["metadata"]["name"]: doc.get("data", {}) for doc in docs if doc and doc.get("kind") == "ConfigMap"}
        for doc in docs:
            if not doc or doc.get("kind") != "Pod":
                continue
            for container in doc["spec"].get("containers", []):
                for source in container.get("envFrom", []):
                    data = maps.get(source.get("configMapRef", {}).get("name"), {})
                    if "PUBLIC_ENDPOINT" not in data:
                        continue
                    if data["PUBLIC_ENDPOINT"] != expected:
                        raise RuntimeError("Inline ConfigMap endpoint was rendered incorrectly")
                    name = doc["metadata"]["name"] + "-" + container["name"]
                    actual = podman(["exec", name, "printenv", "PUBLIC_ENDPOINT"])
                    if actual.strip() != expected:
                        raise RuntimeError("Inline ConfigMap endpoint did not reach its container")
                    checked += 1
    if not checked:
        raise RuntimeError("Missing inline ConfigMap runtime coverage")
    print("PASS: inline ConfigMap PUBLIC_ENDPOINT matches its running consumer")


def main():
    """Wait up to 150 seconds for healthy; reject inventory, command and parse errors at once."""
    folder = pathlib.Path(os.environ["PRODUCT_ROOT"], "config/containers/systemd")
    paths = sorted(folder.glob(os.environ["PRODUCT_NAME"] + "-*.yaml"))
    if not paths:
        raise RuntimeError("No installed component YAML")
    expected, init = set(), set()
    for path in paths:
        names, initial = expected_containers(path)
        if (expected | init) & (names | initial):
            raise RuntimeError("Duplicate container names across components")
        expected.update(names)
        init.update(initial)
    deadline = time.monotonic() + 150
    while True:
        current = states(expected, init)
        for name, (running, health) in sorted(current.items()):
            print("HEALTH {} state={} health={}".format(name, running, health), flush=True)
            if running != "running" or health == "unhealthy":
                raise RuntimeError("Container is not healthy: " + name)
        if all(health == "healthy" for _, health in current.values()):
            check_images(paths)
            check_configmap_inline(paths)
            print("PASS: all {} app containers are running and healthy".format(len(expected)))
            return
        if time.monotonic() >= deadline:
            raise RuntimeError("Health status still starting after 150s")
        time.sleep(min(2, max(0, deadline - time.monotonic())))


if __name__ == "__main__":
    try:
        main()
    except yaml.YAMLError:
        # Its message can quote the file, which holds Secrets.
        raise SystemExit("FAIL: an installed YAML file is invalid (details withheld)") from None
    except (OSError, ValueError, KeyError, TypeError, RuntimeError, subprocess.TimeoutExpired) as error:
        raise SystemExit("FAIL: " + str(error))
HEALTHY
    config_layers prod
    seed_content prod
}
# The bundle's installed YAML names this image for one of its app containers.
expected_image() {
    as_product python3 - "$install_root/config/containers/systemd/$product_name-$bundle.yaml" "$1" <<'EXPECTED_IMAGE'
import sys
import yaml

with open(sys.argv[1]) as stream:
    images = [container["image"] for doc in yaml.safe_load_all(stream)
              if isinstance(doc, dict) and doc.get("kind") == "Pod"
              for container in doc["spec"].get("containers", [])]
if sys.argv[2] not in images:
    raise SystemExit("FAIL: the installed YAML does not name " + sys.argv[2])
print("PASS: the installed YAML names " + sys.argv[2])
EXPECTED_IMAGE
}
# Wait for the backend through the HTTPS proxy before authenticated marker checks.
wait_backend() {
    for _ in {1..30}; do
        status=0
        http=$(as_product curl --noproxy '*' --cacert "$state/PKI/private/ca.crt" \
            --resolve "$prod_host:$port:$prod_ip" --silent --show-error --max-time 5 \
            --output /dev/null --write-out '%{http_code}' "https://$prod_host:$port/app1/api/health") || status=$?
        printf 'backend-health HTTP=%s exit=%s\n' "$http" "$status"
        if [[ $status == 0 && $http == 200 ]]; then
            echo 'PASS: backend ready through HTTPS proxy'; return
        fi
        sleep 2
    done
    echo 'FAIL: backend did not become ready through HTTPS proxy'
    return 1
}
# Every DEV build after the source clone signs its bundles with the lab key.
# The documented host baseline (README, fapolicyd): the smallest supported
# subject cache, which makes evictions of starting processes rarer, and an existing
# ordinary login account (home under /home, bash), created here only because
# the lab VM is disposable; production uses an existing one.
lab_host_baseline() {
    sudo -n sed -i -E 's/^[[:space:]]*subj_cache_size[[:space:]]*=.*/subj_cache_size = 16381/' /etc/fapolicyd/fapolicyd.conf
    sudo -n grep -qx 'subj_cache_size = 16381' /etc/fapolicyd/fapolicyd.conf \
        || echo 'subj_cache_size = 16381' | sudo -n tee -a /etc/fapolicyd/fapolicyd.conf >/dev/null
    sudo -n systemctl restart fapolicyd
    sudo -n systemctl is-active fapolicyd
    if ! getent passwd "$service_user" >/dev/null; then
        sudo -n useradd --create-home --shell /bin/bash "$service_user"
    fi
}
# Ask the running Identity to start a sign-in for one client: "<status> <redirect>".
# The request is complete (redirect URI as registered, PKCE), so a registered
# client is sent to the login page and an unknown one to Identity's error page.
identity_authorize() {
    as_product curl --noproxy '*' --cacert "$state/PKI/private/ca.crt" \
        --resolve "$prod_host:$port:$prod_ip" --silent --show-error --max-time 5 \
        --output /dev/null --write-out '%{http_code} %{redirect_url}' --get \
        --data-urlencode "client_id=$1" --data-urlencode response_type=code \
        --data-urlencode scope=openid \
        --data-urlencode "redirect_uri=https://$prod_host:$port$2/auth/callback" \
        --data-urlencode code_challenge=E9Melhoa2OwvFrEMTJguCHaoeK1t8URWbuGJSstw-cM \
        --data-urlencode code_challenge_method=S256 \
        "https://$prod_host:$port/identity/connect/authorize"
}
# A removed client must be refused by the running Identity, not only deleted
# on disk (Identity reads its clients at start). The kept client's answer
# proves that the same request reaches the login page when the client exists.
check_client_removed() {
    local kept=$1 removed=$2 login="302 https://$prod_host:$port/identity/account/login?"
    [[ $kept == "$login"* ]] \
        || { echo "FAIL: the kept client does not reach the login page: ${kept%%\?*}"; return 1; }
    [[ $removed == 302\ *errorId=* && $removed != *"/account/login"* ]] \
        || { echo "FAIL: Identity does not refuse the removed client: ${removed%%\?*}"; return 1; }
}
# Each product unit with its systemd invocation ID, which changes on a restart.
invocations() {
    local unit
    for unit in "$product_name-platform.service" "$product_name-help.service"; do
        printf '%s %s\n' "$unit" "$(user_service show -p InvocationID --value "$unit")"
    done
}
# Mode, owner, type and path of everything in help's state directory, then each
# file's digest: what an uninstall that keeps the data must leave unchanged.
help_data() {
    # && because errexit is off in $(help_data): a failed look must fail it.
    sudo -n find "$install_root/state/help" -printf '%m %U:%G %y %P\n' | sort &&
    sudo -n find "$install_root/state/help" -type f -exec sha256sum {} + | sort
}
# What deleting help's data must leave unchanged: every file of platform's state
# directory and in the volumes that are not help's. Only platform's generated
# route archive must change, since it loses help's route. helpdesk- only looks like
# help-: it would belong to a component helpdesk.
other_data() {
    local name path
    sudo -n find "$install_root/state/platform" -type f \
        ! -path "$install_root/state/platform/files/platform-routes.tar" -exec sha256sum {} + | sort || return 1
    for name in helpdesk-data platform-data; do
        path=$(as_product podman volume inspect --format '{{.Mountpoint}}' "$name") || return 1
        sudo -n find "$path" -type f -exec sha256sum {} + || return 1
    done
}
# A command expected to fail; its output is indented so that an "Error:" line
# from dnf is evidence here, not a harness failure.
# Target-environment lab steps: the state the runtime account owns (every file's
# digest, except interrupted-write temporaries) and each container's start
# time; equal fingerprints mean nothing was written and nothing restarted.
environment_fingerprint() {
    sudo -n find "$state" "$install_root/config/containers/systemd" -type f ! -name '.*' -print0 \
        | sort -z | sudo -n xargs -0 sha256sum
    as_product podman ps --all --format '{{.Names}} {{.StartedAt}}' | sort
}
# The components a runtime run installed, in order, against the expected
# list (words); every other listed component must be reported as unchanged.
environment_installs() {
    python3 - "$1" "$2" <<'RUNTIME_INSTALLS'
import re
import sys

output, expected = sys.argv[1], sys.argv[2].split()
# tools/runtime.py's line for an install: [OK] <component> <version> build <n> installed
installed = re.findall(r"^\[OK\] (\S+) \S+ build [0-9]+ installed$", output, re.MULTILINE)
if installed != expected:
    raise SystemExit(f"FAIL: installed {installed}, expected {expected}")
if "PASS:" not in output:
    raise SystemExit("FAIL: the runtime command did not complete")
print(f"PASS: installed {installed or 'nothing'}")
RUNTIME_INSTALLS
}
# Point Identity's app3 line in state/whoami.yaml at another key of app3's secret.
whoami_api_key() {
    as_product python3 - "$state/whoami.yaml" "$1" <<'WHOAMI_KEY'
import re
import sys
from pathlib import Path

path, key = Path(sys.argv[1]), sys.argv[2]
text, count = re.subn(r"@@secret:app3-api-secret/\w+@@", f"@@secret:app3-api-secret/{key}@@", path.read_text())
if count != 1:
    raise SystemExit("FAIL: expected one app3 secret line in whoami.yaml")
path.write_text(text)
print(f"PASS: whoami.yaml names app3-api-secret/{key}")
WHOAMI_KEY
}
# Identity's metadata, app3's environment record and Identity's identity-apis
# Secret all follow the key the file names; the Secret holds that key's bytes.
whoami_api_check() {
    as_product python3 - "$state" "$install_root/config/containers/systemd/$product_name-identity.yaml" "$1" <<'WHOAMI_KEY_CHECK'
import base64
import json
import sys
from pathlib import Path

import yaml

state, identity_yaml, key = Path(sys.argv[1]), Path(sys.argv[2]), sys.argv[3]
expected = {"index": 0, "secret": "app3-api-secret/" + key}
if json.loads((state / "metadata/identity.json").read_text())["api_secrets"] != {"app3": expected}:
    raise SystemExit("FAIL: installed identity does not name " + expected["secret"])
if json.loads((state / "environment/app3.json").read_text())["api_secret"] != expected:
    raise SystemExit("FAIL: app3's environment record does not name " + expected["secret"])
value = (state / "app3/credentials/api-secret" / key).read_bytes()
secrets = [
    doc for doc in yaml.safe_load_all(identity_yaml.read_text())
    if doc and doc.get("kind") == "Secret" and doc["metadata"]["name"] == "identity-apis"
]
line = "ApiResources__0__ApiSecrets__0__Value"
if len(secrets) != 1 or base64.b64decode(secrets[0]["data"].get(line, "")) != value:
    raise SystemExit("FAIL: identity-apis does not hold app3's " + key)
print("PASS: identity, app3's record and identity-apis follow " + expected["secret"])
WHOAMI_KEY_CHECK
}
# Whether the running Identity holds an API secret for app3 (yes or no), from
# its container's environment; the value is never printed.
whoami_identity_secret() {
    local container_env
    container_env=$(as_product podman inspect --format '{{range .Config.Env}}{{println .}}{{end}}' identity-server-app) || return 1
    if grep -q '^ApiResources__0__ApiSecrets__0__Value=.' <<< "$container_env"; then echo yes; else echo no; fi
}
# A table in app1's database that only the newer release's run created: it
# shows whether the database is that run's. "create" makes it, "present" and
# "absent" require it.
app1_newer_table() {
    local sql="SELECT to_regclass('public.lab_newer_release') IS NOT NULL" answer
    if [[ $1 == create ]]; then sql="CREATE TABLE lab_newer_release (n int)"; fi
    answer=$(as_product podman exec app1-postgres-db sh -ec \
        'export PGPASSWORD="$(cat "$POSTGRES_PASSWORD_FILE")"; exec psql -X -q -A -t -h 127.0.0.1 -U "$POSTGRES_USER" -d "$POSTGRES_DB" -v ON_ERROR_STOP=1 -c "$1"' \
        sh "$sql") || { echo "FAIL: app1's database could not be asked"; return 1; }
    case "$1:$answer" in
        create:|present:t|absent:f) echo "PASS: the newer release's table: $1";;
        *) echo "FAIL: the newer release's table is not $1"; return 1;;
    esac
}
# Variables the runtime command gets exported, NAME=value each.
runtime_env=()
# The runtime command as the account; its output in $output, shown, and a
# failure stops the step with that output.
runtime_completed() {
    local status=0
    output=$(as_product env "${runtime_env[@]}" "$product_name" "$@" 2>&1) || status=$?
    printf '%s\n' "$output"
    [[ $status == 0 ]] || { echo "FAIL: $product_name $* exited $status"; exit 1; }
}
# The one RPM of a built release in <dist>/rpm/: <dist> <release>, which is
# <product>-<component>-<version>-<build>, with or without its content ID.
release_rpm_file() {
    local files=("$1/rpm/$2-"*.noarch.rpm)
    [[ ${#files[@]} == 1 && -f ${files[0]} ]] || { echo "FAIL: no single RPM of $2 in $1/rpm" >&2; return 1; }
    printf '%s\n' "${files[0]}"
}
# A file of a built release, read from its RPM: <dist> <release> <path>.
# The build's staging directory is private to it and removed; DEV has
# rpm2cpio and cpio with rpm-build (the clone action).
release_file() {
    local rpm name content
    rpm=$(release_rpm_file "$1" "$2") || return 1
    name=${rpm##*/} name=${name%-*-*}  # without -<rpm version>-<build>.noarch.rpm
    content=$(rpm2cpio "$rpm" | cpio --quiet -i --to-stdout "./var/lib/$product_name/releases/$name/$3") || return 1
    [[ -n $content ]] || { echo "FAIL: $3 is missing from $rpm" >&2; return 1; }
    printf '%s\n' "$content"
}
# The release RPMs of <tree>/dist/delivery, one file name a line, in the
# tree's dependency order (deployment.catalog.dependency_order, as the build
# and install use it): the harness installs them in this order. A directory
# listing is alphabetical and puts inventory before login-service. The tools
# RPM must be there too; every other file must be a release
# of a catalog component.
delivered_releases() {
    local path name component components listed=0 releases=0 tool_rpms=0
    for path in "$1"/*; do
        name=${path##*/}
        if [[ $name == "$product_name-tools.rpm" ]]; then
            tool_rpms=$((tool_rpms + 1))
        else
            releases=$((releases + 1))
        fi
    done
    [[ $tool_rpms == 1 ]] || { echo "FAIL: no single tools RPM in $1" >&2; return 1; }
    components=$(python3 -B - "$1/../.." <<'DEPENDENCY_ORDER'
import sys
from pathlib import Path

sys.path.insert(0, sys.argv[1])
from deployment import catalog  # noqa: E402

print("\n".join(catalog.dependency_order(catalog.load_catalog(Path(sys.argv[1])))))
DEPENDENCY_ORDER
) || return 1
    # Component IDs are never prefixes of each other, so the
    # version digit after the ID names one component.
    for component in $components; do
        for path in "$1/$product_name-$component-"[0-9]*.noarch.rpm; do
            [[ -f $path ]] || continue
            printf '%s\n' "${path##*/}"
            listed=$((listed + 1))
        done
    done
    [[ $listed == "$releases" ]] || { echo "FAIL: an RPM in $1 is not a component of bundles.yaml" >&2; return 1; }
}
# The Name of the one installed release package of a component: it must be
# <product>-<component>-<version>-<build>-<content ID>, with its Version the version
# (~ for a prerelease) and its Release the expected build $build; fails otherwise.
release_package() {
    local name package_version package_release extra
    read -r name package_version package_release extra < <(rpm -qa "$product_name-$1-*" \
        --queryformat '%{NAME} %{VERSION} %{RELEASE} ') || true
    [[ -n $name && -z $extra && $package_release == "$build" \
        && $name =~ ^"$product_name-$1-${package_version//\~/-}-$package_release"-[0-9a-f]{12}$ ]] || return 1
    echo "$name"
}

expect_refusal() {
    local status=0 output
    output=$("$@" 2>&1) || status=$?
    sed 's/^/    /' <<< "$output"
    if [[ $status == 0 ]]; then echo "FAIL: $* succeeded"; exit 1; fi
    refusal_output=$output
}
case "$action" in
readiness)
    profile
    for command in bash podman python3 openssl curl tar sha256sum timeout; do command -v "$command"; done
    sudo -n true
    python3 -c 'import yaml'
    test -d "${XDG_RUNTIME_DIR:?}"
    test -w "$XDG_RUNTIME_DIR"
    ;;
clean)
    facts
    for prefix in '' 'sudo -n'; do
        output=$($prefix podman ps -aq)
        test -z "$output"
        output=$($prefix podman pod ps -q)
        test -z "$output"
        output=$($prefix podman volume ls -q)
        test -z "$output"
        output=$($prefix podman secret ls -q)
        test -z "$output"
        $prefix podman images --format '{{.Repository}}:{{.Tag}}'
    done
    output=$(sudo -n find /etc/containers/systemd -maxdepth 1 -name "$product_name.*" -print)
    test -z "$output"
    if [[ $role == PROD ]]; then
        if getent passwd "$service_user"; then echo "FAIL: $service_user account already exists"; exit 1; fi
        sudo -n test ! -e "$install_root"
        # Linger would start this account's user manager at boot, where fapolicyd can
        # deny it: a denial that says nothing about the product. A login starts it.
        account=$(id -un)
        sudo -n loginctl disable-linger "$account"
        linger=$(loginctl show-user "$account" -p Linger --value)
        [[ $linger == no ]] || { echo "FAIL: linger is still on for $account"; exit 1; }
    fi
    test ! -e "$base"
    ;;
isolate)
    command -v nft
    # Separate persistent nft table; firewalld remains enabled.
    sudo -n tee /etc/podman-offline-isolation.nft >/dev/null <<NFT
table inet podman_offline {
 chain input {
  type filter hook input priority -200; policy drop;
  iifname "lo" accept
  ct state established,related accept
  iifname "podman*" udp dport 53 accept
  iifname "podman*" tcp dport 53 accept
  ip saddr $lab tcp dport { 22, $port } accept
 }
 chain output {
  type filter hook output priority -200; policy drop;
  oifname "lo" accept
  oifname "podman*" accept
  udp dport 53 reject
  tcp dport 53 reject
  ip daddr $lab accept
 }
 chain forward {
  type filter hook forward priority -200; policy drop;
  iifname "podman*" oifname "podman*" accept
  ip saddr $lab oifname "podman*" tcp dport $port accept
  ip daddr $lab accept
 }
}
NFT
    sudo -n tee /etc/systemd/system/podman-offline-isolation.service >/dev/null <<'UNIT'
[Unit]
Description=Acceptance offline isolation
DefaultDependencies=no
After=local-fs.target
Before=network-pre.target firewalld.service
Wants=network-pre.target
[Service]
Type=oneshot
ExecStart=/usr/sbin/nft -f /etc/podman-offline-isolation.nft
RemainAfterExit=yes
[Install]
WantedBy=multi-user.target
UNIT
    sudo -n systemctl daemon-reload
    sudo -n systemctl enable --now podman-offline-isolation.service
    offline
    ;;
offline) offline;;
clone)
    command -v git
    git clone "$base/source.bundle" "$src"
    cd "$src"
    git checkout --detach "$revision"
    output=$(git status --porcelain)
    test -z "$output"
    git rev-parse HEAD
    component_version components/app1
    # DEV is the build machine: ./build-bundle.sh wraps each release in an
    # RPM, and release_file reads it with rpm2cpio and cpio.
    # Skopeo copies registry images into the releases.
    if ! command -v rpmbuild >/dev/null || ! command -v cpio >/dev/null || ! command -v skopeo >/dev/null; then
        sudo -n dnf -y -q install rpm-build cpio skopeo
    fi
    # One at a time: command -v with several names succeeds if any is found.
    for command_name in rpmbuild rpm2cpio cpio skopeo; do
        command -v "$command_name" >/dev/null \
            || { echo "FAIL: $command_name is missing on DEV"; exit 1; }
    done
    ;;
unit) cd "$src"; python3 -B tests/run.py all;;
status-retry)
    status_retry_source | as_product python3 -I -B - "$product" "$bundle"
    ;;
host-path-safety)
    if [[ $role == DEV ]]; then
        # The operator reads probe code; only its execution needs root.
        # shellcheck disable=SC2024
        sudo -n python3 -I -B - "$src/scripts/prepare-host.sh" < "$src/acceptance/prepare_host_test.py"
    else
        # Only a protected authenticated script may be executed by the root probe.
        prepare_release
        gzip -dc "$base/prepare_host_test.py.gz" \
            | sudo -n python3 -I -B - "$product/scripts/prepare-host.sh" \
                --installed-user "$service_user" --product "$product_name" --port "$port"
    fi
    ;;
build-images) cd "$src"; ./dev/build-images.sh;;
database-runtime)
    cd "$src"
    python3 acceptance/secret_templates_test.py
    python3 acceptance/init_secret_test.py
    # A new ENVIRONMENT variable reaches the container on the next dev up.
    python3 acceptance/environment_update_test.py
    if ! test -e apps/identity/DatabaseEnvironment.cs; then python3 acceptance/database_test.py; fi
    ;;
pull-images) cd "$src"; ./dev/pull-images.sh;;
registry-test) cd "$src"; python3 acceptance/registry_test.py "$base" "$run";;
dev-up)
    cd "$src"
    cp config/dev.yaml.example config/dev.yaml
    chmod 600 config/dev.yaml
    # The public origin from the developer's exported variable.
    # Unset, demo-credentials.sh stops before it issues any certificate.
    origin='PUBLIC_ORIGIN: "https://@@$DEV_PUBLIC_HOST@@:8443"'
    sed -i "s|^PUBLIC_ORIGIN: https://myproduct-proxy:8443\$|$origin|" config/dev.yaml
    grep -Fqx "$origin" config/dev.yaml
    expect_refusal env -u DEV_PUBLIC_HOST ./dev/demo-credentials.sh
    grep -Fq "environment variable DEV_PUBLIC_HOST is not set" <<< "$refusal_output"
    web=build/dev/platform/credentials/web
    test ! -e "$web/web.crt"
    # A name found nowhere else (not the example's, not the certificate
    # script's default) shows that the certificate follows the variable.
    DEV_PUBLIC_HOST=$dev_check_host ./dev/demo-credentials.sh
    openssl x509 -in "$web/web.crt" -noout -checkhost "$dev_check_host" | grep -q ' does match certificate' \
        || { echo "FAIL: the web certificate does not cover $dev_check_host"; exit 1; }
    if openssl x509 -in "$web/web.crt" -noout -checkhost myproduct-proxy | grep -q ' does match certificate'; then
        echo 'FAIL: the web certificate also covers the default myproduct-proxy'; exit 1
    fi
    echo "PASS: the web certificate uses the exported $dev_check_host"
    # The documented remedy for another public host: remove the web pair.
    rm -- "$web/web.crt" "$web/web.key"
    # The shipped demo provisions its credentials explicitly before generic dev up.
    ./dev/demo-credentials.sh
    # Every catalog component validates with its dev config before dev up.
    output=$(./deploy.sh validate)
    printf '%s\n' "$output"
    # app3 starts in dev but is not in the fixed install matrix.
    [[ $output == *"[OK] validated platform, identity, app1, app2, app3, help;"* ]]
    ./dev/dev.sh up
    config_layers dev
    seed_content dev
    # The certificate and the deployment resolved the same exported name.
    grep -Fqx "PUBLIC_ORIGIN: https://$DEV_PUBLIC_HOST:8443" build/dev/platform/config.yaml
    openssl x509 -in build/dev/platform/credentials/web/web.crt -noout -checkhost "$DEV_PUBLIC_HOST" | grep -q ' does match certificate'
    echo "PASS: PUBLIC_ORIGIN and the web certificate use the exported $DEV_PUBLIC_HOST"
    ;;
venv)
    cd "$src"
    python3 -m venv .venv-smoke
    .venv-smoke/bin/pip install -r apps/todo-backend/requirements.txt
    ;;
dev-e2e|versionless-dev-e2e)
    cd "$dev_tree"
    for app in app1 app2; do APP_BASE_PATH=/$app "$src/.venv-smoke/bin/python" dev/smoke-test.py; done
    ;;
dev-seed|versionless-dev-seed)
    # ./dev/seed-db.sh in app1's running dev database, whose
    # seed-database init container created demo_seed. A separate query
    # checks each effect; containers and credentials stay as they were.
    cd "$dev_tree"
    seed_dir="$base/dev seed"
    mkdir -p "$seed_dir"
    printf '%s\n' "INSERT INTO demo_seed (name, value) VALUES ('dev-seed', 'v1') ON CONFLICT (name) DO NOTHING;" > "$seed_dir/insert.sql"
    printf '%s\n' "INSERT INTO demo_seed (name, value) VALUES ('dev-seed-partial', 'x');" 'SELECT 1;' \
        "SELECT 'PRIVATE_MARKER'::integer;" > "$seed_dir/failing.sql"
    dev_containers() { podman ps --all --format '{{.ID}} {{.Names}} {{.StartedAt}}' | sort; }
    dev_credentials() { find build/dev -path '*/credentials/*' -type f -print0 | sort -z | xargs -0 sha256sum; }
    # An independent query in app1's database, outside the command under test.
    seed_query() {
        podman exec app1-postgres-db sh -ec 'export PGPASSWORD="$(cat "$POSTGRES_PASSWORD_FILE")"
            exec psql -X -A -t -F "|" -h 127.0.0.1 -U "$POSTGRES_USER" -d "$POSTGRES_DB" -v ON_ERROR_STOP=1 -c "$1"' \
            sh "$1"
    }
    seed_rows() { seed_query "SELECT name, value FROM demo_seed WHERE name IN ('dev-seed', 'dev-seed-partial') ORDER BY name"; }
    # The step owns these two keys: an earlier attempt's rows never count.
    seed_query "DELETE FROM demo_seed WHERE name IN ('dev-seed', 'dev-seed-partial')" > /dev/null
    [[ -z $(seed_rows) ]] || { echo 'FAIL: demo_seed still holds dev-seed rows before the first seed'; exit 1; }
    containers_before=$(dev_containers)
    credentials_before=$(dev_credentials)
    # The command's output is kept private until checked: only the step's
    # own verdicts are printed.
    for attempt in first repeated; do
        status=0
        output=$(./dev/seed-db.sh app1 "$seed_dir/insert.sql" 2>&1) || status=$?
        [[ $status == 0 && $output == "[OK] seeded app1 from $seed_dir/insert.sql" ]] \
            || { echo "FAIL: the $attempt seed did not report success (status $status)"; exit 1; }
        [[ $(seed_rows) == 'dev-seed|v1' ]] || { echo "FAIL: after the $attempt seed demo_seed lacks exactly one dev-seed row"; exit 1; }
        echo "PASS: the $attempt seed inserted exactly one dev-seed row"
    done
    status=0
    output=$(./dev/seed-db.sh app1 "$seed_dir/failing.sql" 2>&1) || status=$?
    [[ $status != 0 ]] || { echo 'FAIL: the failing seed succeeded'; exit 1; }
    if grep -Fq PRIVATE_MARKER <<< "$output"; then echo 'FAIL: the failure shows SQL text'; exit 1; fi
    [[ $output == "ERROR: seeding app1 from $seed_dir/failing.sql failed: the SQL failed at line 3; fix the SQL; its changes were rolled back" ]] \
        || { echo 'FAIL: the SQL failure is not the fixed message naming line 3'; exit 1; }
    [[ $(seed_rows) == 'dev-seed|v1' ]] || { echo 'FAIL: the failed seed left a row'; exit 1; }
    [[ $(dev_containers) == "$containers_before" ]] || { echo 'FAIL: seeding replaced or added a container'; exit 1; }
    [[ $(dev_credentials) == "$credentials_before" ]] || { echo 'FAIL: seeding changed a credential'; exit 1; }
    echo 'PASS: seed-db inserted once, repeated safely, rolled back a failure by line only; containers and credentials unchanged'
    ;;
dev-state)
    # With the running dev installation: a lost build/install.yaml,
    # a pod no longer prepared and a foreign pod with a name prepare would use
    # are refused by up and prepare before anything changes; down without the
    # file calls no Podman. Pods, containers (by start time), volumes, Secrets
    # and build/ are compared around each refusal; a failed inspection fails
    # the step.
    cd "$src"
    install=build/install.yaml
    saved="$base/dev-state-install.yaml"
    extra=components/help/manifests/90-dev-state.yaml
    foreign=''
    # Restored also when a check fails, so the step can run again; only what
    # this step made is removed.
    restore_dev_state() {
        # The original wins over a file a faulty refusal may have written.
        if [[ -e $saved ]]; then mv -f "$saved" "$install"; fi
        if [[ -e $base/dev-state-bundles.yaml ]]; then mv "$base/dev-state-bundles.yaml" bundles.yaml; fi
        rm -f "$extra"
        if [[ -n $foreign ]]; then podman pod rm "$foreign" >/dev/null; foreign=''; fi
    }
    trap restore_dev_state EXIT
    # Each inspection is checked on its own: in a command substitution a
    # failed one would otherwise be hidden by the next.
    dev_state() {
        local pods containers volumes secrets tree sums id name status networks sorted rows=''
        pods=$(podman pod ps --format '{{.Id}} {{.Name}} {{.Status}} {{.Networks}}') || return 1
        containers=$(podman ps --all --format '{{.ID}} {{.Names}} {{.State}} {{.StartedAt}}') || return 1
        volumes=$(podman volume ls --format '{{.Name}}') || return 1
        secrets=$(podman secret ls --format '{{.ID}} {{.Name}}') || return 1
        tree=$(find build -printf '%p %y %m\n') || return 1
        sums=$(find build -type f -print0 | sort -z | xargs -0 sha256sum) || return 1
        # Podman lists a pod's networks in no fixed order. Every step that
        # shapes the output is checked too: a failed sort or paste would
        # otherwise leave the same short output before and after.
        while read -r id name status networks; do
            [[ -n $id ]] || continue
            sorted=$(tr , '\n' <<< "$networks" | sort | paste -sd , -) || return 1
            rows+="$id $name $status $sorted"$'\n'
        done <<< "$pods"
        printf '%s' "$rows" | sort || return 1
        printf '%s\n' "$containers" | sort || return 1
        printf '%s\n' "$volumes" | sort || return 1
        printf '%s\n' "$secrets" | sort || return 1
        printf '%s\n' "$tree" | sort || return 1
        printf '%s\n' "$sums"
    }
    expect_state_refusal() {
        local expected=$1 before after status=0 output
        shift
        before=$(dev_state) || { echo 'FAIL: cannot inspect pods, containers, volumes, Secrets or build/ before the command'; exit 1; }
        # The ERROR line goes to stderr; stdout must stay empty.
        output=$("$@" 2>&1 >"$base/dev-state-stdout") || status=$?
        printf '%s\n' "$output"
        [[ $status == 1 ]] || { echo "FAIL: $* exited $status, not 1"; exit 1; }
        [[ ! -s $base/dev-state-stdout ]] || { echo "FAIL: $* printed on stdout"; exit 1; }
        [[ $(grep -c '' <<< "$output") == 1 && $output == 'ERROR: '* ]] \
            || { echo "FAIL: $* did not print exactly one ERROR line on stderr"; exit 1; }
        [[ $output == *"$expected"* ]] || { echo "FAIL: $* does not say: $expected"; exit 1; }
        after=$(dev_state) || { echo 'FAIL: cannot inspect pods, containers, volumes, Secrets or build/ after the command'; exit 1; }
        [[ $after == "$before" ]] || { echo "FAIL: the refused $* changed pods, containers, volumes, Secrets or build/"; exit 1; }
    }
    mv "$install" "$saved"
    for command in './dev/dev.sh up' './deploy.sh prepare'; do
        # shellcheck disable=SC2086 # the command's words
        expect_state_refusal "$install is missing, but Podman still has pods app1-postgres (network myproduct)" $command
    done
    # down runs with a recording podman first on PATH: any call fails the step.
    no_podman="$base/dev-state-no-podman"
    mkdir -p "$no_podman"
    rm -f "$no_podman/calls"
    printf '#!/bin/sh\necho "podman $*" >> "%s"\nexit 1\n' "$no_podman/calls" > "$no_podman/podman"
    chmod 755 "$no_podman/podman"
    expect_state_refusal 'build/install.yaml is missing, so down cannot tell which pods to stop' \
        env PATH="$no_podman:$PATH" ./dev/dev.sh down
    if [[ -e $no_podman/calls ]]; then echo "FAIL: down without the file called $(head -n 1 "$no_podman/calls")"; exit 1; fi
    mv "$saved" "$install"
    echo 'PASS: up and prepare refused a lost build/install.yaml, down without it called no Podman; nothing changed'
    cp -p bundles.yaml "$base/dev-state-bundles.yaml"
    sed -i 's/^components: \[platform, identity, app1, app2, app3, help\]$/components: [platform, identity, app1, app2, app3]/' bundles.yaml
    grep -q '^components: \[platform, identity, app1, app2, app3\]$' bundles.yaml
    expect_state_refusal 'Pods help-web (network myproduct) from the previous' ./dev/dev.sh up
    mv "$base/dev-state-bundles.yaml" bundles.yaml
    echo 'PASS: up refused help-web, which the new catalog no longer prepares; nothing changed'
    # A second help Pod whose name a foreign pod already holds.
    sed -e 's/^  name: help-web$/  name: help-state/' -e 's/^  - name: web$/  - name: state/' \
        components/help/manifests/70-help.yaml > "$extra"
    grep -q '^  name: help-state$' "$extra"
    foreign=$(podman pod create --infra=false --name help-state)
    # The comparison includes pod IDs: a replaced foreign pod fails it.
    expect_state_refusal 'Pods help-state (network none) already exist but' ./dev/dev.sh up
    restore_dev_state
    trap - EXIT
    ./dev/dev.sh up
    echo 'PASS: up refused to replace a foreign pod with a name it prepares; after restoring, up succeeds'
    ;;
dev-down) cd "$src"; ./dev/dev.sh down;;
dev-whoami-e2e|versionless-dev-whoami-e2e)
    cd "$dev_tree"
    SMOKE_RESTART_COMMAND='dev/dev.sh restart app3-whoami' "$src/.venv-smoke/bin/python" dev/whoami-smoke-test.py
    output=$(podman logs --tail 5000 app3-whoami-backend 2>&1)
    whoami_log_safety "$output"
    ;;
versionless-generate)
    # Prepare the copy; the startup is checked in versionless-dev-up.
    # Git is used here only: the copy holds the tracked files of HEAD, without
    # .git. The image versions come from $src's component.yaml files before
    # the copy's versions are removed, so the harness names no version.
    test ! -e "$versionless"
    help_version=$(component_version "$src/components/help")
    identity_version=$(component_version "$src/components/identity")
    mkdir "$versionless"
    git -C "$src" archive HEAD | tar -x -C "$versionless"
    cd "$versionless"
    rm -r apps
    # Every component.yaml loses its version; one with nothing
    # else is deleted (app1, app2, help, platform). Identity and app3 keep
    # their image declarations without a version.
    python3 - components/*/component.yaml <<'DROP_VERSIONS'
import pathlib
import sys
import yaml

for name in sys.argv[1:]:
    path = pathlib.Path(name)
    data = yaml.safe_load(path.read_text())
    del data["version"]
    if data:
        path.write_text(yaml.safe_dump(data, sort_keys=False))
    else:
        path.unlink()
DROP_VERSIONS
    for name in identity app3; do
        test -f "components/$name/component.yaml" || { echo "FAIL: the copy has no components/$name/component.yaml"; exit 1; }
    done
    # Help names its image with a literal tag in its manifest, Identity in
    # its component.yaml declaration.
    sed -i "s|localhost/demo-help:@@COMPONENT_VERSION@@\$|localhost/demo-help:$help_version|" components/help/manifests/70-help.yaml
    sed -i "s|demo-identity:@@COMPONENT_VERSION@@\$|demo-identity:$identity_version|" components/identity/component.yaml
    if grep -qs '@@COMPONENT_VERSION@@' components/*/manifests/*.yaml components/*/component.yaml; then
        echo 'FAIL: a manifest or component.yaml of the copy still uses @@COMPONENT_VERSION@@'; exit 1
    fi
    grep -q "localhost/demo-help:$help_version\$" components/help/manifests/70-help.yaml
    grep -q "IDENTITY_IMAGE: demo-identity:$identity_version\$" components/identity/component.yaml
    printf '%s %s\n' "$help_version" "$identity_version" > "$base/versionless-images"
    # The developer's existing dev state from the plain dev steps: its config
    # and credentials, whose database passwords fit the kept dev volumes.
    cp -p "$src/config/dev.yaml" config/dev.yaml
    mkdir build
    cp -a "$src/build/dev" build/dev
    echo "PASS: copy without .git, apps/ and component versions; help $help_version (literal tag), identity $identity_version (component.yaml)"
    ;;
versionless-dev-up)
    cd "$versionless"
    for path in .git apps; do
        if [[ -e $path ]]; then echo "FAIL: the copy has $path"; exit 1; fi
    done
    python3 - <<'CHECK_VERSIONLESS'
from pathlib import Path
import yaml

for path in Path("components").glob("*/component.yaml"):
    if "version" in yaml.safe_load(path.read_text()):
        print(f"FAIL: the copy declares a version in {path}")
        raise SystemExit(1)
CHECK_VERSIONLESS
    # Any Git call during the startup is recorded and fails the step.
    no_git="$base/no-git"
    mkdir -p "$no_git"
    rm -f "$no_git/calls"
    printf '#!/bin/sh\necho "git $*" >> "%s"\nexit 1\n' "$no_git/calls" > "$no_git/git"
    chmod 755 "$no_git/git"
    PATH="$no_git:$PATH"
    ./dev/pull-images.sh
    ./dev/demo-credentials.sh
    output=$(./deploy.sh validate)
    printf '%s\n' "$output"
    [[ $output == *"[OK] validated platform, identity, app1, app2, app3, help;"* ]]
    ./deploy.sh prepare
    ./dev/dev.sh up
    if [[ -e $no_git/calls ]]; then echo "FAIL: the startup called $(head -n 1 "$no_git/calls")"; exit 1; fi
    read -r help_version identity_version < "$base/versionless-images"
    for expected in "help-web-web localhost/demo-help:$help_version" \
        "identity-server-app localhost/demo-identity:$identity_version"; do
        image=$(podman inspect --format '{{.ImageName}}' "${expected%% *}")
        [[ $image == "${expected#* }" ]] \
            || { echo "FAIL: ${expected%% *} runs $image, not ${expected#* }"; exit 1; }
    done
    pods=$(podman pod ps --format '{{.Name}}' | sort | tr '\n' ' ')
    [[ $pods == 'app1-postgres app1-todo app2-postgres app2-todo app3-whoami help-web identity-postgres identity-server platform-proxy ' ]] \
        || { echo "FAIL: the copy's dev pods are $pods"; exit 1; }
    echo "PASS: dev started from the copy without Git, apps/ or component versions; pods $pods"
    ;;
versionless-refusal)
    # @@COMPONENT_VERSION@@ back in help's manifest, still without a version:
    # validate and prepare refuse it before prepare writes anything.
    cd "$versionless"
    test ! -e components/help/component.yaml
    manifest=components/help/manifests/70-help.yaml
    read -r help_version _ < "$base/versionless-images"
    cp -p "$manifest" "$base/versionless-help.yaml"
    sed -i "s|localhost/demo-help:$help_version\$|localhost/demo-help:@@COMPONENT_VERSION@@|" "$manifest"
    grep -q 'localhost/demo-help:@@COMPONENT_VERSION@@$' "$manifest"
    install_before=$(sha256sum build/install.yaml)
    for command in validate prepare; do
        status=0
        output=$(./deploy.sh "$command" 2>&1) || status=$?
        printf '%s\n' "$output"
        [[ $status == 1 ]] || { echo "FAIL: ./deploy.sh $command exited $status, not 1"; exit 1; }
        for part in 'ERROR: ' "$manifest" "container 'web'" 'of component help' \
            'components/help/component.yaml declares no version' 'or use an explicit image tag'; do
            [[ $output == *"$part"* ]] || { echo "FAIL: ./deploy.sh $command does not say: $part"; exit 1; }
        done
        if [[ $output == *Traceback* ]]; then echo "FAIL: ./deploy.sh $command shows a traceback"; exit 1; fi
    done
    [[ $(sha256sum build/install.yaml) == "$install_before" ]] \
        || { echo 'FAIL: the refused prepare changed build/install.yaml'; exit 1; }
    cp -p "$base/versionless-help.yaml" "$manifest"
    echo 'PASS: validate and prepare refused @@COMPONENT_VERSION@@ without a version, naming manifest, container, component, file and fix'
    ;;
versionless-version-variable)
    # Help's version names an exported variable (@@$NAME@@), as
    # an offline copy with MinVer has it, in its component.yaml. Unset or invalid, validate and
    # prepare refuse it without showing the value; set to a version only this
    # step uses, dev runs help's image under that tag.
    cd "$versionless"
    # The exit trap may remove only the declaration this step creates.
    if [[ -e components/help/component.yaml || -L components/help/component.yaml ]]; then
        echo "FAIL: the copy already has components/help/component.yaml"
        exit 1
    fi
    manifest=components/help/manifests/70-help.yaml
    read -r help_version _ < "$base/versionless-images"
    lab_version=97.1.0
    cp -p "$manifest" "$base/versionless-help.yaml"
    # The copy is restored also when a check fails, so the step can run again.
    # untag with the image alone would remove every name, the original too.
    # image exists: 0 found, 1 not found, anything else a storage error.
    restore_help() {
        cp -p "$base/versionless-help.yaml" "$manifest"
        rm -f components/help/component.yaml
        local tag="localhost/demo-help:$lab_version" status=0
        podman image exists "$tag" || status=$?
        case $status in
            0) podman untag "$tag" "$tag" ;;
            1) ;;
            *) echo "FAIL: podman image exists $tag exited $status"; return 1 ;;
        esac
    }
    trap restore_help EXIT
    sed -i "s|localhost/demo-help:$help_version\$|localhost/demo-help:@@COMPONENT_VERSION@@|" "$manifest"
    grep -q 'localhost/demo-help:@@COMPONENT_VERSION@@$' "$manifest"
    echo "version: '@@\$LAB_HELP_VERSION@@'" > components/help/component.yaml
    install_before=$(sha256sum build/install.yaml)
    marker=lab_version_marker_97
    for value in unset "$marker"; do
        for command in validate prepare; do
            status=0
            if [[ $value == unset ]]; then
                output=$(env -u LAB_HELP_VERSION ./deploy.sh "$command" 2>&1) || status=$?
                expected='environment variable LAB_HELP_VERSION is not set'
            else
                output=$(LAB_HELP_VERSION=$value ./deploy.sh "$command" 2>&1) || status=$?
                expected='environment variable LAB_HELP_VERSION does not hold one valid version'
            fi
            printf '%s\n' "$output"
            [[ $status == 1 ]] || { echo "FAIL: ./deploy.sh $command ($value) exited $status, not 1"; exit 1; }
            [[ $output == ERROR:* && $output != *$'\n'* ]] \
                || { echo "FAIL: ./deploy.sh $command ($value) did not print exactly one ERROR line"; exit 1; }
            for part in "$manifest" 'of component help' 'components/help/component.yaml: version' "$expected"; do
                [[ $output == *"$part"* ]] || { echo "FAIL: ./deploy.sh $command ($value) does not say: $part"; exit 1; }
            done
            if [[ $output == *"$marker"* ]]; then echo "FAIL: ./deploy.sh $command shows the variable's value"; exit 1; fi
        done
    done
    [[ $(sha256sum build/install.yaml) == "$install_before" ]] \
        || { echo 'FAIL: a refused prepare changed build/install.yaml'; exit 1; }
    # The image help already runs, under a tag that only the variable names.
    podman tag "localhost/demo-help:$help_version" "localhost/demo-help:$lab_version"
    LAB_HELP_VERSION=$lab_version ./deploy.sh validate
    LAB_HELP_VERSION=$lab_version ./dev/dev.sh up
    state=$(podman inspect --format '{{.State.Running}} {{.ImageName}}' help-web-web)
    [[ $state == "true localhost/demo-help:$lab_version" ]] \
        || { echo "FAIL: help-web-web is '$state', not running localhost/demo-help:$lab_version"; exit 1; }
    # Cleaned up here, so a failing cleanup fails the step; the original stays.
    trap - EXIT
    restore_help
    podman image exists "localhost/demo-help:$help_version" \
        || { echo "FAIL: localhost/demo-help:$help_version is gone after the cleanup"; exit 1; }
    echo "PASS: help's version @@\$LAB_HELP_VERSION@@ refused while unset or invalid (value not shown); set to $lab_version, dev runs localhost/demo-help:$lab_version"
    ;;
versionless-image-override)
    # Identity's image is declared in its component.yaml, so
    # IDENTITY_IMAGE_OVERRIDE replaces that one image in dev; the manifest's
    # registry stays. An override with a registry part is refused unshown.
    cd "$versionless"
    read -r help_version identity_version < "$base/versionless-images"
    lab_image="demo-identity:97.2.0"
    # untag with the image alone would remove every name, the original too.
    # image exists: 0 found, 1 not found, anything else a storage error.
    remove_lab_tag() {
        local tag="localhost/$lab_image" status=0
        podman image exists "$tag" || status=$?
        case $status in
            0) podman untag "$tag" "$tag" ;;
            1) ;;
            *) echo "FAIL: podman image exists $tag exited $status"; return 1 ;;
        esac
    }
    trap remove_lab_tag EXIT
    install_before=$(sha256sum build/install.yaml)
    marker=registry.example.invalid/team/lab_override_marker:1
    status=0
    output=$(IDENTITY_IMAGE_OVERRIDE=$marker ./deploy.sh prepare 2>&1) || status=$?
    printf '%s\n' "$output"
    [[ $status == 1 ]] || { echo "FAIL: ./deploy.sh prepare exited $status, not 1"; exit 1; }
    [[ $output == ERROR:* && $output != *$'\n'* ]] \
        || { echo 'FAIL: ./deploy.sh prepare did not print exactly one ERROR line'; exit 1; }
    for part in components/identity/manifests/50-identity.yaml 'environment variable IDENTITY_IMAGE_OVERRIDE' 'without a registry'; do
        [[ $output == *"$part"* ]] || { echo "FAIL: ./deploy.sh prepare does not say: $part"; exit 1; }
    done
    if [[ $output == *lab_override_marker* ]]; then echo 'FAIL: ./deploy.sh prepare shows the override'; exit 1; fi
    [[ $(sha256sum build/install.yaml) == "$install_before" ]] \
        || { echo 'FAIL: the refused prepare changed build/install.yaml'; exit 1; }
    podman tag "localhost/demo-identity:$identity_version" "localhost/$lab_image"
    IDENTITY_IMAGE_OVERRIDE=$lab_image ./dev/dev.sh up
    for expected in "identity-server-app localhost/$lab_image" \
        "help-web-web localhost/demo-help:$help_version"; do
        state=$(podman inspect --format '{{.State.Running}} {{.ImageName}}' "${expected%% *}")
        [[ $state == "true ${expected#* }" ]] \
            || { echo "FAIL: ${expected%% *} is '$state', not running ${expected#* }"; exit 1; }
    done
    # Cleaned up here, so a failing cleanup fails the step; the original stays.
    trap - EXIT
    remove_lab_tag
    podman image exists "localhost/demo-identity:$identity_version" \
        || { echo "FAIL: localhost/demo-identity:$identity_version is gone after the cleanup"; exit 1; }
    echo "PASS: IDENTITY_IMAGE_OVERRIDE with a registry refused unshown; $lab_image runs localhost/$lab_image, help unchanged"
    ;;
versionless-dev-down)
    cd "$versionless"
    ./dev/dev.sh down
    output=$(podman pod ps -q)
    test -z "$output"
    ;;
renamed-generate)
    (cd "$src" && python3 acceptance/secret_templates_test.py && python3 acceptance/init_secret_test.py)
    # Only YAML, descriptors and runtime settings change; deploy code stays as checked out.
    python3 "$src/acceptance/renamed_product.py" generate "$src" "$renamed"
    for path in deployment bundle.py rpms.py tools dev scripts quadlet deploy.sh build-bundle.sh; do
        diff -r -x __pycache__ "$src/$path" "$renamed/$path"
    done
    echo 'PASS: generic deploy, bundle, dev and script files are identical to the source'
    ;;
renamed-dev-up)
    cd "$renamed"
    cp config/dev.yaml.example config/dev.yaml
    chmod 600 config/dev.yaml
    host=$(python3 -B - <<'RENAMED_HOST'
from urllib.parse import urlsplit
from deployment import deploy

known, settings, env_overrides = deploy.dev_settings()
deploy.check_dev_components(known, settings, env_overrides)
print(urlsplit(settings["gateway"]["PUBLIC_ORIGIN"]).hostname)
RENAMED_HOST
)
    python3 acceptance/renamed_product.py credentials build/dev "$host"
    output=$(./deploy.sh validate)
    printf '%s\n' "$output"
    [[ $output == *"[OK] validated gateway, login-service, orders, inventory, manual;"* ]]
    ./dev/dev.sh up
    config_layers dev
    seed_content dev
    pods=$(podman pod ps --format '{{.Name}}' | sort | tr '\n' ' ')
    test "$pods" = 'gateway-proxy inventory-postgres inventory-todo login-service-postgres login-service-server manual-web orders-postgres orders-todo '
    echo "PASS: renamed dev pods $pods"
    ;;
renamed-dev-e2e)
    cd "$renamed"
    export SMOKE_PASSWORD_DIR="$renamed/build/dev/login-service/credentials/users"
    for path in /orders /stock; do APP_BASE_PATH=$path "$src/.venv-smoke/bin/python" dev/smoke-test.py; done
    ;;
renamed-dev-down)
    cd "$renamed"
    ./dev/dev.sh down
    output=$(podman pod ps -q)
    test -z "$output"
    ;;
bundle-list) delivered_releases "$src/dist/delivery";;
whoami-environment)
    # The demo's environment file with app3's registration, on
    # the target as the runtime account (the manual's step 6).
    place_environment whoami < "$base/whoami.yaml"
    echo 'PASS: whoami environment file placed in the state directory'
    ;;
whoami-environment-plain)
    # app3 is an API of Identity through the
    # environment, without own overrides. Without --environment its install
    # is refused before any change, by deploy.sh and by the runtime command.
    before=$(environment_fingerprint)
    expect_refusal as_product bash -c 'cd "$1" && exec bash ./deploy.sh install' bash "$product"
    grep -Fq "app3 was installed with --environment whoami, which gave it overrides or an API secret line; an install without it would remove them. Run $product_name --environment whoami app3" <<< "$refusal_output"
    expect_refusal as_product "$product_name" app3
    grep -Fq "app3 was installed with --environment whoami, which gave it overrides or an API secret line; no component was installed. Run $product_name --environment whoami app3" <<< "$refusal_output"
    [[ $(environment_fingerprint) == "$before" ]] || { echo 'FAIL: a refused install changed state or restarted a container'; exit 1; }
    echo 'PASS: an install without the environment is refused; state and containers unchanged'
    ;;
whoami-environment-records)
    # An invalid environment record (bad JSON, a stray name)
    # stops every entry before any change; restored, nothing is reinstalled.
    record="$state/environment/app3.json"
    kept=$(sudo -n cat "$record")
    before=$(environment_fingerprint)
    for damaged in "$record" "$state/environment/app3"; do
        if [[ $damaged == "$record" ]]; then
            as_product sh -c 'printf "{" > "$1"' - "$record"
        else
            as_product sh -c 'umask 077 && cat > "$1"' - "$damaged" <<< "$kept"
        fi
        message="Invalid environment record $damaged; no component was installed"
        expect_refusal as_product "$product_name" --environment whoami
        grep -Fq "$message" <<< "$refusal_output"
        expect_refusal as_product bash -c 'cd "$1" && exec bash ./deploy.sh install' bash "$product"
        grep -Fq "$message" <<< "$refusal_output"
        expect_refusal as_product "$product_name" app3
        grep -Fq "$message" <<< "$refusal_output"
        if [[ $damaged == "$record" ]]; then
            as_product sh -c 'umask 077 && cat > "$1"' - "$record" <<< "$kept"
        else
            as_product rm -f -- "$damaged"
        fi
        [[ $(environment_fingerprint) == "$before" ]] || { echo "FAIL: a refusal for $damaged changed state"; exit 1; }
    done
    runtime_completed --environment whoami
    environment_installs "$output" ""
    [[ $(environment_fingerprint) == "$before" ]] || { echo 'FAIL: the restored records led to an install'; exit 1; }
    echo 'PASS: invalid records refused everywhere before any change; restored, nothing reinstalled'
    ;;
whoami-environment-rotate)
    # Identity names another key of app3's secret (a copy of its
    # value, so app3 itself is unchanged). Only Identity's line changes, so
    # app3 is installed again for the secret line alone, after Identity.
    as_product sh -c 'umask 077 && cp -- "$1/value" "$1/rotated"' - "$state/app3/credentials/api-secret"
    whoami_api_key rotated
    runtime_completed --environment whoami
    environment_installs "$output" "identity app3"
    whoami_api_check rotated
    echo 'PASS: another secret line installed Identity, then app3; the registration follows'
    ;;
whoami-environment-pending)
    # app3's install stops after its pending record (an injected
    # daemon-reload failure, as the status-retry probe does); meanwhile the
    # file names the value key again. The runtime command finishes app3,
    # installs Identity, then decides app3 again: installed once more.
    as_product bash -c 'cd "$1" && exec python3 -I -B - "$1"' bash "$product" <<'PENDING_INSTALL'
import subprocess
import sys

sys.path.insert(0, sys.argv[1])
from deployment import cli  # noqa: E402

real_run = subprocess.run
injected = []


def command(args, **kwargs):
    if list(map(str, args)) == ["systemctl", "--user", "daemon-reload"]:
        injected.append(args)
        raise subprocess.CalledProcessError(73, args)
    return real_run(args, **kwargs)


subprocess.run = command
code = cli.main(["install", "--environment", "whoami"])
if not injected or code != 1:
    raise SystemExit("FAIL: the injected failure did not stop app3's install")
print("PASS: app3's install stopped after its pending record")
PENDING_INSTALL
    # status --json exits 1 while an install is pending; its JSON is the answer.
    report=$(as_product bash "$product/deploy.sh" status --json || true)
    pending=$(python3 -c 'import json, sys; p = json.loads(sys.argv[1])["pending"]; print(p and p["operation"] + " " + p["component"])' "$report")
    [[ $pending == "install app3" ]] || { echo "FAIL: pending is '$pending', not app3's install"; exit 1; }
    whoami_api_key value
    runtime_completed --environment whoami
    environment_installs "$output" "app3 identity app3"
    whoami_api_check value
    report=$(as_product bash "$product/deploy.sh" status --json || true)
    pending=$(python3 -c 'import json, sys; print(json.loads(sys.argv[1])["pending"])' "$report")
    [[ $pending == None ]] || { echo "FAIL: still pending: $pending"; exit 1; }
    before=$(environment_fingerprint)
    runtime_completed --environment whoami
    environment_installs "$output" ""
    [[ $(environment_fingerprint) == "$before" ]] || { echo 'FAIL: the repeat changed state'; exit 1; }
    echo 'PASS: the resumed app3 was decided again after Identity; a repeat installs nothing'
    ;;
whoami-environment-remove)
    # app3 leaves the environment as the manual says: uninstalled, then its
    # line, its overrides and Identity's lines for it deleted from the file.
    [[ $(whoami_identity_secret) == yes ]] || { echo "FAIL: Identity holds no secret for app3 before the uninstall"; exit 1; }
    runtime_completed --uninstall app3
    [[ $(whoami_identity_secret) == no ]] || { echo "FAIL: Identity still holds app3's secret"; exit 1; }
    sudo -n test ! -e "$state/apis/app3"
    sudo -n test -f "$state/app3/config.yaml"
    as_product cp -p -- "$state/whoami.yaml" "$state/whoami.yaml.with-app3"
    as_product python3 - "$state/whoami.yaml" <<'WITHOUT_APP3'
import sys
from pathlib import Path

import yaml

path = Path(sys.argv[1])
document = yaml.safe_load(path.read_text())
document["components"].remove("app3")
document["overrides"].pop("app3", None)
lines = document["overrides"]["identity"]["ENVIRONMENT"]["app"]
for key in [key for key in lines if key.startswith("ApiResources__0__")]:
    del lines[key]
path.write_text(yaml.safe_dump(document, sort_keys=False))
print("PASS: whoami.yaml no longer names app3")
WITHOUT_APP3
    if sudo -n grep -q app3 "$state/whoami.yaml"; then echo 'FAIL: whoami.yaml still names app3'; exit 1; fi
    runtime_completed --environment whoami
    environment_installs "$output" identity
    as_product python3 -c 'import json, sys; sys.exit(json.load(open(sys.argv[1]))["api_secrets"] != {})' "$state/metadata/identity.json" \
        || { echo 'FAIL: the installed Identity still registers an API'; exit 1; }
    [[ $(whoami_identity_secret) == no ]] || { echo "FAIL: Identity holds app3's secret again"; exit 1; }
    healthy
    before=$(environment_fingerprint)
    runtime_completed --environment whoami
    environment_installs "$output" ""
    [[ $(environment_fingerprint) == "$before" ]] || { echo 'FAIL: the repeat changed state'; exit 1; }
    echo 'PASS: app3 and its registration are gone; the smaller environment is applied once'
    ;;
whoami-environment-return)
    # The file as it was, then one command: Identity first, then app3 as its API.
    as_product mv -- "$state/whoami.yaml.with-app3" "$state/whoami.yaml"
    runtime_completed --environment whoami app3
    environment_installs "$output" "identity app3"
    whoami_api_check value
    [[ $(whoami_identity_secret) == yes ]] || { echo "FAIL: Identity holds no secret for app3"; exit 1; }
    healthy
    before=$(environment_fingerprint)
    runtime_completed --environment whoami
    environment_installs "$output" ""
    [[ $(environment_fingerprint) == "$before" ]] || { echo 'FAIL: the repeat changed state'; exit 1; }
    echo 'PASS: one command restored app3 and its registration'
    ;;
whoami-variables)
    # On PROD: app3's overrides in the environment file
    # use an exported variable and escaped text. Missing, the command stops
    # in its checks; each new value installs app3 again, the same value does
    # not; the running container gets exactly the text. Then the file is
    # restored and app3 installed without the lines.
    file="$state/whoami.yaml"
    as_product cp -p -- "$file" "$file.before-variables"
    as_product python3 - "$file" <<'LAB_LINES'
import sys
from pathlib import Path

import yaml

path = Path(sys.argv[1])
document = yaml.safe_load(path.read_text())
overrides = document.setdefault("overrides", {})
backend = overrides.setdefault("app3", {}).setdefault("ENVIRONMENT", {}).setdefault("backend", {})
backend["Lab__Level"] = "@@$APP3_LAB_LEVEL@@"
backend["Lab__Literal"] = (
    "SELECT @@@@VERSION; @@@@secret:app3-api-secret/value@@@@ @@@@$APP3_LAB_LEVEL@@@@"
)
path.write_text(yaml.safe_dump(document, sort_keys=False))
print("PASS: app3's overrides use @@$APP3_LAB_LEVEL@@ and escaped text")
LAB_LINES
    literal='Lab__Literal=SELECT @@VERSION; @@secret:app3-api-secret/value@@ @@$APP3_LAB_LEVEL@@'
    before=$(environment_fingerprint)
    expect_refusal as_product "$product_name" --environment whoami
    grep -Fq "environment variable APP3_LAB_LEVEL is not set" <<< "$refusal_output"
    [[ $(environment_fingerprint) == "$before" ]] || { echo 'FAIL: the missing variable changed state'; exit 1; }
    for level in Information Debug Debug; do
        runtime_env=("APP3_LAB_LEVEL=$level")
        expected=app3
        [[ $level == "${previous:-}" ]] && expected=
        before=$(environment_fingerprint)
        runtime_completed --environment whoami
        environment_installs "$output" "$expected"
        if [[ -z $expected && $(environment_fingerprint) != "$before" ]]; then
            echo 'FAIL: the same value changed state or restarted a container'; exit 1
        fi
        container_env=$(as_product podman inspect --format '{{range .Config.Env}}{{println .}}{{end}}' app3-whoami-backend)
        grep -Fqx "Lab__Level=$level" <<< "$container_env" || { echo "FAIL: app3's backend lacks Lab__Level=$level"; exit 1; }
        grep -Fqx "$literal" <<< "$container_env" || { echo "FAIL: app3's backend lacks the literal text"; exit 1; }
        previous=$level
    done
    as_product mv -- "$file.before-variables" "$file"
    runtime_env=()
    runtime_completed --environment whoami
    environment_installs "$output" app3
    container_env=$(as_product podman inspect --format '{{range .Config.Env}}{{println .}}{{end}}' app3-whoami-backend)
    if grep -q '^Lab__' <<< "$container_env"; then echo 'FAIL: the restored file left Lab__ variables'; exit 1; fi
    echo 'PASS: exported values reached app3 once per change; escaped text stayed literal; restored'
    ;;
whoami-mounts)
    # Through MOUNTS on PROD: the lab's newer app3
    # (app3-upgrade-bundle) mounts a file with an exported variable and
    # escaped text into its backend. Unexported, the install stops with
    # nothing changed; exported, the running container reads exactly the
    # rendered file.
    prepare_release
    before=$(environment_fingerprint)
    expect_refusal as_product "$product_name" --environment whoami
    grep -Fq "environment variable APP3_LAB_MOUNT is not set" <<< "$refusal_output"
    [[ $(environment_fingerprint) == "$before" ]] || { echo 'FAIL: the missing variable changed state'; exit 1; }
    runtime_env=(APP3_LAB_MOUNT=mounted-value)
    runtime_completed --environment whoami
    runtime_env=()
    environment_installs "$output" app3
    healthy
    mounted=$(as_product podman exec app3-whoami-backend cat /etc/app3-lab/variables.conf)
    expected=$'value=mounted-value\nliteral=SELECT @@VERSION; @@secret:app3-api-secret/value@@ @@$APP3_LAB_MOUNT@@'
    [[ $mounted == "$expected" ]] || { echo "FAIL: app3's backend reads ${mounted@Q}"; exit 1; }
    echo "PASS: app3 $requested_version's mounted file has the exported value and literal @@"
    ;;
whoami-api-registration)
    # Identity received app3's own secret through the platform:
    # the expected value is app3's credential, not what the product rendered.
    as_product python3 - "$state" "$install_root/config/containers/systemd/$product_name-identity.yaml" <<'WHOAMI_API'
import base64
import json
import sys
from pathlib import Path

import yaml

LINE = "ApiResources__0__ApiSecrets__0__Value"


def check_registration(state, identity_yaml):
    """app3's secret == its registration == the key of Identity's identity-apis Secret."""
    expected = {"app3": {"index": 0, "secret": "app3-api-secret/value"}}
    if json.loads((state / "metadata/identity.json").read_text())["api_secrets"] != expected:
        raise RuntimeError("installed identity does not register app3")
    secret = (state / "app3/credentials/api-secret/value").read_bytes()
    if not secret or (state / "apis/app3/value").read_bytes() != secret:
        raise RuntimeError("the app3 registration is not app3's secret")
    rendered = [
        doc
        for doc in yaml.safe_load_all(identity_yaml.read_text())
        if doc and doc.get("kind") == "Secret" and doc["metadata"]["name"] == "identity-apis"
    ]
    if len(rendered) != 1 or base64.b64decode(rendered[0]["data"].get(LINE, "")) != secret:
        raise RuntimeError("identity's installed identity-apis Secret lacks app3's secret")


def main():
    check_registration(Path(sys.argv[1]), Path(sys.argv[2]))
    print("PASS: app3's secret is its registration and identity's installed identity-apis key")


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, KeyError, TypeError, RuntimeError, yaml.YAMLError) as error:
        # Fixed texts only; never a value.
        raise SystemExit("FAIL: " + (str(error) if isinstance(error, RuntimeError) else "registration files unreadable"))
WHOAMI_API
    ;;
renamed-bundle-list) delivered_releases "$renamed/dist/delivery";;
renamed-bundle)
    cd "$renamed"
    # The generated tree is no Git checkout: its builds record $src's hash.
    ./build-bundle.sh --build 1 --git-hash "$(git -C "$src" rev-parse --short HEAD)"
    releases=$(delivered_releases dist/delivery)
    while IFS= read -r name; do
        [[ $name =~ ^"$product_name"-(gateway|login-service|orders|inventory|manual)-([0-9]+\.[0-9]+\.[0-9]+)-1-[0-9a-f]{12}-([0-9]+\.[0-9]+\.[0-9]+)-1\.noarch\.rpm$ ]]
        [[ ${BASH_REMATCH[2]} == "${BASH_REMATCH[3]}" ]]
        rpm -qp --queryformat '%{NAME} %{VERSION} %{RELEASE}\n' "dist/delivery/$name"
    done <<< "$releases"
    test "$(wc -l <<< "$releases")" = 5
    ;;
renamed-remove-manual)
    # Documented removal: dev down first (done), then drop the catalog entry and directory.
    cd "$renamed"
    python3 - <<'REMOVE_MANUAL'
import yaml

with open("bundles.yaml") as stream:
    catalog = yaml.safe_load(stream)
catalog["components"].remove("manual")
with open("bundles.yaml", "w") as stream:
    yaml.safe_dump(catalog, stream, sort_keys=False)
REMOVE_MANUAL
    rm -r components/manual
    ./dev/dev.sh up
    pods=$(podman pod ps --format '{{.Name}}' | sort | tr '\n' ' ')
    test "$pods" = 'gateway-proxy inventory-postgres inventory-todo login-service-postgres login-service-server orders-postgres orders-todo '
    http=$(curl --noproxy '*' --cacert build/dev/PKI/private/ca.crt --resolve myproduct-proxy:8443:127.0.0.1 \
        --silent --show-error --max-time 5 --output /dev/null --write-out '%{http_code}' https://myproduct-proxy:8443/help/)
    test "$http" = 404
    # manual served the help pages, so they are expected to be gone now.
    SMOKE_HELP=0 SMOKE_PASSWORD_DIR="$renamed/build/dev/login-service/credentials/users" APP_BASE_PATH=/orders \
        "$src/.venv-smoke/bin/python" dev/smoke-test.py
    ./dev/dev.sh down
    # Another product: another build number, which the delivery then shows.
    ./build-bundle.sh --build 2 --git-hash "$(git -C "$src" rev-parse --short HEAD)"
    releases=$(delivered_releases dist/delivery)
    test "$(wc -l <<< "$releases")" = 4
    if grep -q manual <<< "$releases"; then echo 'FAIL: manual still in the product' >&2; exit 1; fi
    ls dist/rpm/"$product_name"-manual-*.noarch.rpm
    echo 'PASS: manual removed from dev and the new delivery; its earlier RPM is retained'
    ;;
renamed-inventory-drop)
    # A newer inventory release without a route or a client. The catalog derives
    # both from route.conf and client.yaml. Without client.yaml,
    # @@CLIENT_ID@@/@@CLIENT_BASE_PATH@@ are refused, so the release writes the
    # values it used to receive into its ENVIRONMENT.
    cd "$renamed"
    python3 - <<'DROP_REGISTRATIONS'
import pathlib
import re
import yaml

client = yaml.safe_load(pathlib.Path("components/inventory/client.yaml").read_text())
defaults = pathlib.Path("components/inventory/config.defaults.yaml")
text = defaults.read_text()
for name, value in (("CLIENT_ID", client["id"]), ("CLIENT_BASE_PATH", client["base_path"])):
    if "@@" + name + "@@" not in text:
        raise SystemExit("FAIL: inventory ENVIRONMENT no longer uses @@" + name + "@@")
    text = text.replace("@@" + name + "@@", value)
defaults.write_text(text)
# The next patch, only on the version line of inventory's component.yaml,
# so its comment stays.
declarations = pathlib.Path("components/inventory/component.yaml")
major, minor, patch = yaml.safe_load(declarations.read_text())["version"].split(".")
text, count = re.subn(
    r"^version: '[^'\n]*'$",
    f"version: '{major}.{minor}.{int(patch) + 1}'",
    declarations.read_text(),
    flags=re.MULTILINE,
)
if count != 1:
    raise SystemExit("FAIL: inventory's component.yaml has no single version line")
declarations.write_text(text)
DROP_REGISTRATIONS
    rm components/inventory/route.conf components/inventory/client.yaml
    ./build-bundle.sh inventory --build 1 --git-hash "$(git -C "$src" rev-parse --short HEAD)" >&2
    version=$(component_version components/inventory)
    name=$(delivered_releases dist/delivery)
    [[ $name =~ ^"$product_name-inventory-$version-1"-[0-9a-f]{12}-"$version-1.noarch.rpm"$ ]]
    echo "$name"
    ;;
renamed-registrations-removed)
    sudo -n test ! -e "$state/routes/inventory.conf"
    sudo -n test ! -e "$state/clients/inventory"
    sudo -n test -f "$state/routes/orders.conf"
    sudo -n test -f "$state/clients/orders/client.json"
    sudo -n test ! -e "$state/pending-operation.json"
    test "$(sudo -n cat "$state/installed/inventory")" = "$installed_marker"
    as_product podman volume exists inventory-data
    http=$(as_product curl --noproxy '*' --cacert "$state/PKI/private/ca.crt" \
        --resolve "$prod_host:$port:$prod_ip" --silent --show-error --max-time 5 \
        --output /dev/null --write-out '%{http_code}' "https://$prod_host:$port/stock/")
    test "$http" = 404
    check_client_removed "$(identity_authorize orders-web /orders)" "$(identity_authorize inventory /stock)"
    echo "PASS: inventory $version without route and client: /stock 404, Identity refuses the client, orders kept"
    ;;
renamed-init-check)
    # orders keeps the demo's schema init container; it must have finished successfully.
    status=$(as_product podman ps --all --filter name=orders-todo-prepare-database --format '{{.Status}}')
    [[ $status == Exited\ \(0\)* ]]
    as_product podman volume exists orders-data
    as_product podman volume exists inventory-data
    sudo -n test ! -e "$state/platform"
    sudo -n test ! -e "$state/app1"
    # Only gateway's config.yaml holds PUBLIC_ORIGIN and HTTPS_PORT.
    as_product python3 - <<'SHARED_SETTING'
import os
import pathlib
import yaml

home = pathlib.Path(os.environ["PRODUCT_STATE"])
if "PUBLIC_ORIGIN" not in yaml.safe_load((home / "gateway/config.yaml").read_text()):
    raise SystemExit("FAIL: gateway's config.yaml has no PUBLIC_ORIGIN")
for component in ("login-service", "orders", "inventory", "manual"):
    config = yaml.safe_load((home / component / "config.yaml").read_text()) or {}
    if "PUBLIC_ORIGIN" in config or "HTTPS_PORT" in config:
        raise SystemExit("FAIL: " + component + " holds its own public settings")
print("PASS: only gateway's config.yaml holds PUBLIC_ORIGIN and HTTPS_PORT")
SHARED_SETTING
    echo 'PASS: orders init container exited 0; renamed volumes exist; no demo component state'
    ;;
renamed-e2e|renamed-markers-create|renamed-markers-check|renamed-survivor)
    cd "$src"
    export PUBLIC_ORIGIN="https://$prod_host:$port" CONNECT_IP="$prod_ip"
    export SMOKE_CA_FILE="$private/ca.crt" SMOKE_PASSWORD_DIR="$private"
    paths="/orders /stock"
    if [[ $action == renamed-survivor ]]; then paths=/orders; fi
    for path in $paths; do
        export APP_BASE_PATH=$path
        if [[ $action == renamed-e2e ]]; then
            .venv-smoke/bin/python dev/smoke-test.py
        else
            operation=${action#renamed-markers-}
            if [[ $action == renamed-survivor ]]; then operation=check; fi
            .venv-smoke/bin/python acceptance/markers.py "$operation" "$base/markers-renamed${path//\//-}.json" "$run"
        fi
    done
    ;;
renamed-uninstall)
    case "$bundle" in
        inventory) path=/stock volume=inventory-data;;
        manual) path=/help volume=;;
        *) echo "Unsupported renamed uninstall: $bundle" >&2; exit 2;;
    esac
    sudo -n -H -u "$service_user" bash -c 'cd "$1" && exec bash ./deploy.sh uninstall' bash "$product"
    sudo -n test ! -e "$state/installed/$bundle"
    sudo -n test ! -e "$state/metadata/$bundle.json"
    sudo -n test ! -e "$state/routes/$bundle.conf"
    sudo -n test ! -e "$state/clients/$bundle"
    sudo -n test -f "$state/$bundle/config.yaml"
    sudo -n test -d "$state/clients/orders"
    if [[ -n $volume ]]; then as_product podman volume exists "$volume"; fi
    healthy
    http=$(as_product curl --noproxy '*' --cacert "$state/PKI/private/ca.crt" \
        --resolve "$prod_host:$port:$prod_ip" --silent --show-error --max-time 5 \
        --output /dev/null --write-out '%{http_code}' "https://$prod_host:$port$path/")
    test "$http" = 404
    echo "PASS: $bundle removed, route inactive, data retained; orders and its client remain"
    ;;
bundle)
    cd "$src"
    output=$(git status --porcelain)
    test -z "$output"
    # As a CI build gives it, Identity's version differs from its
    # checkout version (the next patch's rc.2). Its image is tagged
    # @@COMPONENT_VERSION@@, so the build tags the dev image the same way.
    checkout_identity=$(component_version components/identity)
    identity_version=$(python3 -c 'import sys; major, minor, patch = sys.argv[1].split("."); print(f"{major}.{minor}.{int(patch) + 1}-rc.2")' "$checkout_identity")
    podman tag "localhost/demo-identity:$checkout_identity" "localhost/demo-identity:$identity_version"
    ./build-bundle.sh --build 1 --version "identity=$identity_version"
    # app1 was built with that version: its recorded range accepts it.
    app1_release="$product_name-app1-$(component_version components/app1)-1"
    python3 -B - "$(release_file dist "$app1_release" bundle.yaml)" "$identity_version" <<'IDENTITY_RANGE'
import sys
import yaml

text, version = sys.argv[1:]
requirement = yaml.safe_load(text)["requires"]["identity"]
# Exactly the range of the given version, not of the checkout's version: the
# same minor series for 0.x, else the same major series.
major, minor = (int(part) for part in version.split(".")[:2])
expected = {"min": version, "before": f"0.{minor + 1}.0" if major == 0 else f"{major + 1}.0.0"}
if requirement != expected:
    raise SystemExit(f"FAIL: app1's recorded Identity range is {requirement}, expected {expected}")
print("PASS: app1 requires Identity " + requirement["min"] + " up to " + requirement["before"])
IDENTITY_RANGE
    while IFS= read -r name; do
        release_file dist "$(rpm -qp --queryformat '%{NAME}' "dist/delivery/$name")" images/images.txt
    done < <(delivered_releases dist/delivery)
    ;;
upgrade-bundle)
    cd "$src"
    output=$(git status --porcelain)
    test -z "$output"
    [[ $requested_version =~ ^[0-9]+\.[0-9]+\.[0-9]+$ ]]
    # app1's version and the reference SQL change only inside the isolated build checkout.
    python3 acceptance/seed_upgrade.py "$src" "$requested_version" "$revision"
    release_file dist "$product_name-app1-$requested_version-1" images/images.txt
    ;;
help-upgrade-bundle|platform-upgrade-bundle|identity-upgrade-bundle|app3-upgrade-bundle|identity-other-content)
    cd "$src"
    [[ $requested_version =~ ^[0-9]+\.[0-9]+\.[0-9]+(-[a-z]+\.[0-9]+)?$ ]]
    # identity-other-content: Identity with another payload under a build
    # number already built: another release beside the earlier one.
    kind=$bundle
    if [[ $action == identity-other-content ]]; then kind=identity; fi
    export HELP_RELEASE_VERSION="$requested_version" RELEASE_BUILD="$build" RELEASE_KIND="$kind" \
        SOURCE_REVISION="$revision" RELEASE_ACTION="$action"
    python3 - <<'HELP_BUILD'
import os
import subprocess
import tempfile
from pathlib import Path
import bundle
import yaml

version = os.environ["HELP_RELEASE_VERSION"]
build = os.environ["RELEASE_BUILD"]
source = Path.cwd()
with tempfile.TemporaryDirectory(prefix="demo-help-release-") as directory:
    release = Path(directory) / "release"
    subprocess.run(["git", "clone", "--local", "--no-hardlinks", str(source), str(release)], check=True)
    # The tested revision, not HEAD: the Identity scenario commits an older baseline on top.
    subprocess.run(["git", "-C", str(release), "checkout", "-q", "--detach", os.environ["SOURCE_REVISION"]], check=True)
    kind = os.environ["RELEASE_KIND"]
    # Help and Identity tag their image @@COMPONENT_VERSION@@, so besides the
    # version (given as ./build-bundle.sh --version gives it) only the files
    # changed below differ.
    if kind == "help":
        content = release / "apps/help/index.html"
        if "</body>" not in content.read_text():
            raise SystemExit("FAIL: missing help content insertion point")
        content.write_text(content.read_text().replace("</body>", "<p>help-release-" + version + "</p></body>"))
        subprocess.run(["podman", "build", "-t", "localhost/demo-help:" + version,
                        "-f", str(release / "apps/help/Containerfile"), str(release / "apps/help")], check=True)
    elif kind == "identity":
        # Each build's own payload, observable through the running
        # service; builds of one version share the image tag.
        payload = version + " build " + build
        if os.environ["RELEASE_ACTION"] == "identity-other-content":
            payload += " other"
        program = release / "apps/identity/Program.cs"
        marker = 'new { status = "ok" }'
        if program.read_text().count(marker) != 1:
            raise SystemExit("FAIL: expected one Identity health marker")
        program.write_text(program.read_text().replace(marker, 'new { status = "ok", release = "' + payload + '" }'))
        subprocess.run(["podman", "build", "-t", "localhost/demo-identity:" + version,
                        "-f", str(release / "apps/identity/Containerfile"), str(release / "apps/identity")], check=True)
    elif kind == "app3":
        # Through MOUNTS (whoami-mounts): one more file for
        # app3's backend, with an exported variable and escaped text. The
        # images are unchanged.
        component = release / "components/app3"
        (component / "files").mkdir(exist_ok=True)
        (component / "files/lab-variables.conf").write_text(
            "value=@@$APP3_LAB_MOUNT@@\n"
            "literal=SELECT @@@@VERSION; @@@@secret:app3-api-secret/value@@@@ @@@@$APP3_LAB_MOUNT@@@@\n"
        )
        defaults = component / "config.defaults.yaml"
        document = yaml.safe_load(defaults.read_text())
        document["MOUNTS"]["backend"]["/etc/app3-lab/variables.conf"] = "lab-variables.conf"
        defaults.write_text(yaml.safe_dump(document, sort_keys=False))
    # Committed, so each build has its own Git hash, which the build reads.
    subprocess.run(["git", "-C", str(release), "-c", "user.name=acceptance", "-c", "user.email=acceptance@example.invalid",
                    "commit", "-q", "--allow-empty", "-am", "acceptance " + kind + " " + version + " build " + build], check=True)
    bundle.ROOT = release
    bundle.STAGE = source / "build/help-upgrade"
    # The source's dist/, where release-rpm finds the RPM.
    bundle.DIST = source / "dist"
    other_content = os.environ["RELEASE_ACTION"] == "identity-other-content"
    earlier = set((bundle.DIST / "rpm").glob("*-" + kind + "-" + version + "-" + build + "-*"))
    # The ordinary component-only build: ./build-bundle.sh <kind> --build <n> --version <kind>=<version>.
    (rpm,) = bundle.build([kind], build=build, versions={kind: version})
    if other_content:
        if len(earlier) != 1 or rpm in earlier or not all(path.is_file() for path in earlier):
            raise SystemExit("FAIL: other content under " + kind + " " + version + " build " + build + " is not a release of its own")
        # The later steps read the one delivered release of this version and build.
        rpm.unlink()
        print("PASS: other content under " + kind + " " + version + " build " + build + " is another release: " + rpm.name)
    else:
        # The stamp names this build's own commit (the build read it from the checkout).
        head = subprocess.run(["git", "-C", str(release), "rev-parse", "--short=8", "HEAD"],
                              stdout=subprocess.PIPE, universal_newlines=True, check=True).stdout.strip()
        product = yaml.safe_load((release / "bundles.yaml").read_text())["product"]
        name = rpm.name.rsplit("-", 2)[0]
        member = "./var/lib/" + product + "/releases/" + name + "/" + kind + "_version.txt"
        stamp = subprocess.run(["sh", "-c", 'rpm2cpio "$1" | cpio --quiet -i --to-stdout "$2"', "sh", str(rpm), member],
                               stdout=subprocess.PIPE, universal_newlines=True, check=True).stdout.split("\n")[0]
        if stamp != version + "." + head:
            raise SystemExit("FAIL: " + kind + "_version.txt names " + stamp + ", not " + version + "." + head)

HELP_BUILD
    if [[ $action != identity-other-content ]]; then
        release="$product_name-$kind-$requested_version-$build"
        stamp=$(release_file dist "$release" "${kind}_version.txt")
        [[ $stamp =~ ^"$requested_version".[0-9a-f]{4,40}$'\n'[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}$ ]] \
            || { echo "FAIL: unexpected ${kind}_version.txt"; exit 1; }
        printf '%s\n' "$stamp"
        release_file dist "$release" images/images.txt
    fi
    ;;
help-upgrade|platform-upgrade|identity-upgrade)
    prepare_release
    validate_release
    install_checked
    healthy
    if [[ $bundle == help ]]; then test "$(as_product cat "$state/installed/help")" = "$installed_marker"; fi
    # Help and Identity tag their image @@COMPONENT_VERSION@@; healthy has
    # checked that the running container uses the installed YAML's image.
    if [[ $bundle == help || $bundle == identity ]]; then
        expected_image "localhost/demo-$bundle:$requested_version"
    fi
    ;;
identity-build-upgrade)
    # A new build of the installed Identity version through the
    # ordinary flow: <product>-admin, then <product>. The install of build
    # $build is interrupted once its descriptor is published (Ctrl+C), so
    # status shows build $old_build completed and $build recorded; the
    # administrator command then keeps both releases, and a fresh run of
    # <product> finishes $build. Only identity-old-build retires $old_build.
    prepare_release
    # The runtime account runs <product> itself and sends Ctrl+C (SIGINT) to
    # its process group: the ordinary command decides to install $build, and
    # no sudo is between the signal and the command.
    as_product env "${runtime_env[@]}" python3 - "$state/metadata/identity.json" "$build" \
        "$product_name" "${environment_option[@]}" <<'INTERRUPTED_RUNTIME'
import json
import os
import signal
import subprocess
import sys
import tempfile
import time
from pathlib import Path

metadata, build, command = Path(sys.argv[1]), int(sys.argv[2]), sys.argv[3:]


def published():
    try:
        return json.loads(metadata.read_text()).get("build") == build
    except (OSError, ValueError):
        return False  # Not there yet, or being replaced.


# Output goes to an unnamed private file, removed when closed; it is shown
# only after the database-password check (as install_checked).
with tempfile.TemporaryFile("w+") as output:
    process = subprocess.Popen(command, stdin=subprocess.DEVNULL, stdout=output,
                               stderr=subprocess.STDOUT, universal_newlines=True, start_new_session=True)
    deadline = time.monotonic() + 600
    while not published() and process.poll() is None and time.monotonic() < deadline:
        time.sleep(0.1)
    seen = published()
    if process.poll() is None:
        os.killpg(process.pid, signal.SIGINT)
    status = process.wait(timeout=600)
    output.seek(0)
    text = output.read()
credentials = [path.read_text().rstrip("\n") for path in Path(os.environ["PRODUCT_STATE"]).glob("*/credentials/*/password")
               if path.is_file()]
if any(value and value in text for value in credentials):
    raise SystemExit("FAIL: runtime output contains a database password (content withheld)")
sys.stdout.write(text)
if not seen:
    raise SystemExit(f"FAIL: build {build}'s descriptor was not published before the run "
                     + ("ended" if status != 130 else "timed out"))
if status != 130:
    raise SystemExit(f"FAIL: the interrupted run exited {status}, not 130")
print(f"PASS: {' '.join(command)} interrupted after build {build}'s descriptor was published")
INTERRUPTED_RUNTIME
    as_product python3 - "$product" "$version" "$old_build" "$build" <<'SPLIT_STATUS'
import json
import subprocess
import sys

release, version, completed, recorded = sys.argv[1:]
result = subprocess.run(["bash", release + "/deploy.sh", "status", "--json"], stdout=subprocess.PIPE,
                        universal_newlines=True, check=False, timeout=90)
data = json.loads(result.stdout)
(row,) = [row for row in data["components"] if row["name"] == "identity"]
if result.returncode != 1 or (row["version"], row["build"], row["recorded_version"], row["recorded_build"],
                              row["complete"]) != (version, int(completed), version, int(recorded), False):
    raise SystemExit("FAIL: not completed " + completed + " with " + recorded + " recorded: " + json.dumps(row))
pending = data["pending"] or {}
if (pending.get("operation"), pending.get("component")) != ("install", "identity"):
    raise SystemExit("FAIL: no pending Identity install: " + json.dumps(data["pending"]))
print("PASS: build " + completed + " completed, build " + recorded + " recorded and pending")
SPLIT_STATUS
    # Build $build is not completed: the administrator command keeps both,
    # because it read the unfinished install (not because it could not read).
    output=$(retire_release 2>&1)
    printf '%s\n' "$output"
    grep -Fxq "[OK] ${old_release##*/} kept: an installation of identity is unfinished" <<< "$output" \
        || { echo "FAIL: build $old_build was not kept for the unfinished install"; exit 1; }
    for kept in "$old_release" "$product"; do
        rpm -q "${kept##*/}" > /dev/null || { echo "FAIL: ${kept##*/} was removed"; exit 1; }
        sudo -n test -d "$kept" || { echo "FAIL: $kept was removed"; exit 1; }
    done
    # A fresh run of the ordinary command finishes $build.
    runtime_completed "${environment_option[@]}"
    status_release
    healthy
    expected_image "localhost/demo-identity:$requested_version"
    test "$(as_product cat "$state/installed/identity")" = "$installed_marker"
    echo "PASS: Identity $requested_version build $build installed by $product_name"
    ;;
identity-old-build)
    # Build $old_build of the installed version is
    # "already installed" while its package is installed; that run retires
    # it, and delivered again it is refused as older. Neither time does it
    # become the installed build.
    old_rpms="$base/rpm-$bundle-$old_version-$old_build"
    output=$(sudo -n "$product_name-admin" "$old_rpms" </dev/null 2>&1)
    printf '%s\n' "$output"
    grep -Fq "${old_release##*/} $old_version build $old_build is installed" <<< "$output" \
        || { echo "FAIL: build $old_build was not reported as installed"; exit 1; }
    sudo -n test ! -e "$old_release" || { echo "FAIL: $old_release was not retired"; exit 1; }
    ! rpm -q "${old_release##*/}" > /dev/null || { echo "FAIL: ${old_release##*/} is still installed"; exit 1; }
    # Only the old build retires.
    if ! rpm -q "${product##*/}" > /dev/null || ! sudo -n test -d "$product"; then
        echo "FAIL: build $build's release was removed"; exit 1
    fi
    expect_refusal sudo -n "$product_name-admin" "$old_rpms"
    grep -Fq "is older than the installed $bundle $version build $build" <<< "$refusal_output" \
        || { echo "FAIL: build $old_build was not refused as older"; exit 1; }
    test "$(as_product cat "$state/installed/$bundle")" = "$installed_marker"
    echo "PASS: build $old_build installed-then-refused; $bundle stays at $version build $build"
    ;;
identity-before|identity-after)
    as_product python3 - "$action" "$requested_version" "$build" <<'IDENTITY_STATE'
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys


def command(arguments):
    result = subprocess.run(arguments, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                            universal_newlines=True, check=False, timeout=30)
    if result.returncode:
        raise RuntimeError("Identity observation failed")
    return result.stdout


def observe():
    root = Path(os.environ["PRODUCT_STATE"]) / "identity"
    paths = [root / "config.yaml"] + [path for path in (root / "credentials").rglob("*") if path.is_file()]
    required = ("identity-db/password", "signing/signing-cert.pfx", "audit/key")
    if any(not (root / "credentials" / name).is_file() for name in required):
        raise RuntimeError("Missing Identity credential evidence")
    files = {str(path.relative_to(root)): {"hash": hashlib.sha256(path.read_bytes()).hexdigest(), "mode": path.stat().st_mode & 0o777} for path in paths}
    volumes = {}
    for name in ("identity-data", "identity-protection"):
        rows = json.loads(command(["podman", "volume", "inspect", name]))
        if not isinstance(rows, list) or len(rows) != 1:
            raise RuntimeError("Incomplete Identity volume evidence")
        volumes[name] = {key: rows[0][key] for key in ("Name", "Mountpoint", "CreatedAt")}
    rows = json.loads(command(["podman", "inspect", "--format", "json", "identity-server-app"]))
    if not isinstance(rows, list) or len(rows) != 1 or rows[0]["Name"] != "identity-server-app":
        raise RuntimeError("Incomplete Identity image evidence")
    row = rows[0]
    if row["State"]["Status"] != "running" or row["State"]["Health"]["Status"] != "healthy" or not row["Image"]:
        raise RuntimeError("Identity is not healthy")
    return {"files": files, "volumes": volumes, "image": row["Image"].replace("sha256:", ""), "image_name": row["ImageName"]}


def main():
    snapshot = Path(os.environ["PRODUCT_STATE"]) / "identity-lifecycle.json"
    state = observe()
    if sys.argv[1] == "identity-before":
        fd = os.open(str(snapshot), os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, "w") as stream:
            json.dump(state, stream)
    else:
        before = json.loads(snapshot.read_text())
        version, build = sys.argv[2:]
        image = "localhost/demo-identity:" + version
        if state["files"] != before["files"] or state["volumes"] != before["volumes"]:
            raise RuntimeError("Identity credentials, config or data volumes changed")
        if (Path(os.environ["PRODUCT_STATE"]) / "installed/identity").read_text() != version + "\n" + build + "\n":
            raise RuntimeError("Identity version marker missing")
        image_id = command(["podman", "image", "inspect", "--format", "{{.Id}}", image]).strip().replace("sha256:", "")
        if state["image_name"] != image or state["image"] == before["image"] or state["image"] != image_id:
            raise RuntimeError("Rebuilt Identity image is not actually running")
        result = command(["podman", "exec", "identity-server-app", "bash", "-c",
                          'exec 3<>/dev/tcp/127.0.0.1/8080; printf "GET /identity/health HTTP/1.0\\r\\nHost: localhost\\r\\n\\r\\n" >&3; cat <&3'])
        # Each build's own payload (help-upgrade-bundle): "<version> build <n>".
        if '"release":"' + version + " build " + build + '"' not in result:
            raise RuntimeError("New Identity application content is not observable")
    print("PASS: " + sys.argv[1] + "; credential/data/image evidence verified; private values withheld")


try:
    main()
except Exception:
    raise SystemExit("FAIL: Identity lifecycle verification (details withheld)") from None
IDENTITY_STATE
    ;;
help-without-identity)
    healthy
    sudo -n test ! -e "$state/installed/identity"
    sudo -n test ! -e "$state/identity"
    curl --noproxy '*' --cacert <(as_product cat "$state/PKI/private/ca.crt") \
        --resolve "$prod_host:$port:$prod_ip" --fail --silent --show-error --max-time 10 \
        --output /dev/null "https://$prod_host:$port/help/"
    echo 'PASS: platform/help are healthy without Identity installed or DNS-resolvable'
    ;;
platform-before|platform-after|platform-downgrade)
    as_product python3 - "$action" "$state/platform-lifecycle.json" "$product" "$old_release" <<'PLATFORM_LIFECYCLE'
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys


def observe():
    root = Path(os.environ["PRODUCT_STATE"])
    paths = []
    for directory in ("platform", "identity", "app1", "app2", "help", "installed", "routes", "clients", "../config/containers/systemd"):
        paths.extend(path for path in (root / directory).rglob("*") if path.is_file())
    # Quadlets live beside state/ under the installation root.
    files = {str(path.relative_to(root)): hashlib.sha256(path.read_bytes()).hexdigest() for path in paths}
    names = ["platform-proxy-nginx"]
    if sys.argv[1] == "platform-downgrade":
        if (root / "installed/identity").is_file():
            names.extend(["identity-server-app", "identity-postgres-db"])
        for component in ("app1", "app2"):
            if (root / "installed" / component).is_file():
                names.extend([component + "-postgres-db", component + "-todo-backend", component + "-todo-frontend"])
        if (root / "installed/help").is_file():
            names.append("help-web-web")
    containers = {}
    for name in names:
        result = subprocess.run(["podman", "inspect", "--format", "json", name], stdout=subprocess.PIPE, stderr=subprocess.PIPE, universal_newlines=True, check=True)
        rows = json.loads(result.stdout)
        if len(rows) != 1 or rows[0]["Name"] != name:
            raise SystemExit("FAIL: invalid platform inventory")
        state = rows[0]["State"]
        if state["Status"] != "running" or state["Health"]["Status"] != "healthy" or type(state["Pid"]) is not int or state["Pid"] <= 1 or not isinstance(state["StartedAt"], str) or not state["StartedAt"] or type(rows[0]["RestartCount"]) is not int or rows[0]["RestartCount"] < 0:
            raise SystemExit("FAIL: platform is not healthy")
        containers[name] = {"Pid": state["Pid"], "StartedAt": state["StartedAt"], "RestartCount": rows[0]["RestartCount"]}
    return {"files": files, "containers": containers, "version": (root / "installed/platform").read_text().splitlines()[0]}


def main():
    action, snapshot, release, old_release = sys.argv[1:]
    current = observe()
    path = Path(snapshot)
    if action == "platform-before":
        fd = os.open(str(path), os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, "w") as stream:
            json.dump(current, stream)
    elif action == "platform-after":
        before = json.loads(path.read_text())
        expected = (Path(release) / "VERSION").read_text().strip()
        if current["version"] != expected or current["version"] == before["version"]:
            raise SystemExit("FAIL: platform version was not upgraded")
        for name, old in before["containers"].items():
            new = current["containers"][name]
            if new["Pid"] == old["Pid"] or new["StartedAt"] == old["StartedAt"]:
                raise SystemExit("FAIL: expected explicit platform restart")
    else:
        # The previous app bundle is still verified/trusted; refuse its older platform.
        # The absence of "+ podman" lines below is the evidence; --verbose
        # prints them. Both releases come from this checkout.
        deploy = str(Path(old_release) / "deploy.sh")
        result = subprocess.run(["bash", deploy, "install", "--verbose"], stdout=subprocess.PIPE, stderr=subprocess.PIPE, universal_newlines=True, check=False)
        if result.returncode != 1 or "Platform downgrade refused" not in result.stderr or "+ podman" in result.stdout:
            raise SystemExit("FAIL: older platform was not refused before image operations")
        if observe() != current:
            raise SystemExit("FAIL: downgrade refusal changed persistent files or platform processes")
    print("PASS: " + action + "; private state and inspect contents withheld")


try:
    main()
except (OSError, ValueError, TypeError, KeyError, subprocess.CalledProcessError):
    raise SystemExit("FAIL: invalid platform lifecycle observation")
PLATFORM_LIFECYCLE
    ;;
help-content)
    content=$(as_product curl --noproxy '*' --cacert "$state/PKI/private/ca.crt" \
        --resolve "$prod_host:$port:$prod_ip" --fail --silent --show-error --max-time 10 \
        --write-out '\n%{http_code}' "https://$prod_host:$port/help/") \
        || { echo "FAIL: /help/ gave no successful answer over HTTPS"; exit 1; }
    serves_help_release "$content" "$requested_version" \
        || { echo "FAIL: /help/ does not serve help $requested_version"; exit 1; }
    echo "PASS: help $requested_version served via verified HTTPS"
    ;;
app-retire|help-retire|platform-retire|identity-retire)
    retire_release
    sudo -n test ! -e "$old_release"
    echo "PASS: old $bundle release and its own trust retired after verification"
    ;;
prepare-host)
    lab_host_baseline
    account_home=$(getent passwd "$service_user" | cut -d: -f6)
    [[ $account_home == /home/* ]]
    # The administrator command prepares the host (prepare-host.sh) with the
    # first release it installs.
    prepare_release
    # The documented bootstrap file, written by the account itself.
    sudo -n -H -u "$service_user" bash -c '
        umask 077
        mkdir -p "$HOME/.$1"
        printf "INSTALL_ROOT=%s\n" "$2" > "$HOME/.$1/$1.env"
        chmod 0700 "$HOME/.$1"
        chmod 0600 "$HOME/.$1/$1.env"
    ' bash "$product_name" "$install_root"
    # Constrain the login home after bootstrap: the product must not write to it.
    sudo -n chmod 0555 "$account_home"
    home_inventory > "$base/home-inventory-before"
    echo "PASS: $service_user prepared; home $account_home read-only with only the bootstrap file added"
    ;;
home-unchanged)
    # Product writes never appear in the login home, including after reboot.
    home_inventory > "$base/home-inventory-after"
    # The inventory already holds every size; the 0700 bootstrap folder is
    # readable only through sudo, so nothing here reads the home unprivileged.
    diff "$base/home-inventory-before" "$base/home-inventory-after"
    echo "PASS: login home unchanged since bootstrap"
    ;;
help-alone)
    prepare_release
    as_product python3 -B - "$product/deploy.sh" <<'HELP_ALONE'
import os
import pathlib
import subprocess
import sys


def main():
    """Require a clean dependency refusal without creating any component state."""
    result = subprocess.run(["bash", sys.argv[1], "install"], stdout=subprocess.PIPE,
                            stderr=subprocess.PIPE, universal_newlines=True, check=False)
    print(result.stdout, end="")
    print(result.stderr, end="", file=sys.stderr)
    if result.returncode != 1 or result.stderr.strip() != "ERROR: Install the separate platform bundle before installing help":
        raise SystemExit("FAIL: help-alone did not refuse the missing platform")
    home = pathlib.Path(os.environ["PRODUCT_STATE"])
    if any((home / name).exists() for name in ("installed", "platform", "identity", "app1", "app2", "help", "routes", "clients")):
        raise SystemExit("FAIL: help-alone changed persistent component state")
    print("PASS: help-alone refused missing platform without component writes")


main()
HELP_ALONE
    output=$(as_product podman ps -aq)
    test -z "$output"
    ;;
upgrade)
    prepare_release
    if [[ $bundle == app1 ]]; then
        # The neutral app1 release deployed with a target
        # environment file that overrides its marker; later installs of this
        # run use the same file (environment_option).
        place_environment lab <<'LAB_ENVIRONMENT'
components: [platform, identity, app1, app2, help]
overrides:
  app1:
    ENVIRONMENT:
      backend:
        DEMO_CONFIG_LAYER: environment-lab
LAB_ENVIRONMENT
        printf '%s\n' environment-lab > "$base/expected-app1-layer"
    fi
    validate_release
    install_checked
    healthy
    if [[ $bundle == app1 ]]; then seed_content prod release-v2; fi
    echo 'PASS: upgraded and healthy; old release/trust retained until controller e2e checks pass'
    ;;
persistent-state)
    as_product python3 - <<'HASHES'
import os
import hashlib
import json
import pathlib
import ssl


def main():
    """Hash private persistent files for the controller without printing their contents."""
    root = pathlib.Path(os.environ["PRODUCT_STATE"])
    paths = []
    for component in ("platform", "identity", "app1", "app2", "help"):
        config = root / component / "config.yaml"
        if config.is_file():
            paths.append(config)
        for directory in ("credentials", "files"):
            paths.extend(p for p in (root / component / directory).rglob("*") if p.is_file())
    for directory in ("PKI/private", "routes", "clients"):
        paths.extend(p for p in (root / directory).rglob("*") if p.is_file())
    if not paths:
        raise SystemExit("FAIL: no persistent files")
    hashes = {str(p.relative_to(root)): hashlib.sha256(p.read_bytes()).hexdigest() for p in sorted(paths)}
    ca = ssl.PEM_cert_to_DER_cert((root / "PKI/private/ca.crt").read_text())
    print(json.dumps({"files_sha256": hashes, "ca_der_sha256": hashlib.sha256(ca).hexdigest()}, sort_keys=True))


main()
HASHES
    ;;
publish-release)
    # The transferred RPM becomes this bundle's current version; the install
    # step installs it with the administrator command.
    rpm_files=("$base/rpm-$bundle-$requested_version-$build/"*.noarch.rpm)
    [[ ${#rpm_files[@]} == 1 && -f ${rpm_files[0]} ]]
    printf '%s %s\n' "$requested_version" "$build" > "$base/version-$bundle"
    cat "$base/version-$bundle"
    ;;
registry-offline)
    # acceptance/registry_test.py: the images of the one-component fixture's
    # release, read from its RPM on DEV, with their checksums; this fixture
    # consumes only images, so nothing of the release is executed here.
    cd "$base/registry"
    sha256sum -c SHA256SUMS
    test "$(awk '{print $2}' SHA256SUMS | tr '\n' ' ')" = 'image-id images.tar '
    image=$(tar -xOf images.tar images/images.txt)
    [[ $image =~ ^127\.0\.0\.1:[0-9]+/acceptance/busybox:1\.37\.0$ ]]
    # Unpacked by the runtime account, from the stdin this shell opened: the account
    # cannot read the file itself.
    layout=$(as_product mktemp -d /var/tmp/registry-offline.XXXXXX)
    as_product tar -xf - -C "$layout" < images.tar
    as_product podman pull --quiet "oci:$layout/images:$image"
    as_product rm -rf "$layout"
    # The ID DEV read from the source image: another image can also answer the command below.
    loaded=$(as_product podman image inspect --format '{{.Id}}' "$image")
    [[ ${loaded#sha256:} == "$(cat image-id)" ]] || { echo "FAIL: $image is loaded with the ID $loaded"; exit 1; }
    as_product podman images --format '{{.Repository}}:{{.Tag}}'
    result=$(as_product podman run --rm --pull=never --network=none "$image" sh -c 'printf registry-offline-ok')
    test "$result" = registry-offline-ok
    echo 'PASS: registry name and image ID preserved by the release; image runs offline with pull=never'
    healthy
    audit_with_evidence check
    ;;
install)
    prepare_release
    install_configuration
    validate_release
    date +%s > "$base/install-start-$bundle"
    install_checked
    as_product podman ps --all
    sudo -n -H -u "$service_user" cat "$product/images/images.txt" | while read -r image; do as_product podman image exists "$image"; done
    ;;
database-auth)
    as_product python3 - <<'DATABASE_AUTH'
import json
import pathlib
import subprocess
import sys
import os
import stat
import yaml

# Fixed code only; sibling credentials go over stdin, never argv or generated code.
CHECK = """
import json
import sys
import psycopg
from database import authentication_failed, parameters
try:
    values = parameters()
    with psycopg.connect(**values, connect_timeout=5) as connection:
        if connection.execute("SELECT 1").fetchone()[0] != 1:
            raise RuntimeError("Unexpected query result")
    values["password"] = json.load(sys.stdin)["sibling_password"]
    try:
        with psycopg.connect(**values, connect_timeout=5) as connection:
            connection.execute("SELECT 1")
    except psycopg.Error as error:
        if not authentication_failed(error):
            raise RuntimeError("Expected authentication failure") from None
    else:
        raise RuntimeError("Sibling password unexpectedly authenticated")
except Exception:
    print("FAIL: database credential check (details withheld)")
    sys.exit(1)
print("PASS: correct secret connects; sibling password authentication rejected")
"""


def logs_safe(home):
    credentials, containers = [], ["identity-server-app", "identity-postgres-db"]
    for component, relative in (("identity", "identity-db"), ("app1", "database"), ("app2", "database")):
        if not (home / "installed" / component).exists():
            continue
        credentials.append((home / component / "credentials" / relative / "password").read_bytes().decode("utf-8").rstrip("\n"))
        if component != "identity":
            containers += [component + "-todo-backend", component + "-postgres-db"]
    for container in containers:
        result = subprocess.run(["podman", "logs", container], stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                universal_newlines=True, check=False)
        content = result.stdout + result.stderr
        if result.returncode or any(value in content for value in credentials) or ("password=" in content.lower() and "host=" in content.lower()):
            raise RuntimeError("Database log safety check failed (content withheld)")
    product = os.environ["PRODUCT_NAME"]
    for path in pathlib.Path(os.environ["PRODUCT_ROOT"], "config/containers/systemd").glob(product + "-*.yaml"):
        if stat.S_IMODE(path.stat().st_mode) != 0o600:
            raise RuntimeError("Rendered install YAML is not mode 0600")
        for doc in yaml.safe_load_all(path.read_text()):
            if doc and doc.get("kind") == "ConfigMap":
                data = json.dumps(doc.get("data", {}))
                if any(value in data for value in credentials):
                    raise RuntimeError("ConfigMap contains database password (content withheld)")
    print("PASS: database/client logs contain no database passwords; YAML 0600; ConfigMaps safe")


def main():
    home = pathlib.Path(os.environ["PRODUCT_STATE"])
    logs_safe(home)
    result = subprocess.run(["podman", "exec", "identity-server-app", "dotnet", "Identity.dll", "--database-check"],
                            stdout=subprocess.PIPE, stderr=subprocess.PIPE, universal_newlines=True, check=False)
    if result.returncode or "verified via ConnectionStrings__Default" not in result.stdout:
        raise RuntimeError("Identity runtime environment connection check failed")
    print("PASS: installed Identity uses ConnectionStrings__Default")
    for component, sibling in (("app1", "app2"), ("app2", "app1")):
        if not (home / "installed" / component).exists() or not (home / "installed" / sibling).exists():
            continue
        password = (home / sibling / "credentials/database/password").read_bytes().decode("utf-8").rstrip("\n")
        result = subprocess.run(["podman", "exec", "-i", component + "-todo-backend", "python", "-c", CHECK],
                                input=json.dumps({"sibling_password": password}), stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                universal_newlines=True, check=False)
        if result.returncode or result.stdout.strip() != "PASS: correct secret connects; sibling password authentication rejected":
            raise RuntimeError("Installed app database authentication check failed")
        print("PASS: " + component + " correct secret connects; sibling password authentication rejected")


try:
    main()
except Exception:
    raise SystemExit("FAIL: installed database credentials (details withheld)") from None
DATABASE_AUTH
    # The service user cannot read the system journal; root reads its records only.
    sudo -n "${as_root_env[@]}" python3 - "$(id -u "$service_user")" "$run_started" <<'DATABASE_JOURNAL'
import os
import pathlib
import subprocess
import sys


def credentials(home):
    """Read retained passwords and the audit key of installed components without printing them."""
    values = []
    for component, relative in (("identity", "identity-db/password"), ("identity", "signing/pfx-password"),
                                ("identity", "audit/key"), ("app1", "database/password"), ("app2", "database/password")):
        if (home / "installed" / component).exists():
            values.append((home / component / "credentials" / relative).read_bytes().decode("utf-8").rstrip("\n"))
    return [value for value in values if value]


def main(uid, since):
    """Require a readable, nonempty service-user journal without any database password."""
    values = credentials(pathlib.Path(os.environ["PRODUCT_STATE"]))
    result = subprocess.run(["journalctl", "_UID=" + uid, "--since", "@" + since, "--no-pager", "--output=cat"],
                            stdout=subprocess.PIPE, stderr=subprocess.PIPE, universal_newlines=True,
                            check=False, timeout=60)
    if result.returncode:
        raise RuntimeError("Service user journal could not be read")
    if not result.stdout.strip():
        raise RuntimeError("Service user journal has no records since run start")
    if any(value in result.stdout + result.stderr for value in values):
        raise RuntimeError("Service user journal contains a database password (content withheld)")
    print("PASS: service user journal ({} records since run start) contains no database passwords".format(
        len(result.stdout.splitlines())))


if __name__ == "__main__":
    try:
        main(sys.argv[1], sys.argv[2])
    except (OSError, UnicodeError, RuntimeError, subprocess.TimeoutExpired) as error:
        raise SystemExit("FAIL: " + (str(error) if isinstance(error, RuntimeError) else "journal check failed (details withheld)"))
DATABASE_JOURNAL
    ;;
health) healthy;;
audit-digest)
    # See audit_digest; the role picks dev or prod.
    audit_digest "${role,,}"
    ;;
whoami-chain-mounts)
    # The trust chain in the running backend: both single-file subPath
    # mounts hold the environment's CA and the image's own CA files remain.
    # They come from MOUNTS secret files and must be read-only.
    podman --version
    printf 'SELinux: %s\n' "$(getenforce)"
    # The runtime account's shell expands the script's own variables.
    # shellcheck disable=SC2016
    as_product bash -c '
        set -euo pipefail
        for name in root ca; do
            podman exec app3-whoami-backend cat "/etc/ssl/certs/$1-$name.pem" | cmp -s - "$2/PKI/private/ca.crt" \
                || { echo "FAIL: /etc/ssl/certs/$1-$name.pem is not the environment CA"; exit 1; }
        done
        count=$(podman exec app3-whoami-backend sh -c "ls /etc/ssl/certs | wc -l")
        [[ $count -gt 2 ]] || { echo "FAIL: the image CA files are hidden ($count entries)"; exit 1; }
        writable=$(podman inspect app3-whoami-backend \
            --format "{{range .Mounts}}{{.Destination}} {{.RW}}{{println}}{{end}}")
        for name in root ca; do
            grep -Fxq "/etc/ssl/certs/$1-$name.pem false" <<< "$writable" \
                || { echo "FAIL: /etc/ssl/certs/$1-$name.pem is not a read-only mount"; exit 1; }
        done
        echo "PASS: read-only subPath files hold the environment CA; $count entries in /etc/ssl/certs"
    ' bash "$product_name" "$state"
    ;;
whoami-log-safety)
    whoami_backend_log
    whoami_log_safety "$whoami_output"
    ;;
whoami-restart)
    user_service restart "$product_name-app3.service"
    healthy
    ;;
whoami-chain-break)
    # An unrelated CA in both trust-chain files: the backend must refuse the proxy.
    as_product openssl req -x509 -newkey rsa:2048 -nodes -keyout /dev/null \
        -out "$state/app3/unrelated-ca.crt" -subj /CN=Unrelated-acceptance-CA -days 2
    whoami_configure '' "$state/app3/unrelated-ca.crt"
    answer=$(whoami_login)
    printf 'Sign-in start answered HTTP %s\n' "${answer%% *}"
    [[ $answer == "500 "* ]] || { echo 'FAIL: sign-in did not fail without the environment CA'; exit 1; }
    reason=$(whoami_log 'errors in the certificate chain: [A-Za-z]+')
    [[ $reason == *PartialChain* || $reason == *UntrustedRoot* ]] \
        || { echo 'FAIL: no certificate chain error in the backend log'; exit 1; }
    echo "PASS: without the environment CA the backend refuses the proxy ($reason)"
    ;;
whoami-internal)
    # Variant b with the unrelated CA still mounted: success shows the chain is unused.
    whoami_configure http://identity-server:8080/identity "$state/app3/unrelated-ca.crt"
    [[ -n $(whoami_log 'Identity metadata through the internal address [^;]+') ]] \
        || { echo 'FAIL: the backend did not select the internal address'; exit 1; }
    answer=$(whoami_login)
    [[ $answer == "302 https://$prod_host:$port/identity/connect/authorize?"* ]] \
        || { echo 'FAIL: the browser is not sent to the public authorize endpoint'; exit 1; }
    echo 'PASS: internal variant selected; the browser still goes to the public authorize endpoint'
    ;;
whoami-restore)
    whoami_configure '' "$state/PKI/private/ca.crt"
    as_product rm -f -- "$state/app3/unrelated-ca.crt"
    [[ -n $(whoami_log 'Identity metadata through the public origin') ]] \
        || { echo 'FAIL: the backend did not return to the public origin'; exit 1; }
    answer=$(whoami_login)
    [[ $answer == "302 https://$prod_host:$port/identity/connect/authorize?"* ]] \
        || { echo 'FAIL: sign-in does not start after restoring the environment CA'; exit 1; }
    echo 'PASS: public variant with the environment CA restored'
    ;;
check)
    profile
    healthy
    user_service is-active "$product_name-network.service"
    generated=$(as_product /usr/lib/systemd/user-generators/podman-user-generator --dryrun)
    printf '%s\n' "$generated"
    grep -q 'podman-user-wait-network-online.service' <<< "$generated"
    output=$(sudo -n podman ps -aq)
    test -z "$output"
    # The user manager (and so the Quadlet generator and every
    # service, also after reboot) uses the installation root's config/storage.
    manager_env=$(user_service show-environment)
    grep -qx "XDG_CONFIG_HOME=$install_root/config" <<< "$manager_env"
    grep -qx "XDG_DATA_HOME=$install_root/storage" <<< "$manager_env"
    for component in $(installed_components); do
        source_path=$(user_service show -p SourcePath --value "$product_name-$component.service")
        [[ $source_path == "$install_root/config/containers/systemd/$product_name-$component.kube" ]] \
            || { echo "FAIL: $component unit generated from ${source_path@Q}"; exit 1; }
    done
    graphroot=$(as_product podman info --format '{{.Store.GraphRoot}}')
    [[ $graphroot == "$install_root/storage/containers/storage" ]] || { echo "FAIL: graphroot ${graphroot@Q}"; exit 1; }
    echo "PASS: user manager, generated units and Podman graphroot use $install_root"
    sudo -n ls -Zd "$install_root" "$state" "$install_root/config" "$install_root/storage/containers/storage"
    sudo -n "${as_root_env[@]}" python3 - <<'PERMISSIONS'
import os
import pathlib
import pwd
import stat


def main():
    """Require private state and readable Quadlets for every installed component."""
    product = os.environ["PRODUCT_NAME"]
    account = pwd.getpwnam(os.environ["SERVICE_USER"])
    root = pathlib.Path(os.environ["PRODUCT_STATE"])
    units = pathlib.Path(os.environ["PRODUCT_ROOT"], "config/containers/systemd")
    paths = {root: 0o700, root / "PKI/private": 0o700, root.parent / "config": 0o700,
             root.parent / "storage": 0o700}
    paths[units / (product + ".network")] = 0o644
    for marker in (root / "installed").glob("*"):
        component = marker.name
        paths[root / component / "config.yaml"] = 0o600
        for directory in ("credentials", "files"):
            folder = root / component / directory
            if folder.is_dir():
                paths[folder] = 0o700
                for path in folder.rglob("*"):
                    paths[path] = 0o700 if path.is_dir() else 0o600
        paths[units / (product + "-" + component + ".yaml")] = 0o600
        paths[units / (product + "-" + component + ".kube")] = 0o644
    for path, mode in sorted(paths.items()):
        item = path.lstat()
        if (item.st_uid != account.pw_uid or item.st_gid != account.pw_gid
                or stat.S_IMODE(item.st_mode) != mode):
            raise SystemExit("FAIL: private ownership/mode: " + str(path))
        print("PASS: {0}:{0} {1:04o} {2}".format(account.pw_name, mode, path))


main()
PERMISSIONS
    container_ids=$(as_product podman ps -aq)
    test -n "$container_ids"
    mapfile -t containers <<< "$container_ids"
    upper_dirs=$(as_product podman inspect --format '{{.GraphDriver.Data.UpperDir}}' "${containers[@]}")
    while read -r upper; do
        [[ $upper == "$install_root/storage/containers/storage/"* ]] || { echo "FAIL: container layer outside $install_root"; exit 1; }
    done <<< "$upper_dirs"
    sudo -n "${as_root_env[@]}" python3 - "$upper_dirs" <<'LABELS'
import os
import pathlib
import re
import stat
import subprocess
import sys

try:
    import selinux
except ImportError:
    raise SystemExit("FAIL: the selinux Python module is missing; install the host's policycoreutils-python-utils before the snapshot")

HOME = pathlib.Path(os.environ["PRODUCT_STATE"])
ROOT = pathlib.Path(os.environ["PRODUCT_ROOT"])
STORAGE = ROOT / "storage/containers/storage"
CUSTOMIZABLE = pathlib.Path("/etc/selinux/targeted/contexts/customizable_types")


def context_type(context):
    """Get the type from an SELinux context and reject an invalid format."""
    parts = context.rstrip("\x00").split(":")
    if len(parts) < 4:
        raise RuntimeError("Invalid SELinux context: " + context)
    return parts[2]


def policy_type(path):
    """Get the policy type using the path's lstat file type; reject errors without fallback."""
    try:
        mode = stat.S_IFMT(os.lstat(str(path)).st_mode)
    except OSError as error:
        raise RuntimeError("lstat failed for {}: {}".format(path, error)) from None
    status, context = selinux.matchpathcon(str(path), mode)
    if status != 0:
        raise RuntimeError("matchpathcon failed: " + str(path))
    return context_type(context)


def check_equivalence():
    """Confirm the container equivalence with policy probes that need no files."""
    probes = ((STORAGE / "overlay-layers", "container_ro_file_t"),
              (STORAGE / "volumes/x/_data/y", "container_file_t"))
    for path, expected in probes:
        status, context = selinux.matchpathcon(str(path), 0)
        if status != 0:
            raise RuntimeError("matchpathcon failed for policy probe: " + str(path))
        actual = context_type(context)
        print("POLICY {} type={} expected={}".format(path, actual, expected))
        if actual != expected:
            raise RuntimeError("The container equivalence is missing or gives the wrong type: " + str(path))


def check_label(path):
    """Log the actual and expected type and reject deviations from the policy."""
    actual = context_type(os.getxattr(str(path), "security.selinux", follow_symlinks=False).decode())
    expected = policy_type(path)
    print("LABEL {} actual={} expected={}".format(path, actual, expected))
    if actual != expected:
        raise RuntimeError("SELinux type deviates from the policy: " + str(path))


def writable_layers(output):
    """Validate UpperDir of existing containers and return their writable layer IDs."""
    layers = set()
    for path in output.splitlines():
        match = re.fullmatch(re.escape(str(STORAGE)) + r"/overlay/([0-9a-f]{64})/diff", path)
        if not match:
            raise RuntimeError("Unexpected UpperDir from podman inspect: " + path)
        layers.add(match.group(1))
    if not layers:
        raise RuntimeError("No writable container layers found")
    return layers


def classify_line(line, customizable, upper_layers):
    """Classify one dry-run line with narrow rules or reject it."""
    proposal = re.fullmatch(r"Would relabel (.+) from (\S+) to (\S+)", line)
    preserved = re.fullmatch(r"(.+) not reset as customized by admin to (\S+)", line)
    if proposal:
        path, before, after = proposal.groups()
        before, after = context_type(before), context_type(after)
    elif preserved:
        path, context = preserved.groups()
        before, after = context_type(context), policy_type(path)
    else:
        raise RuntimeError("Unclassified restorecon line: " + line)
    prefix = str(STORAGE) + "/"
    if not path.startswith(prefix) or ".." in pathlib.Path(path).parts:
        raise RuntimeError("restorecon line outside storage: " + line)
    relative = path[len(prefix):]
    # container.if's named transition for 'artifacts'; container.fc's path default.
    if (proposal and re.fullmatch(r"overlay-containers/[0-9a-f]{64}/userdata/artifacts", relative)
            and before == "container_ro_file_t" and after == "container_var_lib_t"
            and policy_type(path) == after):
        return "ARTIFACT_DIRECTORY_TRANSITION"
    # container_file_t is customizable; preserve Podman's writable labels.
    if preserved and before == "container_file_t" and before in customizable:
        if re.fullmatch(r"volumes/[^/]+/_data(?:/.*)?", relative) and after == "container_file_t":
            return "CUSTOM_VOLUME_CONTENT"
        layer = re.fullmatch(r"overlay/([0-9a-f]{64})/diff(?:/.*)?", relative)
        if layer and layer.group(1) in upper_layers and after == "container_ro_file_t":
            return "CUSTOM_WRITABLE_LAYER"
        if re.fullmatch(r"overlay-containers/[0-9a-f]{64}/rootfs/upper(?:/.*)?", relative) and after == "container_var_lib_t":
            return "CUSTOM_WRITABLE_ROOTFS"
    raise RuntimeError("Unclassified restorecon line: " + line)


def dryrun(arguments):
    """Log read-only restorecon output and reject the command's failing status."""
    result = subprocess.run(["restorecon", "-n", "-v", "-R"] + arguments,
                            stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                            universal_newlines=True, check=False)
    print("$ restorecon -n -v -R " + " ".join(arguments))
    print(result.stdout, end="")
    print(result.stderr or "", end="", file=sys.stderr)
    if result.returncode:
        raise RuntimeError("restorecon dry-run failed: exit " + str(result.returncode))
    if result.stderr:
        raise RuntimeError("restorecon dry-run wrote diagnostics to stderr")
    return result.stdout


def main():
    """Check policy, actual labels and the classified dry run without relabeling."""
    check_equivalence()
    upper_layers = writable_layers(sys.argv[1])
    for layer in sorted(upper_layers):
        print("WRITABLE_LAYER " + layer)
    for name in ("", "overlay", "overlay-layers", "overlay-images", "overlay-containers", "volumes"):
        check_label(STORAGE / name)
    volumes = sorted((STORAGE / "volumes").glob("*/_data"))
    if not volumes:
        raise RuntimeError("No volume data found")
    for root in volumes:
        check_label(root)
        for directory, dirs, files in os.walk(str(root)):
            for name in sorted(dirs + files):
                check_label(pathlib.Path(directory) / name)
    outputs, failures = [], []
    # Both dry runs are read-only evidence, even when the first one reports an error.
    for arguments in (["-e", str(STORAGE), str(HOME), str(ROOT / "config"), str(ROOT / "storage")], [str(STORAGE)]):
        try:
            outputs.append(dryrun(arguments))
        except RuntimeError as error:
            outputs.append("")
            failures.append(str(error))
    if failures:
        raise RuntimeError("; ".join(failures))
    outside, inside = outputs
    if outside:
        raise RuntimeError("restorecon proposes changes outside storage")
    customizable = set(CUSTOMIZABLE.read_text().splitlines())
    for line in inside.splitlines():
        rule = classify_line(line, customizable, upper_layers)
        print("RULE {}: {}".format(rule, line))
    print("PASS: policy, actual labels and classified restorecon dry run")


if __name__ == "__main__":
    try:
        main()
    except (OSError, RuntimeError) as error:
        raise SystemExit("FAIL: " + str(error))
LABELS
    audit_with_evidence check
    as_product python3 - <<'CREDENTIAL_FILES'
import os
import hashlib
import json
import subprocess
from pathlib import Path

ROOT = Path(os.environ["PRODUCT_STATE"])
NAMES = ("session-key", "todo-client.key", "todo-client.crt", "ca.crt")
# Fixed code only: no source bytes, credentials or configuration in argv/logs.
PROBE = r"""
import errno
import hashlib
import json
import os
import stat
from pathlib import Path

files = {}
for path in sorted(Path("/certificates").iterdir()):
    info = path.stat()
    if not stat.S_ISREG(info.st_mode):
        raise SystemExit(1)
    files[path.name] = {
        "sha256": hashlib.sha256(path.read_bytes()).hexdigest(),
        "mode": stat.S_IMODE(info.st_mode), "uid": info.st_uid, "gid": info.st_gid,
    }
    try:
        descriptor = os.open(str(path), os.O_WRONLY)
    except OSError as error:
        if error.errno != errno.EROFS:
            raise SystemExit(1)
    else:
        os.close(descriptor)
        raise SystemExit(1)
print(json.dumps(files, sort_keys=True))
"""


def main():
    """Check actual app credential bytes, mode, ownership and read-only/backend isolation."""
    for component in ("app1", "app2"):
        if not (ROOT / "installed" / component).is_file():
            continue
        expected = {}
        for name in NAMES:
            source = ROOT / component / "credentials/todo" / name
            expected[name] = {
                "sha256": hashlib.sha256(source.read_bytes()).hexdigest(),
                "mode": 0o400, "uid": 0, "gid": 0,
            }
        result = subprocess.run(
            ["podman", "exec", component + "-todo-backend", "python", "-c", PROBE],
            stdout=subprocess.PIPE, stderr=subprocess.PIPE, check=False, timeout=20,
        )
        if result.returncode or json.loads(result.stdout) != expected:
            raise RuntimeError("Backend credential content, mode or ownership mismatch")
        frontend = subprocess.run(
            ["podman", "inspect", "--format", "{{json .Mounts}}", component + "-todo-frontend"],
            stdout=subprocess.PIPE, stderr=subprocess.PIPE, check=False, timeout=10,
        )
        if frontend.returncode:
            raise RuntimeError("Cannot inspect frontend credential isolation")
        for mount in json.loads(frontend.stdout) or []:
            destination = mount["Destination"].rstrip("/")
            if destination == "/certificates" or destination.startswith("/certificates/") or destination == "/run/secrets" or destination.startswith("/run/secrets/"):
                raise RuntimeError("Frontend has a credential mount")
        if (ROOT / component / "files" / (component + "-signing.tar")).exists():
            raise RuntimeError("Unexpected app credential import archive in fresh state")
        print("PASS: " + component + " credentials match private read-only backend files; no frontend mount")


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, KeyError, TypeError, RuntimeError, subprocess.TimeoutExpired):
        raise SystemExit("FAIL: app credential delivery check failed; details withheld")
CREDENTIAL_FILES
    components=$(installed_components)
    for component in $components; do
        if [[ $component == app1 || $component == app2 ]]; then
            as_product podman exec "$component-todo-backend" python -c "import socket; socket.create_connection(('$component-postgres',5432),5).close()"
        fi
    done
    as_product podman exec platform-proxy-nginx wget -qO- http://identity-server:8080/identity/.well-known/openid-configuration
    # Only matching pull evidence, not arbitrary application logs with auth data.
    uid=$(id -u "$service_user")
    journal=$(sudo -n journalctl _UID="$uid" --since "@$run_started" --no-pager)
    if grep -Ei 'Trying to pull|Pulling image|pull access denied' <<< "$journal"; then
        echo 'FAIL: install attempted a pull'; exit 1
    fi
    echo 'PASS: journal contains no pull attempts'
    ;;
whoami-e2e|whoami-session-create|whoami-session-check|whoami-session-logout)
    # DEV against PROD with the transferred CA and demo passwords (08-credentials).
    cd "$src"
    export PUBLIC_ORIGIN="https://$prod_host:$port" CONNECT_IP="$prod_ip"
    export SMOKE_CA_FILE="$private/ca.crt" SMOKE_PASSWORD_DIR="$private"
    if [[ $action == whoami-e2e ]]; then
        .venv-smoke/bin/python dev/whoami-smoke-test.py
    else
        .venv-smoke/bin/python acceptance/whoami_session.py "${action#whoami-session-}" "$private/whoami-session.json"
    fi
    ;;
prod-e2e|markers-create|markers-check|shared-login|survivor-e2e|survivor-markers|app1-e2e|app1-markers-create|app1-markers-check)
    cd "$src"
    export PUBLIC_ORIGIN="https://$prod_host:$port" CONNECT_IP="$prod_ip"
    export SMOKE_CA_FILE="$private/ca.crt" SMOKE_PASSWORD_DIR="$private"
    if [[ $action == shared-login ]]; then
        .venv-smoke/bin/python acceptance/shared_login.py
    else
        apps="app1 app2"
        if [[ $action == survivor-* ]]; then apps=app2; fi
        if [[ $action == app1-* ]]; then apps=app1; fi
        for app in $apps; do
            export APP_BASE_PATH=/$app
            if [[ $action == prod-e2e || $action == survivor-e2e || $action == app1-e2e ]]; then
                .venv-smoke/bin/python dev/smoke-test.py
            else
                operation=${action#app1-}
                operation=${operation#markers-}
                if [[ $action == survivor-markers ]]; then operation=check; fi
                .venv-smoke/bin/python acceptance/markers.py "$operation" "$base/markers-$app.json" "$run"
            fi
        done
    fi
    ;;
stop)
    components=$(installed_components)
    for component in $components; do user_service stop "$product_name-$component.service"; done
    output=$(as_product podman ps -q)
    test -z "$output"
    as_product podman secret ls
    as_product podman volume ls
    ;;
start|restart)
    components=$(installed_components)
    for component in $components; do user_service "$action" "$product_name-$component.service"; done
    healthy
    ;;
crash)
    python3 - <<'CRASH'
import json
import os
import shlex
import subprocess
import sys
import time

CONTAINER = "app1-todo-backend"


def product_command(arguments):
    """Build a Podman call as the service user from the right home and runtime."""
    return ["sudo", "-n", "-H", "-u", os.environ["SERVICE_USER"], "env",
            "PRODUCT_ROOT=" + os.environ["PRODUCT_ROOT"], "bash", "-c",
            'cd "$HOME" || exit; export XDG_RUNTIME_DIR="/run/user/$(id -u)"; '
            'export XDG_CONFIG_HOME="$PRODUCT_ROOT/config" XDG_DATA_HOME="$PRODUCT_ROOT/storage"; exec "$@"',
            "bash"] + arguments


def command(arguments):
    """Return stdout without logging inspect content and keep stderr also on failure."""
    print("$ " + " ".join(shlex.quote(arg) for arg in arguments))
    result = subprocess.run(arguments, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                            universal_newlines=True, check=False, timeout=10)
    print(result.stderr or "", end="", file=sys.stderr)
    if result.returncode:
        raise RuntimeError("Crash test command failed: exit " + str(result.returncode))
    return result.stdout


def inspect_container():
    """Parse inspect JSON and validate only the fields the check uses."""
    try:
        template = ('[{"State":{"Pid":{{.State.Pid}},"Running":{{.State.Running}},'
                    '"StartedAt":{{json .State.StartedAt}},'
                    '"StoppedByUser":{{.State.StoppedByUser}},'
                    '"Health":{"Status":{{json .State.Health.Status}}}},'
                    '"RestartCount":{{.RestartCount}}}]')
        rows = json.loads(command(product_command(["podman", "inspect", "--format", template, CONTAINER])))
        if not isinstance(rows, list) or len(rows) != 1:
            raise ValueError("Expected one container")
        state = rows[0]["State"]
        result = {"Pid": state["Pid"], "Running": state["Running"],
                  "StartedAt": state["StartedAt"], "RestartCount": rows[0]["RestartCount"],
                  "StoppedByUser": state["StoppedByUser"]}
        if (type(result["Pid"]) is not int or result["Pid"] < 0
                or type(result["Running"]) is not bool
                or (result["Running"] and result["Pid"] <= 1)
                or type(result["RestartCount"]) is not int or result["RestartCount"] < 0
                or type(result["StoppedByUser"]) is not bool
                or not isinstance(result["StartedAt"], str) or not result["StartedAt"].strip()):
            raise ValueError("Invalid state fields")
    except (ValueError, KeyError, TypeError):
        raise RuntimeError("Invalid or empty container state from inspect") from None
    return result


def main():
    """Kill the host process once and require one automatic restart within 60 seconds."""
    before = inspect_container()
    if not before["Running"] or before["StoppedByUser"]:
        raise RuntimeError("The container must be running and not stopped by the user before the crash test")
    print("BEFORE " + json.dumps(before, sort_keys=True))
    command(["sudo", "-n", "kill", "-KILL", str(before["Pid"])])
    deadline = time.monotonic() + 60
    while time.monotonic() < deadline:
        after = inspect_container()
        print("AFTER " + json.dumps(after, sort_keys=True))
        if after["StoppedByUser"]:
            raise RuntimeError("StoppedByUser was set during the crash test")
        if after["RestartCount"] > before["RestartCount"] + 1:
            raise RuntimeError("The container restarted more than once")
        if (after["Running"] and after["RestartCount"] == before["RestartCount"] + 1
                and after["Pid"] != before["Pid"] and after["StartedAt"] != before["StartedAt"]):
            print("PASS: one automatic restart with a new PID and start time after the process crash")
            return
        time.sleep(min(2, max(0, deadline - time.monotonic())))
    raise RuntimeError("No verified automatic restart within 60s")


if __name__ == "__main__":
    try:
        main()
    except (OSError, RuntimeError, subprocess.TimeoutExpired) as error:
        raise SystemExit("FAIL: " + str(error))
CRASH
    healthy
    wait_backend
    ;;
hang)
    python3 - <<'HANG'
import json
import os
import shlex
import subprocess
import sys
import time

CONTAINER = "app1-todo-backend"


def product_command(arguments):
    """Build a Podman call as the service user from the right home and runtime."""
    return ["sudo", "-n", "-H", "-u", os.environ["SERVICE_USER"], "env",
            "PRODUCT_ROOT=" + os.environ["PRODUCT_ROOT"], "bash", "-c",
            'cd "$HOME" || exit; export XDG_RUNTIME_DIR="/run/user/$(id -u)"; '
            'export XDG_CONFIG_HOME="$PRODUCT_ROOT/config" XDG_DATA_HOME="$PRODUCT_ROOT/storage"; exec "$@"',
            "bash"] + arguments


def command(arguments):
    """Return stdout without logging inspect content and keep stderr also on failure."""
    print("$ " + " ".join(shlex.quote(arg) for arg in arguments))
    result = subprocess.run(arguments, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                            universal_newlines=True, check=False, timeout=10)
    print(result.stderr or "", end="", file=sys.stderr)
    if result.returncode:
        raise RuntimeError("Hang test command failed: exit " + str(result.returncode))
    return result.stdout


def inspect_container():
    """Parse inspect JSON and validate the hang test state fields."""
    try:
        template = ('[{"State":{"Pid":{{.State.Pid}},"Running":{{.State.Running}},'
                    '"StartedAt":{{json .State.StartedAt}},'
                    '"StoppedByUser":{{.State.StoppedByUser}},'
                    '"Health":{"Status":{{json .State.Health.Status}}}},'
                    '"RestartCount":{{.RestartCount}}}]')
        rows = json.loads(command(product_command(["podman", "inspect", "--format", template, CONTAINER])))
        if not isinstance(rows, list) or len(rows) != 1:
            raise ValueError("Expected one container")
        state = rows[0]["State"]
        result = {"Pid": state["Pid"], "Running": state["Running"],
                  "StartedAt": state["StartedAt"], "RestartCount": rows[0]["RestartCount"],
                  "StoppedByUser": state["StoppedByUser"],
                  "Health": state["Health"]["Status"]}
        if (type(result["Pid"]) is not int or result["Pid"] < 0
                or type(result["Running"]) is not bool
                or (result["Running"] and result["Pid"] <= 1)
                or type(result["RestartCount"]) is not int or result["RestartCount"] < 0
                or type(result["StoppedByUser"]) is not bool
                or result["Health"] not in ("healthy", "starting", "unhealthy")
                or not isinstance(result["StartedAt"], str) or not result["StartedAt"].strip()):
            raise ValueError("Invalid state fields")
    except (ValueError, KeyError, TypeError):
        raise RuntimeError("Invalid or empty container state from inspect") from None
    return result


def main():
    """Freeze all host processes once and require unhealthy followed by one healthy restart."""
    before = inspect_container()
    if not before["Running"] or before["StoppedByUser"] or before["Health"] != "healthy":
        raise RuntimeError("The container must be healthy before the hang test")
    print("BEFORE " + json.dumps(before, sort_keys=True), flush=True)
    top = command(product_command(["podman", "top", CONTAINER, "hpid"]))
    lines = top.splitlines()
    if not lines or lines[0].strip().upper() != "HPID":
        raise RuntimeError("Invalid PID list from podman top")
    pids = [line.strip() for line in lines[1:]]
    if (not pids or any(not pid.isdigit() or int(pid) <= 1 for pid in pids)
            or len(set(pids)) != len(pids) or str(before["Pid"]) not in pids):
        raise RuntimeError("Invalid host PIDs from podman top")
    for pid in pids:
        command(["sudo", "-n", "kill", "-STOP", pid])
    deadline, unhealthy = time.monotonic() + 300, False
    while time.monotonic() < deadline:
        after = inspect_container()
        print("AFTER " + json.dumps(after, sort_keys=True), flush=True)
        unhealthy = unhealthy or after["Health"] == "unhealthy"
        stopping_original = (
            after["Health"] == "unhealthy" and not after["Running"]
            and after["RestartCount"] == before["RestartCount"]
            and after["StartedAt"] == before["StartedAt"]
            and after["Pid"] in (0, before["Pid"])
        )
        # A health-triggered Stop sets this flag before cleanup restarts the container.
        if after["StoppedByUser"] and not stopping_original:
            raise RuntimeError("StoppedByUser outside the original unhealthy stop phase")
        if after["RestartCount"] > before["RestartCount"] + 1:
            raise RuntimeError("The container restarted more than once")
        if (unhealthy and after["Running"] and not after["StoppedByUser"]
                and after["Health"] == "healthy"
                and after["RestartCount"] == before["RestartCount"] + 1
                and after["Pid"] != before["Pid"] and after["StartedAt"] != before["StartedAt"]):
            print("PASS: unhealthy followed by one automatic restart to healthy")
            return
        time.sleep(min(2, max(0, deadline - time.monotonic())))
    raise RuntimeError("No verified healthy restart after the hang within 300s")


if __name__ == "__main__":
    try:
        main()
    except (OSError, RuntimeError, subprocess.TimeoutExpired) as error:
        raise SystemExit("FAIL: " + str(error))
HANG
    healthy
    wait_backend
    ;;
siblings-before|siblings-after|help-siblings-before|help-siblings-after|platform-siblings-before|platform-siblings-after|identity-siblings-before|identity-siblings-after)
    observation="$base/siblings.json"
    if [[ $action == platform-siblings-* ]]; then observation="$base/platform-siblings.json"; fi
    mode=app1
    if [[ $action == platform-siblings-* ]]; then mode=platform; fi
    if [[ $action == identity-siblings-* ]]; then observation="$base/identity-siblings.json"; mode=identity; fi
    if [[ $action == help-* ]]; then observation="$base/help-siblings.json"; mode=help; fi
    sudo -n "${as_root_env[@]}" DELIVERIES="$base" python3 - "$action" "$observation" "$mode" <<'SIBLINGS'
import hashlib
import json
import os
import pathlib
import re
import subprocess
import sys

PRODUCT = os.environ["PRODUCT_NAME"]
HOME = pathlib.Path(os.environ["PRODUCT_STATE"])


def command(arguments):
    """Read separate command streams without printing private inspect or trust content."""
    result = subprocess.run(arguments, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                            universal_newlines=True, check=False, timeout=15)
    print(result.stderr, end="", file=sys.stderr)
    if result.returncode:
        raise SystemExit("FAIL: sibling observation command failed")
    return result.stdout


def observe():
    """Project sibling process identity, version markers and their exact trust records."""
    prefix = ["sudo", "-n", "-H", "-u", os.environ["SERVICE_USER"], "env",
              "PRODUCT_ROOT=" + os.environ["PRODUCT_ROOT"], "bash", "-c",
              'cd "$HOME" || exit; export XDG_RUNTIME_DIR="/run/user/$(id -u)"; '
              'export XDG_CONFIG_HOME="$PRODUCT_ROOT/config" XDG_DATA_HOME="$PRODUCT_ROOT/storage"; exec "$@"', "bash"]
    mode = sys.argv[3] if len(sys.argv) > 3 else "app1"
    components = {"app1": ["platform", "identity", "app2", "help"],
                  "help": ["platform", "identity", "app1", "app2"],
                  "platform": ["identity", "app1", "app2", "help"],
                  "identity": ["platform", "app1", "app2", "help"]}[mode]
    components = [name for name in components if pathlib.Path(HOME, "installed", name).is_file()]
    names = []
    for component in components:
        if component == "platform":
            names.append("platform-proxy-nginx")
        elif component == "identity":
            names.extend(["identity-postgres-db", "identity-server-app"])
        elif component == "help":
            names.append("help-web-web")
        else:
            names.extend([component + "-postgres-db", component + "-todo-backend", component + "-todo-frontend"])
    rows = json.loads(command(prefix + ["podman", "inspect", "--format", "json"] + names))
    if not isinstance(rows, list) or len(rows) != len(names):
        raise SystemExit("FAIL: incomplete sibling inspect list")
    observed = {}
    for row in rows:
        name, state = row["Name"], row["State"]
        if (name not in names or name in observed or state["Status"] != "running"
                or state["Health"]["Status"] != "healthy"
                or type(row["RestartCount"]) is not int
                or type(state["Pid"]) is not int or state["Pid"] <= 1
                or not isinstance(state["StartedAt"], str) or not state["StartedAt"]):
            raise SystemExit("FAIL: invalid sibling state")
        observed[name] = {"Pid": state["Pid"], "StartedAt": state["StartedAt"], "RestartCount": row["RestartCount"]}
    trust = command(["fapolicyd-cli", "--dump-db"])
    records = sorted(line for line in trust.splitlines()
                     if any("/releases/" + PRODUCT + "-" + component + "-" in line for component in components))
    # The expected trust is the delivered RPM's own inventory (the
    # scenario's input, not the installed tree): each deployment/ file of the
    # installed version with its size and digest, trusted through rpmdb.
    expected = set()
    for component in components:
        version, build = pathlib.Path(HOME, "installed", component).read_text().split()
        name = PRODUCT + "-" + component + "-" + version + "-" + build
        rpms = sorted(pathlib.Path(os.environ["DELIVERIES"], "rpm-" + component + "-" + version + "-" + build).glob(name + "-*.noarch.rpm"))
        if len(rpms) != 1:
            raise SystemExit("FAIL: no delivered RPM for sibling " + name)
        name = rpms[0].name.rsplit("-", 2)[0]  # with its content ID
        package = str(pathlib.Path(os.environ["PRODUCT_ROOT"]) / "releases" / name / "deployment") + "/"
        for line in command(["rpm", "-qp", "--dump", str(rpms[0])]).splitlines():
            # 11 fields; only the path (the first) may contain spaces.
            fields = line.rsplit(" ", 10)
            if fields[0].startswith(package) and fields[4].startswith("0100"):
                expected.add(("rpmdb", fields[0], fields[1], fields[3].lower()))
        if not any(path.startswith(package) for _, path, _, _ in expected):
            raise SystemExit("FAIL: missing sibling deployment package")
    trusted = set()
    for record in records:
        match = re.fullmatch(r"(\S+) (/.+) ([0-9]+) ([0-9a-fA-F]{64})", record)
        if not match:
            raise SystemExit("FAIL: invalid sibling trust entry")
        trusted.add((match.group(1), match.group(2), match.group(3), match.group(4).lower()))
    # Other side-by-side versions may be trusted too; these files must be.
    if not expected <= trusted:
        raise SystemExit("FAIL: a sibling's installed release package is not trusted")
    versions = {name: (HOME / "installed" / name).read_text()
                for name in components}
    result = {"containers": observed, "trust": records, "versions": versions}
    if components:
        root = pathlib.Path(os.environ["PRODUCT_ROOT"])
        files = []
        for component in components:
            files.append(root / "state" / component / "config.yaml")
            for directory in ("credentials", "files"):
                files.extend(path for path in (root / "state" / component / directory).rglob("*") if path.is_file())
            for suffix in (".yaml", ".kube"):
                files.append(root / "config/containers/systemd" / (PRODUCT + "-" + component + suffix))
        result["state"] = {str(path.relative_to(root)): hashlib.sha256(path.read_bytes()).hexdigest() for path in files}
        network = json.loads(command(prefix + ["podman", "network", "inspect", PRODUCT]))
        if not isinstance(network, list) or len(network) != 1 or not network[0].get("id"):
            raise SystemExit("FAIL: invalid shared network observation")
        result["network"] = network[0]["id"]
    return result


def main():
    """Compare untouched app2/help process identities, version markers and trust entries."""
    path = pathlib.Path(sys.argv[2])
    current = observe()
    if sys.argv[1].endswith("siblings-before"):
        fd = os.open(str(path), os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, "w") as stream:
            json.dump(current, stream)
    elif json.loads(path.read_text()) != current:
        raise SystemExit("FAIL: sibling/platform process identity, version, state, network or trust changed")
    print("SIBLINGS " + json.dumps(current["containers"], sort_keys=True))
    print("PASS: sibling versions and trust " + ("recorded" if sys.argv[1].endswith("siblings-before") else "unchanged"))


try:
    main()
except (OSError, ValueError, TypeError, KeyError, subprocess.TimeoutExpired):
    raise SystemExit("FAIL: invalid or incomplete sibling observation")
SIBLINGS
    ;;
app1-older-release)
    # app1 was uninstalled with its data kept. Its older release is refused
    # while that data is there and runs, with a new database, once the newer one
    # was uninstalled with --delete-data and its packages were removed.
    record="$state/uninstalled/app1"
    older_delivery="$base/rpm-app1-$old_version-$old_build"
    [[ $version != "$old_version" && $(sudo -n cat "$record") == "$installed_marker" ]] \
        || { echo "FAIL: app1 $version build $build is not the uninstalled release"; exit 1; }
    sudo -n "$product_name-admin" --remove app1
    sudo -n "$product_name-admin" "$older_delivery" </dev/null
    before=$(environment_fingerprint)
    volumes=$(as_product podman volume ls --format '{{.Name}}' | sort)
    expect_refusal as_product "$product_name" "${environment_option[@]}" app1
    grep -Fq "app1 $old_version build $old_build is older than $version build $build, which was uninstalled here, and its data is still here" <<< "$refusal_output"
    [[ $(environment_fingerprint) == "$before" && $(as_product podman volume ls --format '{{.Name}}' | sort) == "$volumes" ]] \
        || { echo 'FAIL: the refused older release changed something'; exit 1; }

    # The same delivery returns with its data; then the data is deleted.
    sudo -n "$product_name-admin" "$base/rpm-app1-$version-$build" </dev/null
    runtime_completed "${environment_option[@]}" app1
    healthy
    app1_newer_table create
    app1_newer_table present
    runtime_completed --uninstall app1 --delete-data
    sudo -n test ! -e "$state/app1"
    volumes=$(as_product podman volume ls --format '{{.Name}}')
    if grep '^app1-' <<< "$volumes"; then echo 'FAIL: a volume of app1 is left'; exit 1; fi
    sudo -n "$product_name-admin" --remove app1
    sudo -n "$product_name-admin" "$older_delivery" </dev/null

    # The delivered client certificate was deleted with the data, so the
    # installation stops after init-config until it is delivered again.
    expect_refusal as_product "$product_name" "${environment_option[@]}" app1
    grep -Fq "Missing public client certificate $state/app1/credentials/todo/todo-client.crt" <<< "$refusal_output"
    sudo -n test -f "$state/app1/config.yaml"
    [[ $(sudo -n cat "$record") == "$old_version"$'\n'"$old_build" ]] \
        || { echo 'FAIL: the uninstall record does not name the accepted release'; exit 1; }
    demo_credentials app1
    runtime_completed "${environment_option[@]}" app1
    [[ $(sudo -n cat "$state/installed/app1") == "$old_version"$'\n'"$old_build" ]] \
        || { echo "FAIL: app1 $old_version build $old_build is not installed"; exit 1; }
    sudo -n test ! -e "$record"
    healthy
    app1_newer_table absent
    seed_content prod release-v1
    echo "PASS: app1 $old_version was refused with kept data and runs with a new database after the reset"
    ;;
uninstall)
    sudo -n -H -u "$service_user" bash -c 'cd "$1" && exec bash ./deploy.sh uninstall' bash "$product"
    sudo -n test ! -e "$state/installed/app1"
    sudo -n test ! -e "$state/routes/app1.conf"
    sudo -n test ! -e "$state/clients/app1"
    sudo -n test -f "$state/app1/config.yaml"
    as_product podman volume exists app1-data
    as_product podman network exists "$product_name"
    healthy
    http=$(as_product curl --noproxy '*' --cacert "$state/PKI/private/ca.crt" \
        --resolve "$prod_host:$port:$prod_ip" --silent --show-error --max-time 5 \
        --output /dev/null --write-out '%{http_code}' "https://$prod_host:$port/app1/")
    test "$http" = 404
    echo 'PASS: app1 removed, route inactive, data/network retained; app2/help healthy'
    ;;
reboot)
    cat /proc/sys/kernel/random/boot_id
    # The counters and the volatile journal end with this boot.
    fapolicyd_evidence
    sudo -n systemd-run --on-active=3 /usr/bin/systemctl reboot
    ;;
boot) cat /proc/sys/kernel/random/boot_id;;
fapolicyd-evidence) fapolicyd_evidence;;
wait-boot-service) wait_boot_service;;
audit|audit-check|launch-audit-check)
    diagnostic_status=0
    health_launch_diagnostics || diagnostic_status=$?
    audit_status=0
    sudo -n systemctl is-active auditd || audit_status=$?
    mode=check
    if [[ $action == audit ]]; then mode=collect; fi
    audit_with_evidence "$mode" || audit_status=$?
    test "$audit_status" = 0
    test "$diagnostic_status" = 0
    ;;
rpms)
    # A delivery of two components and the tools RPM. The
    # bundle step built build 1 of both from this checkout: the same content
    # again, so ./build-bundle.sh gives their RPMs the same names.
    cd "$src"
    help=$(component_version components/help) platform=$(component_version components/platform)
    platform_rpm=$(release_rpm_file dist "$product_name-platform-$platform-1")
    help_rpm=$(release_rpm_file dist "$product_name-help-$help-1")
    before=$(ls dist/rpm)
    ./build-bundle.sh platform help --build 1
    [[ $(ls dist/rpm) == "$before" ]] \
        || { echo "FAIL: the same content got another name" >&2; exit 1; }
    # The delivery: exactly these two release RPMs and the tools.
    test "$(cd dist/delivery && ls | sort | tr '\n' ' ')" = "${help_rpm##*/} ${platform_rpm##*/} $product_name-tools.rpm "
    ls -l dist/delivery
    ;;
admin-baseline) lab_host_baseline;;
admin-medium)
    # Demo-only supplier credentials on DEV, already in the delivery layout
    # <component>/credentials/...; never generated on the production host.
    [[ $role == DEV ]]
    bash "$src/dev/generate-certificates.sh" --root "$base/medium" platform "$prod_host"
    (cd "$base/medium" && find . -type f | sort)
    ;;
admin-erase-guard)
    name=$(rpm -qa "$product_name-help-*" --queryformat '%{NAME}\n')
    [[ -n $name ]]
    expect_refusal sudo -n dnf --disablerepo='*' -y remove "$name"
    grep -Fq "removing $name is refused" <<< "$refusal_output"
    expect_refusal sudo -n rpm -e "$name"
    grep -Fq "removing $name is refused" <<< "$refusal_output"
    expect_refusal sudo -n rpm -e "$product_name-tools"
    grep -Fq "removing $product_name-tools is refused" <<< "$refusal_output"
    rpm -q "$name" "$product_name-tools"
    rpm -V "$name"
    echo "PASS: plain dnf remove and rpm -e refused; packages intact"
    ;;
release-rpm)
    # The RPM of one built release from dist/rpm/, where its
    # build put it, and the tools RPM of the same tree, as a supplier would
    # deliver them: dist/release-<bundle>-<version>-<build>/ holds exactly
    # those two (dist/rpm also holds the RPMs of other builds). Deliveries that
    # mix builds are assembled from dist/rpm/.
    release="$product_name-$bundle-$requested_version-$build"
    tree=$src
    if compgen -G "$renamed/dist/rpm/$release-*.noarch.rpm" > /dev/null; then tree=$renamed; fi
    cd "$tree"
    # No earlier delivery of this release survives a failed step.
    delivery="dist/release-$bundle-$requested_version-$build"
    rm -rf "$delivery"
    tools="dist/rpm/$product_name-tools-$(cat tools/VERSION)-1.noarch.rpm"
    rpm=$(release_rpm_file dist "$release")
    [[ -f $tools ]] || { echo "FAIL: no tools RPM in $tree/dist/rpm" >&2; exit 1; }
    mkdir -p "$delivery"
    cp "$rpm" "$tools" "$delivery/"
    ls "$delivery"
    ;;
upgrade-lab-ca)
    # Lab infrastructure: the supplier's public CA certificate where the checks of
    # this file look for it. The product neither gets it from the medium nor uses it.
    as_product install -d -m 0700 "$state/PKI" "$state/PKI/private"
    as_product sh -c 'umask 077 && cat > "$1"' - "$state/PKI/private/ca.crt" \
        < "$base/medium/PKI/private/ca.crt"
    ;;
upgrade-state)
    # What is installed and running, for the controller to compare in memory. It
    # holds digests of private files, so the controller must not log this output.
    as_product python3 - "$release_root" <<'UPGRADE_STATE'
import hashlib
import json
import os
import pathlib
import subprocess
import sys
import tarfile

import yaml

PRODUCT = os.environ["PRODUCT_NAME"]
ROOT = pathlib.Path(os.environ["PRODUCT_ROOT"])
STATE = pathlib.Path(os.environ["PRODUCT_STATE"])
UNITS = ROOT / "config/containers/systemd"


def command(arguments, statuses=(0,)):
    """The output of a host command; its text is never printed."""
    result = subprocess.run(arguments, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                            universal_newlines=True, check=False, timeout=60)
    if result.returncode not in statuses:
        raise RuntimeError(" ".join(arguments[:2]) + " exited with " + str(result.returncode))
    return result.stdout


def image_ids(images):
    """{image name: image ID} of a release. The first delivery of an upgrade run can be
    from a revision that shipped one Docker archive instead of an OCI layout."""
    if (images / "images.tar").exists():
        with tarfile.open(str(images / "images.tar")) as archive:
            manifest = json.load(archive.extractfile("manifest.json"))
        return {tag: image["Config"].split("/")[-1].replace(".json", "")
                for image in manifest for tag in image.get("RepoTags") or []}
    found = {}
    for entry in json.loads((images / "index.json").read_text())["manifests"]:
        manifest = json.loads((images / "blobs" / entry["digest"].replace(":", "/")).read_text())
        name = entry["annotations"]["org.opencontainers.image.ref.name"]
        found[name] = manifest["config"]["digest"].split(":")[1]
    return found


def release_tree(component, version, build):
    """The directory of an installed release; its name ends with its content ID."""
    name = "-".join((PRODUCT, component, version, str(build)))
    (tree,) = pathlib.Path(sys.argv[1]).glob(name + "-*")
    return tree


def delivered(component, version, build):
    """What the component's installed release says must exist: its pods, and
    {container name: image ID}, read from its own manifests and images."""
    release = release_tree(component, version, build)
    ids = image_ids(release / "images")
    pods, containers = [], {}
    for path in sorted((release / "components" / component / "manifests").glob("*.yaml")):
        for document in yaml.safe_load_all(path.read_text()):
            if not isinstance(document, dict) or document.get("kind") != "Pod":
                continue
            name, spec = document["metadata"]["name"], document["spec"]
            pods.append(name)
            # Podman keeps init containers of the type always, and removes others.
            notes = document["metadata"].get("annotations") or {}
            kept = notes.get("io.podman.annotations.init.container.type") == "always"
            for container in spec["containers"] + (spec.get("initContainers", []) if kept else []):
                if container["image"] not in ids:
                    raise RuntimeError(component + "'s release lacks the image of " + container["name"])
                containers[name + "-" + container["name"]] = ids[container["image"]]
    return {"pods": pods, "containers": containers}


def service_container(component):
    """The name podman kube play gives the service container of the installed YAML."""
    content = (UNITS / (PRODUCT + "-" + component + ".yaml")).read_bytes()
    return hashlib.sha256(content).hexdigest()[:12] + "-service"


def main():
    """Print the state as one JSON object."""
    # The installed platform's own release answers; status exits 1 when something
    # is incomplete, and then its answer says what.
    version, build = (STATE / "installed/platform").read_text().split()
    release = release_tree("platform", version, build)
    status = json.loads(command(["bash", str(release / "deploy.sh"), "status", "--json"], (0, 1)))
    pods = dict(line.split() for line in command(
        ["podman", "pod", "ps", "--no-trunc", "--format", "{{.Id}} {{.Name}}"]).splitlines())
    expected, units = {}, {}
    for row in status["components"]:
        units[row["name"]] = command(
            ["systemctl", "--user", "show", "-p", "InvocationID", "--value", row["unit"]]).strip()
        if row["complete"]:
            expected[row["name"]] = delivered(row["name"], row["version"], row["build"])
    # The component of each pod, and of each service container, which has no pod.
    owners = {pod: name for name in expected for pod in expected[name]["pods"]}
    services = {service_container(name): name for name in expected}
    containers = []
    for row in json.loads(command(["podman", "inspect", "--format", "json"]
                                  + command(["podman", "ps", "-aq"]).split())):
        pod = pods[row["Pod"]] if row["Pod"] else ""
        containers.append({
            "id": row["Id"], "name": row["Name"], "pod": pod,
            "kind": "service" if row["IsService"] else "infra" if row["IsInfra"] else "app",
            "component": (services.get(row["Name"], "") if row["IsService"] else owners.get(pod, "")),
            "started": row["State"]["StartedAt"], "image": row["Image"].replace("sha256:", "")})
    # Not the names of interrupted writes, which start with a dot.
    files = {str(path.relative_to(ROOT)): hashlib.sha256(path.read_bytes()).hexdigest()
             for folder in (STATE, UNITS) for path in folder.rglob("*")
             if path.is_file() and not path.name.startswith(".")}
    print(json.dumps({"status": status, "containers": containers, "files": files,
                      "units": units, "expected": expected}))


try:
    main()
except RuntimeError as error:
    # Only fixed texts, names and exit codes; see the raises above.
    raise SystemExit("FAIL: the installed state could not be read: " + str(error))
except Exception as error:
    # Only the type: a parser's message can quote the file it read.
    raise SystemExit("FAIL: the installed state could not be read (" + type(error).__name__ + ")")
UPGRADE_STATE
    ;;
own-filesystem)
    # Lab infrastructure, before the first installation: the product's directory is a
    # file system of its own, as an organisation can make it. disk-full fills it
    # without taking the space of the host's audit log: all of its image is reserved
    # here, and the file system around it keeps 2 GiB.
    sudo -n test ! -e "$install_root" || { echo "FAIL: $install_root exists"; exit 1; }
    image=/var/lib/podman-offline-lab.img size=10
    # In bytes: df rounds larger units up.
    free=$(df --output=avail -B1 /var/lib | tail -n 1)
    ((free >= (size + 2) << 30)) || { echo "FAIL: /var/lib has $free bytes free; this needs $((size + 2)) GiB"; exit 1; }
    sudo -n fallocate -l "${size}G" "$image"
    # -K: a discard would give the reserved space back.
    sudo -n mkfs.xfs -q -K "$image"
    reserved=$(sudo -n stat -c '%b' "$image")
    ((reserved * 512 >= size << 30)) || { echo "FAIL: $image is not reserved in full"; exit 1; }
    # Some MiB below 2 GiB: the file system's own records of the image.
    free=$(df --output=avail -B1 /var/lib | tail -n 1)
    ((free >= 2000 << 20)) || { echo "FAIL: /var/lib has only $free bytes left beside $image"; exit 1; }
    sudo -n mkdir -m 0755 "$install_root"
    # Mounted by systemd, as at boot: one that cannot be mounted stops here, and not the
    # reboots after the installation.
    echo "$image $install_root xfs loop 0 0" | sudo -n tee -a /etc/fstab >/dev/null
    sudo -n systemctl daemon-reload
    sudo -n systemctl start "$(systemd-escape --path --suffix=mount "$install_root")"
    mountpoint "$install_root" || { echo "FAIL: $install_root is not mounted"; exit 1; }
    sudo -n restorecon "$install_root"
    [[ $(stat -c '%U %a' "$install_root") == "root 755" ]] || { echo "FAIL: $install_root is not root 755"; exit 1; }
    df -h "$install_root" /var/lib
    ;;
disk-full|disk-nearly-full)
    # Fill the product's own file system: completely, or but for 32 MiB, which holds
    # settings and secrets but no image. disk-free gives the space back.
    mountpoint -q "$install_root" || { echo "FAIL: $install_root is not a file system of its own"; exit 1; }
    free=$(df --output=avail -B1M "$install_root" | tail -n 1)
    sudo -n fallocate -l "$((free - 32))M" "$install_root/lab-fill"
    least=24576 most=33792
    if [[ $action == disk-full ]]; then
        # The last blocks, whatever their size.
        least=0 most=1024
        if message=$(sudo -n env LC_ALL=C dd if=/dev/zero of="$install_root/lab-fill-rest" bs=4k conv=fsync status=none 2>&1) \
            || [[ $message != *"No space left on device"* ]]; then
            echo "FAIL: the disk was not filled: $message"
            exit 1
        fi
        if message=$(as_product env LC_ALL=C sh -c 'printf x > "$PRODUCT_ROOT/config/.lab-probe"' 2>&1) \
            || [[ $message != *"No space left on device"* ]]; then
            echo "FAIL: the account's write did not stop on a full disk: $message"
            exit 1
        fi
        as_product rm -f "$install_root/config/.lab-probe"
    fi
    free=$(df --output=avail -B1K "$install_root" | tail -n 1)
    ((free >= least && free <= most)) || { echo "FAIL: $free KiB free, not $least to $most"; exit 1; }
    df -B1K "$install_root"
    ;;
disk-low)
    # Room for the delivery's packages, but not for their images in Podman's storage
    # too: half their size is left over. disk-free gives the space back.
    mountpoint -q "$install_root" || { echo "FAIL: $install_root is not a file system of its own"; exit 1; }
    needed=0
    for file in /mnt/"$product_name"-*.rpm; do
        [[ $file != "/mnt/$product_name-tools.rpm" ]] || continue
        size=$(rpm -qp --queryformat '%{LONGSIZE}' "$file")
        needed=$((needed + size))
    done
    ((needed > 0)) || { echo "FAIL: the delivery holds no release"; exit 1; }
    left=$(((needed + needed / 2) >> 20))
    free=$(df --output=avail -B1M "$install_root" | tail -n 1)
    ((free > left)) || { echo "FAIL: only $free MiB free, and $left are to be left"; exit 1; }
    sudo -n fallocate -l "$((free - left))M" "$install_root/lab-fill"
    df -B1M "$install_root"
    ;;
disk-free)
    sudo -n rm -f "$install_root/lab-fill" "$install_root/lab-fill-rest"
    free=$(df --output=avail -B1 "$install_root" | tail -n 1)
    ((free >= 1 << 30)) || { echo "FAIL: only $free bytes free again"; exit 1; }
    df -h "$install_root"
    ;;
recovery-state)
    # The account's files, containers and volumes, also before anything is installed,
    # for the controller to compare in memory. It holds digests of private files, so
    # the controller must not log this output.
    as_product python3 - <<'RECOVERY_STATE'
import hashlib
import json
import os
import pathlib
import subprocess

ROOT = pathlib.Path(os.environ["PRODUCT_ROOT"])


def podman(*arguments):
    """The lines of a podman query; its text is never printed."""
    result = subprocess.run(["podman"] + list(arguments), stdout=subprocess.PIPE,
                            stderr=subprocess.DEVNULL, universal_newlines=True,
                            check=False, timeout=60)
    if result.returncode:
        raise SystemExit("FAIL: podman " + arguments[0] + " exited with " + str(result.returncode))
    return result.stdout.splitlines()


files = {}
for folder in ("state", "incoming", "config/containers/systemd"):
    for path in (ROOT / folder).rglob("*"):
        if path.is_file():
            data = path.read_bytes()
            files[str(path.relative_to(ROOT))] = [hashlib.sha256(data).hexdigest(), len(data)]
containers = {}
for line in podman("ps", "--all", "--no-trunc", "--format", "{{.Names}} {{.ID}} {{.State}} {{.StartedAt}}"):
    name, rest = line.split(" ", 1)
    containers[name] = rest
directories = [path.name for path in (ROOT / "state").glob("*") if path.is_dir()]
# An image can declare a volume its container does not mount. Podman then makes one
# without a name, for that container alone, and removes it with the container.
volumes = []
for line in podman("volume", "ls", "--format", "{{.Anonymous}} {{.Name}}"):
    anonymous, name = line.split()
    if anonymous == "true":
        users = podman("ps", "--all", "--filter", "volume=" + name, "--format", "{{.Names}}")
        name = " ".join(sorted(users)) + " (anonymous)" if users else name
    volumes.append(name)
# What is unfinished, and which delivery each marker names: nothing private.
pending, record = None, ROOT / "state/pending-operation.json"
if record.exists():
    try:
        content = json.loads(record.read_text())
        pending = {name: str(content.get(name)) for name in ("operation", "component", "product", "version", "build")}
    except (ValueError, AttributeError):
        raise SystemExit("FAIL: the pending record is not valid") from None
installed = {path.name: path.read_text().split() for path in (ROOT / "state/installed").glob("[!.]*")}
print(json.dumps({"files": files, "directories": directories, "containers": containers,
                  "volumes": sorted(volumes), "pending": pending, "installed": installed}))
RECOVERY_STATE
    ;;
app1-failed-start)
    # systemd's and Podman's view of app1 while its init container fails. systemd starts
    # it again and again, so one look can fall between two attempts.
    as_product python3 - "$product_name-app1.service" <<'FAILED_START'
import collections
import json
import subprocess
import sys
import time

PROPERTIES = ("LoadState", "ActiveState", "SubState", "Result", "NRestarts")


def command(*arguments):
    """The output of a query; its error text is never printed."""
    return subprocess.run(arguments, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                          universal_newlines=True, check=True, timeout=30).stdout


def pods():
    """{pod ID: name} of app1, as the product looks for them."""
    rows = (line.split() for line in command(
        "podman", "pod", "ps", "--no-trunc", "--format", "{{.Id}} {{.Name}}").splitlines())
    return {row[0]: row[1] for row in rows if row[1].startswith("app1-")}


def main():
    """Print what 40 looks found as one JSON object."""
    units, seen, exits, unlisted, read = collections.Counter(), set(), set(), set(), 0
    for _ in range(40):
        time.sleep(0.5)
        shown = dict(line.split("=", 1) for line in command(
            "systemctl", "--user", "show", "--property=" + ",".join(PROPERTIES), sys.argv[1]).splitlines())
        restarts = shown.pop("NRestarts")
        units[" ".join(shown[name] for name in PROPERTIES[:-1])] += 1
        try:
            listed = pods()
            rows = json.loads(command("podman", "ps", "--all", "--no-trunc", "--format", "json"))
            listed.update(pods())
        except subprocess.CalledProcessError:
            continue  # Podman can stop on a container that goes while it is listed.
        read += 1
        seen.update(listed.values())
        without = set()
        for row in rows or []:
            name = row["Names"][0]
            if not name.startswith("app1-"):
                continue
            if name == "app1-todo-backend" and row["State"] == "running":
                raise SystemExit("FAIL: app1 runs; its start did not fail")
            if name == "app1-todo-prepare-database" and row["State"] == "exited":
                exits.add(row["ExitCode"])
            if row["Pod"] and row["Pod"] not in listed:
                without.add(row["Pod"])
        # Twice: a pod can be made and removed between the lists of one look.
        if without & unlisted:
            raise SystemExit("FAIL: podman pod ps does not show a pod of app1 that has containers")
        unlisted = without
    if not read:
        raise SystemExit("FAIL: Podman never answered")
    if any(not state.startswith("loaded ") for state in units):
        raise SystemExit("FAIL: systemd has not loaded app1's unit")
    print(json.dumps({"unit_states": dict(units), "restarts": int(restarts), "pods": sorted(seen),
                      "init_exit_codes": sorted(exits), "podman_answers": read}))


main()
FAILED_START
    ;;
app1-backend-crashes)
    # app1's backend starts and ends again: Podman has restarted this container, and its
    # events have the exit codes, where the account can read them.
    as_product python3 - <<'BACKEND_CRASHES'
import json
import subprocess
import time


def command(*arguments):
    """The output of a query; its error text is never printed."""
    return subprocess.run(arguments, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                          universal_newlines=True, check=True, timeout=30).stdout


def main():
    """Print the restarts and exit codes as one JSON object."""
    restarts = 0
    for _ in range(120):
        try:
            row = json.loads(command("podman", "container", "inspect", "app1-todo-backend"))[0]
            restarts = row["RestartCount"]
        except subprocess.CalledProcessError:
            pass  # Not made yet, after a reboot.
        if restarts:
            break
        time.sleep(1)
    else:
        raise SystemExit("FAIL: app1-todo-backend was never restarted")
    try:
        events = [json.loads(line) for line in command(
            "podman", "events", "--stream=false", "--since", "10m", "--filter", "container=" + row["Id"],
            "--filter", "event=died", "--format", "json").splitlines()]
        codes = sorted({event["ContainerExitCode"] for event in events if "ContainerExitCode" in event})
    except (subprocess.CalledProcessError, subprocess.TimeoutExpired):
        codes = []
    if codes not in ([], [4]):
        raise SystemExit("FAIL: app1-todo-backend ended with " + ", ".join(map(str, codes)) + ", not 4")
    print(json.dumps({"restarts": restarts, "exit_codes": codes}))


main()
BACKEND_CRASHES
    ;;
app1-unfinished-boot)
    # After a reboot in an unfinished operation of app1: the product's file system is
    # there and the other components start by themselves. app1's unit is only reported,
    # as the last line.
    mountpoint "$install_root" || { echo "FAIL: $install_root is not mounted"; exit 1; }
    others=$(installed_components | grep -vx app1)
    wait_boot_service "$others"
    user_service show --property=LoadState --property=ActiveState "$product_name-app1.service" | sort | paste -sd ' '
    ;;
certificates-in-use)
    # The HTTPS certificate users get and Identity's only public signing key must be the
    # ones of the files in state/. Prints nothing private.
    served=$(openssl s_client -connect "$prod_ip:$port" -servername "$prod_host" </dev/null 2>/dev/null \
        | openssl x509 -noout -fingerprint -sha256)
    installed=$(as_product cat "$state/platform/credentials/web/web.crt" | openssl x509 -noout -fingerprint -sha256)
    [[ -n $served && $served == "$installed" ]] || { echo "FAIL: another HTTPS certificate is served"; exit 1; }
    echo "PASS: the HTTPS certificate in state/ is served"
    signing=$state/identity/credentials/signing
    # Of an RSA key: "Exponent: 65537 (0x10001)" and "Modulus=<hexadecimal>".
    key=$(as_product openssl pkcs12 -in "$signing/signing-cert.pfx" -passin "file:$signing/pfx-password" -nokeys \
        | openssl x509 -noout -text -modulus | grep -oE "Exponent: [0-9]+|^Modulus=[0-9A-F]+")
    curl --noproxy '*' --cacert <(as_product cat "$state/PKI/private/ca.crt") \
        --resolve "$prod_host:$port:$prod_ip" --fail --silent --show-error --max-time 10 \
        "https://$prod_host:$port/identity/.well-known/openid-configuration/jwks" \
        | python3 -c '
import base64, json, sys
def number(text):
    return int.from_bytes(base64.urlsafe_b64decode(text + "=="), "big")
exponent, modulus = sys.argv[1].split("\n")
expected = int(exponent.split()[1]), int(modulus.split("=")[1], 16)
# A list, so that a key published twice is seen.
if [(number(key["e"]), number(key["n"])) for key in json.load(sys.stdin)["keys"]] != [expected]:
    sys.exit("FAIL: Identity does not sign with exactly the key in state/")
print("PASS: Identity signs with the key in state/")' "$key"
    ;;
app1-leave-pod)
    # A pod of app1 that stopping its unit does not remove. It has no container, so it
    # needs no image.
    as_product podman pod create --infra=false --name app1-lab-left >/dev/null
    as_product podman pod exists app1-lab-left
    ;;
app1-remove-pod)
    as_product podman pod rm app1-lab-left >/dev/null
    ;;
rpm-strict-umask)
    # On this disposable VM, configure SSH sessions and the user manager.
    # Do not relax 077 for accounts with a private primary group. Check the
    # effective masks in fresh sessions instead of relying on PAM file contents.
    line='session optional pam_umask.so umask=0077 nousergroups'
    for stack in /etc/pam.d/postlogin /etc/pam.d/systemd-user; do
        sudo -n test -f "$stack" || { echo "FAIL: missing PAM stack $stack"; exit 1; }
        sudo -n grep -Fqx "$line" "$stack" || printf '%s\n' "$line" | sudo -n tee -a "$stack" >/dev/null
        sudo -n grep -H -Fx "$line" "$stack"
    done
    ;;
rpm-umask-check)
    # The umask each account had during the run (strict umask scenario).
    manager=$(systemctl show --property=MainPID --value "user@$(id -u "$service_user").service")
    [[ $manager =~ ^[1-9][0-9]*$ ]] || { echo "FAIL: no user manager of $service_user"; exit 1; }
    administrator=$(umask)
    elevated=$(sudo -n sh -c umask)
    services=$(sudo -n awk '$1 == "Umask:" { print $2 }' "/proc/$manager/status")
    echo "umask: administrator $administrator, sudo $elevated, $service_user user manager $services"
    [[ $administrator == 0077 ]] || { echo "FAIL: the administrator's umask is $administrator"; exit 1; }
    [[ $elevated == 0077 ]] || { echo "FAIL: the umask under sudo is $elevated"; exit 1; }
    [[ $services == 0077 ]] || { echo "FAIL: the user manager's umask is $services"; exit 1; }
    for unit in "$product_name-platform.service" "$product_name-help.service"; do
        mask=$(user_service show --property=UMask --value "$unit")
        echo "umask: $unit $mask"
        [[ $mask == 0077 ]] || { echo "FAIL: $unit has UMask=$mask"; exit 1; }
    done
    # Reading the journal as root would miss a mode that locks out the
    # runtime account. Require a real service record, without showing its text.
    record=$(as_product journalctl --user --unit "$product_name-platform.service" \
        --lines=1 --quiet --output=json --no-pager 2>/dev/null) \
        || { echo "FAIL: $service_user cannot read its service journal"; exit 1; }
    [[ $record == \{* ]] || { echo "FAIL: $service_user has no readable platform service journal record"; exit 1; }
    echo "PASS: $service_user can read its service journal"
    ;;
rpm-etc-root-only)
    # Fault injection: /etc/<product> as tools without its explicit mode left it under
    # umask 077; the next sudo <product>-admin must repair it.
    sudo -n chmod 700 "/etc/$product_name"
    sudo -n stat -c '%U %a %n' "/etc/$product_name"
    ;;
port-taken|port-taken-loopback)
    # Another program on the HTTPS port: on every IPv4 address, or on one that the
    # product does not use. port-released stops it; so does the reset of the VM.
    address=0.0.0.0
    if [[ $action == port-taken-loopback ]]; then address=127.0.0.1; fi
    sudo -n systemd-run --quiet --collect --unit=podman-offline-lab-port \
        /usr/bin/python3 -I -B -c 'import socket, sys, time
taken = socket.socket()
taken.bind((sys.argv[1], int(sys.argv[2])))
taken.listen(1)
time.sleep(7200)' "$address" "$port"
    for _ in {1..50}; do
        if [[ -n $(ss -Hltn "src $address:$port") ]]; then
            echo "PASS: another program uses $address:$port"
            exit 0
        fi
        sleep 0.1
    done
    echo "FAIL: nothing listens on $address:$port"
    exit 1
    ;;
port-released)
    sudo -n systemctl stop podman-offline-lab-port
    [[ -z $(ss -Hltn "sport = :$port") ]] || { echo "FAIL: port $port is still in use"; exit 1; }
    echo "PASS: nothing uses port $port"
    ;;
rpm-nothing-changed)
    # After the preflight stop: only the tools are installed.
    installed=$(rpm -qa "$product_name-*" --queryformat '%{NAME}\n')
    [[ $installed == "$product_name-tools" ]] || { echo "FAIL: a package was installed"; exit 1; }
    sudo -n test ! -e "$install_root" || { echo "FAIL: $install_root was created"; exit 1; }
    test ! -e "/etc/$product_name/host.conf" || { echo "FAIL: host.conf was written"; exit 1; }
    echo "PASS: preflight stopped before any change"
    ;;
rpm-host-check)
    # The host state the manual's step 3 promises; the command ran from the manual.
    for component in platform help; do
        name=$(release_package "$component") \
            || { echo "FAIL: no single $component release package of build $build"; exit 1; }
        rpm -V "$name" || { echo "FAIL: $name is damaged"; exit 1; }
        [[ $(stat -c '%U %a' "$release_root/$name") == "root 755" ]] \
            || { echo "FAIL: $release_root/$name is not root 755"; exit 1; }
    done
    [[ $(stat -c '%U %a' "/etc/$product_name") == "root 755" ]] \
        || { echo "FAIL: /etc/$product_name is not root 755"; exit 1; }
    grep -Fxq "HTTPS_PORT=$port" "/etc/$product_name/host.conf" \
        || { echo "FAIL: host.conf does not hold port $port"; exit 1; }
    [[ $(stat -c '%U %a' "/etc/$product_name/host.conf") == "root 644" ]] \
        || { echo "FAIL: host.conf is not root 644"; exit 1; }
    for name in state incoming config storage; do
        [[ $(sudo -n stat -c '%U %a' "$install_root/$name") == "$service_user 700" ]] \
            || { echo "FAIL: $install_root/$name is not $service_user 700"; exit 1; }
    done
    [[ $(loginctl show-user "$service_user" -p Linger --value) == yes ]] \
        || { echo "FAIL: linger is off"; exit 1; }
    sudo -n firewall-cmd --query-port="$port/tcp" || { echo "FAIL: port $port is closed"; exit 1; }
    test -d /var/log/journal || { echo "FAIL: no persistent journal"; exit 1; }
    echo "PASS: releases installed with dnf, host prepared for $service_user"
    ;;
rpm-other-medium)
    # Lab infrastructure: a second medium whose web.key differs.
    other="$base/other-medium/platform/credentials/web"
    mkdir -p "$other"
    # A sentinel, never a real key: the refusal must not print it.
    (umask 077; printf 'other-medium-sentinel-5e1f\n' > "$other/web.key")
    ;;
rpm-credentials-check)
    # The delivered key and certificate in incoming/, byte for byte.
    folder=platform/credentials/web
    target="$install_root/incoming/$folder"
    [[ $(sudo -n stat -c '%U %a' "$target") == "$service_user 700" ]] \
        || { echo "FAIL: $target is not $service_user 700"; exit 1; }
    for name in web.key web.crt; do
        [[ $(sudo -n stat -c '%U %a' "$target/$name") == "$service_user 600" ]] \
            || { echo "FAIL: $target/$name is not $service_user 600"; exit 1; }
        sudo -n cmp -s "$target/$name" "$base/medium/$folder/$name" \
            || { echo "FAIL: $target/$name differs from the delivered file"; exit 1; }
    done
    echo "PASS: incoming/$folder holds the delivered web.key and web.crt, $service_user 600"
    ;;
rpm-runtime-check)
    # After the runtime user's first complete run: credentials moved, HTTPS answers.
    remaining=$(sudo -n find "$install_root/incoming" -mindepth 1)
    [[ -z $remaining ]] || { echo "FAIL: delivered credentials left in incoming/"; exit 1; }
    [[ $(sudo -n stat -c '%U %a' "$state/platform/credentials/web/web.key") == "$service_user 600" ]] \
        || { echo "FAIL: the web key in state/ is not $service_user 600"; exit 1; }
    sudo -n cmp -s "$state/platform/credentials/web/web.key" "$base/medium/platform/credentials/web/web.key" \
        || { echo "FAIL: the web key in state/ is not the delivered one"; exit 1; }
    sudo -n grep -Fxq "PUBLIC_ORIGIN: https://$prod_host:$port" "$state/platform/config.yaml" \
        || { echo "FAIL: the typed public address is not in config.yaml"; exit 1; }
    for path_code in "livez 204" "help/ 200"; do
        set -- $path_code
        http=$(curl --noproxy '*' --cacert "$base/medium/PKI/private/ca.crt" \
            --resolve "$prod_host:$port:$prod_ip" --silent --show-error --max-time 5 \
            --output /dev/null --write-out '%{http_code}' "https://$prod_host:$port/$1")
        [[ $http == "$2" ]] || { echo "FAIL: /$1 answered $http, expected $2"; exit 1; }
    done
    invocations > "$base/invocations-first"
    echo "PASS: platform and help installed; /livez 204, /help/ 200"
    ;;
no-credential-copies)
    # Neither a delivered copy nor an unfinished one is left, hidden names included.
    copies=$(sudo -n find "$install_root/incoming" -mindepth 1 && \
        sudo -n find "$state" -maxdepth 1 -name .credential-copy)
    [[ -z $copies ]] || { echo "FAIL: copies of credentials are left: $copies"; exit 1; }
    echo "PASS: incoming/ is empty and state/ holds no unfinished copy"
    ;;
rpm-no-restart)
    # Capture first: diff reads everything, but keep one pattern for all checks.
    now=$(invocations)
    diff "$base/invocations-first" - <<< "$now" || { echo "FAIL: a service restarted"; exit 1; }
    echo "PASS: no service restarted"
    ;;
rpm-reinstall-check)
    # <product> help restarted help and only help.
    now=$(invocations)
    first_platform=$(grep "^$product_name-platform.service " "$base/invocations-first")
    first_help=$(grep "^$product_name-help.service " "$base/invocations-first")
    grep -Fxq "$first_platform" <<< "$now" || { echo "FAIL: platform restarted"; exit 1; }
    current_help=$(grep "^$product_name-help.service " <<< "$now" || true)
    [[ $(wc -l <<< "$now") == 2 && $(grep -c . <<< "$current_help") == 1 \
        && -n ${current_help#* } && $current_help != "$first_help" ]] \
        || { echo "FAIL: expected platform and one restarted help service"; exit 1; }
    echo "PASS: only help restarted"
    ;;
rpm-interrupted-check)
    # The closed terminal left the upgrade unfinished: help still completed at
    # the old version.
    marker=$(sudo -n cat "$state/installed/help")
    [[ $marker == "$old_version"$'\n'"$old_build" ]] \
        || { echo "FAIL: help is completed at ${marker//$'\n'/ build }, not left at $old_version build $old_build"; exit 1; }
    echo "PASS: the interrupted upgrade left help at $old_version"
    ;;
rpm-before-upgrade)
    # myproduct platform took the credentials sent with scp; record the
    # services as they run before the upgrade.
    remaining=$(sudo -n find "$install_root/incoming" -mindepth 1)
    [[ -z $remaining ]] || { echo "FAIL: credentials sent with scp left in incoming/"; exit 1; }
    invocations > "$base/invocations-before-upgrade"
    echo "PASS: incoming/ empty; services recorded before the upgrade"
    ;;
rpm-upgrade-check)
    # The newer help serves its content; platform kept running.
    first_platform=$(grep "^$product_name-platform.service " "$base/invocations-before-upgrade")
    now=$(invocations)
    grep -Fxq "$first_platform" <<< "$now" || { echo "FAIL: platform restarted"; exit 1; }
    body=$(curl --noproxy '*' --cacert "$base/medium/PKI/private/ca.crt" \
        --resolve "$prod_host:$port:$prod_ip" --fail --silent --show-error --max-time 5 \
        --write-out '\n%{http_code}' "https://$prod_host:$port/help/") \
        || { echo "FAIL: /help/ gave no successful answer over HTTPS"; exit 1; }
    serves_help_release "$body" "$requested_version" \
        || { echo "FAIL: /help/ does not serve help $requested_version"; exit 1; }
    echo "PASS: help $requested_version served; platform not restarted"
    ;;
rpm-retire-check)
    # The older release is gone with its tree; the guard stays closed.
    old="$product_name-help-$old_version-$old_build"
    left=$(rpm -qa "$old-*")
    [[ -z $left ]] || { echo "FAIL: $left is still installed"; exit 1; }
    left=$(sudo -n find "$release_root/" -mindepth 1 -maxdepth 1 -name "$old-*") \
        || { echo "FAIL: $release_root could not be read"; exit 1; }
    [[ -z $left ]] || { echo "FAIL: $left is left"; exit 1; }
    new=$(rpm -qa "$product_name-help-$requested_version-$build-*" --queryformat '%{NAME}\n')
    [[ -n $new ]] || { echo "FAIL: help $requested_version build $build is not installed"; exit 1; }
    sudo -n test ! -e "$erase_authorization" || { echo "FAIL: the erase authorization is left"; exit 1; }
    platform=$(rpm -qa "$product_name-platform-*" --queryformat '%{NAME}\n')
    rpm -V "$new" "$platform" "$product_name-tools" \
        || { echo "FAIL: a remaining package is damaged"; exit 1; }
    expect_refusal sudo -n rpm -e "$new"
    grep -Fq "removing $new is refused" <<< "$refusal_output" \
        || { echo "FAIL: rpm -e $new was not refused by the guard"; exit 1; }
    rpm -q "$new" || { echo "FAIL: $new is gone"; exit 1; }
    echo "PASS: $old removed with its tree, $new and the others intact, a plain erase still refused"
    ;;
rpm-uninstall-before)
    help_data > "$base/help-data"
    grep -Fq "/config.yaml" "$base/help-data" || { echo "FAIL: help has no config.yaml"; exit 1; }
    echo "PASS: help's data recorded before its uninstall"
    ;;
rpm-remove-before)
    # Help is uninstalled, its package not removed yet: what --remove must keep.
    # The uninstall itself restarted what it had to, so record services only now.
    gone="$product_name-help-$requested_version-$build"
    now=$(help_data) || { echo "FAIL: help's data could not be read"; exit 1; }
    diff "$base/help-data" - <<< "$now" || { echo "FAIL: the uninstall changed help's data"; exit 1; }
    now=$(rpm -qa "$product_name-help-*" --queryformat '%{NAME}\n')
    [[ $now =~ ^"$gone"-[0-9a-f]{12}$ ]] || { echo "FAIL: expected only $gone, found: $now"; exit 1; }
    # Every package on the host: dnf must take nothing else, whoever owns it.
    rpm -qa --queryformat '%{NAME} %{EPOCH}:%{VERSION}-%{RELEASE}.%{ARCH}\n' | sort > "$base/remove-packages"
    invocations > "$base/remove-invocations"
    grep -q "^$product_name-platform.service [^ ]" "$base/remove-invocations" \
        || { echo "FAIL: platform has no invocation ID"; exit 1; }
    echo "PASS: help's data kept; packages and services recorded"
    ;;
rpm-remove-check)
    # --remove took help's package and tree, and nothing else.
    gone="$product_name-help-$requested_version-$build"
    # find fails when it cannot look, so a failed look is not taken as absence.
    left=$(sudo -n find "$release_root/" -mindepth 1 -maxdepth 1 -name "$gone-*") \
        || { echo "FAIL: $release_root could not be read"; exit 1; }
    [[ -z $left ]] || { echo "FAIL: $left is left"; exit 1; }
    left=$(sudo -n find "$(dirname "$erase_authorization")" -maxdepth 1 -name "$(basename "$erase_authorization")") \
        || { echo "FAIL: the erase authorization could not be checked"; exit 1; }
    [[ -z $left ]] || { echo "FAIL: $left is left"; exit 1; }
    expected=$(grep -v "^$gone-" "$base/remove-packages")
    now=$(rpm -qa --queryformat '%{NAME} %{EPOCH}:%{VERSION}-%{RELEASE}.%{ARCH}\n' | sort)
    diff - <(echo "$now") <<< "$expected" \
        || { echo "FAIL: other packages than expected are installed"; exit 1; }
    platform=$(rpm -qa "$product_name-platform-*" --queryformat '%{NAME}\n')
    rpm -V "$platform" "$product_name-tools" \
        || { echo "FAIL: a remaining package is damaged"; exit 1; }
    now=$(invocations)
    diff "$base/remove-invocations" - <<< "$now" || { echo "FAIL: a service changed"; exit 1; }
    user_service is-active --quiet "$product_name-platform.service" \
        || { echo "FAIL: platform does not run"; exit 1; }
    now=$(help_data) || { echo "FAIL: help's data could not be read"; exit 1; }
    diff "$base/help-data" - <<< "$now" || { echo "FAIL: help's kept data changed"; exit 1; }
    echo "PASS: $gone removed with its tree; other packages, platform and help's data intact"
    ;;
rpm-other-platform)
    # The released platform version and build with other content: a supplier's
    # mistake that a server with the first one refuses. Built in a checkout of its
    # own, so that src/dist/ still holds one release of that version and build.
    tree="$base/other-platform"
    rm -rf "$tree"
    git clone -q "$src" "$tree"
    cd "$tree"
    git checkout -q --detach "$revision"
    config=components/platform/manifests/20-proxy-config.yaml
    sed -i 's|^\( *\)location = /livez .*|&\n\1location = /other-content { return 204; }|' "$config"
    grep -Fq "location = /other-content" "$config" || { echo "FAIL: $config was not changed"; exit 1; }
    git -c user.name=acceptance -c user.email=acceptance@example.invalid commit -q -am "acceptance other platform content"
    ./build-bundle.sh platform --build 1
    ls -l dist/delivery
    ;;
rpm-override-check)
    # The environment file's variable is in help's container.
    value=$(as_product podman exec help-web-web printenv LAB_SETTING) || value=""
    [[ $value == kept ]] || { echo "FAIL: help runs without its override"; exit 1; }
    echo "PASS: help runs with its override"
    ;;
rpm-volumes)
    # Real volumes in the product's storage; no lab release of help declares one,
    # so all of help's are as an earlier release left them. A container that
    # never runs holds help-old: podman refuses to delete it.
    for name in help-data help-old helpdesk-data platform-data; do
        as_product podman volume create "$name"
        path=$(as_product podman volume inspect --format '{{.Mountpoint}}' "$name")
        as_product sh -c 'echo "$1" > "$2/content"' - "$name" "$path"
    done
    as_product podman create --pull=never --name lab-holder --volume help-old:/held \
        "localhost/demo-help:$requested_version"
    other_data > "$base/other-data"
    [[ $(grep -c '/content$' "$base/other-data") == 2 ]] || { echo "FAIL: the other volumes hold no data"; exit 1; }
    echo "PASS: volumes created; help-old is in use"
    ;;
rpm-volume-released)
    volumes=$(as_product podman volume ls --format '{{.Name}}')
    grep -Fxq help-old <<< "$volumes" || { echo "FAIL: help-old is gone while it was in use"; exit 1; }
    as_product podman rm lab-holder
    echo "PASS: help-old is no longer in use"
    ;;
rpm-data-deleted)
    # help's volumes and state directory are gone, and nothing else.
    volumes=$(as_product podman volume ls --format '{{.Name}}')
    if grep '^help-' <<< "$volumes"; then echo "FAIL: a volume of help is left"; exit 1; fi
    left=$(sudo -n find "$state/" -maxdepth 1 \( -name help -o -name 'pending-*' \)) \
        || { echo "FAIL: $state could not be read"; exit 1; }
    [[ -z $left ]] || { echo "FAIL: $left is left"; exit 1; }
    now=$(other_data) || { echo "FAIL: the other data could not be read"; exit 1; }
    diff "$base/other-data" - <<< "$now" || { echo "FAIL: other data than help's changed"; exit 1; }
    echo "PASS: help's volumes and state are deleted; all other data is unchanged"
    ;;
rpm-uninstall-interrupted)
    # Ctrl+C in <product> --uninstall platform while its service is stopped.
    as_product python3 - "$state/pending-operation.json" "$product_name" --uninstall platform <<'INTERRUPTED_UNINSTALL'
import json
import os
import signal
import subprocess
import sys
import time
from pathlib import Path

pending, command = Path(sys.argv[1]), sys.argv[2:]


def begun():
    try:
        return json.loads(pending.read_text())["operation"] == "uninstall"
    except (OSError, ValueError):
        return False  # Not there yet, or being replaced.


process = subprocess.Popen(command, stdin=subprocess.DEVNULL, start_new_session=True)
deadline = time.monotonic() + 120
while not begun() and process.poll() is None and time.monotonic() < deadline:
    time.sleep(0.02)
if process.poll() is None:
    os.killpg(process.pid, signal.SIGINT)
status = process.wait(timeout=120)
if status != 130 or not begun():
    raise SystemExit(f"FAIL: exit {status}, not an uninstall interrupted after it began")
INTERRUPTED_UNINSTALL
    sudo -n test -e "$install_root/config/containers/systemd/$product_name-platform.kube" \
        || { echo "FAIL: too late: the service's files are gone, so a reboot cannot start it"; exit 1; }
    echo "PASS: the uninstall of platform is unfinished; its service files are still there"
    ;;
rpm-user-manager)
    # After a reboot. Podman is not asked here: the check that follows must be
    # the first to use it.
    timeout 180 systemctl is-system-running --wait || true  # "degraded" also ends the wait
    systemctl is-active "user@$(id -u "$service_user").service"
    echo "PASS: the user manager runs"
    ;;
rpm-boot-journal)
    # What systemd and fapolicyd said about the account's start in this boot,
    # kept before the next reboot. No container output.
    uid=$(id -u "$service_user")
    timeout 180 systemctl is-system-running --wait || true
    sudo -n journalctl -b -o short-precise --no-pager -t systemd -t fapolicyd \
        | grep -E "File Access Policy|Starting to listen|user(-runtime-dir)?@[0-9]+\.service|User Runtime Directory|User Manager" \
        || { echo "FAIL: the journal says nothing about the start"; exit 1; }
    # Type=notify: systemd knows when fapolicyd watches, so After= can wait for it.
    systemctl show -p Type fapolicyd.service
    settings=$(systemctl show -p After,OnFailure "user-runtime-dir@$uid.service"
        systemctl show -p Restart,NRestarts,ActiveState "user@$uid.service")
    printf '%s\n' "$settings"
    for setting in "After=(.* )?fapolicyd\.service( .*)?" "OnFailure=user@$uid\.service" "Restart=on-failure"; do
        grep -Exq "$setting" <<< "$settings" || { echo "FAIL: not in effect: $setting"; exit 1; }
    done
    ;;
rpm-start-faults)
    # Fault injection outside the product: at the next boot the first start of
    # each of the account's two units fails, as when fapolicyd denies it. The
    # marks in /run are gone after a reboot. "+" runs it as root in user@ too.
    uid=$(id -u "$service_user")
    for unit in user-runtime-dir user; do
        directory="/etc/systemd/system/$unit@$uid.service.d"
        sudo -n test -d "$directory" || { echo "FAIL: $directory is missing"; exit 1; }
        sudo -n tee "$directory/zz-lab.conf" >/dev/null <<LAB_FAULT
[Service]
ExecStartPre=+/bin/sh -c 'test -e /run/lab-$unit || { touch /run/lab-$unit; exit 1; }'
LAB_FAULT
    done
    sudo -n systemctl daemon-reload
    echo "PASS: both units fail once at the next boot"
    ;;
rpm-start-recovered)
    # Asked as root only: a login as the account, also through systemctl --user,
    # would itself start the manager.
    uid=$(id -u "$service_user")
    for _ in {1..60}; do
        [[ $(systemctl show -p ActiveState --value "user@$uid.service") != active ]] || break
        sleep 1
    done
    systemctl is-active "user@$uid.service" || { echo "FAIL: the user manager is down"; exit 1; }
    journal=$(sudo -n journalctl -b -o cat --no-pager -t systemd -t systemd-logind)
    for unit in user-runtime-dir user; do
        test -e "/run/lab-$unit" || { echo "FAIL: $unit@$uid.service was not made to fail"; exit 1; }
        grep -Fq "$unit@$uid.service: Failed with result" <<< "$journal" \
            || { echo "FAIL: $unit@$uid.service did not fail"; exit 1; }
    done
    # Each unit was started again by its own setting, not by someone else.
    for cause in "user-runtime-dir@$uid.service: Triggering OnFailure= dependencies" \
        "user@$uid.service: Scheduled restart job, restart counter is at 1."; do
        grep -Fq "$cause" <<< "$journal" || { echo "FAIL: the journal lacks: $cause"; exit 1; }
    done
    if grep -E "New session .* of user $service_user\." <<< "$journal"; then
        echo "FAIL: a login could have started the manager"; exit 1
    fi
    wait_boot_service
    # Not curl's --retry: it leaves a broken answer in front of the next one.
    answered=
    for _ in {1..13}; do
        body=$(curl --noproxy '*' --cacert "$base/medium/PKI/private/ca.crt" \
            --resolve "$prod_host:$port:$prod_ip" --fail --silent --show-error --max-time 5 \
            --write-out '\n%{http_code}' "https://$prod_host:$port/help/") \
            && { answered=1; break; }
        sleep 5
    done
    [[ $answered ]] || { echo "FAIL: /help/ does not answer after the reboot"; exit 1; }
    serves_help_release "$body" "$requested_version" \
        || { echo "FAIL: /help/ does not serve help $requested_version after the reboot"; exit 1; }
    for unit in user-runtime-dir user; do
        sudo -n rm "/etc/systemd/system/$unit@$uid.service.d/zz-lab.conf"
    done
    sudo -n systemctl daemon-reload
    echo "PASS: both units failed once and the product started without a login"
    ;;
rpm-start-limits)
    # A stopped manager stays stopped, and a start that always fails quickly
    # ends at systemd's start limit. A slower failure is repeated without end.
    uid=$(id -u "$service_user")
    manager="user@$uid.service"
    sudo -n systemctl stop "$manager"
    sleep 5
    [[ $(systemctl show -p ActiveState --value "$manager") == inactive ]] \
        || { echo "FAIL: the stopped manager started again"; exit 1; }
    for unit in user-runtime-dir user; do
        directory="/run/systemd/system/$unit@$uid.service.d"
        sudo -n mkdir -p "$directory"
        printf '[Service]\nExecStartPre=+/bin/false\n' | sudo -n tee "$directory/zz-lab.conf" >/dev/null
        sudo -n systemctl daemon-reload
        started=$(date +%s)
        if sudo -n systemctl start "$manager"; then echo "FAIL: the manager started"; exit 1; fi
        journal() { sudo -n journalctl -b -o cat --no-pager -t systemd --since "@$started"; }
        # Longer than the start limit's interval: what ended does not begin again.
        sleep 5
        log=$(journal)
        before=$(grep -Fc "$unit@$uid.service: Failed with result" <<< "$log" || true)
        grep -Fq "$unit@$uid.service: Start request repeated too quickly." <<< "$log" \
            || { echo "FAIL: $unit@$uid.service did not reach the start limit"; exit 1; }
        sleep 12
        log=$(journal)
        after=$(grep -Fc "$unit@$uid.service: Failed with result" <<< "$log" || true)
        echo "$unit@$uid.service failed $before times, $after after a wait"
        [[ $before == "$after" && $before -ge 2 && $before -le 10 ]] \
            || { echo "FAIL: the failing start was not repeated a few times and then ended"; exit 1; }
        sudo -n rm "$directory/zz-lab.conf"
        sudo -n systemctl daemon-reload
        sudo -n systemctl reset-failed "user-runtime-dir@$uid.service" "$manager" || true
    done
    sudo -n systemctl start "$manager"
    wait_boot_service
    echo "PASS: a stop holds, a failure that comes quickly ends, and a start brings the product back"
    ;;
rpm-only-tools)
    # Both releases were removed: compared with the packages recorded before
    # help's first removal, exactly the two release packages are gone.
    now=$(rpm -qa --queryformat '%{NAME} %{EPOCH}:%{VERSION}-%{RELEASE}.%{ARCH}\n' | sort)
    expected=$(grep -Ev "^$product_name-(help|platform)-" "$base/remove-packages")
    diff - <(echo "$now") <<< "$expected" \
        || { echo "FAIL: other packages than expected are installed"; exit 1; }
    left=$(sudo -n find "$release_root/" -mindepth 1) \
        || { echo "FAIL: $release_root could not be read"; exit 1; }
    [[ -z $left ]] || { echo "FAIL: $left is left"; exit 1; }
    rpm -V "$product_name-tools" || { echo "FAIL: the tools are damaged"; exit 1; }
    echo "PASS: only the tools are left; no other package changed"
    ;;
rpm-other-content)
    # The running platform is the replacement, not the release it replaced.
    code=$(curl --noproxy '*' --cacert "$base/medium/PKI/private/ca.crt" \
        --resolve "$prod_host:$port:$prod_ip" --silent --show-error --max-time 5 \
        --output /dev/null --write-out '%{http_code}' "https://$prod_host:$port/other-content")
    [[ $code == 204 ]] || { echo "FAIL: /other-content answers $code"; exit 1; }
    echo "PASS: the replacement platform runs"
    ;;
rpm-release-protection)
    # The runtime account can change neither an RPM release tree
    # nor releases/ or the product root (the protection release-safety probed
    # before). The probe first proves it runs as the account and finds its
    # target; only a refusal (PermissionError) counts, any other error fails.
    name=$(rpm -qa "$product_name-$bundle-*" --queryformat '%{NAME}\n' | sort -V | tail -n 1)
    [[ -n $name ]] || { echo "FAIL: no $bundle release package"; exit 1; }
    tree="$release_root/$name"
    rpm -V "$name" || { echo "FAIL: $name is damaged before the probe"; exit 1; }
    sudo -n -u "$service_user" python3 - "$tree" "$(id -u "$service_user")" <<'RELEASE_PROTECTION'
import os
import sys
from pathlib import Path

root = Path(sys.argv[1])
file = root / "deployment/__init__.py"
if os.geteuid() != int(sys.argv[2]):
    raise SystemExit("FAIL: protection probe ran as the wrong UID")
if not root.is_dir() or not file.is_file():
    raise SystemExit("FAIL: protection probe target is missing")


def append():
    with file.open("ab") as stream:
        stream.write(b"x")


attempts = [
    ("append to a packaged file", append),
    ("add a module", lambda: (root / "deployment/added.py").touch(exist_ok=False)),
    ("add a symlink", lambda: (root / "linked").symlink_to("/tmp")),
    ("rename the release", lambda: root.rename(root.with_name(root.name + ".moved"))),
    ("remove a packaged file", file.unlink),
    ("change release permissions", lambda: root.chmod(0o777)),
    ("add a release", lambda: (root.parent / "protection-probe-new-release").mkdir()),
    ("rename releases", lambda: root.parent.rename(root.parent.with_name("releases.moved"))),
    ("rename the product root", lambda: root.parent.parent.rename(
        root.parent.parent.with_name(root.parent.parent.name + ".moved"))),
]
for label, attempt in attempts:
    try:
        attempt()
    except PermissionError:
        continue
    except OSError:
        raise SystemExit("FAIL: protection probe could not test: " + label)
    raise SystemExit("FAIL: runtime account could " + label)
print("PASS: runtime UID confirmed; all release protection attempts refused")
RELEASE_PROTECTION
    rpm -V "$name" || { echo "FAIL: $name changed"; exit 1; }
    echo "PASS: $service_user cannot change $name, releases/ or the product root"
    ;;
rpm-tools-damage)
    # Fault injection outside the product: a tools module goes missing.
    sudo -n rm -f "/usr/libexec/$product_name-tools/admin.py"
    if rpm -V "$product_name-tools" >/dev/null 2>&1; then echo "FAIL: rpm -V misses the damage"; exit 1; fi
    echo "PASS: the tools are damaged"
    ;;
rpm-tools-intact)
    rpm -V "$product_name-tools" || { echo "FAIL: the tools are still damaged"; exit 1; }
    echo "PASS: the tools are intact"
    ;;
password-guard)
    # The component's database password is a MOUNTS secret file.
    # With the database volume kept and the password file gone, install must
    # stop before generating a new password. The file is moved aside and back,
    # never printed; install output never contains a password.
    password="$state/$bundle/credentials/database/password"
    aside="$state/$bundle/credentials/password-guard-aside"
    as_product test -f "$password"
    as_product podman volume exists "$bundle-data"
    as_product mv "$password" "$aside"
    guard_status=0
    guard_output=$(as_product bash "$product/deploy.sh" install 2>&1) || guard_status=$?
    generated=0
    as_product test ! -e "$password" || generated=1
    as_product mv -f "$aside" "$password"
    printf '%s\n' "$guard_output"
    [[ $generated == 0 ]] || { echo "FAIL: install generated a new database password"; exit 1; }
    [[ $guard_status != 0 ]] || { echo "FAIL: install did not stop"; exit 1; }
    grep -Fq "existing volume $bundle-data" <<< "$guard_output" \
        || { echo "FAIL: install stopped for another reason"; exit 1; }
    # With the original file back, the same install succeeds;
    # later steps check the data and the password login.
    retry_status=0
    retry_output=$(as_product bash "$product/deploy.sh" install 2>&1) || retry_status=$?
    printf '%s\n' "$retry_output"
    [[ $retry_status == 0 ]] || { echo "FAIL: install after restoring the password file failed"; exit 1; }
    grep -Fxq "PASS: ./deploy.sh install completed" <<< "$retry_output" \
        || { echo "FAIL: install after restoring the password file did not complete"; exit 1; }
    echo "PASS: kept volume $bundle-data and no password file: install stopped, nothing generated; restored file: install completed"
    ;;
cleanup) rm -rf -- "$private"; test ! -e "$private";;
*) echo "Unknown action: $action" >&2; exit 2;;
esac
