"""ENVIRONMENT in config.defaults.yaml: each container's environment.

ENVIRONMENT maps a container name to its variables. It ships with the release
and is read only from the release's components/<id>/config.defaults.yaml;
init-config never copies it to the operator's config.yaml
(render.merge_config), so a new release always brings its own environment.

Every value is the text written in the file; YAML does not turn it into a
number or a boolean. A line without a secret reference becomes data of the
generated ConfigMap <component>-<container>-env; a line with one becomes a key
of the generated Secret <component>-<container>-env-secret, composed by an
internal SECRET_TEMPLATES recipe (deployment/templates.py). The platform adds envFrom for both to the
container.

The recipes exist only in the transient effective config (with_recipes, from
render.effective_config) that validation and materialization both use; they
are never written to the operator's config.yaml. The ConfigMaps and envFrom
entries are added to the effective documents (apply, from
render.effective_documents) before the existing link and secret checks, so
those checks run unchanged.

A component uses only its own secrets: Secret IDs start with the component ID
(render.check_component_names). The one exception is Identity's
ApiResources__<n>__ApiSecrets__0__Value line, which names an API component's
secret; the platform delivers that value in <identity>-apis (registrations).

Overrides: the overrides block of config/dev.yaml, or a target
environment file /var/lib/<product>/state/<environment>.yaml,
adds or replaces single variables of named containers (read_overrides).
read() merges them into the release's declarations; every reader (catalog
derivation, recipes, ConfigMaps, the validate summary) receives the same
Overrides value, or None for the release's declarations alone. Bundles are
built without any environment: production applies the target's file at
deployment (deploy.sh install --environment <environment>).
"""

import collections
import re

import yaml

from . import common, templates

KEY = re.compile(r"[A-Za-z_][A-Za-z0-9_.-]*\Z")
# The one Identity variable that receives another component's secret (Duende).
API_SECRET_KEY = re.compile(r"ApiResources__(0|[1-9][0-9]*)__ApiSecrets__0__Value\Z")
# Its value: exactly one secret reference, @@secret:<id>/<key>@@.
WHOLE_SECRET = re.compile(r"@@secret:([a-z0-9-]+/[-._a-zA-Z0-9]+)@@\Z")

# Settings derived from client.yaml (render.with_client_settings).
CLIENT_SETTINGS = {"CLIENT_ID": "id", "CLIENT_BASE_PATH": "base_path"}
# One ENVIRONMENT line that names another component's secret; source names
# the file it comes from, for error messages.
ForeignLine = collections.namedtuple(
    "ForeignLine", "container key value secrets source"
)
# The selected overrides: path is the file shown in messages, components
# maps component -> container -> variable -> text, and selected is a target
# environment's component set (None in dev, which renders the
# whole source catalog).
Overrides = collections.namedtuple("Overrides", "path components selected")
# The component set of a target environment file.
COMPONENTS = "components"
# Plain YAML scalars that mean null; quoted text such as 'null' is text.
NULL = re.compile(r"(~|null|Null|NULL|)\Z")


class TextLoader(yaml.BaseLoader):
    """Reads every value as the written text and rejects duplicate keys."""

    def construct_mapping(self, node, deep=False):
        seen = set()
        for key_node, _ in node.value:
            key = self.construct_object(key_node, deep=deep)
            try:
                hash(key)
            except TypeError:
                # A sequence or mapping as a key: a YAML error with its line,
                # which load() reports without the text.
                raise yaml.constructor.ConstructorError(
                    None, None, "found unhashable key", key_node.start_mark
                ) from None
            if key in seen:
                raise yaml.constructor.ConstructorError(
                    None, None, f"duplicate key {key!r}", key_node.start_mark
                )
            seen.add(key)
        return super().construct_mapping(node, deep=deep)


class OverrideLoader(TextLoader):
    """TextLoader that returns None for a plain null, so overrides can refuse it.

    TextLoader reads `KEY:` and `KEY: null` as text ("" and "null"); an
    override must not turn a forgotten value into text, and there is no
    deletion syntax.
    """

    def construct_scalar(self, node):  # pyright: ignore[reportIncompatibleMethodOverride]
        if node.style is None and NULL.fullmatch(node.value):
            return None
        return super().construct_scalar(node)


