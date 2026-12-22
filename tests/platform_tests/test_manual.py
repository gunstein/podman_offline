"""The production manual stays in step with the commands it tells the operator to type.

docs/PRODUCTION-INSTALL.md is printed and followed literally.
These checks catch a renamed option, a changed prompt or a changed "next"
line in tools/ that the manual does not follow. They do not run the
procedure; the --rpm-manual lab scenario runs its blocks literally.
"""

import re
import shlex
import shutil
import sys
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


def blocks(kind):
    return re.findall(r"```" + kind + r"\n(.*?)\n```", MANUAL.read_text(), re.DOTALL)


def commands():
    """Each line of the manual's sh blocks: what the operator types."""
    return [line for block in blocks("sh") for line in block.splitlines()]


class ManualTests(unittest.TestCase):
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
        source = "".join(
            (ROOT / "tools" / name).read_text() for name in ("admin.py", "runtime.py")
        )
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
            "a newer version than the file in `/mnt` | stop; ask the supplier", stops
        )

    def test_the_unsigned_packages_need_acceptance_where_signing_is_required(self):
        before = MANUAL.read_text().split("## 1. ")[0]
        self.assertIn("`localpkg_gpgcheck=1`", before)
        self.assertIn("security administrator's acceptance", before)
        self.assertIn("exactly one `myproduct-tools-", before)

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
