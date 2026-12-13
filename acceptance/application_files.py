"""Check build/versions/ after a lab dev start (backlog 92).

    application_files.py <versions dir> <images.yaml> <revision> <run start epoch>
                         <help version> <identity version>

Every expected value comes from the scenario, never from the product's
output: the demo images were built by this run's 03-build-images from the
checked-out revision, tagged with help's and identity's versions and
config/images.yaml's TODO_BACKEND_VER and WHOAMI_BACKEND_VER. Each file is
<version>.<first 12 of the revision>, then a UTC build time no earlier than
the run's start (less SLACK for the controller's and the VM's clocks) and no
later than now. app1 and app2 share one image, so their files are equal;
platform runs a stock image and has none.
"""

import datetime
import re
import sys
import time
from pathlib import Path

import yaml

SLACK = 300  # Seconds the DEV VM's clock may be behind the controller's.
TIME = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}")


def expected_versions(images, help_version, identity_version):
    todo = images["TODO_BACKEND_VER"]
    return {
        "identity": identity_version,
        "app1": todo,
        "app2": todo,
        "app3": images["WHOAMI_BACKEND_VER"],
        "help": help_version,
    }


def check(directory, images, revision, started, help_version, identity_version, now):
    """The failures, one line each; [] when every file is as expected."""
    versions = expected_versions(images, help_version, identity_version)
    names = (
        sorted(path.name for path in directory.iterdir()) if directory.is_dir() else []
    )
    wanted = sorted(component + "_version.txt" for component in versions)
    if names != wanted:
        return [f"build/versions holds {names}, expected {wanted}"]
    failures = []
    for component, version in versions.items():
        # Bytes, so a CR or a non-UTF-8 byte is not hidden by decoding.
        try:
            text = (directory / (component + "_version.txt")).read_bytes().decode()
        except UnicodeDecodeError:
            failures.append(f"{component}_version.txt is not UTF-8")
            continue
        lines = text.split("\n")
        if (
            len(lines) != 3
            or lines[2] != ""
            or lines[0] != f"{version}.{revision[:12]}"
        ):
            failures.append(
                f"{component}_version.txt does not start with {version}.{revision[:12]}"
                " in two lines"
            )
            continue
        try:
            if not TIME.fullmatch(lines[1]):
                raise ValueError
            built = (
                datetime.datetime.strptime(lines[1], "%Y-%m-%dT%H:%M:%S")
                .replace(tzinfo=datetime.timezone.utc)
                .timestamp()
            )
        except ValueError:
            failures.append(f"{component}_version.txt has no UTC build time")
            continue
        if not started - SLACK <= built <= now:
            failures.append(
                f"{component}_version.txt names a build time outside this run"
            )
    if (
        not failures
        and (directory / "app1_version.txt").read_bytes()
        != (directory / "app2_version.txt").read_bytes()
    ):
        failures.append("app1 and app2 run one image but their files differ")
    return failures


def main(arguments):
    directory, images, revision, started, help_version, identity_version = arguments
    failures = check(
        Path(directory),
        yaml.safe_load(Path(images).read_text()),
        revision,
        int(started),
        help_version,
        identity_version,
        int(time.time()),
    )
    for failure in failures:
        print("FAIL: " + failure)
    if failures:
        return 1
    print(
        "PASS: build/versions names each selected image's tag, revision "
        f"{revision[:12]} and its build time; app1 and app2 equal; none for platform"
    )
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
