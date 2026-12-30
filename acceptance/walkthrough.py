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
    if cmp -s "new/$file" "medium/$file"; then echo "FAIL: $file is not new"; exit 1; fi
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
            components=", ".join(f"`{name}`" for name in components),
        )
    )
    # The runtime user's key stays in the run's private directory, deleted at the end.
    (folder / "ssh-config").write_text(
        f"Host administrator\n  User {run.cfg['SSH_USER']}\n"
        f"Host runtime\n  User {values['account']}\n"
        f"  IdentityFile {run.private / 'runtime-key'}\n  IdentitiesOnly yes\n"
        f"Host administrator runtime\n  HostName {values['ip']}\n"
        "  StrictHostKeyChecking yes\n  ConnectTimeout 8\n"
    )
    return folder


def wait(folder):
    """Until the one who prepared the server says that the reviewer has finished."""
    print(
        f"\nThe server is ready. The reviewer starts in {folder}\n"
        "and reads TASK.md first. Leave this window open.",
        flush=True,
    )
    while input('Type "done" when the reviewer has finished: ').strip() != "done":
        pass


def check_kept(before, now):
    """Settings and credentials from before are unchanged; the web certificate is new.

    before and now: what remote.sh's upgrade-state answered. Reports names only.
    """
    files = {
        name: digest
        for name, digest in before["files"].items()
        if name.startswith("state/")
        and (name.endswith("/config.yaml") or "/credentials/" in name)
    }
    replaced = {"state/" + name for name in CERTIFICATE}
    require(replaced <= set(files), "the web certificate was not in use before")
    changed = {name for name in files if now["files"].get(name) != files[name]}
    require(
        not changed - replaced,
        "changed or gone: " + ", ".join(sorted(changed - replaced)),
    )
    require(changed == replaced and replaced <= set(now["files"]),
            "the new web certificate is not in use")  # fmt: skip


def check_old_deleted(now):
    """The manual ends the replacement by deleting the old private key."""
    left = sorted(
        name for name in now["files"] if name.startswith("state/platform/old/")
    )
    require(not left, "the old certificate is still there: " + ", ".join(left))