def defaults_path(component):
    return common.ROOT / "components" / component / "config.defaults.yaml"


def configmap_name(component, container):
    return f"{component}-{container}-env"


def secret_name(component, container):
    return f"{component}-{container}-env-secret"


def owner_secret_name(component):
    """The Secret the platform renders for Identity's API secret lines."""
    return f"{component}-apis"


def secret_ids(value):
    """The SECRET_FILES IDs a value references with @@secret:<id>/<key>@@."""
    ids = []
    # An escaped @@@@secret:...@@@@ is text and names no secret.
    for match in templates.placeholders(value):
        reference = templates.SECRET_REF.fullmatch(match[1])
        if reference:
            ids.append(reference[1])
    return ids


def digest_secret(value):
    """The SECRET_FILES ID in a whole @@sha256:<id>/<key>@@ value, else None."""
    match = templates.DIGEST.fullmatch(value)
    return match[1] if match else None


def foreign_secrets(component, value):
    """Secret IDs in value that belong to another component."""
    return [name for name in secret_ids(value) if not name.startswith(component + "-")]


def read(component, env_overrides=None):
    """Return {container: {key: text}}: ENVIRONMENT plus the selected overrides.

    No secrets are read. env_overrides is an Overrides value or None.
    """
    return merge(read_defaults(defaults_path(component)), component, env_overrides)


def merge(environments, component, env_overrides):
    """Add or replace single variables; every other variable stays as declared.

    A name that differs from a declared one only in case is refused: .NET
    reads both as the same key, and there is no rule for which one wins.
    """
    overrides = (env_overrides.components if env_overrides else {}).get(component)
    if not overrides:
        return environments
    result = {container: dict(values) for container, values in environments.items()}
    for container, values in overrides.items():
        if not values:
            continue  # An empty mapping has no effect; its name is still checked.
        target = result.setdefault(container, {})
        for key, value in values.items():
            for declared in target:
                if declared != key and declared.lower() == key.lower():
                    raise common.DeployError(
                        f"{env_overrides.path}: overrides.{component}.ENVIRONMENT."
                        f"{container}: {key} and {declared} "
                        f"(components/{component}/config.defaults.yaml) differ only "
                        "in case; use the declared spelling to replace it"
                    )
            if digest_secret(value) or digest_secret(target.get(key, "")):
                raise common.DeployError(
                    f"{env_overrides.path}: overrides.{component}.ENVIRONMENT."
                    f"{container}.{key}: a @@sha256:...@@ line belongs to the "
                    "release; it cannot be added or changed here"
                )
            target[key] = value
    return result


def where(component, container, env_overrides, key=None):
    """The file and place a container's (or one variable's) declaration comes from."""
    overrides = (env_overrides.components if env_overrides else {}).get(component, {})
    common_place = (
        f"components/{component}/config.defaults.yaml: ENVIRONMENT.{container}"
    )
    override_place = (
        f"{env_overrides.path}: overrides.{component}.ENVIRONMENT.{container}"
        if container in overrides
        else None
    )
    if key is not None and override_place and key not in overrides[container]:
        return common_place
    return override_place or common_place


def environment_path(state, name):
    """state/<name>.yaml, the operator's environment file on the target.

    The state directory is the runtime account's persistent directory: RPM
    installation, upgrades and the retirement of releases never touch it.
    """
    # The product name's rule; name becomes the file name <name>.yaml.
    if not common.PRODUCT.fullmatch(name):
        raise common.DeployError(
            f"--environment {name!r}: use lowercase letters, digits and inner "
            "hyphens, a letter first and at most 32 characters, for example prod1"
        )
    path = state / (name + ".yaml")
    if path.is_symlink() or not path.is_file():
        raise common.DeployError(
            f"--environment {name}: missing file {path}; place the environment "
            'file there as the runtime user, see "Place the environment file" in '
            "the manual"
        )
    return path


