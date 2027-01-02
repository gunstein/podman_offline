# .NET/TypeScript demo app3 (backlog 71)

`app3` is in the catalog but not in the fixed matrix: DEV builds, validates and
starts it with the other dev pods; no scenario of that matrix installs it, and the
renamed product leaves it out. [The whole catalog in one delivery](#the-whole-catalog-in-one-delivery)
installs it with every other component. The opt-in focused scenario installs platform,
identity and app3 on PROD and checks the trust chain's `subPath` files, sign-in,
a session across restart and reboot, the certificate error without the
environment's CA, the internal variant and the restore:

```sh
python3 acceptance/acceptance.py --run whoami-1 --whoami run
```

app3 is an optional API (backlog 85): the scenario builds neutral bundles,
copies the demo's environment file `config/whoami.yaml` to PROD and places it
as the runtime account in `state/whoami.yaml` (`06-whoami-environment`,
`place_environment`, mode 0600); every install of the run then deploys with
`--environment whoami`. `06-whoami-api-registration` requires that app3's
credential, its delivered registration (`state/apis/app3/value`) and the key
of Identity's installed `identity-apis` Secret are the same bytes and that the
installed Identity's `api_secrets` names app3; `test_whoami.py` checks each
wrong link fails.

After the restore, six steps check backlog 85's target rules on PROD, app3
being Identity's API through the file. Each step compares a fingerprint
(every state and Quadlet file's digest, and each container's start time).

- `10-environment-plain`: `./deploy.sh install` and `myproduct app3`
  without `--environment` are refused with the option C message, and the
  fingerprint is unchanged. app3 has no own overrides; only its API secret
  line makes it refused. The trigger is a named component, not an upgrade.
- `10-environment-records`: a damaged `state/environment/app3.json` and a
  stray `state/environment/app3` stop `myproduct --environment whoami`,
  `./deploy.sh install` and `myproduct app3`, all before any change. Once
  restored, `myproduct --environment whoami` installs nothing.
- `10-environment-rotate`: Identity's line names `app3-api-secret/rotated`,
  a copy of app3's `value`, so app3 itself is unchanged.
  `myproduct --environment whoami` installs Identity, then app3, for the
  secret line alone. Identity's metadata, app3's record and Identity's
  `identity-apis` Secret follow the key, and the DEV e2e still signs in.
- `10-environment-pending`: app3's install stops after its pending record,
  through an injected `daemon-reload` failure as in the status-retry probe.
  The file names `value` again. `myproduct --environment whoami` installs
  app3, Identity, then app3 again, and leaves no pending record. A repeat
  installs nothing.
- `10-environment-remove`: `myproduct --uninstall app3`, then app3's line and
  Identity's lines for it are deleted from the file. Identity's running container
  has app3's secret before and not after (only its presence is read). The next
  run installs Identity alone, whose metadata then names no API; a repeat
  changes nothing.
- `10-environment-return`: the file as it was and one command, `myproduct
  --environment whoami app3`, install Identity, then app3 with its registration;
  the DEV e2e signs in. `test_component_return.py` checks that each defect fails.
- `10-variables` (backlogs 86 and 87): app3's overrides get
  `Lab__Level: '@@$APP3_LAB_LEVEL@@'` and `Lab__Literal` with escaped
  `@@@@VERSION`, `@@@@secret:...@@@@` and `@@@@$APP3_LAB_LEVEL@@@@`.
  Unexported, `myproduct --environment whoami` stops in its checks with
  nothing changed. With `Information`, then `Debug`, it installs app3 each
  time; with `Debug` again, nothing, and the fingerprint is unchanged. The
  running backend's environment (`podman inspect`) has the value and exactly
  the literal text. The file is then restored and app3 installed without
  the lines; `10-variables-e2e` signs in again.
- `10-mounts-build`, `-transfer`, `10-mounts` (backlogs 86 and 87 through
  `MOUNTS`): DEV builds app3's next version with one more backend file,
  `/etc/app3-lab/variables.conf`, holding `@@$APP3_LAB_MOUNT@@` and the same
  kind of escaped text (`app3-upgrade-bundle`). On PROD, unexported,
  `myproduct --environment whoami` stops with the fingerprint unchanged;
  exported, it installs app3, and the file read in the running backend
  (`podman exec`) is exactly the rendered text. `10-mounts-e2e` signs in
  again. app3 stays on this version for the rest of the run.

`test_whoami.py` runs both steps against a stand-in product with one wrong
behaviour at a time (an old value in the container, a reinstall or restart
for the same value, left-over lines, an unrendered or re-read escape, a
wrong file, a refusal that writes) and requires each to fail the step.

`03-dev-up` (normal and `--whoami`, backlog 86) sets the lab's
`config/dev.yaml` to `PUBLIC_ORIGIN: "https://@@$DEV_PUBLIC_HOST@@:8443"`.
Without the variable, `dev/demo-credentials.sh` stops before any
certificate. With `DEV_PUBLIC_HOST=exported-dev-host.test`, a name neither
the example nor the certificate script's default uses, the web certificate
covers that name and not `myproduct-proxy`; the step then removes the web
pair (the documented remedy for another public host). The dev run itself
uses `myproduct-proxy` (every DEV action exports it), as the dev smoke tests
expect, and its config and web certificate use the exported name.

`03-dev-seed` (normal, backlog 81) runs `./dev/seed-db.sh app1` with files
written under `$base/dev seed/` (a path with a space). It first removes the
step's own keys, so an earlier attempt's rows never count. An insert of
`('dev-seed', 'v1')` with `ON CONFLICT DO NOTHING`, run twice, leaves exactly
one row, found by a separate query. A script that inserts `dev-seed-partial`
and fails on line 3 with `SELECT 'PRIVATE_MARKER'::integer` exits nonzero
with "the SQL failed at line 3", without the marker, and leaves no row.
Container IDs and start times and the checksums of `build/dev`'s credentials
are unchanged. The command's output stays private until checked; the step
prints only its own verdicts. `test_dev_seed.py` runs the step against
stand-ins that run the step's actual SQL as one transaction and answer its
actual query, with one wrong behaviour at a time, and requires each to fail
it without the marker reaching the step's output.

`03-dev-state` (normal, backlog 100) runs while the plain dev run is up. It
moves `build/install.yaml` aside (same file system): `./dev/dev.sh up` and
`./deploy.sh prepare` each refuse, naming `app1-postgres` on `myproduct`,
and `./dev/dev.sh down` refuses without calling Podman. With the file back,
`help` is removed from `bundles.yaml`: up refuses, naming `help-web`. Then
a second help Pod `help-state` is added in `90-dev-state.yaml` while a pod of
that name exists (`podman pod create --infra=false`): up refuses rather than
replace it. Each refusal must exit 1 with exactly one `ERROR:` line on
stderr holding the expected text and nothing on stdout, and leave pod IDs,
names, status and networks (sorted: Podman lists them in no fixed order),
container IDs, states and start times, volume and Secret names and the
whole of `build/` (types, modes and checksums) unchanged; each inspection,
and each step that sorts or joins its output, is checked on its own, so a
failed one fails the step. `down` runs with a
recording `podman` first on `PATH`, and any call fails the step. An exit
trap puts the original file back (also over one a faulty refusal wrote),
restores `bundles.yaml` and the manifest and removes only the pod the step
created; the step ends with an ordinary `./dev/dev.sh up`. `test_dev_state.py`
runs the step against stand-in commands that list networks in a changing
order and requires a refused command that succeeds, a refusal that changes
or creates state, a second line, output on stdout, another text, a replaced
foreign pod, a failed inspection or network normalization (`paste`) or a
Podman call from `down` each to fail
it, and the checkout to be restored after a failure.

After `03-dev-down`, the normal scenario starts dev again from a copy
without component versions (backlogs 90 and 99), as the offline copy of the
project runs it: prebuilt images, no Git and no application sources.

- `03-versionless-generate` prepares `$base/versionless`: the tracked files
  of `$src`'s HEAD (`git archive`, so no `.git`), without `apps/` and
  without the `version` of every `components/*/component.yaml`; a file left
  empty is deleted (app1, app2, help, platform), so Identity and app3 keep
  their image declarations without a version. Help's image gets a literal
  tag in its manifest and Identity's a literal tag in its `component.yaml`
  declaration; both versions are read from `$src`'s `component.yaml` files
  first (`component_version`), so the harness names none. It copies `$src`'s `config/dev.yaml` and `build/dev` (the developer's
  existing dev state: its database passwords fit the dev volumes the plain run
  kept). It fails if another manifest or `component.yaml` still uses
  `@@COMPONENT_VERSION@@`.
- `03-versionless-dev-up` checks that the copy has no `.git`, `apps/` or
  declared `version`, then runs `./dev/pull-images.sh`, `./dev/demo-credentials.sh`,
  `./deploy.sh validate` and `prepare` and `./dev/dev.sh up` with a `git` first
  on `PATH` that records any call and fails; any call fails the step, also one
  whose failure the caller ignores. A startup that only looks for Git
  (`command -v git`) or runs `/usr/bin/git` directly is not caught here; the
  harness test below covers the first. The
  started help and Identity containers must run the images of those versions,
  and the pods must be the demo's nine.
