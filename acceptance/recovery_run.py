"""Refuse the operator's commands on PROD and follow the manual to a working end.

Each command here is refused for a cause an operator can meet: a component or a
credential that was not delivered, two contents under one name, a dependency that is
still in use or not back yet, a full disk, a lost connection. The step that is
refused must name the cause, have a row in the manual and change nothing else. The
manual's remedy is then carried out by the role it names, and exactly the same
command must pass (Refusals).

Last comes a release of app1 that never starts, and whose correction needs a newer
platform. No repeated command can pass there: app1's installation is given up, as the
manual says, and the correction must find the data of the version that worked. Then the
host restarts twice in an unfinished installation of app1: in an upgrade that crashes,
which the next delivery finishes, and in a first installation, which is given up.

The product's directory is a file system of its own, so that it can be filled without
taking the space the host's audit log needs.
"""

import contextlib
import hashlib
import json
import re
import shlex
from collections import Counter

import disk_use
import manual_run
import upgrade_run
from manual_run import BUILD, MANUAL, MOUNT, ROOT, release, require
from upgrade_run import COMPONENTS, CREDENTIALS, INVENTORY, differences

# The certificates the manual replaces: {component: its files below credentials/}, in the
# order the scenario takes them.
CERTIFICATES = {
    "platform": ("web/web.crt", "web/web.key"),
    "app1": ("todo/todo-client.crt", "todo/todo-client.key"),
    "identity": ("signing/signing-cert.pfx", "signing/pfx-password"),
}

# app1's next delivery: the same content as a new build.
NEXT_BUILD = "2"
# Then one whose init container always fails, and its correction, with a newer platform.
BROKEN_BUILD, FIXED_BUILD = "3", "4"
# Then one whose app container crashes, and its correction, which needs nothing newer.
CRASHING_BUILD, CORRECTED_BUILD = "5", "6"
# A pod nobody stops, planted under app1's prefix by remote.sh.
LEFT_POD = "app1-lab-left"
WEB_KEY = "platform/credentials/web/web.key"
# The files an installation makes itself, once, with their size in characters; a
# signing certificate's size varies.
GENERATED = {
    "identity": {"audit/key": 32, "identity-db/password": 32, "signing/signing-cert.pfx": None},
    "app1": {"database/password": 32, "todo/session-key": 32, "report/password": 32},
}  # fmt: skip
# New files of an interrupted write, by the names the product gives them and only
# where it writes them. The dot files are never read; the next run replaces a .partial
# and removes an .install-.
TEMPORARY = re.compile(
    r"incoming/.*\.partial$"
    r"|state/[^/]+/(config\.yaml\.partial$|\.generated-[^/]+$)"
    r"|state/[^/]+/credentials/signing/\.pfx-[^/]+/[^/]+$"
    r"|state/(\.credential-copy$|\.(install|record)-[^/]+$|uninstalled/\.record-[^/]+$)"
    r"|state/(installed|metadata|environment|uninstalled|[^/]+/files)/\.install-[^/]+$"
    r"|config/containers/systemd/\.(install|network)-[^/]+$"
)
# The manual's row for each refusal: parts of its messages, its role, parts of its
# remedy.
ROWS = {
    "disk": (["... No space left on device", "... more space needed on the ... filesystem", "in a line above `ERROR:`"],
             "administrator", ["Free space there", "make it larger"]),
    "interrupted": (["Interrupted; run the same command again"], "you", ["Run the same command again"]),
    "no package": (["requires ..., which is not installed"], "supplier, administrator", ["install it with step 3"]),
    "no credential": (["`Missing .../credentials/...`"], "administrator", ["Repeat step 3 with the delivery"]),
    "delivered differs": (["already exist with other content"], "credential provider", ["the runtime user removes the old one"]),
    "in use differs": (["`... differ from the files in"], "credential provider", ["the runtime user removes the delivered copy", 'see "Replace a certificate"']),
    "other content": (["is installed with other content"], "supplier", ['"Remove the packages as well" in step 9']),
    "required": (["is still required by: ..."], "runtime user", ["Remove the named components first"]),
    "package required": (["is required by ..., whose packages are still installed"], "runtime user, then administrator", ["Uninstall and remove the named components first"]),
    "never starts": (["`deploy.sh ... stopped; fix what it names`"], "runtime user", ["Repeat the same command", 'see "If a component never starts" in step 9']),
    "pods left": (["pods of it are left (...)"], "runtime user", ["Run the same command again"]),
    "not back": (["`Install the separate ... bundle before installing ...`"], "runtime user", ["run `myproduct <component>` with that name"]),
}  # fmt: skip


# What a full disk stopped. Each of these is a reason for refused(): it takes the
# output and the run's values and answers whether the command ended for it. The
# docstring names it.


def errors(output):
    """The commands' own ERROR: lines; there is one from each command that stopped."""
    return [line for line in manual_run.lines(output) if line.startswith("ERROR:")]


def root(values):
    """The product's directory, for a pattern."""
    return re.escape("/var/lib/" + values["product"])


def packages_full(output, values):
    """dnf stopped on the product's full file system"""
    found = errors(output)
    needed = rf"^ERROR: dnf .* more space (needed )?on the {root(values)} filesystem"
    return len(found) == 1 and bool(re.search(needed, found[0]))


def app1_settings_full(output, values):
    """writing app1's settings stopped on a full disk"""
    found = errors(output)
    return (
        len(found) == 2
        and bool(re.fullmatch(
            rf"ERROR: \[Errno 28\] No space left on device(: '{root(values)}/state/app1(/[^']*)?')?",
            found[0]))
        and found[1].startswith("ERROR: deploy.sh init-config stopped")
    )  # fmt: skip


def images_full(output, values):
    """podman load stopped on the product's full file system"""
    found = errors(output)
    if len(found) != 2 or "'podman', 'load'" not in found[0]:
        return False
    if not found[1].startswith("ERROR: deploy.sh install stopped"):
        return False
    # Podman's own error, from its last "Error:" to the product's line about it.
    printed = manual_run.lines(output)
    above = printed[: printed.index(found[0])]
    starts = [n for n, line in enumerate(above) if line.startswith("Error:")]
    podman = above[starts[-1] :] if starts else []
    return any(on_product_disk(line, values) for line in podman)


def on_product_disk(line, values):
    """Whether this line of Podman's error is about a full disk, and not another one.

    A path in a layer being unpacked is one inside the image, unless it is in a
    container storage. Any other path must be the product's; a line without one is
    accepted.
    """
    if "no space left on device" not in line.lower():
        return False
    paths = re.findall(r"(?<![\w.])/[^\s:\"')]+", line)
    unpacking = re.search("processing tar file|unpacking failed", line, re.IGNORECASE)
    if unpacking:
        paths = [path for path in paths if re.search("/storage/(overlay|tmp)", path)]
    return all(re.match(root(values) + "/", path) for path in paths)


def app1_not_started(output, values):
    """app1's installation stopped on its unit"""
    found = errors(output)
    return (
        len(found) == 2
        and f"{values['product']}-app1.service" in found[0]
        and found[1].startswith("ERROR: deploy.sh install stopped")
    )


