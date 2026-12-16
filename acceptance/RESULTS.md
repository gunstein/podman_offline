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
| `--identity-only` | `identity-9a8d241` | 58 | CLEAN PASS |
| `--whoami` | `whoami-9a8d241` | 61 | CLEAN PASS |
| normal | `normal-9a8d241` | 134 | CLEAN PASS |
| `--first-app app2` | `app2-9a8d241` | 118 | CLEAN PASS |
| `--help-only` | `help-9a8d241` | 46 | CLEAN PASS |
| `--platform-help-only` | `platform-help-9a8d241` | 25 | CLEAN PASS |
| `--renamed-product` | `renamed-9a8d241` | 56 | CLEAN PASS |

All ten runs of the matrix (these seven, `--status-retry` and both
`--rpm-manual` runs below) are on `9a8d241` (branch
`claude/charming-fermat-7icb06`, backlog 97.1 and 97.2 with their review
fixes; not merged to `main`), reported 2026-12-16, clean detached checkout,
run one after the other, each after the harness's reset. Oracle Linux
Server 9.8 and Podman 5.8.2 in every run's report; no failed or skipped
step, and no earlier attempt on this commit. Every step count equals the
previous run of the same scenario (on `2a87271`) except normal, which has
backlog 97's two new steps (132 before). For these runs each `REPORT.md`
(verdict, steps, OS and Podman versions), the fapolicyd lines of
`11-prod-audit` and the logs of normal's two backlog 97 steps were
collected, not the other step logs: where a section below quotes a step's
output, the quote is what the step asserts (it fails otherwise) or is
marked with the earlier run whose log it comes from, and is not evidence
for `9a8d241`. Local checks on `9a8d241`: see
[Backlog 97](#backlog-97-in-normal-9a8d241).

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
| `--status-retry` | `status-retry-9a8d241` | 119 | CLEAN PASS |
| `--rpm-manual` (fapolicyd P1) | `rpm-manual-9a8d241` | 63 | CLEAN PASS |
| `--rpm-manual --strict-fapolicyd` (P2) | `rpm-manual-p2-9a8d241` | 64 | CLEAN PASS |

All on `9a8d241`, same OS and Podman as above. The `--host-setup` scenario
was removed in backlog 69 WP6. `--rpm-manual` ran the commands of
`docs/PRODUCTION-INSTALL.md` (P1 with fapolicyd as the lab VM has it, P2
with `strict_fapolicyd: true`; P2 has one extra step, `06-fapolicyd-p2`).
The tools and the manual are unchanged since `b296b84`; the observations in
the rest of this paragraph come from the step logs of `rpm-manual-b296b84`
and `rpm-manual-p2-b296b84` (git history), whose steps all passed again on
`9a8d241`. Both published and installed `myproduct-tools-0.3.9-1` (`rpm -q` after the
reinstall step `10-manual-tools-version`); both passed "no FANOTIFY/AVC
events since run start" in the audit step, the release-protection probe, the
erase guard, upgrade with an interruption and a resume in a new login, the
retirement of the older help, the environment, uninstall and reinstall of
help, and the damaged-tools symptom and repair. The journal line after an
uninstall carried the build (`uninstall help (bundle 0.4.14 build 1):
completed; removed installed 0.4.14 build 1`) and every `[OK]` line of the
admin command names `<version> build <n>`. Operator messages read in
`rpm-manual`: the missing-account preflight lists the cause and the remedy
per line; the missing web credentials, the different credentials file and
the interrupted `myproduct` each state what happened and what to run next. One
message is not operator-friendly: with the tools module removed,
`myproduct-admin` ends with Python's "can't open file
'/usr/libexec/myproduct-tools/admin.py'" (the manual describes this
symptom and its `dnf reinstall` remedy). Not covered: mounting a medium,
the restart after newer tools.

## fapolicyd subject cache in these runs (backlog 96)

