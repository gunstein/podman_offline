# 110.1 · Static analysis baseline

25 December 2026 · [1393db2](https://github.com/gunstein/podman_offline/commit/1393db291407bc39750364a06b6dba5caa33107a) · [Diagnostics](diagnostics.csv)

The most consequential result is a false PASS in the data retention check. The other reproduced failures affect test portability. All three predate the documentation-only change from 5802341. The first affected revision was not determined.

## F1 · Medium · Optimized Python skips the checks behind PASS

[acceptance/markers.py, lines 41–49](../../../acceptance/markers.py#L41-L49), dev/smoke-test.py lines 66–97 and dev/whoami-smoke-test.py lines 112–131. Ruff S101 and Bandit B101 flagged assertions.

The same two saved user markers and empty simulated responses failed at line 41 in ordinary Python. With optimization enabled the program printed PASS for Alice and Bob and exited 0. It skipped the data retention and user isolation checks. The help check accepted empty pages and the error check accepted HTTP 200 where 400 was required. Both rejected the responses in ordinary Python. The logout calls at dev/whoami-smoke-test.py lines 217–225 and assertions at acceptance/whoami_session.py lines 76 and 95–96 are additional source-based concerns. There is no evidence a prior lab run used optimization.

Run with requests installed. The first command is expected to fail. The probes use mocks and make no network requests.

```sh
python3 reviews/110/110.1/markers_check.py
python3 -O reviews/110/110.1/markers_check.py
python3 reviews/110/110.1/smoke_check.py
python3 -O reviews/110/110.1/smoke_check.py
```

**Smallest change and regression.** Refuse optimized execution before requests in the two shared smoke modules. Use explicit checks for standalone probes and move side effects out of assertions. In fresh interpreters, empty and wrong-user replies must fail without PASS. Valid data should pass in ordinary Python.

## F2 · Medium · Test helpers break the documented Python 3.6 minimum

[tests/README.md, line 25](../../../tests/README.md#L25) states Python 3.6+. All three focused tests raised TypeError on CPython 3.6.15 with PyYAML 5.4.1 and passed on 3.12.16 with PyYAML 6.0.3.

| Location under tests/platform_tests | Failure and proposed correction |
| --- | --- |
| test_signing_certificate.py line 25 | OpenSSL helper uses capture_output. Use explicit stdout and stderr pipes |
| test_rpms.py lines 30 and 162–163 | rpm_query failed after the build. The guard has the same pattern by inspection. Use pipes and universal_newlines=True |
| test_runtime.py line 113 | FakeReleases.uninstall uses missing_ok. Catch only FileNotFoundError around unlink |

Vermin identified the first two 3.7 requirements but missed missing_ok from 3.8. Run these on both versions with OpenSSL, rpm and rpmbuild and include the guard case in the fix.

```sh
PYTHONPATH=tests python3 -B -m unittest \
  platform_tests.test_signing_certificate.SigningCertificateTests.test_a_missing_pfx_is_made_once_and_kept \
  platform_tests.test_runtime.RuntimeTests.test_the_last_component_is_uninstalled_and_the_repeat_is_harmless \
  platform_tests.test_rpms.ReleaseRpmTests.test_one_side_by_side_package_with_the_unchanged_release
```

## F3 · Low · A wrapper test inherits XDG paths and expects them to be absent

[tests/platform_tests/test_wrappers.py, lines 204–216](../../../tests/platform_tests/test_wrappers.py#L204-L216) inherits the caller environment. Line 389 expects both variables absent during the simulated podman save. The wrapper test failed with ordinary user paths and again with synthetic paths. It passed with both variables unset. Neither failure showed use of production storage.

Give the fixture known build paths and check that the build keeps them while production commands select installation paths. Explicitly remove both variables in a default-environment case.

```sh
test_id=platform_tests.test_wrappers.WrapperTests.test_source_and_release_commands_ignore_callers_directory
env -u XDG_DATA_HOME -u XDG_CONFIG_HOME PYTHONPATH=tests python3 -B -m unittest "$test_id"
env XDG_DATA_HOME="$TMPDIR/share" XDG_CONFIG_HOME="$TMPDIR/config" PYTHONPATH=tests python3 -B -m unittest "$test_id"
```

## Documented checks

| Command | Original result |
| --- | --- |
| `ruff check deployment tests acceptance tools rpms.py` | 10 diagnostics, all in acceptance |
| `ruff format --check deployment tests tools rpms.py` | 116 clean |
| `pyright deployment/ bundle.py rpms.py tools/ tests/ acceptance/ dev/smoke-test.py` | 80 errors in 164 files analyzed. Tests 44, acceptance 34, deployment 2 |
| `vermin -t=3.6- deployment/ bundle.py rpms.py tools/ tests/ acceptance/prepare_host_test.py` | Target missed, see F2 |
| `shellcheck deploy.sh build-bundle.sh dev/*.sh scripts/*.sh acceptance/remote.sh` | 12 diagnostics, 11 in remote.sh |
| `python3 -m unittest discover -s acceptance -p 'test_*.py'` | Two runs, 460 passed and one skipped in each |
| `bash -n acceptance/remote.sh` | Passed |
| `ruff check acceptance/ dev/smoke-test.py` | Same 10 diagnostics |
| `ruff format --check acceptance/ dev/smoke-test.py` | Five need formatting, 46 clean |
| `pyright acceptance/ dev/smoke-test.py` | Same 34 acceptance errors |

Six Ruff diagnostics were in init_secret_test.py, one in prepare_host_test.py and three in test_init_secret.py. The harness invokes the first through python3 at remote.sh lines 1452 and 1898. Preserve the restricted error detail at line 51. One name collision at test_dev_state.py line 43 accounts for 17 Pyright diagnostics. Rename the path that hides ProductFixture.install. In deployment/templates.py the pattern at line 236 is checked first and the optional lookup at line 325 is supplied by the reviewed callers. No runtime failure was shown there.

The four SC2337 findings concerned brief OpenSSL responses. SC2178 and SC2128 conflated separate variables in remote.sh. SC2016 involved literal placeholders and SC2086 fixed path/status pairs. SC2001 and SC2012 also yielded no confirmed operating fault.

## Extended coverage

Six files outside the combined Ruff lists passed ordinary lint and format checks. These were bundle.py, both extra dev entry points and the three Python modules in apps/todo-backend. Installing the demo dependencies separately reduced the extra Pyright result from seven errors and three warnings to one possible None at dev/whoami-smoke-test.py line 163. The previous assertion matters here. All 11 shell files passed bash syntax checks and acceptance/fapolicyd-strict.sh passed ShellCheck. A formatting suggestion in a Markdown example was excluded from the Python baseline.

| Scanner | Result and interpretation |
| --- | --- |
| Ruff S | 404 messages across 169 files, including 262 process calls and 110 assertions. Of these assertions 56 were in the smoke modules |
| Bandit | 571 diagnostics, no analysis errors. Considerable overlap, plus 97 subprocess import warnings and 30 test exec calls |
| Semgrep CE | 346 rules loaded, 237 run over 299 files, 66 matches and no reported analysis errors. No distinct confirmed product defect |

The YAML loaders reviewed derive from BaseLoader or SafeLoader. Credential field names alone did not expose stored values. The restart at tools/admin.py line 566 uses a fixed absolute program path. The 15 proxy locations have fixed service names and each triggered two rules. Of the 35 Python test matches, 30 were exec, two eval, two intentional modes and one a synthetic default. The remaining match followed the trusted test operator's SMOKE_RESTART_COMMAND through shlex.split in dev/whoami-smoke-test.py line 205.

These counts include overlapping diagnostics. No complete manual audit of process calls was performed. File inclusion gives limited assurance for C#, TypeScript, embedded Python, RPM scriptlets and generated output. The broad Vermin result of 3.11 includes the controller. Of 169 Python files, 152 compiled on 3.6.15 and all 17 syntax failures were acceptance test files. Compilation alone misses API incompatibilities.

### Additional commands on the original 299 files

```sh
ruff check bundle.py dev/seed_db.py dev/whoami-smoke-test.py apps/todo-backend/
ruff format --check bundle.py dev/seed_db.py dev/whoami-smoke-test.py apps/todo-backend/
ruff check $(git ls-files '*.py')
ruff format --check $(git ls-files '*.py')
ruff check --select S --output-format json $(git ls-files '*.py')
pyright dev/seed_db.py dev/whoami-smoke-test.py apps/todo-backend/
PYTHONPATH="$PWD/../appdeps" pyright dev/seed_db.py dev/whoami-smoke-test.py apps/todo-backend/
vermin -t=3.6- deployment/ bundle.py rpms.py tools/ acceptance/prepare_host_test.py dev/seed_db.py
vermin -vvv -t=3.6- dev/ apps/todo-backend/ acceptance/
shellcheck acceptance/fapolicyd-strict.sh
shellcheck -f json $(git ls-files '*.sh')
for f in $(git ls-files '*.sh'); do bash -n "$f" || exit 1; done
bandit -f json $(git ls-files '*.py')
semgrep scan --metrics=off --disable-version-check --config ../python.yml --config ../audit.yml --json --jobs 3 $(git ls-files)
```

## Evidence and limits

The product and demo run with `python3 -B tests/run.py all` ran 1,041 tests. There were 953 passes, one failure (F3), five socket errors and 82 skips. All 82 skips passed when rerun by test ID with RPM tools and envsubst. The five AF_UNIX datagram tests in test_cli_output.py remained blocked by EPERM. No combined green product run was obtained. The harness skipped the local Podman test. No real host or human trial was run. This review changed no operator procedure.

A developer adding a retention check should put the refusal in visible control flow before PASS and supply a negative reply in the test. Keep the build entry point in the same file selection as other Python checks. No product mechanism or server dependency was added.

**Environment.** Debian 13 x86-64, Git 2.56.1, Bash 5.2.37, CPython 3.12.16, PyYAML 6.0.3, types-PyYAML 6.0.12.20261223, requests 2.34.2, OpenSSL 3.5.10, RPM 4.20.1 and GNU envsubst 0.23.1. A separate Python 3.6.15 build with PyYAML 5.4.1 used a renamed internal sinpi symbol to avoid a libc collision. Its subprocess and pathlib modules were unchanged.

Ruff 0.17.8, Pyright 1.1.414, Vermin 1.9.3, ShellCheck 0.12.0, Bandit 1.9.4 and Semgrep 1.190.0 ran outside the target. The rule sets can change. The local [Python rules](https://semgrep.dev/c/p/python) had SHA-256 `fe02c5825aed72db1cfd630f1c58c58e11ce12ab95fcaf92c98c90c81d908b76` and [security audit rules](https://semgrep.dev/c/p/security-audit) had `ad8026f1e25f3150466cd2c1c0097dac8e0c099c5118d7dcd0eed28cbc0e4bcf`. The diagnostics CSV preserves all 1,155 data rows with normalized line endings. Compare the same versions and account for moved lines.
