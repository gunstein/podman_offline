"""Run the production manual's own commands on the lab hosts.

Each operator block of docs/PRODUCTION-INSTALL.md carries a step ID
(<!-- operator: <id> -->). STEPS maps every ID to how the lab runs it: as the
administrator over SSH, as the runtime user through a real SSH login with a
lab-only key, or as a declared substitute. A manual block is run literally;
only the manual's example values (EXAMPLE) are replaced by this lab's values.
Prompts are answered through a pseudo-terminal, as an operator types them;
an unexpected prompt fails the step.

Checks of printed lines are here (check_*), with expected values from the
scenario's inputs; checks of host state are remote.sh actions that never run
the commands themselves.
"""

import json
import re
import shlex
import subprocess
from collections import Counter
from pathlib import Path

import removal_probe

ROOT = Path(__file__).resolve().parent.parent
# A demo component's version: its component.yaml's one quoted top-level
# version line. The controller uses only the standard library,
# so this reads the demo's fixed form instead of parsing YAML.
COMPONENT_VERSION = (
    r"(?:0|[1-9][0-9]*)\.(?:0|[1-9][0-9]*)\.(?:0|[1-9][0-9]*)"
    r"(?:-[a-z]+\.(?:0|[1-9][0-9]*))?"
)
DEMO_VERSION = re.compile(rf"version: '({COMPONENT_VERSION})'")


def demo_version(component):
    """Read the demo's fixed top-level line. DEV validates the complete YAML."""
    path = ROOT / "components" / component / "component.yaml"
    return declared_version(path.read_text(encoding="utf-8"), path)


def declared_version(text, path):
    """The version in the text of a demo component.yaml, called path in errors."""
    lines = [
        line
        for line in text.splitlines()
        if line.startswith(("version", "'version'", '"version"'))
    ]
    match = DEMO_VERSION.fullmatch(lines[0]) if len(lines) == 1 else None
    if not match:
        raise RuntimeError(f"{path} must hold exactly one line version: '<version>'")
    return match[1]


MANUAL = ROOT / "docs/PRODUCTION-INSTALL.md"
# The certificates the manual replaces: {component: its files below credentials/}, in the
# order the recovery scenario takes them.
CERTIFICATES = {
    "platform": ("web/web.crt", "web/web.key"),
    "app1": ("todo/todo-client.crt", "todo/todo-client.key"),
    "identity": ("signing/signing-cert.pfx", "signing/pfx-password"),
}

# How the lab runs each operator step of the manual. A new or removed step ID
# fails blocks(): the mapping must be reviewed with the manual.
STEPS = {
    # The lab mounts an ISO image at /mnt with noexec (insert_script), not a
    # device: there is no device to find, and the manual's mount line has no noexec.
    "find-medium": "substitute",
    "mount": "substitute",
    "tools": "admin",
    "tools-copy": "admin",
    "admin": "admin",
    "admin-copy": "admin",
    "umount": "admin",
    "credentials-scp": "laptop",  # the controller is the runtime user's laptop
    "environment-scp": "laptop",  # the operator's environment file
    "runtime": "runtime",
    "runtime-environment": "runtime",
    "certificate-date": "runtime",
    "certificate-move-platform": "runtime",
    "certificate-move-identity": "runtime",
    "certificate-move-app1": "runtime",
    "certificate-back-platform": "runtime",
    "certificate-back-identity": "runtime",
    "certificate-back-app1": "runtime",
    "certificate-delete": "runtime",
    "uninstall": "runtime",
    "remove": "admin",
    "tools-version": "admin",
    "tools-file-version": "admin",
    "tools-reinstall": "admin",
    "tools-exception": "admin",
    "help-journal": "admin",
}

# The manual's example values ("The example used in this manual") and the
# lab value each one stands for. /dev/sdb1 only appears in a substituted step.
EXAMPLE = {
    "/mnt": "delivery",
    "produser": "account",
    "server1.example.org": "host",
    "192.0.2.10": "ip",
    "8443": "port",
    "myproduct": "product",
    "/dev/sdb1": None,
}

# Runs in a pseudo-terminal on the host: python3 -I - <command> <answers> <stop>.
# answers is a JSON list of [question, answer]; each answer is typed only once
# its question is the last thing printed. stop, if not empty, closes the
# terminal (SIGHUP to the command's process group) once that text was printed or, for
# an absolute path, once that file is there, as a dropped SSH session would. Exit: the command's status, 129 when the closed
# terminal ended the command, 3 when it did not or for a missing or unexpected
# prompt, 124 after the time limit.
DRIVER = r"""
import json, os, pty, select, signal, sys, time
command, answers, stop = sys.argv[1], json.loads(sys.argv[2]), sys.argv[3]
pid, fd = pty.fork()
if pid == 0:
    os.execvp("bash", ["bash", "-c", command])
printed, tail, given = b"", b"", 0
IDLE = 30  # seconds a prompt may wait before it counts as unexpected
deadline = time.monotonic() + 3600
idle = time.monotonic()


def finish(code, message=""):
    if message:
        print("\n" + message, flush=True)
    sys.exit(code)


# Signal the command's process group; after the leader exits or 5 seconds,
# kill what is left of the group (a descendant may ignore the signal) and reap.
# Returns whether the signal ended the leader, and not its own exit or the kill.
def stop_child(sig):
    try:
        os.killpg(pid, sig)
    except ProcessLookupError:
        pass
    reaped = status = 0
    for _ in range(50):
        reaped, status = os.waitpid(pid, os.WNOHANG)
        if reaped:
            break
        time.sleep(0.1)
    try:
        os.killpg(pid, signal.SIGKILL)
    except ProcessLookupError:
        pass
    if not reaped:
        _, status = os.waitpid(pid, 0)
    return os.WIFSIGNALED(status) and os.WTERMSIG(status) == sig


# A stop that is a path: the file may be there for a few milliseconds before the command
# writes more, so it is looked for all the time.
published = stop.startswith("/")
while True:
    ready, _, _ = select.select([fd], [], [], 0.001 if published else 1)
    if published and os.path.exists(stop):
        if not stop_child(signal.SIGHUP):
            finish(3, "FAIL: closing the terminal did not end the command")
        finish(129, "INTERRUPTED: terminal closed after " + stop + " was written")
    if ready:
        try:
            data = os.read(fd, 4096)
        except OSError:
            break
        if not data:
            break
        sys.stdout.buffer.write(data)
        sys.stdout.flush()
        printed += data
        tail += data
        idle = time.monotonic()
        if stop and not published and stop.encode() in printed:
            if not stop_child(signal.SIGHUP):
                finish(3, "FAIL: closing the terminal did not end the command")
            finish(129, "INTERRUPTED: terminal closed after " + stop)
    # Only the current, unfinished line can be a question.
    prompt = tail.replace(b"\r", b"\n").rsplit(b"\n", 1)[-1].rstrip()
    waiting = prompt.endswith((b":", b"?", b"]"))
    if waiting and given < len(answers) and answers[given][0].encode() in prompt:
        os.write(fd, answers[given][1].encode() + b"\r")
        given, tail = given + 1, b""
    elif waiting and time.monotonic() - idle > IDLE:
        stop_child(signal.SIGTERM)
        finish(3, "FAIL: unexpected prompt: " + prompt.decode(errors="replace"))
    if time.monotonic() > deadline:
        stop_child(signal.SIGTERM)
        finish(124, "FAIL: time limit")
_, status = os.waitpid(pid, 0)
if given < len(answers):
    finish(3, "FAIL: prompt not shown: " + answers[given][0])
finish(os.WEXITSTATUS(status) if os.WIFEXITED(status) else 128 + os.WTERMSIG(status))
"""


def blocks(text=None):
    """{step ID: command block} of the manual; the IDs must be exactly STEPS."""
    text = MANUAL.read_text() if text is None else text
    found = re.findall(
        r"<!-- operator: ([a-z0-9-]+) -->\n```sh\n(.*?)\n```", text, re.DOTALL
    )
    result = dict(found)
    if len(result) != len(found) or set(result) != set(STEPS):
        raise ValueError(
            "Manual step IDs changed; review STEPS in acceptance/manual_run.py"
        )
    return result


def examples(text=None):
    """The first column of the manual's example table."""
    text = MANUAL.read_text() if text is None else text
    section = text.split("## The example used in this manual", 1)[1].split("\n## ", 1)[
        0
    ]
    return re.findall(r"(?m)^\| `([^`]+)` \|", section)


def substitute(block, values):
    """The block with each example value replaced by the lab's value."""
    if set(examples()) != set(EXAMPLE):
        raise ValueError("Manual example values changed; review EXAMPLE")
    result = block
    for example, key in sorted(EXAMPLE.items(), key=lambda item: -len(item[0])):
        if example in result:
            if key is None:
                raise ValueError(example + " appears in an executed step")
            result = result.replace(example, str(values[key]))
    return result


