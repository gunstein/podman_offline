"""Lab probe: start the installation from a mounted delivery medium.

A focused scenario (--install-probe, with --strict-fapolicyd for P2) that
answers, with recorded evidence, how the administrator's first commands
behave when the delivery is a read-only ISO image mounted with noexec,
nosuid and nodev, under SELinux Enforcing, fapolicyd P1 or P2 and a strict
umask (077). It changes no product code and is not verification of a
product change.

Cases (step names carry the IDs):

- P-4 `sudo <product>-admin <medium>` before the tools are installed: the
  message the operator sees.
- P-1 `sudo <medium>/install.sh` and P-2 `sudo sh <medium>/install.sh`: a
  delivered script, which the product does not use; recorded only.
- P-3 the manual's tools line with no tools, the same, a newer and an older
  version installed; with a newer one the version left is recorded, and the
  admin command, the supported way, refuses the older tools and keeps them.
- P-5 `sudo <product>-admin <medium> --user ... --port ...` after the tools
  line.
- P-6 after a reset to the snapshot, with localpkg_gpgcheck=1 in
  /etc/dnf/dnf.conf: the tools line is refused for the missing signature and
  installs nothing; the manual's line for an accepted exception installs them.

Recorded cases never fail on their result; they fail only when the probe
itself cannot record (wrong umask, a failed rpm or audit lookup) or when
they do not start from, or change, the state the next case starts from.
The supported path (P-3, P-5) must succeed without any FANOTIFY or AVC
event. Each case's exit status, event count, tools version and rpm -V
result before and after go into the report's metadata
(install_probe_cases).
"""

import re
import shlex

import manual_run
import upgrade_run

MEDIUM = "/mnt/probe"
# The probe's own script on the medium: it prints who ran it and changes
# nothing, so the cases after it start from the same state.
INSTALL_SH = """#!/bin/sh
echo "install.sh ran as $(id -un)"
rpm -q {product}-tools || true
"""
RESULT = re.compile(
    r"(?m)^PROBE case=(?P<case>\S+) exit=(?P<exit>\d+) denials=(?P<denials>\d+) "
    r"before=(?P<before>\S+) after=(?P<after>\S+) "
    r"verify_before=(?P<verify_before>\S+) verify_after=(?P<verify_after>\S+)$"
)


def tools_line(product, step="tools"):
    """The manual's tools line for the medium, with -y instead of the typed y.

    step: tools, or tools-exception for a site that accepted unsigned packages.
    """
    values = {"delivery": MEDIUM, "account": "", "host": "", "ip": "", "port": ""}
    line = manual_run.command(step, dict(values, product=product))
    if not line.startswith("sudo dnf "):
        raise ValueError("The manual's tools line no longer starts with sudo dnf")
    if ("--setopt=localpkg_gpgcheck=0" in line) != (step == "tools-exception"):
        raise ValueError("Only the exception may turn dnf's signature check off")
    return "sudo -n dnf -y " + line[len("sudo dnf ") :]


