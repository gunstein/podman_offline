"""Prepare a new server and two deliveries for a person who has only the manual.

The person works in a terminal that stands for their own laptop: the manual's ssh and scp
lines work there as they are printed. The run waits meanwhile, and checks the server after.
"""

import json
import shlex
import string
from pathlib import Path

import manual_run
import walkthrough
from manual_run import BUILD, MANUAL, ROOT, require
from upgrade_run import (
    CANDIDATE_BUILD,
    COMPONENTS,
    CREDENTIALS,
    INVENTORY,
    check_installed,
    check_inventory,
    credential_files,
    credentials_script,
    delivery_script,
    digest_script,
    digests,
    rpm_names,
)

FOLDERS = Path.home() / "podman-offline-trial"
FIXTURES = ROOT / "acceptance/fixtures"
FIRST, SECOND = "from-supplier", "from-supplier-2"


def next_delivery_script(base):
    """The same content as the first delivery, as the supplier's next build."""
    return f"""set -euo pipefail
cd {shlex.quote(base)}
git clone -q src next
cd next
./build-bundle.sh {" ".join(COMPONENTS)} --build {CANDIDATE_BUILD}
{digest_script("dist/delivery")}"""


def folders_script(base):
    """The two folders as the supplier sends them; credentials are only in the first."""
    return f"""set -euo pipefail
cd {shlex.quote(base)}
mkdir -m 700 {FIRST} {SECOND}
cp src/dist/delivery/*.rpm {FIRST}/
for component in {" ".join(CREDENTIALS)}; do cp -r "medium/$component" {FIRST}/; done
cp next/dist/delivery/*.rpm {SECOND}/
find {FIRST} {SECOND} -type f -printf 'FILE %p\\n' | LC_ALL=C sort
"""


def listed(output):
    """The paths in FILE lines."""
    return {line[5:] for line in manual_run.lines(output) if line.startswith("FILE ")}


def account_script(account):
    """The manual's prerequisite, and nothing else: the server's settings stay as found."""
    return f"sudo -n useradd --create-home --shell /bin/bash {shlex.quote(account)}\n"


# The administrator's files on PROD, without the laboratory's own.
HOME_FILES = """cd "$HOME"
find . -path ./podman-offline-acceptance -prune -o -type f -printf 'FILE %P\\n'
"""


def check_copies(output, delivered):
    """No file of a delivery is left in the administrator's home, whatever its folder."""
    left = sorted(
        path
        for path in listed(output)
        if any(("/" + path).endswith("/" + name) for name in delivered)
    )
    require(not left, "a copy of a delivery is left: " + ", ".join(left))


def write_folders(run, values):
    """The participant's laptop and the observer's papers. Returns their parent folder."""
    folder = FOLDERS / run.id
    folder.mkdir(parents=True, mode=0o700)
    # Known to the run before it exists: every end of the run deletes the laptop, which
    # holds the deliveries' private keys and the runtime user's login.
    laptop = run.handed_out = folder / "laptop"
    hidden = laptop / ".laboratory"
    hidden.mkdir(parents=True, mode=0o700)
    key = hidden / "runtime-key"
    key.touch(mode=0o600)
    key.write_bytes((run.private / "runtime-key").read_bytes())
    config = hidden / "ssh-config"
    # The name on the command line leads to the laboratory's address, for which the
    # controller already knows the host key.
    config.write_text(
        f"Match originalhost {values['host']} user {values['account']}\n"
        f'  IdentityFile "{key}"\n  IdentitiesOnly yes\n'
        f"Host {values['host']}\n  HostName {values['ip']}\n"
        f"  HostKeyAlias {values['ip']}\n"
        "  StrictHostKeyChecking yes\n  ConnectTimeout 8\n"
    )
    shell = hidden / "shell"
    shell.write_text(
        "unset HISTFILE\nPS1='laptop$ '\n"
        f"cd {shlex.quote(str(laptop))}\n"
        + "".join(
            f'{program}() {{ command {program} -F {shlex.quote(str(config))} "$@"; }}\n'
            for program in ("ssh", "scp")
        )
    )
    log = folder / "session.log"
    (folder / "terminal.sh").write_text(
        "#!/bin/bash\n# The participant's window. What it shows is added to session.log.\n"
        "exec script --quiet --flush --append --command "
        + shlex.quote(shlex.join(["bash", "--rcfile", str(shell), "-i"]))
        + f" {shlex.quote(str(log))}\n"
    )
    (folder / MANUAL.name).write_bytes(MANUAL.read_bytes())
    for source, name in (("tasks", "TASKS.md"), ("observation", "OBSERVATION.md")):
        text = string.Template((FIXTURES / f"trial-{source}.md").read_text())
        (folder / name).write_text(
            text.substitute(
                values,
                administrator=run.cfg["SSH_USER"],
                run=run.id,
                revision=run.revision,
            )
        )
    return folder


