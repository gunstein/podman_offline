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
| `--identity-only` | `identity-083cb1b` | 60 | CLEAN PASS |
| `--whoami` | `whoami-1923fb8-01011045` | 64 | CLEAN PASS |
| normal | `normal-9018699` | 141 | CLEAN PASS |
| `--first-app app2` | `app2-083cb1b` | 123 | CLEAN PASS |
| `--help-only` | `help-083cb1b` | 47 | CLEAN PASS |
| `--platform-help-only` | `platform-help-083cb1b` | 25 | CLEAN PASS |
| `--renamed-product` | `renamed-9018699` | 57 | CLEAN PASS |

### Five runs on `9018699`

2027-01-02, from `9018699a263e583a103e32724ed6db54dd3e5d3a` (tools `0.3.57`): `normal` (141
steps), `--recovery` (252), `--rpm-manual` (167), `--renamed-product` (57) and
`--upgrade-from c3038712` (92), all CLEAN PASS. They are the first runs of the product with
each release's images in an OCI layout, packed by Skopeo or `podman push` and loaded with
`podman pull`.

- `--upgrade-from` starts at the last commit with one Docker archive per release. Data,
  sign-in and configuration were kept through the tools alone, app1 alone, the whole
  product and a reboot, and the containers ran the images of the new packages.
