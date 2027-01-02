"""Names of built releases, which end with the first digits of their content ID."""

import re
from pathlib import Path

# The content ID of a release that no build made.
CONTENT = "c0" * 32


def package_name(rpm):
    """The package, and so the release directory, of <name>-<version>-<build>.noarch.rpm."""
    return Path(rpm).name.rsplit("-", 2)[0]


def without_content(name):
    """A package or RPM file name without its content ID, which a test cannot know."""
    return re.sub(r"(-[1-9][0-9]*)-[0-9a-f]{12}(?=-|$)", r"\1", name)