def try_app1(run, tried):
    """What a user of app1 would answer. The first time it works, both users get an item.

    tried gets the state from before the items: later checks compare with it.
    """
    if "state" in tried:
        return walkthrough.try_app1(run)
    unknown = (
        "NO ANSWER: the product is not completely installed, or the laboratory could not\n"
        "try app1. If the participant has seen PASS: myproduct completed, look in\n"
        "logs/08-trial.log. Otherwise answer: I cannot sign in yet."
    )
    try:
        # Before anything is written: an installation under way must not be disturbed.
        state = json.loads(run.guest("PROD", "upgrade-state", log_stdout=False))
        ready = {
            row["name"]
            for row in state["status"]["components"]
            if row["complete"] and row["state"] == "active"
        }
        if not {"platform", "identity", "app1"} <= ready:
            return unknown
        if "credentials" not in tried:
            run.guest("PROD", "upgrade-lab-ca")
            run.credentials()
            tried["credentials"] = True
    except (RuntimeError, ValueError, KeyError):
        return unknown
    try:
        run.guest("DEV", "app1-e2e")
        run.guest("DEV", "app1-markers-create")
    except RuntimeError:
        return "app1: signing in or using the to-do list did NOT work."
    tried["state"] = state
    return walkthrough.try_app1(run)


def wait(run, folder, tried):
    print(
        f"\nThe server is ready. In {folder}:\n"
        "  OBSERVATION.md          for you: read it first\n"
        "  TASKS.md                for the participant, with the printed manual\n"
        f"The participant's window: bash {shlex.quote(str(folder / 'terminal.sh'))}\n"
        "Leave this window open. When asked to try app1, type \"try\" and pass on the "
        "answer.",
        flush=True,
    )  # fmt: skip
    walkthrough.answer_until_done("participant", lambda: try_app1(run, tried))


def execute(run, scp):
    """The --trial scenario; scp is the controller's copy command."""
    product, base = run.product, "podman-offline-acceptance/" + run.id
    values = {
        "account": product[:27] + "-ops",  # as remote.sh: not named after the product
        "host": run.cfg["PROD_HOST"],
        "ip": run.cfg["PROD_IP"],
        "port": run.cfg["HTTPS_PORT"],
        "product": product,
    }
    versions = {name: manual_run.demo_version(name) for name in COMPONENTS}
    tools = (ROOT / "tools/VERSION").read_text().strip()
    builds = dict.fromkeys(COMPONENTS, CANDIDATE_BUILD)
    delivered, found, tried = {}, {}, {}

    def guest(name, action, role="PROD"):
        run.step(name, lambda: run.guest(role, action))

    def build(name, folder, script, number):
        def action():
            expected = rpm_names(product, product + "-tools.rpm", versions, number)
            hashes = digests(run.ssh("DEV", script), expected)
            run.meta.setdefault("rpms_sha256", {})[folder] = hashes
            delivered[folder] = set(hashes)

        run.step(name, action)

    build("04-delivery", FIRST, delivery_script(base, "src", BUILD), BUILD)
    build("04-next-delivery", SECOND, next_delivery_script(base), CANDIDATE_BUILD)

    def credentials():
        output = run.ssh("DEV", credentials_script(base, values["host"], "src"))
        delivered[FIRST] |= credential_files(output)

    run.step("04-credentials", credentials)
    guest("04-venv", "venv", role="DEV")

    def folders():
        expected = {f"{folder}/{name}" for folder in delivered for name in delivered[folder]}  # fmt: skip
        files = listed(run.ssh("DEV", folders_script(base)))
        require(files == expected, "the folders differ in "
                + ", ".join(sorted(files ^ expected)))  # fmt: skip

    run.step("04-folders", folders)
    run.step("05-transfer-medium", run.transfer_medium)

    def record_packages():
        found["packages"] = run.ssh("PROD", INVENTORY)
        require(product + "-" not in found["packages"], "PROD is not a clean host")

    run.step("06-packages-before", record_packages)
    run.step("06-account-created",
             lambda: run.ssh("PROD", account_script(values["account"])))  # fmt: skip
    run.step("06-runtime-login-key", lambda: manual_run.runtime_login(run, values))

    def papers():
        found["folder"] = write_folders(run, values)
        for name in (FIRST, SECOND):
            run.command(
                [*scp, "-r", f"{run.host('DEV')}:{base}/{name}", run.handed_out]
            )

    run.step("07-folders", papers)
    run.step("08-trial", lambda: wait(run, found["folder"], tried))

    def read_state():
        answer = run.guest("PROD", "upgrade-state", log_stdout=False)
        found["now"] = json.loads(answer)

    def installed():
        require("now" in found, "not checked: the state was not read")
        check_installed(found["now"], versions, builds)

    def kept():
        require("state" in tried, "not checked: app1 never worked during the trial")
        require("now" in found, "not checked: the state was not read")
        walkthrough.check_kept({}, tried["state"], found["now"])

    releases = [(name, version, CANDIDATE_BUILD) for name, version in versions.items()]
    walkthrough.check_result(run, [
        ("09-state", read_state),
        ("09-installed", installed),
        ("09-packages", lambda: check_inventory(
            run.ssh("PROD", INVENTORY), found["packages"], product, tools, releases)),
        ("09-kept", kept),
        ("09-copies-deleted", lambda: check_copies(
            run.ssh("PROD", HOME_FILES), delivered[FIRST] | delivered[SECOND])),
        ("09-check", lambda: run.guest("PROD", "check")),
        ("09-database-auth", lambda: run.guest("PROD", "database-auth")),
        ("09-e2e", lambda: run.guest("DEV", "app1-e2e")),
        ("09-markers", lambda: run.guest("DEV", "app1-markers-check")),
    ])  # fmt: skip
    run.finished = True