def command(step, values, block=None):
    """The manual's block for one executed step, with the lab's values.

    block: the same step's block in an earlier edition of the manual.
    """
    if STEPS[step] == "substitute":
        raise ValueError(step + " is substituted, not executed")
    return substitute(blocks()[step] if block is None else block, values)


def driver_script(line, answers=(), stop=""):
    """A bash script that runs one manual line in a pseudo-terminal."""
    arguments = " ".join(
        shlex.quote(a) for a in (line, json.dumps(list(answers)), stop)
    )
    return (
        "python3 -I - "
        + arguments
        + " <<'MANUAL_DRIVER'\n"
        + DRIVER
        + "\nMANUAL_DRIVER\n"
    )


class UnexpectedExit(RuntimeError):
    """A manual step ended with another status than required; output is what it printed."""

    def __init__(self, message, output):
        super().__init__(message)
        self.output = output


def run_step(
    run,
    step,
    values,
    answers=(),
    stop="",
    expect=0,
    component=None,
    fill=None,
    block=None,
    directory="",
):
    """Run one manual step as its role; return the printed output.

    expect is the exit status the scenario requires (0, or 1 for a documented
    stop, 129 for a deliberate interruption). component runs the documented
    `myproduct <component>` form of a runtime step for that component. fill
    replaces the block's own placeholders the manual tells the operator to
    replace (step 9: <component>); each must be in the block. block runs the
    step as an earlier edition of the manual has it. directory, below the login
    directory, is where the operator stands (a delivery copied to the server).

    The journal can hold text nobody expects, so of the help-journal step only
    the recognized entries are saved; the complete output is returned.
    """
    line = command(step, values, block)
    if component is not None:
        documented = "`" + blocks()[step] + " <component>`"
        if not step.startswith("runtime") or documented not in MANUAL.read_text():
            raise ValueError("The manual does not document " + documented)
        line += " " + component
    for placeholder, value in (fill or {}).items():
        if placeholder not in line:
            raise ValueError(step + " has no " + placeholder)
        line = line.replace(placeholder, value)
    if directory:
        # In the same shell: each step is a login of its own.
        line = f'cd "$HOME"/{shlex.quote(directory)} && {line}'
    role = STEPS[step]
    if role == "runtime":
        target = run.operator_ssh
    elif role == "admin":
        target = ["ssh", "-o", "BatchMode=yes", "-o", "StrictHostKeyChecking=yes",
                  "-o", "ConnectTimeout=8", run.host("PROD")]  # fmt: skip
    else:
        raise ValueError(step + " does not run on the server")
    # Check the actual SSH session before running the manual block. A wrong
    # mask must fail even when the product is expected to exit with an error.
    script = (
        'mask=$(umask)\necho "umask: login $mask" >&2\n'
        '[[ $mask == 0077 ]] || { echo "FAIL: login umask is not 0077" >&2; exit 4; }\n'
    )
    if role == "admin":
        script += (
            "mask=$(sudo -n sh -c umask) || exit 4\n"
            'echo "umask: sudo $mask" >&2\n'
            '[[ $mask == 0077 ]] || { echo "FAIL: sudo umask is not 0077" >&2; exit 4; }\n'
        )
    script += driver_script(line, answers, stop)
    run.write("# manual step " + step + ": " + line + "\n")
    result = subprocess.run(
        target + ["bash -s"],
        input=script,
        capture_output=True,
        text=True,
        check=False,
        timeout=3700,
    )
    if step == "help-journal":
        shown = terminal_text(result.stdout)
        run.log_streams(
            recognized(lines(shown), lambda line: journal_entry(line, values)),
            recognized(
                lines(result.stderr),
                lambda line: line if re.fullmatch(UMASK_LINE, line) else None,
            ),
        )
    else:
        run.log_streams(result.stdout, result.stderr)
    run.write(f"exit={result.returncode}\n")
    if result.returncode != expect:
        raise UnexpectedExit(
            f"Manual step {step} exited {result.returncode}, expected {expect}",
            terminal_text(result.stdout),
        )
    return terminal_text(result.stdout)


# What run_step's own script prints on stderr.
UMASK_LINE = r"umask: (login|sudo) [0-7]{4}"


def recognized(printed, entry):
    """What entry makes of each line, and how many lines it did not recognize."""
    known = [text for text in map(entry, printed) if text is not None]
    unknown = len([line for line in printed if line]) - len(known)
    if unknown:
        known.append(f"[{unknown} other line(s), not shown]")
    return "\n".join(known) + "\n"


# CSI sequences: in a terminal, journalctl prints notice-level lines (logger's
# default, as in prepare-host.sh) in bold. The log keeps the raw output.
ANSI = re.compile(r"\x1b\[[0-9;?]*[A-Za-z]")


def terminal_text(output):
    """What an operator reads: terminal line ends and colors removed."""
    return ANSI.sub("", output.replace("\r\n", "\n"))


def certificates(*components):
    """The paths on a medium of the files the manual replaces, of these or all components."""
    return [f"{name}/credentials/{file}" for name, files in CERTIFICATES.items()
            for file in files if not components or name in components]  # fmt: skip


def new_certificates_script(base, host, components=tuple(CERTIFICATES)):
    """New certificates from the same demo supplier, below new/ on DEV."""
    signing = """make --component identity --purpose signing --pfx
rm -r new/identity/credentials/users new/identity/credentials/signing/signing-cert.{crt,key}
"""
    return f"""set -euo pipefail
umask 077
cd {shlex.quote(base)}
mkdir -p new/PKI
cp -R medium/PKI/private new/PKI/
make() {{ bash src/dev/generate-certificates.sh --root "$PWD/new" "$@"; }}
for component in {" ".join(components)}; do make "$component" {shlex.quote(host)}; done
{signing if "identity" in components else ""}for file in {" ".join(certificates(*components))}; do
    # The first signing certificate was made on the server, so the medium has none.
    if [[ $file == */signing-cert.pfx && ! -e medium/$file ]]; then continue; fi
    [[ -f medium/$file ]] || {{ echo "FAIL: there is no earlier $file" >&2; exit 1; }}
    if cmp -s "new/$file" "medium/$file"; then echo "FAIL: $file is not new" >&2; exit 1; fi
done
(cd new && find . -type f ! -path './PKI/*' | LC_ALL=C sort)
"""


# A release's package name ends with digits of its content, which only its build knows.
CONTENT_ID = re.compile(r"(-\d+\.\d+\.\d+(?:-[a-z]+\.\d+)?-[1-9]\d*)-[0-9a-f]{12}\b")


def lines(output):
    """The printed lines; a release's name in them without its content ID (release)."""
    return [CONTENT_ID.sub(r"\1", line.rstrip()) for line in output.splitlines()]


def rpm_source(path):
    """The shell pattern of a release RPM on DEV, named here without its content ID."""
    return re.sub(r"-([^-/]+-\d+\.noarch\.rpm)$", r"-*-\1", path)


def require(condition, message):
    if not condition:
        raise RuntimeError(message)


# Checks of printed lines; each names the defect it catches.


def check_preflight_stop(output, account):
    """The missing account stops admin before any change, naming the remedy."""
    require(
        "Preflight stopped before any component or server setting was changed:"
        in output,
        "no preflight stop",
    )
    require(
        f"- Account {account} does not exist; create it" in output,
        "the stop does not name the missing account",
    )
    require("[OK] installed" not in output, "a package was installed before the stop")


def check_port_stop(output, values):
    """A program on every IPv4 address stops admin before any change; it is the only problem."""
    printed = lines(output)
    stop = "Preflight stopped before any component or server setting was changed:"
    require(any(line.endswith(stop) for line in printed), "no preflight stop")
    problems = [line for line in printed if line.startswith("- ")]
    require(
        len(problems) == 1
        and problems[0].startswith(
            f"- HTTPS port {values['port']} is used by another program ("
        ),
        "the stop does not name the port alone: " + "; ".join(problems),
    )
    require("[OK] installed" not in output, "a package was installed before the stop")


def check_port_warning(output, values):
    """A program on one address: said in the preflight and again at the end."""
    warning = f"WARNING: another program uses port {values['port']} on 127.0.0.1 ("
    found = [line for line in lines(output) if line.startswith(warning)]
    require(len(found) == 2, f"{len(found)} warnings about the port, not 2")


# Every release of this scenario is build 1: its package and
# release directory are <product>-<component>-<version>-1-<content ID>, and the commands
# print "<version> build 1". The upgrade from an earlier delivery passes the
# checks {component: build} for the components at another build.
BUILD = "1"