`11-prod-audit` prints `fapolicyd-cli --check-status` lines on PROD at the
end of each run. Subject cache size was 16381 in all ten runs and no run had
a FANOTIFY or AVC event (each `09-launch-audit-*` and `11-prod-audit`
passed):

| Run | Subject evictions | Early subject cache evictions | Max queue depth |
| --- | ---: | ---: | ---: |
| `normal-9a8d241` | 1264 | 2 | 14 |
| `identity-9a8d241` | 1099 | 1 | 16 |
| `status-retry-9a8d241` | 1335 | 1 | 14 |
| `app2-9a8d241` | 1295 | 0 | 16 |
| `renamed-9a8d241` | 832 | 0 | 14 |
| `whoami-9a8d241` | 664 | 0 | 13 |
| `help-9a8d241` | 658 | 0 | 15 |
| `rpm-manual-9a8d241` | 460 | 0 | 15 |
| `rpm-manual-p2-9a8d241` | 460 | 0 | 16 |
| `platform-help-9a8d241` | 265 | 0 | 14 |

Four early evictions in three runs, none of which led to a denial. Two of
the runs have the full step 09 (stop, start, restart, crash, hang, reboot);
`--identity-only` has not, so early evictions are not limited to step 09.
`--first-app app2`, which has step 09, had none this time. The PIDs reached
are not recorded; the `q_size` and slot lines are in the step logs but were
not collected for this file. What this means for item 96 is in its backlog
entry; it does not show that the denial in `normal-fcd1680` cannot recur.

## Backlog 89 and 90 in `normal-9a8d241`

The steps below passed on `9a8d241`; the image tags, messages and outputs
quoted in them come from the step logs of `normal-6030f08` (git history).

