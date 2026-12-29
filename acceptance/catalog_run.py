"""Deliver every component of the catalog together, from one build to offline PROD.

One ./build-bundle.sh, one medium, one administrator command and one runtime command
with an environment file, as the manual has them. The same delivery and commands then
change nothing, and everything still runs after a reboot.

What must be installed and running comes from the checkout's bundles.yaml alone, so a
component that is lost on the way, or never delivered, fails the run. PROBES are the
demo's own checks and know the demo's components.
"""

import json
import shlex

import disk_use
import manual_run
import upgrade_run
from manual_run import BUILD, MOUNT, ROOT, require
from upgrade_run import INVENTORY, differences

NAME = "catalog"
# The components the demo supplier delivers credentials for.
CREDENTIALS = ("platform", "identity", "app1", "app2", "app3")
# What the demo's users and services do: (step suffix, role, remote.sh action).
PROBES = (
    ("database-auth", "PROD", "database-auth"),
    ("app3-registration", "PROD", "whoami-api-registration"),
    # Sign-in and to-do items in app1 and app2, and every page of Help.
    ("todo-help-e2e", "DEV", "prod-e2e"),
    ("app3-e2e", "DEV", "whoami-e2e"),
)


def inputs_script(base):
    return f"""set -euo pipefail
cd {shlex.quote(base)}/src
python3 -B acceptance/catalog_inputs.py
"""


def build_script(base):
    """Build the whole catalog; print each delivered file's digest and package.

    dotglob: a hidden file in the delivery is reported too.
    """
    return f"""set -euo pipefail
cd {shlex.quote(base)}/src
./build-bundle.sh
shopt -s dotglob
{upgrade_run.digest_script("dist/delivery")}for name in *; do
    echo "PACKAGE $name $(rpm -qp --queryformat '%{{NAME}}-%{{VERSION}}-%{{RELEASE}}.%{{ARCH}}' "$name")"
done
"""


def check_same_credentials(output, components):
    """The delivery's credentials match those in state/, so none asks for an install."""
    require("WARNING:" not in output, "the same credentials gave a warning")
    for component in components:
        require(f"[OK] {component}: the delivered credential files match those in " in output,
                f"{component}'s delivered copies were not removed")  # fmt: skip


def environment_script(account, product):
    """Print the environment file as PROD has it, as one JSON object."""
    path = f"/var/lib/{product}/state/prod1.yaml"
    return f"""set -euo pipefail
sudo -n -H -u {shlex.quote(account)} cat {shlex.quote(path)} \\
    | python3 -c 'import json, sys, yaml; print(json.dumps(yaml.safe_load(sys.stdin)))'
"""


def check_packages(output, expected, tools):
    """Each delivered file holds the package its name says; tools: (file, package)."""
    found = {
        tuple(line.split()[1:])
        for line in manual_run.lines(output)
        if line.startswith("PACKAGE ")
    }
    packages = {(name, name[: -len(".rpm")]) for name in expected - {tools[0]}}
    different = sorted(" ".join(row) for row in found ^ (packages | {tools}))
    require(not different, "the delivered packages differ: " + ", ".join(different))