def read_environment_file(state, name):
    """The Overrides of state/<name>.yaml: components: (required) and overrides:.

    components: is the installation's set: the target has no source catalog,
    and every release ever delivered is no substitute for one. An override
    of a component outside it is refused here.
    """
    path = environment_path(state, name)
    shown = str(path)
    document = load(path, OverrideLoader, OVERRIDES_HINT)
    if document is None:
        document = {}
    if not isinstance(document, dict):
        raise common.DeployError(f"{shown} must contain components: and overrides:")
    for key in document:
        if key not in (COMPONENTS, common.OVERRIDES):
            raise common.DeployError(
                f"{shown}: {key!r} is not allowed; an environment file holds only "
                "components: (a list of component IDs) and overrides: <component>: "
                "ENVIRONMENT: <container>: <variables>"
            )
    if COMPONENTS not in document:
        raise common.DeployError(
            f"{shown}: components: is missing; list the components of this installation"
        )
    selected = read_selection(document[COMPONENTS], shown)
    overrides = read_overrides(document.get(common.OVERRIDES, {}), shown)
    for component in sorted(overrides.components):
        if component not in selected:
            raise common.DeployError(
                f"{shown}: overrides.{component}: {component} is not in "
                "components:; add it there or remove its overrides"
            )
    return overrides._replace(selected=selected)


def read_selection(value, shown):
    """components: a nonempty list of component IDs, each once."""
    if value is None or value == []:
        raise common.DeployError(
            f"{shown}: components: list at least one component of this installation"
        )
    if not isinstance(value, list):
        raise common.DeployError(
            f"{shown}: components: must be a list of component IDs"
        )
    seen = []
    for name in value:
        check_name(name, shown, COMPONENTS, "component ID")
        if name in seen:
            raise common.DeployError(f"{shown}: components: lists {name} twice")
        seen.append(name)
    return seen


def read_dev_overrides(path):
    """The Overrides of config/dev.yaml's reserved overrides block, or None."""
    if not (path.exists() or path.is_symlink()):
        return None
    document = load(path, OverrideLoader, OVERRIDES_HINT)
    if not isinstance(document, dict) or common.OVERRIDES not in document:
        return None
    return read_overrides(document[common.OVERRIDES], "config/dev.yaml")


def read_overrides(block, shown):
    """Check one overrides block and return Overrides; empty mappings have no effect.

    shown is the file name used in messages. Empty mappings are kept, so their
    names are still checked: component IDs against the catalog in
    catalog.load_catalog, containers against the manifests (check_exists).
    """
    check_mapping(block, shown, common.OVERRIDES, "each component to ENVIRONMENT")
    components = {}
    for component, entry in block.items():
        place = f"{common.OVERRIDES}.{component}"
        check_name(component, shown, common.OVERRIDES, "component ID")
        check_mapping(entry, shown, place, "ENVIRONMENT to its containers")
        unknown = sorted(str(key) for key in entry if key != common.ENVIRONMENT)
        if unknown:
            raise common.DeployError(
                f"{shown}: {place}: {', '.join(unknown)} cannot be overridden; an "
                "environment changes only ENVIRONMENT variables"
            )
        place += "." + common.ENVIRONMENT
        containers = entry.get(common.ENVIRONMENT, {})
        check_mapping(containers, shown, place, "each container to its variables")
        result = {}
        for container, values in containers.items():
            check_name(container, shown, place, "container name")
            here = f"{place}.{container}"
            if not isinstance(values, dict):
                raise common.DeployError(
                    f"{shown}: {here} must hold NAME: 'value' lines"
                )
            for key, value in values.items():
                if value is None:
                    raise common.DeployError(
                        f"{shown}: {here}: {key} has no value (YAML null); write "
                        f"{key}: '' for an empty value. There is no deletion: a "
                        "variable only some environments need belongs in their files"
                    )
            result[container] = (
                check_values(values, f"{shown}: {here}") if values else {}
            )
        components[component] = result
    return Overrides(shown, components, None)


def check_mapping(value, shown, place, what):
    """An overrides level must be a mapping; null (an empty assignment) is refused."""
    if value is None:
        raise common.DeployError(
            f"{shown}: {place} is empty (YAML null); write {{}} or remove it"
        )
    if not isinstance(value, dict):
        raise common.DeployError(f"{shown}: {place} must map {what}")


