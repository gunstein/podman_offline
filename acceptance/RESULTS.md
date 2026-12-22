# Latest acceptance results

This file holds only the latest real Podman/systemd results for the current
code. Each new run replaces its row. Older results, reports and fault analyses
are in the git history (`git log -- acceptance/`); they never count as evidence
for newer code.

## Product matrix

Run from a clean detached checkout. Each command resets the disposable VMs.
Require CLEAN PASS for every run and record the commit, step counts and the
OS/Podman versions from each run's `EVIDENCE.md`. The DEV source checks
(`03-host-path-safety`, `03-unit`, `03-database-runtime`, `03-dev-up`,
`03-dev-e2e`) do not depend on the scenario and run only in normal; the other
scenarios build only the images, the smoke-test venv and the registry fixture:

```sh
git rev-parse HEAD
test -z "$(git status --porcelain)" && echo clean
rev=$(git rev-parse --short HEAD)
python3 acceptance/acceptance.py --run "identity-$rev" --identity-only run
python3 acceptance/acceptance.py --run "whoami-$rev" --whoami run
python3 acceptance/acceptance.py --run "normal-$rev" run
python3 acceptance/acceptance.py --run "app2-$rev" --first-app app2 run
python3 acceptance/acceptance.py --run "help-$rev" --help-only run
python3 acceptance/acceptance.py --run "platform-help-$rev" --platform-help-only run
python3 acceptance/acceptance.py --run "renamed-$rev" --renamed-product run
python3 acceptance/acceptance.py --run "status-retry-$rev" --status-retry run
python3 acceptance/acceptance.py --run "rpm-manual-$rev" --rpm-manual run
python3 acceptance/acceptance.py --run "rpm-manual-p2-$rev" --rpm-manual --strict-fapolicyd run
```

| Scenario | Latest run | Steps | Result |
| --- | --- | --- | --- |
| `--identity-only` | `identity-3af785a` | 58 | CLEAN PASS |
| `--whoami` | `whoami-3af785a` | 61 | CLEAN PASS |
| normal | `normal-3af785a` | 135 | CLEAN PASS |
| `--first-app app2` | `app2-3af785a` | 118 | CLEAN PASS |
| `--help-only` | `help-3af785a` | 46 | CLEAN PASS |
| `--platform-help-only` | `platform-help-3af785a` | 25 | CLEAN PASS |
| `--renamed-product` | `renamed-3af785a` | 56 | CLEAN PASS |

