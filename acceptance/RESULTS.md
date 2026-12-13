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
| `--identity-only` | `identity-b296b84` | 58 | CLEAN PASS |
| `--whoami` | `whoami-6030f08` | 61 | CLEAN PASS |
| normal | `normal-6030f08` | 132 | CLEAN PASS |
| `--first-app app2` | `app2-b296b84` | 118 | CLEAN PASS |
| `--help-only` | `help-b296b84` | 46 | CLEAN PASS |
| `--platform-help-only` | `platform-help-b296b84` | 25 | CLEAN PASS |
| `--renamed-product` | `renamed-6030f08` | 56 | CLEAN PASS |

The normal, `--renamed-product` and `--whoami` runs are on `6030f08`
(branch `claude/blissful-johnson-mkapz5`, backlog 93.2; merged unchanged to
`main` as `3645860`), 2026-12-13, clean detached checkout, run one after the
other, each after the harness's reset; Oracle Linux Server 9.8 and Podman
5.8.2 in every run's report, no failed or skipped step. Their step counts
equal the previous runs' (normal 132 as on `1ec3c1a`, `--renamed-product`
56 as on `1ec3c1a`, `--whoami` 61 as on `4355031`). Since `1ec3c1a` the
product changed in `deployment/deploy.py`, `deployment/render.py` and
`deployment/validation.py` (backlog 93.2, below); the harness changed only
the `render.materialize` call in `acceptance/init_secret_test.py`. Local
checks on `6030f08`: `python3 tests/run.py all` 827 OK (1 skipped);
`acceptance` unit tests 361, all OK except `test_versionless`'s Git-absent
test, which this build machine's sandbox blocks; ruff, pyright, vermin and
ShellCheck findings identical to `192fad1`.

The other seven runs (four above, `--status-retry` and both `--rpm-manual`
runs below) are on `b296b84` (`main`, merge of backlogs 88 and 89 and the
backlog-reference comment cleanup, tools 0.3.9), 2026-12-12, clean detached
checkout, run one after the other, each after the harness's reset.
Oracle Linux Server 9.8 and Podman 5.8.2 in every run's `EVIDENCE.md`; no
failed or skipped step. Step counts equal those of the previous batch
(`01e4ded`). Local checks on `b296b84`: `python3 tests/run.py all`
800 tests OK (38 skipped); `acceptance` unit tests 342 OK (1 skipped).
Contributor checks (ruff, pyright and vermin in a temporary venv with the
current releases of the tools): ruff 13 findings, pyright 33 errors and
vermin's minimum 3.7 against the target 3.6, all identical to the same
commands on `f4dfd69`, so no regression but not clean; ShellCheck is not
installed on the build machine and was not run.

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
| `--status-retry` | `status-retry-b296b84` | 119 | CLEAN PASS |
| `--rpm-manual` (fapolicyd P1) | `rpm-manual-b296b84` | 63 | CLEAN PASS |
| `--rpm-manual --strict-fapolicyd` (P2) | `rpm-manual-p2-b296b84` | 64 | CLEAN PASS |

All on `b296b84`, same OS and Podman as above. The `--host-setup` scenario
was removed in backlog 69 WP6. `--rpm-manual` ran the commands of
`docs/PRODUCTION-INSTALL.md` (P1 with fapolicyd as the lab VM has it, P2
with `strict_fapolicyd: true`; P2 has one extra step, `06-fapolicyd-p2`).
Both published and installed `myproduct-tools-0.3.9-1` (`rpm -q` after the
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

## Backlog 89 and 90 in `normal-6030f08`

The plain dev steps (`03-dev-up`, `03-dev-e2e`, `03-dev-seed`) use the
demo's `VERSION` files. After `03-dev-down`, the seven backlog 90 steps
start dev again on the DEV VM from a copy without Git, application sources
or component `VERSION` files; the real checkout is not changed:

1. `03-versionless-generate`: the copy (`git archive HEAD`, `apps/` and every
   `components/*/VERSION` removed) names help's image with the literal tag
   `0.4.13` and identity's with `@@IDENTITY_TAG@@` = `0.4.15` from an added
   `config/images.yaml` line; no manifest keeps `@@COMPONENT_VERSION@@`; the
   developer's `config/dev.yaml` and `build/dev` are copied.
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

## Backlog 92 part 1 in `normal-6030f08` and `whoami-6030f08`

`03-dev-up` (both runs) and `03-versionless-dev-up` (normal) check
`build/versions/` after `./dev/dev.sh up` with
`acceptance/application_files.py`, and all three steps passed. The check
requires exactly one two-line `<component>_version.txt` each for identity,
app1, app2, app3 and help, the first line `<tag>.<first 12 of the run's
revision>` with the tag the run built, the second a UTC time within the run;
app1 and app2, which share one image, must have equal files; platform, which
has no version container, none. Only the step results of these runs were
collected for this file, not the step logs.

Not covered by the lab (product tests only): a missing or invalid label
(the `WARNING:` without a file), the failure paths that leave no
`build/versions/` or keep the old files, and the annotation refusals.
Part 2 (bundles) is not implemented, and the revision and time label
formats of the real offline builds are not checked.

## Backlog 93.1 and 93.2 in `normal-6030f08`, `renamed-6030f08` and `whoami-6030f08`

93.1 moves configuration validation to one owner per path; 93.2 removes
`check_manifests`, checks the selected Secret keys once before the first
change (with a recheck in `render.materialize`, because the files can change
during the operation) and serializes the manifests once, in dev after the
configuration and before the import archives and `build/install.yaml`, in
install before `podman load`. Neither adds a lab step. The lab evidence is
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
`10-environment-*`, `10-variables*`, `10-mounts*`).

Not covered by the lab (product tests only): the `config/dev.yaml` refusal
of a `SECRET_FILES` or `VOLUME_FILES` value that is not a map, the
sanitized message for a YAML constructor error, a component file that
disappears between validation and dev `prepare`'s writes, a selected Secret
key removed after the first check (`SelectedKeyRecheckTests`), and a
manifest that cannot be serialized (`test_validation_order.py`).

## Backlog 88 in these runs (`--identity-only`)

Identity `0.4.16-rc.2`, built on DEV (re-verified on `b296b84`; commits
of the two builds in this run `34934a3` and `fa7079d`):

1. Build 41 and then build 42 of the same version, each from its own commit (`10-identity-build-41`, `-42`); each bundle's
   `identity_version.txt` named its own commit's hash. Each was wrapped with
   `./build-rpms.sh <archive>`, no config edit.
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
6. Other content under build 42 (`10-identity-other-content`) was refused by
   `./build-rpms.sh` ("already exists with other content") and by
   `./build-bundle.sh` ("one build number has one content").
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
