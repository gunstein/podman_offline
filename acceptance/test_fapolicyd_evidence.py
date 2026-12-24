"""The fapolicyd evidence of a run: collected on PROD, summarised in the report."""

import collections
import contextlib
import io
import json
import os
import subprocess
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

import fapolicyd_evidence as evidence
from test_acceptance import runner, shell_code

REMOTE = Path(__file__).with_name("remote.sh").read_text()
CONTAINER = "07f0" * 16 + "-30147515b1bfdb7.service"
STATUS = (
    "q_size: 800\nInter-thread max queue depth: 13\nSubject cache size: 16381\n"
    "Subject evictions: 2108 (3%)\nEarly subject cache evictions: 1\n"
)
# fapolicyd 2.0.1 on OL9, shortened: two commands, and counters per worker.
STATUS_2 = (
    "Headline activity:\nAllowed accesses: 4119\nPer worker q_size: 800\n"
    "Per worker Subject defer array size: 256\nPer worker Subject cache size: 4099\n"
    "Per worker Object cache size: 8191\n  Decision worker 0 max queue depth: 3\n"
    "Early subject cache evictions: 0\n"
)
METRICS_2 = (
    "Inter-thread current queue depth: 0\nInter-thread max queue depth: 3\n"
    "  Decision worker 0 max queue depth: 2\nSubject evictions: 28 (0%)\n"
    "Early subject cache evictions: 0\n  Decision worker 0 Subject evictions: 27 (0%)\n"
)
RULES = (
    "1. allow perm=any uid=0 : dir=/var/tmp/\n"
    "2. allow perm=any uid=0 trust=1 : all\n"
    "5. deny_audit perm=any pattern=ld_so : all\n"
    "9. allow perm=any all : ftype=text/x-shellscript\n"
)
SHOW = (
    "ActiveState=active\nMainPID=901\n"
    "ExecMainStartTimestamp=Thu 2026-12-24 08:20:00 CET\n"
    "ExecMainStartTimestampMonotonic=12000000\n"
)
HEALTHCHECK = (
    "----\n"
    "type=PROCTITLE msg=audit(2000.397:3918): proctitle=2870\n"
    "type=SYSCALL msg=audit(2000.397:3918): syscall=59 ppid=2929 pid=16988 auid=1001"
    ' uid=1001 comm="(podman)" exe="/usr/lib/systemd/systemd"\x1dUID="shop-ops"\n'
    "type=FANOTIFY msg=audit(2000.397:3918): resp=2 fan_type=1 fan_info=5 subj_trust=2\n"
)
MANAGER = HEALTHCHECK.replace("2000.397:3918", "2100.500:44")
MANAGER = MANAGER.replace("pid=16988", "pid=788").replace(" uid=1001", " uid=0")


def done(stdout="", returncode=0, stderr=""):
    return subprocess.CompletedProcess([], returncode, stdout, stderr)


def row(message, pid, moment=2000.4, **fields):
    return json.dumps(
        dict(
            {
                "MESSAGE": message,
                "_PID": str(pid),
                "_COMM": "(podman)",
                "_UID": "1001" if moment < 2100 else "0",
                "__REALTIME_TIMESTAMP": str(int(moment * 1e6)),
            },
            **fields,
        )
    )


def finished_run(output, install_probe=False):
    """(clean, REPORT.md) of a finished run whose one passed step logged output."""
    with (
        tempfile.TemporaryDirectory() as directory,
        mock.patch.object(runner, "RUNS", Path(directory)),
        contextlib.redirect_stdout(io.StringIO()),
    ):
        run = runner.Run("evidence", "unused")
        run.finished, run.install_probe = True, install_probe
        run.step("11-prod-audit", lambda: run.write(output))
        clean = run.report()
        assert (run.folder / "EVIDENCE.md").is_file()
        return clean, (run.folder / "REPORT.md").read_text()


