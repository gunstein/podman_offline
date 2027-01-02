"""Upgrade PROD from a real earlier delivery to this checkout's.

The earlier delivery is built from its own revision with that revision's build
command, and installed with its own tools, following its own manual. The checkout
under test is then delivered as the next build in three steps: the tools alone, one
component, and the whole product. Data, credentials and configuration made under the
earlier delivery must survive each step and a reboot.

DEV steps are scripts here; checks of PROD are remote.sh actions or compare the
host's own answers with what the scenario delivered.
"""

import json
import re
import shlex
from collections import Counter
from pathlib import PurePath

import disk_use
import manual_run
import walkthrough
from manual_run import BUILD, MOUNT, ROOT, release, require

# A database, sign-in, a proxy and a static site: the smallest set where each
# component has siblings to leave alone and app1 has data of its own.
COMPONENTS = ("platform", "identity", "app1", "help")
# The components the demo supplier delivers credentials for.
CREDENTIALS = ("platform", "identity", "app1")
# The same version can be in both deliveries, so the candidate is the next build.
CANDIDATE_BUILD = "2"
# The manual's steps an earlier edition must have, under the same IDs.
MANUAL_STEPS = ("tools", "admin", "umount", "runtime")


def number(version):
    """X.Y.Z as a tuple; a prerelease sorts before its final version."""
    core, _, label = version.partition("-")
    name, _, count = label.partition(".")
    return tuple(map(int, core.split("."))), not label, name, int(count or 0)


def manual_steps(text):
    """{step ID: command block} of MANUAL_STEPS in an earlier edition's text."""
    found = dict(
        re.findall(
            r"<!-- operator: ([a-z0-9-]+) -->\n```sh\n(.*?)\n```", text, re.DOTALL
        )
    )
    missing = sorted(set(MANUAL_STEPS) - set(found))
    require(not missing, "the earlier manual has no step " + ", ".join(missing))
    return {step: found[step] for step in MANUAL_STEPS}


def baseline(run, revision):
    """The earlier delivery, read from Git before any VM is changed.

    It must be an ancestor (the source bundle of HEAD holds it) with older tools
    and no newer component than this checkout: anything else is not an upgrade.
    """

    def git(*arguments):
        return run.command(["git", "-C", ROOT, *arguments])

    # Refused unless it is a hexadecimal revision: a branch can move.
    require(
        re.fullmatch(r"[0-9a-f]{7,40}", revision),
        "--upgrade-from takes a commit ID, not a name",
    )
    commit = git("rev-parse", "--verify", revision + "^{commit}").strip()
    git("merge-base", "--is-ancestor", commit, "HEAD")
    tools = git("show", commit + ":tools/VERSION").strip()
    current = (ROOT / "tools/VERSION").read_text().strip()
    require(
        number(tools) < number(current),
        f"the tools of {revision} are {tools}, not older than {current}",
    )
    versions = {}
    for component in COMPONENTS:
        path = f"components/{component}/component.yaml"
        versions[component] = manual_run.declared_version(
            git("show", commit + ":" + path), path + " of " + revision
        )
        candidate = manual_run.demo_version(component)
        require(
            number(versions[component]) <= number(candidate),
            f"{component} {versions[component]} of {revision} is newer than {candidate}",
        )
        # A build requires at least the platform and identity it was built with, so
        # with a newer one app1 cannot be upgraded alone, before them.
        require(
            component not in ("platform", "identity")
            or versions[component] == candidate,
            f"{component} is {versions[component]} in {revision} and {candidate} here; "
            "this scenario upgrades app1 before it",
        )
    return {
        "revision": commit,
        "tools": tools,
        "versions": versions,
        "manual": manual_steps(git("show", commit + ":docs/PRODUCTION-INSTALL.md")),
    }


def delivery_script(base, tree, build):
    """Build tree's own images and one delivery of COMPONENTS on DEV; print digests."""
    return f"""set -euo pipefail
cd {shlex.quote(base)}/{tree}
git rev-parse HEAD
./dev/build-images.sh
./dev/pull-images.sh
./build-bundle.sh {" ".join(COMPONENTS)} --build {build}
{digest_script("dist/delivery")}"""


def digest_script(folder):
    """One RPM line for each package in folder, as digests reads them."""
    return f"""cd {shlex.quote(folder)}
for name in *.rpm; do echo "RPM $(sha256sum "$name")"; done
"""