def release(values, component, version, build=BUILD):
    return f"{values['product']}-{component}-{version}-{build}"


def check_admin_first(output, values, versions, builds=None):
    """First admin run: preflight, each release installed and runnable, the next line.

    versions: {component: version} the scenario delivered.
    """
    printed = lines(output)
    require("[OK] preflight" in printed, "no preflight line")
    for component, version in versions.items():
        build = (builds or {}).get(component, BUILD)
        name = release(values, component, version, build)
        require(f"[OK] installed {name}" in printed, f"{component} was not installed")
        require(f"[OK] {values['account']} can run {name}" in printed,
                f"{values['account']} cannot run {component}")  # fmt: skip
    require(
        f"[OK] next: log in as {values['account']} (at the console, or ssh "
        f"{values['account']}@<server>) and run {values['product']}" in printed,
        "the next line differs from the manual",
    )
    require(printed[-1] == f"PASS: {values['product']}-admin completed", "no PASS line")


def check_admin_repeat(output, values, versions):
    """An unchanged admin repeat installs and removes nothing and asks nothing.

    versions: {component: version} of the release RPMs on the medium; the
    command reports only those, not every installed release.
    """
    printed = lines(output)
    require(not any(line.startswith(("[OK] installed", "[OK] removed")) for line in printed),
            "a repeat installed or removed a package")  # fmt: skip
    for component, version in versions.items():
        require(
            f"[OK] {release(values, component, version)} {version} build {BUILD} "
            "is installed" in printed,
            f"{component} {version} is not reported as installed",
        )
    require(printed[-1] == f"PASS: {values['product']}-admin completed", "no PASS line")


def check_runtime_missing_credential(output, values):
    """Before the credentials are delivered, the gateway's install stops on them."""
    require(
        any("ERROR:" in line and "credentials/web" in line for line in lines(output)),
        "the stop does not name the missing web credentials",
    )
    require(
        "deploy.sh install stopped; do what the ERROR above says. If it names no other command, run the same command again"
        in output,
        "the runtime command did not stop at the install",
    )
    require(f"PASS: {values['product']} completed" not in output, "the run passed")


def check_credentials(output, values, files, repeat=False):
    """Every delivered file reported (copied, or kept on a repeat), contents never."""
    for path in files:
        expected = f"[OK] incoming/{path}" + (" is already there" if repeat else "")
        require(expected in lines(output), f"no line for {path}")
    require(
        f"[OK] credentials are in /var/lib/{values['product']}/incoming for "
        f"{values['account']}" in lines(output),
        "no line naming where the credentials are",
    )
    require(
        "PRIVATE KEY" not in output and "BEGIN " not in output,
        "credential content printed",
    )


def check_credentials_only(output, values, files, repeat):
    """A delivery of credentials only: they are handed over, nothing is installed,
    checked or prepared."""
    check_credentials(output, values, files, repeat)
    printed = lines(output)
    require(not any(line.startswith(("[OK] installed", "[OK] removed", "[OK] next:",
                                     "[OK] preflight", "HOST-PHASE:"))
                    for line in printed),
            "a credentials-only delivery installed, removed, checked or prepared")  # fmt: skip
    require(printed[-1] == f"PASS: {values['product']}-admin completed", "no PASS line")


def check_runtime(
    output, values, installed, status, asked=False, uninstalled="", builds=None
):
    """<product>: the components installed now, status complete, PASS; prompts only first.

    installed: {component: version} this run installs; status: every
    component and version the final status table must show, active and
    installed, and nothing else. uninstalled: the component the line after
    the table must name; without one there must be no such line.
    """
    printed = lines(output)
    build = dict.fromkeys({*installed, *status}, BUILD) | (builds or {})
    installs = {component: f"[OK] {component} {version} build {build[component]} installed"
                for component, version in installed.items()}  # fmt: skip
    for component, line in installs.items():
        require(
            line in printed, f"{component} {installed[component]} was not installed"
        )
    others = [line for line in printed
              if re.fullmatch(r"\[OK\] [a-z0-9-]+ \S+ build [0-9]+ installed", line)
              and line not in installs.values()]  # fmt: skip
    require(not others, "other components were installed: " + ", ".join(others))
    pending = [line for line in printed if line.startswith("Pending:")]
    require(pending == ["Pending: none"], "status shows pending work")
    header = "COMPONENT VERSION BUILD UNIT STATE INSTALLATION"
    require(header in printed, "no status table")
    rows = printed[printed.index(header) + 1 :]
    product = f"Product: {values['product']}"
    require(product in rows, "the status table names no or another product")
    rows = rows[: rows.index(product)]
    named = [row for row in rows if row.startswith("Uninstalled: ")]
    require(named == ([f"Uninstalled: {uninstalled}"] if uninstalled else []),
            "uninstalled components: " + ("; ".join(named) or "none"))  # fmt: skip
    rows = [row for row in rows if row not in named]
    expected = sorted(
        f"{component} {version} {build[component]} {values['product']}-{component}.service "
        "active installed"
        for component, version in status.items()
    )
    require(sorted(rows) == expected, "status rows: " + "; ".join(rows))
    require(("Public address" in output) == asked, "the prompts were not as expected")
    require(printed[-1] == f"PASS: {values['product']} completed", "no PASS line")


def check_admin_upgrade(output, values, new, old):
    printed = lines(output)
    require(
        f"[OK] installed {release(values, 'help', new)}" in printed,
        f"help {new} was not installed",
    )
    require(
        f"[OK] {release(values, 'help', old)} kept: help {old} build {BUILD} is the "
        "installed version" in printed,
        f"help {old} was not kept as the installed version",
    )


def check_tools_upgrade(output, values, version, releases):
    """The newer tools installed and started first; the same command then
    installs releases (package names) after its new preflight and completes."""
    printed = lines(output)
    started = f"[OK] installed {values['product']}-tools {version}; starting it"
    require(started in printed, f"the tools were not upgraded to {version}")
    before, after = (
        printed[: printed.index(started)],
        printed[printed.index(started) + 1 :],
    )
    require(not any(line.startswith("[OK] installed ") for line in before),
            "a release was installed before the tools")  # fmt: skip
    # The started tools run the installation again from its preflight.
    require(
        "[OK] preflight" in after, "the started tools did not continue the installation"
    )
    after = after[after.index("[OK] preflight") + 1 :]
    for name in releases:
        require(f"[OK] installed {name}" in after,
                f"{name} was not installed by the started tools")  # fmt: skip
    require(printed[-1] == f"PASS: {values['product']}-admin completed", "no PASS line")


def check_admin_retire(output, values, old):
    require(
        f"[OK] removed {release(values, 'help', old)}, which {values['account']} no longer uses"
        in lines(output),
        f"help {old} was not removed",
    )


def check_admin_remove(output, values, component, version):
    """--remove: exactly the component's one release, then the end of the command."""
    printed = lines(output)
    removed = [line for line in printed if line.startswith("[OK] removed ")]
    require(removed == [f"[OK] removed {release(values, component, version)}"],
            f"not exactly {component} was removed: " + "; ".join(removed))  # fmt: skip
    require(printed[-1] == f"PASS: {values['product']}-admin completed", "no PASS line")


def check_tools_version(output, values, version):
    """rpm -q names exactly one tools package, the delivered version (the repair row)."""
    require(
        [line for line in lines(output) if line]
        == [f"{values['product']}-tools-{version}-1.noarch"],
        "rpm -q does not name the delivered tools version",
    )


def journal_entry(line, values):
    """ "<subject>: <result>" of one journal line, or None when it is not known.

    The subjects are the commands of the tools, prepare-host.sh and deploy.sh
    with this scenario's own values, and the results the ones they write. The
    rest of the line (time, host, process) is left out.
    """
    product, component = re.escape(values["product"]), "(platform|help)"
    delivery = rf"{COMPONENT_VERSION} build [0-9]+"
    # The mounted medium, or the lab's directory with another credential.
    lab = r"/[A-Za-z0-9/._-]+/podman-offline-acceptance/[A-Za-z0-9._-]+/other-medium"
    directory = f"({re.escape(values['delivery'])}|{lab})"
    environment = "( --environment prod1)?"
    options = rf"( \(bundle {delivery}\))?( --delete-data)?{environment}"
    subject = "|".join((
        f"{product}-admin ({directory}|--remove {component})",
        f"{product}{environment}( {component})?( --uninstall {component})?( --delete-data)?",
        f"prepare-host --user {re.escape(values['account'])} --port {values['port']}",
        f"(init-layout|init-config|install|uninstall)( {component})?{options}",
    ))  # fmt: skip
    result = (
        f"started|completed(; removed {delivery})?"
        r"|failed( \(exit [0-9]+\))?|interrupted"
    )
    match = re.fullmatch(
        rf"[A-Z][a-z]{{2}} [ 0-9][0-9] [0-9:]{{8}} [A-Za-z0-9.-]+ {product}(\[[0-9]+\])?: "
        rf"(?P<entry>({subject}): ({result}))",
        line,
    )
    return match.group("entry") if match else None


