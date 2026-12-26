# 110.4 · Can the tests detect a broken release?

26 December 2026 · [Reviewed revision 1393db2](https://github.com/gunstein/podman_offline/commit/1393db291407bc39750364a06b6dba5caa33107a) · tools 0.3.25 · [Test matrix](matrix.csv) · [Independent observations](observations.csv)

**The HTTPS checks can accept the wrong Help release.** With 0.4.14 requested, two checks accepted 0.4.140. All three accepted 0.4.14-rc.1. The tests also missed a change that let the persistence check skip the second user entirely.

Out of **16 deliberate defects**, targeted tests caught **10** and missed **6**. All six missed cases also passed the full local harness with its usual Podman skip, each in a separate checkout. Two additional controls failed for reasons unrelated to a defect. This sample is deliberately selected and gives no overall coverage percentage.

## Findings

### F1 · High · Wrong Help release can receive PASS

[acceptance/remote.sh lines 2808–2812](../../../acceptance/remote.sh#L2808-L2812), [4165–4175](../../../acceptance/remote.sh#L4165-L4175) and [4390–4394](../../../acceptance/remote.sh#L4390-L4394). An upgrade or boot check must prove that the requested release answers. The first two actions search for a substring. The third checks a word boundary, which still matches before a hyphen. The original shell actions were executed locally with their normal harness stubs and controlled response bodies.

| Served when 0.4.14 was requested | help-content | rpm-upgrade-check | rpm-start-recovered |
| --- | --- | --- | --- |
| 0.4.14 | PASS | PASS | PASS |
| 0.4.13 | Rejected | Rejected | Rejected |
| 0.4.140 | **PASS** | **PASS** | Rejected |
| 0.4.14-rc.1 | **PASS** | **PASS** | **PASS** |
| Transport failure | Rejected | Rejected | Rejected |
| Simulated HTTP 500 with expected marker | Rejected | **PASS** | Rejected |

The last row models curl's --fail behavior. The upgrade action omits that option. It is a command-argument test with a stub, not an actual server response. The other rows exercise the actual shell comparisons. No earlier lab run is known to have served a wrong page.

**Why existing tests miss it.** [test_manual_run.py lines 1308–1317](../../../acceptance/test_manual_run.py#L1308-L1317) uses an unrelated string as its negative case. A1 rejected an older version. A2 passed with a longer patch number. A7 caught removing the manual scenario check, but A3 removed the other scenario's comparison without failing a test. In A4 the controller transferred 0.3.2 yet requested 0.0.1 for verification. The ordering test checks the action name and transfer, but misses the verification argument at [acceptance.py line 834](../../../acceptance/acceptance.py#L834). A4 demonstrates a wiring gap. An actual run could stop on that wrong expectation.

**Proposed change.** Require successful HTTP status and exactly one complete release marker, including its HTML terminator, in each action. Compare against the version sent to the transfer step. Test correct, old, prefix, prerelease, mixed-marker and error responses. Assert the build, transfer, install and verification arguments against the scenario input before retirement. Related work includes 108 and the manual acceptance scenario in 69.

### F2 · Medium · An incomplete marker file can skip persistence checks

[acceptance/markers.py lines 20–49](../../../acceptance/markers.py#L20-L49) creates entries for Alice and Bob, then checks only the entries it reads back. The caller at [remote.sh lines 3516–3520](../../../acceptance/remote.sh#L3516-L3520) relies on exit status. With ordinary Python, valid two-user data passed and missing rows or another user's row failed. A valid JSON object containing only Alice passed with one read. An empty object passed with zero reads and zero PASS lines. The previously saved values also passed when the requested run ID changed. The harness normally isolates runs by directory, which reduces the stale-file risk.

A5 separately changed the checker to inspect only its first entry. All local harness tests passed. With an intact two-user file and Bob's row missing, the original checker rejected the response after two reads. A5 accepted it after one. Under optimized Python missing and cross-user rows also passed, confirming [110.1 F1](../110.1/README.md#f1--medium--optimized-python-skips-the-checks-behind-pass). The incomplete-file result requires no optimization.

**Proposed change.** Require exactly the two scenario users and validate each saved title against the requested run and application path. Fail explicitly for missing, wrong or cross-user rows. Exercise the real checker with mocked API calls, including an intact file where only Bob fails. Require both reads before accepting a successful result. This matters for the retention checks in 108.

### F3 · Medium · A link test does not exercise a foreign owner

[scripts/prepare-host.sh line 250](../../../scripts/prepare-host.sh#L250) checks the owner of a real directory. The “foreign” case in [test_prepare_host.py lines 188–207](../../../tests/platform_tests/test_prepare_host.py#L188-L207) makes state a symlink. The link check rejects it even with the owner comparison removed. P1 passed all 26 tests in that module, all 40 across both host modules and the local acceptance harness. The separate account-level test in test_prepare_home.py line 113 checks a different function.

An independent fixture used a regular directory and supplied a different numeric owner for that directory's stat call only. Production code refused before requesting a mode change. P1 continued to a stubbed chmod. No real ownership was changed. This is a missing regression check. The original product passed the independent control.

**Proposed change.** Keep the link case. Add a separate wrong-owner case on ordinary directories for state, incoming, config and storage. Check refusal before any chown or chmod and verify the fixture is unchanged. Include a correct-owner control. Related items 104 and 105.

### F4 · Low · Host tests miss an omitted linger request

P9 omitted [prepare-host.sh line 343](../../../scripts/prepare-host.sh#L343). Both host modules and the local harness stayed green. The loginctl stub in test_prepare_host.py line 258 prints calls. An independent check saw exactly the expected account in the original output and no enable-linger in P9. A running manager may still appear healthy during the login.

**Proposed change.** Require the exact loginctl request on fresh and repeated preparation. The lab action at remote.sh lines 4084–4085 already reads effective Linger. Retain that check and observe startup after reboot without a runtime login. Local evidence cannot establish actual boot behavior.

### F5 · Low · A contradictory pending status can pass the manual check

[manual_run.py line 423](../../../acceptance/manual_run.py#L423) accepts the presence of “Pending: none”. The valid status fixture passed. Adding “Pending: install help” alongside the good line before the final PASS also passed. The existing case at test_manual_run.py lines 277–310 replaces the good line. This was synthetic contradictory output. No product command was seen emitting both lines.

**Proposed change.** Require exactly one pending line with the expected value. Test missing, replaced and duplicate lines, including conflicting values in either order.

### F6 · Low · A source spelling test rejects an equivalent build

A8 changed only the expression that assembles the same HTML marker. The build behavior test in [test_release_builders.py line 162](../../../acceptance/test_release_builders.py#L162) passed with the expected 9.9.9 marker. [test_components.py line 278](../../../acceptance/test_components.py#L278) failed because it searches for the original Python source spelling.

**Proposed change.** Keep the test of generated content. Replace the spelling check with an assertion about the release value supplied to the guest action. A different expression producing identical output must pass. A different delivered value must fail.

## Prior findings and failure reasons

**P8 confirms [110.2 F1](../110.2/README.md#f1--high--refusing-a-systemd-drop-in-prints-its-contents).** Suppressing the unexpected setting in the diagnostic preserved refusal, file contents and zero service calls. The existing test at test_prepare_host.py line 405 failed solely because the private line disappeared. Reverse that expectation. It is excluded from the defect count.

**A6 and the journal control revisit [110.2 F2](../110.2/README.md#f2--medium--journal-text-reaches-evidence-before-validation).** Removing the required admin completion check failed the missing-result case. An unrelated subject with a valid start suffix still passed the unmodified validator. Replaying the earlier 21 host observations reproduced the saved-log and evidence behavior. The test at test_manual_run.py lines 425–461 checks exception text. Inspect the step log and EVIDENCE.md as well. These two prior findings are counted in 110.2 only.

| Change | What made the targeted check fail |
| --- | --- |
| P2 ignore failed host preparation | AdminInstallTests expected exit 1, received 0. This assertion fired before the host.conf check |
| P3 remove Restart | The boot test required the final Restart=on-failure setting |
| P4 omit XDG_DATA_HOME | The fresh drop-in test compared actual file text against independent paths. The manager stub supplies both values regardless of text |
| P5 ignore a failed unit query reporting active | StatusTests expected exit 1 for inconsistent output and exit status |
| P6 report descriptor as completed | Three methods distinguished missing or invalid markers and a newer recorded version from completed state |
| P7 query the wrong database volume | Three methods checked orders-data explicitly or populated only that volume. Querying other-data broke the command expectation and two refusals |
| P10 ignore final relabel failure | A simulated third command failure returned success instead of stopping before later actions |
| A1, A6, A7 | Old Help body, missing journal completion and removed manual release comparison were detected by the intended negative cases |

[The matrix](matrix.csv) records all selectors, counts, return codes and failing method names. A failure only proves the assertion actually reached. The [observations](observations.csv) include both expected good cases and flawed cases, with independent checks of calls or state.

## Reproduction and evidence limits

The source revision is pinned in [mutations.py](mutations.py). Each change was applied separately in a disposable checkout and restored. The original selection passed before comparison. The [observation script](observations.py) runs the actual checks against local stubs and compares A3–A5 with an unmodified checkout. Run in the foreground from the archive branch root on Linux as a regular user with Git, Python 3.12, PyYAML, requests, RPM tools and the project's local test dependencies. Only the last command intentionally uses optimized Python.

```sh
python3 -B reviews/110/110.4/mutations.py
python3 -B reviews/110/110.4/mutations.py --host P1 P9
python3 -B reviews/110/110.4/mutations.py --harness P1 P9 A2 A3 A4 A5
PYTHONPATH=.:tests:acceptance python3 -B reviews/110/110.4/observations.py
PYTHONPATH=.:tests:acceptance python3 -B -O reviews/110/110.4/observations.py
```

The first script reports exit status, test count, skips and failing methods for each selection. Expected test failures are observations. The two observation commands together produce the CSV, with the header printed once. The broader comparisons were run in separate copies against the same baseline. Run the original baseline from a clean checkout of the reviewed commit.

```sh
PYTHONPATH=.:tests python3 -B -m unittest platform_tests.test_prepare_host \
  platform_tests.test_database_preflight platform_tests.test_status \
  platform_tests.test_admin platform_tests.test_retry platform_tests.test_install_failures
python3 -B -m unittest discover -s acceptance -p 'test_*.py'
```

- **Product.** All 180 selected tests passed on unmodified code. The two host modules passed 40 of 40 on the original, P1 and P9. These sets overlap.
- **Harness.** The clean foreground run and each of the six missed cases ran 461 tests. Each passed 460 and skipped the local Podman test. Two preliminary background attempts stalled during an interrupt scenario and were stopped. They are excluded. The foreground runs completed.
- **Lab.** The [ten subsequent VM runs](lab.md) exercised the unmodified source. Nine received CLEAN PASS. The strict RPM run passed its recovery checks and failed the final audit. The deliberate defects were only tested locally. Independent checks of the HTTP status and exact release, file ownership and both users' preserved data remain open.
- **Understandability.** For an operator verifying an upgrade, PASS must identify the exact running release. For a developer changing the builder, comparing the served marker with the transferred version is simpler than inspecting Python source. Product and harness files were left unchanged. The extra scripts are confined to this review and add no deployment steps or server dependencies.
- **Procedure.** A targeted static walkthrough followed the upgrade and reboot checks and the request for support evidence. The first misleading result is the wrong release accepted by the HTTPS check. No full manual execution or unassisted human trial took place.
