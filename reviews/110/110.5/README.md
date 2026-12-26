# 110.5 · Where can we simplify installation and maintenance?

26 December 2026 · [Reviewed revision 1393db2](https://github.com/gunstein/podman_offline/commit/1393db291407bc39750364a06b6dba5caa33107a) · tools 0.3.25 · [Scope](../../../BACKLOG.md#1105-find-opportunities-to-simplify) · [Local probes](probes.py)

**Start with the uninstall record.** Two readers disagree about whether a partial build number is valid. An interrupted uninstall and a subsequent package removal can therefore give different answers about the same bytes. The simplest operator improvement is to show the environment option where the manual tells the user to replace credentials.

These are review proposals for 110.6. No product, test, packaging or manual changes have been applied. Size estimates are approximate net source lines before new regression tests. None of the proposals needs a new dependency, persistent record, host setting or command.

## Reproduced differences

### F1 · Medium · Two interpretations of an uninstall record

[Release reader](../../../deployment/catalog.py#L1087-L1109) · [Tools reader](../../../tools/runtime.py#L214-L231) · [Uninstall retry](../../../deployment/deploy.py#L1803-L1827) · [Package removal](../../../tools/removal_check.py#L52-L59)

Both writers emit a version and positive build, each terminated by LF. A single LF means the delivery is unknown. The release opens text with newline translation, reads twice and calls `splitlines()`. The tools read bytes once and require exact separators and a trailing LF.

| File bytes | Release | Tools |
| --- | --- | --- |
| Missing file when read directly | FileNotFoundError | FileNotFoundError |
| `\n` | Unknown | Unknown |
| `1.2.3\n12\n` | Build 12 | Build 12 |
| `1.2.3\n12` | Build 12 | Refused |
| `1.2.3\n1` | Build 1 | Refused |
| `1.2.3\r\n12\r\n` | Build 12 | Refused |
| Missing build or zero | Refused | Refused |

**Fresh-process reproduction.** The retry fixture represented an installed 1.2.3 build 12. A forced failure just before clearing pending work left a valid uninstall record and no installed marker. I deliberately removed the last two bytes (the 2 and LF). A second process completed `deploy.uninstall`, returned build 1 and cleared pending work. The tools refused the same bytes. Protected fixture data remained unchanged. This can give the journal a wrong build and block later removal or reinstallation. The test introduced the damage explicitly. It provides no evidence that an ordinary atomic write produced it or that a downgrade occurred.

**Smallest change.** Read the uninstall record once as bytes in the release, recognize the single LF explicitly and check the exact framing before reusing the existing version and build validation. Keep the tools' no-follow open and regular-file check. Leave installed-marker compatibility alone. About 5–10 extra lines eliminate the second read. A single table with literal byte strings should drive both readers. Include truncated build 12, CRLF, the unknown form and retry with the marker already removed. Verify that an invalid record keeps pending work and RPMs. [Removal tests](../../../tests/platform_tests/test_admin.py#L1550-L1558) cover several invalid forms. [Retry tests](../../../tests/platform_tests/test_retry.py#L351-L367) cover a missing marker. Neither test compares the two readers on these prefixes. Related to backlog 107 and 108.

### F2 · Low · A refusal claims no changes after removing stale state

[resolve_deletion](../../../tools/runtime.py#L349-L370) · [install](../../../tools/runtime.py#L726-L777) · [Manual stop table](../../../docs/PRODUCTION-INSTALL.md#L482)

With a synthetic environment record, the fake release refused an uninstall with `--delete-data` before deletion began. A subsequent named install without the environment ran only `status --json` in the release. The runtime command removed the now unsupported deletion marker, warned that data was kept, then said “nothing was changed” when it required the environment. The old marker really was gone. No component was installed and no volume was deleted.

**Smallest change.** Retain early cleanup so an abandoned choice cannot authorize later deletion. Replace the absolute claim with “no component was installed” in the refusal, manual and [message assertion](../../../tests/platform_tests/test_runtime.py#L1232-L1278). Correct the ordering comment above the port check too. Roughly neutral in size. Keep the explicit retry command and [kept-data regression](../../../tests/platform_tests/test_runtime.py#L679-L689). Add the combined failure case, checking the marker, preserved data and absence of init-layout. Moving cleanup later would require a separate safety review.

### F3 · Low · A failed tools write leaves a private temporary file

[write_record](../../../tools/runtime.py#L306-L329) · [write_install_record](../../../deployment/deploy.py#L1134-L1151) · [save_pending](../../../deployment/registrations.py#L699-L729)

Injected ENOSPC at the file fsync left the old destination intact in all three cases. Only the tools left a temporary file. Repeated failures can accumulate ignored files. Add a finally block to remove the writer's own temporary name if still present, following the release writer (about four lines). Both `accept_older` and `uninstall` benefit. Keep file sync, replacement and parent sync in order. After a directory sync error the new name may already be visible. Never roll it back automatically.

Test failure before replacement and after replacement separately, then repeat in a fresh process. Existing [older-install retry](../../../tests/platform_tests/test_runtime.py#L888) and [deletion tests](../../../tests/platform_tests/test_runtime.py#L612-L678) protect recovery decisions. The new probe checks only the first sync. A finally block cannot clean up after process death. The two release writers have different directory creation, serialization and deletion rules. Sharing across RPMs solely to save this cleanup would add more moving parts than it removes.

## Operator walkthrough · Findings

**Static AI walkthrough.** [Production manual at the reviewed revision](../../../docs/PRODUCTION-INSTALL.md#L323-L333), steps 8, 1, 3, 4, 5 and 7. Start with a prepared server, installed component, active environment prod1, trusted credentials-only medium for that component, administrator access and a separate runtime login. Assume the environment lists the component. No operator commands were executed in this walkthrough.

The first ambiguity is in the step 8 task itself. It sends the reader through step 7 and also gives `myproduct <component>` for new credentials. Step 7 requires `myproduct --environment prod1 <component>` on this server. A reader must decide whether to run both commands and which version of the example applies. The adjacent reboot row also drops the option.

Following the instructions conditionally, the administrator identifies and mounts the medium read-only, checks its contents, runs `sudo myproduct-admin /mnt` and unmounts it. The runtime user signs in directly. For an unchanged installed release, the named command with the environment takes the new credentials. After interruption repeat that exact command. Check the active and installed rows, no pending work, final PASS and the browser result. Missing prerequisites or an unfinished uninstall require their own stop-table action.

**Proposal.** Split the delivery row into upgrade and credentials-only cases. For the latter, after step 5 give the named step 7 command with both forms side by side. Refer to the step 7 form after reboot too. With a single unchanged component this removes one possible redundant invocation and a choice. Keep the full upgrade path for other changed packages. About two more table lines, no new procedure. [Admin handoff](../../../tools/admin.py#L1231-L1264) returns early for credentials only. [Runtime selection](../../../tools/runtime.py#L469-L498) forces a named install and can skip completed releases otherwise.

[The manual harness](../../../acceptance/manual_run.py#L964-L1063) tests credential pickup, interrupted upgrade and named environment use separately. The [manual parser test](../../../tests/platform_tests/test_manual.py#L38-L58) cannot establish that a reader combines them. Add one credentials-only handoff for an unchanged component with an effective override. Verify pickup, retained settings, no sibling restart and retry after interruption. Keep the 110.3 first-install limitation visible.

**Unassisted human trial · Not performed.** On a disposable host prepared as above, ask an installer with limited Linux experience to replace one component's credentials, resume an interruption and verify completion from the printed manual. Record actual commands, edits, elapsed time, waits, wrong turns and help requested. No customer-readiness claim follows from the VM runs.

## Developer walkthrough · Changing the environment record

A likely maintenance task is to tighten validation of one field in `state/environment/<component>.json`. Today the same check lives in [runtime.environment_installs](../../../tools/runtime.py#L394-L445) and [deploy.environment_records](../../../deployment/deploy.py#L1431-L1480). They both inspect the directory and every non-dot entry with lstat, require a regular file, decode JSON and validate the same three fields. The tools project affected names for a plain install. A release also needs the full records to compare effective settings.

**Previous fixes.** [4902a67](https://github.com/gunstein/podman_offline/commit/4902a67f1693ab4ad50a808587b73524e6138f8e) and [31bbd9a](https://github.com/gunstein/podman_offline/commit/31bbd9a1d81132e73f1b90d1fa79ddd0c8d4d476) reached both readers. [9c00aca](https://github.com/gunstein/podman_offline/commit/9c00acae294d1ae68a188ec70e7a9702e0a04bff) closed a further path through `check-environment`. The [joint negative test](../../../tests/platform_tests/test_environment_components.py#L442-L540) passed, including a truncated object, wrong fields, a file in place of the directory and dangling links. A missing directory means no records. The observed problem is maintenance cost. No remaining disagreement was found in these cases.

**Proposal.** Move the directory reader into a small standard-library-only `deployment/environment_records.py` included in [TOOLS_FILES](../../../rpms.py#L149-L159). Accept the state path and the existing ID pattern, return complete records and translate one validation error at each caller. Keep selection, messages about what to run and applied-state decisions with the caller. No mode flags. This adds one packaged file and removes roughly 25–35 net lines. It avoids editing both validators for a future field change. Do this when the next record change is required. If sharing needs format switches, keep the paired tests instead.

A source change would require a new tools version and rebuilt component releases with fresh build identities. Old releases retain their own copy. Run the paired test against unpacked tools and a separately unpacked release, including the supported older/newer combination. Check the [package content tests](../../../tests/platform_tests/test_environment_components.py#L893-L937) and repeat the [environment edit and restore flow](../../../acceptance/manual_run.py#L1011-L1063). The VM flow checks valid edits. It does not inject a corrupt record. Retain the command named by the step 7 refusal and the step 8 upgrade procedure. Related to backlog 85.

### Installation order and retry

1. [bundle.build](../../../bundle.py#L332-L361) derives descriptors from the catalog and component files. The tools select installed packages. With a target file the tools first discover the release set, then each release validates its file and records before layout initialization.
2. [runtime.install](../../../tools/runtime.py#L705-L852) checks status and pending work, including the cleanup exception in F2. It checks the port before accepting an older cleared delivery or initializing layout. It initializes missing config, moves credentials and invokes the component's own release.
3. [install_components](../../../deployment/deploy.py#L1339-L1399) validates declarations, stages registrations in temporary storage and checks the database and secret inputs. [apply_component_install](../../../deployment/deploy.py#L1228-L1281) materializes manifests and verifies images before recording pending work. Generation can already have occurred. See [110.3](../110.3/README.md) for the interruption gaps.
4. After pending is written, metadata and registrations precede restart. Owner acknowledgements follow successful checks. The environment record and completion marker precede clearing pending. A fresh all-component retry finishes the pending component, rereads status, then reconsiders components in order. Identity can change whether an API needs work. A precomputed skip list could miss it.

**Simplify the repeated conversion.** [selected](../../../tools/runtime.py#L469-L498) already indexes status by name. [complete](../../../tools/runtime.py#L448-L455) rebuilds that index for each candidate, even before checking whether an environment makes the result irrelevant. Pass the current item and package to `complete`. Build one index per report in `install`, refresh after resumption, and use it for both selection and the later loop. Keep `applied` at the component's turn. Roughly neutral in lines, one linear indexing pass per snapshot instead of repeated scans. Retain named reinstall, explicit removal and [resumed Identity ordering](../../../tests/platform_tests/test_environment_components.py#L255). Add a case where the refreshed version differs from the original. No persistent cache.

**Simplify staging separately.** [registration_stage](../../../deployment/registrations.py#L31-L183) spans 153 lines, mixing old-state inspection, temporary copying, selected declarations and assembly. Extract just the existing-entry loop into a private helper in the same module. Keep the dev bypass and role directory creation in the caller. Preserve sorted traversal, link refusal, partial recovery only for the selected API, and empty private API directories without copying values. About 5–10 additional lines make this boundary visible. Exercise [partial client retry](../../../tests/platform_tests/test_retry.py#L176) and [registration removal](../../../tests/platform_tests/test_registration_removal.py#L86-L122), plus a damaged unselected API. Keep the ten explicit inputs of `apply_component_install` while it has a single production call. A mutable context would hide which values have passed validation.

## Copies worth changing in tests

- **Crash and hang.** [remote.sh](../../../acceptance/remote.sh#L3538-L3688) repeats the runtime command setup, timeout, restricted inspect projection and state validation inside two Python blocks. The hang case additionally checks health. Put both in one acceptance-only Python file with two explicit entry functions. Supply the text through [guest](../../../acceptance/acceptance.py#L264-L276) using the existing stdin pattern. Keep signal choice, restart predicates, cleanup and error context separate. Roughly 30–45 fewer lines and one file to edit for a changed inspect field. Replace source slicing in [the action tests](../../../acceptance/test_acceptance.py#L2027-L2284) with execution of the same transmitted body against stubs. Test missing fields, stderr, timeout, no private inspect output and the distinct post-restart checks. Verify both actions on PROD before adoption.
- **Two catalogs.** [Synthetic fixture](../../../tests/helpers/catalog_fixture.py#L24-L99) and [demo fixture](../../../tests/demo_tests/demo_fixture.py#L39-L120) duplicate descriptor construction and manifest key discovery. Start with only `demo_secret_keys`. Put its loop in a test helper taking a component directory. Leave the two roots, demo PFX setup and source-specific catalog loading separate. About 15 fewer lines. Use a literal expected set for one volume key and one mounted key. Run both the isolated export and demo suite. Avoid importing demo inputs from platform tests or deriving expected keys from the product renderer.
- **Test double.** [FakeReleases.command](../../../tests/platform_tests/test_runtime.py#L143-L176) synthesizes the applied decision from the installed tuple and a changed set. Prefer explicit per-component replies for the environment cases, with an unexpected query failing by component name. Roughly neutral in lines. Keep [real effect checks](../../../tests/platform_tests/test_environment_components.py#L284-L377) for changed descriptors, overrides and API roles. The double should test call order and choice of release. Give the same version two different replies across a retry.

## Boundaries to keep

| Candidate | Decision and protection |
| --- | --- |
| Target YAML | [Tools discovery](../../../tools/runtime.py#L620-L655) and [release validation](../../../deployment/environment.py#L223-L257) both refused missing and unfinished YAML and selected worker on valid input. With duplicate components keys, BaseLoader returned the last list and the release refused it. Discovery may select a different first diagnostic. Every listed release must still validate before init-layout. Test this sequence with the real loader. No successful deployment of duplicate keys was observed. |
| Version and dependency order | [host.version_key](../../../tools/host.py#L132-L144) expects package strings. [catalog.version_number](../../../deployment/catalog.py#L100-L115) also rejects non-text declarations. Keep the small parsers and [independent RPM comparison](../../../tests/platform_tests/test_versions.py#L52-L103). The build walk preserves declaration order. Runtime orders ready names and accounts for Identity. Sharing an ordering function would need policy flags. |
| Ownership and commands | [configured_port](../../../tools/host.py#L169-L234) checks root ownership, write permissions and the opened file. [read_bytes](../../../tools/runtime.py#L558-L565) reads runtime files. Keep these separate. Host commands capture C-locale output, release commands can stream and fail immediately, and [admin.run_bounded](../../../tools/admin.py#L185-L245) limits runtime output. A shared runner would obscure the privilege boundary. Keep the foreign-owner test gap from [110.4](../110.4/README.md#findings) open. |
| Embedded preparation | [prepare_install_directories](../../../scripts/prepare-host.sh#L35-L44) drops authority and supplies Python over stdin before release trust is available. A separate untrusted Python file changes fapolicyd behavior. Keep this here-document and the [account-level tests](../../../tests/platform_tests/test_prepare_home.py#L51-L197). |
| Apparently unused functions | Searching core Python alone misses [the shell caller](../../../dev/demo-credentials.sh#L16) of `check_dev_components` and the [supported external interface](../../../docs/COMPONENTS.md#L178-L195) `dev_version_variables`. CLI dispatch, generated RPM wrappers, manual examples and shell calls count. Keep `deploy` and `deployed` for optional versus mandatory success. No safe public deletion identified. |

## Evidence and limits

- **Search.** Scanned 169 Python and 11 shell files at the reviewed commit, excluding the review archive. Compared contiguous blocks of at least eight stripped nonblank, non-comment lines, then repeated with quoted literals and numbers normalized. Manual comparison separated similarities from shared behavior. Exact examples were 21 lines at remote.sh 3539/3630 and 41 at the two fixtures' 56/77. Python syntax trees identified large functions and long signatures. This is a candidate search, with no coverage percentage.
- **Product.** Python 3.12.16, RPM tools available. The isolated platform run had 960 passes out of 966. Five journal tests stopped at AF_UNIX datagram socket creation with EPERM. The inherited XDG failure from [110.1 F3](../110.1/README.md#f3--low--a-wrapper-test-inherits-xdg-paths-and-expects-them-to-be-absent) passed separately in an exported suite with both variables unset. All 75 demo tests passed. No combined green run.
- **Packaging.** Built the synthetic cedar worker and tools with real rpmbuild and fixture images. Extracted each with rpm2cpio and cpio into separate trees. With PYTHONPATH unset, the lone release ran deploy.sh --help and imported its local deployment modules. The unpacked tools ran admin.py and runtime.py --help with the wrapper's Python flags. This verifies imports and entry points only. The separate wrapper rerun removed its source and exercised relocated releases with host stubs.
- **Harness.** 460 passed out of 461. The opt-in local Podman case was skipped.
- **Lab.** No new host run. The [same-revision reports](../110.4/lab.md) cover the unchanged product, including the P2 audit failure. None verifies a proposed refactor or the combined credentials case.

Run from the archive branch root as a regular user with the repository test prerequisites. The script prints observations in release/tools order for records and tools/release order for YAML. It uses temporary files, a simulated sync failure, the fake release fixture and the fresh-process retry driver with stubbed host commands.

```sh
PYTHONPATH=.:tests python3 -B reviews/110/110.5/probes.py
python3 -B tests/run.py platform --isolate
python3 -B tests/run.py demo
python3 -B -m unittest discover -s acceptance -p 'test_*.py'
```