def check_name(value, shown, place, what):
    """A component ID or container name in an overrides block."""
    if not isinstance(value, str) or not common.ID.fullmatch(value):
        raise common.DeployError(f"{shown}: {place}: {value!r} is not a {what}")


# The hint for a config.defaults.yaml; an overrides file gets a general one.
DEFAULTS_HINT = "write NAME: 'value' and quote values that start with @@"
OVERRIDES_HINT = "check the indentation, the colons and the quotes"


def load(path, loader=TextLoader, hint=DEFAULTS_HINT):
    """The whole config.defaults.yaml with every value as written text."""
    try:
        with path.open(encoding="utf-8") as stream:
            return yaml.load(stream, Loader=loader)
    except UnicodeDecodeError:
        raise common.DeployError(f"{path} is not valid UTF-8") from None
    except yaml.YAMLError as error:
        mark = getattr(error, "problem_mark", None)
        line = f" at line {mark.line + 1}" if mark is not None else ""
        problem = getattr(error, "problem", "") or ""
        detail = problem if problem.startswith("duplicate key ") else "invalid YAML"
        raise common.DeployError(f"{path}{line}: {detail}; {hint}") from None


def read_defaults(path):
    """read() for an explicit config.defaults.yaml (the catalog may read another root)."""
    if not path.is_file():
        return {}
    document = load(path)
    if not isinstance(document, dict) or common.ENVIRONMENT not in document:
        return {}
    containers = document[common.ENVIRONMENT]
    where = f"{path}: {common.ENVIRONMENT}"
    if not isinstance(containers, dict) or not containers:
        raise common.DeployError(
            f"{where} must map each container name to its variables"
        )
    result = {}
    for container, values in containers.items():
        if not common.ID.fullmatch(container):
            raise common.DeployError(f"{where}: {container!r} is not a container name")
        result[container] = check_values(values, f"{where}.{container}")
    return result


def check_values(values, where):
    """Check one container's variables: names, one-line text and placeholders."""
    if not values or not isinstance(values, dict):
        raise common.DeployError(f"{where} must hold NAME: 'value' lines")
    seen = {}
    for key, value in values.items():
        if not isinstance(key, str):
            raise common.DeployError(f"{where}: {key!r} is not a variable name")
        if ":" in key:
            raise common.DeployError(
                f"{where}: {key!r} is not a variable name; use __ instead of :"
            )
        if not KEY.fullmatch(key):
            raise common.DeployError(
                f"{where}: {key!r} is not a variable name (letters, digits, "
                "_, -, ., not starting with a digit)"
            )
        # .NET reads configuration keys case-insensitively.
        if key.lower() in seen:
            raise common.DeployError(
                f"{where}: {seen[key.lower()]} and {key} differ only in case"
            )
        seen[key.lower()] = key
        if not isinstance(value, str):
            raise common.DeployError(
                f"{where}: {key} must be one line of text, not a list or map"
            )
        if templates.malformed(value):
            raise common.DeployError(
                f"{where}: {key}: malformed placeholder (an @@ without its closing @@)"
            )
        if digest_secret(value):
            continue
        for match in templates.placeholders(value):
            if match[1].startswith("$"):
                # Resolved when the line is rendered.
                templates.environment_name(match[1], f"{where}: {key}")
            elif not (
                templates.CONFIG_NAME.fullmatch(match[1])
                or templates.SECRET_REF.fullmatch(match[1])
            ):
                # Never repeat the text: a value pasted by mistake stays private.
                raise common.DeployError(
                    f"{where}: {key}: unknown or nested placeholder; use "
                    "@@NAME@@ for a setting, @@$NAME@@ for an environment variable "
                    "or @@secret:<id>/<key>@@ for a secret (@@sha256:<id>/<key>@@ "
                    "only as the whole value)"
                )
    return values


def foreign_lines(directory, env_overrides=None):
    """[ForeignLine] for the ENVIRONMENT lines that name another component's secret.

    The lines are the merged declarations, so an override of Identity's API
    secret lines reaches the catalog's api_secrets as well as the rendering.
    """
    component = directory.name
    environments = merge(
        read_defaults(directory / "config.defaults.yaml"), component, env_overrides
    )
    return [
        ForeignLine(
            container,
            key,
            value,
            foreign_secrets(component, value),
            where(component, container, env_overrides, key),
        )
        for container, values in environments.items()
        for key, value in values.items()
        if foreign_secrets(component, value)
    ]


