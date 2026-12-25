"""Build the worker fixture with the selected generation of tools and deployment code."""

import hashlib
import os
import shutil
import sys
from pathlib import Path

base = Path(__file__).resolve().parent
phase = sys.argv[1]
root = base / "old" if phase == "old" else Path.cwd()
sys.path[:0] = [str(root / "tools"), str(root)]
import admin
from helpers import product_fixture as pf
from platform_tests import test_admin as ta

pf.REPO = root
assert Path(ta.admin.__file__).resolve() == root / "tools/admin.py"
c = ta.AdminFixture()


def show(*args):
    print(os.getpid(), *args, file=sys.__stdout__, flush=True)


def digest(p):
    return hashlib.sha256(p.read_bytes()).hexdigest()


show(phase, admin.__file__, digest(Path(admin.__file__)))
try:
    c.setUp()
    if phase == "old":
        for rpm in (c.tools_rpm, c.release_rpm):
            shutil.copy2(rpm, base / "prior")
    else:
        shutil.copy2(c.tools_rpm, base / "only")
        shutil.copy2(c.release_rpm, base / "replacement")
        (c.source / "components/worker/files/notes.txt").write_text("v2 fixture\n")
        release, _ = c.build_rpms(build=2)
        shutil.copy2(release, base / "change2")
finally:
    c.doCleanups()