class CollectionTests(unittest.TestCase):
    def collect(self, audit, journal=(), btime=1000, account="shop-ops", **changed):
        """main() against a synthetic host; returns (output, {word: [entries]})."""
        self.lookups = []
        answers = {
            "systemctl": done(SHOW),
            "fapolicyd-cli --check-status": done(STATUS),
            "fapolicyd-cli --list": done(RULES),
            "rpm": done("1.4.5-1.1.el9_8"),
            "ausearch": audit,
            "journalctl": done("\n".join(journal)),
        } | changed.pop("answers", {})

        def run(arguments, **options):
            self.assertEqual(options["stdin"], subprocess.DEVNULL)
            answer = answers.get(" ".join(arguments[:2])) or answers[arguments[0]]
            if isinstance(answer, list):
                answer = answer.pop(0)
            if arguments[0] == "ausearch":
                moment = time.localtime(1500)
                self.assertEqual(
                    arguments[1:],
                    ["--input-logs", "--raw", "-m", "FANOTIFY,AVC,USER_AVC", "-ts",
                     time.strftime("%m/%d/%y", moment), time.strftime("%H:%M:%S", moment)],
                )  # fmt: skip
            if arguments[0] == "journalctl":
                self.assertEqual(
                    arguments[1:4], ["--output=json", "--all", "--no-pager"]
                )
                self.lookups.append(arguments[4:])
            if isinstance(answer, Exception):
                raise answer
            return answer

        files = {
            "/proc/sys/kernel/random/boot_id": "boot-one\n",
            "/proc/loadavg": "0.1 0.2 0.3 1/200 17001\n",
            "/proc/stat": f"cpu 1\nbtime {btime}\n",
        }
        user = collections.namedtuple("user", "pw_name pw_uid")
        users = [user("root", 0), user("admin", 1000), user("shop-ops", 1001)]
        output = io.StringIO()
        with (
            mock.patch.object(evidence.subprocess, "run", run),
            mock.patch.object(evidence.pwd, "getpwall", return_value=users),
            mock.patch.object(
                evidence.Path, "read_text", lambda path: files[str(path)]
            ),
            mock.patch.object(evidence, "same_slot", return_value=[{"pid": 607}]),
            mock.patch.object(evidence.sys, "argv", ["-", "1500", account]),
            contextlib.redirect_stdout(output),
        ):
            evidence.main()
        entries = collections.defaultdict(list)
        for line in output.getvalue().splitlines():
            word, content = line.split(" ", 1)
            entries[word].append(
                json.loads(content) if content.startswith("{") else content
            )
        return output.getvalue(), entries

    def test_a_clean_run_has_a_complete_sample_and_no_denial(self):
        _, entries = self.collect(done(returncode=1))
        self.assertEqual(
            entries["FAPOLICYD_SAMPLE"],
            [
                {
                    "boot": "boot-one",
                    "pid": 901,
                    "started": "Thu 2026-12-24 08:20:00 CET",
                    "started_usec": 12000000,
                    "version": "1.4.5-1.1.el9_8",
                    "profile": "P1",
                    "cache_size": 16381,
                    "evictions": 2108,
                    "early_evictions": 1,
                    "max_queue": 13,
                    "last_pid": 17001,
                    "unavailable": [],
                }
            ],
        )
        self.assertEqual(list(entries), ["FAPOLICYD_SAMPLE"])

    def test_a_denied_healthcheck_is_a_product_process(self):
        output, entries = self.collect(
            done(HEALTHCHECK),
            [
                row(
                    "x.service: Failed at step EXEC spawning /usr/bin/podman: "
                    "Operation not permitted",
                    16988,
                    USER_UNIT=CONTAINER,
                ),
                row("Started private-argument", 2929, USER_UNIT=CONTAINER),
                row("private application text", 5000),
                row(
                    "Early eviction, pid=607 state=3 path=/tmp/private-path",
                    901,
                    _SYSTEMD_UNIT="fapolicyd.service",
                ),
            ],
        )
        (entry,) = entries["FAPOLICYD_DENIAL"]
        self.assertEqual(entry["owner"], "product process")
        self.assertEqual(entry["units"], ["user " + CONTAINER])
        self.assertEqual(
            (entry["pid"], entry["ppid"], entry["uid"]), (16988, 2929, 1001)
        )
        self.assertEqual(entry["exe"], "/usr/lib/systemd/systemd")
        self.assertEqual(entry["rule_text"], "deny_audit perm=any pattern=ld_so : all")
        self.assertEqual(
            [line["message"] for line in entry["journal"]],
            [
                "Failed at step EXEC spawning /usr/bin/podman: Operation not permitted",
                "Started",
                "fapolicyd: eviction warning pid 607 state 3",
            ],
        )
        self.assertEqual(entry["withheld"], 0)
        self.assertEqual(entry["same_slot_now"], [{"pid": 607}])
        self.assertNotIn("private", output)

    def test_root_starting_a_unit_is_attributed_by_the_unit(self):
        message = "Failed at step EXEC spawning /usr/lib/x: Operation not permitted"
        cases = (
            ("user-runtime-dir@1001.service", "systemd unit for the runtime account"),
            ("user-runtime-dir@1000.service", "other host activity"),
            (None, "unknown"),
        )
        for unit, owner in cases:
            with self.subTest(unit=unit):
                fields = {"UNIT": unit} if unit else {}
                _, entries = self.collect(
                    done(MANAGER), [row(message, 788, 2100.5, **fields)]
                )
                self.assertEqual(entries["FAPOLICYD_DENIAL"][0]["owner"], owner)

    def test_an_unrelated_denial_stays_beside_a_recovered_start(self):
        """The runtime account's start was repaired; another account's was not."""
        journal = [
            row("Failed at step EXEC spawning /usr/lib/x: Operation not permitted",
                788, 2100.5, UNIT="user-runtime-dir@1001.service"),
            row("Triggering OnFailure= dependencies.",
                1, 2100.6, UNIT="user-runtime-dir@1001.service"),
            row("Finished private description.",
                1, 2101.5, UNIT="user-runtime-dir@1001.service"),
            row("Failed at step EXEC spawning /usr/lib/x: Operation not permitted",
                790, 2100.5, UNIT="user-runtime-dir@1000.service"),
        ]  # fmt: skip
        other = MANAGER.replace(":44", ":45").replace("pid=788", "pid=790")
        output, entries = self.collect(done(MANAGER + other), journal)
        self.assertEqual(
            [entry["owner"] for entry in entries["FAPOLICYD_DENIAL"]],
            ["systemd unit for the runtime account", "other host activity"],
        )
        # Every step passed, so only the events can make the run NOT CLEAN.
        clean, text = finished_run(output)
        self.assertFalse(clean)
        self.assertIn("**NOT CLEAN**", text)
        self.assertIn("listed: 2.", text)
        self.assertIn("Triggering OnFailure= dependencies", text)
        self.assertIn('"message": "Finished"', text)
        self.assertIn("system user-runtime-dir@1000.service", text)
        self.assertNotIn("private", text)

    def test_a_line_that_contradicts_the_event_names_no_unit(self):
        """The PID was used again, or the line is not systemd's exec failure."""
        failure = (
            "Failed at step EXEC spawning /usr/bin/podman: Operation not permitted"
        )
        for message, moment, changed in (
            (failure, 2000.4, {"_UID": "1000"}),
            (failure, 2000.4, {"_COMM": "bash"}),
            (failure, 2003, {}),
            ("any text", 2000.4, {}),
        ):
            with self.subTest(changed=changed, message=message):
                line = row(message, 16988, moment, USER_UNIT=CONTAINER, **changed)
                _, entries = self.collect(done(HEALTHCHECK), [line])
                (entry,) = entries["FAPOLICYD_DENIAL"]
                self.assertEqual((entry["owner"], entry["units"]), ("unknown", []))

    def test_the_uid_of_a_reporting_process_names_no_owner(self):
        event = (
            "type=USER_AVC msg=audit(2000.1:7): pid=700 uid=1000 msg='avc: denied'\n"
        )
        _, entries = self.collect(done(event))
        self.assertEqual(entries["FAPOLICYD_DENIAL"][0]["owner"], "unknown")

    def test_text_a_process_chose_is_withheld(self):
        event = HEALTHCHECK.replace("/usr/lib/systemd/systemd", "/tmp/private-exe")
        lines = [
            row("Failed at step EXEC spawning /tmp/private-path: Permission denied",
                16988, USER_UNIT=CONTAINER),
            row("Failed at step EXEC spawning /usr/bin/podman: private reason",
                16988, USER_UNIT=CONTAINER),
        ]  # fmt: skip
        output, entries = self.collect(done(event), lines)
        self.assertNotIn("private", output)
        self.assertIn("withheld", entries["FAPOLICYD_DENIAL"][0]["exe"])

    def test_every_event_is_listed_and_the_newest_get_the_journal(self):
        events = "".join(
            HEALTHCHECK.replace("2000.397:3918", f"{2000 + n}.397:{n}")
            for n in range(60)
        )
        _, entries = self.collect(done(events), btime=2005)
        listed = entries["FAPOLICYD_DENIAL"]
        self.assertEqual(len(listed), 60)
        self.assertEqual(len(self.lookups), evidence.MAX_JOURNAL)
        self.assertIn("earlier boot", listed[4]["unavailable"][0])
        self.assertIn("newest 50", listed[5]["unavailable"][0])
        self.assertEqual(listed[59]["unavailable"], [])

    def test_counters_of_a_daemon_restarted_meanwhile_are_dropped(self):
        for changed in (("901", "950"), ("12000000", "99000000")):
            with self.subTest(changed=changed):
                _, entries = self.collect(
                    done(returncode=1),
                    answers={"systemctl": [done(SHOW), done(SHOW.replace(*changed))]},
                )
                (entry,) = entries["FAPOLICYD_SAMPLE"]
                self.assertIsNone(entry["evictions"])
                self.assertIn("restarted", entry["unavailable"][0])

    def test_version_2_reports_its_counters_with_two_commands(self):
        answers = {
            "fapolicyd-cli --check-status": done(STATUS_2),
            "fapolicyd-cli --check-metrics": done(METRICS_2),
        }
        _, found = self.collect(done(returncode=1), answers=answers)
        sample = found["FAPOLICYD_SAMPLE"][0]
        self.assertEqual([sample[name] for name in evidence.COUNTERS], [4099, 28, 0, 3])
        self.assertEqual(sample["unavailable"], [])
        answers["fapolicyd-cli --check-metrics"] = done(returncode=1)
        _, found = self.collect(done(returncode=1), answers=answers)
        sample = found["FAPOLICYD_SAMPLE"][0]
        self.assertIsNone(sample["evictions"])
        self.assertEqual(sample["unavailable"], ["fapolicyd-cli exit 1"])

    def test_a_failed_status_command_gives_no_counters(self):
        status = done("", 6, "Subject evictions: 0\n")
        _, entries = self.collect(
            done(returncode=1), answers={"fapolicyd-cli --check-status": status}
        )
        self.assertIsNone(entries["FAPOLICYD_SAMPLE"][0]["evictions"])

    def test_what_cannot_be_read_is_named_and_never_zero(self):
        _, entries = self.collect(
            done(returncode=1, stderr="Error opening log\n"),
            answers={
                "fapolicyd-cli --check-status": done("Subject evictions: 7\n"),
                "fapolicyd-cli --list": subprocess.TimeoutExpired("x", 30),
                "rpm": FileNotFoundError(),
            },
        )
        (entry,) = entries["FAPOLICYD_SAMPLE"]
        self.assertEqual(entry["evictions"], 7)
        for name in (
            "cache_size",
            "early_evictions",
            "max_queue",
            "version",
            "profile",
        ):
            self.assertIsNone(entry[name], name)
        for reason in ("Early subject cache evictions", "rpm: FileNotFound"):
            self.assertIn(reason, str(entry["unavailable"]))
        self.assertIn("ausearch exit 1", entries["FAPOLICYD_DENIALS"][0])

        _, entries = self.collect(
            done(HEALTHCHECK),
            answers={
                "systemctl": done("ActiveState=private\nMainPID=0\n"),
                "journalctl": done(returncode=1),
            },
        )
        (entry,) = entries["FAPOLICYD_SAMPLE"]
        self.assertIsNone(entry["evictions"])
        self.assertIn("fapolicyd is not active", entry["unavailable"])
        (denial,) = entries["FAPOLICYD_DENIAL"]
        self.assertEqual(denial["owner"], "unknown")
        self.assertIn("journal: journalctl exit 1", denial["unavailable"])

    def test_an_event_of_an_earlier_boot_says_its_journal_is_gone(self):
        _, entries = self.collect(done(HEALTHCHECK), btime=2050)
        (entry,) = entries["FAPOLICYD_DENIAL"]
        self.assertEqual(
            entry["unavailable"], ["journal and processes: an earlier boot"]
        )
        self.assertNotIn("same_slot_now", entry)

    def test_processes_in_the_same_slot_are_found_by_pid_modulo_size(self):
        size = 10**7
        found = evidence.same_slot(os.getpid() + size, size)
        self.assertEqual([entry["pid"] for entry in found], [os.getpid()])

    def test_the_profile_is_the_rules_in_effect(self):
        rules = {n: rule for n, rule in enumerate(sorted(evidence.P1_RULES))}
        rules[5] = evidence.LD_SO_RULE
        self.assertEqual(evidence.profile(rules), "P1")
        self.assertEqual(evidence.profile({5: evidence.LD_SO_RULE}), "P2")
        self.assertIsNone(evidence.profile({5: "allow perm=any all : all"}))
        del rules[0]
        self.assertIsNone(evidence.profile(rules))
        self.assertIsNone(evidence.profile({}))