def case_script(case, command, product, before=None):
    """Run one case on PROD as the administrator and print its PROBE line.

    The command's output and the audit events are indented, so the
    harness's own Error:/FAIL: detection never matches them. The harness
    runs scripts with bash -e; errexit is turned off so a failing command
    is recorded instead of ending the script. A lookup that cannot be read
    (rpm, ausearch) stops the case: a guessed "none" or "0" would be
    recorded as evidence. With before, the case stops before its command
    unless it starts from that tools version with unchanged files.
    """
    tools = shlex.quote(product + "-tools")
    absent = shlex.quote(f"package {product}-tools is not installed")
    return f"""set +e -u
case_id={shlex.quote(case)}
login=$(umask)
elevated=$(sudo -n sh -c umask)
echo "umask: login $login sudo $elevated"
[[ $login == 0077 && $elevated == 0077 ]] || {{ echo "FAIL: umask is not 0077"; exit 4; }}
installed() {{
    local out code
    out=$(LC_ALL=C rpm -q --queryformat '%{{VERSION}}\\n' {tools} 2>&1)
    code=$?
    if [[ $code == 0 && $out =~ ^[0-9][0-9A-Za-z.+~_]*$ ]]; then
        echo "$out"
    elif [[ $code == 1 && $out == {absent} ]]; then
        echo none
    else
        printf '%s\\n' "$out" | sed 's/^/> /' >&2
        return 1
    fi
}}
verified() {{
    if [[ $1 == none ]]; then echo none
    elif rpm -V {tools} >/dev/null 2>&1; then echo ok
    else echo changed; fi
}}
before=$(installed) || {{ echo "FAIL: rpm -q {tools} failed before the command"; exit 4; }}
verify_before=$(verified "$before")
expected={shlex.quote(before or "")}
if [[ -n $expected && $before != "$expected" ]]; then
    echo "FAIL: $case_id started with tools $before, expected $expected;" \\
        "an earlier step left another state"
    exit 4
fi
if [[ $verify_before == changed ]]; then
    echo "FAIL: $case_id: rpm -V reports changed tools files before the command"
    exit 4
fi
sleep 1
start=$(date +%s)
output=$(cd / && {{ {command}; }} 2>&1)
status=$?
sleep 2
printf '$ %s\\n' {shlex.quote(command)}
printf '%s\\n' "$output" | sed 's/^/| /'
events=$(LC_ALL=C sudo -n ausearch --input-logs -m FANOTIFY,AVC,USER_AVC \\
    -ts "$(LC_ALL=C date -d "@$start" +%x)" "$(date -d "@$start" +%H:%M:%S)" -i 2>&1)
lookup=$?
if [[ $lookup == 1 && $events == '<no matches>' ]]; then
    denials=0
elif [[ $lookup == 0 ]]; then
    printf '%s\\n' "$events" | sed 's/^/> /'
    # Count matching audit records, including those prefixed with node=.
    denials=$(grep -c -E '^(node=[^ ]+ )?type=(FANOTIFY|AVC|USER_AVC) ' <<< "$events")
    if [[ $denials == 0 ]]; then
        echo "FAIL: ausearch found events but none in a known record format"
        exit 4
    fi
else
    printf '%s\\n' "$events" | sed 's/^/> /'
    echo "FAIL: ausearch exited $lookup"
    exit 4
fi
after=$(installed) || {{ echo "FAIL: rpm -q {tools} failed after the command"; exit 4; }}
verify_after=$(verified "$after")
echo "PROBE case=$case_id exit=$status denials=$denials before=$before after=$after" \\
    "verify_before=$verify_before verify_after=$verify_after"
"""


def parse(output, case):
    """The one PROBE line of a case's output, as a dict."""
    found = [m.groupdict() for m in RESULT.finditer(output)]
    if len(found) != 1 or found[0]["case"] != case:
        raise RuntimeError(f"{case}: expected exactly one PROBE line for this case")
    result = found[0]
    for key in ("exit", "denials"):
        result[key] = int(result[key])
    printed = [line[2:] for line in output.splitlines() if line.startswith("| ")]
    # The first and last lines carry the message an operator reads.
    result["message"] = printed[:3] + printed[3:][-3:]
    return result


def check(result, status=None, after=None, denials=None):
    """Fail the step when a stated expectation of the result is not met.

    The starting state is checked by the case script, before the command.
    """
    case = result["case"]
    for key, expected in (("exit", status), ("after", after), ("denials", denials)):
        if expected is not None and result[key] != expected:
            raise RuntimeError(f"{case}: {key} is {result[key]}, expected {expected}")
    if result["after"] != "none" and result["verify_after"] != "ok":
        raise RuntimeError(f"{case}: rpm -V reports changed tools files after")


