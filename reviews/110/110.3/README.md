# 110.3 · Interruption, retry and data integrity

25 December 2026 · [1393db2](https://github.com/gunstein/podman_offline/commit/1393db291407bc39750364a06b6dba5caa33107a) · [67 interruption points](interruptions.csv)

**Prioritize failures during file creation.** A failed first write can leave a short secret that is accepted on retry, or a shared network file that blocks every retry. Interrupting only after each successful write missed both failures. The affected logic also exists in the preceding revision. The failure injections below used the current code.

## F1 · High · A generated secret can be published incomplete

[deployment/render.py lines 1043–1080](../../../deployment/render.py#L1043-L1080) and deployment/deploy.py lines 1255–1267. Exclusive creation sets mode 0600 directly at the final name. The next run preserves any nonempty regular file. This occurs before pending-operation.json is saved.

Use the accounts and ledger fixture in TargetEffectTests. Begin each case with accounts installed and ledger initialized. For the ENOSPC cases, the driver wrote and flushed the stated prefix of the generated value in ledger/credentials/api-secret/value, then raised errno 28. A new process retried with the fault removed. Only lengths and comparison outcomes were recorded.

| Failure in first process | Observed on retry |
| --- | --- |
| Exit immediately after creating the file | Empty source refused |
| ENOSPC after 0 of 32 characters | Empty source refused |
| ENOSPC after 3 of 32 | Exit 0. The same three characters remained on disk and appeared in the rendered YAML |
| ENOSPC after 32 of 32 | Exit 0 with the complete value preserved |

**Change and regression.** A failed generation must never publish a fragment. Write and sync a private temporary file on the same filesystem, outside imported credential paths. Publish without replacing an existing file and sync the directory. Test both sides of publication and preserve legitimate operator-supplied values regardless of length. Never automatically rotate a possibly active credential.

## F2 · High · A partial shared network file blocks installation

[deployment/deploy.py lines 987–996](../../../deployment/deploy.py#L987-L996) and lines 1045–1053. Start accounts with an empty Quadlet directory. Exit after opening myproduct.network for writing, or write four characters and raise ENOSPC. Both left pending work and component metadata without a completed installation. Two fresh retries for each case failed with “Existing shared network differs from the bundle” after the fault was removed.

**Change and regression.** Publish the first complete, synchronized network file in mode 0644 without replacing a pre-existing one. Test interruption before and after publication and preserve refusal of a genuinely different shared file. The operator should seek local inspection before touching a shared network.

## F3 · Medium · Losing a completed environment record can drop overrides

[deployment/registrations.py lines 533–558](../../../deployment/registrations.py#L533-L558), deployment/deploy.py lines 1195–1212, 1349–1360 and 1431–1505, tools/runtime.py lines 394–457, 745–763 and 802–815. A completed marker can survive loss of the environment record. The operator's prod1.yaml stayed in place. The fixture's default Logging__Level was Information and prod1 selected Debug.

| Starting state and request | Observation |
| --- | --- |
| After service checks, before publishing the first environment record, repeat with --environment prod1 | Debug retained |
| Same point, omit the flag | Exit 0, Information, pending cleared |
| After publishing environment/accounts.json but before installed/accounts, omit the flag | Refused, Debug retained |
| Completed installation and valid record, run myproduct accounts | Refused with the prod1 remedy |
| Completed installation, remove only environment/accounts.json, run myproduct accounts | Completed with Information replacing Debug |

The last row is F3. An incomplete restore can produce this state. The explicit component request was exercised through runtime and the release code. Automatic selection can skip a completed component.

**Change and regression.** If an installed marker exists but its environment record is missing, stop a planned plain reinstall before changing state and explain recovery. Distinguish pending removal and valid records with an empty effect. Test a missing record, a missing directory, invalid JSON and a valid empty effect.

**B1 · Documented limit.** The first two rows correspond to [manual step 7](../../../docs/PRODUCTION-INSTALL.md#L283-L291). Pending work identifies the delivery but omits the requested environment. Repeat exactly the same command. Consider storing just the name in pending work and refusing a different or missing name on resume. No file contents or credentials are required.

## What survives a new process

| Boundary | Observation |
| --- | --- |
| RPM and host settings | tools/admin.py lines 600–705 selects tools first. The next process rereads inventory. Port 8443 survived. Host preparation and deployment/layout.py lines 53–133 use temporary files for publication |
| Configuration | deployment/deploy.py lines 123–140. A failed fsync left no final config.yaml. Exit after linking left the complete file and a second .partial link. The link count remained two after a successful retry |
| Delivered credentials | tools/admin.py lines 1406–1407 and tools/runtime.py lines 567–614. Exit before and after replacement retained the source until verification. Retry and repeat preserved bytes and 0600. See 110.2 F3 and F4 for separate path and name issues |
| Generated credentials | Missing credentials used by an installed ledger were refused with and without installed YAML. No replacement was generated. PFX publication has a separate private staging step at deployment/certificates.py lines 151–204 |
| Images and metadata | Pending follows image verification, then metadata. deployment/registrations.py lines 708–728 and deployment/deploy.py lines 1134–1151 synchronize temporary files and directories. Retry succeeded after injected fsync failures on pending, metadata, environment and installed records |
| Registrations and services | Owner work is recorded before registration changes. Restart and health confirmation precede acknowledgement. Direct archive, YAML and unit writes can leave unfinished files between attempts. Live boot behavior needs a host |
| Completion | Environment record, installed version and build, old uninstall record removal, then pending removal. An older installed marker alone cannot establish upgrade completion |
| Uninstall | deployment/deploy.py lines 1700–1826 and tools/runtime.py lines 896–1020 persist plan, deletion choice and stop state. The uninstall record precedes removal of the installed marker. Changing --delete-data was refused. Runtime stopped a service made active again in a simulated reboot |
| Package removal | tools/admin.py lines 838–889 and 1124–1176 recheck inventory and uninstall state. Pending uninstall blocked removal. Retry handled both sides of simulated erase |

A process exit cannot prove power-loss durability. In particular, reading back a renamed credential before source deletion does not measure directory persistence during power loss. No such loss was observed.

## Interruption matrix

One os._exit(99) per run, followed by a fresh interpreter reading the same files. The driver was patched in a disposable copy. These cases are separate from the short writes, changed arguments and package tests.

| Scenario | Points | Outcome |
| --- | ---: | --- |
| First accounts install with prod1 | 9 | Contents and modes matched an uninterrupted run |
| app1 route and client certificate update | 14 | All resumed with protected files and volume list retained |
| Uninstall keeping data | 14 | 13 resumed, one already complete |
| Return after uninstall | 16 | All completed and cleared the old uninstall record |
| Uninstall deleting data | 14 | 13 resumed, one already complete. Only app1-data and app1-session disappeared from the simulated volume list |

Of 67 interruptions, 65 finished on retry. In the other two, removal of pending work had already completed the uninstall. The direct deploy call returned “Component app1 is not installed”. Final state was correct. Checks covered configuration, credentials, CA material and app2 contents and modes. The simulated volume list retained app2-data. A local data sentinel is weaker evidence than reading a stored row from a running database.

## Historical upgrade and content conflict

The baseline was [d1d2258, tools 0.3.24](https://github.com/gunstein/podman_offline/commit/d1d2258f10e73444352de7691cd051ec8bc4c37c). Build inputs were checked against Git objects. Both generations used the synthetic cedar/worker product. Real RPMs were built and extracted using rpm2cpio and cpio. Different packaged admin.py implementations executed the two sides of the upgrade. The package database, dnf, service checks and image archive were simulated. These are locally built fixtures.

1. The old admin installed worker 1.2.3 build 1. Its historical deployment code initialized and installed it. The test seeded data and credential files for worker and a separate component.
2. Different content with the same version and build was refused before a transaction. Tools alone upgraded to 0.3.25. A new interpreter resumed the captured restart arguments and saved inventory. Another run performed no transaction. The content conflict remained.
3. A stop after recording worker's uninstall blocked --remove until uninstall finished. The conflicting RPM still blocked replacement.
4. The first removal process stopped after authorization and before simulated dnf. The second stopped after the package guard consumed authorization and the simulated database changed. The fixture adapts the guard's run directory and owner ID. A new process confirmed zero releases with tools retained.
5. In the isolated conflict scenario the replacement installed and survived a stop after installed/worker. Data, credentials, file modes and port remained unchanged. For actual deliveries change the build or version and follow the supplier approval requirement in manual step 9.
6. In a separate historical run, worker 1.2.3 build 2 was installed beside build 1. Stops after metadata and environment publication kept the build 1 marker with build 2 pending. A stop after the marker left build 2 pending. All three retries completed build 2 with protected files intact.

### SHA-256 of the original test artifacts

| RPM and variant | SHA-256 |
| --- | --- |
| cedar-tools-0.3.24-1.noarch.rpm | `9d075a71540f341d2d2ae7a1ee6e744e6b646183e221394b85dc1cccbea8a8f5` |
| cedar-tools-0.3.25-1.noarch.rpm | `6bb771a3ecd7ff2473e91a7e4a08870cf6523859b9df3ac5978fe6c12864b76c` |
| cedar-worker-1.2.3-1-1.2.3-1.noarch.rpm, historical | `e454a85e942257a798450934331558111dd5137e699cf7375fce4435a28ac5b7` |
| Same package name, conflicting content | `ef18219eb552c2ef9f47ec754dd5a3c21c59ce922dba49dd8f73458d8bddad13` |
| cedar-worker-1.2.3-2-1.2.3-2.noarch.rpm | `ee76eebfdd344eb0691479cb8c34d492339d1a588c98b713fe0a2e9a05065087` |

## Evidence and replay

Debian 13, Python 3.12.16, PyYAML 6.0.3, RPM 4.20.1. The original product groups passed 310, 55 and 56 tests respectively, 421 total. Local acceptance harness tests passed 460 of 461. The one skip required local Podman. RuntimeUninstallTests.test_a_service_started_by_a_reboot_is_stopped_before_its_files_go simulated a reboot. ENOSPC was injected selectively. No live security settings were changed.

```bash
PYTHONPATH=tests python3 -B -m unittest \
  platform_tests.test_retry platform_tests.test_admin platform_tests.test_runtime \
  platform_tests.test_rpms platform_tests.test_install_environment \
  platform_tests.test_install_failures platform_tests.test_environment_components \
  platform_tests.test_registration_removal platform_tests.test_database_preflight \
  platform_tests.test_status demo_tests.test_retry_demo
PYTHONPATH=tests python3 -B -m unittest \
  platform_tests.test_layout platform_tests.test_signing_certificate \
  platform_tests.test_certificates demo_tests.test_credential_delivery \
  demo_tests.test_certificates_demo
PYTHONPATH=tests python3 -B -m unittest \
  platform_tests.test_api_registrations platform_tests.test_secret_digests \
  platform_tests.test_secret_keys platform_tests.test_secret_templates
python3 -B -m unittest discover -s acceptance -p 'test_*.py'
git diff --check
git status --short
```

The archived replay covers the matrix, fault cases and historical package sequence. Use a disposable Linux checkout as a regular user with Python 3.12, project test dependencies, Bash, patch, Git and tar. For history, the old commit must be available locally along with rpm, rpmbuild, rpm2cpio and cpio. No network or administrator rights are needed during replay. The script uses an isolated temporary directory. The package hashes above identify the original run and will vary with build timestamps.

```sh
bash reviews/110/110.3/replay.sh
bash reviews/110/110.3/replay.sh history
```

**Understandability and procedure.** Pending work, per-owner acknowledgements and final markers make recovery traceable. The inconsistent point is when file existence is authoritative. Reuse safe publication for the two direct writes. No product complexity was added. Static review of manual steps 3, 6, 7, 9 and troubleshooting found the first blocker at F2. F1 can instead appear successful. Step 9 distinguishes uninstall from RPM removal.

**Outstanding.** A person with limited Linux experience has yet to try recovery unassisted. Repeat the Platform conflict and both data choices from separate snapshots on OL9 with real offline dnf, enforcing SELinux and fapolicyd, audit, Podman, systemd, constrained disk space and a physical reboot. Verify HTTPS, a database row, credential fingerprints, sibling health and a running older release through the tools upgrade.