def section(logs):
    return "\n".join(evidence.report(*evidence.read(logs)))


class ReportTests(unittest.TestCase):
    def line(self, **changed):
        entry = dict.fromkeys(["boot", "pid", "version", "profile"], "a")
        entry.update(started="T", started_usec=3)
        entry.update(cache_size=16381, evictions=5, early_evictions=0, max_queue=4)
        entry.update({"last_pid": 9, "unavailable": []} | changed)
        return "FAPOLICYD_SAMPLE " + json.dumps(entry)

    def test_changes_are_shown_within_one_daemon_only(self):
        both = "\n".join(
            [
                self.line(evictions=9, early_evictions=2),
                self.line(boot="b", evictions=1, early_evictions=None,
                          unavailable=["not reported: x"]),
            ]
        )  # fmt: skip
        rows = [
            line
            for line in section(
                [("09-launch-audit-hang", self.line()), ("09-reboot", both)]
            ).splitlines()
            if line.startswith(("| 09", "- "))
        ]
        self.assertIn("| 5 | 0 | 4 |", rows[0])
        self.assertIn("| 9 (+4) | 2 (+2) |", rows[1])
        self.assertIn("| 1 | unavailable |", rows[2])
        self.assertEqual(rows[3], "- 09-reboot: not reported: x")

    def test_the_listing_with_the_journal_survives_a_later_one(self):
        def denial(journal, units=()):
            return "FAPOLICYD_DENIAL " + json.dumps(
                {"id": "1.0:2", "time": 1.0, "pid": 7, "owner": "unknown",
                 "units": units, "journal": journal, "unavailable": []}
            )  # fmt: skip

        general, exec_line = [{"message": "general"}], [{"message": "kept line"}]
        text = section(
            [
                ("09-check", denial(general)),
                ("09-reboot", denial(exec_line, ["system x.service"])),
                ("11-prod-audit", self.line() + "\n" + denial([])),
            ]
        )
        self.assertIn("kept line", text)
        self.assertEqual(text.count("### unknown: PID 7, system x.service"), 1)
        self.assertNotIn("general", text)

    def test_a_daemon_or_boot_that_changed_starts_the_counters_again(self):
        for changed in ({"boot": "b"}, {"pid": "b"}, {"started_usec": 4}):
            with self.subTest(changed=changed):
                text = section(
                    [("a", self.line()), ("b", self.line(evictions=9, **changed))]
                )
                self.assertNotIn("(+4)", text)
        text = section([("a", self.line()), ("b", self.line(evictions=1))])
        self.assertIn("1 (lower than before)", text)

    def test_a_damaged_line_is_named_and_the_rest_still_reported(self):
        damaged = (
            'FAPOLICYD_SAMPLE {"boot":', 'FAPOLICYD_DENIAL {"time": private',
            "FAPOLICYD_SAMPLE {}", "FAPOLICYD_DENIAL [REDACTED]", "FAPOLICYD_SAM",
            self.line(evictions="private"),
        )  # fmt: skip
        for line in damaged:
            with self.subTest(line=line):
                clean, text = finished_run(line + "\n" + self.line() + "\n")
                self.assertEqual(clean, "DENIAL" not in line)
                self.assertIn("11-prod-audit: an unreadable evidence line", text)
                self.assertIn("evidence is incomplete", text)
                self.assertIn("| 5 | 0 | 4 |", text)
                self.assertNotIn("private", text)

    def test_the_install_probe_counts_its_own_denials(self):
        event = "FAPOLICYD_DENIAL " + json.dumps(
            {"id": "1.0:2", "time": 1.0, "pid": 7, "owner": "unknown", "units": [],
             "journal": [], "unavailable": []}
        )  # fmt: skip
        self.assertFalse(finished_run(event)[0])
        self.assertTrue(finished_run(event, install_probe=True)[0])

    def test_a_failed_collection_is_visible_and_other_runs_get_no_section(self):
        self.assertEqual(section([("01-x", "FAPOLICYD other\n")]), "")
        text = section([("11-x", "FAPOLICYD_SAMPLE unavailable: failed")])
        self.assertIn("- 11-x: FAPOLICYD_SAMPLE unavailable: failed", text)