def check_journal(output, values):
    """The shareable journal lines: only start and result records, the admin's both.

    Anything else under the product's tag fails without being shown.
    """
    printed = [line for line in lines(output) if line and not line.startswith("-- ")]
    entries = [
        entry for entry in (journal_entry(line, values) for line in printed) if entry
    ]
    require(
        entries and len(entries) == len(printed),
        "unexpected journal content (not shown)",
    )
    admin = [entry.rsplit(": ", 1)[1] for entry in entries
             if entry.startswith(values["product"] + "-admin ")]  # fmt: skip
    require("started" in admin, "no start record of the admin command")
    require("completed" in admin, "no result record of the admin command")


# The scenario -----------------------------------------------------------


SSH_OPTIONS = ["-o", "BatchMode=yes", "-o", "StrictHostKeyChecking=yes",
               "-o", "IdentitiesOnly=yes", "-o", "ConnectTimeout=8"]  # fmt: skip


def runtime_login(run, values):
    """Lab infrastructure: a lab-only SSH key for the runtime user's real login.

    The account itself is the declared prerequisite (created by the baseline,
    as the account administrator would); no product state is created here.
    """
    key = run.private / "runtime-key"
    if not key.exists():  # a scenario that resets PROD installs the same key again
        run.command(["ssh-keygen", "-q", "-t", "ed25519", "-N", "", "-f", key])
    public = Path(str(key) + ".pub").read_text().strip()
    run.ssh(
        "PROD",
        "sudo -n -H -u " + shlex.quote(values["account"]) + " bash -c "
        + shlex.quote('umask 077; mkdir -p "$HOME/.ssh"; cat >> "$HOME/.ssh/authorized_keys"')
        + " <<'LAB_PUBLIC_KEY'\n" + public + "\nLAB_PUBLIC_KEY\n",
    )  # fmt: skip
    run.operator_ssh = (
        ["ssh"] + SSH_OPTIONS + ["-i", str(key), values["account"] + "@" + values["ip"]]
    )
    # The laptop's ssh configuration for scp: the server's name, this key.
    config = run.private / "laptop-ssh-config"
    config.write_text(
        f"Host {values['host']}\n  HostName {values['ip']}\n  User {values['account']}\n"
        f"  IdentityFile {key}\n  IdentitiesOnly yes\n  BatchMode yes\n"
        "  StrictHostKeyChecking yes\n  ConnectTimeout 8\n"
    )
    run.write("runtime login key installed for " + values["account"] + "\n")


def laptop_step(run, step, values, directory):
    """Run a manual line on the controller as the runtime user's laptop, in directory."""
    line = command(step, values)
    script = (
        "set -e\ncd " + shlex.quote(str(directory)) + "\n"
        + "scp() { command scp -F " + shlex.quote(str(run.private / "laptop-ssh-config"))
        + " -o UserKnownHostsFile=" + shlex.quote(str(Path.home() / ".ssh/known_hosts"))
        + " -o HostKeyAlias=" + shlex.quote(values["ip"]) + ' "$@"; }\n'
        + line + "\n"
    )  # fmt: skip
    run.write("# manual step " + step + " on the laptop: " + line + "\n")
    return run.command(["bash", "-c", script])


def probe_removal(run, values, component, answer, pods):
    """removal_probe.py on PROD: how --remove asks the account, answer expected.

    pods: the pods the runtime user's login must see in the product's storage.
    """
    code = removal_probe.storage_code(values["product"])
    login = run.command(
        [*run.operator_ssh, "/usr/bin/python3 -E -s -B -c " + shlex.quote(code)]
    ).strip()
    storage = f"/var/lib/{values['product']}/storage/containers/storage"
    require(login == " ".join([storage, *pods]),
            f"the runtime login sees {login!r}")  # fmt: skip
    arguments = [values["product"], component, answer, login]
    run.ssh(
        "PROD",
        "sudo -n python3 -I -B - " + " ".join(map(shlex.quote, arguments))
        + " <<'REMOVAL_PROBE'\n" + Path(removal_probe.__file__).read_text()
        + "\nREMOVAL_PROBE\n",
    )  # fmt: skip


# Delivery media. Each delivery reaches PROD as an ISO image that the lab
# mounts at /mnt read-only with noexec, nosuid and nodev, so nothing on it can
# be executed; the manual's own mount line (a device) is substituted, its
# umount line runs.
MOUNT = "/mnt"


def tools_versions(current):
    """(older, newer) tools versions around tools/VERSION, for test packages."""
    match = re.fullmatch(r"(\d+)\.(\d+)\.(\d+)", current)
    if not match or int(match[3]) == 0:
        raise ValueError(f"tools/VERSION {current!r} must be X.Y.Z with Z > 0")
    major, minor, patch = match[1], match[2], int(match[3])
    return f"{major}.{minor}.{patch - 1}", f"{major}.{minor}.{patch + 1}"


def tools_fixtures_script(base, product, versions, target):
    """Tools RPMs that differ from the delivered one only in tools/VERSION.

    Built on DEV in clones of the run's checkout; the RPMs go to base/target.
    """
    return f"""set -euo pipefail
base={shlex.quote(base)}
mkdir -p "$base"/{shlex.quote(target)}
for version in {" ".join(versions)}; do
    tree="$base/tools-$version"
    rm -rf "$tree"
    git clone -q "$base/src" "$tree"
    printf '%s\\n' "$version" > "$tree/tools/VERSION"
    (cd "$tree" && ./build-bundle.sh --tools)
    cp "$tree/dist/rpm/{product}-tools-$version-1.noarch.rpm" "$base"/{shlex.quote(target)}/
done
ls -l "$base"/{shlex.quote(target)}
"""


def image_script(base, name, sources):
    """The ISO image base/media/<name>.iso of sources (paths below base).

    A source that gets another name on the medium is a (path, name) pair.

    Root-owned on the medium; the RPMs readable by every account, the
    credential folders and files private. The image file itself holds the
    private key, so it is private to the lab account (IMAGE line). Prints one
    CONTENT line per entry: its path and type (find %y).
    """
    # Unquoted: a source may end in a glob; the harness builds them from
    # product names and versions, which hold no spaces.
    pairs = [(s, "") if isinstance(s, str) else s for s in sources]
    copies = "".join(f'cp -R -- "$base"/{path} "$root/{to}"\n' for path, to in pairs)
    return f"""set -euo pipefail
base={shlex.quote(base)}
root="$base/media/{name}"
install -d -m 0700 "$base/media"
rm -rf "$root" "$root.iso"
mkdir -p "$root"
{copies}chmod 0755 "$root"
find "$root" -mindepth 1 -type d -exec chmod 0700 {{}} +
find "$root" -mindepth 1 -type f -exec chmod 0600 {{}} +
find "$root" -maxdepth 1 -type f -name '*.rpm' -exec chmod 0644 {{}} +
# DEV is rolled back before every run, so the image writer is installed
# here instead of in its snapshot.
sudo -n dnf -y -q install xorriso || {{
    echo "FAIL: dnf could not install xorriso on DEV; DEV needs its OL9 package repositories"
    exit 1
}}
# -R: Rock Ridge keeps names, case and modes; owned by root as on a written medium.
xorriso -as mkisofs -quiet -R -uid 0 -gid 0 -V {name.upper().replace("-", "_")} -o "$root.iso" "$root"
chmod 0600 "$root.iso"
echo "IMAGE $(stat -c %a "$root.iso")"
(cd "$root" && find . -mindepth 1 -printf 'CONTENT %P %y\\n' | LC_ALL=C sort)
"""


def copy_script(base, name, directory):
    """Put the delivery of base/media/<name>.iso in directory, as files an
    administrator copied to the server: a new directory only they can open.

    The image is mounted only for the copy. Prints one ENTRY line per entry.
    """
    return f"""set -euo pipefail
image="$HOME"/{shlex.quote(base)}/media/{name}.iso
target="$HOME"/{shlex.quote(directory)}
source=$(mktemp -d)
mkdir -m 0700 "$target"
sudo -n mount -o loop,ro,noexec,nosuid,nodev -t iso9660 "$image" "$source"
sudo -n cp -r "$source/." "$target/"
sudo -n umount "$source"
rmdir "$source"
sudo -n chown -R "$(id -u):$(id -g)" "$target"
chmod 0700 "$target"
(cd "$target" && find . -mindepth 1 -printf 'ENTRY %P %y\\n' | LC_ALL=C sort)
"""


