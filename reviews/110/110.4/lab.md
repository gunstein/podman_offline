# 110.4 · Lab verification of the unmodified revision

**Nine of ten scenarios received CLEAN PASS.** The strict RPM run received **NOT CLEAN**. Across the ten reports, 901 of 902 recorded steps passed. The one failure was the final PROD audit in P2.

All ten supplied reports record a clean checkout of [1393db2](https://github.com/gunstein/podman_offline/commit/1393db291407bc39750364a06b6dba5caa33107a) on 26 December 2026. DEV and PROD reported Oracle Linux Server 9.8 and Podman 5.8.2. PROD reported SELinux enforcing, firewalld active and fapolicyd 1.4.5-1.1.el9_8 active. The profile column refers to PROD.

| Scenario | Profile | Steps passed | Audit events listed | Verdict |
| --- | --- | ---: | ---: | --- |
| identity | P1 | 60/60 | 0 | CLEAN PASS |
| whoami | P1 | 64/64 | 0 | CLEAN PASS |
| normal | P1 | 141/141 | 0 | CLEAN PASS |
| app2 first | P1 | 123/123 | 0 | CLEAN PASS |
| help | P1 | 47/47 | 0 | CLEAN PASS |
| platform-help | P1 | 25/25 | 0 | CLEAN PASS |
| renamed | P1 | 57/57 | 0 | CLEAN PASS |
| status-retry | P1 | 124/124 | 0 | CLEAN PASS |
| rpm-p1 | P1 | 130/130 | 0 | CLEAN PASS |
| rpm-p2 | P2 | 130/131 | 1 | NOT CLEAN |

## Why P2 failed

1. During [`11-reboot-empty`](../../../acceptance/manual_run.py#L1156-L1159), after the components had been uninstalled, fapolicyd rule 3 (`pattern=ld_so`) denied execution of `systemd-user-runtime-dir`. The report lists one FANOTIFY event, classified as other host activity. The journal records `203/EXEC` and a later successful completion of the unit.
2. The reboot step passed. The following `11-user-manager` check found the runtime account's user manager active. Removal and the replacement installation also passed. The report identifies no denied product process.
3. [`11-prod-audit`](../../../acceptance/acceptance.py#L908-L922) checked the entire run. [The audit check](../../../acceptance/remote.sh#L360-L389) fails on any FANOTIFY, AVC or USER_AVC event. A later successful start therefore cannot clear this failure. Cleanup passed.

This matches the boot symptom in [backlog 111](../../../BACKLOG.md#111-fapolicyd-can-deny-a-user-manager-at-boot). The event timestamp precedes the daemon's listening message by about 39 ms. The precise timing of the kernel operations remains unknown. The report does not establish the underlying cause or a failure of the runtime account's recovery. Keep the audit requirement in force.

## What the results establish

Both RPM profiles passed `09-upgraded`, `11-start-recovered` and `11-user-manager`. The tools upgrade used [test packages](../../../acceptance/manual_run.py#L608-L631) labelled 0.3.24 and 0.3.25 from the same checkout. The historical package replay in [110.3](../110.3/README.md) is separate evidence.

The normal, app2-first and status-retry runs passed the post-reboot and upgrade marker checks. These results exercise the existing checks on real VMs. They do not show that the checks reject a wrong Help release or incomplete user data. The [local findings](README.md#findings) remain open.

This summary uses the supplied `REPORT.md` files, including embedded host facts, step tables and audit evidence. No separate step logs or `EVIDENCE.md` files were reviewed. The archive excludes raw reports and host identifiers.
