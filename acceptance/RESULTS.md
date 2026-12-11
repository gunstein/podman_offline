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
```

| Scenario | Latest run | Steps | Result |
| --- | --- | --- | --- |
| `--identity-only` | `identity-01e4ded` | 58 | CLEAN PASS |
| `--whoami` | `whoami-01e4ded` | 61 | CLEAN PASS |
| normal | `normal-01e4ded` | 125 | CLEAN PASS |
| `--first-app app2` | `app2-01e4ded` | 118 | CLEAN PASS |
| `--help-only` | `help-01e4ded` | 46 | CLEAN PASS |
| `--platform-help-only` | `platform-help-01e4ded` | 25 | CLEAN PASS |
| `--renamed-product` | `renamed-01e4ded` | 56 | CLEAN PASS |

All on `01e4ded` (branch `claude/gallant-maxwell-d0qru3`, backlog 88, one
batch of ten runs with `--status-retry` and both `--rpm-manual` runs below),
clean detached checkout, Oracle Linux Server 9.8 and Podman 5.8.2 (every
run's `EVIDENCE.md`), no failed or skipped step. Local checks on the same
checkout: `python3 tests/run.py all` 792 tests OK (38 skipped);
`acceptance` unit tests 342 OK (1 skipped).

Step counts against the previous batch (`443b571`): `--identity-only` 52 to
58, normal 119 to 125, `--first-app app2` 112 to 118, `--status-retry` 113
to 119; all other counts unchanged. Every +6 is the Identity part, which grew
from 13 to 19 steps: a second build of the same version (`build`,
`transfer`, `install`, `image-data`, `siblings-after` for build 42) and
`10-identity-other-content`; `10-identity-retire` became
`10-identity-old-build`. In every scenario the RPM names, status rows,
journal lines and markers that the steps print carry the build
(`myproduct-<component>-<version>-<build>`, `<version> build <n>`).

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
| `--status-retry` | `status-retry-01e4ded` | 119 | CLEAN PASS |
| `--rpm-manual` (fapolicyd P1) | `rpm-manual-01e4ded` | 63 | CLEAN PASS |
| `--rpm-manual --strict-fapolicyd` (P2) | `rpm-manual-p2-01e4ded` | 64 | CLEAN PASS |

All on `01e4ded`, same OS and Podman as above. The `--host-setup` scenario
was removed in backlog 69 WP6. `--rpm-manual` ran the commands of
`docs/PRODUCTION-INSTALL.md` as before (step counts unchanged); RPM names
and status output carried the build. These runs were read only for the pass
result, the build in names and status, and the step counts; their journal
lines were not inspected. Not covered: mounting a medium, the restart after
newer tools.

## Backlog 88 in these runs (`--identity-only`)

Identity `0.4.16-rc.2`, built on DEV:

1. Build 41 from commit `513765a`, then build 42 of the same version from
   commit `682452b` (`10-identity-build-41`, `-42`); each bundle's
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
