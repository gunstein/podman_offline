"""Build app1's changed public SQL in an isolated checkout, retaining source state.

The isolated checkout supplies only the sources; the source checkout's own
bundle.build publishes into its dist/, so dist/rpm/'s rules apply: a build
is built once and the same content reuses its RPM (as HELP_BUILD in
remote.sh).
"""

import re
import subprocess
import sys
import tempfile
from pathlib import Path


def build_upgrade(source, version, revision):
    sys.path.insert(0, str(source))
    import bundle

    if not re.fullmatch(r"[0-9]+\.[0-9]+\.[0-9]+", version):
        raise RuntimeError("Invalid seed upgrade version")
    with tempfile.TemporaryDirectory(prefix="seed-upgrade-") as directory:
        release = Path(directory) / "release"
        subprocess.run(
            ["git", "clone", "--local", "--no-hardlinks", str(source), str(release)],
            check=True,
        )
        subprocess.run(
            ["git", "-C", str(release), "checkout", "-q", "--detach", revision],
            check=True,
        )
        # Only app1's version line in its component.yaml (backlog 99).
        declarations = release / "components/app1/component.yaml"
        text, count = re.subn(
            r"^version: '[^'\n]*'$",
            "version: '" + version + "'",
            declarations.read_text(),
            flags=re.MULTILINE,
        )
        if count != 1:
            raise RuntimeError("Expected exactly one app1 version line")
        declarations.write_text(text)
        sql = release / "components/app1/files/sql/010-reference.sql"
        text = sql.read_text()
        if text.count("'release-v1'") != 1:
            raise RuntimeError("Expected exactly one reference release marker")
        sql.write_text(text.replace("'release-v1'", "'release-v2'"))
        changed = (
            subprocess.check_output(["git", "-C", str(release), "diff", "--name-only"])
            .decode()
            .splitlines()
        )
        if sorted(changed) != [
            "components/app1/component.yaml",
            "components/app1/files/sql/010-reference.sql",
        ]:
            raise RuntimeError(
                "Seed upgrade must change exactly app1 version and reference SQL"
            )
        bundle.ROOT = release
        bundle.STAGE = Path(directory) / "stage"
        # The source's dist/: one build machine's dist/rpm/ with every build's record.
        bundle.DIST = source / "dist"
        # The ordinary component-only build: ./build-bundle.sh app1 --build 1
        # (build 1 of the new version, backlog 88).
        bundle.build(["app1"], build="1")
    print("PASS: isolated app1 SQL upgrade; source checkout unchanged")


if __name__ == "__main__":
    build_upgrade(Path(sys.argv[1]).resolve(), *sys.argv[2:])