def app1_crashed(output, values):
    """app1's installation stopped on its backend alone, which was there"""
    unit = re.escape(values["product"] + "-app1.service")
    crashed = (
        rf"ERROR: {unit} is active, but after \d+s these containers are not running and "
        r"healthy: app1-todo-backend \((?!missing\))[a-z/]+\)\. Troubleshoot: .*"
        r"|ERROR: Container app1-todo-backend is unhealthy\. Troubleshoot: "
        rf"journalctl --user -u {unit} and podman logs app1-todo-backend"
    )
    return app1_not_started(output, values) and bool(
        re.fullmatch(crashed, errors(output)[0])
    )


def generated(component):
    """{path: size} of component's generated files, as recovery-state names them."""
    return {f"state/{component}/credentials/{name}": size
            for name, size in GENERATED[component].items()}  # fmt: skip


def check_documented(row, text=None):
    """The manual has exactly one row for this refusal, with its role and remedy."""
    messages, role, remedies = ROWS[row]
    text = MANUAL.read_text() if text is None else text
    cells = [line.split(" | ") for line in text.splitlines() if line[:2] == "| "]
    found = [cell for cell in cells if messages[0] in cell[0]]
    require(len(found) == 1, f"the manual has {len(found)} rows for {messages[0]}")
    said, who, what = found[0][:3]
    require(who == role, f"the manual gives {messages[0]} to {who}")
    for part in messages:
        require(part in said, f"the manual's row for {messages[0]} lacks {part}")
    for part in remedies:
        require(part in what, f"the manual's remedy for {messages[0]} is not {part}")


def given(reason, output, values):
    """Whether output gives reason: a pattern, or a function like images_full."""
    if callable(reason):
        return reason(output, values)
    return bool(re.search(reason, output))


def shown(reason):
    return (reason.__doc__ or "") if callable(reason) else reason


def check_refused(output, values, reason):
    """The refusal gives its reason, and is no crash, leak or claim of success."""
    require(given(reason, output, values), "the refusal does not say: " + shown(reason))
    require("Traceback" not in output, "the refusal is a Python traceback")
    require("PRIVATE KEY" not in output, "credential content printed")
    passed = f"PASS: {values['product']}(-admin)? completed"
    require(not re.search(passed, output), "the refused command passed")


def check_disk_warnings(output, values, count):
    """The command warned count times that the product's own disk may be too small."""
    warning = f"WARNING: the disk with {root(values)}(/[^ ]*)? has .* GiB free"
    found = [line for line in manual_run.lines(output) if re.match(warning, line)]
    require(len(found) == count, f"{len(found)} warnings about the disk, not {count}")


def check_remedied(output, values, reason):
    """The remedy led on: the same command is not refused for the same reason."""
    require(
        not given(reason, output, values),
        "the documented remedy leads to the same refusal again: " + shown(reason),
    )


def check_unchanged(before, now, allowed=()):
    """Only the allowed files differ; names only, the states are private.

    allowed: files, whose component directory may be new too, or a component
    directory alone, ending in /.
    """
    changed = [
        name
        for name in differences(before["files"], now["files"])
        if name in before["files"] or not TEMPORARY.match(name)
    ]
    for name in sorted(set(before["directories"]) ^ set(now["directories"])):
        path = f"state/{name}/"
        if not any(entry.startswith(path) for entry in allowed):
            changed.append(path)
    changed = [name for name in changed if name not in allowed]
    require(not changed, "files changed: " + ", ".join(changed))
    containers = differences(before["containers"], now["containers"])
    require(not containers, "containers stopped, new or gone: " + ", ".join(containers))
    # Counted: a container's volumes without a name are all called after it.
    volumes = differences(Counter(before["volumes"]), Counter(now["volumes"]))
    require(not volumes, "volumes changed: " + ", ".join(volumes))


def check_same_packages(before, now):
    """No package of the host was installed or removed."""
    rows, earlier = (Counter(manual_run.lines(output)) for output in (now, before))
    changed = (rows - earlier) + (earlier - rows)
    require(not changed, "packages changed: " + ", ".join(sorted(changed)))


def check_generated(state, component):
    """component's settings are there, and each file it generates, complete."""
    settings = f"state/{component}/config.yaml"
    require(settings in state["files"], settings + " was not made")
    for path, size in generated(component).items():
        require(path in state["files"], path + " was not made")
        found = state["files"][path][1]
        require(found == size if size else found, f"{path} is incomplete: {found} characters")  # fmt: skip


def check_delivered_kept(before, now, paths):
    """Each delivered credential has its content still, in incoming/ or in state/."""
    for path in paths:
        places = "incoming/" + path, "state/" + path
        earlier, later = (
            {tuple(state["files"][p]) for p in places if p in state["files"]}
            for state in (before, now)
        )
        require(len(earlier) == 1, path + " was not delivered")
        require(later == earlier, path + " is lost or changed")


def check_delivered_moved(before, now, paths):
    """Each delivered credential is in state/ alone, with its content."""
    check_delivered_kept(before, now, paths)
    left = [p for p in paths
            if "incoming/" + p in now["files"] or "state/" + p not in now["files"]]  # fmt: skip
    require(not left, "not moved to state/: " + ", ".join(sorted(left)))


def check_deleted(before, now, component):
    """component's directory and volumes are gone; the others' and theirs are not."""
    left = [name for name in now["files"] if name.startswith(f"state/{component}/")]
    left += [f"state/{component}"] if component in now["directories"] else []
    left += [name for name in now["volumes"] if name.startswith(component + "-")]
    require(not left, f"{component} still has " + ", ".join(sorted(left)))

    def others(state):
        """Every other component's settings, credentials and volumes."""
        kept = {
            name: digest
            for name, digest in state["files"].items()
            if re.match(r"state/[^/]+/(config\.yaml$|credentials/)", name)
            and not name.startswith(f"state/{component}/")
        }
        volumes = (v for v in state["volumes"] if not v.startswith(component + "-"))
        return {**kept, **Counter(volumes)}

    changed = differences(others(before), others(now))
    require(not changed, "other data changed: " + ", ".join(changed))


def private(state):
    """Every component's settings and credentials, and every volume with a name."""
    files = {name: digest for name, digest in state["files"].items()
             if re.match(r"state/[^/]+/(config\.yaml$|credentials/)", name)}  # fmt: skip
    named = (name for name in state["volumes"] if not name.endswith(" (anonymous)"))
    return {**files, **Counter(named)}


def check_stopped(before, now, product, component):
    """component is down, but what its uninstall needs to be finished is there."""
    running = [name for name in now["containers"] if name.startswith(component + "-")]
    require(not running, "still there: " + ", ".join(sorted(running)))
    require(len(unit_files(now, product, component)) == 2, "its unit files are removed too early")  # fmt: skip
    require("state/pending-operation.json" in now["files"], "no uninstall is unfinished")  # fmt: skip
    changed = differences(private(before), private(now))
    require(not changed, "data changed: " + ", ".join(changed))


