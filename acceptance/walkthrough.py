"""Prepare an installed server for a reviewer who has only the manual, and check it after.

upgrade_run.py installs and uses the earlier delivery and calls this module. The reviewer
works in a folder outside the checkout and outside the run's logs, since both show what
the preparation knows. The run waits meanwhile: its secrets and what it recorded before
are needed for the checks, and are gone when it ends.
"""

import shlex
import shutil
import string
from pathlib import Path

from manual_run import (
    MANUAL,
    ROOT,
    certificates,
    lines,
    new_certificates_script,
    require,
)

# Not in the earlier installation, but in the new delivery.
ADDED = "help"
# What the task says the delivery holds, by the components with new certificates.
NEWS = {
    ("platform",): "a new web\ncertificate that replaces the one in use",
    ("platform", "identity"): "new\ncertificates that replace those in use, "
    "for the web address and for the signing of logins",
}
TASK = ROOT / "acceptance/fixtures/walkthrough-task.md"
APP_FAILED = 3  # markers.py: app1 was tried, and did not work
FOLDERS = Path.home() / "podman-offline-walkthrough"


def certificate_script(base, host, components):
    """New certificates for components, and the digest of each file."""
    return (
        new_certificates_script(base, host, components)
        + f"""for file in {" ".join(certificates(*components))}; do
    echo "NEW $(sha256sum "new/$file" | cut -d " " -f 1) $file"
done
"""
    )


def attach_script(base, name):
    """Give PROD the image as a disk of its own, not mounted: that is the reviewer's task."""
    return f"""set -euo pipefail
echo "DEVICE $(sudo -n losetup --find --show --read-only "$HOME"/{shlex.quote(base)}/media/{name}.iso)"
"""


def attached_device(output):
    found = [
        line.split()[1] for line in lines(output) if line.startswith("DEVICE /dev/")
    ]
    require(len(found) == 1, "PROD did not name the medium's device")
    return found[0]


def write_folder(run, values, components, device, replaced):
    """The reviewer's folder: the manual, the task and the two logins. Returns its path.

    components: what runs today; replaced: those with a new certificate.
    """
    folder = FOLDERS / run.id
    folder.mkdir(parents=True, mode=0o700)
    shutil.copyfile(str(MANUAL), str(folder / MANUAL.name))
    (folder / "TASK.md").write_text(
        string.Template(TASK.read_text()).substitute(
            values,
            device=device,
            administrator=run.cfg["SSH_USER"],
            news=NEWS[replaced],
            components=", ".join(f"`{name}`" for name in components),
        )
    )
    # A copy: the run's own directory also holds what the reviewer must not see.
    # The run knows it before it exists, so that every end of the run deletes it.
    key = run.handed_out = folder / "runtime-key"
    key.touch(mode=0o600)
    key.write_bytes((run.private / "runtime-key").read_bytes())
    (folder / "ssh-config").write_text(
        f"Host administrator\n  User {run.cfg['SSH_USER']}\n"
        f"Host runtime\n  User {values['account']}\n"
        f"  IdentityFile {key}\n  IdentitiesOnly yes\n"
        f"Host administrator runtime\n  HostName {values['ip']}\n"
        "  StrictHostKeyChecking yes\n  ConnectTimeout 8\n"
    )
    return folder


def try_app1(run):
    """What a colleague with a browser would answer, or that the run could not find out."""
    try:
        run.guest("DEV", "app1-markers-check")
    except RuntimeError as error:
        if str(error) == f"Command exited {APP_FAILED}":
            return "app1: signing in or finding the to-do items did NOT work."
        return (
            "NO ANSWER: the laboratory could not try app1. Ask for some patience;\n"
            "this says nothing about the product. Look in the last file in logs/, then\n"
            'type "try" again.'
        )
    return "app1: signing in works, and the to-do items are there."


def answer_until_done(who, attempt):
    """Answer each "try" with what attempt found, until who has finished."""
    answer = ""
    while answer != "done":
        answer = input(f'"try", or "done" when the {who} has finished: ').strip()
        if answer == "try":
            print(attempt(), flush=True)


def wait(run, folder):
    """Until the one who prepared the server says that the reviewer has finished."""
    print(
        f"\nThe server is ready. The reviewer starts in {folder}\n"
        "and reads TASK.md first. Leave this window open. You are the reviewer's\n"
        'colleague with a browser: when asked to try app1, type "try" and pass on only\n'
        "the answer.",
        flush=True,
    )
    try:
        answer_until_done("reviewer", lambda: try_app1(run))
    finally:
        run.handed_out.unlink(missing_ok=True)


def delivered_certificates(output, components):
    """{path on the medium: SHA-256} of the new files, from certificate_script."""
    found = {line.split()[2]: line.split()[1]
             for line in lines(output) if line.startswith("NEW ")}  # fmt: skip
    require(
        set(found) == set(certificates(*components)),
        "DEV did not name the new certificates",
    )
    return found


def check_kept(delivered, before, now):
    """Settings and credentials from before are unchanged, but for the certificates.

    before and now: what remote.sh's upgrade-state answered. Reports names only.
    """
    changed = sorted(
        name
        for name, digest in before["files"].items()
        if name.startswith("state/")
        and (name.endswith("/config.yaml") or "/credentials/" in name)
        and name.removeprefix("state/") not in delivered
        and now["files"].get(name) != digest
    )
    require(not changed, "changed or gone: " + ", ".join(changed))


def check_certificates(delivered, now):
    """The files in use are the ones on the medium, not just other ones."""
    different = [name for name, digest in delivered.items()
                 if now["files"].get("state/" + name) != digest]  # fmt: skip
    require(not different, "not the delivered file: " + ", ".join(different))


def check_old_deleted(delivered, before, now):
    """No file in the product's state is an old private key, or the password of one;
    hidden files are not read."""
    private = {before["files"]["state/" + name]
               for name in delivered if not name.endswith(".crt")}  # fmt: skip
    left = sorted(name for name, digest in now["files"].items() if digest in private)
    require(not left, "an old private key is still there: " + ", ".join(left))


def check_packages(output, expected):
    """Every package of the new delivery is installed; older releases may remain."""
    missing = sorted(set(expected) - set(lines(output)))
    require(not missing, "not installed: " + "; ".join(missing))


def check_result(run, checks):
    """Run every check, also after a failed one: a task half done is a result too.

    checks: (step, action). Raises at the end when one failed.
    """
    failed = []
    for name, action in checks:
        try:
            run.step(name, action)
        except RuntimeError:
            failed.append(name)
    require(not failed, "the reviewer's result: failed " + ", ".join(failed))