class RemoteStepTests(unittest.TestCase):
    def audit_step(
        self, audit, collected="echo SAMPLE", auditd="return 0", role="PROD"
    ):
        block = shell_code(REMOTE, action="audit|audit-check|launch-audit-check")
        script = (
            "set -euo pipefail\nrun_started=123\naction=audit-check\n"
            f"role={role}\nservice_user=x\n"
            "health_launch_diagnostics() { :; }\n"
            f"sudo() {{ {auditd}; }}\n"
            f"audit_events() {{ echo mode=$1; {audit}; }}\n"
            f"fapolicyd_evidence() {{ {collected}; }}\n"
            + shell_code(REMOTE, function="audit_with_evidence")
            + block
        )
        return subprocess.run(
            ["bash", "-c", script], capture_output=True, text=True, check=False
        )

    def test_a_failed_check_keeps_its_failure_and_still_collects(self):
        for case in (
            {"audit": "echo 'FAIL: events' >&2; return 1"},
            {"audit": "return 0", "auditd": "return 3"},
        ):
            with self.subTest(case=case):
                result = self.audit_step(**case)
                self.assertNotEqual(result.returncode, 0)
                self.assertLess(
                    result.stdout.index("SAMPLE"), result.stdout.index("mode=check")
                )
        self.assertEqual(self.audit_step("return 0").returncode, 0)
        self.assertNotIn("SAMPLE", self.audit_step("return 0", role="DEV").stdout)

    def test_no_step_checks_the_audit_without_the_evidence(self):
        calls = [
            line.strip() for line in REMOTE.splitlines() if "audit_events " in line
        ]
        calls = [line for line in calls if not line.startswith("#")]
        self.assertEqual(calls, ['audit_events "$1"'])
        self.assertEqual(REMOTE.count("    audit_with_evidence check\n"), 2)

    def test_a_broken_collection_is_reported_without_a_verdict(self):
        function = shell_code(REMOTE, function="fapolicyd_evidence")
        result = subprocess.run(
            ["bash", "-c", "set -euo pipefail\nrun_started=1\nservice_user=x\n"
             "fapolicyd_evidence_source() { echo x; }\nsudo() { cat >/dev/null; return 1; }\n"
             + function + "\nfapolicyd_evidence"],
            capture_output=True, text=True, check=False,
        )  # fmt: skip
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("FAPOLICYD_SAMPLE unavailable", result.stdout)

    def test_the_reboot_step_collects_before_it_schedules_the_reboot(self):
        block = shell_code(REMOTE, action="reboot")
        self.assertLess(
            block.index("    fapolicyd_evidence\n"), block.index("systemctl reboot")
        )


if __name__ == "__main__":
    unittest.main()