def check_copy(output, content):
    """The copied directory holds exactly the image's content (path: type)."""
    entries = [line.split()[1:] for line in lines(output) if line.startswith("ENTRY ")]
    require(dict(entries) == content, "the copy holds " + ", ".join(map(str, entries)))


# A repository nobody can read, enabled and required, and no cached metadata: a dnf
# that asked for any repository would fail.
UNREADABLE_REPOSITORY = """set -euo pipefail
sudo -n tee /etc/yum.repos.d/lab-unreadable.repo >/dev/null <<'REPOSITORY'
[lab-unreadable]
name=Unreadable lab repository
baseurl=file:///nonexistent/lab-repository/
enabled=1
gpgcheck=0
skip_if_unavailable=0
REPOSITORY
sudo -n dnf -q clean all
enabled=$(LC_ALL=C sudo -n dnf -q repolist --enabled)
grep -q '^lab-unreadable ' <<< "$enabled" || {
    echo "FAIL: the lab repository is not enabled"
    exit 1
}
status=0
output=$(LC_ALL=C sudo -n dnf --disablerepo='*' --enablerepo=lab-unreadable makecache 2>&1) || status=$?
printf '%s\n' "$output" | sed 's/^/| /'
# dnf must have looked for this repository's metadata, and at its path.
if [[ $status == 0 || $output != *"Failed to download metadata for repo 'lab-unreadable'"* \
    || $output != *file:///nonexistent/lab-repository/* ]]; then
    echo "FAIL: dnf (exit $status) did not stop on the lab repository's missing metadata"
    exit 1
fi
echo "PASS: an enabled repository cannot be read"
"""


PACKAGES = "rpm -qa --queryformat '%{NAME}-%{VERSION}-%{RELEASE}.%{ARCH}\\n'"


def check_only_tools(before, after, product, version):
    """The tools are the only change to every package (PACKAGES) of the host."""
    before, after = (Counter(filter(None, lines(text))) for text in (before, after))
    require(before, "no package list from before the command")
    added, removed = after - before, before - after
    require(added == {f"{product}-tools-{version}-1.noarch": 1} and not removed,
            f"added: {sorted(added.elements())}; removed: {sorted(removed.elements())}")  # fmt: skip


def image_content(output):
    """{path: find %y type} of the entries an image_script run printed."""
    require("IMAGE 600" in lines(output), "the image file is not private (600)")
    return dict(
        line.split()[1:] for line in lines(output) if line.startswith("CONTENT ")
    )


def insert_script(base, name):
    """Mount base/media/<name>.iso at MOUNT; print the mount and every entry."""
    return f"""set -euo pipefail
if mountpoint -q {MOUNT}; then
    echo "FAIL: {MOUNT} is still mounted; the manual's umount did not remove the last medium"
    exit 1
fi
image="$HOME"/{shlex.quote(base)}/media/{name}.iso
echo "IMAGE $(stat -c %a "$image")"
sudo -n mount -o loop,ro,noexec,nosuid,nodev -t iso9660 "$image" {MOUNT}
echo "MOUNT $(findmnt -n -o FSTYPE,OPTIONS {MOUNT})"
sudo -n find {MOUNT} -printf 'ENTRY %P %u %m %y\\n' | LC_ALL=C sort
"""


def check_medium(output, content):
    """The image is private and mounted restricted; it holds content (path: type),
    with the modes image_script set."""
    require("IMAGE 600" in lines(output), "the image file on PROD is not private (600)")
    mounts = [line.split()[1:] for line in lines(output) if line.startswith("MOUNT ")]
    require(len(mounts) == 1 and len(mounts[0]) == 2, "no mount line")
    fstype, options = mounts[0]
    require(fstype == "iso9660", f"{MOUNT} is {fstype}, not iso9660")
    for option in ("ro", "noexec", "nosuid", "nodev"):
        require(option in options.split(","), f"{MOUNT} lacks {option}")
    entries = {}
    for line in lines(output):
        if line.startswith("ENTRY "):
            fields = line.split()
            # The mount point itself has an empty relative path.
            path, user, mode, kind = (
                ([""] + fields[1:]) if len(fields) == 4 else fields[1:]
            )
            entries[path] = (user, mode, kind)
    require(entries.pop("", None) == ("root", "755", "d"), f"{MOUNT} is not root 755")
    require(
        {path: kind for path, (_, _, kind) in entries.items()} == content,
        "the medium holds "
        + ", ".join(f"{p} ({k})" for p, (_, _, k) in sorted(entries.items())),
    )
    for path, (user, mode, kind) in entries.items():
        public = "/" not in path and path.endswith(".rpm")
        expected = "644" if public else "700" if kind == "d" else "600"
        require(user == "root" and mode == expected,
                f"{path} is {user} {mode}, expected root {expected}")  # fmt: skip