- `03-versionless-dev-e2e`, `-dev-whoami-e2e` and `-dev-seed` are the plain
  `dev-e2e`, `dev-whoami-e2e` (app3 through Identity's sign-in) and `dev-seed`
  steps, run in the copy (`$dev_tree`) with `$src`'s smoke-test venv.
- `03-versionless-refusal` puts `@@COMPONENT_VERSION@@` back in help's
  manifest of the copy: `./deploy.sh validate` and `prepare` must each exit 1
  with `ERROR:`, the manifest, container `web`, component help,
  `components/help/component.yaml` declaring no version and the fix, without
  a traceback; the refused
  prepare leaves the earlier `build/install.yaml` unchanged. The manifest is
  restored afterwards.
- `03-versionless-version-variable` (backlog 97.1) puts
  `@@COMPONENT_VERSION@@` back in help's manifest and writes
  `components/help/component.yaml` with `version: '@@$LAB_HELP_VERSION@@'`. With the variable
  unset, and then holding a marker that is no version, `./deploy.sh validate`
  and `prepare` must each exit 1 with exactly one `ERROR:` line naming the
  manifest, component help, the `component.yaml` path and the variable's problem,
  without the marker; the refused prepares leave `build/install.yaml`
  unchanged. Help's image is then tagged `97.1.0`, a version only this step
  uses, and with `LAB_HELP_VERSION=97.1.0` validate and `dev/dev.sh up` must
  succeed and `help-web-web` must be running on `localhost/demo-help:97.1.0`
  (`.State.Running` and `.ImageName`). The manifest, the missing
  `component.yaml` and the extra tag are restored also when a check fails, so the step can run
  again; the tag is removed by name (`podman untag <tag> <tag>`; with the
  image alone untag would remove every name), and the original tag must still
  exist afterwards.
- `03-versionless-image-override` (backlog 97.2): Identity's image is declared
  in its `component.yaml`. `./deploy.sh prepare` with
  `IDENTITY_IMAGE_OVERRIDE` holding a reference with a registry part must exit
  1 with exactly one `ERROR:` line naming the manifest and the variable,
  without the value, and leave `build/install.yaml` unchanged. Identity's
  image is then tagged `demo-identity:97.2.0`, and with that override
  `dev/dev.sh up` must have `identity-server-app` running on
  `localhost/demo-identity:97.2.0` (the manifest's registry once) while help
  keeps running on its image. The extra tag is removed by name also when a
  check fails, and Identity's original tag must still exist afterwards.
- `03-versionless-dev-down` stops the copy's pods; the volumes stay, as after
  the plain run. `$src` is never changed, so the bundle that follows is built
  as before; the copy stays under `$base` until the next run's reset.

`test_versionless.py` runs the generation, the refusal, the version
variable and the image override on a committed copy
of this checkout with the product's own `deploy.sh` and image resolution,
and the product's startup commands in that copy with no `git` on `PATH` at
all (Podman a stand-in). The startup, smoke-test and whoami steps run
against stand-ins that record where they ran (and, for the smoke tests,
`APP_BASE_PATH` and the restart command); the seed step is covered the same
way in `test_dev_seed.py`. One wrong result at a time (a declared `version`, `apps/` or
`.git` left in the copy, a Git call, a wrong image or inspect format, a step in
the wrong tree, a failing command, a leaked whoami log line, a refusal with
another status or message, a shown variable value, a dev start that does
not run the expected image, a stopped container, a lost original tag, a
failing `podman image exists` (exit 125) at the cleanup) must
fail the step, and the version-variable and image-override steps must clean
up even then.

Backlog 69 WP6: the RPM delivery is verified by running the production
manual's own commands (`acceptance/manual_run.py`), on the default fapolicyd
profile P1 and on the strict profile P2:

```sh
python3 acceptance/acceptance.py --run "rpm-manual-$(git rev-parse --short HEAD)" --rpm-manual run
python3 acceptance/acceptance.py --run "rpm-manual-p2-$(git rev-parse --short HEAD)" --rpm-manual --strict-fapolicyd run
```

The lab starts with OS packages, fapolicyd and DNS in place. It skips
"Prepare a new server", which has no step IDs. The earlier
[minimal server trial](RESULTS.md#minimal-server-from-the-ol9-dvd) used an
OS DVD. It did not verify preparation with a site-configured package source.
Every other operator block of `docs/PRODUCTION-INSTALL.md` has a step ID
(`<!-- operator: <id> -->`), and `STEPS` in `manual_run.py` says how the lab
runs it: as the administrator over SSH, as the runtime user through a real SSH
login (a lab-only key; the account is the declared prerequisite), from the
controller as the runtime user's laptop (`scp`), or as a declared substitute
(the lab loop-mounts an ISO image itself instead of the manual's device
and mount lines). A block runs literally; only the manual's example
values are replaced, and a changed step ID or example table stops the run.
The RPMs come from `./build-bundle.sh platform help --build 1` (built once
before, so both are reused with the same content): its `dist/delivery/` must
hold exactly those two release RPMs and the tools RPM, which the media below
carry (backlog 85). After the upgrade and retirement, the
`09-manual-environment-*` and `09-manual-uninstall` steps run steps 6, 7 and 9
of the manual: the environment file sent with `scp`, `myproduct --environment
prod1` (every listed release checks the file, and help gets the file's
override), the uninstall of help with
`myproduct --uninstall help`, the documented stop for the uninstalled but listed help, the
removal of its package (`09-before-uninstall`, `09-before-remove`, `09-manual-remove`, `09-removed`), a run with help's entries
taken out of the file, its delivery again, the entries put back and its
reinstall with `myproduct --environment prod1 help`, which has the override
again.

`--remove` asks the runtime account through `systemd-run --user`.
`09-removal-probe` (`acceptance/removal_probe.py`) uses the installed tools'
own command line to show, with both components running, that the check answers,
that it sees the same storage (`graphRoot`) and pods as the runtime login, and
that neither its process nor its unit is left after its time limit and after
an interruption, as Ctrl+C gives it. The `11-*` steps then replace platform
with other content under the same version and build: the refusal, a reboot at
which each of the account's two systemd units is made to fail once
(`11-start-faults`; the product must answer without a login as the account),
a stop of the user manager and starts that always fail (`11-start-limits`),
`--uninstall help --delete-data` with
real volumes (one in use, so that the command stops and is repeated; platform's
data and volumes that are not help's stay unchanged), an uninstall
interrupted while its service stops, a reboot that starts that service again,
the refused `--remove`, the resumed uninstall, a second reboot with nothing
left to run, `--remove help` as the first use of Podman after it, the probe
again, `--remove platform`, the comparison of every package on the host
(`11-only-tools`) and the installation of the replacement.
After each of the three reboots a `*-journal` step keeps what systemd and
fapolicyd said about the account's start. A FANOTIFY denial still fails the run.
Not covered: a real denial on demand (the fault is a failing `ExecStartPre=`)
and fapolicyd 2.0; Ctrl+C typed in a terminal during `--remove` (the probe raises the
same exception), and a deleted volume that the installed release itself declares
(platform's generated `platform-routes` is one, but platform is uninstalled with
its data kept).
Prompts are answered in a pseudo-terminal as an operator types them; an
unexpected prompt fails the step.

PROD runs this scenario with umask 077 for the administrator and runtime
account (backlog 104); the fixed matrix keeps the original VM settings.
`05-strict-umask` adds `pam_umask` with `umask=0077 nousergroups` to
`/etc/pam.d/postlogin` (SSH logins) and `/etc/pam.d/systemd-user` (the user
manager). The VM is reset before the next run. Each manual command on PROD
checks and logs the mask in its SSH session first, including the mask under `sudo`
for administrator steps. `06-runtime-umask` also checks the runtime login
before host preparation. `07-umask` checks the administrator, `sudo`, the
running user manager's mask and the units' effective `UMask` settings.
It also requires a service journal record readable by the runtime account.
Container processes may choose their own masks; the runtime checks prove the
services work with the restricted host settings. `06-etc-root-only` sets `/etc/<product>` to `0700`, as older tools
left it under that umask, and `06-host-repaired` checks that the repeated
admin command made it `root 755` again. This tests the repair on the old
directory state, without installing an older tools RPM first. The actual
upgrade from tools 0.3.11 requires a separate check.

The `12-*` and `13-*` steps repeat the installation and an upgrade as an
administrator who copied the delivery to the server. After its own audit check
(`12-prod-audit`; the reset removes that evidence) PROD is reset and gets an
enabled repository without metadata and an empty dnf cache
(`12-unreadable-repository` requires dnf to stop on exactly that repository). The delivery,
credentials included on both profiles, is copied from its image to a new private
directory whose path has a space, and the administrator types the manual's
`./<product>-tools.rpm` and `.` forms there. `06-only-tools` and `12-only-tools`
compare every package on the host with the list from just before the first
command: the tools are the only change;
both start from a server where `rpm -q` finds no tools. An upgrade
copied to a second directory (`13-*`) makes the newer tools restart in it.
Not covered: the manual's `tools-exception` block, which `--install-probe` runs.

DEV builds the bundles, the platform, help and tools RPMs, the demo
supplier's web certificate in the delivery layout and a tools RPM one patch
version older than `tools/VERSION` (a clone of the checkout with only that
file changed). Each delivery reaches PROD as an ISO image written on DEV
(`xorriso`, root-owned, RPMs `0644`, credential folders and files private;
the image file itself `0600` in a `0700` folder on DEV, the controller and
PROD, as it holds the private key) and mounted by the lab at `/mnt` with `ro,noexec,nosuid,nodev`, so nothing
on a medium can run; the manual's own device and mount lines are
substituted, its `umount` line runs before the next medium is inserted.
The tools RPM is `<product>-tools.rpm` on each, so `rpm` tells its version, not
its name. The first medium holds the releases and the older tools, and on P1 also
`platform/credentials/`; a second medium holds only the credentials; the
upgrade medium holds the newer help release and this checkout's tools.
Each image must hold exactly the entries, with their types, that the
scenario declares for it. PROD then follows the manual: the admin command before the tools stops with
`command not found`; the tools with `dnf` (answering `y`); the admin
command stops in preflight while the runtime account is missing and changes
nothing, and again while another program listens on the HTTPS port on every IPv4
address (`06-manual-admin-port-taken`: the only problem it names); once the port is free it installs and prepares the host (the
answers typed at its prompts) and an unchanged repeat installs nothing; plain
`dnf remove`/`rpm -e` are refused. With another program on the port of
127.0.0.1 alone the same command only warns, twice (`06-manual-admin-loopback-taken`). The first installation differs by
profile. On P1 the admin command also hands the delivered credentials over,
checked in `incoming/` right after it (`06-credentials-handed-over`: key and
certificate, owner, modes and content; its
repeat says `is already there`); after `umount` the credentials-only
medium hands them over again and installs nothing. On P2 the first medium
has no credentials: the runtime user's first `myproduct` (public
address and IP address typed) stops on the missing web credentials, and the
admin command on the credentials-only medium delivers them (a repeat
keeps them). On both, a different file on another medium is refused
without `PASS`, and the next `myproduct` installs platform and help
(`/livez` 204, `/help/` 200); a repeat restarts
nothing and `myproduct help` restarts only help. The platform's
certificate is removed from `state/`, and its credentials,
sent again with `scp` from the controller as the runtime user's laptop, make
plain `myproduct` warn that platform does not use them yet, and `myproduct
platform` takes them. A newer help release follows on its own medium: one
admin command installs the newer tools before any release, starts them, and
the started tools install the help release after their preflight and
continue to `PASS`,
keeping the older help;
`myproduct` is interrupted (the terminal closes once podman has loaded the
new help image; help is checked to be still completed at the old version)
and a fresh login completes it, platform keeps running, and the next admin run
removes the older release while a plain `rpm -e` stays refused. Last, with a
tools module removed, the admin command fails with the documented symptom,
`rpm -q` names the delivered version, the documented reinstall repairs it,
and the journal lines for sharing are checked (only the known commands and
results are saved, never another line of the journal); the last `umount` removes
the medium. The audit check requires no
FANOTIFY/AVC denial. Local checks: `acceptance/test_manual_run.py`.
The interruption comes before the install records its pending attempt (it
logs nothing between that record and its health line); resuming a recorded
attempt is covered by `--status-retry` and the platform tests.

Backlog 106.0: a probe of the administrator's first commands from a
delivery medium (`acceptance/install_probe.py`), on P1 and P2. It changes no
product code and does not verify a product change:

```sh
python3 acceptance/acceptance.py --run "install-probe-$(git rev-parse --short HEAD)" --install-probe run
python3 acceptance/acceptance.py --run "install-probe-p2-$(git rev-parse --short HEAD)" --install-probe --strict-fapolicyd run
```

DEV builds the platform, help and tools RPMs as `--rpm-manual` does, two
probe tools RPMs that differ only in `tools/VERSION` (one patch version
lower and higher, `04-tools-fixtures`), and an ISO image with Rock Ridge
of `dist/delivery/` plus a harmless `install.sh` (mode `0755`; it prints
who ran it and `rpm -q` of the tools). `04-iso` installs `xorriso` on
VM-1 with dnf, so VM-1 needs its OL9 package repositories; the snapshot
is not changed.
PROD gets the strict umask of `--rpm-manual`, then P2 when asked, and
loop-mounts the image at `/mnt/probe` with `ro,noexec,nosuid,nodev`;
`05-mount` requires that file system, those options, exactly the
delivered names, mode `0755` for the mount point and the script and
`0644` for the RPMs, and `05-facts` logs SELinux, the effective fapolicyd
rules and settings (`trust`, `integrity`, `permissive`, `watch_fs`),
`%_pkgverify_level` under `sudo` and dnf's `localpkg_gpgcheck` and
`gpgcheck`.

Each case runs as the administrator over SSH: it checks umask `0077` in the
session and under `sudo`, records the tools version and `rpm -V` before
and after, runs the command from `/`, and counts FANOTIFY, AVC and
USER_AVC records since the case started; the output and events are logged
indented. A case stops instead of recording when `rpm -q` fails other than
with "package ... is not installed", or when `ausearch` fails or finds
records in no known format (`type=...`, optionally after `node=...`). Its
result (exit status, events, versions, `rpm -V` before and after, the
first and last lines) is in the report's metadata under
`install_probe_cases`. Every case that names a starting version stops
before its command when it starts from another one or with changed tools
files.

| Step | Command | Required |
| --- | --- | --- |
| `06-p4-admin-without-tools` | `sudo -n <product>-admin /mnt/probe` | no tools before or after; the message is recorded |
| `06-p1-direct-script`, `06-p2-sh-script` | `sudo -n /mnt/probe/install.sh`, `sudo -n sh /mnt/probe/install.sh` | no tools after; result and events recorded |
| `07-p3-none`, `-same`, `-newer-installed`, `-older-installed` | the manual's tools line for `/mnt/probe` with `sudo -n` and `-y` (`tools_line`) | none and same: exit 0, the delivered version; older: exit 0, upgraded to it; newer: the version left and the exit status recorded; no events in any |
| `07-p3-admin-newer` | `sudo -n <product>-admin /mnt/probe --user <account> --port <port>` over the newer fixture, after `07-account` | exit 1, the newer version left, the `ERROR:` line that names the older file, no events |
| `07-p3-setup-newer`, `-setup-older` | the newer fixture installed over the delivered version, then `dnf downgrade` to the older one from the version `-newer-installed` left | exit 0, the fixture's version |
| `08-p5-admin` | `sudo -n <product>-admin /mnt/probe --user <account> --port <port>` with the account of `07-account` | starts from the delivered version; exit 0, `PASS:`, no events |
| `10-gpgcheck-on` | `localpkg_gpgcheck=1` in `/etc/dnf/dnf.conf` | dnf's own configuration API reports it in effect |
| `10-p6-refused` | after `09-reset-prod` and the same preparation: the manual's tools line | starts without tools; exit 1 with the line `Package <product>-tools.rpm is not signed` anywhere in the output (another error or file fails the case), still no tools, no events |
| `10-p6-exception` | the manual's line for an accepted exception (`tools-exception`) | starts without tools; exit 0, the delivered version, no events |

Recorded cases fail only when the probe cannot record or the state the next
case starts from changed. Because P-1 and P-2 may be denied on purpose, the
final audit step collects the events without the check (`audit`, not
`audit-check`). The controller keeps a copy of the image and the fixtures in
the run folder for the second transfer after the reset; `11-remove-copies`
removes them when the scenario ends, also after a failure, and a failed
removal makes the run NOT CLEAN. Local checks: `acceptance/test_install_probe.py`.

Backlog 109.1: how an RPM should carry several images when a restricted container
builds it (`acceptance/image_layout.py` and `image_layout_dev.py`). An experiment: it
changes no product code, and `deploy.sh` and the manual are not involved:

```sh
python3 acceptance/acceptance.py --run "image-layout-$(git rev-parse --short HEAD)" --image-layout run
```

DEV needs the internet, its package repositories and about 10 GiB free; PROD about 6 GiB.

| Step | What it does | Required |
| --- | --- | --- |
| `04-prepare` | Builds the builder (Oracle Linux 9, Skopeo, rpm-build) and a synthetic component of five .NET images on one base: one for an init container, one in Docker's format with a `HEALTHCHECK` and the others in OCI's. Starts a registry with a login and a certificate from a lab CA on an internal network | |
| `04-publish` | Pushes the demo's and the synthetic images to `registry.lab.test/docker-prod/team/` | The builder is not root, has no capabilities, engine or internet, and a read-only root |
| `04-build` | Packs every component in each layout: `podman` (one archive, as releases were before), `skopeo` (one archive per image) and `oci` (one OCI layout) | The same image IDs and the health check in all three; Docker and OCI manifests unchanged in the OCI layout; only `linux/amd64`; the registry's log shows manifests and blobs of every image |
| `04-failures` | No login, wrong password, unknown CA, missing tag, wrong architecture, stopped registry; for both Skopeo layouts | The job stops for that reason, delivers nothing and shows no password |
| `05-install` | Installs the synthetic component's three RPMs on offline PROD | SELinux enforcing, an empty image store |
| `06-load-*` | Loads each layout as the lab user, with time and highest disk use | The image IDs from DEV, and the health check |
| `06-defects-*` | Another image already under a tag; a truncated file that only the last image needs, then the good one | Both are noticed. With several files the four other images load before the failure, with the right IDs; the same command finishes |
| `06-pod-*` | A Pod whose init container and application are two of the images | Starts without a pull |

The report's metadata has the numbers under `image_layout_results`: `components` (images and shared
layers), `growth` (each layout beside the one archive, per component and for the whole delivery),
`jobs` (time and disk use of each build) and `loads`. The registry, its network, the login
and the certificates are removed also after a failure. Local checks:
`acceptance/test_image_layout.py`.

Focused lab results, exact tested commits, the six conversion points and the
public versus internal comparison are in [latest results](RESULTS.md).
The [remaining fixed-matrix results](RESULTS.md) record five
CLEAN PASS scenarios at `0ece0c1`, including renamed and the corrected Identity
baseline; those runs do not include the focused app3 scenario.

# Same-version status failure/retry (backlog 39)

The opt-in `--status-retry` flag adds a controlled daemon-reload failure and retry
on disposable PROD, after app installation. It checks incomplete status with the
old container still active, then verifies the new public config value inside the
replacement container. Normal and renamed scenarios are supported. Protected
release code and trust rules are unchanged; original config is restored through
install. See [probe commands, negative control and verification limits](RESULTS.md).
The existing matrix without this flag does not exercise this failure path.

# Protected releases (backlog 69)

Production lab steps install release RPMs through `<product>-admin` into
`/var/lib/<product>/releases`; phase 1 uses trusted unsigned deliveries. Every
scenario's `07-release-protection` (in `--rpm-manual`: `06-release-protection`)
first proves it runs as the runtime account (UID) and finds its target, then
tries to change, add, link, move or chmod in a release tree, to add a release
directory and to rename `releases/` and the product root; only a refusal
counts, any other error fails, and `rpm -V` must stay clean. The earlier `07-release-safety` probe of `release.py`
was removed with it (last present at `fd3a311`). See [results](RESULTS.md).

# An older app1 after its data was deleted

At the end of normal, `--first-app app2` and `--status-retry`, `10-older-app1`
starts from app1 uninstalled with its data kept. With only the older app1
delivered, `myproduct --environment lab app1` is refused and changes no file,
volume or container. The newer app1 is delivered and installed again; a table is
created in its database. After `--uninstall app1 --delete-data` and `--remove
app1`, the older app1 is accepted. Its client certificate, which is delivered
and not generated, was deleted with the data, so the installation stops after
`init-config` and names it; the uninstall record then names the older delivery.
With the certificate delivered again the repeat completes. The table is gone, and `10-older-e2e` signs in and uses both
apps. `test_component_return.py` checks that each defect fails the step.

# A new ENVIRONMENT variable on the next dev up

The `database-runtime` step on DEV (`03-database-runtime` in the normal
scenario) also runs `environment_update_test.py`. It builds a
disposable one-component product from this checkout's tool files and an
existing local image, runs `./dev/dev.sh up`, adds `ADDED_SETTING` under
`ENVIRONMENT` in the component's `config.defaults.yaml`, overrides
`OVERRIDDEN_SETTING` (regular container) and `INIT_SETTING` (an `always` init
container that prints it) in `config/dev.yaml`'s `overrides` block (backlog 84)
and runs `./dev/dev.sh up` again, with `build/`, containers and credentials
left in place. It passes only if the first containers have the common values
and lack the added variable, the second `up` replaced the container,
`ADDED_SETTING`, the retained `EXISTING_SETTING` and both overrides have their
exact values inside the running and the init container, and the generated
secret is unchanged byte for byte. Only those four variables are read; only
the probe's own pod, volumes, network and image alias are removed.
`test_environment_update.py` checks that each wrong observation fails and that
this checkout's `deploy.sh prepare` renders the probe's product as expected.

# Secret-derived init environment (backlog 61)

The normal `database-runtime` and renamed-product dev flows now run
`init_secret_test.py`: real product rendering, an exited `always` init process,
ordinary-container control, direct kube replacement and relocated-release Quadlet
rerender/restart. Like `./dev/dev.sh up`, the direct dev play uses the probe's own
product network, so the second `deploy.sh prepare` accepts the previous pod
(backlog 100). Assertions require fresh execution and the exact nonempty value;
a healthy main container cannot hide a failed or skipped init. No database or
private organisation image is required. See [the offline scenario and safe
operator diagnostic procedure](RESULTS.md). Normal and renamed lab runs at
`52f28e4` both passed the real probe, including replacement and relocated Quadlet
rerender/restart; see [recorded evidence and limits](RESULTS.md).
Local product and harness tests remain separate from that runtime evidence.

# Portable component files (backlog 57)

The app1 demo ships idempotent SQL via `component_file` and an imported read-only
PVC. After dev-up, normal and renamed scenarios require both public seed rows;
PROD health requires only `reference` with the selected release's value, and
refuses missing/stale rows or a dev row in production. An installed app missing
its consumer is still rejected by the item 56 checks.

`upgrade-bundle` now uses `seed_upgrade.py`: an isolated checkout changes exactly
app1's version line in its `component.yaml` plus reference SQL and supplies the sources; the source
checkout's own `bundle.build` builds only app1's release RPM into its
`dist/rpm/` (built once; the same content is reused, never replaced). It is
transferred as a release RPM, and the operator's checkout stays unchanged. On PROD the
`upgrade` step places the target environment file `state/lab.yaml` (all five
components, an override of app1's `DEMO_CONFIG_LAYER`, backlog 85) and
deploys with `--environment lab`, as every later install of the run does. Upgrade explicitly requires `release-v2` in the
database. Persistent checks permit only the changed public seed import archive;
config, credentials, Todo data and sibling assertions remain required. Item 53's
changed-application-image work is still separate and should extend that builder.

`database-runtime` also calls `seed_retry_check`: real declared SQL init fails
after an earlier step commits, refuses consumer startup, then repairs/reimports
and replays while checking retained Todo rows and no duplicate seed rows. Stubbed
harness tests protect those assertions; the actual lab run is outstanding.
See [latest results](RESULTS.md) for verification and runnable commands.

# Config layer marker

app1's `ENVIRONMENT` has a public `DEMO_CONFIG_LAYER` marker (`defaults`). Both
normal and renamed dev-up steps verify the rendered value and the running
backend's single environment key and require its absence in the sibling
backend. Production `healthy()` verifies `defaults` for app1/orders when
installed, and `environment-lab` for app1 after the app1 upgrade (the `upgrade`
step records that scenario input in the run directory, `expected-app1-layer`,
with the same value it writes into `state/lab.yaml`), plus sibling isolation
for app2/inventory.
The renamed generator carries and renames component dev maps as declarations.
Owner/help-only scenarios require no app marker. No full environment is printed.

See [latest results](RESULTS.md) for checks, runnable lab commands and
outstanding runtime verification. Stubbed harness results are not Podman evidence.

# Secret templates and ConfigMap inline values (backlog 41)

The shipped demo's source releases declare one `version` per component in
its `components/<id>/component.yaml` (backlog 99; a product may omit it where
backlog 89 allows). The upgrade builders change only the selected
component's version (including renamed products). Unpacked bundles keep
an informational root `VERSION`. Keep demo versions on a single top-level
line such as `version: '0.4.13'`. The standard-library controller reads
that exact form. DEV uses PyYAML. See the [product matrix](RESULTS.md#product-matrix)
for the current scenarios.

[latest results](RESULTS.md) records local verification and the
pending lab commands. `database-runtime` now starts with a disposable direct
`kube play` and Quadlet env/file/update probe. Renamed-product runs execute the
same probe before generating `shop`, and validate renamed template references.

`--identity-only` installs Identity built from the current code, with app1's
dependency range built for an explicit Identity prerelease version
(`./build-bundle.sh --build 1 --version identity=<next patch>-rc.2`; the
recorded range must be exactly that version's), then upgrades Identity to
that version as build 41 and to build 42 of the same version, each built the
ordinary component-only way (`--build`, `--version`) from its own commit,
whose short hash its `identity_version.txt` (read from the RPM) must name,
without any config edit (backlog 88). The
ordinary `<product>` command, run as the runtime account, is first
interrupted (Ctrl+C to its process group) once build 42's descriptor is
published; the run fails if the descriptor is never seen or the command ends
first, and its output is printed only after a check that it holds no
database password. Status must show build 41 completed and 42 recorded with
an Identity install pending, and the administrator command run then must
print `kept: an installation of identity is unfinished` for build 41 and
keep both releases; a fresh `<product>` run finishes 42, which must
report `<version> build 42` in status and marker. Another content under
build 42 is refused by `./build-bundle.sh` before any RPM is written; the
build 41 delivery is then reported as installed while its release is
present, that run retires 41 and only 41, and delivered again it is refused
as older than build 42 (decision 6). Credential bytes,
config, database volumes, users, health, login and sibling checks remain
required; after the upgrade it verifies the new installed image using
`--database-check`.

The platform ConfigMap also composes `PUBLIC_ENDPOINT` from the public hostname
and HTTPS port. Every successful `healthy()` check requires this value to match
both the ConfigMap inputs and `printenv` in its actual proxy consumer, so all six
scenarios cover it (the renamed product uses gateway references). A missing,
unrendered or stale runtime value fails the scenario before success is recorded.

The probe is implemented, not lab-verified yet. Its runtime diagnostics are
captured privately; only pass/fail statements and the accepted env-inspection
exposure are reported. No new trust rules are installed.

---

# Release RPMs in the matrix (backlog 69 WP6)

Every scenario delivers its PROD releases as RPMs: `transfer()` has DEV build
the release RPM of the bundle (`release-rpm`, also for the renamed tree) and
copies it, with the tools RPM, to PROD; the install step then installs it with
`sudo <product>-admin <directory> --user <account> --port <port>`, which
also prepares the host on its first run and removes an older release once a
newer one is completed. Bundle signatures are not used in phase 1; DEV builds
unsigned bundles. Every release is build 1 (`HARNESS_BUILD` in
`acceptance.py`, `remote.sh`'s default) except the Identity builds 41 and 42
above, so release directories and RPMs are named
`<product>-<component>-<version>-1`.

---

# Product name (backlog 27)

`product:` in `bundles.yaml` names the installation root, units, network and
archives. `remote.sh` takes the product name as its 13th argument (exported as
`PRODUCT_NAME` for its Python steps); every scenario passes `myproduct` except
`--renamed-product`, whose generated catalog declares `product: shop`, so that
run installs under `/var/lib/shop` with `shop-*` units and archives. Since
backlog 64 the runtime account is a separate ordinary login account,
`<product>-ops` (`myproduct-ops`, `shop-ops`), with home `/home/<account>`;
see [production layout verification](RESULTS.md).

---

# Registration removal (0.4.10)

`--renamed-product` now also builds a newer inventory release without route and
client on DEV, installs it on PROD and checks that `/stock` returns 404, the
inventory client is gone and orders still works, before the existing inventory
uninstall. See [verification](RESULTS.md).

---

# Declarative components (0.4.9)

`--renamed-product` generates gateway, login-service, orders, inventory and
manual from the demo with `acceptance/renamed_product.py` (YAML and runtime
settings only) and runs dev, bundling, source removal of manual, offline
install, login/CRUD, restart, redeploy and scoped uninstall. The demo's dev
start now calls `dev/demo-credentials.sh` before `dev/dev.sh up`. Not yet run
in the lab; see [verification](RESULTS.md) for the commands.

---

# App1 database init (0.4.8)

The schema probe compatibility fix and current verification are recorded in
[latest results](RESULTS.md). Historical failures and reports are
preserved; use that report for the new focused and full-run evidence.

App1 now uses an actual schema init container. The existing `database-runtime`
action also runs its init command in a disposable pod and replays it after
inserting a row. Fresh app1-first/app2-first and platform/help-only scenarios
remain applicable. A fresh app1-first run with the probe fix now passes real
init/replay, retained data, the full lifecycle and target audit. App2-first and
focused platform/help-only were not rerun for this fix. See
[init verification](RESULTS.md) for the original implementation report and
[probe verification](RESULTS.md) for current results and limits.

---

# Standard nginx from YAML (0.4.7)

Platform uses stock nginx and a mounted public ConfigMap template. Existing
fresh app1-first/app2-first and platform/help-only scenarios remain applicable.
The local harness is verified, but real nginx/Podman/HTTPS/DNS and target policy
checks still require the authorized lab. See [proxy verification](RESULTS.md)
for scope, local results and the remaining matrix. Older evidence below does
not verify this release.

---

# File source declarations (0.4.6)

Current SECRET_FILES/VOLUME_FILES IDs contain lists of `{path: ...}` sources
with optional `generate: [filename]`. Generation and delivery share one
source declaration; there is no separate generation field or old-format fallback.
See [file-source verification](RESULTS.md) for local checks and target gaps.
Earlier schema/counts below are historical, not the active config contract.

---

# Supported layout cleanup (0.4.5)

Current deploy/dev/certificate preparation no longer scans for former core or
combined platform/Identity state. No migration or cleanup is introduced. The
active runner's old-layout refusal scenario is removed; current fresh install,
upgrade, retry and scoped uninstall checks remain. See
[cleanup verification](RESULTS.md) for scope, retained historical
fixtures and local results. Historical sections below do not describe current
old-layout refusal behavior.

---

# App credential delivery (0.4.4)

Apps now deliver session/client credentials through backend-only read-only
Secrets with requested file mode `0400`; the unused Identity API-secret is
removed. Source files, generation and retry preservation remain unchanged.
See [credential delivery verification](RESULTS.md)
for local coverage and required fresh target checks. Earlier reports below are
historical evidence, not verification of this change.

---

# Deploy package acceptance (0.4.3)

The stable `./deploy.sh` entrypoint now uses `python3 -B -m deployment`. Current
bundles ship `deployment/`. Since backlog 69 the release RPM's files are
trusted through the RPM database (until then each bundle had its own fapolicyd
trust file); the harness checks sibling trust as described under the local
checks. No bytecode, migration or old-module compatibility is added.

Use the existing fresh-install/lifecycle matrix from a clean committed checkout:

```sh
python3 acceptance/acceptance.py --run package-app1-first --first-app app1 run
python3 acceptance/acceptance.py --run package-app2-first --first-app app2 run
python3 acceptance/acceptance.py --run package-help --platform-help-only run
```

Each run resets the configured disposable VMs. Directory trust remains unverified
on a target until those runs pass; local transport stubs are not evidence of real
fapolicyd behavior. See [latest results](RESULTS.md) for results and
limits. Older sections below describe earlier release layouts and evidence.

---

# Credential paths (0.4.1)

Fresh installations use `credentials/` below each component's state directory,
including `build/dev/<component>/credentials/` in dev. The older sections below
retain their historical paths and evidence. No credentials are migrated and no
fallback path is provided. See [latest results](RESULTS.md) for current
verification results and pending fresh-install lab commands.

---

# Current Identity acceptance (0.4.0)

From a clean committed checkout, run each against disposable lab snapshots:

```sh
python3 acceptance/acceptance.py --run identity-app1-first --first-app app1 run
python3 acceptance/acceptance.py --run identity-app2-first --first-app app2 run
python3 acceptance/acceptance.py --run identity-upgrade --identity-only run
python3 acceptance/acceptance.py --run help-no-identity --platform-help-only run
```

These commands reset both configured lab VMs. The full matrix retains reboot,
app-only, help-only and platform-only checks and adds an actual Identity-only
image/content upgrade. `--identity-only` focuses on that upgrade with both apps;
`--platform-help-only` installs no Identity and checks HTTPS help through the proxy.
Only the changed component's archive/checksum is transferred during its upgrade.
See [latest results](RESULTS.md) for evidence and remaining lab work.

The former platform/core documentation below is historical. Current bundles are
platform, identity, app1, app2 and help; current credentials belong under identity.
Historical `--legacy-refusal` and `--upgrade-020` scenarios are not options in
the current runner. Their historical versions are available in git; the successful
0.2.0 upgrade must run at commit `511099e`, as documented below.

---

# Historical platform acceptance (0.3.0)

Run the normal fresh-install/lifecycle matrix from a clean committed checkout:

```sh
python3 acceptance/acceptance.py --run platform-app1-first --first-app app1 run
python3 acceptance/acceptance.py --run platform-app2-first --first-app app2 run
python3 acceptance/acceptance.py --run platform-help --help-only run
```

Each run resets the configured disposable lab VMs. Platform is transferred and
installed separately before the chosen first app. All four bundles are checked;
app-only, help-only and platform-only upgrades preserve unaffected components.
Platform version requirements and installed dependency metadata are enforced.

The former core-layout refusal scenario is retired from the current runner.
Its implementation and instructions are retained in git at `b95df9c`, and the
original results remain in [latest results](RESULTS.md). Those results
are historical evidence, not expected behavior of the current release.

The historical successful 0.2.0-to-0.2.1 upgrade remains at commit `511099e`:
run `--upgrade-020` from a checkout of that commit, before running a resettable
platform scenario. The current CLI does not offer that flag; unknown options fail before lab setup.
See [latest results](RESULTS.md) for scope, local checks and lab gaps.

The documentation below is retained verbatim as historical core-layout guidance
and evidence through 0.2.1; its bundle/filename assumptions do not describe 0.3.0.

---

# Acceptance: dev → bundle → offline prod

Run from the controller (a Linux laptop with Python 3.11+, git, SSH and scp):

```sh
python3 acceptance/acceptance.py --run 2026-10-13-run-24 run
# Separate fresh-snapshot run for the reverse installation order.
python3 acceptance/acceptance.py --run 2026-10-13-run-25 --first-app app2 run
```

**This rolls both configured VMs back to their snapshots and deletes their
current state.** Use only the two disposable lab VMs. Starting a run is
consent to rollback, network isolation, installation and reboot in these VMs.
No root access is needed on the controller. All controller tools use only the
Python standard library. VM-1 uses a separate venv for the HTTP tests.

## One-time setup

1. Create two Oracle Linux 9 VMs on the lab network. Use the same CPU architecture,
   enough disk for the .NET/Python/nginx images and the bundle, SELinux enforcing
   and active firewalld. VM-2 is the hardened production target and must have fapolicyd
   active. VM-1 is the developer machine, matching the laptop in `podman_test`,
   and must have fapolicyd inactive and disabled. That difference is established only
   when `clean-dev` is created, never during an acceptance run.
   VM-1 must have internet. VM-2 needs internet only during this preparation.
2. Install the prerequisites **before the snapshot**, on both VMs:

   ```sh
   sudo dnf install -y podman python3 python3-pyyaml openssl curl git tar gzip nftables firewalld fapolicyd policycoreutils-python-utils
   sudo systemctl enable --now firewalld
   python3 -c 'import yaml, venv'
   podman --version
   test -x /usr/lib/systemd/user-generators/podman-user-generator
   ```

   VM-1 must be able to build rootless and download Python packages. The system Python on
   VM-2 with PyYAML is enough; nothing is installed with pip there. Use Podman with
   user Quadlet and multi-image save (Podman 5.x); the actual versions are recorded in the report.
   No app images may be preloaded to hide gaps in the bundle.
3. Add the laptop's SSH key to the user's authorized_keys and confirm the SSH host keys
   on the laptop. The test uses `StrictHostKeyChecking=yes`. Enable lingering for
   the lab user so that rootless containers and the runtime directory survive SSH:

   ```sh
   sudo loginctl enable-linger "$USER"
   printf '%s ALL=(ALL) NOPASSWD: ALL\n' "$USER" | sudo tee /etc/sudoers.d/90-offline-acceptance
   sudo chmod 0440 /etc/sudoers.d/90-offline-acceptance
   sudo visudo -c
   sudo -n true
   ```

   After each rollback the harness turns lingering off again for this user on VM-2, so
   that the user's own manager does not start at boot, where fapolicyd can deny it. The
   product's runtime account keeps it, and any denial still fails the run.

   These are lab permissions, not a production recommendation. The journal should be
   persistent. Check the clock/NTP before the offline test.
4. Create a Proxmox API token user limited to these two VM IDs with
   `VM.Audit`, `VM.PowerMgmt`, `VM.Snapshot.Rollback`, plus audit access to
   task status, HA and firewall settings. The token needs no right to
   change node/datacenter firewalls. Create a token file with mode 0600 outside Git:

   ```text
   PVE_HOST=<DNS name matching the Proxmox certificate>
   PVE_NODE=<node>
   PVE_TOKEN_ID=<user@realm!token>
   PVE_TOKEN_SECRET=<secret value>
   PVE_CA=/absolute/path/pve-root-ca.pem
   ```

   An existing token and CA from `podman_test` can be used. The TLS chain and host name
   are verified; only Python's newer STRICT requirement for Key Usage in the Proxmox root CA
   is relaxed, as in the inspiration repo's client. The token is sent only in an HTTP header.
5. Check that both VMs are clean: no pods, containers, volumes or
   Secrets in either rootless or rootful storage; no
   `/etc/containers/systemd/myproduct.*`; no account `myproduct-ops` or
   `/var/lib/myproduct`. These state requirements are checked after rollback,
   before isolation/installation (an earlier failed run may remain before rollback). Do not put the lab VMs under Proxmox HA.
   Shut the VMs down cleanly, take the snapshot `clean-agent` and start them again. The snapshot
   must contain SSH/sudo, packages and network, but no application state.
   This matches the preparation in `podman_test`'s
   `deploy/scripts/lab/prepare-agent-snapshots.sh`. Do not run that script blindly:
   it has lab-specific VM IDs and overwrites guest state.
   For VM-1 a separate snapshot is created from `clean-agent` with the script below.
   The original snapshot is kept for `podman_test`. No packages,
   trust rules, SELinux or firewall settings are changed.

6. The Proxmox VM firewall must be disabled and the NICs connected in the baseline.
   A snapshot rollback does not necessarily reset external firewall rules.
   Readiness rejects deviations; it does not change node/datacenter rules.
7. Copy `lab.example.env` to
   `~/.config/podman-offline-acceptance/lab.env`, fill in verified values,
   set the directory to 0700 and the file to 0600. Never guess VM IDs or IPs.
   `LAB_CIDR` is the actual lab subnet (/24 or narrower).
   `PROD_HOST` is the app's name, not necessarily the VM's OS host name. The current
   product uses `myproduct-proxy`, which Podman DNS also resolves internally.
   The external HTTP test uses `CONNECT_IP` and needs no change to `/etc/hosts`.

To test with fapolicyd 2.0.1 as well, roll PROD back to `clean-agent`, run
`sudo dnf upgrade fapolicyd-2.0.1-1.el9`, check that only fapolicyd,
`fapolicyd-selinux` and `lmdb-libs` change, reboot, shut down and take the snapshot
`clean-agent-fap201`. Copy `lab.env` to `lab-fap201.env` with
`PROD_SNAPSHOT=clean-agent-fap201`, and select it with
`--config ~/.config/podman-offline-acceptance/lab-fap201.env`. If Proxmox can roll
back only to the newest snapshot, as on ZFS storage, delete `clean-agent-fap201`
afterwards: every ordinary run rolls PROD back to `clean-agent`.

## Create the developer profile once

After filling in the configuration file above, run on the controller:

```sh
mkdir -p -m 700 ~/podman-offline-acceptance-runs/preparations
# Use a new log file name and keep the log.
(umask 077; python3 acceptance/prepare_dev_snapshot.py --create   > ~/podman-offline-acceptance-runs/preparations/clean-dev.log 2>&1)
```

The script stops the VM configured as DEV, rolls it back to
`clean-agent`, starts it, checks the baseline and runs exactly
`sudo systemctl disable --now fapolicyd`. It still checks Enforcing
and active firewalld, shuts the VM down cleanly, creates `clean-dev` and starts
it again with a new profile check. It rejects an existing `clean-dev`, checks
that `clean-agent`'s snapshot configuration is preserved and sends no operations
to PROD. Then update the local `lab.env` to `DEV_SNAPSHOT=clean-dev`;
`PROD_SNAPSHOT=clean-agent` stays.

Readiness requires DEV: fapolicyd inactive/disabled, PROD: fapolicyd active,
and both: SELinux Enforcing and firewalld active. The profiles are recorded before
rollback and checked again from the snapshots after rollback. A wrong profile
stops the run, never an automatic change. Both VMs must therefore be running with
the right profile before readiness.

## Upgrade from a real earlier delivery

```bash
python3 acceptance/acceptance.py --run upgrade-1 --upgrade-from 1393db2 run
```

`--upgrade-from <commit>` (`acceptance/upgrade_run.py`) builds two deliveries of
platform, identity, app1 and help on DEV: one from the earlier commit with that
commit's own build command and demo credentials, and this checkout's as build 2.
PROD is reset first, stays offline and has umask 077 as in `--rpm-manual`. Before
any VM changes, the commit must be an ancestor of HEAD with older tools, no newer
component and the same platform and identity versions.

| Steps | What happens | What must hold |
| --- | --- | --- |
| `06-earlier-*`, `07-*` | The earlier manual's own command lines install the earlier tools and releases; a user signs in and saves to-do items | The exact package inventory; health, sign-in, database and markers |
| `08-*` | A delivery with only the new tools, then `myproduct` | Every earlier release stays; no file in `state/` or the units changed, and no service or container restarted |
| `09-*` | A delivery with only app1 | app1's service and containers are new. Only the five files in `own_files` changed; every other component has the same service, pods and service container |
| `10-*` | The whole delivery, then `sudo myproduct-admin` again | All components at build 2; the earlier releases are removed only when unused |
| `11-*` | Reboot | Exactly the four components at build 2 are complete and active, before any command that could repair them; still offline |

After each of `08` to `11`: configuration, credentials and the CA are byte for byte
those from before the upgrade, both users' to-do items are there, and sign-in and
the database work. `*-packages` compares every package on the host, not only the
product's. The report records both revisions, the versions and each RPM's SHA-256, which
PROD also computes from the mounted medium. The `*-installed` and `*-changed` steps
compare `deploy.sh status --json`, the pods and the containers with each installed
release's own manifests, and the image IDs with its images (either format): the two deliveries
can use the same image tags. A service container belongs to the component whose
installed YAML gives it its name. The digests of files in `state/` and the units stay
in the controller's memory, and a failure names files only. Files whose names start
with a dot are left out.

Commits to start from:

| Commit | Tools | State |
| --- | --- | --- |
| `1393db2` | 0.3.25 | The oldest tools version that can be used. [CLEAN PASS](RESULTS.md#upgrade-from-real-earlier-deliveries) |
| `7609ec8` | 0.3.32 | Three tools versions back. [CLEAN PASS](RESULTS.md#upgrade-from-real-earlier-deliveries) |
| `c3038712` | 0.3.56 | The last with one Docker archive per release, and the tools as `myproduct-tools.rpm`. [CLEAN PASS](RESULTS.md#upgrade-from-real-earlier-deliveries) |
| `346aae0`, `58bc443` | 0.3.26, 0.3.34 | Accepted by the scenario; not planned, as they lie close to the two above and the checkout |
| `fadec15`, `a60ff3e`, `1bfb02d` | 0.3.24, 0.3.15, 0.3.11 | Refused by the scenario: Identity 0.4.15. Identity 0.4.16 needs another signing credential and a hand-edited `config.yaml` (backlog 45b), so this is not an ordinary upgrade |
| The delivery on a real server | unknown | Gap: its commit is not recorded |

Not covered: an environment file made with the earlier delivery, app2 and app3,
fapolicyd P2, an interruption during the upgrade, and the earlier RPM files
themselves: they are rebuilt, with today's base images.
Local checks: `acceptance/test_upgrade_run.py`.

### A reviewer does the upgrade

```bash
python3 acceptance/acceptance.py --run walkthrough-1 --upgrade-from 1393db2 --walkthrough run
```

With `--walkthrough` the run prepares the server for the
[independent walkthrough](../docs/REVIEW_GUIDE.md#independent-walkthrough-on-an-installed-server)
and leaves the upgrade to a reviewer. It needs a terminal, since it waits. Add
`--two-certificates` for a longer task: the delivery then also replaces the certificate
Identity signs logins with, so two components have files that differ from those in use.
Take another reviewer for each run.

1. The earlier delivery is installed without help and used, as `06-*` and `07-*` above.
   The latest result is [here](RESULTS.md#a-reviewer-does-the-upgrade-backlog-1086).
2. One new medium holds the whole new delivery and the new certificates. It is attached
   to PROD as a disk, not mounted.
3. `~/podman-offline-walkthrough/<run>/` on the controller gets the manual, `TASK.md` with
   the server's values, and the two logins. The run waits. The reviewer, a person or an AI
   agent started **in that folder**, writes `REPORT.md` there. Do not help: note what was
   asked. The seconds of `08-walkthrough` are the time used.
4. You are the reviewer's colleague with a browser. When asked to try app1, type `try`:
   DEV signs in as both users and looks for their to-do items. Pass on only the answer.
   It is a programmed sign-in, not a browser. `NO ANSWER` is a fault in the laboratory:
   let the reviewer wait, and try again.
5. Type `done`, also when the reviewer stopped. Then every `09-*` check runs, also after a
   failed one: the state is read; all four components run at the new build; the packages
   of the new delivery are installed; settings, credentials, to-do items and sign-in from
   before are kept; each delivered certificate is the one in use, also over HTTPS and in
   Identity's published key; and no old private key, nor the password of one, is a file in
   `state/`, hidden files not read. A failed check means NOT CLEAN: for
   a task half done that is a result, not a fault in the run.

The reviewer's copy of the runtime user's key is deleted when the wait ends, also by
Ctrl+C, `kill` or a closed terminal. The administrator's login is your own and goes on
working. After a run that ended without its cleanup (`kill -9`, a power loss), delete
`runtime-key` in the reviewer's folder and `$XDG_RUNTIME_DIR/podman-offline-*`. PROD keeps
its state, the public key included, until the next run. If PROD is restarted during the
walkthrough, the medium is gone; start again. An AI agent runs as you and could read other
folders: ask what it read, or give it an account of its own.
Local checks: `acceptance/test_walkthrough.py`.

## The whole catalog in one delivery

```bash
python3 acceptance/acceptance.py --run "catalog-$(git rev-parse --short HEAD)" --whole-catalog run
```

`--whole-catalog` (`acceptance/catalog_run.py`) delivers every component of
`bundles.yaml` together, the way a supplier and an operator do: one
`./build-bundle.sh` without arguments on DEV, one read-only medium, the manual's own
command lines on offline PROD, and an environment file. Like every scenario it rolls
**both VMs back** to their snapshots first; everything on them since then is lost.

What must arrive and run is read from the checkout's `bundles.yaml` and each
`component.yaml` before the build (`acceptance/catalog_inputs.py`), never from what the
build made. A component added to the catalog is therefore required at once. The
environment file lists the same components, with the Identity settings of
`config/whoami.yaml` for app3.

| Steps | What happens | What must hold |
| --- | --- | --- |
| `03-*`, `04-*` | The expected components are read; one build; the supplier's credentials | `dist/delivery/` holds exactly one RPM for each component and the tools, and each file holds the package it is named after |
| `05-*`, `06-insert` | The medium is sent and mounted | Exactly the built files, by SHA-256 computed on PROD, and the credentials |
| `06-*` | The tools, then one `sudo myproduct-admin /mnt` | Every release installed; the exact package inventory of the host |
| `07-*` | The environment file, then one `myproduct --environment prod1` | The file on PROD lists exactly the catalog and has app3's Identity settings. Exactly the catalog is complete and active with its releases' own images; the checks below |
| `08-*` | The same medium and the same two commands | No package, file in `state/`, unit, service or container changed or restarted |
| `09-*` | Reboot | Everything is active before any command that could repair it, from unchanged files; still offline; the checks below |

After each of `07`, `08` and `09`: every container is healthy, sign-in and to-do items
work in app1 and app2 with their own databases, Help is served, and app3 signs in and is
registered as an API with Identity. After `08` and `09`, the to-do items and the app3
session from `07` are still there. These checks are the demo's (`PROBES`); the rest knows
no component by name, except which of them get demo credentials.

The report's `whole_catalog` records the expected versions, the SHA-256 of each file as
built and as received, and what ran at the end, beside the revision.

The second administrator command copies the same credentials to `incoming/` again. The
runtime command then removes the copies, since they match the files in `state/`, and gives
no warning; PROD is searched for copies left behind.

[Lab-verified](RESULTS.md#the-whole-catalog-in-one-delivery). Not covered: fapolicyd P2, upgrades, and a first installation that is interrupted.
Local checks: `acceptance/test_catalog_run.py`.

## The highest disk use during a command

The product estimates the disk space from file sizes, and values from before and after
a command miss the files that dnf and Podman remove again. `acceptance/disk_use.py`
therefore reads the free space of `/var/lib/<product>`, `/var/tmp` and `/tmp` on PROD
20 times a second while one of the manual's commands runs:

| Scenario | Command | Installs |
| --- | --- | --- |
| `--whole-catalog` | `06-manual-admin`, `07-manual-runtime` | Every component, on a new server |
| `--upgrade-from` | `10-manual-admin`, `10-manual-runtime` | New versions of every component but app1 |
| `--recovery` | `11-manual-runtime-platform` | platform again, the same build |

The report's `disk_use` has, for each command and disk, the highest use, what was kept
and the product's estimate, in MiB, with the size of each release. The estimate is only
for that command: the warning of step 3 adds both commands' estimates. A use above the
estimate is recorded and fails nothing, as the product's warning stops nothing. What
other programs on the server write meanwhile is counted too, and a peak shorter than
50 ms can be missed. [Lab results](RESULTS.md#disk-use-beside-the-estimate-backlog-1162).
Local checks: `acceptance/test_disk_use.py`.

## Recovery from each refusal

```bash
python3 acceptance/acceptance.py --run "recovery-$(git rev-parse --short HEAD)" --recovery run
```

`--recovery` (`acceptance/recovery_run.py`) gives the operator platform, identity,
app1 and help with the mistakes and faults below. [Lab-verified](RESULTS.md#recovery-from-each-refusal). Each
refused command must give its reason, have exactly one row in the manual's table of
messages, with the role and remedy the scenario uses, and leave every package, file,
container and volume as it was, but for the files that step writes, each by its name.
A delivered credential may move from `incoming/` to `state/`, never change or
disappear, and what an installation generated is not made again. The manual's remedy is then carried out, and **exactly the same
command** must pass. A remedy that leads to the same refusal fails as a loop, and a
refusal that is never followed up fails the run. An interruption counts only when
closing the terminal ended the command. If the command got further than the files the
step may write, the step fails: the terminal closed too late, which says nothing about
the product.

| Steps | Refusal | Remedy |
| --- | --- | --- |
| `06` | None: the disk has room for the packages, but not for their images too | Step 3 warns twice and passes; repeated before step 7 it does not warn, as the manual says |
| `06`, `07` | identity was not delivered; no credentials; a wrong key was delivered first; full disk while the administrator copies credentials | Another delivery; the runtime user removes the wrong file; free space and the same command |
| `08`, `09` | Full disk during the first installation: with room for the secrets but not the images, then with none; a lost connection | Free space; the same command. Generated secrets are complete and kept |
| `11` | A credential in use is delivered with other content | The runtime user removes the delivered copy |
| `12` | Full disk during an upgrade, for the administrator's packages and for the runtime user's images | Free space; the same command |
| `13` to `15` | The platform with other content under the same version and build; removing what others still need, as both roles; app1 before what it needs is back | Uninstall and remove in the order the refusals give, then a delivery with the replacement and every removed component |
| `16` | app1's data was deleted on purpose, and its credentials with it | Its credentials are delivered again; the others keep theirs |
| `17` | A build of app1 whose init container always fails; its correction needs a newer platform; a pod is left when it is uninstalled | app1's installation is given up; the platform, then the corrected app1, with the original data |
| `18` | A build of app1 whose app container crashes after every start; the host restarts | The correction, which needs nothing newer, is delivered; the ordinary command finishes with it, with the data |
| `19` | A first installation of app1 loses its connection; the host restarts | app1's installation is given up; the same command as before installs it with the credentials the first attempt made |
| `20` | New certificates are delivered for files in use: HTTPS, app1's own, and the signing of logins | The files the refusal names are moved away with the manual's lines ("Replace a certificate"); the same command takes the new ones |

In `17` no repeated command can pass, so the steps check the manual's "If a component
never starts" instead. The correction is delivered, but `myproduct` stops on the broken
build again: that is the block. The scenario then plants a pod without containers under
app1's prefix. The uninstall must name that pod and no other, which shows that app1's own
were gone, and must not have removed app1's unit files; without the pod, the same command
completes. Then nothing of app1 is installed, its uninstall record names the broken build,
and settings, credentials and named volumes are unchanged. `17-failed-start` puts in the
report (`failed_start`) the states systemd gave the failing unit, how often it was started
again, the pods `podman pod ps` showed and the init container's exit code. It fails only
if app1 runs, its unit is not loaded, or Podman has containers in a pod of app1 that `podman pod ps` does
not show.

In `18` and `19` a reboot comes in an unfinished installation. Before it, the pending
record must name exactly the build that was being installed, and app1's marker the build
before it, or be absent. After it, the product's file system is mounted, the other components
have started by themselves and no file is changed. In `18` only app1's backend may have stopped the
installation, and Podman must have restarted it; its exit code (4), where the account can read Podman's events, and the state systemd gives
app1's unit after the reboot are put in the report. In `19` the terminal is closed as soon as the
pending record is written, and the step fails if app1's unit files are written too.
systemd must then not know the unit when it is uninstalled. Before each
reboot the audit log is checked.

In `20` each refusal must name exactly the files to replace. The manual's lines are typed
in an ordinary shell. After each component the delivered files must be in `state/`, the
earlier ones aside in `old`, and no other credential changed. The HTTPS certificate users
get and Identity's signing key, the only one it publishes, must be the ones in `state/`, and a new sign-in to app1
must work before `old` is deleted. Identity is last: app1 has then used the earlier signing
key, and its backend must accept the new one without a restart. The new certificates are
from the same CA. Not covered: going back to the old files and a full disk between the two
files (product tests do), and a certificate that has really expired.

Users' to-do items, configuration and credentials are compared after the upgrade, right
after the refused replacement and after the replacement itself. Before the first
installation, `05-own-filesystem` makes `/var/lib/<product>` an XFS file system of
its own: the disk is then really full, for RPM and Podman too, without
taking the space of the host's audit log. Its 10 GiB image is reserved in full, so
PROD needs 12 GiB free in `/var/lib` after the media are transferred, of which about
2 GiB stay free for the host; with less the step stops before anything is installed. Each full disk is measured, and the output
must show the operation it stopped: copying credentials, dnf, writing the settings,
or loading an image; the runtime command must have warned about the disk before it
stopped. Podman writes also when the images are there already, so a disk that
is full from the start never stops a command at the product's own records. The file
system is in `/etc/fstab`, and `05-own-filesystem` mounts it through systemd as a boot does.

Not covered: a full system disk (`/usr`, `/etc`, `/tmp`), a disk that fills between
two writes of one installation, a full disk during an uninstall, an environment file, app2 and app3, and fapolicyd
P2. If the connection to PROD is lost while the disk is full, nothing frees it; the
next run starts from the snapshot. Local checks: `acceptance/test_recovery_run.py`.

## Starting states and their tests

Which test proves each starting state. Evidence levels, never to be mixed:

- **Simulated**: product tests, with host commands replaced and state made by the test.
- **Lab**: a real host, but the older version is this checkout with another number.
- **Lab, real earlier code**: `--upgrade-from`, on rebuilt deliveries of two earlier commits.

| Starting state | Action | Expected | Simulated (`tests/platform_tests/`) | Lab | Gap |
| --- | --- | --- | --- | --- | --- |
| Clean host | First install | Stops name the next action; then everything runs | `test_admin.py`, `test_runtime.py` | `--rpm-manual` `06`, `07`, a taken HTTPS port included; `--recovery` `06` with little disk space; `--whole-catalog` `06-*`, `07-*` with every component | |
| Clean or installed | The same delivery again | Nothing is installed or restarted | `test_an_unchanged_repeat_installs_nothing_and_asks_nothing` | `--rpm-manual` `06-manual-admin-repeat`, `07-nothing-restarted` | |
| Tools only | Install a release | As a first install | `test_first_installation_then_an_unchanged_repeat` | `--rpm-manual` `11-only-tools`, `11-replacement-runs`: tools left after every release was removed | |
| Platform only | Add components | Only the new ones are installed | None: `test_missing_packages_and_dependencies_change_nothing` proves only the refusals | normal: `06-install-*`, one after the other with `deploy.sh` | Through `myproduct`, with data already in use |
| Partial product | A dependency is missing | Refused before any change | `test_a_missing_dependency_is_named_before_any_step` | normal: `06-help-alone`, on a host where nothing is installed; `--recovery` `07-*` and `15-*` with the remedy | |
| Installed release | Same version and build, other content | Refused; the running release is untouched | `test_same_version_with_other_content_is_refused` | `--rpm-manual` `11-manual-admin-other-content`: the refusal's text; `--recovery` `13-*`: the running release after it | |
| Installed release | Replace it after that refusal | Uninstall, remove, deliver, install | `test_the_same_build_with_other_content_is_installed_after_removal` | `--rpm-manual` `11-*` with help's data deleted and platform's kept; `--recovery` `14-*`, `15-*` with a user's data | |
| Installed release | Higher build of the version | An upgrade | `test_a_new_build_of_the_same_version_is_an_upgrade` | `--identity-only`: builds 41 and 42 | |
| Installed release | Newer version | Only that component is upgraded | `test_an_upgrade_installs_only_the_newer_release_without_new_config` | normal: `10-*`; `--rpm-manual`: `09-*` | |
| Installed release | Older version | Refused | `test_an_older_release_than_installed_is_refused` | normal: `10-platform-downgrade` | |
| Older tools and releases | New tools alone | Old components keep running | None: `test_newer_tools_are_installed_first_and_started_again` proves only that the tools come first | Real earlier code: `--upgrade-from` `08-*` | |
| Older tools and releases | One component | Siblings untouched, data kept | Only that nothing else is installed: `test_an_upgrade_installs_only_the_newer_release_without_new_config` | Real earlier code: `--upgrade-from` `09-*` | Another component than app1 alone |
| Older tools and releases | The whole product | Everything new, data kept | None | Real earlier code: `--upgrade-from` `10-*`, `11-*` | app2 and app3; another platform or identity version |
| Several releases installed | Retirement | The unused ones are removed, never the newest | `test_an_older_release_is_removed_once_the_newer_one_is_completed` | normal: `10-*-retire`; `--rpm-manual`: `09-retired` | |
| Component uninstalled | RPM kept, data kept, install again | It comes back only when named | `test_an_uninstalled_component_stays_out_until_it_is_named` | `--rpm-manual`: the stop in `09-manual-runtime-environment-uninstalled` | Installing it again without removing the RPM first |
| Component uninstalled | RPM removed, delivered again | The kept data and override are used | Only that an older version is refused: `test_an_uninstalled_component_never_comes_back_older` | `--rpm-manual` `09-manual-remove` to `09-override-restored`: data kept until the package is removed, the override after the reinstallation; `--recovery` `15-persistent`, `15-markers`: configuration and data compared | |
| Component uninstalled | Data deleted, older release | Accepted, with no old data | `test_an_older_delivery_comes_back_once_the_data_is_deleted` | normal: `10-older-app1` | |
| Existing environment file | Change, remove, return | Only what changed is installed | `test_environment_components.py` | `--whoami` `10-environment-*` | An environment made with earlier code |
| Edited `config.yaml`, credentials, database | Upgrade | Kept unchanged and still used | `test_registration_removal.py`, `test_retry.py` | normal: `10-persistent-after`, `10-markers-upgrade`; real earlier code: `--upgrade-from` `*-persistent`, `*-markers` | A component's setting changed by the operator before the upgrade |
| Interrupted install | New login, same command | Completed | `test_a_failed_install_stops_and_the_next_run_resumes_it_first` | `--rpm-manual` `09-manual-runtime-interrupted`; `--status-retry` | A reboot between the interruption and the repeat |
| Interrupted install | A newer delivery before the repeat | The install is finished, then everything is upgraded | `test_a_stopped_install_is_finished_before_a_delivery_that_needs_a_newer_web` | `--recovery` `18-*`, with a reboot | A lab run where the newer delivery also has other components |
| An install that can never finish | Uninstall it, upgrade the platform, install the correction | The others are upgraded; the component returns with its data | `test_a_release_that_never_starts_does_not_block_its_correction`, `test_an_install_stopped_at_any_change_can_be_given_up` | `--recovery` `17-*`: an upgrade whose init container fails | |
| Interrupted first installation | Reboot, uninstall it, the same command | It is installed with the credentials the first attempt made | `test_an_install_stopped_at_any_change_can_be_given_up`, without the reboot | `--recovery` `19-*` | |
| Any of these | Operations in many orders, each stopped anywhere | Data and credentials kept, the same command completes | `test_sequences.py` | `--recovery` `17-*` to `19-*`: three chosen sequences | |
| Interrupted uninstall | Reboot, same command | Completed | `test_each_interruption_is_finished_by_the_same_command` | `--rpm-manual` `11-uninstall-interrupted` to `11-manual-uninstall-resumed` | |
| Interrupted RPM removal | Same command | Completed | `test_an_interrupted_removal_is_finished_by_the_same_command` | None | A lab interruption |
| Full disk | Free space, same command | No incomplete secret or record | Only a generated secret whose writing stops: `test_a_generated_secret_is_never_published_incomplete` | `--recovery` `08-*`, `09-*`, `12-*` | A disk that fills between two writes of one installation |

Unsupported: an operator's `config.yaml` from before Identity 0.4.16 (above). An
older version over kept data is refused by design; the manual's step 9 has the way back.

## Running and evidence

Commit test code and any allowed smoke changes first: readiness requires a
clean checkout. No push is needed: a Git bundle of exactly HEAD is sent to VM-1
and cloned there. Both local commits and offline Git access are therefore supported.
The product's offline bundle uses prepared localhost/ demo images and copies any
others from their registry with Skopeo, which VM-1 gets with rpm-build. Dev build and pull are separate steps; the demo
still builds its app images from source in every clean run.

For a private container registry deployment, VM-1's build user must already have a
working `podman login <registry>` and public CA certificate under
`~/.config/containers/certs.d/<registry-host[:port]>/ca.crt` (or the system
`/etc/containers/certs.d` equivalent) in the clean dev profile. Never put an
auth file, password or registry token in lab.env, Git or evidence. The default
demo needs no private registry credentials; real container registry authentication and
repository paths are not tested by the temporary registry scenario below.

The steps run in a fixed order: clean start, isolation, dev, bundle, installation,
checks, life cycle, reboot and upgrade. VM-2 is isolated **before the transfer**, with
a separate nftables filter and an enabled systemd oneshot unit before the network starts.
Only incoming SSH/HTTPS from the lab subnet is allowed, plus established
traffic and Podman's internal DNS. Outgoing traffic outside the lab network is blocked,
and external DNS requests are blocked too, also against the lab's DNS server. The internal
Podman network is allowed. IPv6 gets no external outgoing permission.
Firewalld stays active; opening HTTPS for the lab subnet is a documented
installation requirement. No incoming database ports are opened.

Isolation is proven with a registry curl, a public DNS lookup and a failed pull,
and repeated after reboot. A failed program lookup does not count as network evidence.
The test's evidence pull happens before installation; later journal checks for the product's
pull attempts start only at install. The network isolation is not removed afterwards.

Reports and artifacts are stored in
`~/podman-offline-acceptance-runs/<run-id>/` (0700), outside Git:

- `logs/<step>.log`: time, exact command and any stdin code, full
  output and exit codes. Expected failures in the blocking tests are explicitly marked.
- `record.jsonl`: one final result per step with duration and log path.
- `REPORT.md`: verdict, revision, clean checkout, VERSION, bundle SHA256, VM facts,
  boot IDs and timings. Fields that were not reached are absent.
- `EVIDENCE.md`: the generated report plus excerpts and SHA256 for each full log.
- The source Git bundle and the product bundle/checksum when those steps are reached.

The first failure gives `NOT CLEAN` and stops all following test steps. After a failure only read-only
prod launcher diagnostics, collection of the prod audit and cleanup of transferred secrets run. A Podman `Error:` with
exit 0 also counts as a failure. Run IDs and steps can never be reused. Readiness can
fail before rollback: then no clean-start test has run, and the report says so.
Do not repair VMs or change code during a run. There are no automatic new runs.

The CA certificate and demo passwords are transferred with scp to 0700 directories under
`$XDG_RUNTIME_DIR` on the controller and VM-1. No private signing or CA keys
are moved. Passwords are not logged; known tokens/passwords are also masked in the log writer.
`11-cleanup` removes transferred files, also after a failure. If SSH to VM-1 is down,
the cleanup fails and the verdict cannot be CLEAN PASS; the remote
runtime directory must then be removed when access returns or after a reboot. SIGKILL or power loss
can interrupt the cleanup; keep the run folder and use a new run ID next time.
The product's own Secret volumes on VM-2 stay as evidence after a stop.

## What the test actually requires

The product uses Always, a network Quadlet, name checks and deferred archive writes. The test therefore does not create the product network manually.
It checks every container from all installed component YAML files: ten app containers
in eight pods after app1, app2 and help. The first app is selected by --first-app;
run both app1-first and app2-first as separate clean-snapshot runs. Help alone must
refuse missing core without writing component state. Each subsequent install has
an explicit health wait, with no unknown, missing or duplicate app containers allowed.

The two Todo instances get full HTTPS e2e and independent Alice/Bob markers.
The shared-login step signs in once per direction and proves that the other app
uses that identity session without another password form, keeps app cookies scoped,
and cannot read the first app's database rows. Help is upgraded independently,
then app1 with equal core, then app1 with newer core. All private config/credential
hashes must remain identical; only names and same/changed are logged.
Before/after observations require app2/help PID, StartedAt and RestartCount, their
version markers and their own trust records to be unchanged. App1 is then
uninstalled with data retained: its route returns 404 and app2/help e2e, markers,
health and the shared network must still work.

`09-crash` tests an unexpected
process crash. The step reads PID, start time and restart count from inspect JSON and
sends one `sudo -n kill -KILL <host PID>`. Within 60 seconds it requires Running,
a restart count increased by exactly one, a new PID, a new start time and no StoppedByUser.
Then all containers and `/app1/api/health` through the HTTPS proxy are checked
with the installation's CA before the markers are read.

`podman kill` is not used to simulate a crash: Podman marks it as an
[explicit user stop](https://github.com/containers/podman/blob/v5.8.2/docs/source/markdown/options/restart.md)
and prevents an automatic restart. Run-11 documents the earlier test;
its result and evidence are preserved.
Markers are created for Alice and Bob, checked after start/restart/crash/reboot and
kept in the database for inspection. The HTTP tests do not run JavaScript in a browser.

## Local checks of the test harness

```sh
python3 -m unittest discover -s acceptance -p 'test_*.py'
bash -n acceptance/remote.sh
ruff check acceptance/ dev/smoke-test.py
ruff format --check acceptance/ dev/smoke-test.py
pyright acceptance/ dev/smoke-test.py
```

The local tests stub/simulate failures and cover stop rules, masking of secrets,
cleanup, duplicate run IDs/steps and that incomplete runs never become CLEAN PASS.

Rules that keep them in step with the product (backlog 78):

- Fixtures come from the product: real compiled descriptors
  (`catalog.source_descriptors`), the generated renamed product, the real
  `bundle.py` and `./deploy.sh validate`, or a copy of the files Git tracks
  (`renamed_product.copy_tracked_files`). Do not hand-write a product format.
- A `remote.sh` action that only edits files or builds bundles runs locally on
  such a tree, with only Podman, git and network commands stubbed:
  `test_release_builders.py` (help/identity/platform upgrade builds),
  `test_renamed.py` (inventory drop, manual removal), `test_components.py`
  (app1 upgrade build) and `test_registry.py` (registry fixture).
- When the product removes a field, layout or placeholder, add it to
  `REMOVED` in `test_removed_concepts.py`; any remaining use in the lab code
  then fails locally.
- `test_local_podman.py` checks image assumptions (the postgres image trusts
  loopback) with a real container when `LOCAL_PODMAN=1` and Podman is
  installed; it is skipped otherwise and never replaces the lab.

## Audit key handoff check

`audit-digest` checks the running containers: Identity has a nonempty
`Audit__Key`, and app1's backend has `AUDIT_KEY_SHA256` equal to the SHA-256
of exactly those bytes, as 64 lowercase hexadecimal characters (any key
length). It reads what the applications got at their ordinary start
(`podman exec ... printenv`) and prints only `PASS:` or `FAIL:` with the
container and variable names, never a value. The normal run performs it in dev
(`03-audit-digest`); every fixed run that installs app1 and the renamed product
perform it on PROD (`07-audit-digest`). `test_audit_digest.py` covers it with
Podman stubbed.

## Host preparation boundary (backlog 46)

`03-host-path-safety` runs on DEV in the normal scenario. With
`sudo -n`, the guest executes `prepare_host_test.py` on stdin. It creates a
uniquely named temporary system account and home under `/var/lib` (the policy
maps `/var/tmp/.*` to `<<none>>`, which would make relabel checks vacuous), records the
real service helper's UID/GID slots, groups, capabilities and SELinux context,
requires deliberately wrong types on owned config/storage directories to be
restored to their default types while a file inside storage keeps its label,
and checks fresh/repeated preparation, planted directory/lock links, foreign
ownership, deterministic directory replacement and relabel redirection against
disposable root-owned targets. Both non-writable and writable root-owned file
targets retain their bytes, modes, ownership and labels. Cleanup deletes only
the created probe account and disposable fixture tree.

`07-host-path-safety` on PROD runs after installation and before persistent
baselines (also for renamed `shop`). It temporarily replaces managed CNI paths
under `/var/lib/<product>/config` with disposable links as the runtime account, requires the complete host script to
refuse them, restores each path, and runs a normal complete preparation. Container
IDs, volume identities and selected storage/volume labels must remain unchanged;
`07-healthy-host-repeat` then checks the real running consumers. The helper is
transferred separately from product bundles. Normal restart/reboot/data/upgrade
checks follow in the existing scenarios.

These are malicious tests for the runner's resettable lab, not a production
recovery command. The probe requires SELinux Enforcing and will not substitute
mocked labels or silently skip a missing prerequisite. Real lab results
(clean matrix `t11` at `3a54714`), commands and evidence boundaries are in
[latest results](RESULTS.md).

## Registry source acceptance

`03-build-images` builds local demo images using their manifest tags;
`03-pull-images` fetches any registry names without a build fallback.
`03-registry-test` starts the pinned `docker.io/library/registry:3.0.0` image
rootless on VM-1, bound only to a randomly allocated 127.0.0.1 port. It uses
a self-signed TLS test certificate and an authority-specific user certs.d entry.
No insecure-registry flag, system CA update, SELinux relabeling or fapolicyd
policy change is made. Private TLS files live in a 0700 runtime directory.
The server, its anonymous storage, the test CA entry and private files are
removed automatically, including after an unexpected test failure.

The test pulls public BusyBox, pushes it to that registry, removes its source
image and all fixture aliases from the local image cache, then bundles its
fully qualified registry name in a separate fixture checkout. It requires
successful manifest and blob GETs in the projected registry access log and
an exact operation list: one Skopeo copy, no use of Podman's storage and zero
builds. The release must hold the image under its name and with its source's image ID,
and PROD compares the ID again after loading. The log parser validates JSON
objects and complete Combined Log Format access records separately on each
stream. Registry 3.0.0 emits Combined records even when its application logger
uses JSON ([Distribution handler](https://github.com/distribution/distribution/blob/v3.0.0/registry/registry.go#L145),
[Gorilla format](https://github.com/gorilla/handlers/blob/v1.5.2/logging.go#L192)).
Only GET method, an allowlisted manifest/blob path without a query, and status
are projected. Referrers, user agents, headers and arbitrary messages are never
printed. Unknown or malformed lines fail, as does a failing log command or
missing HTTP 200 evidence for either artifact type.

It also runs both dev helpers:
the build helper must do nothing for registry-only manifests, and the pull
helper must fetch the registry image.

Two planned negative cases must fail without save or build fallback: a missing
registry tag with a cached alias, and a stopped registry with a cached valid
image. Each requires bundle exit 1 and the image/login hint. Their public
diagnostics are marked as expected failures, not ignored acceptance failures.
The examples use the BusyBox image downloaded by the positive case.

`05-registry-transfer` copies only the positive fixture bundle and checksum
through the controller. After the real product installation,
`07-registry-offline` verifies outer/inner checksums, loads the archive as
myproduct and proves the exact registry name exists. A temporary container
runs with `--pull=never --network=none` and removes itself; the product's exact
healthy inventory and audit are checked afterwards. VM-2 has no test registry
or its CA/credentials and remains offline. No test container is left behind.

## Prod operator and audit evidence

Prod runs as the lab user with sudo as in the product's [README](../README.md)
and [operator guide](../docs/PRODUCTION-INSTALL.md): protected publication under
`/var/lib/myproduct/releases`, the ordinary login account `myproduct-ops` created
for the disposable VM, prepare-host with `--user`, the bootstrap file written by
that account, its home then made read-only (0555), certificates and
per-component config (mode 0600) under `/var/lib/myproduct/state`, and install
as `myproduct-ops`. `as_product` exports the documented `XDG_CONFIG_HOME` and
`XDG_DATA_HOME` for Podman diagnostics. The user's HOME is set with sudo -H, and bash changes the working directory as
the service user before install and Podman. This is needed when the operator's
home is 0700; sudo -H alone keeps the inaccessible working directory. No rootful
product resources may be created. Step 07 checks ownership/mode, SELinux labels,
the user generator's network dependency and that the rootful container storage is empty.
Step 07 uses the same Python heredoc on stdin to sudo python3 as before.
The selinux module is required (policycoreutils-python-utils); its absence gives a clear FAIL.
Policy probes confirm the equivalence; actual types are compared with
selinux.matchpathcon using stat.S_IFMT(os.lstat(path).st_mode) for existing
paths. Only the two explicit policy probes use mode 0. An lstat error gives
FAIL without a fallback lookup; link targets are not followed. Overlay, overlay-layers and overlay-images are ro, while
overlay-containers is container_var_lib_t and volume content container_file_t.
Outside storage, an empty restorecon -n -v -R -e <storage> over `state/`, `config/` and `storage/` is required.
Step 07 (`check`, also after reboot) requires the user manager's
`XDG_CONFIG_HOME`/`XDG_DATA_HOME`, every installed unit's `SourcePath` under
`/var/lib/<product>/config/containers/systemd`, the Podman graphroot and every
container's `UpperDir` under `/var/lib/<product>/storage`.
`09-home-unchanged` and `10-home-unchanged` compare the login home's name/type/size/mode
inventory with the one recorded after bootstrap.
The storage dry run is logged separately and every line must be classified with [the rules and
the run-6 table](RESULTS.md). Unknown lines give FAIL.
No AVC/USER_AVC/FANOTIFY since the start is allowed. No labels are repaired in
the check steps, and no restorecon without -n, -F or chcon is used there.
The preparation excludes storage from recursive relabeling, also when repeated;
never run restorecon -R or -F on populated storage.
Prepare-host opens HTTPS in firewalld; the nft filter restricts access to the lab subnet.

The CA and passwords are read through sudo as myproduct directly into private files on
the controller, never into a log; then they go with scp to VM-1's private runtime directory.
The life cycle uses systemctl --user -M myproduct@, and Podman as myproduct with
the user's XDG_RUNTIME_DIR. Reboot must work without a login as myproduct.

Once PROD has been rolled back and SSH is available, FANOTIFY,
AVC and USER_AVC are collected at the end, both on success and on failure. The start time is stored as an epoch.
The VM's ausearch expects the date in the locale's %x format and the time as a separate argument:

```sh
start_date=$(LC_ALL=C date -d "@$run_started" +%x)
start_time=$(date -d "@$run_started" +%H:%M:%S)
sudo env LC_ALL=C ausearch --input-logs -m FANOTIFY,AVC,USER_AVC -ts "$start_date" "$start_time" -i </dev/null
```

On the OL9 lab this means MM/DD/YY. A four-digit year, or date and time in
one argument, is rejected; this was checked read-only before a new run.
The whole audit excerpt goes into EVIDENCE.md, including denials that did not stop a
product step. No matches is valid; an unavailable audit gives NOT CLEAN.
The original failure is kept even if the audit collection fails. Old runs and
separate diagnosis logs are never changed.

`fapolicyd_evidence.py` records fapolicyd's state on PROD before and after each
reboot and at every audit check, before the check itself. `REPORT.md`
shows it under "fapolicyd on PROD": a row per sample (boot, daemon, version,
profile, cache size, evictions, queue depth, last PID), and each audit event
with its journal lines, rule, unit, owner and the processes that now share its
cache slot. A counter's change is shown only within one daemon's lifetime. What
could not be read is "unavailable", never 0, and an owner the evidence does not
name is "unknown". Any FANOTIFY, AVC or USER_AVC event makes the run NOT CLEAN,
whoever it hit and also when the product recovered; only `--install-probe`, which
tries commands that may be denied, records them itself. Missing evidence is reported but
does not fail a run whose audit check passed.

Read it with this in mind: asking the daemon for its status takes a second or
more, gives it some work and uses PIDs. After a reboot it happens once SSH
answers, too late to cause a denial at boot, but it can affect what follows. The
rules are those in the files now, and the processes in the slot are those that
run now, not at the denial. Paths outside `/usr`, unknown messages and the path in
fapolicyd's eviction warning are withheld.

`09-launch-audit-crash` and `09-launch-audit-hang` collect launcher evidence and
check the audit immediately after their respective tests, before marker checks
and reboot. Any denial stops the run at that point. This preserves evidence
that would otherwise be lost on a VM with a volatile journal, as in run-18.
The final audit also collects these read-only diagnostics after an earlier failure.
No journald configuration, labels, security rules or service state are changed.

Launcher diagnostics read the service user's journal since run start and the
transient healthcheck services' selected state properties: Result, ExecMainPID,
ExecMainCode, ExecMainStatus and related state. ExecStart is printed only when
it is the expected `/usr/bin/podman healthcheck run <container-ID>` command;
other arguments are withheld. Journal output is projected to recognized systemd
execution failures and safe PID, time and unit identifiers. Arbitrary messages,
environments and raw inspect data are never logged. A command or parsing error
fails the diagnostic check, while the final audit is still collected.
An audit record with `exe=systemd`, `comm=(podman)` and no PATH does not by itself
identify the target executable or prove a crun failure.

Historical transient units may have been removed by Podman cleanup. A
`LoadState=not-found` response without ExecStart is recorded as unavailable
execution evidence; systemd's default success/zero fields are not logged as
proof of a successful launch. Loaded units still require every selected property.
Other missing fields or malformed output fail the diagnostic check.

## Persistent state and upgrade

The first installation writes config, generated-certificates and PKI into
`/var/lib/myproduct/state`, outside the releases. Step 07 keeps the CA certificate's
SHA256 fingerprint (DER) and the file hashes for config, certificates, passwords and CA
only in memory for comparison. The evidence shows file names and “same/changed”,
without hash values or file content.

After the life cycle and reboot, step 10 first builds a new help image/content
release in a temporary clone. Only its help bundle is built/transferred. Core and
app processes, versions, protected files, network and other bundles’ trust must
remain unchanged. Verified HTTPS content, e2e and markers gate retirement of the
old help release/trust.

In a full run, the [app1 upgrade](#portable-component-files-backlog-57)
changes app1's `component.yaml` and reference SQL in an isolated checkout.
Only the app1 release is built and transferred in that step. The harness
checks the sibling services, persistent data and application markers.
Platform and Identity upgrades follow as separate steps.

Checks A–E run again after reboot and upgrade. The hash comparison
covers each component config, generated-certificates and files, plus shared PKI/private, routes and clients. Both the e2e and
marker checks use the original passwords.

### Machine-readable command output

The harness captures stdout and stderr separately. Only stdout is used as JSON,
a runtime path, a boot ID or in the VM checks' string comparisons. Stderr
is logged under its own label, including the OpenSSH warning about the missing
post-quantum key exchange; the warning is named in the report. A non-zero exit
stops the step even if stdout contains valid data. Empty or invalid
machine-readable output also stops it. Empty resource lists and restorecon output
are expected results in the checks that explicitly require them.

The audit has one documented exception: `ausearch` returns 1, empty stdout and
`<no matches>` on stderr when no events exist. Other audit errors stop the step.
SSH polling after rollback/reboot and the explicit isolation probes accept
expected failing statuses. The pull probe inspects only its own stderr for a specific
network error; stdout and stderr are never merged into a machine-readable answer.

The full persistent-state comparison keeps hashes only in controller memory.
Focused lifecycle observations also use private mode-0600 baseline files on the
target, alongside the existing private process/trust snapshots. Logs, report and
evidence contain only file names and
“same/changed” from the comparison. The command reads the files for hashing and
never writes file content. The overview below describes where
command output is parsed; it is documentation, not automatic test evidence.

The pull probe keeps stdout and labels its own stderr with `pull-probe:`.
Exit 124 is accepted as a timeout. Exit 125 requires a specific network error on stderr
(lookup, dial tcp, i/o timeout, connection refused, network is unreachable
or no such host); permission and storage errors give FAIL. A successful pull and
other statuses stop the step. SSH warnings are not relabeled.

After reboot, `09-wait-boot-service` waits up to 240 seconds per installed component for automatic
start. `failed` stops at once; the step never starts or restarts
the service. The final audit uses check mode after a complete run, so that
denials during the last e2e steps also give NOT CLEAN. After an earlier
failure the events are still collected as evidence.

Non-empty stderr from restorecon gives FAIL also with exit 0. The rule for
`CUSTOM_WRITABLE_LAYER` accepts only UpperDir layers from inspect of existing
containers; an image layer with the same label is not accepted.

### Overview of command output parsing

- `acceptance.py`: `persistent_state` reads JSON; `credentials` validates the runtime path;
  `boot_id`, `wait_ssh` and `reboot` validate the boot ID.
- `09-crash` parses inspect JSON into five validated state fields and logs only
  those. The start time is handled as one JSON string, also when it contains spaces.
  `wait_backend` checks the curl exit and the HTTP status from the proxy.
- `remote.sh`: `profile`/`facts` compare getenforce and systemctl; `clean`,
  `check` and `stop` check Podman lists and find output.
- `clone`, `bundle` and `upgrade-bundle` check Git status or diffs.
  The source version comes from `component.yaml` unless the build supplies it.
- `healthy` reads Podman JSON; `check` checks the generator and the filtered journal,
  user ID and install time; `wait-boot-service` reads the systemd state.
- LABELS reads UpperDir from inspect and restorecon lines; `audit_events` reads
  the ausearch result with separate streams.
- Snapshot preparation compares getenforce/systemctl. Proxmox data is HTTP JSON;
  the marker check reads local JSON files and HTTP responses.
- Git revision/status, the demo's versions (`manual_run.demo_version`, the
  `version` line of `component.yaml` read with the standard library) and
  record.jsonl on the controller are local data.

Every recorded stderr line that starts with `WARNING`, `** WARNING` or
`Warning:` is named as a “stderr warning” in the report. The source can be the SSH client
or the remote command; it is not inferred from the text. Known secrets are masked.

Release trust comes from the RPM database. The sibling checks require every
`deployment/` file of each sibling's installed version, with the size and
digest of the delivered RPM (`rpm -qp --dump`), to be trusted through `rpmdb`;
other side-by-side versions may be trusted too. Database content and hash
values are not written to the log.

## Container health and hang test

`healthy()` reads the expected `<pod>-<container>` names from the installed YAML,
rejects missing, extra or duplicate app containers and requires `running`
and `State.Health.Status=healthy`. Infra/service containers and manifest-defined
init containers are excluded. The health check waits up to 150 seconds;
command/parse errors and unhealthy stop at once. With `initialDelaySeconds: 10`
and `periodSeconds: 10` a container is usually healthy about 10 seconds after a
start; `failureThreshold: 6` allows about 70 seconds of startup.

`09-hang` follows `09-crash` and the marker check: inspect records PID, start time,
restart count and health. Every host PID from `podman top ... hpid` gets SIGSTOP,
without pause/stop/kill through Podman. Within 300 seconds it requires an observed unhealthy,
exactly one restart with a new PID/start time, StoppedByUser=false and finally healthy.
Then all containers, the HTTPS backend and `09-markers-hang` are checked.
No SIGCONT or repair is used on failure. The same health requirement applies after
reboot and upgrade, and the final audit must still be free of denials.

The hang-test limit is 300 seconds: 6 × (10 s interval + 5 s timeout) + 10 s stop + 10 s initial delay
+ 10 s for the first healthy check is about 120 s; 300 s leaves a wide scheduling margin.
The temporary stop flag on the original non-running unhealthy process is allowed;
`StoppedByUser` must be false after restart.

The English baseline is supplemented with the previously verified run-16 stop-flag
transition handling; `StoppedByUser` must be false on the restarted process.

The demo generates one additional persistent API-secret file through
GENERATED_SECRETS. Step 07 checks its 0600 mode, its private parent directory,
and delivery through identity envFrom by checking length only. The persistent
file comparison after upgrade includes this file without logging hashes or values.

Generated API-secret delivery compares the source file's bytes with the container
environment in memory; another 32-character value fails. Neither values nor
hashes are logged. Crash and hang checks explicitly project `StoppedByUser`
through a Podman template, because native inspect JSON omits false values.
Missing or invalid projected fields fail rather than defaulting to false.
Smoke-test failure messages withhold response URLs and bodies, including OIDC
callback code/state and form/session tokens. The generated-secrets example also
checks private file modes and reuse after a second prepare/play.

## Component acceptance

The 0.2 source and bundles use core/app1/app2/help with independent units,
configs and databases. The component flow checks both installation orders,
shared sign-in, scoped data/markers, app1-only upgrade and app1 uninstall while
app2/help remain available. Each bundle has its own deploy.py trust file; shared
core is reused on an equal CORE_VERSION. Run-23 proves the previous monolithic
layout only. Component runtime results are recorded in new runs, never inferred
from it. See the root README for fresh installation and retained-data uninstall.

Upgrade-build regressions execute the named remote action with only scoped
app1/app2/help artifacts. The app1 checksum must pass before its image list is
read; a damaged archive stops the action. The monolithic filename is not used.


## Help-only upgrade regression

```sh
python3 acceptance/acceptance.py --run CONFIG-HELP-UNIQUE --help-only run
```

This uses the same two configured disposable snapshots and authorization as a
full run. It installs app1/core then help and verifies health. It builds a newer
help release with a new image tag and `help-release-<version>` content marker,
packages and transfers only that help bundle, then installs on the existing host.
HTTPS must answer successfully and serve exactly one marker, of exactly the
transferred version. Core/app1 PID, start time and restart count must
remain identical, as must versions, config, credentials, imports, installed YAML,
network ID and other bundles’ trust. App1 e2e and persistent task markers must
pass. Only then does it retire old help trust and delete the old help release.
An unchanged route permits no core restart. Focused product tests separately
require exactly one core restart for a changed route, without a core version
upgrade or app1 restart.

Both full installation orders remain covered and include this help upgrade before
the existing app1-only upgrade and sibling checks. Dev config uses
`config/dev.yaml`; production setup calls the real `init-config` command, edits
core before initializing dependents and retains configs during upgrades.
Harness tests stub guest calls and verify sequencing and failure gates; only a
completed target-machine run proves offline install, TLS, health and trust behavior.


The full flows also build a newer `CORE_VERSION` in an app1 bundle, require a
changed core PID/start time and updated core marker, retain app2/help observations
and private state, and rerun both apps’ e2e and task markers. Reinstalling the prior
trusted app1 release must refuse its older core before image commands or any
persistent mutation, followed by successful e2e. Old own trust is retired only
after those checks. Product tests additionally exercise both app orders with
newer/older core and exact expected service restarts.

Current config/lifecycle results and their exact verification limits are recorded
in [latest results](RESULTS.md).


## PostgreSQL runtime verification

Full runs execute `database-runtime` after images are built and before dev startup.
It creates and removes only UUID-scoped disposable resources on the dev VM. Kube
Secrets initialize PostgreSQL and supply a complete `ConnectionStrings__Default`
to the unmodified-interface .NET Identity verifier. Test-only proper quoting
preserves special-password coverage; product templates reject unsafe inputs. Python tests
its file-secret/keyword-parameter interface. Non-standard DB identities and port,
quotes, dollar signs, semicolons, spaces, equals, Unicode and legacy hexadecimal
credentials with trailing LF are checked by real connections; wrong credentials must fail authentication rather
than DNS/network setup. Missing connection string (exit 1) and wrong password (exit 2) diagnostics must
not reveal credentials. The lifecycle guard is also checked against an actually initialized
disposable volume. Existing fixture password bytes survive `generate`,
and negative client input is a separate temporary copy.

`database-auth` runs on the offline prod VM after initial installation, after
reboot and after upgrades. Identity must connect through its environment interface.
For both Todo directions, the correct local password must connect before the same
connection with a sibling's secret is required to fail password authentication. Npgsql checks SQLSTATE 28P01; Python
checks either that code or libpq’s exact PostgreSQL FATAL password-authentication
reply (handshake errors may have no SQLSTATE). Neither private diagnostic is
dumped. This tests
credential separation, **not network isolation** between applications. No persistent
password is modified by negative checks. Installed database/client logs are
checked privately for password or complete connection-string disclosure. The service
user's journal since run start (read by root, `_UID`, nonempty) and deploy output are also checked, and rendered YAML must be 0600
with no passwords in ConfigMaps. Inputs remain in private kube YAML or memory,
never argv, full inspect/environment dumps or report output. Existing CRUD/e2e/persistent
hash and volume checks remain in the full run. Failed scenarios stop before later
checks; the original audit and cleanup rules are unchanged.

See the root README for manual DB config additions before upgrading existing
0.2.0 installs. Passwords and database volumes must be restored together. Rotating
a file alone does not change a PostgreSQL role password; rotation is out of scope.

Actual database results and limitations: [latest results](RESULTS.md).


## Focused historical 0.2.0 upgrade

```sh
python3 acceptance/acceptance.py --run upgrade-020-20261015 --upgrade-020 run
```

This resets the same two configured disposable lab VMs. It builds genuine old
images/archives from pinned commit `86e8e27`, installs old app1/core and app2,
creates authenticated user markers, then upgrades core/app1 followed by app2 with
only the documented manual config additions. It reuses existing logs, readiness,
transfer, credential, audit and cleanup mechanisms. It does not rerun the full
reboot/crash/hang matrix. Use a new run ID every time.

See [test baseline and run details](RESULTS.md) for exact checks, revisions,
local results and remaining verification. The local harness now has 148 tests;
passing them is not evidence of a real historical upgrade. That scenario has not
yet been run on the lab VMs.