def dev_iso_script(base, product):
    """The delivery (dist/delivery/ and install.sh) as an ISO image with Rock Ridge."""
    install = INSTALL_SH.format(product=product)
    return f"""set -euo pipefail
base={shlex.quote(base)}
root="$base/probe/iso-root"
rm -rf "$root" "$base/probe/delivery.iso"
mkdir -p "$root"
cp "$base"/src/dist/delivery/*.rpm "$root/"
cat > "$root/install.sh" <<'INSTALL_SH'
{install}INSTALL_SH
# Explicit modes, so the image does not depend on DEV's umask: the medium's
# root and RPMs readable by every account, the script executable.
chmod 0755 "$root" "$root/install.sh"
chmod 0644 "$root"/*.rpm
# DEV is rolled back before every run, so the image writer is installed
# here instead of in its snapshot.
sudo -n dnf -y -q install xorriso || {{
    echo "FAIL: dnf could not install xorriso on DEV; DEV needs its OL9 package repositories"
    exit 1
}}
# -R: Rock Ridge with the files' own names, case and modes.
xorriso -as mkisofs -quiet -R -J -V PROBE -o "$base/probe/delivery.iso" "$root"
(cd "$root" && ls -l)
sha256sum "$base/probe/delivery.iso"
"""


def prod_mount_script(base, names):
    """Mount the image read-only with noexec, nosuid and nodev; check it is the delivery."""
    expected = " ".join(sorted(names))
    return f"""set -euo pipefail
sudo -n mkdir -p {MEDIUM}
if ! mountpoint -q {MEDIUM}; then
    sudo -n mount -o loop,ro,noexec,nosuid,nodev -t iso9660 \\
        "$PWD"/{shlex.quote(base)}/probe/delivery.iso {MEDIUM}
fi
read -r fstype options < <(findmnt -n -o FSTYPE,OPTIONS {MEDIUM})
echo "mount: $fstype $options"
[[ $fstype == iso9660 ]] || {{ echo "FAIL: {MEDIUM} is $fstype, not iso9660"; exit 1; }}
for option in ro noexec nosuid nodev; do
    [[ ,$options, == *,$option,* ]] || {{ echo "FAIL: {MEDIUM} lacks $option"; exit 1; }}
done
found=$(cd {MEDIUM} && ls | LC_ALL=C sort | tr '\\n' ' ')
[[ $found == {shlex.quote(expected + " ")} ]] \\
    || {{ echo "FAIL: {MEDIUM} holds $found"; exit 1; }}
[[ $(stat -c %a {MEDIUM}/install.sh) == 755 ]] \\
    || {{ echo "FAIL: install.sh lost its mode 0755 in the image"; exit 1; }}
# Every account reads the medium, as from a delivered disc.
[[ $(stat -c %a {MEDIUM}) == 755 ]] \\
    || {{ echo "FAIL: {MEDIUM} has mode $(stat -c %a {MEDIUM}), not 755"; exit 1; }}
for rpm in {MEDIUM}/*.rpm; do
    [[ $(stat -c %a "$rpm") == 644 ]] \\
        || {{ echo "FAIL: $rpm has mode $(stat -c %a "$rpm"), not 644"; exit 1; }}
done
ls -lZ {MEDIUM}
ls -dZ {MEDIUM}
"""


FACTS = """set -euo pipefail
echo "selinux: $(getenforce)"
[[ $(getenforce) == Enforcing ]] || { echo "FAIL: SELinux is not Enforcing"; exit 1; }
sudo -n systemctl is-active fapolicyd
sudo -n grep -E '^[[:space:]]*(trust|integrity|permissive|watch_fs)[[:space:]]*=' \\
    /etc/fapolicyd/fapolicyd.conf
sudo -n fapolicyd-cli --list </dev/null
# A separate assignment, so set -e stops on a failed rpm; an undefined
# macro is printed as itself and recorded.
level=$(sudo -n rpm --eval '%{_pkgverify_level}')
echo "rpm _pkgverify_level: $level"
sudo -n python3 -I -c 'import dnf
base = dnf.Base()
base.conf.read()
print("dnf localpkg_gpgcheck:", base.conf.localpkg_gpgcheck)
print("dnf gpgcheck:", base.conf.gpgcheck)'
"""