def unit_files(state, product, component):
    """The files that make component's unit, of those in state."""
    names = (f"config/containers/systemd/{product}-{component}.{kind}" for kind in ("kube", "yaml"))  # fmt: skip
    return [name for name in names if name in state["files"]]


def check_unfinished(state, product, component, version, build, earlier=None):
    """The installation of exactly this delivery is recorded as unfinished.

    earlier: the build that was completed before, or None for a first installation,
    which must also have stopped before component's unit files were written.
    """
    pending = {"operation": "install", "component": component, "product": product,
               "version": version, "build": build}  # fmt: skip
    require(state["pending"] is not None, "stopped too early: nothing is recorded as unfinished")  # fmt: skip
    wrong = differences(pending, state["pending"])
    require(not wrong, "the unfinished operation has another " + ", ".join(wrong))
    completed = state["installed"].get(component)
    expected = [version, earlier] if earlier else None
    require(completed == expected, f"the completed version is {completed}, not {expected}")  # fmt: skip
    if not earlier:
        written = unit_files(state, product, component)
        require(not written, "stopped too late: " + ", ".join(written) + " is written")


def check_still_unfinished(before, now):
    """A reboot changed no file, so the unfinished operation is recorded as before."""
    changed = differences(before["files"], now["files"])
    require(not changed, "files changed: " + ", ".join(changed))


def check_given_up(before, now, product, component, version, build):
    """Nothing of component is installed or runs; its data is there, and the others'.

    version, build: the delivery that was given up, which its uninstall record names.
    """
    own = re.compile(
        rf"config/containers/systemd/{product}-{component}\."
        rf"|state/(installed/{component}$|(metadata|environment)/{component}\.json$"
        rf"|routes/{component}\.conf$|(clients|apis)/{component}/|pending-)"
    )
    left = [name for name in now["files"] if own.match(name)]
    left += [name for name in now["containers"] if name.startswith(component + "-")]
    require(not left, f"{component} still has " + ", ".join(sorted(left)))
    changed = differences(private(before), private(now))
    require(not changed, "data changed: " + ", ".join(changed))
    record = now["files"].get(f"state/uninstalled/{component}", [""])[0]
    expected = hashlib.sha256(f"{version}\n{build}\n".encode()).hexdigest()
    require(record == expected, f"the uninstall record does not name {version} build {build}")  # fmt: skip


def check_removed(output, values, names):
    """--remove: exactly these packages, then the end of the command."""
    printed = manual_run.lines(output)
    removed = [line for line in printed if line.startswith("[OK] removed ")]
    require(
        sorted(removed) == sorted("[OK] removed " + name for name in names),
        "removed: " + "; ".join(removed),
    )
    require(printed[-1] == f"PASS: {values['product']}-admin completed", "no PASS line")


def app1_build_script(base, folder, build, edit=""):
    """Another build of app1 from a clone, beside the first build of the same source.

    edit: shell lines that change the clone's $manifest and stop if they did not.
    """
    change = f"""manifest=components/app1/manifests/60-todo.yaml
{edit}
git -c user.name=acceptance -c user.email=acceptance@example.invalid commit -q -am "acceptance app1 build {build}"
"""
    return f"""set -euo pipefail
cd {shlex.quote(base)}
git clone -q src {folder}
cd {folder}
{change if edit else ""}./build-bundle.sh app1 --build {build}
{upgrade_run.digest_script("dist/delivery")}"""


# An init container that always fails, so that app1's start itself fails.
BROKEN_EDIT = """sed -i "s|command: \\[python, /app/schema.py\\]|command: [python, -c, 'raise SystemExit(3)']|" "$manifest"
[[ $(grep -c "raise SystemExit(3)" "$manifest") == 1 ]]"""
# An app container that starts and ends again after some seconds, every time.
CRASHING_EDIT = """sed -i "/^  - name: backend$/a\\    command: [python, -c, 'import time; time.sleep(3); raise SystemExit(4)']" "$manifest"
[[ $(grep -c "raise SystemExit(4)" "$manifest") == 1 ]]"""


def fixed_script(base, platform):
    """The correction: app1 as it was, built with a newer platform that it then needs."""
    return f"""set -euo pipefail
cd {shlex.quote(base)}
git clone -q src fixed
cd fixed
./build-bundle.sh platform app1 --build {FIXED_BUILD} --version platform={shlex.quote(platform)}
{upgrade_run.digest_script("dist/delivery")}"""


def next_version(version):
    """The next patch version."""
    major, minor, patch = upgrade_run.number(version)[0]
    return f"{major}.{minor}.{patch + 1}"


def other_key_script(base):
    """Another web key than the supplier's, under the same name."""
    return f"""set -euo pipefail
umask 077
cd {shlex.quote(base)}
mkdir -p other-key/{WEB_KEY.rsplit("/", 1)[0]}
openssl genpkey -quiet -algorithm EC -pkeyopt ec_paramgen_curve:P-256 -out other-key/{WEB_KEY}
! cmp -s other-key/{WEB_KEY} medium/{WEB_KEY}
"""


def new_certificates_script(base, host):
    """New certificates from the same supplier, for everything the manual replaces."""
    return f"""set -euo pipefail
umask 077
cd {shlex.quote(base)}
mkdir -p new/PKI
cp -R medium/PKI/private new/PKI/
make() {{ bash src/dev/generate-certificates.sh --root "$PWD/new" "$@"; }}
for component in {" ".join(CERTIFICATES)}; do make "$component" {shlex.quote(host)}; done
make --component identity --purpose signing --pfx
rm -r new/identity/credentials/users new/identity/credentials/signing/signing-cert.{{crt,key}}
for file in {" ".join(certificates())}; do
    # The first signing certificate was made on the server, so the medium has none.
    if [[ $file == */signing-cert.pfx && ! -e medium/$file ]]; then continue; fi
    [[ -f medium/$file ]] || {{ echo "FAIL: there is no earlier $file"; exit 1; }}
    if cmp -s "new/$file" "medium/$file"; then echo "FAIL: $file is not new"; exit 1; fi
done
(cd new && find . -type f ! -path './PKI/*' | LC_ALL=C sort)
"""


def certificates(component=None):
    """The paths on a medium of the files the manual replaces, of one or every component."""
    return [f"{name}/credentials/{file}" for name, files in CERTIFICATES.items()
            for file in files if component in (None, name)]  # fmt: skip


def check_replaced(before, now, component):
    """The delivered files are in use, the earlier ones moved away and no other file of
    component's credentials changed; before is the state at the refusal. A new signing key
    restarts no app1 backend."""
    for path in certificates(component):
        earlier, later = before["files"], now["files"]
        old = f"state/{component}/old/" + path.rsplit("/", 1)[1]
        require(later.get("state/" + path) == earlier["incoming/" + path], path + " was not replaced")  # fmt: skip
        require(
            later.get(old) == earlier["state/" + path], path + " was not kept aside"
        )
    replaced = {"state/" + path for path in certificates(component)}
    changed = [name for name in differences(before["files"], now["files"])
               if re.match(r"state/[^/]+/credentials/", name) and name not in replaced]  # fmt: skip
    require(not changed, "other credentials changed: " + ", ".join(changed))
    left = [name for name in now["files"] if name.startswith(f"incoming/{component}/")]
    require(not left, "left in incoming/: " + ", ".join(left))
    if component == "identity":
        backend = "app1-todo-backend"  # its ID, state and start time
        require(
            before["containers"][backend] == now["containers"].get(backend),
            "the app1 backend was restarted, so nothing shows that it took the new key",
        )


