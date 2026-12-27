"""Upgrade PROD from a real earlier delivery to this checkout's.

The earlier delivery is built from its own revision with that revision's build
command, and installed with its own tools, following its own manual. The checkout
under test is then delivered as the next build in three steps: the tools alone, one
component, and the whole product. Data, credentials and configuration made under the
earlier delivery must survive each step and a reboot.

DEV steps are scripts here; checks of PROD are remote.sh actions or compare the
host's own answers with what the scenario delivered.
"""

import re
import shlex

import manual_run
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
        re.findall(r"<!-- operator: ([a-z-]+) -->\n```sh\n(.*?)\n```", text, re.DOTALL)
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
(cd dist/delivery && for name in *; do echo "RPM $(sha256sum "$name")"; done)
"""


def earlier_source_script(base, revision):
    return f"""set -euo pipefail
cd {shlex.quote(base)}
git clone -q src earlier
git -C earlier checkout -q --detach {shlex.quote(revision)}
test "$(git -C earlier rev-parse HEAD)" = {shlex.quote(revision)}
"""


def credentials_script(base, host):
    """The demo supplier's credentials, made on DEV by the earlier revision's script."""
    return f"""set -euo pipefail
cd {shlex.quote(base)}
for component in {" ".join(CREDENTIALS)}; do
    bash earlier/dev/generate-certificates.sh --root "$PWD/medium" "$component" {shlex.quote(host)}
done
(cd medium && find . -type f | LC_ALL=C sort)
"""


def rpm_names(product, tools, versions, build):
    """The file names a delivery of versions ({component: version}) must hold."""
    names = {
        f"{product}-{component}-{version}-{build}-{version.replace('-', '~')}-{build}.noarch.rpm"
        for component, version in versions.items()
    }
    return names | ({f"{product}-tools-{tools}-1.noarch.rpm"} if tools else set())


def digests(output, expected):
    """{RPM name: SHA-256} of a delivery_script run, which built exactly expected."""
    found = {
        line.split()[2]: line.split()[1]
        for line in manual_run.lines(output)
        if line.startswith("RPM ")
    }
    require(set(found) == expected, f"the build delivered {sorted(found)}")
    return found


def check_image(content, rpms):
    """An image holds exactly rpms; anything else is a delivered credential."""
    files = {path for path in content if "/" not in path and content[path] == "f"}
    require(files == rpms, f"the image holds {sorted(files)}")
    others = [
        path
        for path in content
        if path not in files
        and not re.fullmatch(rf"({'|'.join(CREDENTIALS)})(/credentials(/.+)?)?", path)
    ]
    require(not others, "the image also holds " + ", ".join(sorted(others)))


INVENTORY = "rpm -qa --queryformat '%{NAME} %{VERSION}-%{RELEASE}\\n' | LC_ALL=C sort"


def check_inventory(output, before, product, tools, releases):
    """The product's packages are exactly tools and releases; others are as before.

    releases: (component, version, build) of every release that must be installed.
    before: the output on the host without the product.
    """
    expected = {f"{product}-tools {tools}-1"}
    for component, version, build in releases:
        name = release({"product": product}, component, version, build)
        expected.add(f"{name} {version.replace('-', '~')}-{build}")
    rows = set(filter(None, manual_run.lines(output)))
    ours = {row for row in rows if row.startswith(product + "-")}
    require(ours == expected, "the product's packages are " + "; ".join(sorted(ours)))
    others = (rows - ours) ^ set(filter(None, manual_run.lines(before)))
    require(not others, "other packages changed: " + "; ".join(sorted(others)))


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
    old_rpms = rpm_names(product, old_tools, old, BUILD)
    new_rpms = rpm_names(product, tools, new, CANDIDATE_BUILD)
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
            run.meta.setdefault("rpms_sha256", {})[tree] = digests(output, expected)

        run.step(name, action)

    content = {}

    def image(name, sources, rpms):
        """Write a medium on DEV with exactly rpms and send it to PROD."""

        def action():
            content[name] = manual_run.image_content(
                run.ssh("DEV", manual_run.image_script(base, name, sources))
            )
            check_image(content[name], rpms)

        run.step("04-image-" + name, action)
        run.step("05-transfer-" + name, lambda: run.transfer_image(name))

    def insert(step, name):
        run.step(
            step,
            lambda: manual_run.check_medium(
                run.ssh("PROD", manual_run.insert_script(base, name)), content[name]
            ),
        )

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
    run.step(
        "04-earlier-credentials",
        lambda: run.ssh("DEV", credentials_script(base, values["host"])),
    )
    build("04-delivery", "src", CANDIDATE_BUILD, new_rpms)
    guest("04-venv", "venv", role="DEV")
    image(
        "earlier",
        ["earlier/dist/delivery/*.rpm"] + ["medium/" + name for name in CREDENTIALS],
        old_rpms,
    )
    tools_rpm = f"{product}-tools-{tools}-1.noarch.rpm"
    image("tools", ["src/dist/delivery/" + tools_rpm], {tools_rpm})
    app1_rpms = rpm_names(product, "", {"app1": new["app1"]}, CANDIDATE_BUILD)
    image("app1", ["src/dist/delivery/" + name for name in app1_rpms], app1_rpms)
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
    data_kept("07-earlier", after=False)

    # The tools alone: the earlier components keep running, untouched.
    guest("08-record", "upgrade-record")
    insert("08-insert-tools", "tools")
    manual("08-manual-admin-tools", "admin",
           check=lambda out: manual_run.check_tools_upgrade(out, values, tools, []))  # fmt: skip
    manual("08-manual-umount", "umount")
    inventory("08-packages", tools, releases(old, BUILD))
    manual("08-manual-runtime", "runtime",
           check=lambda out: manual_run.check_runtime(out, values, {}, old))  # fmt: skip
    guest("08-unchanged", "upgrade-unchanged")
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
    guest("09-siblings-unchanged", "upgrade-siblings", bundle="app1")
    data_kept("09")

    # The whole product. The same admin run retires app1's earlier release, which
    # nothing uses any longer; repeated after the installation it retires the rest.
    rest = {name: version for name, version in new.items() if name != "app1"}
    old_rest = {name: version for name, version in old.items() if name != "app1"}
    insert("10-insert-product", "product")
    manual("10-manual-admin", "admin",
           check=lambda out: manual_run.check_admin_first(out, values, rest, new_builds))  # fmt: skip
    inventory("10-packages", tools,
              [*releases(old_rest, BUILD), *releases(new, CANDIDATE_BUILD)])  # fmt: skip
    manual("10-manual-runtime", "runtime",
           check=lambda out: manual_run.check_runtime(
               out, values, rest, new, builds=new_builds))  # fmt: skip
    data_kept("10")
    manual("10-manual-admin-retire", "admin")
    manual("10-manual-umount", "umount")
    inventory("10-packages-retired", tools, releases(new, CANDIDATE_BUILD))

    # What was upgraded must also be what starts.
    guest("11-launch-audit", "launch-audit-check")
    run.step("11-reboot", run.reboot)
    guest("11-wait-boot-service", "wait-boot-service")
    guest("11-offline", "offline")
    data_kept("11")
    inventory("11-packages", tools, releases(new, CANDIDATE_BUILD))
    run.finished = True