def earlier_source_script(base, revision):
    return f"""set -euo pipefail
cd {shlex.quote(base)}
git clone -q src earlier
git -C earlier checkout -q --detach {shlex.quote(revision)}
test "$(git -C earlier rev-parse HEAD)" = {shlex.quote(revision)}
"""


def credentials_script(base, host, tree="earlier", components=CREDENTIALS):
    """The demo supplier's credentials, made on DEV by the script in tree."""
    return f"""set -euo pipefail
cd {shlex.quote(base)}
for component in {" ".join(components)}; do
    bash {tree}/dev/generate-certificates.sh --root "$PWD/medium" "$component" {shlex.quote(host)}
done
(cd medium && find . -type f | LC_ALL=C sort)
"""


def rpm_names(product, tools, versions, build):
    """The file names a delivery of versions ({component: version}) must hold.

    Without the releases' content IDs, as manual_run.lines gives them.

    tools: the tools RPM's name there, or "" without one.
    """
    names = {
        f"{product}-{component}-{version}-{build}-{version.replace('-', '~')}-{build}.noarch.rpm"
        for component, version in versions.items()
    }
    return names | ({tools} if tools else set())


def digests(output, expected):
    """{RPM name: SHA-256} of a digest_script run, which found exactly expected."""
    found = {
        line.split()[2]: line.split()[1]
        for line in manual_run.lines(output)
        if line.startswith("RPM ")
    }
    require(set(found) == expected, f"the RPM files are {sorted(found)}")
    return found


def credential_files(output, components=CREDENTIALS):
    """The delivered credentials of a credentials_script run: paths on the medium."""
    made = {line[2:] for line in manual_run.lines(output) if line.startswith("./")}
    # The supplier's CA stays on DEV.
    made = {path for path in made if not path.startswith("PKI/")}
    found = {
        path
        for path in made
        if path.split("/")[0] in components and path.split("/")[1] == "credentials"
    }
    require(made == found, "unexpected files made: " + ", ".join(sorted(made - found)))
    missing = set(components) - {path.split("/")[0] for path in found}
    require(not missing, "no credentials were made for " + ", ".join(sorted(missing)))
    return found


def check_image(content, expected):
    """An image holds exactly the expected files, in their own folders."""
    files = {path for path in content if content[path] != "d"}
    require(
        files == expected and all(content[path] == "f" for path in files),
        "the image differs in " + ", ".join(sorted(files ^ expected)),
    )
    folders = {str(parent) for path in expected for parent in PurePath(path).parents}
    others = {path for path in content if content[path] == "d"} - folders
    require(not others, "the image also holds " + ", ".join(sorted(others)))


# With architecture: two packages can differ only in that.
INVENTORY = (
    "rpm -qa --queryformat '%{NAME} %{EPOCH}:%{VERSION}-%{RELEASE}.%{ARCH}\\n'"
    " | LC_ALL=C sort"
)


def check_delivered(output, expected):
    """The RPM files of a digest_script run are the ones DEV built: {name: digest}."""
    found = digests(output, set(expected))
    changed = sorted(name for name in expected if found[name] != expected[name])
    require(not changed, "not the file DEV built: " + ", ".join(changed))


def package_rows(product, tools, releases):
    """The INVENTORY lines of the tools and of releases (component, version, build)."""
    rows = [f"{product}-tools (none):{tools}-1.noarch"]
    for component, version, build in releases:
        name = release({"product": product}, component, version, build)
        rows.append(f"{name} (none):{version.replace('-', '~')}-{build}.noarch")
    return rows


def check_inventory(output, before, product, tools, releases):
    """The product's packages are exactly tools and releases; others are as before.

    releases: (component, version, build) of every release that must be installed.
    before: the output on the host without the product.
    """
    expected = Counter(package_rows(product, tools, releases))
    # Counted: a package that was installed twice and is now there once is lost.
    rows = Counter(filter(None, manual_run.lines(output)))
    ours = Counter(
        {row: count for row, count in rows.items() if row.startswith(product + "-")}
    )
    require(
        ours == expected,
        "the product's packages are " + "; ".join(sorted(ours.elements())),
    )
    others, earlier = rows - ours, Counter(filter(None, manual_run.lines(before)))
    changed = (others - earlier) + (earlier - others)
    require(not changed, "other packages changed: " + "; ".join(sorted(changed)))