def digest_lines(directory, env_overrides=None):
    """[(place, Secret ID)] for the merged @@sha256:<id>/<key>@@ lines."""
    component = directory.name
    environments = merge(
        read_defaults(directory / "config.defaults.yaml"), component, env_overrides
    )
    return [
        (
            f"{where(component, container, env_overrides, key)}.{key}",
            digest_secret(value),
        )
        for container, values in environments.items()
        for key, value in values.items()
        if digest_secret(value)
    ]


def is_secret_line(value):
    """Whether the value is rendered into a Secret: it uses one, or its SHA-256."""
    return bool(secret_ids(value) or digest_secret(value))


def with_recipes(config, component, env_overrides=None):
    """Return config plus one recipe per ENVIRONMENT container with secret lines.

    A line naming another component's secret (Identity's API secret line) gets
    no recipe: the platform renders <identity>-apis for it. Recipes are built
    from the merged declarations every time, so an override that turns a
    secret line into a public one (or back) leaves no stale recipe.

    A rule that needs only a line and the component's own declarations is
    checked here, for check-environment and every lifecycle path; a rule that
    needs the manifests' containers is in check_containers. config must have
    the client settings (render.with_client_settings).
    """
    environments = read(component, env_overrides)
    if not environments:
        return config
    declared = sorted(config.get(common.SECRET_FILES) or {})
    recipes = dict(config.get(common.SECRET_TEMPLATES) or {})
    for container, values in environments.items():
        secret = {}
        for key, value in values.items():
            # Each variable a line uses is set, named with the line's place;
            # the rendering resolves them again.
            here = where(component, container, env_overrides, key)
            templates.environment_text(value, f"{here}: {key}")
            check_client_settings(key, value, config, component, here)
            if not is_secret_line(value) or foreign_secrets(component, value):
                continue
            for name in secret_ids(value):
                if name not in declared:
                    raise common.DeployError(
                        f"{where(component, container, env_overrides, key)}: "
                        f"{key}: SECRET_FILES has no {name}; declared: "
                        + (", ".join(declared) or "none")
                    )
            secret[key] = value
        if not secret:
            continue
        recipes[secret_name(component, container)] = secret
    result = dict(config)
    result[common.SECRET_TEMPLATES] = recipes
    return result


def public_text(value, config, where):
    """Fill in @@NAME@@ settings; like a secret line, only inserted values are checked.

    The text around them is written by the release author and may contain
    anything, such as the ; of a connection string.
    """

    def resolve(group, field):
        inserted = templates.config_value(config, field, where)
        templates.check_text(inserted, where, field)
        return inserted

    return templates.substitute(value, resolve, where)


def check_containers(component, containers, env_overrides):
    """Check every merged container's lines against the manifests' containers.

    Returns the checked lines, {container: {key: text}}.

    containers maps each container name to its (pod spec, container) pairs.
    Every container an override names must exist, also one without variables.
    apply runs this on the rendered manifests; deploy.check_environment on the
    manifests as written, before the runtime command changes anything.
    """
    overrides = env_overrides.components if env_overrides else {}
    for container in overrides.get(component, {}):
        check_exists(component, container, containers, env_overrides)
    environments = read(component, env_overrides)
    for container, values in environments.items():
        check_container(component, container, values, containers, env_overrides)
    return environments


