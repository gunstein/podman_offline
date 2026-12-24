"""Scoped text substitution for Secret recipes, ConfigMap data and Quadlet names.

Three placeholder sources: @@NAME@@ a setting, @@secret:<id>/<key>@@ a
Secret's key, and @@$NAME@@ a variable of the process environment
(environment_value). @@@@ is a literal @@.

Every template is read once, left to right, by one pattern (PART): at each
@@ an escape @@@@ is tried before a placeholder @@...@@, so @@@@NAME@@@@ is
the text @@NAME@@, never a placeholder. The result is output: nothing parses
it again, and an inserted value (a setting, a variable, a secret) is never
template source. @@sha256:<id>/<key>@@ (DIGEST) is no placeholder in a text:
it is allowed only as a whole ENVIRONMENT value.

The recipes (config["SECRET_TEMPLATES"], Secret name -> key -> text) come only
from ENVIRONMENT and MOUNTS (environment.with_recipes, mounts.with_recipes) in
the transient effective config; no config file may contain them. Validation
only needs names and config, not credential bytes. Materialization uses the
already loaded file Secrets, so no derived credential has its own file.
"""

import base64
import re
import unicodedata

import yaml

from . import common

# An escape first, then a placeholder: the one way templates are read.
ESCAPE = "@@@@"
PART = re.compile(r"@@@@|@@(.*?)@@", re.DOTALL)
CONFIG_NAME = re.compile(r"[A-Z0-9_]+\Z")
SECRET_REF = re.compile(r"secret:([a-z0-9-]+)/([-._a-zA-Z0-9]+)\Z")
# A whole ENVIRONMENT value: the SHA-256 of a secret identity delivers.
DIGEST = re.compile(r"@@sha256:([a-z0-9-]+)/([-._a-zA-Z0-9]+)@@\Z")
# @@$NAME@@: a variable of the process environment.
ENVIRONMENT_NAME = re.compile(r"\$([A-Za-z_][A-Za-z0-9_]*)\Z")


def environment_name(inner, where):
    """The NAME of @@$NAME@@ (inner is the text between the @@)."""
    match = ENVIRONMENT_NAME.fullmatch(inner)
    if not match:
        raise common.DeployError(
            f"{where}: invalid environment variable in @@$...@@; use @@$NAME@@ with "
            "letters, digits and _, not starting with a digit"
        )
    return match[1]


def environment_value(name, where):
    """The value of one referenced variable, as text; never shown in a message.

    Only this name is read from common.ENVIRON. A value is text and is never
    read as a placeholder, so one containing @@ is refused.
    """
    if name not in common.ENVIRON:
        raise common.DeployError(
            f"{where}: environment variable {name} is not set; export it in the "
            f"shell that runs this command (export {name}=...), then run the "
            "command again"
        )
    value = common.ENVIRON[name]
    if "@@" in value:
        raise common.DeployError(
            f"{where}: environment variable {name} contains @@; its value is used "
            "as plain text, so remove the @@"
        )
    return value


def placeholders(text):
    """text's placeholder matches, left to right; an escape @@@@ is none."""
    return [match for match in PART.finditer(text) if match[0] != ESCAPE]


def malformed(text):
    """Whether an @@ in text is neither an escape nor part of a placeholder."""
    return "@@" in PART.sub("", text)


def environment_text(text, where):
    """text with its @@$NAME@@ references resolved; everything else as written.

    For checks and the environment record, never for output: escapes and
    the other placeholders stay, so the text is still the template it was.
    A resolved value is never read again (environment_value).
    """

    def replacement(match):
        if match[0] == ESCAPE or not match[1].startswith("$"):
            return match[0]
        return environment_value(environment_name(match[1], where), where)

    return PART.sub(replacement, text)


def setting_text(text, where):
    """A setting's final text: @@$NAME@@ resolved and @@@@ made @@, once.

    A setting is no template for other settings or secrets, so any other
    placeholder in it is refused (render.resolve_settings).
    """

    def resolve(group, field):
        if group is not None or not field.startswith("$"):
            raise common.DeployError(
                f"{where}: a setting may use only @@$NAME@@, and @@@@ for a literal @@"
            )
        return environment_value(field[1:], where)

    return substitute(text, resolve, where)


def declarations(config):
    """Check recipe shape and resource collisions without opening any file."""
    recipes = config.get(common.SECRET_TEMPLATES, {})
    if not isinstance(recipes, dict):
        raise common.DeployError("Secret recipes must be a map of Secret names")
    for name, values in recipes.items():
        if not isinstance(name, str) or not common.ID.fullmatch(name):
            raise common.DeployError(f"Invalid Secret name {name!r}")
        if any(
            name in config.get(group, {})
            for group in (common.SECRET_FILES, common.VOLUME_FILES)
        ):
            raise common.DeployError(
                f"Secret {name} (from ENVIRONMENT or MOUNTS) has the same name "
                "as a SECRET_FILES or VOLUME_FILES ID; rename that ID"
            )
        if not isinstance(values, dict) or not values:
            raise common.DeployError(f"Secret {name} must have at least one key")
        for key, text in values.items():
            if not isinstance(key, str) or not common.SECRET_KEY.fullmatch(key):
                raise common.DeployError(f"Secret {name} has an invalid key")
            if not isinstance(text, str):
                raise common.DeployError(f"Secret {name} key {key} must be text")
    return recipes


def reference(match, where):
    """Classify one placeholder without including arbitrary text in diagnostics.

    (group, field): a Secret's (ID, key), or (None, name) for a setting; an
    environment variable is (None, "$NAME"), which config_value resolves.
    """
    name = match[1]
    secret = SECRET_REF.fullmatch(name)
    if secret:
        return secret[1], secret[2]
    if CONFIG_NAME.fullmatch(name):
        return None, name
    if name.startswith("$"):
        return None, "$" + environment_name(name, where)
    raise common.DeployError(f"{where}: unknown or nested placeholder")