def check_installed(state, versions, builds):
    """Exactly versions are completely installed, and each runs its release's images.

    state: what remote.sh's upgrade-state answered. An image is compared by its ID,
    since both deliveries can use the same tag.
    """
    status = state["status"]
    # A list, so that a component named twice is not taken as one.
    rows = sorted(
        (row["name"], str(row["version"]), str(row["build"]))
        for row in status["components"]
    )
    expected = sorted((name, versions[name], builds[name]) for name in versions)
    require(rows == expected, f"installed components: {rows}")
    for row in status["components"]:
        require(
            row["complete"] and row["state"] == "active",
            f"{row['name']} is not complete and active",
        )
    require(
        status["pending"] is None and not status["uninstalled"],
        "an operation is pending or a component is uninstalled",
    )
    others = [
        row["name"] for row in state["containers"] if row["component"] not in versions
    ]
    require(not others, "containers of no component: " + ", ".join(others))
    for component in versions:
        own = [row for row in state["containers"] if row["component"] == component]
        delivered = state["expected"][component]
        require(delivered["containers"], f"{component}'s release names no container")
        running = {row["name"]: row["image"] for row in own if row["kind"] == "app"}
        different = differences(delivered["containers"], running)
        require(
            not different,
            f"{component}: missing, unexpected or with another image than its "
            "release's: " + ", ".join(different),
        )
        infra = sorted(row["pod"] for row in own if row["kind"] == "infra")
        require(infra == sorted(delivered["pods"]), f"{component} has the pods {infra}")
        services = [row for row in own if row["kind"] == "service"]
        require(
            len(services) == 1, f"{component} has {len(services)} service containers"
        )


def own_files(product, component):
    """The files an upgrade of component writes; its settings are not among them."""
    unit = f"config/containers/systemd/{product}-{component}"
    records = f"installed/{component}", f"metadata/{component}.json", f"environment/{component}.json"  # fmt: skip
    return {unit + ".kube", unit + ".yaml", *("state/" + name for name in records)}


def differences(before, now):
    """The names whose values differ between two dicts, without the values."""
    names = sorted(set(before) | set(now))
    return [name for name in names if before.get(name) != now.get(name)]


def check_changes(before, now, product, upgraded=""):
    """Only the upgraded component changed and restarted; without one, nothing did.

    Reports names only: the states hold digests of private files.
    """
    allowed = own_files(product, upgraded) if upgraded else set()
    changed = differences(before["files"], now["files"])
    files = [name for name in changed if name not in allowed]
    require(not files, "files changed: " + ", ".join(files))
    units = differences(before["units"], now["units"])
    require(units == ([upgraded] if upgraded else []),
            "services started again: " + (", ".join(units) or "none"))  # fmt: skip

    def containers(state, own):
        """{ID: start time} of the upgraded component's containers, or of all others."""
        return {
            row["id"]: row["started"]
            for row in state["containers"]
            if own == (row["component"] == upgraded)
        }

    names = {
        row["id"]: f"{row['component']} {row['kind']} {row['name']}"
        for state in (before, now)
        for row in state["containers"]
    }
    others = differences(containers(before, False), containers(now, False))
    require(not others,
            "containers started again or gone: " + ", ".join(names[i] for i in others))  # fmt: skip
    kept = set(containers(before, True)) & set(containers(now, True))
    require(not kept, "not replaced: " + ", ".join(sorted(names[i] for i in kept)))


