"""Refuse the operator's commands on PROD and follow the manual to a working end.

Each command here is refused for a cause an operator can meet: a component or a
credential that was not delivered, two contents under one name, a dependency that is
still in use or not back yet, a full disk, a lost connection. The step that is
refused must name the cause, have a row in the manual and change nothing else. The
manual's remedy is then carried out by the role it names, and exactly the same
command must pass (Refusals).

The product's directory is a file system of its own, so that it can be filled without
taking the space the host's audit log needs.
"""

import contextlib
import json
import re
import shlex
from collections import Counter

import manual_run
import upgrade_run
from manual_run import BUILD, MANUAL, MOUNT, ROOT, release, require
from upgrade_run import COMPONENTS, CREDENTIALS, INVENTORY, differences

# app1's next delivery: the same content as a new build.
NEXT_BUILD = "2"
WEB_KEY = "platform/credentials/web/web.key"
# The files an installation makes itself: 32 characters, written once.
GENERATED = {
    "identity": ("audit/key", "identity-db/password"),
    "app1": ("database/password", "todo/session-key", "report/password"),
}
GENERATED_SIZE = 32
# Python, Podman's database, and RPM or dnf before a transaction.
DISK_FULL = r"[Nn]o space left on device|disk is full|more space (needed )?on the "
DISK_FULL_ROW = "`... No space left on device`"


def generated(component):
    """The paths of component's generated secrets, as recovery-state names them."""
    return [f"state/{component}/credentials/{name}" for name in GENERATED[component]]


def check_documented(row, text=None):
    """The manual's table of messages has a row for this refusal."""
    text = MANUAL.read_text() if text is None else text
    first = [line.split(" | ")[0] for line in text.splitlines() if line[:2] == "| "]
    require(any(row in cell for cell in first), "the manual has no row for " + row)


def check_refused(output, values, reason):
    """The refusal gives its reason, shows no private key and claims no success."""
    require(re.search(reason, output), "the refusal does not say: " + reason)
    require("PRIVATE KEY" not in output, "credential content printed")
    passed = f"PASS: {values['product']}(-admin)? completed"
    require(not re.search(passed, output), "the refused command passed")


def check_remedied(output, reason):
    """The remedy led on: the same command is not refused for the same reason."""
    require(
        not re.search(reason, output),
        "the documented remedy leads to the same refusal again: " + reason,
    )


def check_unchanged(before, now, allowed=()):
    """Only files below the allowed paths differ; names only, the states are private."""
    files = [
        name
        for name in differences(before["files"], now["files"])
        if not name.startswith(tuple(allowed))
    ]
    require(not files, "files changed: " + ", ".join(files))
    containers = differences(before["containers"], now["containers"])
    require(
        not containers, "containers started again or gone: " + ", ".join(containers)
    )
    volumes = sorted(set(before["volumes"]) ^ set(now["volumes"]))
    require(not volumes, "volumes changed: " + ", ".join(volumes))


def check_same_packages(before, now):
    """No package of the host was installed or removed."""
    rows, earlier = (Counter(manual_run.lines(output)) for output in (now, before))
    changed = (rows - earlier) + (earlier - rows)
    require(not changed, "packages changed: " + ", ".join(sorted(changed)))


def check_generated(state, paths):
    """Each generated secret is there and complete."""
    for path in paths:
        require(path in state["files"], path + " was not made")
        size = state["files"][path][1]
        require(size == GENERATED_SIZE, f"{path} is incomplete: {size} characters")


def check_deleted(before, now, component):
    """component's directory and volumes are gone; the others' and theirs are not."""
    left = [name for name in now["files"] if name.startswith(f"state/{component}/")]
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
        return kept | dict.fromkeys(volumes, True)

    changed = differences(others(before), others(now))
    require(not changed, "other data changed: " + ", ".join(changed))


def check_removed(output, values, names):
    """--remove: exactly these packages, then the end of the command."""
    printed = manual_run.lines(output)
    removed = [line for line in printed if line.startswith("[OK] removed ")]
    require(
        sorted(removed) == sorted("[OK] removed " + name for name in names),
        "removed: " + "; ".join(removed),
    )
    require(printed[-1] == f"PASS: {values['product']}-admin completed", "no PASS line")


