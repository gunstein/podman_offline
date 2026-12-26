# 110.6 · Priorities for the next fixes

26 December 2026 · [Source 1393db2](https://github.com/gunstein/podman_offline/commit/1393db291407bc39750364a06b6dba5caa33107a) · tools 0.3.25 · [Review archive](../README.md) · [Backlog 110.6](../../../BACKLOG.md#1106-report-and-prioritize-findings)

**Start 110.7 by removing private settings from the host preparation error.** The [support instructions](../../../docs/PRODUCTION-INSTALL.md#L539-L551) tell operators to share error lines, and a current test requires the disclosure. Until corrected, report the step, file path and kind of mismatch. Keep raw output and evidence local.

Next, protect the first writes of generated secrets and shared networks in separate changes. Fix the Help release comparison before using HTTPS results to approve an upgrade. A passing scenario today can still accept the wrong page.

| Where the problem occurs | High | Medium | Low | Total |
| --- | ---: | ---: | ---: | ---: |
| Product and operator commands | 3 | 5 | 3 | 11 |
| Acceptance and smoke checks | 1 | 3 | 1 | 5 |
| Automated test coverage and portability | 0 | 2 | 3 | 5 |
| **Distinct findings** | **4** | **10** | **7** | **21** |

The order below is a recommendation within 110.7. Severity follows the original reviews. Within each level, prioritize exposure, silent corruption, blocked recovery and misleading release evidence. Each linked ID leads to its evidence. All observations are local unless the lab is named. A changed copy demonstrates a test gap only. The proposed changes and regression cases are outstanding.

Jump to [high](#high), [medium](#medium), [low](#low), [implementation guidance](#how-to-use-this-list-in-1107), [evidence](#evidence-by-scope) or [outstanding work](#limits-and-existing-work).

## High

### 1. Keep private settings out of refusals · [110.2 F1](../110.2/README.md#f1--high--refusing-a-systemd-drop-in-prints-its-contents)

**Product.** [prepare-host.sh](../../../scripts/prepare-host.sh#L18-L31) should preserve an unexpected systemd drop-in and explain the refusal safely. Both file types were preserved, but stderr included the unexpected value. Admin forwarded it. The action logger did not contain it.

**Fix and test.** Discard unmatched text, distinguish a read failure from a mismatch and name the path and local remedy only. Correct the support advice. Reverse the [current assertion](../../../tests/platform_tests/test_prepare_host.py#L400-L416). With a synthetic marker in either drop-in, require refusal, unchanged bytes, no subsequent service call and no marker in output, journal or saved evidence. Include valid existing subsets and read errors. Related to [74](../../../BACKLOG.md#74-one-operator-message-convention-and-python-logging) and [111](../../../BACKLOG.md#111-fapolicyd-can-deny-a-user-manager-at-boot).

### 2. Prevent incomplete generated secrets · [110.3 F1](../110.3/README.md#f1--high--a-generated-secret-can-be-published-incomplete)

**Product.** [generate_secrets](../../../deployment/render.py#L1043-L1080) writes at the final name before pending work exists. After simulated disk exhaustion, a fresh process accepted 3 of 32 characters and rendered those same three. An empty file instead blocked retry. Only a complete new value should become authoritative.

**Fix and test.** Stage privately on the same filesystem outside imported credential paths. Sync, publish without replacing an existing value, then sync the directory. Interrupt before and after publication and inject empty, partial and complete writes. Retry in a new process. Compare the source and rendered bytes privately and require that existing supplied values survive. Length alone cannot distinguish a fragment from a legitimate value. Never rotate automatically. Coordinate with [45b](../../../BACKLOG.md#45b-provision-credentials-on-the-target). Item [47](../../../BACKLOG.md#47-refuse-unsafe-permissions-on-retained-generated-secrets) concerns retained permissions.

### 3. Let a first network write recover · [110.3 F2](../110.3/README.md#f2--high--a-partial-shared-network-file-blocks-installation)

**Product.** [First write](../../../deployment/deploy.py#L1037-L1053) and [comparison](../../../deployment/deploy.py#L987-L996). Opening the final Quadlet network file and exiting, or failing after four characters, left pending work. Two fresh retries in each case refused the existing file. An interrupted first creation should be recoverable without overwriting a different shared network.

**Fix and test.** Publish the complete synchronized file at mode 0644 without replacement. Repeat both failures and interrupt immediately after publication. Require successful retry, unchanged sibling state and continued refusal of a genuine conflict. Do not advise operators to remove a shared network automatically. Reuse the publication logic from rank 2 only if both callers can retain their own mode and conflict rules. Related to [13](../../../BACKLOG.md#13-retry-safe-install-and-uninstall) and [108.4](../../../BACKLOG.md#1084-follow-each-refusal-through-recovery).

### 4. Verify the exact release served over HTTPS · [110.4 F1](../110.4/README.md#f1--high--wrong-help-release-can-receive-pass)

**Acceptance.** In [help-content](../../../acceptance/remote.sh#L2808-L2812), [rpm-upgrade-check](../../../acceptance/remote.sh#L4165-L4175) and [rpm-start-recovered](../../../acceptance/remote.sh#L4390-L4394), requesting 0.4.14 accepted 0.4.14-rc.1. The first two also accepted 0.4.140. The upgrade action accepted a simulated HTTP 500 with the expected text. A wrong installed release could receive PASS.

**Fix and test.** Require a successful HTTP response and exactly one complete marker equal to the transferred version. Assert the [controller argument](../../../acceptance/acceptance.py#L834) independently through build, transfer, install and verification. Test exact, old, longer, prerelease, mixed, transport and HTTP error cases. Verify over the real proxy before retirement and after reboot. The HTTP error case used a curl stub. No supplied run is known to have served a wrong release. Related to [69](../../../BACKLOG.md#69-paper-first-installation-for-closed-networks) and [108.2](../../../BACKLOG.md#1082-upgrade-from-real-historical-deliveries).

## Medium

### 5. Keep unvalidated journal text out of evidence · [110.2 F2](../110.2/README.md#f2--medium--journal-text-reaches-evidence-before-validation)

**Acceptance.** [Step capture](../../../acceptance/manual_run.py#L266-L282) precedes [journal validation](../../../acceptance/manual_run.py#L506-L528). An unknown line reached the step log and EVIDENCE.md even on refusal. An unknown subject with a valid suffix passed. This was separate synthetic input from the host refusal at rank 1.

**Fix and test.** Validate in memory and retain only recognized subjects, actions and results. Test good, unknown and incomplete input through reporting. Search streams, warnings and every output file for synthetic markers, including one never registered for masking. Preserve the original failure status. Related to [69](../../../BACKLOG.md#69-paper-first-installation-for-closed-networks) and [74](../../../BACKLOG.md#74-one-operator-message-convention-and-python-logging).

### 6. Prevent optimized interpreters from skipping checks · [110.1 F1](../110.1/README.md#f1--medium--optimized-python-skips-the-checks-behind-pass)

**Acceptance.** Under optimized Python, [markers](../../../acceptance/markers.py#L41-L49) and [smoke checks](../../../dev/smoke-test.py#L66-L97) could print PASS with missing or cross-user data or wrong responses. The assertions disappeared.

**Fix and test.** Use explicit failures for required checks and keep actions outside assertions. Refuse unsupported optimization before requests in shared smoke code. In fresh ordinary and optimized interpreters, require no false PASS on the negative fixtures and correct behavior on ordinary valid data. Check the interpreter executing each probe, including guests. Related to [78](../../../BACKLOG.md#78-keep-the-acceptance-harness-in-step-with-the-product) and [108](../../../BACKLOG.md#108-test-upgrades-and-recovery-on-existing-installations).

### 7. Prove both users retained their own data · [110.4 F2](../110.4/README.md#f2--medium--an-incomplete-marker-file-can-skip-persistence-checks)

**Acceptance.** With ordinary Python the [marker reader](../../../acceptance/markers.py#L20-L49) accepted an empty object with zero reads, a one-user file with one read and stale titles from another run. A successful exit therefore cannot establish two-user persistence.

**Fix and test.** Derive both expected users, run and application from scenario inputs. Require exactly those entries and both reads. Test empty, partial, stale and cross-user cases plus an intact file missing only Bob's server row. Keep normal and optimized cases separate from rank 6. Reuse for 108.2 and 108.5.

### 8. Protect applied environment settings after an incomplete restore · [110.3 F3](../110.3/README.md#f3--medium--losing-a-completed-environment-record-can-drop-overrides)

**Product.** [Completion](../../../deployment/deploy.py#L1195-L1212) records environment effects before the installed marker. When the marker remained but the effect record was removed, a named plain reinstall silently replaced Debug with Information despite the original environment file still existing. With the record present the same request stopped.

**Fix and test.** Before a planned plain reinstall, distinguish a missing required record from a valid empty effect. Check both [runtime planning](../../../tools/runtime.py#L745-L763) and [release validation](../../../deployment/deploy.py#L1431-L1506). Test missing file, missing directory, invalid JSON, empty effect, pending removal and unchanged repeat. Check historical starting states before defining recovery advice. Related to [85](../../../BACKLOG.md#85-select-the-components-of-a-target-environment) and [108.1](../../../BACKLOG.md#1081-map-starting-states-to-tests). The first-install limit below is separate.

### 9. Validate the entire credential path · [110.2 F3](../110.2/README.md#f3--medium--runtime-checks-the-final-credential-more-thoroughly-than-its-parents)

**Product.** [Runtime handoff](../../../tools/runtime.py#L538-L617) refused final file links. A linked destination parent redirected a synthetic copy and verification, after which the source was removed. A linked incoming component could be skipped. This was confined to the runtime account.

**Fix and test.** Validate both paths through held directories with no-follow operations, following the admin handoff pattern. Distinguish absence from an invalid entry. Test each level on both sides. Require source retention, untouched controls and no installation on refusal. Test ordinary transfer and repeat. Related to [106](../../../BACKLOG.md#106-one-installation-command-per-role) and [45b](../../../BACKLOG.md#45b-provision-credentials-on-the-target).

### 10. Stop when the ACL cannot be read · [110.2 F5](../110.2/README.md#f5--medium--an-acl-read-failure-is-treated-as-an-empty-result)

**Product.** [Host preparation](../../../scripts/prepare-host.sh#L235-L269) treated a failed getfacl call with empty output as a successful empty result and reached simulated ownership changes. Only a successful inspection should authorize continuation.

**Fix and test.** Check status before output. In HostBoundaryTests.run_root_block compare success with no extra ACL, a present ACL and failed lookup. The latter two must stop before chown or chmod. Keep later runtime checks. Related to [104](../../../BACKLOG.md#104-install-and-run-correctly-under-a-strict-umask) and [105](../../../BACKLOG.md#105-write-root-owned-host-files-without-following-a-planted-link).

### 11. Agree on complete uninstall records · [110.5 F1](../110.5/README.md#f1--medium--two-interpretations-of-an-uninstall-record)

**Product.** After deliberately truncating the recorded build 12, a fresh [uninstall retry](../../../deployment/deploy.py#L1803-L1827) returned build 1 and cleared pending work. The [tools](../../../tools/runtime.py#L214-L231) rejected the same bytes, which can block subsequent removal. Protected fixture data survived.

**Fix and test.** Read once in [catalog](../../../deployment/catalog.py#L1087-L1109) and require the writer's exact framing, including the last LF. Preserve the single LF for an unknown delivery. Drive both readers from a literal byte table including truncated builds and CRLF. On corruption, keep pending work and RPMs. Recheck retry after the installed marker is gone. Related to [107](../../../BACKLOG.md#107-remove-a-component-and-all-its-release-rpms) and [108.4](../../../BACKLOG.md#1084-follow-each-refusal-through-recovery).

### 12. Reserve temporary names consistently · [110.2 F4](../110.2/README.md#f4--medium--a-delivered-partial-name-causes-a-permanent-retry-loop)

**Product.** [Admin](../../../tools/admin.py#L1283-L1325) accepted a regular credential plus a .partial name twice. [Runtime](../../../tools/runtime.py#L538-L555) interpreted the latter as an interrupted transfer twice. Repeating the unchanged delivery cannot succeed.

**Fix and test.** Reject the reserved suffix on incoming files and directories during validation before copying any credentials. Distinguish an invalid delivery from a genuinely interrupted transfer in the remedy. Check a mixed tree leaves no new files, then retry with a corrected delivery. Related to [106](../../../BACKLOG.md#106-one-installation-command-per-role) and [108.4](../../../BACKLOG.md#1084-follow-each-refusal-through-recovery).

### 13. Test actual ownership separately from links · [110.4 F3](../110.4/README.md#f3--medium--a-link-test-does-not-exercise-a-foreign-owner)

**Tests.** The [foreign-owner fixture](../../../tests/platform_tests/test_prepare_host.py#L188-L207) creates a link. Removing the [owner comparison](../../../scripts/prepare-host.sh#L250) escaped the tests. The original code correctly rejected a simulated foreign owner on a real directory.

**Fix and test.** Retain the link case. Vary only the owner reported for ordinary state, incoming, config and storage directories. Require rejection before mode or owner changes and a correct-owner control. Confirm the omission now fails for the intended reason. Related to [104](../../../BACKLOG.md#104-install-and-run-correctly-under-a-strict-umask) and [105](../../../BACKLOG.md#105-write-root-owned-host-files-without-following-a-planted-link).

### 14. Restore the documented Python test minimum · [110.1 F2](../110.1/README.md#f2--medium--test-helpers-break-the-documented-python-36-minimum)

**Tests.** [OpenSSL](../../../tests/platform_tests/test_signing_certificate.py#L25), [rpm_query](../../../tests/platform_tests/test_rpms.py#L30) and [FakeReleases.uninstall](../../../tests/platform_tests/test_runtime.py#L113) raised TypeError on Python 3.6.15. All three passed on 3.12.16. This prevents offline verification at the documented minimum.

**Fix and test.** Use explicit pipes, universal_newlines where needed, and catch only FileNotFoundError during unlink. Run the three cases with dependencies available on both versions. Include the [RPM guard](../../../tests/platform_tests/test_rpms.py#L162-L163), where the same API usage was found by inspection. Related to 43.

## Low

### 15. Omit invalid setting values from usage errors · [110.2 F6](../110.2/README.md#f6--low--invalid---set-input-appears-in-the-usage-error)

**Product.** [cli.setting](../../../deployment/cli.py#L41-L46) printed the whole invalid argument on stderr before audit began. Show syntax only. Test a lowercase key and missing equals sign. Require exit 2, usable guidance and no synthetic value on either stream. Keep secrets in files. Related to [73](../../../BACKLOG.md#73-parse-command-lines-with-argparse-subcommands) and [74](../../../BACKLOG.md#74-one-operator-message-convention-and-python-logging).

### 16. Reject contradictory pending status · [110.4 F5](../110.4/README.md#f5--low--a-contradictory-pending-status-can-pass-the-manual-check)

**Acceptance.** [check_runtime](../../../acceptance/manual_run.py#L423) accepted both an empty pending status and a pending install in the same synthetic output. Require exactly one pending line with the expected value. Test missing, replaced, repeated and conflicting lines in both orders. No real command was observed producing this contradiction. Related to [69](../../../BACKLOG.md#69-paper-first-installation-for-closed-networks) and [106](../../../BACKLOG.md#106-one-installation-command-per-role).

### 17. Check the request to start without login · [110.4 F4](../110.4/README.md#f4--low--host-tests-miss-an-omitted-linger-request)

**Tests.** Omitting [enable-linger](../../../scripts/prepare-host.sh#L343) escaped both host modules and the local harness. Assert the exact runtime account on fresh and repeated preparation. Repeat the omission to confirm failure. Keep the [effective state check](../../../acceptance/remote.sh#L4084-L4085) and observe a reboot before runtime login. Related to [111](../../../BACKLOG.md#111-fapolicyd-can-deny-a-user-manager-at-boot).

### 18. Describe what a refused install actually changed · [110.5 F2](../110.5/README.md#f2--low--a-refusal-claims-no-changes-after-removing-stale-state)

**Product.** [resolve_deletion](../../../tools/runtime.py#L349-L370) removed a stale deletion marker before an [environment refusal](../../../tools/runtime.py#L749-L763) claimed nothing changed. No component was installed. Keep early cleanup and narrow the message and [manual row](../../../docs/PRODUCTION-INSTALL.md#L482) to that fact. Test a refused deletion followed by the named plain install. Check marker cleanup, preserved data, correct retry command and no layout initialization. Related to [85](../../../BACKLOG.md#85-select-the-components-of-a-target-environment) and [107](../../../BACKLOG.md#107-remove-a-component-and-all-its-release-rpms).

### 19. Clean up temporary records on a handled write failure · [110.5 F3](../110.5/README.md#f3--low--a-failed-tools-write-leaves-a-private-temporary-file)

**Product.** With a simulated file sync failure, [write_record](../../../tools/runtime.py#L306-L329) preserved the old destination but left one private temporary file. Repeated failures can accumulate files. Remove only the writer's own leftover in finally. Test file and directory sync failures separately and retry in a fresh process. After replacement the new name may already be visible. Preserve it. Related to [13](../../../BACKLOG.md#13-retry-safe-install-and-uninstall) and [107](../../../BACKLOG.md#107-remove-a-component-and-all-its-release-rpms).

### 20. Isolate the wrapper test from desktop settings · [110.1 F3](../110.1/README.md#f3--low--a-wrapper-test-inherits-xdg-paths-and-expects-them-to-be-absent)

**Tests.** [The fixture](../../../tests/platform_tests/test_wrappers.py#L204-L216) inherited XDG paths while [the assertion](../../../tests/platform_tests/test_wrappers.py#L389) expected neither. The failure disappeared with both unset. Run one explicit default case and one with synthetic build paths. Confirm the build retains its paths and deployment selects its own. No production storage use was shown. Related to 43 and [64](../../../BACKLOG.md#64-support-new-rootless-installations-outside-the-login-home).

### 21. Check the generated page instead of its Python spelling · [110.4 F6](../110.4/README.md#f6--low--a-source-spelling-test-rejects-an-equivalent-build)

**Tests.** [The source assertion](../../../acceptance/test_components.py#L278) rejected an equivalent expression that passed the [generated-content test](../../../acceptance/test_release_builders.py#L162). Replace the spelling constraint with the version argument check at rank 4. The equivalent expression must pass and a different release must fail. Related to [78](../../../BACKLOG.md#78-keep-the-acceptance-harness-in-step-with-the-product).

## How to use this list in 110.7

Keep each change small. First show the named failure on its original code and a valid control. For a missing test, demonstrate that the test detects the deliberate omission and passes the unmodified behavior. Repeat after the fix and run the affected lifecycle. Retain the smallest regression that protects the decision. Update affected tools versions, release build identities, manual, contracts and evidence with the implementation.

| Decision | Evidence to obtain before relying on it |
| --- | --- |
| Sharing support material | Check ranks 1, 5 and 15 independently. An error can originate in the product, reach the harness and be saved before validation. Review all generated outputs locally. |
| Reporting upgrade success | Cover ranks 4, 6, 7 and 16 before relying on PASS for version, retained rows or pending state. A successful login or healthy service alone answers none of those questions. |
| Recovering an interrupted delivery | Exercise ranks 2, 3, 8 and 11 at the failure boundary in fresh processes. Include an existing installation with a shared network, credentials and sibling data. Verify service state after real reboot. |
| Preparing and maintaining the host | Pair ranks 10 and 13 in the host fixture, retaining separate failure causes. For ranks 9 and 12, follow one credentials-only delivery through both accounts. Confirm effective linger separately from the command in rank 17. |

### Evidence by scope

- **Static and local probes.** [1,155 diagnostics](../110.1/diagnostics.csv) include overlapping tool output. The [28 host and runtime observations](../110.2/observations.jsonl) used synthetic data. The [110.5 probes](../110.5/probes.py) compare readers, write failures and retry behavior. The archive counts the drop-in and journal observations once, even where 110.4 repeated them. Optimization and an incomplete marker file are separate defects because each can independently cause false success.
- **Product tests.** [110.5](../110.5/README.md#evidence-and-limits) recorded 960 of 966 isolated platform tests passing. Rank 20 passed separately with both XDG variables unset. Five journal tests stopped at Unix datagram socket creation with EPERM. All 75 demo tests passed. Earlier targeted runs overlap. There was no combined green product run.
- **Recovery.** [67 interruption points](../110.3/interruptions.csv) yielded 65 successful retries and two already completed uninstalls. These stops after operations did not exercise the short writes at ranks 2 and 3. [Historical tools replay](../110.3/README.md#historical-upgrade-and-content-conflict) used real 0.3.24 and 0.3.25 code and RPMs with simulated package database, host commands and images.
- **Acceptance tests.** 460 of 461 passed locally, with the opt-in Podman test skipped. The [mutation matrix](../110.4/matrix.csv) detected 10 of 16 selected defects and missed six. Two additional controls failed for unrelated reasons. [54 observations](../110.4/observations.csv) explain the comparisons. This sample gives no overall coverage rate. The narrower registration, pending and catalog work in [item 22](../../../BACKLOG.md#22-one-scoped-mutation-testing-round-for-the-riskiest-deployment-decisions) remains separate.
- **Real Podman and systemd.** [Ten reports on 1393db2](../110.4/lab.md) recorded nine CLEAN PASS runs and 901 of 902 passing steps. Strict RPM P2 remains **NOT CLEAN**. The final audit caught a boot-time denial of systemd-user-runtime-dir during the empty reboot. The runtime manager check and subsequent replacement passed. The symptom matches [111](../../../BACKLOG.md#111-fapolicyd-can-deny-a-user-manager-at-boot). The reports do not establish a precise cause, a product process denial or the cache collision discussed in 96. Retain the full audit requirement. Both RPM runs used version-labelled packages from one checkout.
- **This consolidation.** The checks for 110.6 cover traceability, source references, counts, links and the documentation diff. No runtime test or lab run was repeated for this report. None of the earlier runs verifies a future fix.

### Limits and existing work

- **Documented first-install limit.** Before the first environment record exists, pending work does not identify the requested environment. [Step 7](../../../docs/PRODUCTION-INSTALL.md#L283-L291) requires repeating the identical command. The [110.3 B1 case](../110.3/README.md#f3--medium--losing-a-completed-environment-record-can-drop-overrides) reproduced loss of overrides when the flag was omitted. This differs from rank 8, which starts with a completed installation. Discuss changing the pending format separately under 85 and 108.
- **Source-based risks.** Review the additional logout and session assertions identified in [110.1](../110.1/README.md#f1--medium--optimized-python-skips-the-checks-behind-pass) alongside rank 6. Ordinary process interruption does not establish power-loss durability. The record damage in rank 11 was injected. No ordinary write was observed producing that truncation.
- **Deployment limits.** Phase 1 relies on trusted media for unsigned RPMs under 69. Retained permissions, encryption at rest and restoring credentials belong to 47, 37 and 3. Keep the accepted 1.4.5 risk in 96 separate from this batch. Preserve SELinux, fapolicyd, audit and the separation of administrator and runtime accounts.
- **Real upgrade still needed.** Use [108.1 and 108.2](../../../BACKLOG.md#1081-map-starting-states-to-tests) for an older real tools and Platform installation on offline OL9. Verify a conflicting delivery leaves the running service intact. Follow approved replacement through uninstall, RPM removal, zero releases and reinstall. From separate snapshots check retention and explicit deletion, a stored database row, sibling service health, private credential comparisons, exact HTTPS release and reboot. The local historical replay and the same-checkout lab upgrade cover different parts.
- **Operator walkthrough.** The [static walkthrough](../110.5/README.md#operator-walkthrough--findings) found that step 8 omits the environment form when replacing credentials. Put both named command forms in that row and separate upgrade from credentials-only delivery. Also correct support advice and describe the stop at rank 3. An [unassisted trial under 68](../../../BACKLOG.md#68-human-operator-trial-on-a-fresh-vm) remains outstanding. Include interruption and credential replacement using the printed manual. Customer readiness has not been established.
- **Developer walkthrough.** [110.5](../110.5/README.md#developer-walkthrough--changing-the-environment-record) traces the source descriptor, validation, per-release effects, acknowledgements and completion. Keep the paired record-reader tests. Consider one packaged reader at the next format change, one status index per fresh report, and a separate staging helper. Defer fixture and crash/hang cleanup until the relevant behavior is protected. Keep independent expected values, offline packaging and distinct privilege boundaries. These optional simplifications do not count as defects. This report adds no runtime dependency or operator step.