def execute(run, earlier):
    """The --upgrade-from scenario; earlier is what baseline() returned."""
    product, base = run.product, "podman-offline-acceptance/" + run.id
    values = {
        "delivery": MOUNT,
        "account": product[:27] + "-ops",  # as remote.sh: not named after the product
        "host": run.cfg["PROD_HOST"],
        "ip": run.cfg["PROD_IP"],
        "port": run.cfg["HTTPS_PORT"],
        "product": product,
    }
    old = earlier["versions"]
    new = {component: manual_run.demo_version(component) for component in COMPONENTS}
    old_tools = earlier["tools"]
    tools = (ROOT / "tools/VERSION").read_text().strip()
    old_builds = dict.fromkeys(COMPONENTS, BUILD)
    new_builds = dict.fromkeys(COMPONENTS, CANDIDATE_BUILD)
    tools_rpm = product + "-tools.rpm"
    # The earlier manual installs the tools by this name, or by a pattern for a name
    # with the version in it.
    old_tools_rpm = tools_rpm
    if "/mnt/myproduct-tools.rpm" not in earlier["manual"]["tools"]:
        old_tools_rpm = f"{product}-tools-{old_tools}-1.noarch.rpm"
    old_rpms = rpm_names(product, old_tools_rpm, old, BUILD)
    new_rpms = rpm_names(product, tools_rpm, new, CANDIDATE_BUILD)
    run.meta["upgrade_from"] = {
        "revision": earlier["revision"],
        "tools": [old_tools, tools],
        "components": {name: [old[name], new[name]] for name in COMPONENTS},
        "builds": [BUILD, CANDIDATE_BUILD],
    }

    def guest(name, action, role="PROD", **options):
        run.step(name, lambda: run.guest(role, action, **options))

    def manual(name, step, check=None, answers=(), old_manual=False):
        """One step of the manual, today's or the earlier edition's."""
        block = earlier["manual"][step] if old_manual else None

        def action():
            output = manual_run.run_step(run, step, values, answers, block=block)
            if check:
                check(output)

        run.step(name, action)

    def build(name, tree, build_number, expected):
        def action():
            output = run.ssh("DEV", delivery_script(base, tree, build_number))
            found = digests(output, expected)
            delivered[tree] = found
            run.meta.setdefault("rpms_sha256", {})[tree] = found

        run.step(name, action)

    content = {}
    delivered = {}  # by source tree: the tools can have one file name in both
    reviewed = {}  # what the checks after a walkthrough compare

    def credentials():
        output = run.ssh("DEV", credentials_script(base, values["host"]))
        content["credentials"] = credential_files(output)

    def image(name, sources, rpms, with_credentials=False):
        """Write a medium on DEV with exactly these files and send it to PROD."""

        def action():
            content[name] = manual_run.image_content(
                run.ssh("DEV", manual_run.image_script(base, name, sources))
            )
            check_image(
                content[name],
                rpms | (content["credentials"] if with_credentials else set()),
            )

        run.step("04-image-" + name, action)
        run.step("05-transfer-" + name, lambda: run.transfer_image(name))

    def insert(step, name):
        def action():
            manual_run.check_medium(
                run.ssh("PROD", manual_run.insert_script(base, name)), content[name]
            )
            # The RPM files PROD reads are the ones DEV built.
            built = delivered["earlier" if name == "earlier" else "src"]
            rpms = {path for path in content[name] if path.endswith(".rpm")}
            check_delivered(
                run.ssh("PROD", digest_script(MOUNT)),
                {path: built[path] for path in rpms},
            )

        run.step(step, action)

    before = {}

    def inventory(name, tools_version, releases):
        """The whole package inventory, and every product package undamaged."""

        def action():
            output = run.ssh("PROD", INVENTORY)
            check_inventory(
                output, before["packages"], product, tools_version, releases
            )
            run.ssh("PROD", f"rpm -qa '{product}-*' | xargs rpm -V")

        run.step(name, action)

    recorded = {}

    def installed(name, versions, builds, upgraded=None):
        """versions run at builds; upgraded names what alone changed since the last
        installed step ("" for nothing, None when anything may have)."""

        def action():
            now = json.loads(run.guest("PROD", "upgrade-state", log_stdout=False))
            check_installed(now, versions, builds)
            if upgraded is not None:
                check_changes(recorded["state"], now, product, upgraded)
            recorded["state"] = now

        run.step(name, action)

    def releases(versions, build_number):
        return [(name, version, build_number) for name, version in versions.items()]

    def data_kept(prefix, after=True):
        """The product works for its users and holds what they had before."""
        guest(prefix + "-check", "check")
        guest(prefix + "-database-auth", "database-auth")
        if after:
            run.step(prefix + "-persistent", lambda: run.persistent_state("after"))
        guest(prefix + "-e2e", "app1-e2e", role="DEV")
        guest(prefix + "-markers", "app1-markers-check", role="DEV")

    # Both deliveries, each from its own source. The earlier one is complete before
    # the candidate's images are built: both can use the same image tags.
    run.step(
        "03-earlier-source",
        lambda: run.ssh("DEV", earlier_source_script(base, earlier["revision"])),
    )
    build("04-earlier-delivery", "earlier", BUILD, old_rpms)
    run.step("04-earlier-credentials", credentials)
    build("04-delivery", "src", CANDIDATE_BUILD, new_rpms)
    guest("04-venv", "venv", role="DEV")
    if run.walkthrough:
        old = {name: old[name] for name in COMPONENTS if name != walkthrough.ADDED}
        old_rpms = rpm_names(product, old_tools_rpm, old, BUILD)
    image(
        "earlier",
        ["earlier/dist/delivery/" + name for name in sorted(old_rpms)]
        + ["medium/" + name for name in CREDENTIALS],
        old_rpms,
        with_credentials=True,
    )
    if run.walkthrough:
        replaced = ("platform", "identity") if run.two_certificates else ("platform",)

        def new_certificates():
            # The answer holds digests of private files.
            script = walkthrough.certificate_script(base, values["host"], replaced)
            output = run.ssh("DEV", script, log_stdout=False)
            reviewed["delivered"] = walkthrough.delivered_certificates(output, replaced)

        run.step("04-new-certificates", new_certificates)
        image("new", ["src/dist/delivery/*.rpm", *("new/" + name for name in replaced)],
              new_rpms | set(manual_run.certificates(*replaced)))  # fmt: skip
    else:
        image("tools", ["src/dist/delivery/" + tools_rpm], {tools_rpm})
        app1_rpms = rpm_names(product, "", {"app1": new["app1"]}, CANDIDATE_BUILD)
        image(
            "app1",
            [manual_run.rpm_source("src/dist/delivery/" + name) for name in app1_rpms],
            app1_rpms,
        )
        image("product", ["src/dist/delivery/*.rpm"], new_rpms)
    run.step("05-transfer-medium", run.transfer_medium)
    guest("05-strict-umask", "rpm-strict-umask")

    # The earlier delivery, installed as its own manual says and then used.
    def record_packages():
        before["packages"] = run.ssh("PROD", INVENTORY)
        require(product + "-" not in before["packages"], "PROD is not a clean host")

    run.step("06-packages-before", record_packages)
    guest("06-account-created", "admin-baseline")
    run.step("06-runtime-login-key", lambda: manual_run.runtime_login(run, values))
    insert("06-insert-earlier", "earlier")
    manual("06-earlier-tools", "tools", old_manual=True,
           check=lambda out: require("Complete!" in out, "dnf did not complete"),
           answers=[("Is this ok", "y")])  # fmt: skip
    port_answer = "" if values["port"] == "8443" else values["port"]
    manual("06-earlier-admin", "admin", old_manual=True,
           check=lambda out: manual_run.check_admin_first(out, values, old),
           answers=[("Runtime account", values["account"]), ("HTTPS port", port_answer)])  # fmt: skip
    manual("06-earlier-umount", "umount", old_manual=True)
    manual("07-earlier-runtime", "runtime", old_manual=True,
           check=lambda out: manual_run.check_runtime(out, values, old, old, asked=True),
           answers=[("Public address", f"https://{values['host']}:{values['port']}"),
                    ("IP address", values["ip"])])  # fmt: skip
    inventory("07-earlier-packages", old_tools, releases(old, BUILD))
    guest("07-lab-ca", "upgrade-lab-ca")
    run.step("07-credentials", run.credentials)
    run.step("07-persistent-before", lambda: run.persistent_state("before"))
    guest("07-markers-create", "app1-markers-create", role="DEV")
    if run.walkthrough:
        installed("07-earlier-installed", old, old_builds)

        def attach():
            output = run.ssh("PROD", walkthrough.attach_script(base, "new"))
            reviewed["device"] = walkthrough.attached_device(output)

        def folder():
            reviewed["before"] = recorded["state"]
            reviewed["folder"] = walkthrough.write_folder(
                run, values, old, reviewed["device"], replaced
            )

        run.step("08-insert-new", attach)
        run.step("08-reviewer-folder", folder)
        run.step("08-walkthrough", lambda: walkthrough.wait(run, reviewed["folder"]))

        def read_state():
            answer = run.guest("PROD", "upgrade-state", log_stdout=False)
            reviewed["now"] = json.loads(answer)

        def compare(check):
            """check of what was recorded; it fails when the state was not read."""

            def action():
                require("now" in reviewed, "not checked: the state was not read")
                check(reviewed["before"], reviewed["now"])

            return action

        packages = package_rows(product, tools, releases(new, CANDIDATE_BUILD))
        walkthrough.check_result(run, [
            ("09-state", read_state),
            ("09-installed", compare(
                lambda _, now: check_installed(now, new, new_builds))),
            ("09-packages", lambda: walkthrough.check_packages(
                run.ssh("PROD", INVENTORY), packages)),
            ("09-kept", compare(
                lambda before, now: walkthrough.check_kept(
                    reviewed["delivered"], before, now))),
            ("09-certificates", compare(
                lambda _, now: walkthrough.check_certificates(reviewed["delivered"], now))),
            ("09-certificates-in-use", lambda: run.guest("PROD", "certificates-in-use")),
            ("09-old-keys-deleted", compare(
                lambda before, now: walkthrough.check_old_deleted(
                    reviewed["delivered"], before, now))),
            ("09-check", lambda: run.guest("PROD", "check")),
            ("09-database-auth", lambda: run.guest("PROD", "database-auth")),
            ("09-e2e", lambda: run.guest("DEV", "app1-e2e")),
            ("09-markers", lambda: run.guest("DEV", "app1-markers-check")),
        ])  # fmt: skip
        run.finished = True
        return
    data_kept("07-earlier", after=False)

    # The tools alone: the earlier components keep running, untouched.
    installed("07-earlier-installed", old, old_builds)
    insert("08-insert-tools", "tools")
    manual("08-manual-admin-tools", "admin",
           check=lambda out: manual_run.check_tools_upgrade(out, values, tools, []))  # fmt: skip
    manual("08-manual-umount", "umount")
    inventory("08-packages", tools, releases(old, BUILD))
    manual("08-manual-runtime", "runtime",
           check=lambda out: manual_run.check_runtime(out, values, {}, old))  # fmt: skip
    installed("08-nothing-changed", old, old_builds, upgraded="")
    data_kept("08")

    # One component: its siblings keep running, untouched.
    mixed = {**old, "app1": new["app1"]}
    mixed_builds = {**old_builds, "app1": CANDIDATE_BUILD}
    insert("09-insert-app1", "app1")
    manual("09-manual-admin-app1", "admin",
           check=lambda out: manual_run.check_admin_first(
               out, values, {"app1": new["app1"]}, new_builds))  # fmt: skip
    manual("09-manual-umount", "umount")
    inventory("09-packages", tools,
              [*releases(old, BUILD), ("app1", new["app1"], CANDIDATE_BUILD)])  # fmt: skip
    manual("09-manual-runtime", "runtime",
           check=lambda out: manual_run.check_runtime(
               out, values, {"app1": new["app1"]}, mixed, builds=mixed_builds))  # fmt: skip
    installed("09-only-app1-changed", mixed, mixed_builds, upgraded="app1")
    data_kept("09")

    # The whole product. The same admin run retires app1's earlier release, which
    # nothing uses any longer; repeated after the installation it retires the rest.
    rest = {name: version for name, version in new.items() if name != "app1"}
    old_rest = {name: version for name, version in old.items() if name != "app1"}
    upgraded = [manual_run.release(values, name, version, CANDIDATE_BUILD)
                for name, version in rest.items()]  # fmt: skip
    insert("10-insert-product", "product")
    run.step("10-disk-watch-admin", lambda: disk_use.start(run))
    manual("10-manual-admin", "admin",
           check=lambda out: manual_run.check_admin_first(out, values, rest, new_builds))  # fmt: skip
    run.step("10-disk-use-admin", lambda: disk_use.record(
        run, "10-manual-admin", "packages", upgraded))  # fmt: skip
    inventory("10-packages", tools,
              [*releases(old_rest, BUILD), *releases(new, CANDIDATE_BUILD)])  # fmt: skip
    manual("10-manual-umount", "umount")
    run.step("10-disk-watch-runtime", lambda: disk_use.start(run))
    manual("10-manual-runtime", "runtime",
           check=lambda out: manual_run.check_runtime(
               out, values, rest, new, builds=new_builds))  # fmt: skip
    run.step("10-disk-use-runtime", lambda: disk_use.record(
        run, "10-manual-runtime", "images", upgraded))  # fmt: skip
    installed("10-installed", new, new_builds)
    data_kept("10")
    insert("10-insert-product-again", "product")
    manual("10-manual-admin-retire", "admin")
    manual("10-manual-umount-again", "umount")
    inventory("10-packages-retired", tools, releases(new, CANDIDATE_BUILD))

    # What was upgraded must also be what starts.
    guest("11-launch-audit", "launch-audit-check")
    run.step("11-reboot", run.reboot)
    guest("11-wait-boot-service", "wait-boot-service")
    # Before any command that could repair it.
    installed("11-installed", new, new_builds)
    guest("11-offline", "offline")
    data_kept("11")
    inventory("11-packages", tools, releases(new, CANDIDATE_BUILD))
    run.finished = True