def check_container(component, container_name, values, containers, env_overrides):
    """One container's checks that need no config.

    The container must exist exactly once (regular or init container), have
    no hand-written envFrom, and not set the same variable in its manifest
    env. Only Identity's API secret line may name another component's secret.
    """
    place = where(component, container_name, env_overrides)
    container = check_exists(component, container_name, containers, env_overrides)
    if container.get("envFrom"):
        raise common.DeployError(
            f"{place}: container {container_name} also has envFrom; use "
            "ENVIRONMENT or the container's hand-written envFrom, not both"
        )
    manifest_names = {
        str(entry.get("name")).lower(): entry.get("name")
        for entry in container.get("env", [])
    }
    for key, value in values.items():
        here = where(component, container_name, env_overrides, key)
        if key.lower() in manifest_names:
            raise common.DeployError(
                f"{here}: {key} is also set in the manifest's env "
                f"({manifest_names[key.lower()]}); keep it in one place"
            )
        if foreign_secrets(component, value) and not API_SECRET_KEY.fullmatch(key):
            raise common.DeployError(
                f"{here}: {key} names another component's secret; only "
                "identity's ApiResources__<n>__ApiSecrets__0__Value may"
            )


def check_exists(component, container_name, containers, env_overrides):
    """The container must exist exactly once (regular or init); returns it."""
    matches = containers.get(container_name, [])
    if len(matches) != 1:
        raise common.DeployError(
            f"{where(component, container_name, env_overrides)}: the component "
            f"must have exactly one container named {container_name}; it has "
            f"{len(matches)}"
        )
    return matches[0][1]


def check_client_settings(key, value, config, component, here):
    """@@CLIENT_ID@@ and @@CLIENT_BASE_PATH@@ come only from client.yaml."""
    used = {match[1] for match in templates.placeholders(value)}
    for name in CLIENT_SETTINGS:
        if name in used and name not in config:
            raise common.DeployError(
                f"{here}: {key}: @@{name}@@ comes from client.yaml, which "
                f"components/{component} does not have"
            )


def apply(documents, sources, config, component, containers, env_overrides=None):
    """Add the generated ConfigMaps and envFrom entries to the effective documents.

    config is the effective config (with derived settings and recipes, from
    with_recipes with the same env_overrides); containers maps each container
    name to its (pod spec, container) pairs. Returns the new documents and
    sources lists.
    """
    environments = check_containers(component, containers, env_overrides)
    if not environments:
        return documents, sources
    documents, sources = list(documents), list(sources)
    for container_name, values in environments.items():
        _, container = containers[container_name][0]
        public, receives = {}, False
        for key, value in values.items():
            here = where(component, container_name, env_overrides, key)
            if foreign_secrets(component, value):
                receives = True  # The value arrives in <identity>-apis.
                continue
            if is_secret_line(value):
                continue
            public[key] = public_text(value, config, f"{here}: {key}")
        env_from = container.setdefault("envFrom", [])
        if public:
            name = configmap_name(component, container_name)
            documents.append(
                {
                    "apiVersion": "v1",
                    "kind": "ConfigMap",
                    "metadata": {"name": name},
                    "data": public,
                }
            )
            sources.append(defaults_path(component))
            env_from.append({"configMapRef": {"name": name}})
        if secret_name(component, container_name) in (
            config.get(common.SECRET_TEMPLATES) or {}
        ):
            env_from.append(
                {"secretRef": {"name": secret_name(component, container_name)}}
            )
        if receives:
            env_from.append({"secretRef": {"name": owner_secret_name(component)}})
    return documents, sources


def summary(component, config, env_overrides=None):
    """One validate line per container in ENVIRONMENT, with names and counts, never values."""
    lines = []
    recipes = config.get(common.SECRET_TEMPLATES) or {}
    for container, values in read(component, env_overrides).items():
        name = secret_name(component, container)
        secret = recipes.get(name, {})
        received = [v for v in values.values() if foreign_secrets(component, v)]
        parts = []
        settings = len(values) - len(secret) - len(received)
        if settings:
            parts.append(
                f"{settings} settings "
                f"(ConfigMap {configmap_name(component, container)})"
            )
        if secret:
            used = sorted(
                {
                    group
                    for text in secret.values()
                    for group in secret_ids(text)
                    + ["SHA-256 of " + name for name in [digest_secret(text)] if name]
                }
            )
            parts.append(f"{len(secret)} secret (Secret {name}: {', '.join(used)})")
        if received:
            parts.append(
                f"{len(received)} API secrets (Secret {owner_secret_name(component)}, "
                "each only while its API is installed)"
            )
        lines.append(f"{component}/{container}: ENVIRONMENT -> " + ", ".join(parts))
    return lines