The plain dev steps (`03-dev-up`, `03-dev-e2e`, `03-dev-seed`) use the
demo's `VERSION` files. After `03-dev-down`, the seven backlog 90 steps
(with backlog 97's two steps before the last, [below](#backlog-97-in-normal-9a8d241))
start dev again on the DEV VM from a copy without Git, application sources
or component `VERSION` files; the real checkout is not changed:

1. `03-versionless-generate`: the copy (`git archive HEAD`, `apps/` and every
   `components/*/VERSION` removed) names help's image with the literal tag
   `0.4.13` and identity's with `@@IDENTITY_TAG@@` = `0.4.15` from an added
   `config/images.yaml` line; no manifest keeps `@@COMPONENT_VERSION@@`; the
   developer's `config/dev.yaml` and `build/dev` are copied. Since backlog
   97.2 the step instead writes identity's version into its
   `component.yaml` declaration; its other checks are unchanged.
2. `03-versionless-dev-up`: with a recording `git` stub first on `PATH`,
   `./dev/pull-images.sh`, `./dev/demo-credentials.sh` ("existing keys and
   passwords preserved"), `./deploy.sh validate` ("validated platform,
   identity, app1, app2, app3, help; nothing written"), `./deploy.sh
   prepare` and `./dev/dev.sh up` succeeded with no Git call;
   `help-web-web` ran `localhost/demo-help:0.4.13` and `identity-server-app`
   `localhost/demo-identity:0.4.15`; the nine dev pods were up.
3. `03-versionless-dev-e2e`: `dev/smoke-test.py` passed for app1 and app2
   (HTTPS, routes, help links, Duende sign-in with PKCE and
   `private_key_jwt`, CRUD, user isolation, CSRF, logout).
4. `03-versionless-dev-whoami-e2e`: the app3 whoami smoke test passed
   (sign-in, claims, API secret introspection, session after a restart,
   CSRF and logout, OIDC error refused), and the backend logged the OIDC
   error as its fixed line without the test's marker.
5. `03-versionless-dev-seed`: `./dev/seed-db.sh app1` inserted once,
   repeated safely and rolled back a failing file, reporting only line 3;
   containers and credentials unchanged.
6. `03-versionless-refusal`: with `@@COMPONENT_VERSION@@` back in help's
   manifest and no `VERSION`, `validate` and `prepare` both exited 1 with
   "container 'web' of component help uses @@COMPONENT_VERSION@@, but
   components/help/VERSION is missing; ... or use an explicit image tag",
   no traceback, and `build/install.yaml` unchanged.
7. `03-versionless-dev-down`: dev stopped; no pods left.

The pull step needs no Git; `./dev/build-images.sh` (which needs `apps/`)
is not run in the copy: it reuses the images of `03-build-images`. Not
covered by the lab: an invalid or linked `VERSION` (product tests only),
and the bundle side without `VERSION` (product tests only; the lab builds
with `VERSION` files and `--version`).

## Backlog 97 in `normal-9a8d241`

97.1 lets `components/<id>/VERSION` name one exported variable
(`@@$NAME@@`); 97.2 adds the optional `components/<id>/component.yaml` with
the component's own image declarations and `<NAME>_OVERRIDE` for one image.
Both steps run in the versionless copy, after `03-versionless-refusal`; the
lines quoted are from their logs in `normal-9a8d241`:

1. `03-versionless-version-variable`: "PASS: help's VERSION
   @@$LAB_HELP_VERSION@@ refused while unset or invalid (value not shown);
   set to 97.1.0, dev runs localhost/demo-help:97.1.0". The step prints it
   only after validate and prepare each exited 1 with one `ERROR:` line and
   without the marker value, `build/install.yaml` stayed unchanged, and
   `help-web-web` was running on `localhost/demo-help:97.1.0`; it then
   restored the manifest, the missing `VERSION` and removed the extra tag by
   name, with help's original tag still present.
2. `03-versionless-image-override`: "PASS: IDENTITY_IMAGE_OVERRIDE with a
   registry refused unshown; demo-identity:97.2.0 runs
   localhost/demo-identity:97.2.0, help unchanged". The step prints it only
   after prepare exited 1 with one `ERROR:` line naming the variable but
   not its value, `build/install.yaml` stayed unchanged, and
   `identity-server-app` was running on `localhost/demo-identity:97.2.0`
   (registry once) with `help-web-web` on its earlier image; the extra tag
   was removed by name and Identity's original tag was still present.

The demo's identity and app3 declare their images in `component.yaml`
since 97.2, so every build, transfer and install of identity and app3 in
the ten runs (`04-bundle`, `04-renamed-bundle`, `10-identity-build-41`,
`-42`, `10-mounts-build` and the installs that follow) resolved those
images through the declarations, and the renamed product copies
`component.yaml` (`03-renamed-generate`).

Local checks on `9a8d241`: `python3 tests/run.py all` 841 OK (1 skipped);
`python3 tests/run.py platform --isolate` OK; `acceptance` unit tests 369
OK (1 skipped); ruff and ruff format clean; pyright, vermin (product code
within 3.6; only acceptance files and `tests/platform_tests/test_rpms.py`
need newer) and ShellCheck the same as on `main` (`74505e9`).

Not covered by the lab (product and harness tests only): a `VERSION`
variable used by a production build (the lab builds with `VERSION` files
and `--version`), an override used by a production build and its log line,
a declaration used by a component that does not own it, the catalog-wide
check of a name declared twice, the other override refusals (no tag, a
digest, an invalid path) and a misplaced declaration.

## Backlog 95 in all ten runs on `9a8d241`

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

## Backlog 93 in all ten runs on `9a8d241`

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

Identity `0.4.16-rc.2`, built on DEV. All steps below passed on `9a8d241`;
the commits, messages and outputs quoted come from the step logs of
`identity-b296b84` (git history; commits of its two builds `34934a3` and
`fa7079d`):

1. Build 41 and then build 42 of the same version, each from its own commit
   (`10-identity-build-41`, `-42`), each an Identity-only RPM build with no
   config edit; on `9a8d241` the step requires each RPM's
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
6. Other content under build 42 (`10-identity-other-content`): on `9a8d241`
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
