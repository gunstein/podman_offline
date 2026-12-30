"""The production manual stays in step with the commands it tells the operator to type.

docs/PRODUCTION-INSTALL.md is printed and followed literally.
These checks catch a renamed option, a changed prompt or a changed "next"
line in tools/ that the manual does not follow. They do not run the
procedure; the --rpm-manual lab scenario runs the blocks with an operator ID
literally. Nothing automated runs the ones that prepare a new server.
"""

import re
import shlex
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from deployment import arguments

from helpers.product_fixture import WORKER, ProductFixture

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tools"))
import admin  # pyright: ignore[reportMissingImports] - tools/ is added above
import runtime  # pyright: ignore[reportMissingImports] - tools/ is added above

MANUAL = ROOT / "docs/PRODUCTION-INSTALL.md"
PRODUCT = "myproduct"  # the manual's example product name
# What a minimal installation lacked; dnf adds what these need.
OS_PACKAGES = [
    "python3-pyyaml",
    "podman",
    "fapolicyd",
    "rpm-plugin-fapolicyd",
    "policycoreutils-python-utils",
]


def blocks(kind):
    return re.findall(r"```" + kind + r"\n(.*?)\n```", MANUAL.read_text(), re.DOTALL)


def commands():
    """Each line of the manual's sh blocks: what the operator types."""
    return [line for block in blocks("sh") for line in block.splitlines()]


def operator_blocks():
    """{step ID: the command printed for it}."""
    return dict(
        re.findall(
            r"<!-- operator: ([a-z0-9-]+) -->\n```sh\n(.*?)\n```",
            MANUAL.read_text(),
            re.DOTALL,
        )
    )


class TypedCommandTests(unittest.TestCase):
    """What Bash makes of the printed lines, beside files a pattern would match."""

    DISABLED = "--disablerepo=*"
    EXCEPTION = "--setopt=localpkg_gpgcheck=0"

    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.delivery = self.root / "delivery from supplier"
        self.delivery.mkdir()
        for name in (
            "tools.rpm",
            "tools-0.3.1-1.noarch.rpm",  # an earlier delivery's
            "tools-api-1.2.3-1-1.2.3-1.noarch.rpm",  # a component called tools-api
        ):
            (self.delivery / ("cedar-" + name)).write_text("")
        # A file the unquoted star would become.
        (self.delivery / "--disablerepo=every").write_text("")
        commands = self.root / "bin"
        commands.mkdir()
        for name in ("sudo", "rpm"):
            stub = commands / name
            stub.write_text('#!/bin/bash\nprintf "%s\\n" "${0##*/}" "$@" > "$RECORD"\n')
            stub.chmod(0o755)

    def typed(self, line):
        """The words the command receives when line is typed in the delivery."""
        line = line.replace("myproduct", "cedar")
        line = line.replace("/mnt", shlex.quote(str(self.delivery)))
        record = self.root / "record"
        subprocess.run(
            ["bash", "-c", line],
            cwd=str(self.delivery),
            env={
                "PATH": f"{self.root / 'bin'}:/usr/bin:/bin",
                "RECORD": str(record),
            },
            check=True,
        )
        return record.read_text().splitlines()

    def test_the_first_command_names_one_file_and_no_repository(self):
        printed = operator_blocks()
        medium, copied = f"{self.delivery}/cedar-tools.rpm", "./cedar-tools.rpm"
        dnf = ["sudo", "dnf", self.DISABLED]
        for step, expected in (
            ("tools-copy", [*dnf, "install", copied]),
            ("tools", [*dnf, "install", medium]),
            ("tools-exception", [*dnf, self.EXCEPTION, "install", medium]),
            ("tools-reinstall", [*dnf, self.EXCEPTION, "reinstall", medium]),
            ("tools-file-version", ["rpm", "-qp", medium]),
            ("tools-version", ["rpm", "-q", "cedar-tools"]),
            ("admin-copy", ["sudo", "cedar-admin", "."]),
            ("admin", ["sudo", "cedar-admin", str(self.delivery)]),
        ):
            with self.subTest(step=step):
                self.assertEqual(self.typed(printed[step]), expected)
        # The form for a copied delivery the repair tells the reader to write.
        for step in ("tools-exception", "tools-reinstall", "tools-file-version"):
            line = printed[step].replace("/mnt/", "./")
            self.assertEqual(self.typed(line)[-1], copied)
        # A pattern would have named two more files.
        pattern = printed["tools-copy"].replace("tools.rpm", "tools*.rpm")
        self.assertEqual(len(self.typed(pattern)), len(dnf) + 1 + 3)


