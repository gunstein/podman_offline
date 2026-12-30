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

from manual_run import MANUAL, ROOT, lines, require

# Not in the earlier installation, but in the new delivery.
ADDED = "help"
# The files of the new delivery that replace delivered files in use.
CERTIFICATE = ("platform/credentials/web/web.crt", "platform/credentials/web/web.key")
TASK = ROOT / "acceptance/fixtures/walkthrough-task.md"
APP_FAILED = 3  # markers.py: app1 was tried, and did not work
FOLDERS = Path.home() / "podman-offline-walkthrough"


def certificate_script(base, host):
    """A new web certificate from the same demo supplier, below new/ on DEV."""
    return f"""set -euo pipefail
umask 077
cd {shlex.quote(base)}
mkdir -p new/PKI
cp -R medium/PKI/private new/PKI/
bash src/dev/generate-certificates.sh --root "$PWD/new" platform {shlex.quote(host)}
for file in {" ".join(CERTIFICATE)}; do
    if cmp -s "new/$file" "medium/$file"; then echo "FAIL: $file is not new" >&2; exit 1; fi
    echo "NEW $(sha256sum "new/$file" | cut -d " " -f 1) $file"
done
"""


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


def write_folder(run, values, components, device):
    """The reviewer's folder: the manual, the task and the two logins. Returns its path."""
    folder = FOLDERS / run.id
    folder.mkdir(parents=True, mode=0o700)
    shutil.copyfile(str(MANUAL), str(folder / MANUAL.name))
    (folder / "TASK.md").write_text(
        string.Template(TASK.read_text()).substitute(
            values,
            device=device,
            administrator=run.cfg["SSH_USER"],
            components=", ".join(f"`{name}`" for name in components),
        )
    )
    # A copy: the run's own directory also holds what the reviewer must not see.
    # The run knows it before it exists, so that every end of the run deletes it.
    key = run.reviewer_key = folder / "runtime-key"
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
            "NO ANSWER: the laboratory could not try app1. Tell the reviewer to wait;\n"
            "this says nothing about the product. Look in logs/08-walkthrough.log, then\n"
            'type "try" again.'
        )
    return "app1: signing in works, and the to-do items are there."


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
        answer = ""
        while answer != "done":
            answer = input('"try", or "done" when the reviewer has finished: ').strip()
            if answer == "try":
                print(try_app1(run), flush=True)
    finally:
        run.reviewer_key.unlink(missing_ok=True)


def delivered_certificate(output):
    """{path on the medium: SHA-256} of the new files, from certificate_script."""
    found = {line.split()[2]: line.split()[1]
             for line in lines(output) if line.startswith("NEW ")}  # fmt: skip
    require(set(found) == set(CERTIFICATE), "DEV did not name the new certificate")
    return found


def check_kept(before, now):
    """Settings and credentials from before are unchanged, but for the certificate.

    before and now: what remote.sh's upgrade-state answered. Reports names only.
    """
    replaced = {"state/" + name for name in CERTIFICATE}
    changed = sorted(
        name
        for name, digest in before["files"].items()
        if name.startswith("state/")
        and (name.endswith("/config.yaml") or "/credentials/" in name)
        and name not in replaced
        and now["files"].get(name) != digest
    )
    require(not changed, "changed or gone: " + ", ".join(changed))


def check_certificate(delivered, now):
    """The files in use are the ones on the medium, not just other ones."""
    different = [name for name in CERTIFICATE
                 if now["files"].get("state/" + name) != delivered[name]]  # fmt: skip
    require(not different, "not the delivered file: " + ", ".join(different))


def check_old_deleted(before, now):
    """No file in the product's state is the old private key; hidden files are not read."""
    key = before["files"]["state/" + CERTIFICATE[1]]
    left = sorted(name for name, digest in now["files"].items() if digest == key)
    require(not left, "the old private key is still there: " + ", ".join(left))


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