def tokens(text, where):
    """Check syntax and expose names for declaration-only dependency checks.

    Escapes are text, not placeholders: @@@@secret:db/password@@@@ names no
    secret.
    """
    if malformed(text):
        raise common.DeployError(f"{where}: malformed placeholder")
    return [(match,) + reference(match, where) for match in placeholders(text)]


def substitute(text, resolve, where):
    """One non-recursive pass; the caller supplies the allowed sources/policy.

    @@@@ becomes @@ and each placeholder its value, in one left-to-right
    scan of text (PART); the output is never scanned again. An inserted
    value holding @@ is refused: it is not template source, so it cannot
    carry an escape, and it would read as an unresolved placeholder.
    """
    tokens(text, where)

    def replacement(match):
        if match[0] == ESCAPE:
            return "@@"
        value = resolve(*reference(match, where))
        if "@@" in value:
            raise common.DeployError(f"{where}: unresolved placeholder marker")
        return value

    return PART.sub(replacement, text)


def config_value(config, name, where):
    """Only string/integer inputs can participate in composed text.

    "$NAME" (reference) is the process environment's variable, not a setting.
    """
    if name.startswith("$"):
        return environment_value(name[1:], where)
    value = config.get(name)
    if isinstance(value, bool) or not isinstance(value, (str, int)):
        raise common.DeployError(
            f"{where}: Missing {name} or non-text/integer config input"
        )
    return str(value)


def config_text(text, config, where):
    """Compose public text without access to file contents or Secret values."""

    def resolve(group, field):
        if group is not None:
            raise common.DeployError(
                f"{where}: secret placeholder is forbidden in ConfigMap data; use ENVIRONMENT"
            )
        return config_value(config, field, where)

    return substitute(text, resolve, where)


def check_text(value, where, source):
    """Reject ambiguous input rather than pretend to escape every target format."""
    try:
        value.encode("utf-8")
    except UnicodeError:
        raise common.DeployError(f"{where}: invalid UTF-8 text from {source}") from None
    if (
        value != value.strip()
        or any(c in ";\"'" or unicodedata.category(c) == "Cc" for c in value)
        or "@@" in value
    ):
        raise common.DeployError(f"{where}: unsafe substituted text from {source}")


def digests(config):
    """The (Secret ID, key) pairs whose SHA-256 the recipes use, sorted."""
    return sorted(
        {
            DIGEST.fullmatch(text).groups()
            for values in declarations(config).values()
            for text in values.values()
            if DIGEST.fullmatch(text)
        }
    )


def secret_text(content, where, source):
    """The text @@secret:...@@ inserts for a file's bytes, checked."""
    try:
        value = content.decode("utf-8").rstrip("\n")
    except UnicodeError:
        raise common.DeployError(
            f"{where}: missing or invalid UTF-8 source {source}"
        ) from None
    if not value:
        raise common.DeployError(f"{where}: empty source {source}")
    check_text(value, where, source)
    return value


def validate(config, source_keys):
    """Check recipes using names and config only, never credential bytes."""
    for name, values in declarations(config).items():
        for key, text in values.items():
            if DIGEST.fullmatch(text):
                continue  # Another component's secret: deploy.secret_digests.
            where = f"Secret {name} key {key}"

            def resolve(group, field, where=where):
                if group is None:
                    value = config_value(config, field, where)
                    check_text(value, where, field)
                    return value
                available = source_keys.get(group)
                # As in render.secret_keys/check_secret_keys, None means unknown
                # keys until the operator supplies the declared file source.
                if group not in config.get(common.SECRET_FILES, {}) or (
                    available is not None and field not in available
                ):
                    raise common.DeployError(
                        f"{where}: missing declared source SECRET_FILES.{group}/{field}"
                    )
                return "declared"  # Check the actual bytes only after materialization.

            substitute(text, resolve, where)


def references(config):
    """Source Secrets used only by a recipe still count as consumed resources."""
    return {
        ("Secret", group)
        for name, values in declarations(config).items()
        for key, text in values.items()
        if not DIGEST.fullmatch(text)
        for _, group, _ in tokens(text, f"Secret {name} key {key}")
        if group is not None
    }


def documents(config, file_documents, digest_values=None):
    """Compose Opaque Secrets from already loaded file bytes, with no writes/logs.

    digest_values holds the text of each digests(config) pair.
    """
    sources = {doc["metadata"]["name"]: doc["data"] for doc in file_documents}
    result = []
    for name, values in declarations(config).items():
        data = {}
        for key, text in values.items():
            where = f"Secret {name} key {key}"

            def resolve(group, field, where=where):
                source = field if group is None else f"SECRET_FILES.{group}/{field}"
                if group is None:
                    value = config_value(config, field, where)
                    check_text(value, where, source)
                    return value
                try:
                    content = base64.b64decode(sources[group][field])
                except (KeyError, ValueError):
                    raise common.DeployError(
                        f"{where}: missing or invalid UTF-8 source {source}"
                    ) from None
                return secret_text(content, where, source)

            digest = DIGEST.fullmatch(text)
            if digest:
                value = digest_values[digest.groups()]
            else:
                value = substitute(text, resolve, where)
            data[key] = base64.b64encode(value.encode("utf-8")).decode("ascii")
        doc = {
            "apiVersion": "v1",
            "kind": "Secret",
            "metadata": {"name": name},
            "type": "Opaque",
            "data": data,
        }
        if len(yaml.safe_dump(doc)) > common.MAX_SECRET_SIZE:
            raise common.DeployError(f"Secret {name} is too large for a Podman secret")
        result.append(doc)
    return result