def next_build_script(base):
    """app1's next build from a clone, beside the first build of the same source."""
    return f"""set -euo pipefail
cd {shlex.quote(base)}
git clone -q src next
cd next
./build-bundle.sh app1 --build {NEXT_BUILD}
{upgrade_run.digest_script("dist/delivery")}"""


def other_key_script(base):
    """Another web key than the supplier's, under the same name."""
    return f"""set -euo pipefail
umask 077
cd {shlex.quote(base)}
mkdir -p other-key/{WEB_KEY.rsplit("/", 1)[0]}
openssl genpkey -quiet -algorithm EC -pkeyopt ec_paramgen_curve:P-256 -out other-key/{WEB_KEY}
! cmp -s other-key/{WEB_KEY} medium/{WEB_KEY}
"""


class Refusals:
    """Commands that were refused, until the same command has passed.

    refused() and recovered() each run one step. A refusal stays open until a step
    names it as after=, which repeats its command: with nothing changed but what the
    operator did in between. finish() accepts no refusal that is still open.
    """

    def __init__(self, run, values):
        self.run, self.values = run, values
        self.open = {}  # step name: (manual step, its options, reason)
        self.states = {}  # step name: recovery-state after that refusal

    def state(self):
        """recovery-state's answer; it holds digests of private files, so no log."""
        return json.loads(self.run.guest("PROD", "recovery-state", log_stdout=False))

    def refused(self, name, row, reason, command=("", {}), after=None, allowed=(),
                answers=(), disk="", kept=(), stop=""):  # fmt: skip
        """The command stops for reason and changes nothing but below allowed.

        command: (manual step, options), or the one refused in the step after.
        disk: fill the product's file system with this action meanwhile.
        kept: generated secrets that must be there and complete all the same.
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
            now = self.state()
            check_unchanged(before, now, allowed)
            check_same_packages(packages, self.run.ssh("PROD", INVENTORY))
            check_generated(now, kept)
            self.states[name] = now

        self.run.step(name, action)

    def recovered(self, name, after, check, kept=()):
        """The command refused in the step after passes now; kept files are the same."""
        step, options, remedied = self.open.pop(after)

        def action():
            check(self.attempt(step, options, remedied))
            if kept:
                now = self.state()
                check_generated(now, kept)
                before = self.states[after]["files"]
                changed = [p for p in kept if before[p] != now["files"][p]]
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
                check_remedied(error.output, remedied)
            raise
        if remedied:
            check_remedied(output, remedied)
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
    run.meta["recovery"] = {"tools": tools, "components": versions, "app1_builds": [BUILD, NEXT_BUILD]}  # fmt: skip
    refusals = Refusals(run, values)
    refused, recovered = refusals.refused, refusals.recovered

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
            return next(iter(upgrade_run.rpm_names(product, tools, {}, build)))
        return next(iter(upgrade_run.rpm_names(product, "", only(component), build)))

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

    def of(component):
        """The credentials made for component."""
        return {path for path in credentials if path.startswith(component + "/")}

    def image(name, rpms=(), sources=(), files=lambda: set()):
        """Write a medium on DEV and send it to PROD.

        rpms: (folder, component, build) of each RPM. files: the credentials that
        sources, folders below base, must hold; known once DEV has made them.
        """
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

    def installed(name, with_builds):
        def action():
            state = json.loads(run.guest("PROD", "upgrade-state", log_stdout=False))
            upgrade_run.check_installed(state, versions, with_builds)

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

    # The supplier's deliveries, on DEV: the complete one, app1's next build, and a
    # platform built independently with other content under the same version and build.
    build("04-delivery", "src",
          lambda: run.ssh("DEV", upgrade_run.delivery_script(base, "src", BUILD)),
          [("tools",), *((component,) for component in COMPONENTS)])  # fmt: skip
    build("04-next-app1", "next", lambda: run.ssh("DEV", next_build_script(base)),
          [("tools",), ("app1", NEXT_BUILD)])  # fmt: skip
    build("04-other-platform", "other-platform", other_platform, [("tools",), ("platform",)])  # fmt: skip
    run.step("04-credentials", make_credentials)
    run.step("04-other-key", lambda: run.ssh("DEV", other_key_script(base)))
    guest("04-venv", "venv", role="DEV")
    image("without-identity", [("src", name) for name in ("tools", "platform", "app1", "help")])  # fmt: skip
    image("identity", [("src", "identity")])
    image("other-key", sources=["other-key/platform"], files=lambda: {WEB_KEY})
    image("credentials", sources=["medium/" + name for name in CREDENTIALS],
          files=lambda: credentials)  # fmt: skip
    image("next-app1", [("next", "app1", NEXT_BUILD)])
    image("other-platform", [("other-platform", "platform")])
    image("replacement", [("other-platform", "platform"), ("src", "identity"),
                          ("next", "app1", NEXT_BUILD), ("src", "help")])  # fmt: skip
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
        manual("06-manual-admin", "admin", delivered(["platform", "app1", "help"]),
               answers=[("Runtime account", values["account"]), ("HTTPS port", port_answer)])  # fmt: skip
    refused("07-manual-runtime-no-identity", "requires ..., which is not installed",
            "app1 requires identity, which is not installed", runtime("platform"))  # fmt: skip
    with medium("07", "identity"):
        manual("07-manual-admin-identity", "admin", delivered(["identity"]))
    refused("07-manual-runtime-no-credentials", "`Missing .../credentials/...`",
            r"ERROR: Missing \S+/state/platform/credentials/web",
            after="07-manual-runtime-no-identity", allowed=["state/platform/config.yaml"],
            answers=[("Public address", f"https://{values['host']}:{values['port']}"),
                     ("IP address", values["ip"])])  # fmt: skip
    # The first credentials the supplier sends hold a wrong key.
    with medium("07", "other-key"):
        manual("07-manual-admin-other-key", "admin", credentials_only(lambda: {WEB_KEY}))  # fmt: skip
    with medium("07", "credentials"):
        refused("07-manual-admin-credentials-differ", "already exist with other content",
                f"incoming/{WEB_KEY} already exist with other content; nothing was copied",
                ("admin", {}))  # fmt: skip
        remove_wrong_key("07-remove-first-key")
        refused("07-manual-admin-disk-full", DISK_FULL_ROW,
                r"incoming/\S+ could not be copied \(No space left on device\)",
                after="07-manual-admin-credentials-differ", disk="disk-full")  # fmt: skip
        recovered("07-manual-admin-credentials", "07-manual-admin-disk-full",
                  credentials_only(lambda: credentials))  # fmt: skip
    recovered("07-manual-runtime-platform", "07-manual-runtime-no-credentials",
              completed(["platform"], ["platform"]))  # fmt: skip

    # A full disk during installation: with room for the secrets but not the images,
    # then with none at all. The last repeat loses its connection on the way.
    refused("08-manual-runtime-disk-nearly-full", DISK_FULL_ROW, DISK_FULL,
            runtime("identity"), disk="disk-nearly-full", kept=generated("identity"),
            allowed=["state/identity/", "incoming/identity/"])  # fmt: skip
    recovered("08-manual-runtime-identity", "08-manual-runtime-disk-nearly-full",
              completed(["identity"], ["platform", "identity"]), kept=generated("identity"))  # fmt: skip
    app1_files = ["state/app1/", "incoming/app1/"]
    refused("09-manual-runtime-disk-full", DISK_FULL_ROW, DISK_FULL, runtime(),
            disk="disk-full", allowed=app1_files)  # fmt: skip
    refused("09-manual-runtime-interrupted", "`Interrupted; run the same command again",
            "INTERRUPTED: terminal closed", after="09-manual-runtime-disk-full",
            stop="Loaded image:", kept=generated("app1"),
            allowed=[*app1_files, "state/pending-operation.json", "state/metadata/app1.json"])  # fmt: skip
    recovered("09-manual-runtime-all", "09-manual-runtime-interrupted",
              completed(["app1", "help"], COMPONENTS), kept=generated("app1"))  # fmt: skip
    installed("10-installed", first_builds)
    guest("10-lab-ca", "upgrade-lab-ca")
    run.step("10-credentials", run.credentials)
    run.step("10-persistent-before", lambda: run.persistent_state("before"))
    guest("10-markers-create", "app1-markers-create", role="DEV")
    works("10", kept=False)

    # A credential in use is delivered again with other content.
    with medium("11", "other-key"):
        manual("11-manual-admin-other-key", "admin", credentials_only(lambda: {WEB_KEY}))  # fmt: skip
    refused("11-manual-runtime-key-differs", "differ from the files in",
            r"credentials/web/web\.key in \S+ differ from the files in", runtime("platform"))  # fmt: skip
    remove_wrong_key("11-remove-other-key")
    recovered("11-manual-runtime-platform", "11-manual-runtime-key-differs",
              completed(["platform"], COMPONENTS))  # fmt: skip

    # A full disk during an upgrade: for the packages, then for the new version. Its
    # images are already there, so this stops at the first record.
    with medium("12", "next-app1"):
        refused("12-manual-admin-disk-full", DISK_FULL_ROW, DISK_FULL, ("admin", {}),
                disk="disk-full")  # fmt: skip
        recovered("12-manual-admin-upgrade", "12-manual-admin-disk-full",
                  delivered(["app1"], builds))  # fmt: skip
    refused("12-manual-runtime-disk-full", DISK_FULL_ROW, DISK_FULL, runtime(),
            disk="disk-full")  # fmt: skip
    recovered("12-manual-runtime-upgrade", "12-manual-runtime-disk-full",
              completed(["app1"], COMPONENTS, with_builds=builds))  # fmt: skip
    installed("12-installed", builds)
    works("12")

    # The platform again under its version and build, with other content. Its remedy
    # takes every component that needs it with it, in the order the refusals give.
    with medium("13", "other-platform"):
        refused("13-manual-admin-other-content", "is installed with other content",
                re.escape(f"{release(values, 'platform', versions['platform'])} "
                          f"{versions['platform']} build {BUILD} is installed with other content"),
                ("admin", {}))  # fmt: skip
    works("13")
    refused("14-manual-uninstall-platform-required", "is still required by: ...",
            r"Platform is still required by: app1, help, identity\b", uninstall("platform"))  # fmt: skip
    refused("14-manual-uninstall-identity-required", "is still required by: ...",
            r"Identity is still required by: app1\b", uninstall("identity"))  # fmt: skip
    manual("14-manual-uninstall-app1", "uninstall", uninstalled("app1"), fill=uninstall("app1")[1]["fill"])  # fmt: skip
    recovered("14-manual-uninstall-identity", "14-manual-uninstall-identity-required", uninstalled("identity"))  # fmt: skip
    manual("14-manual-uninstall-help", "uninstall", uninstalled("help"), fill=uninstall("help")[1]["fill"])  # fmt: skip
    recovered("14-manual-uninstall-platform", "14-manual-uninstall-platform-required", uninstalled("platform"))  # fmt: skip
    refused("14-manual-remove-platform-required", "is required by ..., whose packages are still installed",
            "platform is required by app1, help, identity, whose packages are still installed",
            remove("platform"))  # fmt: skip
    refused("14-manual-remove-identity-required", "is required by ..., whose packages are still installed",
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
    refused("15-manual-runtime-no-platform", "`Install the separate ... bundle before installing ...`",
            "Install the separate platform bundle before installing app1", runtime("app1"))  # fmt: skip
    manual("15-manual-runtime-platform", "runtime",
           completed(["platform"], ["platform"], "app1, help, identity", builds), component="platform")  # fmt: skip
    refused("15-manual-runtime-no-identity", "`Install the separate ... bundle before installing ...`",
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
    refused("16-manual-runtime-no-credentials", "`Missing .../credentials/...`",
            r"ERROR: Missing .*/state/app1/credentials/", runtime("app1"),
            allowed=["state/app1/config.yaml"])  # fmt: skip
    with medium("16", "app1-credentials"):
        manual("16-manual-admin-credentials", "admin", credentials_only(lambda: of("app1")))  # fmt: skip
    recovered("16-manual-runtime-app1", "16-manual-runtime-no-credentials",
              completed(["app1"], COMPONENTS, with_builds=builds))  # fmt: skip
    installed("16-installed", builds)
    works("16", kept=False)
    guest("17-launch-audit", "launch-audit-check")
    guest("17-offline", "offline")
    refusals.finish()
    run.finished = True