def execute(run):
    """The --whole-catalog scenario."""
    product, base = run.product, "podman-offline-acceptance/" + run.id
    values = {
        "delivery": MOUNT,
        "account": product[:27] + "-ops",  # as remote.sh: not named after the product
        "host": run.cfg["PROD_HOST"],
        "ip": run.cfg["PROD_IP"],
        "port": run.cfg["HTTPS_PORT"],
        "product": product,
    }
    tools = (ROOT / "tools/VERSION").read_text().strip()
    tools_rpm = product + "-tools.rpm"
    # Filled in by the first steps, read by the later ones.
    versions, builds, delivered = {}, {}, {}
    known = {}
    record = run.meta["whole_catalog"] = {}

    def guest(name, action, role="PROD"):
        run.step(name, lambda: run.guest(role, action))

    def manual(name, step, check=None, answers=()):
        def action():
            output = manual_run.run_step(run, step, values, answers)
            if check:
                check(output)

        run.step(name, action)

    def inputs():
        found = json.loads(run.ssh("DEV", inputs_script(base)))
        require(found["product"] == product, "the catalog names another product")
        versions.update(found["versions"])
        builds.update(dict.fromkeys(versions, BUILD))
        known["environment"] = found["environment"]
        known["overrides"] = found["overrides"]
        record["expected"] = {"tools": tools, "build": BUILD, "components": dict(versions)}  # fmt: skip

    def build():
        expected = upgrade_run.rpm_names(product, tools_rpm, versions, BUILD)
        output = run.ssh("DEV", build_script(base))
        delivered.update(upgrade_run.digests(output, expected))
        check_packages(
            output, expected, (tools_rpm, f"{product}-tools-{tools}-1.noarch")
        )
        record["built_sha256"] = dict(delivered)

    def credentials():
        output = run.ssh(
            "DEV",
            upgrade_run.credentials_script(base, values["host"], "src", CREDENTIALS),
        )
        known["credentials"] = upgrade_run.credential_files(output, CREDENTIALS)

    def image():
        sources = ["src/dist/delivery/*", *("medium/" + name for name in CREDENTIALS)]
        known["content"] = manual_run.image_content(
            run.ssh("DEV", manual_run.image_script(base, NAME, sources))
        )
        upgrade_run.check_image(known["content"], set(delivered) | known["credentials"])

    def insert():
        """The medium in PROD's drive holds exactly the files DEV built."""
        manual_run.check_medium(
            run.ssh("PROD", manual_run.insert_script(base, NAME)), known["content"]
        )
        output = run.ssh("PROD", upgrade_run.digest_script(MOUNT))
        upgrade_run.check_delivered(output, delivered)
        record["transferred_sha256"] = upgrade_run.digests(output, set(delivered))

    def packages_before():
        known["packages"] = run.ssh("PROD", INVENTORY)
        require(product + "-" not in known["packages"], "PROD is not a clean host")

    def environment():
        folder = run.private / "environment"
        folder.mkdir()
        (folder / "prod1.yaml").write_text(known["environment"])
        manual_run.laptop_step(run, "environment-scp", values, folder)

    def environment_placed():
        """The file itself, so that no command is trusted to report what it leaves out."""
        placed = json.loads(
            run.ssh("PROD", environment_script(values["account"], product))
        )
        listed = placed["components"]
        require(sorted(listed) == sorted(versions),
                "the environment file does not list exactly the catalog: " + ", ".join(listed))  # fmt: skip
        require(placed["overrides"] == known["overrides"],
                "the environment file lacks the settings of config/whoami.yaml")  # fmt: skip

    def admin(name, check, answers=()):
        def checked(output):
            check(output, values, versions)
            manual_run.check_credentials(output, values, known["credentials"])

        manual(name, "admin", checked, answers)

    def packages(name):
        """Every package on the host is accounted for and undamaged."""

        def action():
            releases = [
                (component, versions[component], BUILD) for component in versions
            ]
            upgrade_run.check_inventory(
                run.ssh("PROD", INVENTORY), known["packages"], product, tools, releases
            )
            run.ssh("PROD", f"rpm -qa '{product}-*' | xargs rpm -V")

        run.step(name, action)

    def installed(name, compare=None):
        """Exactly the catalog runs; compare(before, now) checks what was kept."""

        def action():
            now = json.loads(run.guest("PROD", "upgrade-state", log_stdout=False))
            upgrade_run.check_installed(now, versions, builds)
            if compare:
                compare(known["state"], now)
            known["state"] = now
            record["running"] = {
                row["name"]: [row["version"], row["build"]]
                for row in now["status"]["components"]
            }

        run.step(name, action)

    def nothing_changed(before, now):
        upgrade_run.check_changes(before, now, product)

    def files_kept(before, now):
        """After a reboot everything has started again, from the same files."""
        changed = differences(before["files"], now["files"])
        require(not changed, "files changed: " + ", ".join(changed))

    def works(prefix):
        """All containers are healthy, and the demo's users can use every component."""
        guest(prefix + "-check", "check")
        for suffix, role, action in PROBES:
            guest(f"{prefix}-{suffix}", action, role=role)

    def data_kept(prefix):
        guest(prefix + "-markers", "markers-check", role="DEV")
        guest(prefix + "-app3-session", "whoami-session-check", role="DEV")

    def disk_used(name, step, command):
        """How much disk the command of step used at most, installing everything."""
        run.step(name, lambda: disk_use.record(
            run, step, command,
            [manual_run.release(values, *item) for item in versions.items()]))  # fmt: skip

    # One build and one delivery on DEV.
    run.step("03-catalog", inputs)
    for action in ("build-images", "pull-images", "venv"):
        guest("03-" + action, action, role="DEV")
    run.step("04-delivery", build)
    run.step("04-credentials", credentials)
    run.step("04-image", image)
    run.step("05-transfer-image", lambda: run.transfer_image(NAME))
    run.step("05-transfer-ca", run.transfer_ca)
    guest("05-strict-umask", "rpm-strict-umask")

    # The manual, on a server without the product.
    run.step("06-packages-before", packages_before)
    guest("06-account-created", "admin-baseline")
    run.step("06-runtime-login-key", lambda: manual_run.runtime_login(run, values))
    run.step("06-insert", insert)
    manual("06-manual-tools", "tools",
           lambda out: require("Complete!" in out, "dnf did not complete"),
           answers=[("Is this ok", "y")])  # fmt: skip
    port_answer = "" if values["port"] == "8443" else values["port"]
    run.step("06-disk-watch", lambda: disk_use.start(run))
    admin("06-manual-admin", manual_run.check_admin_first,
          answers=[("Runtime account", values["account"]), ("HTTPS port", port_answer)])  # fmt: skip
    disk_used("06-disk-use", "06-manual-admin", "packages")
    manual("06-manual-umount", "umount")
    packages("06-packages")
    run.step("07-manual-environment-scp", environment)
    run.step("07-environment-placed", environment_placed)
    run.step("07-disk-watch", lambda: disk_use.start(run))
    manual("07-manual-runtime", "runtime-environment",
           lambda out: manual_run.check_runtime(out, values, versions, versions, asked=True),
           answers=[("Public address", f"https://{values['host']}:{values['port']}"),
                    ("IP address", values["ip"])])  # fmt: skip
    disk_used("07-disk-use", "07-manual-runtime", "images")
    guest("07-offline", "offline")
    guest("07-lab-ca", "upgrade-lab-ca")
    run.step("07-user-credentials", run.credentials)
    installed("07-installed")
    works("07")
    guest("07-markers-create", "markers-create", role="DEV")
    guest("07-app3-session-create", "whoami-session-create", role="DEV")

    # The same delivery and commands again.
    run.step("08-insert", insert)
    admin("08-manual-admin-repeat", manual_run.check_admin_repeat)
    manual("08-manual-umount", "umount")
    packages("08-packages")
    manual("08-manual-runtime-repeat", "runtime-environment",
           lambda out: (manual_run.check_runtime(out, values, {}, versions),
                        check_same_credentials(out, CREDENTIALS)))  # fmt: skip
    guest("08-copies-removed", "no-credential-copies")
    installed("08-nothing-changed", nothing_changed)
    works("08")
    data_kept("08")

    guest("09-launch-audit", "launch-audit-check")
    run.step("09-reboot", run.reboot)
    guest("09-wait-boot-service", "wait-boot-service")
    # Before any command that could repair it.
    installed("09-installed", files_kept)
    guest("09-offline", "offline")
    packages("09-packages")
    works("09")
    data_kept("09")
    run.finished = True