All ten runs of the matrix batch (these seven, `--status-retry` and two
`--rpm-manual` runs, since replaced by the `02a35c8` runs below and kept in
the git history) are on `3af785a` (branch
`claude/awesome-darwin-9t8qpe`: `main` at `67f4f7f`, which has backlog 99,
and backlog 100 with its review fixes; not merged to `main`), reported
2026-12-18, clean detached checkout, run one after the other, each after the
harness's reset. Oracle Linux Server 9.8, Podman 5.8.2, systemd 252 and
PyYAML 5.4.1 in every run's report; no failed or skipped step. Every step
count equals the previous run of the same scenario (on `9a8d241`) except
normal, which has backlog 100's new step `03-dev-state` (134 before). One
earlier attempt on this branch, `normal-96b938f`, failed at
`03-database-runtime`: the lab probe `init_secret_test.py` played its dev
pod on Podman's default network, so its second `deploy.sh prepare` was
refused by the new dev state check as designed. `3af785a` plays it on the
probe's own product network, like `./dev/dev.sh up`; the renamed and
`--whoami` runs of that attempt did not start. For the `3af785a` runs each
`REPORT.md` (verdict, steps, OS and Podman versions), the fapolicyd lines
of `11-prod-audit`, the `PASS`/`ERROR` lines of normal's `03-dev-state`,
`03-database-runtime` and versionless steps, and the tools RPM name in both
`--rpm-manual` logs were collected, not the other step logs: where a
section below quotes a step's output, the quote is from those lines, is
what the step asserts (it fails otherwise) or is marked with the earlier
run whose log it comes from, and is not evidence for `3af785a`. Local
checks on `3af785a`: see [Backlog 100](#backlog-100-in-normal-3af785a).

The steps these runs share with the previous batch ran unchanged and passed
again; what each of them shows is described with the steps in
[README.md](README.md). Limit (product owner, 2026-11-08): the per-container
image check shows agreement between the installed YAML and the running
container, not that the YAML names the intended image; only help and
identity are compared with the scenario's own version.

Not covered by the lab (product and harness tests only):

- the interrupted owner-YAML rewrite retried in a new process
  (`test_api_registrations.py`);
- that `dev/seed-db.sh` delivers the right password (the demo's loopback
  accepts any password);
- build-host and target-host values in one bundle (no demo manifest uses
  `@@$NAME@@`), and `@@@@` in `ConfigMap` or other manifest text;
- an option C refusal triggered by a real upgrade, and a rotated secret line
  whose bytes differ;
- the Ctrl+C message of `deploy.sh` and `<product>-admin`. The lab now
  observes it for `<product>` (`10-identity-install-42`, below); the other
  interruptions close the terminal.

## Other scenarios

| Scenario | Latest run | Steps | Result |
| --- | --- | --- | --- |
| `--status-retry` | `status-retry-3af785a` | 119 | CLEAN PASS |
| `--rpm-manual` (fapolicyd P1) | `rpm-manual-02a35c8` | 80 | CLEAN PASS |
| `--rpm-manual --strict-fapolicyd` (P2) | `rpm-manual-p2-02a35c8` | 82 | CLEAN PASS |
| `--install-probe` (fapolicyd P1) | `install-probe-p1-ff657e3-20261221-2027` | 41 | CLEAN PASS |
| `--install-probe --strict-fapolicyd` (P2) | `install-probe-p2-ff657e3-20261221-2027` | 43 | CLEAN PASS |

`--status-retry` is on `3af785a`, same OS and Podman as above. The
`--host-setup` scenario was removed in backlog 69 WP6.

Both `--rpm-manual` runs (backlog 106.3) are on `02a35c8` (branch
`claude/exciting-keller-ufbo9d`: `main` at `ba15e78` with backlog 106.1,
106.2 and the 106.3 harness; not merged to `main`), reported 2026-12-22,
clean checkout, one after the other, each after the harness's reset;
Oracle Linux Server 9.8, Podman 5.8.2, systemd 252, PyYAML 5.4.1, SELinux
Enforcing, umask 0077 at login and under `sudo`, tools `0.3.13` on the
first medium and `0.3.14` on the upgrade medium. They ran the commands of
`docs/PRODUCTION-INSTALL.md` literally (P1 with fapolicyd as the lab VM
has it, P2 with `strict_fapolicyd: true`; P2 has two more steps,
`06-fapolicyd-p2` and `07-manual-runtime-no-credentials`). Each
`REPORT.md` and the failed step's log of the earlier attempt were
collected, not the other step logs; what the steps below show is what
each asserts (it fails otherwise). Every delivery was an ISO image written
on DEV and loop-mounted at `/mnt` with `ro,noexec,nosuid,nodev`
(`*-insert-*`, `check_medium`: the options, the content, root ownership,
RPMs `0644`, credentials private); the manual's `umount` ran before each
next medium and at the end (`10-medium-removed`). On both profiles:
`sudo myproduct-admin /mnt` before the tools stopped with `sudo:
myproduct-admin: command not found` (`06-manual-admin-no-tools`); the
tools line installed the older tools; a credentials-only medium reported no
installation, removal, preflight or host preparation (from the command's
output; the host state before and after was not compared) and ended with `PASS` and the `credentials are
in` line, also on its repeat; a different credentials file on another
directory was refused without `PASS`; on P1 the first admin command handed
the medium's credentials over, on P2 the runtime stopped on the missing
web credentials until the credentials-only medium delivered them; the
admin command on the upgrade medium installed and started tools `0.3.14`
and continued to `PASS` (`09-manual-admin-upgrade`); the interruption and
resume, retirement, environment, uninstall and reinstall of help, the
damaged-tools repair and the journal check passed, and the audit step
found no FANOTIFY/AVC events since run start. An earlier attempt on
`b641cf4` stopped on both profiles at `09-manual-admin-retire-repeat`: the
harness expected the admin command to report platform from the upgrade
medium, which holds only help and the tools; `02a35c8` corrects the
expectation and replays that output in a scenario test. Not covered: a
physical device (the lab loop-mounts an image instead of the manual's
device and mount lines), and the upgrade from tools that predate 106.1
(both tools versions hold the same code; review and manual check only).
The fixed matrix above is on `3af785a`, before backlog 106, and has not
been rerun on `02a35c8`. The review fixes after `02a35c8` (tools `0.3.15`:
one open of the delivery, link refusal, the package metadata deciding the
path; harness checks) and the follow-up (tools `0.3.16`: the message for an
unreadable RPM file; the harness compares the certificate as well as the key)
are not lab-verified by these runs.

The install probe (backlog 106.0) ran on `ff657e3` (branch
`claude/exciting-keller-ufbo9d`, not merged to `main`), 2026-12-21, one run
after the other, Oracle Linux Server 9.8, Podman 5.8.2, systemd 252. It
changes no product code and verifies no product change: it records how
the administrator's first commands behave from the delivery as an ISO
image loop-mounted `ro,noexec,nosuid,nodev` (`iso9660`, label
`iso9660_t`), SELinux Enforcing, umask 0077 in the session and under
`sudo`. Both runs recorded the same results, every case without
FANOTIFY, AVC or USER_AVC records; fapolicyd watches `iso9660` in both
profiles (`watch_fs`), and `%_pkgverify_level` is `digest`. Results and
their meaning for backlog 106 are in that item's "Lab probe (106.0)"
section. In short: `sudo <medium>/install.sh` is refused by `noexec`
(`Permission denied`, no audit record); `sudo sh <medium>/install.sh`
runs as root on P1 and P2; the manual's tools line installs, does nothing
for the same version, upgrades an older one and downgrades a newer one
(exit 0 each); `sudo myproduct-admin /mnt/probe --user ... --port ...`
then completes; with `localpkg_gpgcheck=1` the line without its
`--setopt` is refused ("is not signed", `Error: GPG check FAILED`) and the
line as documented installs. An earlier P1 attempt on `3c4d260` stopped
at the newer-installed case, which then required the newer version to
stay; the probe now records that case.

## fapolicyd subject cache in these runs (backlog 96)

`11-prod-audit` prints `fapolicyd-cli --check-status` lines on PROD at the
end of each run. These are the eight `3af785a` runs still listed above; the
`02a35c8` `--rpm-manual` runs were not collected for this table. Subject
cache size was 16381 in all ten runs of that batch and no run had
a FANOTIFY or AVC event (each `09-launch-audit-*` and `11-prod-audit`
passed):

| Run | Subject evictions | Early subject cache evictions | Max queue depth |
| --- | ---: | ---: | ---: |
| `normal-3af785a` | 1270 | 2 | 15 |
| `identity-3af785a` | 1109 | 1 | 15 |
| `status-retry-3af785a` | 1324 | 0 | 12 |
| `app2-3af785a` | 1308 | 2 | 14 |
| `renamed-3af785a` | 813 | 0 | 14 |
| `whoami-3af785a` | 664 | 0 | 12 |
| `help-3af785a` | 658 | 0 | 14 |
| `platform-help-3af785a` | 265 | 0 | 14 |

Five early evictions in three runs, none of which led to a denial. Two of
the runs (normal and `--first-app app2`) have the full step 09 (stop,
start, restart, crash, hang, reboot); `--identity-only` has not, so early
evictions are not limited to step 09. `--status-retry`, which had one on
`9a8d241`, had none this time. The PIDs reached
are not recorded; the `q_size` and slot lines are in the step logs but were
not collected for this file. What this means for item 96 is in its backlog
entry; it does not show that the denial in `normal-fcd1680` cannot recur.

## Backlog 100 in `normal-3af785a`

The dev state check runs in every dev `prepare` of the normal, renamed and
`--whoami` runs (`03-dev-up`, the versionless steps, `03-renamed-dev-up`,
`03-dev-whoami-e2e`); all of them passed with the check in place.
`03-dev-state` runs after `03-dev-seed` with the demo started, against the
real `build/install.yaml` and Podman 5.8.2. Its log lines in
`normal-3af785a`:

1. "PASS: up and prepare refused a lost build/install.yaml, down without it
   called no Podman; nothing changed": with the file moved away,
   `./dev/dev.sh up` and `./deploy.sh prepare` each exited 1 with one
   `ERROR:` line naming `app1-postgres (network myproduct)` among the live
   pods, and `down` with a recording `podman` first on `PATH` made no
   Podman call.
2. "PASS: up refused help-web, which the new catalog no longer prepares;
   nothing changed": with help removed from `bundles.yaml`, up exited 1
   naming `help-web (network myproduct)`.
3. "PASS: up refused to replace a foreign pod with a name it prepares;
   after restoring, up succeeds": a pod created with `podman pod create
   --infra=false --name help-state` (no infra, so no network) and an extra
   `help-state` Pod manifest; up exited 1 naming `help-state (network
   none)`, then the step restored the inputs, removed the foreign pod by
   its ID and `./dev/dev.sh up` succeeded.

Each refusal is checked for exit 1, empty stdout, exactly one `ERROR:`
line with the expected text, and an unchanged snapshot before and after:
pods with their status and networks, containers with their state and start
time, volumes, Secrets, and every path, mode and checksum under `build/`
(the step fails otherwise). Real `podman pod ps --format json`
output was parsed for running infra pods and for a pod without infra.

`03-database-runtime` (which failed on `96b938f`) passed: the init Secret
probe printed "PASS: generated Secret init/control kube play initial" and
"... replacement" with its dev pod on its own product network, then the
relocated Quadlet steps and "PASS: generated Secret init probe complete;
owned resources removed"; the environment update probe ran `dev/dev.sh up`
twice ("PASS: environment update probe second dev up").

Not covered by the lab (product and harness tests only): a pod on several
networks and a stopped pod in the real listing (their JSON shape is taken
from the Podman 5.8.2 source), an unreadable or linked previous file, a
missing or failing `podman pod ps`, and two checkouts.

Local checks on `3af785a`: `python3 tests/run.py all` 866 OK (39 skipped);
`python3 tests/run.py platform --isolate` 791 OK; `acceptance` unit tests
375 OK (1 skipped); pyright clean; ruff with no new findings compared with
`main`; `bash -n` and `git diff --check` clean. vermin and ShellCheck were
not run.

## Backlog 89, 90 and 99 in `normal-3af785a`

The plain dev steps (`03-dev-up`, `03-dev-e2e`, `03-dev-seed`) use the
demo's component versions (`version` in `components/<id>/component.yaml`
since backlog 99). After `03-dev-down`, the versionless steps start dev
again on the DEV VM from a copy without Git, application sources or
component versions; the real checkout is not changed. The quoted lines are
from their logs in `normal-3af785a`:

1. `03-versionless-generate`: "PASS: copy without .git, apps/ and component
   versions; help 0.4.13 (literal tag), identity 0.4.15 (component.yaml)".
   The copy names help's image with a literal tag and identity's through
   its `component.yaml` declaration; no manifest or `component.yaml` keeps
   `@@COMPONENT_VERSION@@`.
2. `03-versionless-dev-up`: `./deploy.sh validate`, `./deploy.sh prepare`
   and `./dev/dev.sh up` completed with a recording `git` stub first on
   `PATH` and no Git call: "PASS: dev started from the copy without Git,
   apps/ or component versions; pods app1-postgres app1-todo app2-postgres
   app2-todo app3-whoami help-web identity-postgres identity-server
   platform-proxy".
3. `03-versionless-dev-e2e` and `03-versionless-dev-whoami-e2e`: the app1,
   app2 and app3 smoke tests passed (HTTPS, routes, help links, Duende
   sign-in, CRUD, user isolation, CSRF, logout; for app3 claims, API
   secret introspection, session after a restart and an OIDC error
   refused).
4. `03-versionless-dev-seed`: `./dev/seed-db.sh app1` passed (insert once,
   safe repeat, a failing file rolled back).
5. `03-versionless-refusal`: with `@@COMPONENT_VERSION@@` back in help's
   manifest and no version, `validate` and `prepare` each printed "ERROR:
   .../components/help/manifests/70-help.yaml: container 'web' of component
   help uses @@COMPONENT_VERSION@@, but components/help/component.yaml
   declares no version; declare one such as version: '1.2.3' or
   '1.2.3-rc.1', or use an explicit image tag", then "PASS: validate and
   prepare refused @@COMPONENT_VERSION@@ without a version, naming
   manifest, container, component, file and fix".
6. `03-versionless-version-variable` (backlog 97.1, since 99 the `version`
   value in `component.yaml`): unset, validate and prepare said
   "components/help/component.yaml: version: environment variable
   LAB_HELP_VERSION is not set; export it in the shell that runs this
   command (export LAB_HELP_VERSION=...), then run the command again"; set
   to an invalid value, "does not hold one valid version"; then "PASS:
   help's version @@$LAB_HELP_VERSION@@ refused while unset or invalid
   (value not shown); set to 97.1.0, dev runs localhost/demo-help:97.1.0".
   The step requires one `ERROR:` line per refusal without the value, an
   unchanged `build/install.yaml`, `help-web-web` running on
   `localhost/demo-help:97.1.0`, and the restored copy with the extra tag
   removed by name.
7. `03-versionless-image-override` (backlog 97.2): prepare refused
   "container 'app': environment variable IDENTITY_IMAGE_OVERRIDE must be
   an image <path>:<tag> without a registry or digest, such as
   team/app:1.2.3; the manifest gives the registry", then "PASS:
   IDENTITY_IMAGE_OVERRIDE with a registry refused unshown;
   demo-identity:97.2.0 runs localhost/demo-identity:97.2.0, help
   unchanged". The step requires an unchanged `build/install.yaml` after
   the refusal, `identity-server-app` on `localhost/demo-identity:97.2.0`
   with `help-web-web` on its earlier image, and the extra tag removed by
   name.
8. `03-versionless-dev-down`: dev stopped; no pods left.

The demo's identity and app3 declare their images in `component.yaml`, so
every build, transfer and install of identity and app3 in the ten runs
(`04-bundle`, `04-renamed-bundle`, `10-identity-build-41`, `-42`,
`10-mounts-build` and the installs that follow) resolved those images
through the declarations, and the renamed product copies `component.yaml`
(`03-renamed-generate`). The pull step needs no Git; `./dev/build-images.sh`
(which needs `apps/`) is not run in the copy: it reuses the images of
`03-build-images`.

Not covered by the lab (product and harness tests only): an invalid or
linked `component.yaml`, the bundle side without a component version (the
lab builds with declared versions), a version variable or an image
override used by a production build and its log line, a declaration used
by a component that does not own it, the catalog-wide check of a name
declared twice, the other override refusals (no tag, a digest, an invalid
path) and a misplaced declaration. Backlog 99's DEV release comparison
against `feeaedd` was not run.

## Backlog 95 in all ten runs on `3af785a`

95.1 removes the application image version (the version containers and
`build/versions/`, which reverts backlog 92 part 1) and takes the bundle's
Git hash with `--short=8`; 95.2 lets a build of some components read only
their own and their direct dependencies' versions and their own images;
95.3 makes `./build-bundle.sh` build the release RPMs and the tools RPM
(no archive, `current-bundles.txt`, `checksums.sha256` or
`./build-rpms.sh`). Item 95 adds no scenario (decision 5); every scenario
builds and delivers RPMs, so the matrix is its lab verification:

- Every build in the ten runs is `./build-bundle.sh` or its
  `bundle.build`, on DEV, which `03-source` gives `rpm-build` and `cpio`
  before the first build: the bundle steps (`04-bundle`,
  `04-renamed-bundle`), the component-only builds of the help, app1,
  platform and Identity upgrades (`10-*-build*`) and the renamed inventory
  release without registrations. The reports name the release RPMs moved to
  PROD (`rpms_sha256`; `rpms` in `--rpm-manual`), as
  `<product>-<component>-<version>-<build>-<rpm version>-<build>.noarch.rpm`
  (`myproduct-identity-0.4.16-rc.2-42-0.4.16~rc.2-42.noarch.rpm`), each taken
  from the build's `dist/rpm/` with the same tree's tools RPM.
- `04-bundle-list` and `04-renamed-bundle-list` read `dist/delivery/`: it
  must hold exactly one tools RPM and only release RPMs of catalog
  components, which the harness lists in the product's dependency order.
  The renamed run transferred and installed gateway, login-service, orders,
  inventory and manual in that order (`05-transfer-*`, `06-install-*`).
- The component-only builds are 95.2's partial builds: Identity builds 41
  and 42 (`10-identity-build-41`, `-42`), help, app1, platform and app3
  (`10-mounts-build`), and the renamed inventory release without
  registrations; the renamed product without manual
  (`04-renamed-remove-manual`) is a full build 2 of the remaining catalog.
  The help, platform, Identity and app3 build steps check that the RPM's
  `<component>_version.txt` names `<version>.<8-character hash of the
  build's own commit>` and then a build time.
- Reuse and refusal through `dist/rpm/`: `04-rpms` (`--rpm-manual`, both
  runs) requires `[OK] dist/rpm/<release>.noarch.rpm (built before, same
  content)` for platform and help build 1 and a delivery of exactly those
  two RPMs and the tools RPM; `10-identity-other-content` requires the build
  to refuse other content under build 42 ("already exists with other
  content; one build has one content").
- `07-registry-offline` loads the registry fixture's `images/images.tar`,
  taken from the RPM's payload, on PROD and pushes it to the offline
  registry.
- The dev steps of normal and `--whoami` (`03-dev-up`, the versionless
  steps, `03-dev-whoami-e2e`) ran without version containers.

Not covered by the lab (product and harness tests only): the refusals of
`./build-bundle.sh` before any pull (no `rpmbuild`, a release tree with a
link or special file, a descriptor that differs from the build's), the
publication of the content record against a concurrent run, an interrupted
build completed by a retry, a `dist/delivery/` that cannot be removed, and
an uninstall retry reported from its uninstall record.

## Backlog 93 in all ten runs on `3af785a`

93.1 moves configuration validation to one owner per path; 93.2 removes
`check_manifests`, checks the selected Secret keys once before the first
change (with a recheck in `render.materialize`, because the files can change
during the operation) and serializes the manifests once, in dev after the
configuration and before the import archives and `build/install.yaml`, in
install before `podman load`. 93.3 passes the one installed component's
effective config and documents directly through install, reads the release
descriptor and selects the installation root once per command, checks the
Quadlet templates once before the user-manager query and renders the unit's
template again before secret generation. None of the three adds a lab step;
93.3 changes the production install every scenario uses, so it ran the full
matrix. The lab evidence is
that every path that reads, validates, renders and serializes component
manifests ran unchanged and passed on real Podman: dev `validate`,
`prepare` and `up` for the demo (`03-dev-up`, `03-dev-whoami-e2e`), the
versionless copy (`03-versionless-dev-up`, `03-versionless-refusal`) and
the renamed product (`03-renamed-dev-up`); `init-config`, `validate` and
`install` of every component on PROD in all three runs (`06-install-*`),
the upgrades of help, app1, platform and Identity builds 41 and 42, the
redeploy of orders (`09-redeploy-orders`), the renamed inventory release
without a route or a client (`10-install-inventory-without-registrations`),
and in `--whoami` the API registration, the ENVIRONMENT rotation and
pending steps, the variables and the MOUNTS release (`06-whoami-*`,
`10-environment-*`, `10-variables*`, `10-mounts*`). For 93.3 also every
production install, upgrade, retry and uninstall of the other seven runs:
the Identity builds and the interrupted build 42 (`--identity-only`), the
interrupted and resumed install and `init-config`/`install`/`uninstall`
through the runtime command under fapolicyd P1 and P2 (`--rpm-manual`), the
status retry (`--status-retry`) and the install orders of `--first-app
app2`, `--help-only` and `--platform-help-only`.

Not covered by the lab (product tests only): the `config/dev.yaml` refusal
of a `SECRET_FILES` or `VOLUME_FILES` value that is not a map, the
sanitized message for a YAML constructor error, a component file that
disappears between validation and dev `prepare`'s writes, a selected Secret
key removed after the first check (`SelectedKeyRecheckTests`), and a
manifest that cannot be serialized (`test_validation_order.py`), and (93.3)
a Quadlet template changed after the first check
(`test_unit_template_changed_after_the_first_check_stops_before_generation`)
or invalid at `init-config`, and the user-manager query for the selected
root (`test_lifecycle_commands_query_the_user_manager_of_the_selected_root`).

## Backlog 88 in these runs (`--identity-only`)

Identity `0.4.16-rc.2`, built on DEV. All steps below passed on `3af785a`;
the commits, messages and outputs quoted come from the step logs of
`identity-b296b84` (git history; commits of its two builds `34934a3` and
`fa7079d`):

1. Build 41 and then build 42 of the same version, each from its own commit
   (`10-identity-build-41`, `-42`), each an Identity-only RPM build with no
   config edit; on `3af785a` the step requires each RPM's
   `identity_version.txt` to name its own commit's hash (backlog 95, above).
2. Interruption (`10-identity-install-42`): plain `myproduct` ran as the
   runtime account; SIGINT reached its process group only after build 42's
   descriptor was published; the output was "ERROR: Interrupted; run the same
   command again to continue", the exit code was 130 (the step fails
   otherwise) and the step printed "PASS: myproduct interrupted after build
   42's descriptor was published". It hit the right moment on the first
   attempt; no timeout or "not published" failure.
3. "PASS: build 41 completed, build 42 recorded and pending": the step
   prints it only when status shows build 41 complete with build 42
   recorded and a pending `install` of `identity` (the status row itself
   was not read separately).
4. `myproduct-admin` printed `[OK] myproduct-identity-0.4.16-rc.2-41 kept: an
   installation of identity is unfinished`; both releases stayed.
5. A fresh `myproduct` finished build 42 ("identity 0.4.16-rc.2 build 42
   installed", `Pending: none`); status and the marker showed build 42.
6. Other content under build 42 (`10-identity-other-content`): on `3af785a`
   the step requires the build to refuse it ("already exists with other
   content; one build has one content"); there is no separate RPM wrapper
   since backlog 95.3.
7. Delivery of build 41 (`10-identity-old-build`): `[OK] ... build 41 is
   installed` while its release was there; that `myproduct-admin` run removed
   build 41 and only it; delivered again it was refused ("older than the
   installed identity 0.4.16-rc.2 build 42").
8. The usual checks passed (credentials, config, database volumes, users,
   health, login, sibling checks, `--database-check`).

Build host: `dist/` is on XFS (`/home`, `ol-home`), which supports the hard
links `bundle.py` and `rpms.py` use to publish. Not covered by the lab: a
concurrent build of the same number, and the interruption at any other
moment than after the descriptor. Not tested anywhere: a `dist/` without
hard links; README names hard links as a prerequisite, and the product has
no dedicated message for it.

The protected-release and production-layout matrices and the RPM prototype
have no run on the current code; their last runs are in the git history. The
AI operator walkthrough is [OPERATOR-REVIEW.md](OPERATOR-REVIEW.md); the
unassisted human trial (backlog 68) is outstanding.