# Hardened profiles set this in dnf.conf; P-6 shows what the tools line does then.
GPGCHECK_ON = """set -euo pipefail
if sudo -n grep -q '^localpkg_gpgcheck' /etc/dnf/dnf.conf; then
    sudo -n sed -i 's/^localpkg_gpgcheck.*/localpkg_gpgcheck=1/' /etc/dnf/dnf.conf
else
    sudo -n sed -i '/^\\[main\\]/a localpkg_gpgcheck=1' /etc/dnf/dnf.conf
fi
sudo -n grep -n '^localpkg_gpgcheck=1$' /etc/dnf/dnf.conf
# The setting dnf applies, not only the line in the file.
sudo -n python3 -I -c 'import dnf, sys
base = dnf.Base()
base.conf.read()
print("dnf localpkg_gpgcheck:", base.conf.localpkg_gpgcheck)
sys.exit(0 if base.conf.localpkg_gpgcheck is True else 1)' \\
    || { echo "FAIL: dnf does not apply localpkg_gpgcheck=1"; exit 1; }
"""


def execute(run, scp, strict=False):
    """The --install-probe scenario on fapolicyd P1 or, strict, P2.

    scp is the harness's scp command with its options.
    """
    product = run.product
    # Relative to the login directory, where SSH sessions and scp start.
    base = "podman-offline-acceptance/" + run.id
    current = (manual_run.ROOT / "tools/VERSION").read_text().strip()
    older, newer = manual_run.tools_versions(current)
    account = product[:27] + "-ops"  # as remote.sh
    cases = run.meta.setdefault("install_probe_cases", {})
    run.meta.update(
        install_probe=True, strict_fapolicyd=strict, strict_umask="0077",
        tools_versions={"older": older, "current": current, "newer": newer},
    )  # fmt: skip
    files = []  # the RPMs on the image, from DEV
    fixtures = [f"{product}-tools-{v}-1.noarch.rpm" for v in (older, newer)]
    transferred = ["delivery.iso"] + ["fixtures/" + name for name in fixtures]

    def case(name, command, before=None, reason=None, **expected):
        """Run one case; record it; check what the step requires.

        reason: a pattern one whole line of the output must match.
        """

        def action():
            output = run.ssh("PROD", case_script(name, command, product, before))
            result = parse(output, name)
            cases[name] = result
            run.write(f"result={result}\n")
            check(result, **expected)
            if reason:
                require_reason(output, name, reason)

        run.step(name, action)

    def remove_copies():
        for name in transferred:
            (run.folder / name.replace("/", "-")).unlink(missing_ok=True)

    def transfer():
        """DEV to PROD through the controller; the controller keeps a copy."""
        run.ssh("PROD", f"mkdir -p {shlex.quote(base)}/probe/fixtures")
        for name in transferred:
            local = run.folder / name.replace("/", "-")
            if not local.exists():
                run.command(scp + [f"{run.host('DEV')}:{base}/probe/{name}", local])
            run.command(scp + [local, f"{run.host('PROD')}:{base}/probe/{name}"])

    def iso():
        output = run.ssh("DEV", dev_iso_script(base, product))
        names = sorted(n for n in output.split() if n.endswith(".rpm"))
        versions = {c: manual_run.demo_version(c) for c in ("platform", "help")}
        if names != sorted(
            upgrade_run.rpm_names(
                product, product + "-tools.rpm", versions, manual_run.BUILD
            )
        ):
            raise RuntimeError("Unexpected delivery on the image: " + repr(names))
        files[:] = names

    def prepare_prod(prefix):
        # Lab infrastructure, as in --rpm-manual: strict umask, then P2
        # before anything of the product is installed.
        run.step(
            prefix + "-strict-umask", lambda: run.guest("PROD", "rpm-strict-umask")
        )
        if strict:
            policy = (manual_run.ROOT / "acceptance/fapolicyd-strict.sh").read_text()
            run.step(prefix + "-fapolicyd-p2", lambda: run.command(
                ["ssh"] + manual_run.SSH_OPTIONS + [run.host("PROD"), "sudo -n bash -s"],
                policy))  # fmt: skip
        run.step(prefix + "-transfer", transfer)
        run.step(prefix + "-mount", lambda: run.ssh(
            "PROD", prod_mount_script(base, files + ["install.sh"])))  # fmt: skip
        run.step(prefix + "-facts", lambda: run.ssh("PROD", FACTS))

    admin = f"sudo -n {product}-admin {MEDIUM}"
    setup = "sudo -n dnf --disablerepo='*' --setopt=localpkg_gpgcheck=0 -y"
    # Absolute: each case runs its command from /.
    fixture = f'"$HOME"/{shlex.quote(base)}/probe/fixtures/{product}-tools-'

    try:
        for action in ("build-images", "pull-images"):
            run.step("03-" + action, lambda a=action: run.guest("DEV", a))
        run.step("04-bundle", lambda: run.guest("DEV", "bundle"))
        run.step("04-rpms", lambda: run.guest("DEV", "rpms"))
        run.step("04-tools-fixtures", lambda: run.ssh(
            "DEV", manual_run.tools_fixtures_script(
                base, product, [older, newer], "probe/fixtures")))  # fmt: skip
        run.step("04-iso", iso)
        prepare_prod("05")
        # No tools installed: the operator's first attempt and the rejected script.
        case("06-p4-admin-without-tools", admin, before="none", after="none")
        case("06-p1-direct-script", f"sudo -n {MEDIUM}/install.sh", after="none")
        case("06-p2-sh-script", f"sudo -n sh {MEDIUM}/install.sh", after="none")
        # The supported path: the manual's tools line in every installed state.
        line = tools_line(product)
        case("07-p3-none", line, status=0, before="none", after=current, denials=0)
        case("07-p3-same", line, status=0, before=current, after=current, denials=0)
        case("07-p3-setup-newer", f"{setup} install {fixture}{newer}-1.noarch.rpm",
             status=0, before=current, after=newer)  # fmt: skip
        # The supported way refuses to replace them. Its preflight, which comes
        # first, needs the runtime account.
        run.step("07-account", lambda: run.guest("PROD", "admin-baseline"))
        case("07-p3-admin-newer", f"{admin} --user {account} --port {run.cfg['HTTPS_PORT']}",
             status=1, before=newer, after=newer, denials=0,
             reason=re.escape(
                 f"ERROR: {product}-tools.rpm is older than the installed tools {newer}; "
                 f"deliver {newer} or newer"))  # fmt: skip
        # Recorded: the version left (dnf replaces a newer installed version
        # with the file named on the line) and the exit status.
        case("07-p3-newer-installed", line, before=newer, denials=0)
        # Reaches the older version from either recorded result.
        case("07-p3-setup-older", f"{setup} downgrade {fixture}{older}-1.noarch.rpm",
             status=0, after=older)  # fmt: skip
        case("07-p3-older-installed", line,
             status=0, before=older, after=current, denials=0)  # fmt: skip
        case(
            "08-p5-admin",
            f"{admin} --user {account} --port {run.cfg['HTTPS_PORT']}",
            status=0, before=current, after=current, denials=0,
        )  # fmt: skip
        run.step("08-p5-passed", lambda: require_line(
            cases["08-p5-admin"], f"PASS: {product}-admin completed"))  # fmt: skip
        # P-6 needs a host without tools again.
        run.step("09-reset-prod", lambda: run.reset("PROD"))
        run.step("09-isolate-prod", lambda: run.guest("PROD", "isolate"))
        prepare_prod("09")
        run.step("10-gpgcheck-on", lambda: run.ssh("PROD", GPGCHECK_ON))
        run.step("10-facts", lambda: run.ssh("PROD", FACTS))
        # The line the manual names; the exception is for no other refusal.
        case("10-p6-refused", line, status=1, before="none", after="none", denials=0,
             reason=re.escape(f"Package {product}-tools.rpm is not signed"))  # fmt: skip
        case("10-p6-exception", tools_line(product, "tools-exception"),
             status=0, before="none", after=current, denials=0)  # fmt: skip
    finally:
        # The run folder must not keep delivery copies, also after a failure.
        # A step, so a failed removal is recorded and the run is not clean.
        run.step("11-remove-copies", remove_copies)
    run.finished = True


def require_reason(output, case, reason):
    """One line of the whole output, not only of its recorded ends, is the reason."""
    printed = [line[2:].strip() for line in output.splitlines() if line[:2] == "| "]
    if not any(re.fullmatch(reason, line) for line in printed):
        raise RuntimeError(f"{case}: no line of the output matches {reason}")


def require_line(result, text):
    if text not in result["message"]:
        raise RuntimeError(f"{result['case']}: no line {text!r}")