class Refusals:
    """Commands that were refused, until the same command has passed.

    refused() and recovered() each run one step. A refusal stays open until a step
    names it as after=, which repeats its command: with nothing changed but what the
    operator did in between. finish() accepts no refusal that is still open.
    """

    def __init__(self, run, values, delivered=lambda component: ()):
        self.run, self.values = run, values
        self.delivered = delivered  # component: the paths of its credentials
        self.open = {}  # step name: (manual step, its options, reason)
        self.states = {}  # step name: recovery-state after that refusal

    def state(self):
        """recovery-state's answer; it holds digests of private files, so no log."""
        return json.loads(self.run.guest("PROD", "recovery-state", log_stdout=False))

    def refused(self, name, row, reason, command=("", {}), after=None, allowed=(),
                answers=(), disk="", component="", stop=""):  # fmt: skip
        """The command stops for reason and changes no file but the allowed ones.

        row: the manual's row, a key of ROWS.
        reason: a pattern in the output, or a function like images_full.
        command: (manual step, options), or the one refused in the step after.
        disk: fill the product's file system with this action meanwhile.
        component: the installation of this one had begun: its settings and its
        generated files are made, its credentials delivered or moved, none lost.
        stop: close the terminal at this text, instead of expecting a refusal.
        """
        step, options, remedied = self.open.pop(after) if after else (*command, "")
        self.open[name] = (step, options, reason)

        def action():
            check_documented(row)
            before, packages = self.state(), self.run.ssh("PROD", INVENTORY)
            try:
                if disk:
                    self.run.guest("PROD", disk)
                output = self.attempt(step, options, remedied, answers, 129 if stop else 1, stop)  # fmt: skip
            finally:
                if disk:
                    self.run.guest("PROD", "disk-free")
            check_refused(output, self.values, reason)
            if disk and step == "runtime":
                check_disk_warnings(output, self.values, 1)
            now, expected = self.state(), set(allowed)
            if component:
                paths = self.delivered(component)
                check_generated(now, component)
                check_delivered_kept(before, now, paths)
                settings = f"state/{component}/config.yaml"
                expected |= {settings, settings + ".partial", *generated(component)}
                expected |= {f"{top}/{path}" for top in ("incoming", "state") for path in paths}  # fmt: skip
            check_unchanged(before, now, expected)
            check_same_packages(packages, self.run.ssh("PROD", INVENTORY))
            self.states[name] = now

        self.run.step(name, action)

    def recovered(self, name, after, check, component=""):
        """The command refused in the step after passes now.

        component: as in refused; its settings, credentials and generated files are
        the ones from before the repeat.
        """
        step, options, remedied = self.open.pop(after)

        def action():
            check(self.attempt(step, options, remedied))
            now = self.state()
            left = [n for n in now["files"] if (n.endswith(".partial") or "/.install-" in n) and TEMPORARY.match(n)]  # fmt: skip
            require(not left, "unfinished copies left: " + ", ".join(left))
            if component:
                before = self.states[after]
                check_generated(now, component)
                check_delivered_moved(before, now, self.delivered(component))
                own = [f"state/{component}/config.yaml", *generated(component)]
                changed = [p for p in own if before["files"].get(p) != now["files"].get(p)]  # fmt: skip
                require(not changed, "made again: " + ", ".join(changed))

        self.run.step(name, action)

    def attempt(self, step, options, remedied, answers=(), expect=0, stop=""):
        """Run the command; remedied: the reason it must not give again, if any.

        A repeated refusal is named as such, not as an exit code.
        """
        try:
            output = manual_run.run_step(
                self.run, step, self.values, answers, stop, expect, **options
            )
        except manual_run.UnexpectedExit as error:
            if remedied:
                check_remedied(error.output, self.values, remedied)
            raise
        if remedied:
            check_remedied(output, self.values, remedied)
        return output

    def finish(self):
        require(not self.open, "never recovered: " + ", ".join(self.open))