SFTP_SERVER = next(
    (
        path
        for path in (
            "/usr/libexec/openssh/sftp-server",
            "/usr/lib/openssh/sftp-server",
        )
        if Path(path).exists()
    ),
    None,
)


class CopiedDeliveryTests(unittest.TestCase):
    """The lines for a copied delivery, run in a home directory of their own."""

    def line(self, start):
        """The one command in the text that begins with start."""
        found = set(
            re.findall(r"`(" + re.escape(start) + r"[^`]*)`", MANUAL.read_text())
        )
        self.assertEqual(len(found), 1, found)
        return found.pop()

    def test_the_copy_lines_are_exactly_these(self):
        # A source ending in /. would give the private directory the mode of the
        # supplier's folder, and older scp refuses it.
        for start, expected in (
            ("mkdir -m 700 ", 'mkdir -m 700 "$HOME/delivery"'),
            (
                "scp -r from-supplier",
                "scp -r from-supplier admin@server1.example.org:delivery/",
            ),
            ('cd "', 'cd "$HOME/delivery/from-supplier"'),
        ):
            with self.subTest(start=start):
                self.assertEqual(self.line(start), expected)

    @unittest.skipUnless(
        shutil.which("scp") and SFTP_SERVER, "needs scp and OpenSSH's sftp-server"
    )
    def test_the_copy_keeps_the_directory_private(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            home, supplier = root / "home", root / "laptop/from-supplier"
            home.mkdir()
            (supplier / "platform").mkdir(parents=True)
            (supplier / "myproduct-tools.rpm").write_text("")
            supplier.chmod(0o755)
            # In place of ssh: the server's side of scp, in the home directory.
            ssh = root / "ssh"
            ssh.write_text(
                f"#!/bin/bash\ncd {shlex.quote(str(home))} || exit\n"
                f'[[ " $* " != *" -s "* ]] || exec {SFTP_SERVER}\n'
                'exec bash -c "${*: -1}"\n'
            )
            ssh.chmod(0o755)

            def run(line, cwd):
                return subprocess.run(
                    ["bash", "-c", line],
                    cwd=str(cwd),
                    env={"PATH": "/usr/bin:/bin", "HOME": str(home)},
                    stdin=subprocess.DEVNULL,
                    stdout=subprocess.PIPE,
                    check=True,
                )

            run(self.line("mkdir -m 700 "), home)
            copy = self.line("scp -r from-supplier")
            run(copy.replace("scp ", f"scp -q -S {ssh} ", 1), supplier.parent)
            self.assertEqual((home / "delivery").stat().st_mode & 0o777, 0o700)
            listed = run(self.line('cd "') + " && ls", home).stdout.decode().split()
            self.assertEqual(listed, ["myproduct-tools.rpm", "platform"])

    def test_the_deletion_names_only_the_delivery_directory(self):
        # Compared, never run: a mistake in the text must not delete anything here.
        # Relative, so that a forgotten name is an error and not the home directory.
        self.assertEqual(self.line("ls delivery"), "ls delivery")
        self.assertEqual(self.line("rm -r --"), "rm -r --interactive=once delivery")

    def test_the_copy_is_deleted_only_after_the_last_step_that_needs_it(self):
        manual = MANUAL.read_text()
        (row,) = [r for r in manual.splitlines() if r.startswith("| Remove old rel")]
        self.assertIn("do not delete its copy before that", row)
        deletion = manual.index("`rm -r --")
        self.assertLess(manual.index("\n## 7."), deletion)
        self.assertLess(deletion, manual.index("\n## 8."))
        text = manual[manual.index("### Delete a copied delivery") : deletion]
        self.assertIn("PASS: myproduct completed", text)
        self.assertIn("old\nreleases", text)


class ShortVersionTests(unittest.TestCase):
    """The table first in the manual repeats the steps; it must not differ from them."""

    def setUp(self):
        manual = MANUAL.read_text()
        start = manual.index("## The short version")
        end = manual.index("## Before you begin")
        self.short, self.steps = manual[start:end], manual[end:]

    def step(self, number):
        start = self.steps.index(f"\n## {number}. ")
        return self.steps[start : self.steps.index(f"\n## {number + 1}. ")]

    def test_every_line_to_type_is_the_line_of_its_step(self):
        printed = operator_blocks()
        rows = [
            [cell.strip() for cell in row.strip("|").split(" | ")]
            for row in self.short.splitlines()
            if re.match(r"\| \d", row)
        ]
        typed = [(row[0], re.findall(r"`([^`]+)`", row[2])) for row in rows]
        self.assertEqual(
            [entry for entry in typed if entry[0][0] != "1"],
            [
                ("2, **new server only**", [printed["tools-copy"]]),
                ("3", [printed["admin-copy"]]),
                ("5 and 7", [printed["runtime"]]),
                ("7", []),
            ],
        )
        copying = [line for number, lines in typed if number == "1" for line in lines]
        self.assertEqual(len(copying), 4)
        for line in copying:
            self.assertIn(f"`{line}`", self.step(1))
        self.assertIn(f"`{printed['runtime-environment']}`", self.short)

    def test_each_result_is_what_its_step_says(self):
        for number, result in (
            (2, "Complete!"),
            (3, "PASS: myproduct-admin completed"),
            (7, "PASS: myproduct completed"),
        ):
            with self.subTest(number=number):
                self.assertIn(f"`{result}` |", self.short)
                self.assertIn(result, self.step(number))

    def test_the_sections_it_names_exist(self):
        for heading in re.findall(r'"([A-Z][a-z ]+)"', self.short):
            self.assertIn(f"\n## {heading}\n", "\n" + self.steps)


class ManualTests(unittest.TestCase):
    def test_the_os_packages_come_from_a_repository_or_the_signed_image(self):
        lines = [shlex.split(line) for line in commands()]
        repository, image = (
            words
            for words in lines
            if words[:2] == ["sudo", "dnf"] and OS_PACKAGES[0] in words
        )
        self.assertEqual(repository, ["sudo", "dnf", "install", *OS_PACKAGES])
        self.assertEqual(
            image,
            [
                "sudo",
                "dnf",
                "--setopt=gpgcheck=1",
                "--repofrompath=os1,/media/BaseOS",
                "--repofrompath=os2,/media/AppStream",
                "--repo=os1,os2",
                "install",
                *OS_PACKAGES,
            ],
        )
        # The key comes from the installed system, not from the image, and first.
        self.assertEqual(
            lines[lines.index(image) - 1],
            ["sudo", "rpm", "--import", "/etc/pki/rpm-gpg/RPM-GPG-KEY-oracle"],
        )

    def test_the_manual_lists_every_package_the_preflight_requires(self):
        manual = MANUAL.read_text()
        listed = manual[manual.index("- **OS packages**") :].split("\n- **")[0]
        always = {"rpm", "dnf", "systemd"}  # part of every server
        for package in set(OS_PACKAGES) | set(admin.REQUIRED.values()) - always:
            self.assertIn(f"`{package}`", listed)

    def test_every_product_command_parses_with_the_real_parser(self):
        checked = []
        for line in commands():
            words = shlex.split(line)
            if words[:2] == ["sudo", PRODUCT + "-admin"]:
                parser, rest = admin.parser(PRODUCT), words[2:]
            elif words[:1] == [PRODUCT]:
                parser, rest = runtime.parser(PRODUCT), words[1:]
            else:
                continue
            with self.subTest(line=line):
                arguments.parse(parser, rest)
                checked.append(line)
        # The manual's ordinary tasks: a delivery (credentials included) and
        # the runtime command.
        self.assertIn("sudo myproduct-admin /mnt", checked)
        self.assertIn("sudo myproduct-admin .", checked)
        self.assertFalse([line for line in checked if "--credentials" in line])
        self.assertIn("myproduct", checked)
        self.assertIn("myproduct --environment prod1", checked)

    def test_every_prompt_shown_is_a_question_the_tools_ask(self):
        source = (ROOT / "tools/admin.py").read_text() + (
            ROOT / "tools/runtime.py"
        ).read_text()
        questions = set(re.findall(r'ask\(\s*"([^"]+)"', source))
        # A prompt line is "<question> [<default>]: <answer>"; output lines
        # start with [OK] or PASS:.
        shown = [
            match.group(1)
            for block in blocks("text")
            for match in re.finditer(
                r"^(?!\[OK\]|PASS:)(.+?)(?: \[[^\]]*\])?:(?: |$)", block, re.MULTILINE
            )
        ]
        self.assertEqual(sorted(set(shown)), sorted(questions))

    def test_every_manual_section_a_message_names_exists(self):
        source = (
            "".join(
                (ROOT / "tools" / name).read_text()
                for name in ("admin.py", "runtime.py")
            )
            + (ROOT / "deployment/certificates.py").read_text()
        )
        # One text from literals on several lines.
        source = re.sub(r"[\"']\n\s+f?[\"']", "", source)
        cited = set(re.findall(r'see \\?"([^"\\]+)\\?" in the manual', source))
        headings = set(
            re.findall(r"^#+ (?:\d+\. )?(.+)$", MANUAL.read_text(), re.MULTILINE)
        )
        self.assertEqual(
            cited,
            {
                "If a command stops",
                "Before you begin",
                "Place the environment file",
                "Remove a component",
                "Replace a certificate",
            },
        )
        self.assertLessEqual(cited, headings)

    def test_the_credentials_lines_of_the_admin_command_are_the_manual_lines(self):
        # test_admin checks that the command prints these lines; their absence
        # is how an operator sees tools older than the manual.
        manual = MANUAL.read_text()
        self.assertIn(
            "`[OK] credentials are in /var/lib/myproduct/incoming for produser`", manual
        )
        self.assertIn("`[OK] incoming/...`", manual)
        self.assertIn("is already there", manual)

    def test_a_new_server_is_sent_to_the_tools_line_and_nowhere_else(self):
        manual = MANUAL.read_text()
        step3 = manual[manual.index("## 3. ") : manual.index("## 4. ")]
        stops = manual[manual.index("## If a command stops") :]
        stop = "`sudo: myproduct-admin: command not found`"
        # The note beside the admin command and the stops table row.
        self.assertIn(stop, step3)
        self.assertIn(stop + " (step 3)", stops)
        self.assertIn(
            '"Repair the tools"', stops[: stops.index("### Repair the tools")]
        )
        # The tools line downgrades newer tools: the manual forbids it where
        # the tools are installed and sends newer installed tools to the supplier.
        step2 = manual[manual.index("## 2. ") : manual.index("## 3. ")]
        self.assertIn("new server only", step2)
        warning = "Never run this line where the tools are installed"
        self.assertIn(warning, step2)
        self.assertLess(step2.index(warning), step2.index("```sh"))
        self.assertIn('The one exception is "Repair the tools"', step2)
        # The general advice to repeat a stopped command excepts the tools line.
        self.assertNotIn("Every command in this manual can be repeated", manual)
        advice = stops[: stops.index("| Message (beginning)")]
        self.assertIn("The one exception is the tools line in step 2", advice)
        self.assertIn('Follow "Repair the tools"', advice)
        self.assertIn(
            "a newer version than the delivered file | stop; ask the supplier", stops
        )

    def test_the_unsigned_packages_need_acceptance_where_signing_is_required(self):
        before = MANUAL.read_text().split("## 1. ")[0]
        self.assertIn("`localpkg_gpgcheck=1`", before)
        self.assertIn("until the security\nadministrator has accepted", before)
        self.assertIn("exactly one `myproduct-tools.rpm`", before)
        # The exception is behind the refusal, never in the ordinary steps.
        printed = operator_blocks()
        for step in ("tools", "tools-copy"):
            self.assertNotIn("gpgcheck", printed[step])
        manual = MANUAL.read_text()
        refused = manual.index("| dnf: `Package myproduct-tools.rpm is not signed`")
        self.assertLess(refused, manual.index("<!-- operator: tools-exception -->"))
        self.assertNotIn("--nogpgcheck", manual)
        # Only the message for this unsigned file leads to the exception.
        rows = [row for row in manual.splitlines() if row.startswith("| dnf: ")]
        (unsigned,) = [r for r in rows if "Unsigned packages where signing" in r]
        self.assertTrue(
            unsigned.startswith("| dnf: `Package myproduct-tools.rpm is not signed` ")
        )
        self.assertNotIn("GPG check", unsigned)
        (other,) = [r for r in rows if "GPG check FAILED" in r]
        self.assertIn("Stop and ask the security administrator", other)
        # The reader learns what the repair line needs before typing it.
        repair = manual[manual.index("### Repair the tools") :]
        self.assertLess(
            repair.index("has accepted unsigned packages for the whole"),
            repair.index("<!-- operator: tools-reinstall -->"),
        )

    def test_the_checked_upgrade_of_older_tools_can_be_answered(self):
        """Step 2's answers must accept what the repair table sends there."""
        manual = MANUAL.read_text()
        (row,) = [
            line
            for line in manual.splitlines()
            if line.startswith("| an older version than the delivered file")
        ]
        self.assertIn("step 2", row)
        self.assertIn("under `Upgrading:`", row)
        step = manual[manual.index("## 2.") : manual.index("## 3.")]
        accepted = step[step.index("Answer `y` only") : step.index("In every other")]
        self.assertIn("`Installing:` on a new server", accepted)
        self.assertRegex(accepted, r'`Upgrading:` when "Repair the tools" sent you')

    def test_the_next_line_of_the_admin_command_is_the_manual_line(self):
        # test_admin checks that the command prints this line for its account.
        self.assertIn(
            "[OK] next: log in as produser (at the console, or ssh "
            "produser@<server>) and run myproduct",
            MANUAL.read_text(),
        )


class BundledManualTests(ProductFixture):
    def test_every_bundle_ships_the_manual_with_working_links(self):
        self.product_name = "cedar"
        self.write_product(WORKER)
        (self.source / "docs").mkdir()
        for name in ("PRODUCTION-INSTALL.md", "PFX-CREDENTIALS.md"):
            shutil.copy2(ROOT / "docs" / name, self.source / "docs" / name)
        unpacked = self.build_and_unpack()["worker"]
        shutil.rmtree(str(self.source))
        manual = unpacked / "docs/PRODUCTION-INSTALL.md"
        self.assertEqual(manual.read_bytes(), MANUAL.read_bytes())
        for target in re.findall(r"\[[^\]]*\]\(([^)]+)\)", manual.read_text()):
            if "://" not in target:
                self.assertTrue(
                    (manual.parent / target.split("#")[0]).is_file(), target
                )


if __name__ == "__main__":
    unittest.main()
