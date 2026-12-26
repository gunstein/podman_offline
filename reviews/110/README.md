# Backlog 110 review archive

[Reviewed source](https://github.com/gunstein/podman_offline/commit/1393db291407bc39750364a06b6dba5caa33107a) · tools 0.3.25 · 25–26 December 2026 · [Scope and next steps](../../BACKLOG.md#1101-establish-the-static-analysis-baseline)

**[110.6 ranks all 21 findings for 110.7](110.6/README.md).** Four are high severity, ten medium and seven low. Host preparation prints private settings on refusal. An interrupted write can publish a short secret or leave the shared network file unusable. The acceptance harness can also approve a different Help release. None of these findings has been fixed in this archive.

| Review | High | Medium | Low | Evidence |
| --- | ---: | ---: | ---: | --- |
| [110.1 Static analysis](110.1/README.md) | 0 | 2 | 1 | [1,155 diagnostics](110.1/diagnostics.csv), two offline probes |
| [110.2 Privileged operations and secrets](110.2/README.md) | 1 | 4 | 1 | [28 synthetic observations](110.2/observations.jsonl), host and runtime probes |
| [110.3 Interruption and recovery](110.3/README.md) | 2 | 1 | 0 | [67 interruption points](110.3/interruptions.csv), fault injection and historical RPM replay |
| [110.4 Challenge the tests](110.4/README.md) | 1 | 2 | 3 | [18 changes](110.4/matrix.csv), [54 local observations](110.4/observations.csv) and [10 lab runs](110.4/lab.md) |
| [110.5 Simplification](110.5/README.md) | 0 | 1 | 2 | [Reader, writer and retry probes](110.5/probes.py), operator and developer walkthroughs |
| **Total** | **4** | **10** | **7** | [Priority order and regression cases](110.6/README.md) |

**Lab results on 1393db2.** Nine scenarios received CLEAN PASS. The strict RPM run received NOT CLEAN after a boot-time denial surfaced in the final audit. See the [lab report](110.4/lab.md) for the connection to backlog 111 and the limits of this evidence.

Finding IDs are local to each review. A separate documented limitation in 110.3 concerns the first install with an environment. The repeated acceptance suite and overlapping product suites must not be added together. The original probes ran locally. The separate VM runs exercised the unmodified source. Targeted verification of the findings and an unassisted human trial remain open.

## How to use this branch

Read the English reports below this directory for the triggers, observed behavior, source locations, proposed changes and regression cases. Run the probes only against the reviewed revision in a disposable checkout, as an ordinary user. They reproduce the observed behavior, including defects. A successful replay means the observations matched. It does not certify a release. Only use optimized Python for the explicitly marked negative controls in 110.1 and 110.4.

For checks that enumerate tracked files, use a clean checkout of the reviewed commit. This branch adds review files that would change the scan population. Scripts use the repository root as their working directory. Test results are local to each report. Raw logs, generated secrets, temporary trees and RPM binaries are excluded.

## Next step

Reviews 110.1–110.6 are complete for the pinned revision. [110.7](../../BACKLOG.md#1107-fix-confirmed-defects-in-small-changes) has not started. Address the host error and support instructions first. Keep fixes separate from the archived evidence and verify each affected flow on the changed revision.