def execute(run):
    """The --recovery scenario."""
    product, base = run.product, "podman-offline-acceptance/" + run.id
    values = {
        "delivery": MOUNT,
        "account": product[:27] + "-ops",  # as remote.sh: not named after the product
        "host": run.cfg["PROD_HOST"],
        "ip": run.cfg["PROD_IP"],
        "port": run.cfg["HTTPS_PORT"],
        "product": product,
    }
    versions = {component: manual_run.demo_version(component) for component in COMPONENTS}  # fmt: skip
    tools = (ROOT / "tools/VERSION").read_text().strip()
    first_builds = dict.fromkeys(COMPONENTS, BUILD)
    builds = {**first_builds, "app1": NEXT_BUILD}
    # After the release that never starts: its correction and the platform it needs.
    fixed_versions = {**versions, "platform": next_version(versions["platform"])}
    fixed_builds = {**first_builds, "platform": FIXED_BUILD, "app1": FIXED_BUILD}
    run.meta["recovery"] = {"tools": tools, "components": versions,
                            "app1_builds": [BUILD, NEXT_BUILD, BROKEN_BUILD, FIXED_BUILD,
                                            CRASHING_BUILD, CORRECTED_BUILD],
                            "newer_platform": fixed_versions["platform"]}  # fmt: skip

    def guest(name, action, role="PROD", **options):
        run.step(name, lambda: run.guest(role, action, **options))

    def manual(name, step, check=None, answers=(), **options):
        def action():
            output = manual_run.run_step(run, step, values, answers, **options)
            if check:
                check(output)

        run.step(name, action)

    def only(*components):
        return {component: versions[component] for component in components}

    def rpm(component, build=BUILD):
        """The file name of a release RPM, or of the tools RPM."""
        if component == "tools":
            return product + "-tools.rpm"
        delivered = fixed_versions if build == FIXED_BUILD else versions
        return next(iter(upgrade_run.rpm_names(
            product, "", {component: delivered[component]}, build)))  # fmt: skip

    # What DEV made. digests: {folder: {RPM name: SHA-256}}, as the replacement has
    # the name of the platform it replaces.
    digests, credentials, content = {}, set(), {}

    def build(name, folder, make, expected):
        def action():
            found = upgrade_run.digests(make(), {rpm(*item) for item in expected})
            digests[folder] = found
            run.meta.setdefault("rpms_sha256", {})[folder] = found

        run.step(name, action)

    def other_platform():
        run.guest("DEV", "rpm-other-platform")
        return run.ssh("DEV", upgrade_run.digest_script(base + "/other-platform/dist/delivery"))  # fmt: skip

    def make_credentials():
        output = run.ssh("DEV", upgrade_run.credentials_script(base, values["host"], "src"))  # fmt: skip
        credentials.update(upgrade_run.credential_files(output))

    new = set()  # The files of the delivery that replaces certificates.

    def make_new_certificates():
        output = run.ssh("DEV", new_certificates_script(base, values["host"]))
        new.update(upgrade_run.credential_files(output, CERTIFICATES))

    def of(component):
        """The credentials made for component."""
        return {path for path in credentials if path.startswith(component + "/")}

    refusals = Refusals(run, values, of)
    refused, recovered = refusals.refused, refusals.recovered

    def image(name, rpms=(), sources=(), files=lambda: set()):
        """Write a medium on DEV and send it to PROD.

        rpms: (folder, component, build) of each release RPM; the tools RPM is added,
        as the manual says of every delivery with RPM files. files: the credentials that
        sources, folders below base, must hold; known once DEV has made them.
        """
        rpms = [("src", "tools"), *rpms] if rpms else []
        paths = [f"{folder}/dist/delivery/{rpm(*item)}" for folder, *item in rpms]

        def action():
            made = manual_run.image_content(run.ssh(
                "DEV", manual_run.image_script(base, name, [*paths, *sources])))  # fmt: skip
            chosen = {rpm(*item): digests[folder][rpm(*item)] for folder, *item in rpms}
            upgrade_run.check_image(made, set(chosen) | files())
            content[name] = made, chosen

        run.step("04-image-" + name, action)
        run.step("05-transfer-" + name, lambda: run.transfer_image(name))

    @contextlib.contextmanager
    def medium(phase, name):
        """The medium is mounted for the steps inside, then removed as in the manual."""

        def insert():
            made, chosen = content[name]
            manual_run.check_medium(run.ssh("PROD", manual_run.insert_script(base, name)), made)  # fmt: skip
            upgrade_run.check_delivered(run.ssh("PROD", upgrade_run.digest_script(MOUNT)), chosen)  # fmt: skip

        run.step(f"{phase}-insert-{name}", insert)
        yield
        manual(f"{phase}-manual-umount-{name}", "umount")

    def credentials_only(files):
        """check for a delivery of only these credentials; files as for image."""
        return lambda out: manual_run.check_credentials_only(out, values, sorted(files()), repeat=False)  # fmt: skip

    def delivered(components, with_builds=None):
        return lambda out: manual_run.check_admin_first(out, values, only(*components), with_builds)  # fmt: skip

    def completed(components, running, uninstalled="", with_builds=None):
        """check of a runtime command that installs components; running afterwards."""
        return lambda out: manual_run.check_runtime(
            out, values, only(*components), only(*running),
            uninstalled=uninstalled, builds=with_builds or first_builds)  # fmt: skip

    def installed(name, with_builds, with_versions=versions):
        def action():
            state = json.loads(run.guest("PROD", "upgrade-state", log_stdout=False))
            upgrade_run.check_installed(state, with_versions, with_builds)

        run.step(name, action)

    def works(phase, kept=True):
        """The product works for its users and, unless not kept, has all their data."""
        guest(phase + "-check", "check")
        guest(phase + "-database-auth", "database-auth")
        guest(phase + "-e2e", "app1-e2e", role="DEV")
        if kept:
            run.step(phase + "-persistent", lambda: run.persistent_state("after"))
            guest(phase + "-markers", "app1-markers-check", role="DEV")

    def remove_wrong_key(name):
        """The manual's own line for a delivered file that is wrong, as the runtime user."""
        line = f"rm /var/lib/myproduct/incoming/{WEB_KEY}"
        require(f"`{line}`" in MANUAL.read_text(), "the manual no longer has " + line)
        run.step(name, lambda: run.command(
            [*run.operator_ssh, manual_run.substitute(line, values)]))  # fmt: skip

    def packages(name, releases):
        def action():
            output = run.ssh("PROD", INVENTORY)
            upgrade_run.check_inventory(output, before["packages"], product, tools, releases)  # fmt: skip

        run.step(name, action)

    def runtime(component=None):
        return "runtime", {"component": component}

    def uninstall(component):
        return "uninstall", {"fill": {"<component>": component}}

    def remove(component):
        return "remove", {"fill": {"<component>": component}}

    def uninstalled(component, data="preserved"):
        line = f"[OK] Uninstalled {component}; shared network retained; data {data}"
        return lambda out: require(line in manual_run.lines(out), component + " was not uninstalled")  # fmt: skip

    def removed(component, *numbers):
        names = [release(values, component, versions[component], n) for n in numbers]
        return lambda out: check_removed(out, values, names)

    def credential_copy_full(output, _values):
        """copying a delivered credential stopped on a full disk"""
        found = errors(output)
        copied = (
            r"ERROR: incoming/(\S+) could not be copied \(No space left on device\)"
        )
        match = re.match(copied, found[0]) if len(found) == 1 else None
        return bool(match) and match.group(1) in credentials

    # The supplier's deliveries, on DEV: the complete one, app1's next build, and a
    # platform built independently with other content under the same version and build.
    build("04-delivery", "src",
          lambda: run.ssh("DEV", upgrade_run.delivery_script(base, "src", BUILD)),
          [("tools",), *((component,) for component in COMPONENTS)])  # fmt: skip
    for folder, number, change in (
        ("next", NEXT_BUILD, ""),
        ("broken", BROKEN_BUILD, BROKEN_EDIT),
        ("crashing", CRASHING_BUILD, CRASHING_EDIT),
        ("corrected", CORRECTED_BUILD, ""),
    ):
        script = app1_build_script(base, folder, number, change)
        build(f"04-{folder}-app1", folder, lambda script=script: run.ssh("DEV", script),
              [("tools",), ("app1", number)])  # fmt: skip
    build("04-other-platform", "other-platform", other_platform, [("tools",), ("platform",)])  # fmt: skip
    build("04-fixed-app1", "fixed",
          lambda: run.ssh("DEV", fixed_script(base, fixed_versions["platform"])),
          [("tools",), ("platform", FIXED_BUILD), ("app1", FIXED_BUILD)])  # fmt: skip
    run.step("04-credentials", make_credentials)
    run.step("04-other-key", lambda: run.ssh("DEV", other_key_script(base)))
    run.step("04-new-certificates", make_new_certificates)
    guest("04-venv", "venv", role="DEV")
    image("without-identity", [("src", name) for name in ("platform", "app1", "help")])  # fmt: skip
    image("identity", [("src", "identity")])
    image("other-key", sources=["other-key/platform"], files=lambda: {WEB_KEY})
    image("credentials", sources=["medium/" + name for name in CREDENTIALS],
          files=lambda: credentials)  # fmt: skip
    image("next-app1", [("next", "app1", NEXT_BUILD)])
    image("other-platform", [("other-platform", "platform")])
    image("replacement", [("other-platform", "platform"), ("src", "identity"),
                          ("next", "app1", NEXT_BUILD), ("src", "help")])  # fmt: skip
    image("broken-app1", [("broken", "app1", BROKEN_BUILD)])
    image("fixed-app1", [("fixed", "platform", FIXED_BUILD), ("fixed", "app1", FIXED_BUILD)])  # fmt: skip
    image("crashing-app1", [("crashing", "app1", CRASHING_BUILD)])
    image("corrected-app1", [("corrected", "app1", CORRECTED_BUILD)])
    image("new-certificates", sources=["new/" + name for name in CERTIFICATES],
          files=lambda: new)  # fmt: skip
    image("app1-credentials", sources=["medium/app1"], files=lambda: of("app1"))
    run.step("05-transfer-medium", run.transfer_medium)
    guest("05-strict-umask", "rpm-strict-umask")
    guest("05-own-filesystem", "own-filesystem")
    before = {}

    def record_packages():
        before["packages"] = run.ssh("PROD", INVENTORY)
        require(product + "-" not in before["packages"], "PROD is not a clean host")

    run.step("05-packages-before", record_packages)
    guest("05-account-created", "admin-baseline")
    run.step("05-runtime-login-key", lambda: manual_run.runtime_login(run, values))

    # The supplier forgot identity, and the credentials come later.
    port_answer = "" if values["port"] == "8443" else values["port"]
    with medium("06", "without-identity"):
        manual("06-manual-tools", "tools", answers=[("Is this ok", "y")],
               check=lambda out: require("Complete!" in out, "dnf did not complete"))  # fmt: skip
        # With room for the packages, but perhaps not for the runtime user's images. A
        # repeat has nothing left to install, so only the runtime command warns then.
        first = delivered(["platform", "app1", "help"])
        guest("06-disk-low", "disk-low")
        manual("06-manual-admin", "admin",
               lambda out: (first(out), check_disk_warnings(out, values, 2)),
               answers=[("Runtime account", values["account"]), ("HTTPS port", port_answer)])  # fmt: skip
        manual("06-manual-admin-repeat", "admin",
               lambda out: (manual_run.check_admin_repeat(out, values, only("platform", "app1", "help")),
                            check_disk_warnings(out, values, 0)))  # fmt: skip
        guest("06-disk-free", "disk-free")
    refused("07-manual-runtime-no-identity", "no package",
            "app1 requires identity, which is not installed", runtime("platform"))  # fmt: skip
    with medium("07", "identity"):
        manual("07-manual-admin-identity", "admin", delivered(["identity"]))
    refused("07-manual-runtime-no-credentials", "no credential",
            r"ERROR: Missing \S+/state/platform/credentials/web",
            after="07-manual-runtime-no-identity", allowed=["state/platform/config.yaml"],
            answers=[("Public address", f"https://{values['host']}:{values['port']}"),
                     ("IP address", values["ip"])])  # fmt: skip
    # The first credentials the supplier sends hold a wrong key.
    with medium("07", "other-key"):
        manual("07-manual-admin-other-key", "admin", credentials_only(lambda: {WEB_KEY}))  # fmt: skip
    with medium("07", "credentials"):
        refused("07-manual-admin-credentials-differ", "delivered differs",
                f"incoming/{WEB_KEY} already exist with other content; nothing was copied",
                ("admin", {}))  # fmt: skip
        remove_wrong_key("07-remove-first-key")
        refused("07-manual-admin-disk-full", "disk", credential_copy_full,
                after="07-manual-admin-credentials-differ", disk="disk-full")  # fmt: skip
        recovered("07-manual-admin-credentials", "07-manual-admin-disk-full",
                  credentials_only(lambda: credentials))  # fmt: skip
    recovered("07-manual-runtime-platform", "07-manual-runtime-no-credentials",
              completed(["platform"], ["platform"]))  # fmt: skip

    # A full disk during installation: with room for the settings and secrets but not
    # the images, then with none at all. The last repeat loses its connection.
    refused("08-manual-runtime-disk-nearly-full", "disk", images_full,
            runtime("identity"), disk="disk-nearly-full", component="identity")  # fmt: skip
    recovered("08-manual-runtime-identity", "08-manual-runtime-disk-nearly-full",
              completed(["identity"], ["platform", "identity"]), component="identity")  # fmt: skip
    refused("09-manual-runtime-disk-full", "disk", app1_settings_full,
            runtime(), disk="disk-full", allowed=["state/app1/"])  # fmt: skip
    refused("09-manual-runtime-interrupted", "interrupted",
            "INTERRUPTED: terminal closed", after="09-manual-runtime-disk-full",
            stop="Loaded image:", component="app1",
            allowed=["state/pending-operation.json", "state/metadata/app1.json"])  # fmt: skip
    recovered("09-manual-runtime-all", "09-manual-runtime-interrupted",
              completed(["app1", "help"], COMPONENTS), component="app1")  # fmt: skip
    installed("10-installed", first_builds)
    guest("10-lab-ca", "upgrade-lab-ca")
    run.step("10-credentials", run.credentials)
    run.step("10-persistent-before", lambda: run.persistent_state("before"))
    guest("10-markers-create", "app1-markers-create", role="DEV")
    works("10", kept=False)

    # A credential in use is delivered again with other content.
    with medium("11", "other-key"):
        manual("11-manual-admin-other-key", "admin", credentials_only(lambda: {WEB_KEY}))  # fmt: skip
    refused("11-manual-runtime-key-differs", "in use differs",
            r"credentials/web/web\.key in \S+ differ from the files in", runtime("platform"))  # fmt: skip
    remove_wrong_key("11-remove-other-key")
    # The same build again: its images are loaded already.
    run.step("11-disk-watch", lambda: disk_use.start(run))
    recovered("11-manual-runtime-platform", "11-manual-runtime-key-differs",
              completed(["platform"], COMPONENTS))  # fmt: skip
    run.step("11-disk-use", lambda: disk_use.record(
        run, "11-manual-runtime-platform", "images again",
        [release(values, "platform", versions["platform"])]))  # fmt: skip

    # A full disk during an upgrade: for the packages, then for the new version. Its
    # images are there already, but Podman writes also then, so this stops before the
    # first record.
    with medium("12", "next-app1"):
        refused("12-manual-admin-disk-full", "disk", packages_full, ("admin", {}),
                disk="disk-full")  # fmt: skip
        recovered("12-manual-admin-upgrade", "12-manual-admin-disk-full",
                  delivered(["app1"], builds))  # fmt: skip
    refused("12-manual-runtime-disk-full", "disk", images_full, runtime(),
            disk="disk-full")  # fmt: skip
    recovered("12-manual-runtime-upgrade", "12-manual-runtime-disk-full",
              completed(["app1"], COMPONENTS, with_builds=builds))  # fmt: skip
    installed("12-installed", builds)
    works("12")

    # The platform again under its version and build, with other content. Its remedy
    # takes every component that needs it with it, in the order the refusals give.
    with medium("13", "other-platform"):
        refused("13-manual-admin-other-content", "other content",
                re.escape(f"{release(values, 'platform', versions['platform'])} "
                          f"{versions['platform']} build {BUILD} is installed with other content"),
                ("admin", {}))  # fmt: skip
    works("13")
    refused("14-manual-uninstall-platform-required", "required",
            r"Platform is still required by: app1, help, identity\b", uninstall("platform"))  # fmt: skip
    refused("14-manual-uninstall-identity-required", "required",
            r"Identity is still required by: app1\b", uninstall("identity"))  # fmt: skip
    manual("14-manual-uninstall-app1", "uninstall", uninstalled("app1"), fill=uninstall("app1")[1]["fill"])  # fmt: skip
    recovered("14-manual-uninstall-identity", "14-manual-uninstall-identity-required", uninstalled("identity"))  # fmt: skip
    manual("14-manual-uninstall-help", "uninstall", uninstalled("help"), fill=uninstall("help")[1]["fill"])  # fmt: skip
    recovered("14-manual-uninstall-platform", "14-manual-uninstall-platform-required", uninstalled("platform"))  # fmt: skip
    refused("14-manual-remove-platform-required", "package required",
            "platform is required by app1, help, identity, whose packages are still installed",
            remove("platform"))  # fmt: skip
    refused("14-manual-remove-identity-required", "package required",
            "identity is required by app1, whose packages are still installed", remove("identity"))  # fmt: skip
    manual("14-manual-remove-app1", "remove", removed("app1", BUILD, NEXT_BUILD), fill=remove("app1")[1]["fill"])  # fmt: skip
    recovered("14-manual-remove-identity", "14-manual-remove-identity-required", removed("identity", BUILD))  # fmt: skip
    manual("14-manual-remove-help", "remove", removed("help", BUILD), fill=remove("help")[1]["fill"])  # fmt: skip
    recovered("14-manual-remove-platform", "14-manual-remove-platform-required", removed("platform", BUILD))  # fmt: skip
    packages("14-only-tools", [])
    # The supplier delivers the replacement with every component that was removed.
    with medium("15", "replacement"):
        recovered("15-manual-admin-replacement", "13-manual-admin-other-content",
                  delivered(COMPONENTS, builds))  # fmt: skip
    packages("15-packages", [(name, versions[name], builds[name]) for name in COMPONENTS])  # fmt: skip
    # The runtime user begins with app1, before what it needs is back.
    refused("15-manual-runtime-no-platform", "not back",
            "Install the separate platform bundle before installing app1", runtime("app1"))  # fmt: skip
    manual("15-manual-runtime-platform", "runtime",
           completed(["platform"], ["platform"], "app1, help, identity", builds), component="platform")  # fmt: skip
    refused("15-manual-runtime-no-identity", "not back",
            "Install the separate identity bundle before installing app1",
            after="15-manual-runtime-no-platform")  # fmt: skip
    manual("15-manual-runtime-identity", "runtime",
           completed(["identity"], ["platform", "identity"], "app1, help", builds), component="identity")  # fmt: skip
    recovered("15-manual-runtime-app1", "15-manual-runtime-no-identity",
              completed(["app1"], ["platform", "identity", "app1"], "help", builds))  # fmt: skip
    manual("15-manual-runtime-help", "runtime",
           completed(["help"], COMPONENTS, with_builds=builds), component="help")  # fmt: skip
    installed("15-installed", builds)
    guest("15-replacement-runs", "rpm-other-content")
    works("15")

    # Now with the data deleted on purpose, for app1 alone. Its credentials went too.
    def delete_data():
        earlier = refusals.state()
        uninstalled("app1", "deleted")(manual_run.run_step(
            run, "uninstall", values, fill={"<component>": "app1 --delete-data"}))  # fmt: skip
        check_deleted(earlier, refusals.state(), "app1")

    run.step("16-manual-delete-data", delete_data)
    refused("16-manual-runtime-no-credentials", "no credential",
            r"ERROR: Missing .*/state/app1/credentials/", runtime("app1"),
            allowed=["state/app1/config.yaml"])  # fmt: skip
    with medium("16", "app1-credentials"):
        manual("16-manual-admin-credentials", "admin", credentials_only(lambda: of("app1")))  # fmt: skip
    recovered("16-manual-runtime-app1", "16-manual-runtime-no-credentials",
              completed(["app1"], COMPONENTS, with_builds=builds))  # fmt: skip
    installed("16-installed", builds)
    works("16", kept=False)

    # A release of app1 that never starts. The unfinished installation blocks every other
    # component, and the correction needs a newer platform: the operator gives it up.
    # The first items went with app1's data.
    run.step("17-forget-markers", lambda: run.ssh("DEV", f"rm {shlex.quote(base)}/markers-app1.json"))  # fmt: skip
    guest("17-markers-create", "app1-markers-create", role="DEV")
    run.step("17-persistent-before", lambda: run.persistent_state("before"))
    working = {}
    run.step("17-state-before", lambda: working.update(refusals.state()))

    def not_started(reason=app1_not_started):
        check_documented("never starts")
        check_refused(manual_run.run_step(run, "runtime", values, expect=1), values, reason)  # fmt: skip

    def failed_start():
        """What systemd and Podman have of it; a record, as only app1 running is wrong."""
        run.meta["recovery"]["failed_start"] = json.loads(run.guest("PROD", "app1-failed-start"))  # fmt: skip

    def pods_left():
        """The planted pod is the only one left, and stops the uninstall in time."""
        check_documented("pods left")
        output = manual_run.run_step(run, "uninstall", values, expect=1, **uninstall("app1")[1])  # fmt: skip
        check_refused(output, values, rf"ERROR: app1 is stopped, but pods of it are left \({LEFT_POD}\); nothing more was removed")  # fmt: skip
        for line in (
            f"WARNING: giving up the unfinished installation of app1 also removes the version installed before it, {versions['app1']} build {NEXT_BUILD}. Its data is kept",
            f"[OK] The unfinished installation of app1 {versions['app1']} build {BROKEN_BUILD} is given up",
        ):  # fmt: skip
            require(line in manual_run.lines(output), "the output lacks: " + line)
        check_stopped(working, refusals.state(), product, "app1")

    def give_up():
        uninstalled("app1")(manual_run.run_step(run, "uninstall", values, **uninstall("app1")[1]))  # fmt: skip
        check_given_up(working, refusals.state(), product, "app1", versions["app1"], BROKEN_BUILD)  # fmt: skip

    with medium("17", "broken-app1"):
        manual("17-manual-admin-broken", "admin",
               delivered(["app1"], {"app1": BROKEN_BUILD}))  # fmt: skip
    run.step("17-manual-runtime-never-starts", not_started)
    run.step("17-failed-start", failed_start)
    with medium("17", "fixed-app1"):
        manual("17-manual-admin-fixed", "admin", lambda out: manual_run.check_admin_first(
            out, values, {name: fixed_versions[name] for name in ("platform", "app1")}, fixed_builds))  # fmt: skip
    # The correction cannot go first, so the release that began is tried again.
    run.step("17-manual-runtime-still-blocked", not_started)
    guest("17-leave-pod", "app1-leave-pod")
    run.step("17-manual-uninstall-pod-left", pods_left)
    guest("17-remove-pod", "app1-remove-pod")
    run.step("17-manual-uninstall-app1", give_up)
    others = {name: fixed_versions[name] for name in COMPONENTS if name != "app1"}
    manual("17-manual-runtime-platform", "runtime", lambda out: manual_run.check_runtime(
        out, values, {"platform": fixed_versions["platform"]}, others,
        uninstalled="app1", builds=fixed_builds))  # fmt: skip
    manual("17-manual-runtime-app1", "runtime", lambda out: manual_run.check_runtime(
        out, values, {"app1": fixed_versions["app1"]}, fixed_versions, builds=fixed_builds),
        component="app1")  # fmt: skip
    installed("17-installed", fixed_builds, fixed_versions)
    works("17")

    def reboot(phase, unfinished, unit):
        """Restart the host in an unfinished operation of app1.

        unfinished() is the state before; unit is what systemd must say of app1's unit.
        """

        def started():
            """The others run; what app1's own unit does is recorded, not decided here."""
            output = manual_run.lines(run.guest("PROD", "app1-unfinished-boot"))[-1]
            run.meta["recovery"][f"app1_unit_after_reboot_{phase}"] = output
            require(re.fullmatch(unit, output), "app1's unit after the reboot: " + output)  # fmt: skip

        # What a reboot removes from the journal is looked at first.
        guest(phase + "-launch-audit", "launch-audit-check")
        run.step(phase + "-reboot", run.reboot)
        run.step(phase + "-others-started", started)
        run.step(phase + "-still-unfinished", lambda: check_still_unfinished(unfinished(), refusals.state()))  # fmt: skip

    # An upgrade whose app container crashes, a reboot, and then the correction: it needs
    # nothing newer, so the ordinary command finishes with it.
    corrected = {**fixed_builds, "app1": CORRECTED_BUILD}
    crashed = {}

    def crashing():
        crashed.update(refusals.state())
        check_unfinished(crashed, product, "app1", versions["app1"], CRASHING_BUILD, earlier=FIXED_BUILD)  # fmt: skip

    def backend_crashes(name):
        run.step(name, lambda: run.meta["recovery"].update(
            {name: json.loads(run.guest("PROD", "app1-backend-crashes"))}))  # fmt: skip

    with medium("18", "crashing-app1"):
        manual("18-manual-admin-crashing", "admin", delivered(["app1"], {"app1": CRASHING_BUILD}))  # fmt: skip
    run.step("18-manual-runtime-crashes", lambda: not_started(app1_crashed))
    backend_crashes("18-backend-crashes")
    run.step("18-state-before", crashing)
    reboot("18", lambda: crashed, "ActiveState=[a-z]+ LoadState=loaded")
    backend_crashes("18-backend-crashes-again")
    with medium("18", "corrected-app1"):
        manual("18-manual-admin-corrected", "admin", delivered(["app1"], corrected))
    manual("18-manual-runtime-corrected", "runtime", lambda out: manual_run.check_runtime(
        out, values, {"app1": fixed_versions["app1"]}, fixed_versions, builds=corrected))  # fmt: skip
    installed("18-installed", corrected, fixed_versions)
    works("18")

    # A first installation, without data from before, that loses its connection right after
    # it is recorded as unfinished, before app1 has a unit. After a reboot it is given up;
    # the same command as before then installs app1 with the credentials the first
    # attempt made.
    run.step("19-manual-delete-data", delete_data)
    with medium("19", "app1-credentials"):
        manual("19-manual-admin-credentials", "admin", credentials_only(lambda: of("app1")))  # fmt: skip
    # What the installation writes after its pending record, in its order; how far it came
    # is for check_unfinished to say.
    begun = ["state/pending-operation.json", "state/metadata/app1.json", "state/routes/app1.conf",
             "state/clients/app1/client.json", "state/clients/app1/client.crt",
             "state/app1/files/app1-seed.tar",
             *(f"config/containers/systemd/{product}-app1.{kind}" for kind in ("yaml", "kube"))]  # fmt: skip
    refused("19-manual-runtime-interrupted", "interrupted",
            "INTERRUPTED: terminal closed", runtime("app1"),
            stop=f"/var/lib/{product}/state/pending-operation.json", component="app1",
            allowed=begun)  # fmt: skip

    def interrupted():
        return refusals.states["19-manual-runtime-interrupted"]

    run.step("19-state-before", lambda: check_unfinished(
        interrupted(), product, "app1", versions["app1"], CORRECTED_BUILD))  # fmt: skip
    reboot("19", interrupted, "ActiveState=inactive LoadState=not-found")

    def give_up_first():
        output = manual_run.run_step(run, "uninstall", values, **uninstall("app1")[1])
        uninstalled("app1")(output)
        line = f"[OK] The unfinished installation of app1 {versions['app1']} build {CORRECTED_BUILD} is given up"  # fmt: skip
        require(line in manual_run.lines(output), "the output lacks: " + line)
        require("WARNING: giving up" not in output, "an earlier version is claimed")
        check_given_up(interrupted(), refusals.state(), product, "app1", versions["app1"], CORRECTED_BUILD)  # fmt: skip

    run.step("19-manual-uninstall-app1", give_up_first)
    recovered("19-manual-runtime-app1", "19-manual-runtime-interrupted",
              lambda out: manual_run.check_runtime(
                  out, values, {"app1": fixed_versions["app1"]}, fixed_versions, builds=corrected),
              component="app1")  # fmt: skip
    installed("19-installed", corrected, fixed_versions)
    works("19", kept=False)

    # New certificates for files in use. Each command first refuses them by name, the
    # operator moves those files away as the manual says, and the same command then takes
    # the new ones. Identity is last, after a sign-in to app1 with the earlier signing
    # key: app1 must accept the new key without being restarted.
    def typed(name, step, component="platform"):
        """A manual step of only host commands, as typed in an ordinary shell."""
        block = manual_run.command(step, values)
        block = block.replace("/state/platform", "/state/" + component)
        run.step(name, lambda: run.command([*run.operator_ssh, block]))

    guest("20-certificates-in-use", "certificates-in-use")
    typed("20-manual-date", "certificate-date")
    with medium("20", "new-certificates"):
        manual("20-manual-admin-certificates", "admin", credentials_only(lambda: new))
    for component, files in CERTIFICATES.items():
        refusal = f"20-manual-runtime-{component}-differs"
        # Sorted, as the message names them, and no other file.
        named = ", ".join(sorted("credentials/" + file for file in files))
        refused(refusal, "in use differs",
                rf"ERROR: {re.escape(named)} in \S+ differ from the files in", runtime(component))  # fmt: skip
        typed(f"20-manual-move-{component}", "certificate-move-" + component)
        recovered(f"20-manual-runtime-{component}", refusal,
                  lambda out, c=component: manual_run.check_runtime(
                      out, values, {c: fixed_versions[c]}, fixed_versions, builds=corrected))  # fmt: skip
        guest(f"20-certificates-in-use-{component}", "certificates-in-use")
        works("20-" + component, kept=False)
        run.step(f"20-replaced-{component}", lambda r=refusal, c=component: check_replaced(
            refusals.states[r], refusals.state(), c))  # fmt: skip
        typed(f"20-manual-delete-{component}", "certificate-delete", component)
        run.step(f"20-deleted-{component}", lambda c=component: require(
            not any(name.startswith(f"state/{c}/old/") for name in refusals.state()["files"]),
            "the earlier files were not deleted"))  # fmt: skip
    guest("21-launch-audit", "launch-audit-check")
    guest("21-offline", "offline")
    refusals.finish()
    run.finished = True