- `--recovery` stopped the loading of images on a full disk and finished after the remedy.
- `normal` compares the image ID of the registry scenario on PROD with the source's.
- Collected: the verdicts and step counts, and the disk use of `--upgrade-from`
  ([below](#disk-use-beside-the-estimate-backlog-1162)); not the other reports, versions or logs.
- Changed since, and not run on the lab hosts: how the build reports an unreadable layout,
  one row in the manual's table of messages, and that the registry scenario accepts an image
  ID with `sha256:` before it. The registry scenario, with that code, passed in an Oracle
  Linux 9 container.
- Not run with an OCI layout: the rows of the other commits in this file, `--whoami` and
  `--whole-catalog` among them. So no run has measured the disk use of a first installation
  from one.

### One run on `1923fb8`

`--whoami`, 2027-01-01, from `1923fb8e1595b68988acbf8a896396e9871d8288` (tools `0.3.56`). It
covers an environment file with overrides, exported variables, `MOUNTS` and Identity's API
lines. Collected: the verdict and step count.

### Earlier runs

The ten runs on `083cb1b` (`083cb1b1ebb9e51102d115380c6db08b57bbc207`, backlog
110.7, tools `0.3.35`, 2026-12-27) came from clean detached checkouts, in two
batches that each ran one scenario after the other: identity, whoami, normal and
app2, then the other six and app2 again.

- The first app2 run was **NOT CLEAN**: it stopped in `09-launch-audit-crash`
  after 46 passed steps. fapolicyd refused one Podman healthcheck, PID 16986 in
  the cache slot of `systemd-journal` (PID 605), as in
  [backlog 96](../BACKLOG.md#96-fapolicyd-ld_so-denials-from-subject-cache-slot-collisions-above-pid-subj_cache_size).
  The table shows the second run. That it passed does not show that the fault is
  gone; the audit check has no exception for it.
- Collected: the revision, verdicts and step counts, and of the first app2 run
  the denial and the fapolicyd samples (`1.4.5-1.1.el9_8`, P1). Not collected:
  the time in the run IDs, the OS and Podman versions and other step logs.
- Not covered: an operator who follows the manual unassisted. For upgrades from
  earlier code and a full disk see [below](#upgrade-from-real-earlier-deliveries).

The rest of this section describes earlier runs, on older code. The same
scenarios passed again above, but what is quoted below is not evidence for them.

The runs on `8285da8` (2026-12-24, tools `0.3.25`, clean detached checkout, one
after the other) were `normal`, `renamed`, both `--rpm-manual` runs and an
install probe. `8285da8`
differs from `0582238` only in the acceptance harness and documentation, so both
verify the same product code. Their fapolicyd samples are
[below](#fapolicyd-in-the-runs-on-8285da8-backlog-96-111-and-112). Collected: the
verdicts, step counts and those samples.

The four runs on `0582238` (now merged to `main`, tools
`0.3.25`, backlog 45b part 1, 2026-12-24) came from a clean detached checkout,
one after the other. The other scenarios were not run on that code.

- The consumer had the SHA-256 of Identity's audit key and not the key itself:
  in dev and on PROD (`03-`, `07-audit-digest`), after the reboot
  (`09-audit-digest`) and after the Identity upgrade (`10-identity-audit`). With
  the renamed product `07-audit-digest` passed too.
- Identity signed with the PFX made at install, so every login check in these
  runs used it. The leak checks cover the PFX password and the audit key.
- `renamed-0582238-20261224-0734` was NOT CLEAN, only in `11-prod-audit`; its
  other 56 steps passed. That `renamed` passed on `8285da8` does not explain it. The only
  FANOTIFY/AVC event of the run was fapolicyd refusing one Podman healthcheck
  (PID 16988, `203/EXEC`), as in
  [backlog 96](../BACKLOG.md#96-fapolicyd-ld_so-denials-from-subject-cache-slot-collisions-above-pid-subj_cache_size).

Collected: the verdicts, step counts, audit digest lines and `renamed`'s
`11-prod-audit`; not the OS, Podman and fapolicyd versions or other step logs.

The runs on `255796f` and `fadec15`: the same branch, tools `0.3.24`
(backlog 107 and 111), 2026-12-23 and 2026-12-24, clean detached checkouts, one
run after the other, each after the harness's reset. `255796f` differs from
`fadec15` only in the acceptance harness, so all runs verify the same product
code. On `fadec15` normal, `--first-app app2` and `--status-retry` stopped in
`10-older-app1`, because that new step did not deliver app1's client certificate
again after `--delete-data`; the corrected step passed on `255796f`. The step
counts are those of the previous batch (`752917a`) plus the new steps: two in
these three, three in `--whoami`.

Collected: the verdict, revision and step count of every run, and of the three on
`255796f` the result lines of `10-older-app1`, `10-older-e2e` and
`11-prod-audit`; not the OS and Podman versions or the other step logs.

For backlog 107 part 3, in all three runs on `255796f`: app1 `0.4.13` was refused
while the data of the uninstalled `0.4.14` was there, naming that data. After
`--uninstall app1 --delete-data` and `--remove app1` it was accepted, stopped on
the deleted client certificate, and completed once that was delivered again. A
table made in the newer release's database was gone (`10-older-app1`), and both
apps passed the smoke test (`10-older-e2e`). In `--whoami`,
`10-environment-remove` and `10-environment-return` passed: app3 and its
registration were removed, and one command brought both back. What each step
asserts is in [README.md](README.md).

The sections below on backlog 88, 89, 90, 93, 95, 99 and 100 describe the
`3af785a` batch, whose logs they quote. The same scenarios passed again in the
runs above; their logs were not collected, so a quoted line is not evidence for
these runs.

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

## Upgrade from real earlier deliveries

| Scenario | Latest run | Steps | Result |
| --- | --- | --- | --- |
| `--upgrade-from c3038712` (tools 0.3.56) | `upgrade-9018699` | 92 | CLEAN PASS |
| `--upgrade-from 1393db2` (tools 0.3.25) | `upgrade-1393db2-31efa77` | 88 | CLEAN PASS |
| `--upgrade-from 7609ec8` (tools 0.3.32) | `upgrade-7609ec8-d794f6c-01010747` | 92 | CLEAN PASS |

The first row is described in [the five runs](#five-runs-on-9018699). The run from
`1393db2` (2026-12-27, backlog 108.2) upgraded to `31efa77`
(`31efa772dca1a93925ddd64ffdd7300793f67da0`, tools `0.3.35`), a second,
from `7609ec8` (`upgrade-7609ec8-33847b3-12291602`, 92 steps), to `33847b3`,
in [the batch described below](#five-runs-on-33847b3). What each step proves, and what
the scenario does not cover, is in
[its description](README.md#upgrade-from-a-real-earlier-delivery). In short: the
earlier tools and releases, built from their own commit and installed by their own
manual, were upgraded as tools alone, app1 alone and the whole product, and started
again after a reboot, with data, credentials and configuration kept.

- Platform, identity, app1 and help have the same versions in all these commits, so
  the releases were upgraded from build 1 to build 2 of one version.

### A reviewer does the upgrade (backlog 108.6)

`walkthrough2-6103854-12311134` (2026-12-31, `--upgrade-from 1393db2 --walkthrough
--two-certificates`, commit `6103854`, tools `0.3.25` to `0.3.52`, P1): **CLEAN PASS**,
47 steps, 0 audit events. An AI agent in a new session did it on the real host
with only the manual. It reported strong Linux experience. This is not a human trial.

- **Done:** platform, identity and app1 upgraded, help added, and the certificates for HTTPS
  and for signing logins replaced. All eleven `09-*` checks passed: other credentials,
  settings, to-do items and sign-in kept, both new certificates in use, both old private
  keys in none of the visible files in `state/`.
- **Effort:** about 7 minutes, 19 command lines on the server, one change of account and no
  file edited. The 66 minutes of `08-walkthrough` include the wait for the agent's start.
- **Stops:** step 7 refused each delivered certificate, as it should: the first
  `myproduct` for `platform`, and the one after the first replacement for `identity`. Both
  times the message and "Replace a certificate" led on. The agent asked nothing but the
  three sign-in checks.
- **Finding:** none. The corrected "Replace a certificate" was enough: the agent did not
  repeat the administrator's part, deleted each old key only after a sign-in, and ran
  `myproduct` again until it passed without a warning.
- **Evidence:** the agent's terminal was logged. The log has the refusals, the commands and
  the final status that the agent reported. It mixes the lines of two windows, so some
  commands on the server are shown only by what they answered. The log is not in the
  repository.

Not covered: a certificate that waits behind a `PASS` because its component keeps its build
(a product test covers it), going back to the old files, and an environment file. The
sign-ins were made by the lab's script, not in a browser.

## The whole catalog in one delivery

| Scenario | Latest run | Steps | Result |
| --- | --- | --- | --- |
| `--whole-catalog` | `catalog-33847b3-12291602` | 70 | CLEAN PASS |

From [the batch on `33847b3`](#five-runs-on-33847b3); no FANOTIFY or AVC event.

- Expected, from `bundles.yaml` before the build, and running after the reboot, all as
  build 1: platform `0.4.14`, identity `0.4.16`, app1, app2 and help `0.4.13`, app3
  `0.1.4`.
- Transferred: those six release RPMs and `myproduct-tools.rpm`. PROD computed the same
  seven SHA-256 values from the medium as DEV did after the build.
- One `sudo myproduct-admin /mnt` (35 s) and one `myproduct --environment prod1` (212 s)
  installed everything. The same two commands again changed and restarted nothing.
- The repeat delivered the same credentials once more, and no copy was left in
  `incoming/` (`08-copies-removed`).
- After the reboot (new boot ID) every component was active before any other command.
  The to-do items and the app3 session from before were still there.
- `whoami-d0549f7` (`d0549f79dbf94a8ae5ba5266b2e479b336fb44db`, tools `0.3.41`, the same
  day) is CLEAN PASS with app3's CA chain in
  `app3/credentials/trust-chain/`: sign-in, the refusal without the environment's CA,
  and the internal variant.
- Collected: both reports. Not collected: the step logs.
- Not covered: fapolicyd P2, an upgrade of the whole catalog, an interrupted first installation and an
  operator who follows the manual unassisted.

## Recovery from each refusal

| Scenario | Latest run | Steps | Result |
| --- | --- | --- | --- |
| `--recovery` | `recovery-9018699` | 252 | CLEAN PASS |

An earlier run, `recovery-36374ef-12301855` (252 steps, CLEAN PASS), is described here:
2026-12-30, from a clean checkout of `36374ef6bd750711b8f2b6f2ca6645207283fe7d` (`main`,
tools `0.3.52`). Oracle Linux 9.8, Podman 5.8.2,
systemd 252, SELinux enforcing, fapolicyd `1.4.5-1.1.el9_8` (P1); no FANOTIFY or AVC
event, two reboots included. Collected: the report. The step logs are on the controller.

Installed files are written beside the old one and renamed. No file with such a private
name was left anywhere in the product's state when an interrupted or refused command had
been repeated. The run does not cut the power during a write and leaves no such file on
purpose, so the removal of what that leaves, secrets included, has product tests only.

What each step proves, and what the scenario does not cover, is in
[its description](README.md#recovery-from-each-refusal). In short: each refused
command gave its reason and changed nothing else, the manual's remedy was carried
out, and exactly the same command then passed. The full disk stopped, in this order:
copying a delivered credential; `podman load` of identity's images; writing app1's
settings; dnf; and, during the upgrade, `podman load` of app1's images.

- With room for the packages but not for their images, step 3 warned twice and passed;
  repeated, it did not warn
  (`06-manual-admin`, `06-manual-admin-repeat`).
- The runtime command warned before each stop on a full disk (`08`, `09`, `12`).

### A release that never starts (backlog 118)

app1 build 2 was upgraded to build 3, whose init container always exits with 3.

- `myproduct` stopped after 10 s on `systemctl --user restart myproduct-app1.service`
  (`17-manual-runtime-never-starts`). With the correction and platform `0.4.15`
  delivered, it stopped in the same way on build 3 (`17-manual-runtime-still-blocked`):
  it finishes with the release that began, as backlog 108.5 corrected.
- `--uninstall app1` stopped on the planted pod and named no other. app1's own pods were
  gone, its unit files and pending work were kept. Without that pod the same command
  completed. Settings, credentials and named volumes were unchanged, and the uninstall
  record named build 3.
- Platform `0.4.15` and then app1 build 4 were installed. The to-do items and
  configuration from before were there.
- What systemd and Podman had of the failed start, in 40 looks in under a minute
  (`17-failed-start`): the unit was always loaded and went between `activating` (27) and
  `deactivating` after an exit code (13), never `active` or `failed`. systemd had started
  it again 15 times, and **does not give up by itself**. `podman pod ps` showed both of
  app1's pods.

Not covered: giving up an app container that crashes after its start, and pods of app1's
own that outlive its unit. None were left here.

### A reboot in an unfinished installation (backlog 108.5)

In `18` app1 was upgraded to build 5, whose app container exits with 4 after 3 s.

- `myproduct` stopped after its 150 s: the unit was active, and the only container it named
  was `app1-todo-backend` (`18-manual-runtime-crashes`). Podman had restarted that container
  46 times; every exit code was 4.
- After the reboot the product's file system was mounted, the platform, identity and help
  started by themselves, and no file was changed. app1's unit was loaded and `activating`,
  and its container was crashing again.
- With build 6 delivered, the ordinary `myproduct` finished with it (22 s). The to-do
  items, configuration and credentials from before were there.

In `19` app1 and its data had been deleted, and its first installation lost its terminal
when it was recorded as unfinished, before its unit files were written.

- After the reboot the others started by themselves, nothing was changed, and systemd did
  not know app1's unit (`LoadState=not-found`).
- `--uninstall app1` gave the installation up in 2 s, and the same `myproduct app1` as
  before then installed it, with the credentials the first attempt had made. Sign-in and
  the to-do list worked.

Not covered: repeating the interrupted installation directly after the reboot, P2, an
environment file and a changed identity.

### Certificates replaced while in use (backlog 108.6)

In `20` one delivery held new certificates from the same CA for HTTPS, app1 and the signing
of logins. They were replaced in that order.

- Each command first refused and named exactly the two files of its component. The manual's
  lines moved those away, and the same command then took the new ones: 17 s for the
  platform, 36 s for app1 and 19 s for identity.
- After each one the HTTPS certificate served and the only signing key Identity published
  were the ones in `state/`, and no other credential had changed.
- Sign-in to app1 and its to-do list worked after each one, before `old` was deleted.
- app1's backend had signed users in with the earlier signing key and accepted the new one
  without its container being restarted.

Not covered: going back to the old files, a certificate that has expired, another CA, an
environment file and P2.

## Image layouts (backlog 109.1)

`image-layout-743cded`, 2027-01-01, from `743cded35d577c0e3044f1c566c64fc9b9f1fd4c`:
[`--image-layout`](README.md), 26 steps, CLEAN PASS. An experiment: it builds its own RPMs, so it
says nothing about `deploy.sh` or the product's, which [the five runs](#five-runs-on-9018699) cover.

- DEV: a restricted builder packed the demo's components and five synthetic .NET images from a
  private registry, in three layouts with the same image IDs. All six failures stopped for
  both Skopeo layouts.
- PROD, offline: each layout was installed and loaded, kept the health check, showed another image
  under a tag, recovered from a damaged file and started a Pod with an init container.
- Oracle Linux 9.8, Podman 5.8.2, systemd 252, SELinux enforcing, fapolicyd
  `1.4.5-1.1.el9_8` (P1), no FANOTIFY or AVC event.
- Collected: `REPORT.md`, not the step logs. The numbers are in
  [BACKLOG.md](../BACKLOG.md#1091-ship-each-releases-images-as-one-oci-layout).

The run before it, on `7efcc94`, stopped after `04-build` because the harness could not store
the numbers; nothing in the layouts failed.

## Five runs on `33847b3`

2026-12-29, one after the other, each from a clean checkout of
`33847b38cdddc28f61ebf58221555ac2d1351b55` (`main`, tools `0.3.48`): `--recovery`,
`--rpm-manual` on P1 and P2, `--whole-catalog` and `--upgrade-from 7609ec8`. Oracle Linux
9.8, Podman 5.8.2, systemd 252, SELinux enforcing, fapolicyd `1.4.5-1.1.el9_8`. Four are
CLEAN PASS. P2 is **NOT CLEAN**, for [two real denials at boot](#two-real-denials-at-boot).
The rest of the product matrix was not run on this code.

Collected: the five reports, with the end of each step log of the P2 run. The other step
logs are on the controller. The warnings were about the SSH key exchange and pip on the
lab hosts. `--recovery` and `--rpm-manual` on P1 and P2 have run again since, with tools
`0.3.50`; the tables show those runs, and the text below is about this batch.

### The preflight's port check (backlog 116.2)

On P1 and P2 (`06-port-taken` to `06-loopback-released`): with another program on
`0.0.0.0:8443` step 3 stopped, named the command that shows the program, and left no
package, product directory or `host.conf`. With one on `127.0.0.1:8443` it warned at the
start and above `PASS`, and completed.

### Disk use beside the estimate (backlog 116.2)

In MiB. `/var/lib/myproduct`, `/var/tmp` and `/tmp` were on one disk, except in the last
row, where the product had its own.

| Command | Highest use | Kept | Estimate for that command |
| --- | ---: | ---: | ---: |
| Step 3, six new components (2390 of packages) | 3547 | 2417 | 2390 |
| Step 7, the same | 1713 | 1080 | 3055 |
| Step 3, build 2 of platform, identity and help (304) | 861 | -363 | 304 |
| Step 7, the same | 112 | -3 | 1160 |
| Step 7, platform again, the same build (61) | 0 on the product's disk, 45 on the other | 0 | 0 |

- **Only the two rows of build 2 are from releases with an OCI layout** (`upgrade-9018699`).
  The same releases took 778 MiB before. The other rows are from releases with one Docker
  archive, under the earlier estimate.
- **The warnings were large enough.** Step 3 warns for both commands together: about
  5450 for the new server and 1460 for the upgrade. The highest use from the start of
  step 3 to the end of step 7 was 4130 (2417 + 1713) and 861.
- Build 2 had the same images as build 1, so step 7 stored no new layers. The estimate of
  three times the packages' size is therefore not tested by it.
- Step 3 kept less than nothing since it also removed app1's earlier, larger release.
- Step 3's own highest use is above the size of the packages. It includes the command's
  private copy of the delivery in `/tmp`, which is made before the warning reads the free
  space, so the warning does not have to count it. The copy's size was not measured.
- Step 7 needed less than estimated: components share image layers.
- A repeated installation used temporary room that is not estimated, about three
  quarters of that small release. Larger components were not measured.
- Not measured: `/tmp` or `/var/tmp` on a file system of its own during a first
  installation or an upgrade.

### Two real denials at boot

In `rpm-manual-p2-33847b3-12291602` 142 steps passed before `12-prod-audit` stopped the
run. fapolicyd had denied the start of `user-runtime-dir@1001`, **the runtime account's
own unit**, at two of three reboots (backlog 111). These are the first at
a boot since the product repairs it. No process of the product was denied.

| Reboot (VM time) | Unit starts | Denied (`pattern=ld_so`) | fapolicyd listens | New start | User manager runs |
| --- | --- | --- | --- | --- | --- |
| `11-reboot-unfinished` | 16:45:28.524 | .525, PID 789 | .534 | .597 | 16:45:29.821 |
| `11-reboot-empty` | 16:46:01.541 | .541, PID 788 | .550 | .573 | 16:46:02.780 |

- Both times systemd logged `Triggering OnFailure= dependencies` for that unit, and the
  manager was active when `11-unfinished-journal` and `11-empty-journal` read the
  journal, before any step used the account. So the product's setting repaired a real
  denial at boot, without a login.
- After the first, the installed platform's service was active (`11-platform-started`).
  HTTPS was not asked in that boot. After the second nothing was installed.
- Not tested, because the run stopped: P2 from copied directories (`12-reset-prod` to
  `13-manual-help-journal`). That part has since passed on P2 in
  `rpm-manual-p2-f519bbf-12300649`.

### One denial at boot, for another account

`rpm-manual-p2-ed501e1-12292034` (2026-12-29, `ed501e1`, tools `0.3.50`) is **NOT CLEAN**:
142 steps passed before `12-prod-audit` stopped it, for one denial at the last of three
reboots (21:16:33.400 VM time, PID 788, `pattern=ld_so`). It hit `user-runtime-dir@1000`,
the lab administrator's unit, not the product's account and no process of the product.

- That account has none of the product's settings. Its manager was up again 1.9 s later.
- `user-runtime-dir@1001`, the runtime account's, started 8 ms after fapolicyd began to
  listen. Its manager ran without a restart (`NRestarts=0`), so this run does not
  show the repair of a real denial.
- The run stopped before P2 from copied directories.

The harness now turns linger off for that account on PROD, so that its manager does not
start at boot. `rpm-manual-p2-f519bbf-12300649` then passed in full, copied directories
included, without a FANOTIFY or AVC event at its three reboots. One run of three reboots
does not show how often the runtime account's own unit is denied: that can still happen,
[as above](#two-real-denials-at-boot), and still fails a run. Collected: the report.

## Minimal server from the OL9 DVD

One walkthrough by an AI agent (2026-12-28, backlog 116.1) of `76979fe`, tools
`0.3.37`, platform `0.4.14` and help `0.4.13`. **Not a harness run, a physical
server or a human trial.** The server was a QEMU VM without hardware virtualization,
installed from `OracleLinux-R9-U8-x86_64-dvd.iso` (SHA-256
`91bb95cb8e4d1ad1c496c9a87efcba3bf9d5ec976474910e9950a3fa8576428b`, computed after the
download and not compared with Oracle's published value) with the package choice
"Minimal Install" and nothing added. Its network had no way out, enforced outside the
VM. Commands were typed over SSH with a pseudo-terminal, from a copied delivery.

| Tried | Result |
| --- | --- |
| Step 2 of the manual on the untouched server | refused: `nothing provides python3-pyyaml` |
| Packages from the DVD, Oracle's key not imported | refused by dnf, nothing installed |
| The same, DVD not mounted | refused: `repomd.xml` not found |
| The same, only `BaseOS` | refused: no match for the four `AppStream` packages |
| The same with both, key imported, empty dnf cache | 34 packages, `Complete!`; `/etc/yum.repos.d` and `dnf.conf` unchanged |
| Steps 2 and 3 | three preflight lines (fapolicyd inactive, cache size, account), then `PASS` |
| Step 7 in a fresh password login, no DNS server configured | **failed**: Podman needs `/etc/resolv.conf`; the same with a static address, with and without a gateway |
| The same command after an empty `/etc/resolv.conf` | `PASS`; HTTPS 200 from outside the VM |
| Reboot with the empty file | file kept; HTTPS 200 before any login as the runtime user |
| A DNS server set in NetworkManager instead | file written; services restarted; HTTPS 200 |
| A second copy: only PyYAML, then also Podman and `semanage` | preflight named two missing programs, then a raw `[Errno 2]` for the missing fapolicyd |

A third copy had the same image as a USB stick (`/dev/sda1` in `lsblk -f`): the manual's
commands for mounting, the key, the packages and fapolicyd completed.

The second copy was then used for the changed preflight (tools `0.3.38`, built from the
working tree of that change, the same releases). It named `fapolicyd` and
`rpm-plugin-fapolicyd` together, and after their installation the cache size and the
missing `/etc/resolv.conf` together. After the manual's remedy steps 3 and 7
passed; HTTPS 200.

After a review it was used once more, for tools `0.3.39` (also built from the working
tree):

- With `/etc/resolv.conf` at mode `0600` platform did not start (`failed to get the
  default /etc/resolv.conf`), and the preflight of `0.3.38` let it pass. Its upgrade to
  `0.3.39` installed the new tools, whose preflight then stopped and named the file.
- A directory with that name stopped it too. With a link to an empty readable file the
  same command passed; HTTPS 200.
- With `gpgcheck=0` in the server's `dnf.conf` and no key imported, dnf installed a
  package from the image without checking it. With `--setopt=gpgcheck=1`, as the manual
  now has it, the package was refused.

A fourth, untouched copy was used for tools `0.3.40` (built from the working tree), whose
preflight also runs when packages are missing. Only PyYAML and the tools were
installed, and firewalld was stopped:

- One stop named `semanage`, `fapolicyd`, `podman`, `rpm-plugin-fapolicyd`, firewalld,
  `/etc/resolv.conf` and the missing account, and said that some checks were left.
  Nothing was said about the fapolicyd service or its settings file.
- Of 1852 files below `/etc`, `/var/lib`, `/usr/local`, `/root` and `/home`, the only one
  with other content after a repeated stop was rsyslog's reading position.
- With all of that corrected, the next stop named the two checks that had waited:
  fapolicyd inactive and its cache size. After those, step 3 passed. Step 7 was not run.

After a second review the same copy was used for tools `0.3.41` (built from the working
tree). `semanage` was removed, the cache size lowered, `/etc/resolv.conf` deleted and an
ISO-8859-1 comment added to `fapolicyd.conf` and to a file for journald:

- `0.3.40` ended in a `UnicodeDecodeError` and named nothing. `0.3.41` named all four
  problems, journald's file among them, and that checks were skipped.
- Without `fapolicyd.conf` it named that file instead of a raw `[Errno 2]`.
- With the rest corrected and fapolicyd's comment kept, step 3 passed. Step 7 was not run.

The manual's final text for preparing a server was not followed from the start; its
commands were tried one by one, `vi` and a full-size image file excepted.

fapolicyd `1.4.5-1.1.el9_8` (P1), Podman 5.8.2 and systemd 252, the versions of the
lab, and SELinux enforcing. The cache size was changed with `sed`, not `vi`. Not covered:
an operator at a console, a delivery on a medium, other installation profiles, a server
updated beyond its DVD, identity and the apps, and a reboot with the DNS server set. The
releases were built with Podman 4.9.3, whose `pull` lacks `--policy`; a wrapper outside
the repository removed that option.

## Other scenarios

| Scenario | Latest run | Steps | Result |
| --- | --- | --- | --- |
| `--status-retry` | `status-retry-083cb1b` | 124 | CLEAN PASS |
| `--rpm-manual` (fapolicyd P1) | `rpm-manual-9018699` | 167 | CLEAN PASS |
| `--rpm-manual --strict-fapolicyd` (P2) | `rpm-manual-p2-f519bbf-12300649` | 169 | CLEAN PASS |
| `--install-probe` (fapolicyd P1) | `install-probe-606e6b2` | 41 | CLEAN PASS |
| `--install-probe --strict-fapolicyd` (P2) | `install-probe-p2-606e6b2` | 43 | CLEAN PASS |

The first row is in the batch on `083cb1b` above. The P1 `--rpm-manual` run
before the one in the table, `rpm-manual-3066124-12291854` (2026-12-29, 167 steps), is
from a clean checkout of `306612469b32cb70eeff44677669b92aa4f96d44` (`main`, tools
`0.3.50`), without a FANOTIFY or AVC event. The P2 run (2026-12-30) is from one of
`f519bbf23910d8ce624401f9add90e7d58b5dce6`, the same product code; it follows
[a run with one denial](#one-denial-at-boot-for-another-account). The others are described at their links or below. The
`--host-setup` scenario was removed in backlog 69 WP6.

### First installation from one exact file name

The earlier `--rpm-manual` runs `rpm-manual-f1935dc` (160 steps) and
`rpm-manual-p2-f1935dc` (162 steps; 2026-12-29, tools `0.3.42`) came from a clean detached checkout
of `f1935dc60aa09f28a43a0d8db68fbf64c9a4e603`, both install probes (2026-12-28, tools
`0.3.39`) from one of `606e6b2e8a0e9e72c748f3ca64f75f20d06af1fb` (backlog 114 and 116.1),
each batch one after the other. All four were CLEAN PASS and without FANOTIFY or AVC
events. `renamed` has since passed on `d794f6c`. Each step fails when what
it asserts is not so, so they show, on P1 and P2:

- On a server without tools, `sudo dnf --disablerepo='*' install` of
  `<product>-tools.rpm` changed no package but the tools, from a `noexec` ISO at
  `/mnt` and, with an unreadable repository enabled, from a copied directory with a
  space in its path (`06-only-tools`, `12-only-tools`).
- `sudo <product>-admin .` then installed the copied delivery, and from a second
  copied directory it upgraded the tools, restarted and installed the newer release.
- With `localpkg_gpgcheck=1` that dnf line was refused with
  `Package <product>-tools.rpm is not signed` and installed nothing; the manual's
  line for an accepted exception installed the tools.
- With newer tools installed, the admin command refused the delivered older ones.
  The dnf line run there does not have to refuse them; the manual warns against it.
- The changed preflight passed on the lab's PROD, and without the runtime account it
  stopped with its heading before any component or server setting was changed
  (`06-manual-admin-no-account`, `06-nothing-changed`).
- With the platform's certificate removed from `state/` and its credentials delivered
  again, plain `<product>` warned that they wait, and `<product> platform` took them
  (`08-certificate-lost` to `08-credentials-taken`).

Collected: the four reports (Oracle Linux 9.8, Podman 5.8.2, systemd 252
and fapolicyd `1.4.5-1.1.el9_8`). The step logs are on the controller. Not covered: an unusable
`/etc/resolv.conf` or missing OS packages, which the lab's servers never have (see
[above](#minimal-server-from-the-ol9-dvd)); a real interruption of these commands, a
physical medium and an operator who follows the manual unassisted. The rest of the matrix was not run on
this code; since `083cb1b` the installed product differs in messages, the removal of
delivered credentials that match those in `state/`, the preflight's checks of the fapolicyd packages and `/etc/resolv.conf`, and the build in the tools
RPM's name in a delivery.

### Earlier runs of these scenarios

The rest of this section
describes the earlier `--rpm-manual` runs on `fadec15`, whose step logs it quotes;
their P2 run was NOT CLEAN. P2 is `strict_fapolicyd: true`. Collected: P1's verdict and step count only; of P2 also
the logs of the start and journal steps and of `11-prod-audit`. What is said about
the other steps is what each asserts (it fails otherwise). The steps up to `10-*`
run the manual as [README.md](README.md) describes.

P2 failed only in `11-prod-audit`; every other step passed. At the last of its
three reboots fapolicyd denied `systemd-user-runtime-dir` for UID 1000, the lab's
administrator, 15 ms before fapolicyd logged that it listened. The runtime
account's (UID 1001) start began 1 ms after that line and succeeded at the first
attempt. The remedy of backlog 111 was therefore not used, and the repair of a
real denial was not seen in that run
([backlog 111](../BACKLOG.md#111-fapolicyd-can-deny-a-user-manager-at-boot)).

For backlog 111, on both profiles: at one boot each of the runtime account's two
systemd units was made to fail once. systemd started both again, and platform
and help were up and `/help/` answered over HTTPS without a login as the account
(`11-faults-journal`, `11-start-recovered`); on P2 the manager ran 1.8 s after the
first failure. A stopped manager stayed stopped, and a start that always fails at
once ended (`11-start-limits`); on P2 after six failures per unit, and none in
the next 12 s.

For backlog 107, on both profiles: `myproduct --uninstall help` kept its data
and `myproduct-admin --remove help` erased exactly its package, with every
other package on the host, platform and the kept data unchanged
(`09-removed`); an environment file with an override was edited, restored and
applied again (`09-manual-environment-*`, `09-override-restored`). The check
that `--remove` runs through `systemd-run --user` answered, saw the same
`graphRoot` and pods as the runtime login, and left neither process nor unit
after its time limit or an interruption (`09-removal-probe`, and
`11-removal-probe` after a reboot with nothing left to run). Platform with
other content under the installed version and build was refused; an uninstall
of platform was interrupted, the reboot started its service again, `--remove`
was refused meanwhile, and the same command finished the uninstall. After a
second reboot `--remove help` was the first use of Podman; then platform was
removed, only the tools were left (`11-only-tools`), and the replacement was
installed and ran (`11-replacement-runs`).

`--uninstall help --delete-data` ran on both profiles with real volumes of an
earlier release (`11-volumes` to `11-data-deleted`): it stopped on a volume in
use and named it, `myproduct` and `--remove help` were refused meanwhile, and
the same command finished once the volume was free. Help's volumes and state
directory were gone; the volumes `helpdesk-data` and `platform-data` and
platform's state, except its generated route archive, were unchanged.

Not covered: a deleted volume that the installed release itself declares, an
uninstall with a release older than backlog 107, the refusal of an overlapping
component name, Ctrl+C typed in a terminal during `--remove` (the probe raises
the same exception), a physical device (the lab loop-mounts an image), and the
upgrade from tools that predate backlog 106.1.

An earlier install probe (backlog 106.0) ran on `ff657e3` (branch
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

## fapolicyd in the runs on `8285da8` (backlog 96, 111 and 112)

From "fapolicyd on PROD" in each `REPORT.md`: fapolicyd `1.4.5-1.1.el9_8`, no
FANOTIFY, AVC or USER_AVC event in any of the five runs, and nothing unavailable.
The cache holds 16381 subjects (4099, the default, in `--install-probe`, which
does not install the product). One row per boot, with the last sample of it:

| Run, boot | Profile | Evictions | Early | Max queue | Last PID |
| --- | --- | ---: | ---: | ---: | ---: |
| `install-probe` | P1 | 89 | 0 | 14 | 2265 |
| `normal`, before the reboot | P1 | 1065 | 12 | 15 | 21280 |
| `normal`, after it | P1 | 2078 | 1 | 15 | 25806 |
| `renamed` | P1 | 1055 | 1 | 14 | 19475 |
| `rpm-manual`, four boots | P1 | 710, 178, 77, 201 | 0 | 14, 13, 4, 14 | 9559, 3524, 2049, 2863 |
| `rpm-manual-p2`, four boots | P2 | 715, 178, 77, 201 | 0 | 16, 14, 5, 16 | 9663, 3595, 2046, 2865 |

- Samples from both sides of all seven reboots are in the reports, and the counters
  start again with each new daemon.
- Early evictions occurred only in boots whose PIDs had passed the cache size.
  The 12 in `normal` all came between `09-launch-audit-crash` (PID 18558) and
  `09-launch-audit-hang` (PID 21180), without a denial.
- No run had a denial, so two were provoked by hand on PROD as the P2 run left it:
  a copy of `/usr/bin/true` that the RPM database does not know, started with
  `systemd-run` as the runtime account and as root. `fapolicyd_evidence.py` from
  `8285da8` listed both with PID, rule 10 (`deny_audit perm=execute all : all`),
  unit and `Failed at step EXEC`, owned by "user unit of the runtime account" and
  "other host activity". The kernel's hexadecimal rule number was read right.
- Only tested locally: that an event in the evidence makes the verdict NOT CLEAN,
  a denied healthcheck ("product process"), and processes sharing a cache slot.

## Recovery from a real denial (backlog 111)

Run by hand on 2026-12-24 on PROD as `rpm-manual-p2` on `8285da8` left it (P2,
fapolicyd `1.4.5-1.1.el9_8`, the replacement platform running). Not a harness run
and no reboot: the runtime account's manager was stopped and started. Before each
start both units were inactive and HTTPS refused connections. An `ExecStartPre=`
that fapolicyd denies was added to one unit: a copy of `/usr/bin/true` that the RPM
database does not know. After the denial `ExecStopPost=` replaced it with a link to
the real program, so that the next start was allowed.

| Denied in | Product setting | Afterwards | Started again by |
| --- | --- | --- | --- |
| `user-runtime-dir@1001` | in effect | manager active, HTTPS 204 | `Triggering OnFailure= dependencies` |
| `user@1001` | in effect | manager active, HTTPS 204 | `Scheduled restart job` |
| `user-runtime-dir@1001` | `OnFailure=` absent | inactive, HTTPS refused for 3 minutes | nothing |
| `user@1001` | `Restart=no` | failed, HTTPS refused for 3 minutes | nothing |

- Each case had exactly one denial, by rule 10 (`deny_audit perm=execute all : all`,
  `resp=2`), with the PID of the unit's `Failed at step EXEC` (203/EXEC). There was
  no login as the account. With the settings the manager ran within 0.3 s.
- `fapolicyd_evidence.py` listed the four denials with the right unit, owned by
  "systemd unit for the runtime account", and nothing unavailable.
- Not shown here: a denial during a boot, a denial of the units' own programs, and the
  original `pattern=ld_so` denial. All three were later seen for `user-runtime-dir@1001`
  ([above](#two-real-denials-at-boot)).
- The lab administrator (UID 1000) has linger, as the lab setup prescribes.

## fapolicyd 2.0.1 (backlog 111)

`--rpm-manual` on the PROD snapshot `clean-agent-fap201` (fapolicyd `2.0.1-1.el9`,
otherwise the packages of `clean-agent`), 2026-12-24, on `bdde79d`, whose product
code is that of `8285da8`. Collected: the verdicts, step counts, samples, the three
journal steps and P2's `11-prod-audit`.

| Run | Steps | Result |
| --- | ---: | --- |
| `fap201-p1-bdde79d-20261224-2224` | 130 | CLEAN PASS |
| `fap201-p2-bdde79d-20261224-2224` | 131 | NOT CLEAN, only in `11-prod-audit` |

- P2's one denial was the original one: `pattern=ld_so` (rule 3), PID 793, for
  `user-runtime-dir@1000`, the lab administrator's. Not the runtime account and no
  process of the product. That manager came up 1.3 s later.
- In that boot (VM time, 22:47:42): .544 the unit starts, .547 the denial, .5506
  fapolicyd logs that it listens, .5515 systemd reports it started, .5646
  `user-runtime-dir@1001` starts, and succeeds. So fapolicyd denied before it
  reported that it was ready, and the unit without `After=fapolicyd.service` was hit.
- In all six reboots fapolicyd was `Type=notify` and the runtime account's unit
  started 5 to 13 ms after systemd reported fapolicyd started. The units of
  UID 1000 started before that report in all six.
- The simulated failures were repaired on both profiles, as with 1.4.5
  (`11-faults-journal`, `11-start-recovered`, `11-start-limits`).
- No early eviction. The last PIDs were below 9700, so this says nothing about
  backlog 96.

## Subject cache collisions (backlog 96)

Run by hand on 2026-12-25 on PROD, freshly rolled back to each snapshot (P1, 4099
slots, one decision thread on 2.0.1, no product installed). Not a harness run. One
process without root rights opened a file without pause. Meanwhile `/usr/bin/true`
was started as the same user with chosen PIDs (`ns_last_pid`), either in that
process's slot (PID modulo 4099) or 2049 slots away.

| fapolicyd | Slot | Starts | Denied | Early evictions | Deferred events |
| --- | --- | ---: | ---: | ---: | ---: |
| `1.4.5-1.1.el9_8` | other | 3000 | 0 | 0 | not reported |
| `1.4.5-1.1.el9_8` | same | 10 | 10 | 10 | not reported |
| `1.4.5-1.1.el9_8` | other, again | 3000 | 0 | 0 | not reported |
| `2.0.1-1.el9` | other | 3000 | 0 | 0 | 0 |
| `2.0.1-1.el9` | same | 3000 | 0 | 0 | 3000 |
| `2.0.1-1.el9` | other, again | 3000 | 0 | 0 | 0 |

- 1.4.5: the case ended at its tenth denial, as planned. All ten starts returned
  EPERM, and their PIDs are in FANOTIFY denials by `pattern=ld_so`. The one event
  printed in full has `subj_trust=2` (unknown) and a failed `execve`, as the two
  health checks had. fapolicyd logged "is being evicted from the subject cache
  before pattern detection completes" for the first five PIDs only; it stops after
  five, so a missing warning proves nothing.
- 2.0.1: all 3000 starts in the same slot succeeded. The total of deferred events
  rose by 3000, and by none in the two other cases, which had 2999 and 3002
  ordinary cache collisions. No fallback. The audit query returned no FANOTIFY
  event, but the probe did not check that command's exit status.
- The slot is PID modulo the cache size on 2.0.1 too, with one decision thread.
- Not shown: how often this happens in ordinary operation (the load was artificial,
  with one neighbour and one slot per version), 2.0.1 with more decision threads or
  under the product's load, and which process was in slot 607 in the two product runs.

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
