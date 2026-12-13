"""A component's application file from its image's OCI labels (backlog 92).

The application builder, not this project, knows the application's version,
source commit and build time. It declares them on the image with three
standard OCI labels; this module turns them into the two lines of
<component>_version.txt, in the layout of the bundle root's file:

    <version>.<first 12 characters of the revision>
    <created, YYYY-MM-DDTHH:MM:SS, UTC>

The file is shown to people only; nothing reads it back for a decision, so
the version is not the component grammar (MinVer's 1.2.4-alpha.0.5 and
1.2.3+ci.5 are accepted) and is never compared.
"""

import datetime
import re

VERSION = "org.opencontainers.image.version"
REVISION = "org.opencontainers.image.revision"
CREATED = "org.opencontainers.image.created"
LABELS = (VERSION, REVISION, CREATED)

# A full Git commit ID: SHA-1 or SHA-256.
COMMIT = re.compile(r"[0-9a-f]{40}|[0-9a-f]{64}")
TIME = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}Z")


class LabelError(Exception):
    """A missing or invalid label; the message continues "image <name> ..."."""


def file_text(labels):
    """The application file's text from an image's labels (a dict or None).

    Raises LabelError naming the first missing or invalid label. Values are
    never shown: the message names the label and the expected form.
    """
    labels = labels or {}
    for label in LABELS:
        if label not in labels:
            raise LabelError(f"is missing {label}")
    version, revision, created = (labels[label] for label in LABELS)
    if not (
        isinstance(version, str)
        and version
        and version.isprintable()
        and not any(character.isspace() for character in version)
    ):
        raise LabelError(
            f"has an invalid {VERSION} (one word, without spaces or control characters)"
        )
    if not (isinstance(revision, str) and COMMIT.fullmatch(revision)):
        raise LabelError(
            f"has an invalid {REVISION} (a full Git commit ID: 40 or 64 "
            "lowercase hexadecimal characters)"
        )
    if not (isinstance(created, str) and TIME.fullmatch(created) and real(created)):
        raise LabelError(f"has an invalid {CREATED} (UTC, as YYYY-MM-DDTHH:MM:SSZ)")
    return f"{version}.{revision[:12]}\n{created[:-1]}\n"


def real(created):
    """The time exists (no month 13, 30 February or second 60)."""
    try:
        # TIME has matched, so the last character is Z; %z needs +0000 on 3.6.
        datetime.datetime.strptime(created[:-1] + "+0000", "%Y-%m-%dT%H:%M:%S%z")
    except ValueError:
        return False
    return True