def execute(run, strict=False):
    """The --rpm-manual scenario, on fapolicyd P1 or, strict, P2."""
    product = run.product
    old = demo_version("help")
    major, minor, patch = old.split(".")
    new = f"{major}.{minor}.{int(patch) + 1}"
    platform = demo_version("platform")
    first = {"platform": platform, "help": old}  # installed before the upgrade
    upgraded = {"platform": platform, "help": new}
    base = "podman-offline-acceptance/" + run.id
    values = {
        "delivery": MOUNT,
        "account": product[:27] + "-ops",  # as remote.sh: not named after the product
        "host": run.cfg["PROD_HOST"],
        "ip": run.cfg["PROD_IP"],
        "port": run.cfg["HTTPS_PORT"],
        "product": product,
    }
    tools = (ROOT / "tools/VERSION").read_text().strip()
    # The first delivery carries older tools, so the upgrade delivery's
    # tools (this checkout's) upgrade them through the admin command.
    older_tools = tools_versions(tools)[0]
    credentials = [
        "platform/credentials/web/web.crt",
        "platform/credentials/web/web.key",
    ]
    run.meta.update(
        rpm_manual=True, strict_fapolicyd=strict, strict_umask="0077",
        help_versions=[old, new], tools_versions=[older_tools, tools],
    )  # fmt: skip
    port_answer = "" if values["port"] == "8443" else values["port"]
    origin = f"https://{values['host']}:{values['port']}"

    def admin(
        name, check=None, answers=(), expect=0, step="admin", fill=None, directory=""
    ):
        def action():
            output = run_step(
                run,
                step,
                values,
                answers,
                expect=expect,
                fill=fill,
                directory=directory,
            )
            if check:
                check(output)

        run.step(name, action)

    def runtime(
        name,
        check=None,
        answers=(),
        expect=0,
        stop="",
        component=None,
        step="runtime",
        fill=None,
    ):
        def action():
            output = run_step(run, step, values, answers, stop, expect, component, fill)
            if check:
                check(output)

        run.step(name, action)

    for action in ("build-images", "pull-images"):
        run.step("03-" + action, lambda a=action: run.guest("DEV", a))
    run.step("04-bundle", lambda: run.guest("DEV", "bundle"))
    run.step("04-rpms", lambda: run.guest("DEV", "rpms"))
    run.step("04-medium", lambda: run.guest("DEV", "admin-medium"))
    run.step("04-older-tools", lambda: run.ssh("DEV", tools_fixtures_script(
        base, product, [older_tools], "tools-fixtures")))  # fmt: skip

    def rpm_file(component, version):
        rpm_version = version.replace("-", "~")
        return (
            f"{product}-{component}-{version}-{BUILD}-{rpm_version}-{BUILD}.noarch.rpm"
        )

    # Two first installations: on P1 the first delivery holds the RPMs and the
    # platform credentials, so one command installs, prepares the host and
    # hands them over. On P2 the credentials come later on a medium of their
    # own, and the runtime command stops on them first.
    apart = strict
    tools_rpm = product + "-tools.rpm"
    strict_policy = (ROOT / "acceptance/fapolicyd-strict.sh").read_text()
    media = {
        "first": [rpm_source(f"src/dist/delivery/{rpm_file(c, v)}") for c, v in first.items()]
        + [(f"tools-fixtures/{product}-tools-{older_tools}-1.noarch.rpm", tools_rpm)]
        + ([] if apart else ["medium/platform"]),
        "credentials": ["medium/platform"],
        "help-upgrade": [rpm_source(f"src/dist/release-help-{new}-{BUILD}/{rpm_file('help', new)}"),
                         (f"src/dist/rpm/{product}-tools-{tools}-1.noarch.rpm", tools_rpm)],
        "platform-other": [rpm_source(f"other-platform/dist/rpm/{rpm_file('platform', platform)}")],
    }  # fmt: skip
    # Everything a new server needs in one delivery, on both profiles.
    media["complete"] = [*media["first"], *(["medium/platform"] if apart else [])]
    # What each medium must hold, from the declared delivery: the RPM files
    # (exactly one tools RPM where there are RPMs) and the credential tree.
    medium_credentials = {"platform": "d", "platform/credentials": "d",
                          "platform/credentials/web": "d"} | dict.fromkeys(credentials, "f")  # fmt: skip

    def rpms(*names):
        return dict.fromkeys(names, "f")

    declared = {
        "first": rpms(*(rpm_file(c, v) for c, v in first.items()),
                      tools_rpm)
        | ({} if apart else medium_credentials),
        "credentials": medium_credentials,
        "help-upgrade": rpms(rpm_file("help", new), tools_rpm),
        "platform-other": rpms(rpm_file("platform", platform)),
    }  # fmt: skip
    declared["complete"] = declared["first"] | medium_credentials
    content = {}

    def image(step, name):
        """Write the image on DEV; it must hold exactly the declared delivery."""

        def action():
            content[name] = image_content(
                run.ssh("DEV", image_script(base, name, media[name]))
            )
            require(content[name] == declared[name],
                    f"the {name} image holds {sorted(content[name])}")  # fmt: skip

        run.step(step, action)

    def insert(step, name):
        run.step(step, lambda: check_medium(run.ssh("PROD", insert_script(base, name)),
                                            content[name]))  # fmt: skip

    image("04-image-first", "first")
    image("04-image-credentials", "credentials")
    image("04-image-complete", "complete")
    run.step("05-transfer-first", lambda: run.transfer_image("first"))
    run.step("05-transfer-credentials", lambda: run.transfer_image("credentials"))
    run.step("05-transfer-medium", run.transfer_medium)
    # Lab infrastructure: strict umask for the SSH sessions and user manager.
    # The fixed matrix keeps the original VM settings.
    run.step("05-strict-umask", lambda: run.guest("PROD", "rpm-strict-umask"))
    if strict:
        # Lab infrastructure: the strict P2 fapolicyd policy, applied after the reset.
        run.step("06-fapolicyd-p2", lambda: run.command(
            ["ssh"] + SSH_OPTIONS + [run.host("PROD"), "sudo -n bash -s"], strict_policy))  # fmt: skip
    insert("06-insert-first", "first")

    # Neither the tools nor their command are there before the first line.
    def no_tools(name, directory=""):
        admin(name, lambda out: require(
                  f"package {product}-tools is not installed" in lines(out),
                  "the server is not without tools"),
              expect=1, step="tools-version", directory=directory)  # fmt: skip

    def first_tools(prefix, step, directory=""):
        """The first command, whose only change to the host's packages is the tools."""
        packages = {}
        run.step(prefix + "-packages-before",
                 lambda: packages.update(before=run.ssh("PROD", PACKAGES)))  # fmt: skip
        # Step 2 of the manual; dnf asks before it installs.
        admin(prefix + "-manual-tools",
              lambda out: require("Complete!" in out, "dnf did not complete"),
              answers=[("Is this ok", "y")], step=step, directory=directory)  # fmt: skip
        run.step(prefix + "-only-tools", lambda: check_only_tools(
            packages["before"], run.ssh("PROD", PACKAGES), product, older_tools))  # fmt: skip

    no_tools("06-manual-tools-absent")
    # A new server: the admin command of step 3 is not there yet, the stop
    # that sends the operator to step 2.
    admin("06-manual-admin-no-tools",
          lambda out: require(f"sudo: {values['product']}-admin: command not found" in out,
                              "not the documented stop of a server without tools"),
          expect=1)  # fmt: skip
    first_tools("06", "tools")
    # The runtime account is missing: the documented stop, then its remedy.
    admin("06-manual-admin-no-account",
          lambda out: check_preflight_stop(out, values["account"]),
          answers=[("Runtime account", values["account"]), ("HTTPS port", port_answer)],
          expect=1)  # fmt: skip
    run.step("06-nothing-changed", lambda: run.guest("PROD", "rpm-nothing-changed"))
    run.step("06-account-created", lambda: run.guest("PROD", "admin-baseline"))
    run.step("06-runtime-login-key", lambda: runtime_login(run, values))
    run.step("06-runtime-umask", lambda: require(
        run.command(run.operator_ssh + ["umask"]).strip() == "0077",
        "the runtime account's SSH login has no umask 0077"))  # fmt: skip

    # The same first command with only the port in the way: another stop, no change.
    run.step("06-port-taken", lambda: run.guest("PROD", "port-taken"))
    admin("06-manual-admin-port-taken",
          lambda out: check_port_stop(out, values),
          answers=[("Runtime account", values["account"]), ("HTTPS port", port_answer)],
          expect=1)  # fmt: skip
    run.step(
        "06-port-changed-nothing", lambda: run.guest("PROD", "rpm-nothing-changed")
    )
    run.step("06-port-released", lambda: run.guest("PROD", "port-released"))

    def handed_over(out, repeat=False):
        if not apart:
            check_credentials(out, values, credentials, repeat)

    admin("06-manual-admin",
          lambda out: (check_admin_first(out, values, first), handed_over(out)),
          answers=[("Runtime account", values["account"]), ("HTTPS port", port_answer)])  # fmt: skip
    if not apart:
        # Criterion: the first admin command alone handed the credentials over.
        run.step("06-credentials-handed-over",
                 lambda: run.guest("PROD", "rpm-credentials-check"))  # fmt: skip
    run.step("06-host-prepared", lambda: run.guest("PROD", "rpm-host-check"))
    run.step("06-release-protection",
             lambda: run.guest("PROD", "rpm-release-protection", bundle="platform"))  # fmt: skip
    # A host prepared by older tools: the repeat repairs /etc/<product>.
    run.step("06-etc-root-only", lambda: run.guest("PROD", "rpm-etc-root-only"))
    admin("06-manual-admin-repeat",
          lambda out: (check_admin_repeat(out, values, first), handed_over(out, True)))  # fmt: skip
    run.step("06-host-repaired", lambda: run.guest("PROD", "rpm-host-check"))
    # A program on an address the product does not use is no obstacle.
    run.step("06-loopback-taken", lambda: run.guest("PROD", "port-taken-loopback"))
    admin("06-manual-admin-loopback-taken",
          lambda out: (check_admin_repeat(out, values, first), check_port_warning(out, values)))  # fmt: skip
    run.step("06-loopback-released", lambda: run.guest("PROD", "port-released"))
    run.step("06-erase-guard", lambda: run.guest("PROD", "admin-erase-guard"))
    if apart:
        # The runtime user before the credentials arrive: the documented stop.
        runtime("07-manual-runtime-no-credentials",
                lambda out: check_runtime_missing_credential(out, values),
                answers=[("Public address", origin), ("IP address", values["ip"])], expect=1)  # fmt: skip
    # Step 4: the first medium is removed; then a medium of credentials only.
    admin("07-manual-umount-first", step="umount")
    insert("07-insert-credentials", "credentials")
    # Handed over (on P1 again, so they are already there), nothing
    # installed, removed or prepared.
    admin("07-manual-admin-credentials-only",
          lambda out: check_credentials_only(out, values, credentials, repeat=not apart))  # fmt: skip
    admin("07-manual-admin-credentials-only-repeat",
          lambda out: check_credentials_only(out, values, credentials, repeat=True))  # fmt: skip
    # Another medium whose key differs: the documented stop, nothing copied.
    run.step("07-other-medium", lambda: run.guest("PROD", "rpm-other-medium"))
    other = dict(values, delivery="$HOME/" + base + "/other-medium")

    def refused(out):
        require(
            "already exist with other content; nothing was copied" in out,
            "a different credential was not refused",
        )
        require("other-medium-sentinel-5e1f" not in out, "credential content printed")  # fmt: skip
        require(
            f"PASS: {values['product']}-admin completed" not in out,
            "the refusal passed",
        )

    run.step("07-manual-admin-credentials-other",
             lambda: refused(run_step(run, "admin", other, expect=1)))  # fmt: skip
    run.step(
        "07-credentials-delivered", lambda: run.guest("PROD", "rpm-credentials-check")
    )
    admin("07-manual-umount-credentials", step="umount")
    # On P1 this is the runtime user's first command, which asks the questions.
    questions = (
        [] if apart else [("Public address", origin), ("IP address", values["ip"])]
    )
    runtime("07-manual-runtime",
            lambda out: check_runtime(out, values, {"platform": platform, "help": old}, first,
                                      asked=not apart),
            answers=questions)  # fmt: skip
    run.step("07-runtime-installed", lambda: run.guest("PROD", "rpm-runtime-check"))
    run.step("07-umask", lambda: run.guest("PROD", "rpm-umask-check"))
    runtime(
        "07-manual-runtime-repeat", lambda out: check_runtime(out, values, {}, first)
    )
    run.step("07-nothing-restarted", lambda: run.guest("PROD", "rpm-no-restart"))
    runtime("07-manual-runtime-help", lambda out: check_runtime(out, values, {"help": old}, first),
            component="help")  # fmt: skip
    run.step("07-help-restarted-only", lambda: run.guest("PROD", "rpm-reinstall-check"))
    # The scp alternative: the installed platform's certificate was lost and is
    # delivered again. Plain myproduct says it waits; myproduct platform takes it.
    lost = shlex.quote(f"/var/lib/{product}/state/platform/credentials/web/web.crt")
    run.step("08-certificate-lost", lambda: run.ssh(
        "PROD", f"sudo -n -H -u {shlex.quote(values['account'])} rm {lost}"))  # fmt: skip
    run.step("08-manual-credentials-scp",
             lambda: laptop_step(run, "credentials-scp", values, run.private / "medium"))  # fmt: skip
    waiting = (f"/var/lib/{product}/incoming/platform holds delivered files that platform "
               f"does not use yet; run {product} platform")  # fmt: skip
    runtime("08-manual-runtime-waiting",
            lambda out: (check_runtime(out, values, {}, first), require(waiting in out, "no warning")))  # fmt: skip

    def taken(out):
        delivered = [
            p for p in (run.private / "medium/platform").rglob("*") if p.is_file()
        ]
        check_runtime(out, values, {"platform": platform}, first)
        require(f"[OK] platform: {len(delivered)} delivered credential file(s) in "
                f"/var/lib/{product}/state/platform" in lines(out),
                "the delivered files were not taken")  # fmt: skip

    runtime("08-manual-runtime-platform", taken, component="platform")
    run.step("08-credentials-taken", lambda: run.guest("PROD", "rpm-before-upgrade"))
    # A new delivery on its own medium: the newer help release and this
    # checkout's tools, newer than the installed ones.
    run.step(
        "08-help-build",
        lambda: run.guest("DEV", "help-upgrade-bundle", new, bundle="help"),
    )
    run.step("08-help-rpm", lambda: run.guest("DEV", "release-rpm", new, bundle="help"))
    image("08-image-help-upgrade", "help-upgrade")
    on_upgrade = {"help": new}  # the release on that medium; platform stays installed
    run.step("08-transfer-upgrade", lambda: run.transfer_image("help-upgrade"))
    insert("09-insert-upgrade", "help-upgrade")
    # One command: the tools upgrade first, the new tools continue to PASS.
    admin(
        "09-manual-admin-upgrade",
        lambda out: (
            check_tools_upgrade(out, values, tools, [release(values, "help", new)]),
            check_admin_upgrade(out, values, new, old),
        ),
    )
    # The terminal closes once podman has loaded the new help image, before
    # the new version is completed; a fresh login then completes it.
    runtime("09-manual-runtime-interrupted", stop="[OK] Loaded image", expect=129)
    run.step("09-left-unfinished",
             lambda: run.guest("PROD", "rpm-interrupted-check", new, old_version=old))  # fmt: skip
    runtime("09-manual-runtime-resumed",
            lambda out: check_runtime(out, values, {"help": new}, upgraded))  # fmt: skip
    run.step(
        "09-upgraded",
        lambda: run.guest("PROD", "rpm-upgrade-check", new, old_version=old),
    )
    admin("09-manual-admin-retire", lambda out: check_admin_retire(out, values, old))
    run.step(
        "09-retired",
        lambda: run.guest("PROD", "rpm-retire-check", new, old_version=old),
    )
    admin("09-manual-admin-retire-repeat",
          lambda out: check_admin_repeat(out, values, on_upgrade))  # fmt: skip

    # The environment file (step 6), the environment form of step
    # 7, an uninstall (step 9), the documented stop, the removal of the
    # package, its delivery again and the reinstall.
    def environment_scp(text):
        """The operator's file in the laptop folder, then the manual's scp line."""
        environment = run.private / "environment"
        environment.mkdir(exist_ok=True)
        (environment / "prod1.yaml").write_text(text)
        return laptop_step(run, "environment-scp", values, environment)

    full = ("components:\n- platform\n- help\noverrides:\n  help:\n"
            "    ENVIRONMENT:\n      web:\n        LAB_SETTING: kept\n")  # fmt: skip
    # Step 9's edit: help's line and its part are gone, and with it overrides:.
    without_help = "components:\n- platform\n"
    run.step("09-manual-environment-scp", lambda: environment_scp(full))

    def checked_everywhere(out):
        check_runtime(out, values, {"help": new}, upgraded)
        for component in ("platform", "help"):
            require(f"[OK] {component} fits environment prod1" in lines(out),
                    component + " did not check the environment file")  # fmt: skip

    runtime("09-manual-runtime-environment", checked_everywhere,
            step="runtime-environment")  # fmt: skip
    run.step("09-override", lambda: run.guest("PROD", "rpm-override-check"))
    # Nothing is removed: how --remove would ask, with both components running.
    run.step("09-removal-probe", lambda: probe_removal(
        run, values, "help", "installed", ["help-web", "platform-proxy"]))  # fmt: skip
    run.step("09-before-uninstall", lambda: run.guest("PROD", "rpm-uninstall-before"))
    runtime("09-manual-uninstall",
            lambda out: require("[OK] Uninstalled help; shared network retained; "
                                "data preserved" in lines(out), "help was not uninstalled"),
            step="uninstall", fill={"<component>": "help"})  # fmt: skip
    stopped = (f"help was uninstalled but is in components: of /var/lib/{product}/state/"
               f"prod1.yaml; remove it there, or run {product} --environment prod1 help "
               "to install it again")  # fmt: skip
    runtime("09-manual-runtime-environment-uninstalled",
            lambda out: require(stopped in out, "the uninstalled help was not refused"),
            expect=1, step="runtime-environment")  # fmt: skip
    run.step("09-before-remove", lambda: run.guest("PROD", "rpm-remove-before", new))
    admin("09-manual-remove", lambda out: check_admin_remove(out, values, "help", new),
          step="remove", fill={"<component>": "help"})  # fmt: skip
    run.step("09-removed", lambda: run.guest("PROD", "rpm-remove-check", new))
    run.step("09-manual-environment-edited", lambda: environment_scp(without_help))
    runtime("09-manual-runtime-environment-edited",
            lambda out: check_runtime(out, values, {}, {"platform": platform},
                                      uninstalled="help"),
            step="runtime-environment")  # fmt: skip
    admin(
        "09-manual-admin-redeliver",
        lambda out: check_admin_first(out, values, on_upgrade),
    )
    run.step("09-manual-environment-restored", lambda: environment_scp(full))
    runtime("09-manual-runtime-environment-help",
            lambda out: check_runtime(out, values, {"help": new}, upgraded),
            step="runtime-environment", component="help")  # fmt: skip
    run.step("09-override-restored", lambda: run.guest("PROD", "rpm-override-check"))
    # Tools repair: damaged tools (fault injection), the documented repair.
    run.step("10-tools-damaged", lambda: run.guest("PROD", "rpm-tools-damage"))
    # The manual's symptom: a Python error instead of an ERROR: line.
    admin("10-manual-admin-broken",
          lambda out: require("ERROR:" not in out and "admin.py" in out
                              and "No such file or directory" in out,
                              "not the documented symptom of damaged tools"),
          expect=2)  # fmt: skip
    admin("10-manual-tools-version", lambda out: check_tools_version(out, values, tools),
          step="tools-version")  # fmt: skip
    # The file's name does not say its version; the manual compares these two.
    admin("10-manual-tools-file-version", lambda out: check_tools_version(out, values, tools),
          step="tools-file-version")  # fmt: skip
    admin("10-manual-tools-reinstall", lambda out: require("Complete!" in out, "no reinstall"),
          answers=[("Is this ok", "y")], step="tools-reinstall")  # fmt: skip
    admin("10-manual-admin-repaired",
          lambda out: check_admin_repeat(out, values, on_upgrade))  # fmt: skip
    run.step("10-tools-intact", lambda: run.guest("PROD", "rpm-tools-intact"))
    admin(
        "10-manual-help-journal",
        lambda out: check_journal(out, values),
        step="help-journal",
    )
    admin("10-manual-umount", step="umount")
    run.step("10-medium-removed", lambda: run.ssh("PROD", f"! mountpoint -q {MOUNT}"))

    # A replacement of platform under the installed version and build: refused,
    # then every component is uninstalled and removed, with a reboot during an
    # uninstall and one with nothing left to run, and the replacement installed.
    run.step("11-platform-other", lambda: run.guest("DEV", "rpm-other-platform"))
    image("11-image-platform-other", "platform-other")
    run.step("11-transfer-platform-other", lambda: run.transfer_image("platform-other"))
    insert("11-insert-platform-other", "platform-other")
    other_content = f"platform {platform} build {BUILD} is installed with other content"
    admin("11-manual-admin-other-content",
          lambda out: require(other_content in out, "the other content was not refused"),
          expect=1)  # fmt: skip
    admin("11-manual-umount-other", step="umount")
    # Before a reboot discards fapolicyd's own records.
    run.step("11-launch-audit", lambda: run.guest("PROD", "launch-audit-check"))
    # A boot where the account's units fail once, as when fapolicyd denies them.
    run.step("11-start-faults", lambda: run.guest("PROD", "rpm-start-faults"))
    run.step("11-reboot-faults", run.reboot)
    run.step("11-faults-journal", lambda: run.guest("PROD", "rpm-boot-journal"))
    run.step(
        "11-start-recovered", lambda: run.guest("PROD", "rpm-start-recovered", new)
    )
    run.step("11-start-limits", lambda: run.guest("PROD", "rpm-start-limits"))

    def uninstalled(component):
        return lambda out: require(
            f"[OK] Uninstalled {component}; shared network retained; data preserved"
            in lines(out), f"{component} was not uninstalled")  # fmt: skip

    # help is uninstalled with its data. A volume in use stops that; everything
    # else is refused until it is repeated.
    delete_data = {"<component>": "help --delete-data"}
    run.step("11-volumes", lambda: run.guest("PROD", "rpm-volumes", new))
    runtime("11-manual-delete-data-in-use",
            lambda out: require(
                "[OK] deleted volume help-data" in lines(out)
                and "help is stopped, but these volumes remain: help-old. " in out,
                "the volume in use was not named"),
            expect=1, step="uninstall", fill=delete_data)  # fmt: skip
    runtime("11-manual-runtime-deletion-unfinished",
            lambda out: require("The uninstall of help is unfinished" in out,
                                "the unfinished deletion was not named"), expect=1)  # fmt: skip
    admin("11-manual-remove-deletion-unfinished",
          lambda out: require("an operation of the runtime user is unfinished" in out,
                              "the unfinished deletion was not named"),
          expect=1, step="remove", fill={"<component>": "help"})  # fmt: skip
    run.step("11-volume-released", lambda: run.guest("PROD", "rpm-volume-released"))
    runtime("11-manual-delete-data-repeated",
            lambda out: require(
                "[OK] deleted volume help-old" in lines(out)
                and "[OK] Uninstalled help; shared network retained; data deleted" in lines(out)
                and lines(out)[-1] == f"PASS: {product} completed",
                "the deletion was not finished"),
            step="uninstall", fill=delete_data)  # fmt: skip
    run.step("11-data-deleted", lambda: run.guest("PROD", "rpm-data-deleted"))
    run.step("11-uninstall-interrupted",
             lambda: run.guest("PROD", "rpm-uninstall-interrupted"))  # fmt: skip
    run.step("11-reboot-unfinished", run.reboot)
    run.step("11-unfinished-journal", lambda: run.guest("PROD", "rpm-boot-journal"))
    # systemd starts the half uninstalled platform again.
    run.step("11-platform-started", lambda: run.guest("PROD", "wait-boot-service"))
    # An unfinished operation of any component stops --remove. Platform itself is
    # refused earlier: help's package requires it, also when help is uninstalled.
    admin("11-manual-remove-required",
          lambda out: require("platform is required by help, whose packages are still "
                              "installed" in out, "help's package was not named"),
          expect=1, step="remove", fill={"<component>": "platform"})  # fmt: skip
    admin("11-manual-remove-unfinished",
          lambda out: require("an operation of the runtime user is unfinished" in out,
                              "the unfinished uninstall was not named"),
          expect=1, step="remove", fill={"<component>": "help"})  # fmt: skip
    runtime("11-manual-uninstall-resumed", uninstalled("platform"),
            step="uninstall", fill={"<component>": "platform"})  # fmt: skip
    run.step("11-reboot-empty", run.reboot)
    run.step("11-empty-journal", lambda: run.guest("PROD", "rpm-boot-journal"))
    run.step("11-user-manager", lambda: run.guest("PROD", "rpm-user-manager"))
    # The first use of Podman after this boot, and nothing of the product runs.
    admin("11-manual-remove-help",
          lambda out: check_admin_remove(out, values, "help", new),
          step="remove", fill={"<component>": "help"})  # fmt: skip
    run.step("11-removal-probe",
             lambda: probe_removal(run, values, "platform", "uninstalled", []))  # fmt: skip
    admin("11-manual-remove-platform",
          lambda out: check_admin_remove(out, values, "platform", platform),
          step="remove", fill={"<component>": "platform"})  # fmt: skip
    run.step("11-only-tools", lambda: run.guest("PROD", "rpm-only-tools"))
    insert("11-insert-replacement", "platform-other")  # The reboot removed the mount.
    replacement = {"platform": platform}
    admin("11-manual-admin-replacement",
          lambda out: check_admin_first(out, values, replacement))  # fmt: skip
    runtime("11-manual-runtime-replacement",
            lambda out: check_runtime(out, values, replacement, replacement,
                                      uninstalled="help"),
            component="platform")  # fmt: skip
    run.step("11-replacement-runs", lambda: run.guest("PROD", "rpm-other-content"))
    admin("11-manual-umount-replacement", step="umount")

    # The same on a new server, from deliveries copied to it: the administrator
    # stands in the copy, whose path has a space, and types the manual's other form.
    # First the audit check every run ends with: the reset removes its evidence.
    run.step("12-prod-audit", lambda: run.guest("PROD", "audit-check"))
    run.step("12-reset-prod", lambda: run.reset("PROD"))
    run.step("12-isolate-prod", lambda: run.guest("PROD", "isolate"))
    run.step("12-strict-umask", lambda: run.guest("PROD", "rpm-strict-umask"))
    if strict:
        run.step("12-fapolicyd-p2", lambda: run.command(
            ["ssh"] + SSH_OPTIONS + [run.host("PROD"), "sudo -n bash -s"], strict_policy))  # fmt: skip
    run.step("12-account-created", lambda: run.guest("PROD", "admin-baseline"))
    run.step("12-runtime-login-key", lambda: runtime_login(run, values))
    run.step("12-unreadable-repository",
             lambda: run.ssh("PROD", UNREADABLE_REPOSITORY))  # fmt: skip

    def copied(step, name):
        """Transfer a delivery and copy it to a new directory; return that."""
        directory = f"{base}/copied {name}"
        run.step(step + "-transfer-" + name, lambda: run.transfer_image(name))
        run.step(step + "-copy-" + name, lambda: check_copy(
            run.ssh("PROD", copy_script(base, name, directory)), content[name]))  # fmt: skip
        return directory

    here = copied("12", "complete")
    no_tools("12-manual-tools-absent", directory=here)
    admin("12-manual-admin-no-tools",
          lambda out: require(f"sudo: {product}-admin: command not found" in out,
                              "not the documented stop of a server without tools"),
          expect=1, step="admin-copy", directory=here)  # fmt: skip
    first_tools("12", "tools-copy", here)
    admin("12-manual-admin",
          lambda out: (check_admin_first(out, values, first),
                       check_credentials(out, values, credentials)),
          answers=[("Runtime account", values["account"]), ("HTTPS port", port_answer)],
          step="admin-copy", directory=here)  # fmt: skip
    admin("12-manual-admin-repeat",
          lambda out: (check_admin_repeat(out, values, first),
                       check_credentials(out, values, credentials, repeat=True)),
          step="admin-copy", directory=here)  # fmt: skip
    runtime("12-manual-runtime",
            lambda out: check_runtime(out, values, {"platform": platform, "help": old}, first,
                                      asked=True),
            answers=[("Public address", origin), ("IP address", values["ip"])])  # fmt: skip
    run.step("12-umask", lambda: run.guest("PROD", "rpm-umask-check"))
    here = copied("13", "help-upgrade")
    # The tools restart themselves in the same directory, named by the dot.
    admin("13-manual-admin-upgrade",
          lambda out: (check_tools_upgrade(out, values, tools, [release(values, "help", new)]),
                       check_admin_upgrade(out, values, new, old)),
          step="admin-copy", directory=here)  # fmt: skip
    runtime("13-manual-runtime-upgrade",
            lambda out: check_runtime(out, values, {"help": new}, upgraded))  # fmt: skip
    run.step("13-tools-intact", lambda: run.guest("PROD", "rpm-tools-intact"))
    # The journal names the directory as it was typed.
    run.step("13-manual-help-journal", lambda: check_journal(
        run_step(run, "help-journal", dict(values, delivery=".")),
        dict(values, delivery=".")))  # fmt: skip
    run.finished = True
