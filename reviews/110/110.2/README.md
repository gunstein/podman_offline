# 110.2 · Privileged operations and secrets

25 December 2026 · [1393db2](https://github.com/gunstein/podman_offline/commit/1393db291407bc39750364a06b6dba5caa33107a) · tools 0.3.25 · [Synthetic observations](observations.jsonl)

**Highest priority.** Host preparation correctly refused an unexpected setting in both systemd files but printed its private value. The manual asks operators to share the error. Until this is fixed, report the step, path and mismatch. Keep file contents local and review journal and acceptance excerpts before sharing.

## F1 · High · Refusing a systemd drop-in prints its contents

[scripts/prepare-host.sh lines 18–31](../../../scripts/prepare-host.sh#L18-L31) and tools/admin.py lines 622–647. The check collects unrecognized lines and inserts them into stderr. The administrator command forwards that stream. One extra Environment entry in either the user manager or runtime directory drop-in produced exit 1. Both files kept their content and no systemctl command followed. The marker appeared on stderr only. Two simulated logger records contained the action and outcome only. Ordinary and corrected files returned 0 without disclosing a marker. The first file may have been created by the time the second is refused. Packages and earlier preparation may already be in place.

**Change and regression.** Discard matching text, distinguish a read error from a match and a clean result, and name only the path and local remedy. Preserve older valid subsets. Reverse the current expectation in tests/platform_tests/test_prepare_host.py lines 400–416 that unknown content is visible. Check both file types, their bytes, return status, streams, journal and generated evidence. Update the support advice. Related items 74 and 111.

## F2 · Medium · Journal text reaches evidence before validation

[acceptance/manual_run.py lines 266–282](../../../acceptance/manual_run.py#L266-L282) and 506–528, acceptance/acceptance.py functions Run.write and Run.report. The step logs both streams before check_journal. Only pre-registered values are masked. The report normally includes the last 65 step log lines in EVIDENCE.md, even on failure.

| Simulated response | Step | Marker in step log and EVIDENCE.md |
| --- | --- | --- |
| F1 error | FAIL | Yes |
| Same error with the marker registered for masking | FAIL | No |
| Expected start and result | PASS | No |
| Valid journal plus an unknown line | FAIL | Yes |
| Unknown subject with a valid start suffix | PASS | Yes |

No marker reached REPORT.md or record.jsonl. SSH was simulated. The journal input was a separate synthetic case. The F1 logger check did not produce this line.

**Change and regression.** Validate help-journal in memory and save only known actions and outcomes. Reject arbitrary subjects and free text without passing raw streams to logs or warnings. Extend acceptance/test_manual_run.py lines 425–461 through step execution and reporting, searching every output file. The current exception-only test misses the saved text. Related items 69, 74 and 110.4.

## F3 · Medium · Runtime checks the final credential more thoroughly than its parents

[tools/runtime.py lines 538–617](../../../tools/runtime.py#L538-L617) and 780–800. Source and destination file links were refused. A linked destination parent redirected the copy into another private fixture directory. Verification read the same redirected file, removed the source and proceeded to simulated installation. A linked incoming component directory was silently skipped. All operations used the runtime account. No cross-account access or completed real installation was demonstrated.

**Change and regression.** Distinguish absence, links and invalid types. Verify every component of both paths before copying and use directory descriptors and no-follow operations as in WRITE_INCOMING. For unsafe top, intermediate or final entries expect refusal, source retention, no installation and an untouched control directory. Related item 106.

## F4 · Medium · A delivered .partial name causes a permanent retry loop

[tools/admin.py lines 1283–1325](../../../tools/admin.py#L1283-L1325) and tools/runtime.py lines 538–555. A delivery with a regular file and token.partial passed twice in admin. Runtime reported an interrupted copy both times. Removing the conflicting fixture name from both the delivery and staging area let the ordinary file move successfully.

**Change and regression.** Reserve the suffix for temporary copies and reject incoming files and directories with this suffix before writing anything. Explain whether to correct the delivery or repeat a genuinely interrupted transfer. Test a mixed delivery and verify that nothing new was copied. Related items 106 and 108.

## F5 · Medium · An ACL read failure is treated as an empty result

[scripts/prepare-host.sh lines 235–269](../../../scripts/prepare-host.sh#L235-L269) and deployment/layout.py lines 230–280. A successful empty getfacl result continued. An ACL stopped the fixture before chown. Exit 1 with empty stdout continued to simulated ownership and mode changes. Runtime checks ACL attributes separately later.

**Change and regression.** Check command status before interpreting output. Report the path and stop on read failure. Use all three responses in HostBoundaryTests.run_root_block and require no chown or chmod on an ACL or read failure. Related items 104 and 105.

## F6 · Low · Invalid --set input appears in the usage error

[deployment/cli.py lines 41–46](../../../deployment/cli.py#L41-L46). A lowercase key returned 2 and printed the full argument to stderr before audit began. A valid key followed by a simulated refusal kept the marker out of both streams and both audit calls.

**Change and regression.** Show the required syntax without echoing input. Test an invalid key and missing equals sign with a unique marker. Expect usage, code 2 and no marker. Use files for secrets. Related items 73 and 74.

## Privilege and persistence boundaries

| Step | Checks and remaining limits |
| --- | --- |
| Bootstrap and tools upgrade | Trusted medium, fixed Python invocation with -E -s -B. Unsigned packages are accepted under item 69 phase 1. The replacement process opens the medium again, so it must remain unchanged |
| Delivery | Each process opens its top directory once. The supplied top path can be a link. Links inside are refused. The private RPM copy stabilizes inspection, selection and dnf. It does not authenticate the supplier |
| Host preparation | Preflight reads OS, policy, journal, group and account information. Earlier changes to journal, account directories, IDs, labels, systemd and firewall may survive a later failure |
| Runtime directories | Root handles the protected anchor and four top directories. Descendant work and restorecon use the account UID and GID without extra groups, capabilities or privilege gain. Descriptor checks protect the CNI lock |
| Port and erase authorization | Checked regular files, exclusive temporary creation, explicit mode, file sync and replacement. host.conf is 0644 under 0755 and authorization 0600 under 0700. One admin at a time |
| Handover | Admin verifies installed component names and supplies bytes through stdin to a runtime process. It compares before writing, syncs and renames. New file mode was 0600. Identical copies survived and conflicting bytes were refused. No marker or base64 equivalent appeared in verbose output or audit |
| Retirement | Root validates a bounded runtime status report and keeps the newest release. Unreadable status retains older packages. A runtime report cannot independently prove service health |
| Explicit removal | Root selects RPMs and checks dependencies, ownership and rpm -e --test. The account checks its files, units and pods. Authorization binds package, PID and process start time. Inventory and trees are checked again after dnf |

## Evidence and reproduction

On Debian 13 with Python 3.12.16, PyYAML 6.0.3 and RPM 4.20.1, 375 of 375 selected tests passed. In the separate CLI output module, eight passed and five hit EPERM creating Unix sockets. Three blocked control flows passed with an in-memory receiver. They remain unverified with actual sockets. Local harness tests passed 460 of 461 with one Podman skip. No lab or production execution took place.

```bash
PYTHONPATH=tests python3 -B -m unittest \
  platform_tests.test_admin platform_tests.test_prepare_home \
  platform_tests.test_prepare_host platform_tests.test_runtime \
  platform_tests.test_layout platform_tests.test_rpms \
  platform_tests.test_secret_templates platform_tests.test_process_environment \
  platform_tests.test_signing_certificate platform_tests.test_secret_digests \
  platform_tests.test_environment_overrides platform_tests.test_file_sources \
  demo_tests.test_credential_delivery
PYTHONPATH=tests python3 -B -m unittest platform_tests.test_cli_output
python3 -B -m unittest discover -s acceptance -p 'test_*.py'
```

Run the [host](host_checks.py) and [runtime](runtime_checks.py) probes as an ordinary user from the root with the test dependencies and local RPM tools. The observations are one JSON object per case. A true output field means that stream or file contained the synthetic marker. Test values are generated locally.

```sh
PYTHONPATH=.:tests:acceptance python3 -B reviews/110/110.2/host_checks.py
PYTHONPATH=.:tests:acceptance python3 -B reviews/110/110.2/runtime_checks.py
```

**Understandability.** The ordinary handover is easy to follow through install_delivery, prepare_host and runtime.install. The two meanings of .partial make recovery contradictory. A static check of manual steps 3, 7 and “Asking for help” found the disclosure risk in F1. Full manual and unassisted human trials remain open. No product behavior, server dependency or operator step changed.
