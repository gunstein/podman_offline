"""Read and validate the component model; no lifecycle actions.

One schema describes a component everywhere:

- Source: ``bundles.yaml`` lists every component of the product (the catalog)
  and names the gateway and Identity. ``derive_entries`` turns it and the
  components' registration files into normalized entries; ``source_descriptors``
  compiles each entry with its version and dependency ranges.
- Bundle: ``bundle.yaml`` holds the single compiled descriptor of that bundle.
- Target: ``metadata/<id>.json`` keeps the installed descriptor, so dependents
  and registration owners stay known without the source checkout.

A descriptor is a plain dict with exactly the keys in ``DESCRIPTOR_KEYS``.
"""

import json
import re

from . import common, environment
from . import render as rendering

# Directories and files the target state directory uses for shared state. A component with
# one of these IDs would share a path with that state, so the IDs are reserved.
RESERVED_IDS = (
    "installed",
    "uninstalled",
    "environment",
    "metadata",
    "routes",
    "clients",
    "apis",
    "files",
)

# Registration roles. routes and clients come from a file in the component
# and arrive at their owner in an imported volume; an API secret is the API's
# own declared secret that Identity's ENVIRONMENT names, and arrives in a Secret
# the platform renders for the owner (registrations.owner_secrets).
ROLES = ("routes", "clients", "apis")
ROLE_FILES = {"routes": "route.conf", "clients": "client.yaml"}
# The role whose accepts value names a Secret instead of a volume.
SECRET_ROLES = ("apis",)

# Every component except the gateway reads these from the gateway's
# config.yaml at install and validate; its own config.yaml does not hold them.
PUBLIC_KEYS = ("PUBLIC_ORIGIN", "HTTPS_PORT")
# bundles.yaml lists component IDs only; a normalized entry is derived from
# the gateway/identity names and the component files (derive_entries).
# api_secrets is Identity's {API component: {"index": <n> in
# ApiResources__<n>__ApiSecrets__0__Value, "secret": "<SECRET_FILES ID>/<key>"}}.
# build is the delivery's build number: None in a source
# descriptor, a positive integer in a bundle and in installed metadata. content is
# the SHA256 that tells two releases of one version and build apart
# (rpms.bundle_content); None in a source descriptor too.
DESCRIPTOR_KEYS = (
    "name",
    "product",
    "version",
    "build",
    "content",
    "identity",
    "requires",
    "public_from",
    "routes",
    "clients",
    "apis",
    "accepts",
    "api_secrets",
)


def check_id(value, where):
    """Accept lowercase letters, digits and inner hyphens; never rewrite a name.

    Component IDs become resource prefixes, Podman volume and unit names and
    directory names, so `my-identity` is valid and `my_identity` is not.
    """
    if not isinstance(value, str) or not common.ID.fullmatch(value):
        raise common.DeployError(
            f"{where}: invalid component ID {value!r}; use lowercase letters, "
            "digits and inner hyphens, for example my-identity (not my_identity)"
        )
    if value in RESERVED_IDS:
        raise common.DeployError(
            f"{where}: component ID {value!r} is reserved for shared state"
        )


def check_product(value, where):
    """Accept a product name: it prefixes units, the network and archives."""
    if not isinstance(value, str) or not common.PRODUCT.fullmatch(value):
        raise common.DeployError(
            f"{where}: invalid product name {value!r}; use lowercase letters, "
            "digits and inner hyphens, a letter first and at most 32 characters, "
            "for example my-shop"
        )


# A build number: a positive decimal integer without leading zeros.
BUILD = re.compile(r"[1-9][0-9]*")
# A content ID: a SHA256 in hex.
CONTENT = re.compile(r"[0-9a-f]{64}")


def version_number(value):
    """A component version's sort key; a prerelease sorts before its release.

    rc.2 < rc.10 < the final version, as RPM orders 1.2.1~rc.2 (rpms.py).
    """
    match = common.VERSION.fullmatch(value) if isinstance(value, str) else None
    if not match:
        raise common.DeployError(
            f"Invalid version {value!r}: use major.minor.patch, or a prerelease "
            "such as 1.2.1-rc.2"
        )
    major, minor, patch, label, number = match.groups()
    numbers = (int(major), int(minor), int(patch))
    if label is None:
        return numbers + (1, "", 0)
    return numbers + (0, label, int(number))


def build_number(value, where):
    """Accept a build number: a positive integer, as given or as decimal text."""
    if isinstance(value, str) and BUILD.fullmatch(value):
        return int(value)
    if isinstance(value, int) and not isinstance(value, bool) and value > 0:
        return value
    raise common.DeployError(
        f"{where}: invalid build number {value!r}; use a positive whole number "
        "without leading zeros"
    )


def delivery_text(version, build):
    """How a delivery is named to the operator: 1.2.1-rc.2 build 42."""
    return f"{version} build {build}"


def release_name(descriptor):
    """The release's directory and RPM name: <product>-<component>-<version>-<build>-<id>.

    <id> is the first 12 digits of its content ID, so that releases with other
    content never share a name.
    """
    return "-".join(
        [
            descriptor["product"],
            descriptor["name"],
            descriptor["version"],
            str(descriptor["build"]),
            descriptor["content"][:12],
        ]
    )


def compatible_range(version):
    """Declare a compatible major series, or minor series while the dependency is 0.x."""
    major, minor = version_number(version)[:2]
    upper = f"{major + 1}.0.0" if major else f"0.{minor + 1}.0"
    return {"min": version, "before": upper}


def check_range(requirement):
    """Require an explicit nonempty inclusive-minimum/exclusive-upper range."""
    if not isinstance(requirement, dict) or set(requirement) != {"min", "before"}:
        raise common.DeployError("Invalid dependency version requirement")
    if version_number(requirement["min"]) >= version_number(requirement["before"]):
        raise common.DeployError("Empty dependency version requirement")


def catalog_document(root):
    """Read bundles.yaml and check its top level.

    product and components are required; gateway and identity are optional.
    """
    path = root / "bundles.yaml"
    if not path.is_file():
        raise common.DeployError(f"Missing component catalog {path}")
    data = rendering.config_layer(path)  # Rejects duplicate keys with their line.
    if not {"product", "components"} <= set(data) or set(data) - {
        "product",
        "components",
        "gateway",
        "identity",
    }:
        raise common.DeployError(
            f"{path} must contain product: <name> and a components: list, "
            "optionally gateway: <id> and identity: <id>"
        )
    check_product(data["product"], f"{path}: product")
    return path, data


def product_name(root):
    """Return the product name of the release or checkout at root.

    A bundle reads its compiled bundle.yaml, the source checkout reads
    bundles.yaml.
    """
    if (root / "bundle.yaml").is_file():
        return load_bundle_descriptor(root)["product"]
    if (root / "bundles.yaml").is_file():
        return catalog_document(root)[1]["product"]
    raise common.DeployError(f"{root} has neither bundle.yaml nor bundles.yaml")


def catalog_components(root):
    """Read bundles.yaml and check its structure: the list of every component ID.

    Returns (path, document, IDs). Nothing of the components is read.
    """
    path, data = catalog_document(root)
    entries = data["components"]
    if not isinstance(entries, list) or not entries:
        raise common.DeployError(
            f"{path}: components must be a nonempty list of component IDs, for "
            "example components: [platform, identity, app1]"
        )
    for name in entries:
        check_id(name, f"{path}: components")
    if len(set(entries)) != len(entries):
        raise common.DeployError(f"{path}: components lists an ID twice")
    for key in ("gateway", "identity"):
        value = data.get(key)
        if value is not None and value not in entries:
            raise common.DeployError(
                f"{path}: {key}: {value!r} must be one of the listed components"
            )
    check_id_prefixes(entries, str(path))
    return path, data, entries


def load_catalog(root, env_overrides=None):
    """Read bundles.yaml and validate the graph before any file or host action.

    env_overrides (environment.Overrides or None) is dev's overrides block:
    Identity's API secret lines are derived from the merged ENVIRONMENT, and
    every overridden component must be listed. Bundles are built without one;
    a target environment is applied by environment_descriptor.
    """
    path, data, entries = catalog_components(root)
    unknown = (
        sorted(set(env_overrides.components) - set(entries)) if env_overrides else []
    )
    if env_overrides and unknown:
        raise common.DeployError(
            f"{env_overrides.path}: overrides.{unknown[0]}: {unknown[0]} is not a "
            f"component in {path.name}; listed: {', '.join(entries)}"
        )
    directories = {name: component_directory(root, name) for name in entries}
    files = {
        name: registration_files(directory, env_overrides)
        for name, directory in directories.items()
    }
    # An override is one environment name for the whole
    # catalog, so a declared image name belongs to one component.
    owners = {}
    for name, directory in directories.items():
        # Only the file and its images are checked here; the version only
        # where it is used (rendering.component_version).
        declared = rendering.component_declarations(directory).get("images", {})
        for image in declared:
            if image in owners:
                raise common.DeployError(
                    f"{image} is declared in components/{owners[image]}/"
                    f"{rendering.COMPONENT_DECLARATIONS} and components/{name}/"
                    f"{rendering.COMPONENT_DECLARATIONS}; an image name belongs to "
                    "one component"
                )
            owners[image] = name
    catalog = derive_entries(path, data, files)
    for name, entry in catalog.items():
        check_entry(name, entry, f"{path}: components.{name}")
    check_owners(catalog, str(path))
    dependency_order(catalog)  # Reject cycles before anything else uses the graph.
    return catalog


def environment_descriptor(descriptor, env_overrides, installed, root=None):
    """This release's descriptor in a target environment.

        The bundle's descriptor is environment-neutral; only the API roles can
        differ between environments, because an environment may add Identity's
        ApiResources__<n>__ApiSecrets__0__Value lines. So:

        - Identity derives api_secrets (and accepts apis) from its merged
          ENVIRONMENT, by the catalog's own rule (api_secret_mapping). A line
          may name a component of the environment or an API of the release's
          own lines.
        - Any other component is an API of Identity exactly when the installed
          Identity's api_secrets names it (the installed Identity's mapping is
          authoritative); it then requires the installed Identity's series. It
          may name no other component's secret.

    Every dependency of the result must be in the environment's components:.

        Without an environment the bundle's descriptor is used unchanged.
    """
    if env_overrides is None:
        return descriptor
    root = root or common.ROOT
    result = json.loads(json.dumps(descriptor))
    name, identity = descriptor["name"], descriptor["identity"]
    if name == identity:
        # An API of this release's own lines need not be listed: its line has
        # no value while it is uninstalled, and one still running stays registered.
        known = set(env_overrides.selected) | set(descriptor["api_secrets"])
        files = {other: {"foreign": []} for other in known}
        files[name] = {
            "foreign": environment.foreign_lines(
                root / "components" / name, env_overrides
            )
        }
        mapping = api_secret_mapping(name, files)
        result["api_secrets"] = mapping
        result["accepts"].pop("apis", None)
        if mapping:
            result["accepts"]["apis"] = environment.owner_secret_name(name)
    else:
        # Only Identity may name another component's secret (the catalog's
        # rule), also when the line comes from the environment's overrides.
        api_secret_mapping(
            identity,
            {
                name: {
                    "foreign": environment.foreign_lines(
                        root / "components" / name, env_overrides
                    )
                }
            },
        )
        owner = installed.get(identity) if identity is not None else None
        registered = owner is not None and name in owner["api_secrets"]
        result["apis"] = identity if registered else None
        if owner is not None and registered and identity not in result["requires"]:
            result["requires"][identity] = compatible_range(owner["version"])
    outside = sorted(set(result["requires"]) - set(env_overrides.selected))
    if outside:
        reason = (
            f" (the installed {identity} registers {name} as an API)"
            if result["apis"] and identity in outside
            else ""
        )
        raise common.DeployError(
            f"{env_overrides.path}: {name} requires {', '.join(outside)}{reason}; "
            "add it to components:"
        )
    check_entry(name, result, f"{name} in environment {env_overrides.path}")
    return result


def registration_files(directory, env_overrides=None):
    """Which registration files a source component has, and its foreign secret lines.

    Reads only file existence and ENVIRONMENT (with the selected overrides);
    never manifests or settings.
    """
    return {
        "route": (directory / ROLE_FILES["routes"]).is_file(),
        "client": (directory / ROLE_FILES["clients"]).is_file(),
        "foreign": environment.foreign_lines(directory, env_overrides),
        "digests": environment.digest_lines(directory, env_overrides),
    }


def check_digest_lines(name, identity, lines):
    """@@sha256:<id>/<key>@@ may name only a secret of identity.

    Every component that uses one requires identity (derive_entries), so
    identity is installed first and its secret is there to read.
    """
    for place, secret in lines:
        if identity is None or name == identity:
            raise common.DeployError(
                f"{place}: @@sha256:...@@ is for a component that needs the SHA-256 "
                "of a secret identity: in bundles.yaml delivers"
            )
        if not secret.startswith(identity + "-"):
            raise common.DeployError(
                f"{place}: {secret} is not a secret of {identity}; @@sha256:...@@ "
                f"may name only its secrets (IDs starting with {identity}-)"
            )


def api_secret_mapping(identity, files):
    """Check every ENVIRONMENT line that names another component's secret.

    Return Identity's {API: {"index": <n>, "secret": "<id>/<key>"}}. Secret IDs
    start with their component's ID, so the API is the listed component whose
    ID begins the secret ID. Only Identity may name another component's secret,
    as the whole value of ApiResources__<n>__ApiSecrets__0__Value, one line per
    API, each <n> once, all in one container.
    """
    mapping, containers = {}, set()
    for name, found in files.items():
        for line in found["foreign"]:
            where = f"{line.source}.{line.key}"
            if name != identity:
                hint = (
                    "only identity's ApiResources__<n>__ApiSecrets__0__Value lines may"
                    if identity
                    else "set identity: <id> in bundles.yaml if this is your Identity"
                )
                raise common.DeployError(
                    f"{where}: {', '.join(line.secrets)} is another component's "
                    f"secret; {name} may use only its own (IDs starting with "
                    f"{name}-); {hint}"
                )
            match = environment.API_SECRET_KEY.fullmatch(line.key)
            whole = environment.WHOLE_SECRET.fullmatch(line.value)
            if not match or not whole:
                raise common.DeployError(
                    f"{where}: identity receives another component's secret only as "
                    "the whole value of ApiResources__<n>__ApiSecrets__0__Value, "
                    "for example '@@secret:orders-api-secret/value@@'"
                )
            secret = whole[1]  # "<id>/<key>"
            owners = [
                other
                for other in files
                if other != identity and secret.startswith(other + "-")
            ]
            if not owners:
                raise common.DeployError(
                    f"{where}: no listed component owns {line.secrets[0]}; a secret ID "
                    "starts with the ID of the component that declares it, which "
                    "must be in the catalog and in the environment's components:; "
                    "for a component you removed, delete this line"
                )
            api, index = owners[0], int(match[1])
            if api in mapping or index in [e["index"] for e in mapping.values()]:
                raise common.DeployError(
                    f"{where}: each API needs exactly one line and its own <n>"
                )
            mapping[api] = {"index": index, "secret": secret}
            containers.add(line.container)
    if len(containers) > 1:
        raise common.DeployError(
            f"components/{identity}: API secret lines must all be in one container"
        )
    return mapping


def derive_entries(path, document, files):
    """Turn the catalog and each component's registration files into normalized entries.

    Pure: no reads, writes or host commands. files maps each component to
    registration_files(). The rules (docs/COMPONENTS.md, "The catalog"):

    - The gateway receives routes in <gateway>-routes. Every other component
      takes the gateway's public settings and requires it; a component with
      route.conf registers it with the gateway.
    - Identity receives clients in <identity>-clients and API secrets in
      <identity>-apis, each only when some component uses it, so an Identity
      without that role needs no unused volume or Secret.
    - Dependencies come only from these rules: the gateway, then Identity.
    """
    components = document["components"]
    roles = {}
    for key in ("gateway", "identity"):
        value = document.get(key)
        if value is not None and value not in components:
            raise common.DeployError(
                f"{path}: {key}: {value!r} must be one of the listed components"
            )
        roles[key] = value
    gateway, identity = roles["gateway"], roles["identity"]
    uses_clients = any(found["client"] for found in files.values())
    mapping = api_secret_mapping(identity, files)
    entries = {}
    for name in components:
        found = files[name]
        directory = f"components/{name}"
        check_digest_lines(name, identity, found["digests"])
        entry = {
            "requires": [],
            "public_from": None,
            "routes": None,
            "clients": None,
            "apis": None,
            "accepts": {},
            "api_secrets": {},
        }
        if found["route"]:
            if gateway is None:
                raise common.DeployError(
                    f"{directory}/route.conf needs a gateway: add gateway: <id> "
                    f"to {path}"
                )
            if name == gateway:
                raise common.DeployError(
                    f"{directory}/route.conf: the gateway serves routes itself; "
                    "remove the file"
                )
            entry["routes"] = gateway
        if found["client"]:
            if identity is None:
                raise common.DeployError(
                    f"{directory}/client.yaml needs identity: <id> in {path}"
                )
            if gateway is None or name == gateway:
                raise common.DeployError(
                    f"{directory}/client.yaml needs the gateway's public origin for "
                    "its redirect URI: set gateway: <id>, and keep clients off "
                    "the gateway itself"
                )
            if name == identity:
                raise common.DeployError(
                    f"{directory}/client.yaml: identity does not register a "
                    "client with itself; remove the file"
                )
            entry["clients"] = identity
        if name in mapping:
            entry["apis"] = identity
        if name == gateway:
            entry["accepts"]["routes"] = name + "-routes"
        elif gateway is not None:
            entry["public_from"] = gateway
        if name == identity:
            if uses_clients:
                entry["accepts"]["clients"] = name + "-clients"
            if mapping:
                entry["accepts"]["apis"] = environment.owner_secret_name(name)
                entry["api_secrets"] = mapping
        derived = [entry["public_from"], entry["clients"], entry["apis"]]
        if found["digests"]:
            derived.append(identity)
        entry["requires"] = [
            dependency
            for dependency in (gateway, identity)
            if dependency is not None and dependency in derived
        ]
        entries[name] = entry
    return entries


def derived_lines(entries):
    """One line per component saying what derive_entries decided, without values."""
    lines = []
    for name, entry in entries.items():
        parts = []
        received = [
            f"{role} in {resource}"
            for role, resource in sorted(entry["accepts"].items())
        ]
        if received:
            parts.append("receives " + ", ".join(received))
        if entry["public_from"]:
            # Routes always go to the gateway, which is also public_from.
            what = (
                "public settings and routes" if entry["routes"] else "public settings"
            )
            parts.append(f"{what} from {entry['public_from']}")
        if entry["clients"]:
            parts.append(f"client.yaml -> {entry['clients']}")
        if entry["apis"]:
            parts.append(f"API secret -> {entry['apis']}")
        if entry["requires"]:
            parts.append("requires " + ", ".join(entry["requires"]))
        lines.append(f"{name}: " + ("; ".join(parts) or "no links"))
    return lines


def check_entry(name, entry, where):
    """Validate the fields a catalog entry and a compiled descriptor share."""
    requires = entry["requires"]
    for key in ("public_from",) + ROLES:
        value = entry[key]
        if value is None:
            continue
        check_id(value, f"{where}.{key}")
        if value not in requires:
            raise common.DeployError(
                f"{where}.{key}: {value} must also be listed in requires"
            )
    if entry["clients"] is not None and entry["public_from"] is None:
        raise common.DeployError(
            f"{where}: clients needs public_from for the redirect URI origin"
        )
    accepts = entry["accepts"]
    if not isinstance(accepts, dict) or set(accepts) - set(ROLES):
        raise common.DeployError(
            f"{where}.accepts must map routes, clients and/or apis to a resource "
            "name (a volume ID; a Secret name for apis)"
        )
    for role, volume in accepts.items():
        if (
            not isinstance(volume, str)
            or not common.ID.fullmatch(volume)
            or not volume.startswith(name + "-")
        ):
            kind = "Secret name" if role in SECRET_ROLES else "volume ID"
            raise common.DeployError(
                f"{where}.accepts.{role} must be a {kind} starting with {name}-"
            )
    if len(set(accepts.values())) != len(accepts):
        raise common.DeployError(f"{where}.accepts needs a separate resource per role")
    mapping = entry["api_secrets"]
    if not isinstance(mapping, dict) or (mapping and "apis" not in accepts):
        raise common.DeployError(
            f"{where}.api_secrets is allowed only on the component that accepts apis"
        )
    indexes = []
    for api, line in mapping.items():
        check_id(api, f"{where}.api_secrets")
        if (
            not isinstance(line, dict)
            or set(line) != {"index", "secret"}
            or type(line["index"]) is not int
            or line["index"] < 0
            or not environment.WHOLE_SECRET.fullmatch(f"@@secret:{line['secret']}@@")
            or not line["secret"].startswith(api + "-")
        ):
            raise common.DeployError(
                f"{where}.api_secrets.{api} must hold index (0 or more) and secret "
                f"(<{api}-... SECRET_FILES ID>/<key>)"
            )
        indexes.append(line["index"])
    if len(set(indexes)) != len(indexes):
        raise common.DeployError(f"{where}.api_secrets needs a separate index per API")


def check_id_prefixes(names, where):
    """Refuse an ID that is another ID plus "-": resource names would collide.

    Every resource of a component starts with "<id>-", so with orders and
    orders-data the name orders-data-db would belong to both, and deleting the
    data of one could delete the other's volume.
    """
    for name in sorted(names):
        for other in sorted(names):
            if other != name and other.startswith(name + "-"):
                raise common.DeployError(
                    f"{where}: component {other} starts with {name}-, so their "
                    "resource names can collide; rename one of them"
                )


def check_owners(descriptors, where):
    """Each role has at most one accepting component, which must accept it."""
    role_owners(descriptors, where)
    for name, entry in descriptors.items():
        for role in ROLES:
            owner = entry[role]
            # An owner outside this set is a missing dependency, reported by the
            # catalog's requires check or by install's dependency check.
            if owner is None or owner not in descriptors:
                continue
            if role not in descriptors[owner]["accepts"]:
                raise common.DeployError(
                    f"{where}: {name} registers {role} with {owner}, "
                    f"but {owner} does not accept {role}"
                )


def imported_volumes(descriptor):
    """The registration volumes a component accepts (routes, clients)."""
    return [
        name for role, name in descriptor["accepts"].items() if role not in SECRET_ROLES
    ]


def imported_secrets(descriptor):
    """The registration Secrets a component accepts (apis)."""
    return [
        name for role, name in descriptor["accepts"].items() if role in SECRET_ROLES
    ]


def role_owners(descriptors, where):
    """Return {role: owner or None}; two owners of one role are ambiguous."""
    owners = {}
    for role in ROLES:
        accepting = [
            name for name, entry in descriptors.items() if role in entry["accepts"]
        ]
        if len(accepting) > 1:
            raise common.DeployError(
                f"{where}: {' and '.join(sorted(accepting))} both accept {role}"
            )
        owners[role] = accepting[0] if accepting else None
    return owners


def dependency_order(descriptors, names=None):
    """Order names so dependencies come first; unrelated names keep their order."""
    names = list(descriptors if names is None else names)
    ordered, visiting = [], []

    def visit(name):
        if name in ordered or name not in descriptors:
            return
        if name in visiting:
            cycle = visiting[visiting.index(name) :] + [name]
            raise common.DeployError("Dependency cycle: " + " -> ".join(cycle))
        visiting.append(name)
        for dependency in descriptors[name]["requires"]:
            visit(dependency)
        visiting.pop()
        ordered.append(name)

    for name in descriptors:
        visit(name)
    return [name for name in ordered if name in names]


def component_directory(root, name):
    """Return a catalog component's directory, checked before any of its files is read.

    It must be a directory inside root (also when components/ or a parent is
    a link) and contain manifests.
    """
    directory = root / "components" / name
    if directory.is_symlink() or not directory.is_dir():
        raise common.DeployError(
            f"Missing component directory {directory} for catalog entry {name}"
        )
    try:
        directory.resolve().relative_to(root.resolve())
    except ValueError:
        raise common.DeployError(f"{directory} resolves outside {root}") from None
    manifests = directory / "manifests"
    if manifests.is_symlink() or not sorted(manifests.glob("*.yaml")):
        raise common.DeployError(
            f"{manifests} must contain at least one *.yaml manifest"
        )
    return directory


def dev_version_variables(root):
    """{component: NAME} of the external versions dev needs, in catalog order.

    A supported interface for dev integrations that compute external
    versions (such as MinVer) before ./dev/dev.sh up. Dev needs a
    component's version only where an image of its manifests uses it
    (rendering.image_uses_version): @@COMPONENT_VERSION@@ directly or in
    a declaration that no <NAME>_OVERRIDE replaces. Such a component is
    listed when its component.yaml declares version: '@@$NAME@@'; an unused
    version is never interpreted. Reads source files and the environment's
    variable names only, never a value, so a listed variable may already be
    set. Refuses what loading the catalog refuses, an unreadable manifest
    (without its values) and an invalid NAME in a needed version.
    """
    catalog = load_catalog(root)
    # Names only: iterating os.environ yields keys without reading values.
    names = set(common.ENVIRON)
    result = {}
    for name in catalog:
        directory = root / "components" / name
        declarations = rendering.component_declarations(directory)
        declared = declarations.get("images", {})
        uses = False
        for path in sorted((directory / "manifests").glob("*.yaml")):
            # A later manifest must still be readable after the first use.
            documents = rendering.checked_yaml(rendering.load_yaml_all, path)
            uses = uses or any(
                rendering.image_uses_version(container["image"], declared, names)
                for container in rendering.image_containers(documents)
            )
        if not uses:
            continue
        variable = rendering.version_variable(declarations, directory)
        if variable:
            result[name] = variable
    return result


def build_components(catalog, selected=()):
    """(built, needed) of a build of the selected components, all by default.

    built lists the built components in catalog order; needed adds their
    direct dependencies, whose versions enter the dependency ranges. No other
    component's version is needed. An unknown selected component is refused.
    """
    selected = set(selected)
    unknown = sorted(selected - set(catalog))
    if unknown:
        raise common.DeployError(
            "Unknown component " + ", ".join(unknown) + "; see bundles.yaml"
        )
    built = [name for name in catalog if not selected or name in selected]
    needed = set(built).union(*(catalog[name]["requires"] for name in built))
    return built, needed


def build_version_variables(root, selected=(), versions=None):
    """{component: NAME} of the external versions a build needs, in catalog order.

    A supported interface for build integrations that compute external
    versions (such as MinVer) before ./build-bundle.sh: selected and
    versions are the build's components and --version values. A component
    is listed when the build needs its version (build_components), no
    --version gives it, and its component.yaml declares version:
    '@@$NAME@@'. Only versions' keys are used; the build checks the values.
    Reads source files only, never an environment variable, so a listed
    variable may already be set. Refuses what loading the catalog refuses,
    an unknown selected component and an invalid NAME in a needed version.
    """
    catalog = load_catalog(root)
    needed = build_components(catalog, selected)[1]
    given = set(versions or {})
    result = {}
    for name in catalog:
        if name not in needed or name in given:
            continue
        directory = root / "components" / name
        variable = rendering.version_variable(
            rendering.component_declarations(directory), directory
        )
        if variable:
            result[name] = variable
    return result


def source_descriptors(root, versions=None, selected=()):
    """Compile the selected catalog entries, all by default, into build descriptors.

    versions: {component: version} given to the build, for any catalog
    component; each is checked. A component needs a version only when it is
    built or is a direct dependency of a built one (its version enters the
    dependency range); without a given one, the version in its
    components/<id>/component.yaml is read. Other components need none. The whole catalog is
    still loaded and checked (load_catalog, dependency_order). The build
    number is None here; bundle.py sets it. Dev uses load_catalog's entries
    instead.
    """
    catalog = load_catalog(root)
    product = catalog_document(root)[1]["product"]
    built, needed = build_components(catalog, selected)
    given = dict(versions or {})
    for name in sorted(set(given) - set(catalog)):
        raise common.DeployError(
            f"--version {name}: not a component of bundles.yaml; components: "
            + ", ".join(catalog)
        )
    for name, version in given.items():
        try:
            version_number(version)
        except common.DeployError as error:
            raise common.DeployError(f"--version {name}: {error}") from None
    versions = {}
    for name in catalog:
        if name not in needed:
            continue
        if name in given:
            versions[name] = given[name]
            continue
        try:
            versions[name] = rendering.component_version(root / "components" / name)
        except common.DeployError as error:
            raise common.DeployError(
                f"Component {name} needs a version, but {error}; declare one "
                "such as version: '1.2.3' or '1.2.3-rc.1', or give "
                f"./build-bundle.sh --version {name}=<version>"
            ) from None
    descriptors = {}
    for name in dependency_order(catalog):
        if name not in built:
            continue
        entry = catalog[name]
        descriptors[name] = {
            "name": name,
            "product": product,
            "version": versions[name],
            "build": None,
            "content": None,
            # The catalog's Identity: a target environment derives the API
            # roles from it (environment_descriptor).
            "identity": catalog_document(root)[1].get("identity"),
            "requires": {
                dependency: compatible_range(versions[dependency])
                for dependency in entry["requires"]
            },
            "public_from": entry["public_from"],
            "routes": entry["routes"],
            "clients": entry["clients"],
            "apis": entry["apis"],
            "accepts": dict(entry["accepts"]),
            "api_secrets": {
                api: dict(line) for api, line in entry["api_secrets"].items()
            },
        }
    return descriptors


def check_descriptor(data, where):
    """Validate one compiled descriptor read from bundle.yaml or installed metadata."""
    if not isinstance(data, dict) or set(data) != set(DESCRIPTOR_KEYS):
        raise common.DeployError(
            f"{where}: expected exactly the fields {', '.join(DESCRIPTOR_KEYS)}"
        )
    check_id(data["name"], f"{where}: name")
    if data["identity"] is not None:
        check_id(data["identity"], f"{where}: identity")
    check_product(data["product"], f"{where}: product")
    version_number(data["version"])
    if isinstance(data["build"], str):
        raise common.DeployError(f"{where}: build must be a number")
    build_number(data["build"], f"{where}: build")
    if not isinstance(data["content"], str) or not CONTENT.fullmatch(data["content"]):
        raise common.DeployError(f"{where}: content must be a SHA256")
    requires = data["requires"]
    if not isinstance(requires, dict):
        raise common.DeployError(f"{where}: requires must be a map")
    for dependency, requirement in requires.items():
        check_id(dependency, f"{where}: requires")
        if dependency == data["name"]:
            raise common.DeployError(f"{where}: requires must not name itself")
        check_range(requirement)
    check_entry(data["name"], data, where)
    return data


def load_bundle_descriptor(root):
    """Read the unpacked bundle's own compiled descriptor."""
    path = root / "bundle.yaml"
    return check_descriptor(rendering.load_yaml(path), str(path))


def metadata_path(state, name):
    """Installed public metadata, kept until the component is uninstalled."""
    return state / "metadata" / (name + ".json")


def unit_name(component):
    """Name of the component's Quadlet files and service: <product>-<component>."""
    return product_name(common.ROOT) + "-" + component


def state_paths(component, state=None):
    """Return one component's config and archive paths in a state directory.

    state names another state directory than common.STATE (build/dev in source
    dev). Refuses symlinked state paths.
    """
    base = (state or common.STATE).resolve()
    folder = base / component
    paths = [
        folder,
        folder / "files",
        folder / "config.yaml",
        base / "installed" / component,
        base / "metadata",
        metadata_path(base, component),
    ]
    paths.extend((folder / "files").glob("*.tar"))
    if any(path.is_symlink() for path in paths):
        raise common.DeployError(
            f"Refuse symlinked component state or output paths for {component}"
        )
    return folder / "config.yaml", folder / "files"


def public_settings(config, path):
    """The validated PUBLIC_ORIGIN and HTTPS_PORT of a gateway's config."""
    for key in PUBLIC_KEYS:
        if key not in config:
            raise common.DeployError(
                f"Missing {key} in {path}; add it explicitly before installation"
            )
    rendering.public_origin(config["PUBLIC_ORIGIN"], path)
    return {key: config[key] for key in PUBLIC_KEYS}


def gateway_settings(gateway, state=None):
    """Read the installed gateway's public settings; {} without a gateway."""
    if gateway is None:
        return {}
    path = state_paths(gateway, state)[0]
    if not path.is_file():
        raise common.DeployError(
            f"Missing {path}; restore the installed {gateway} config first"
        )
    return public_settings(
        rendering.resolve_settings(rendering.load_config(path), path), path
    )


# Maps whose IDs are completed one by one from the release defaults.
FILE_GROUPS = (common.SECRET_FILES, common.VOLUME_FILES)


def release_defaults(component):
    """The release's config.defaults.yaml for a component (without ENVIRONMENT)."""
    path = common.ROOT / "components" / component / "config.defaults.yaml"
    return rendering.merge_config(path) if path.exists() or path.is_symlink() else {}


def operator_config(descriptor, path, state=None):
    """Return (config, names taken from the release) for an installed component.

    The operator's config.yaml wins. A setting it does not have, or a
    SECRET_FILES/VOLUME_FILES ID it does not list, comes from
    the release's config.defaults.yaml, so a new release can add one without
    an operator edit; nothing is written. PUBLIC_ORIGIN and HTTPS_PORT come
    from the gateway's config.yaml; another component's config.yaml may not
    set them. @@$NAME@@ references are resolved from the process environment
    (rendering.resolve_settings). No writes.
    """
    config = rendering.load_config(path)
    gateway = descriptor["public_from"]
    if gateway is not None:
        for key in PUBLIC_KEYS:
            if key in config:
                raise common.DeployError(
                    f"{key} in {path} is read from {gateway}'s config.yaml; "
                    "remove it here"
                )
    defaults = release_defaults(descriptor["name"])
    added = []
    for key, value in defaults.items():
        if gateway is not None and key in PUBLIC_KEYS:
            continue
        if key not in config:
            config[key] = value
            added.append(key)
        elif key in FILE_GROUPS and isinstance(config[key], dict):
            for name, entry in value.items():
                if name not in config[key]:
                    config[key] = dict(config[key], **{name: entry})
                    added.append(f"{key}.{name}")
    # Merged first, then resolved: only the effective values;
    # the gateway's own config is resolved by gateway_settings.
    config = rendering.resolve_settings(config, path)
    config.update(gateway_settings(gateway, state))
    return config, added


def component_paths(component):
    """Return one installed component's config, archives and Quadlet paths."""
    config, files = state_paths(component)
    unit = unit_name(component)
    output = common.QUADLET_DIR / (unit + ".yaml")
    quadlet = common.QUADLET_DIR / (unit + ".kube")
    if output.is_symlink() or quadlet.is_symlink():
        raise common.DeployError(
            f"Refuse symlinked component state or output paths for {component}"
        )
    return config, files, output, quadlet


def uninstalled_path(state, name):
    """The record that an explicit uninstall removed this component.

    The runtime command installs every delivered release; without this
    record a component the operator removed would come back with the next
    run, because its release stays installed. A later install removes it.
    """
    return state / "uninstalled" / name


def environment_record_path(state, name):
    """What the component's completed install applied from its environment.

    deploy.environment_effect: its own entry of the environment file and,
    for an API, the secret line Identity names it with; written by install
    just before the completion marker. The runtime command compares it
    (deploy.sh check-environment --json): the same version installed with
    another effect is not yet this environment.
    """
    return state / "environment" / (name + ".json")


def uninstalled_components(state):
    """Names with an uninstall record; links and other files are refused."""
    directory = state / "uninstalled"
    if directory.is_symlink():
        raise common.DeployError(f"Refuse symlinked uninstall records: {directory}")
    if not directory.exists():
        return []
    names = []
    for record in sorted(directory.iterdir()):
        if record.name.startswith("."):
            continue  # An interrupted atomic write leaves only a temporary file.
        check_id(record.name, str(record))
        if record.is_symlink() or not record.is_file():
            raise common.DeployError(f"Invalid uninstall record {record}")
        names.append(record.name)
    return names


def delivery_record(version, build):
    """The text of an installed marker or uninstall record: version, then build."""
    return f"{version}\n{build}\n"


def installed_delivery(state, name):
    """(version, build) of the completed install, or None while not installed.

    The marker state/installed/<id> holds the version and the build number on
    two lines (delivery_record); anything else is refused.
    """
    marker = state / "installed" / name
    if not marker.is_file():
        return None
    lines = marker.read_text(encoding="utf-8").splitlines()
    try:
        if len(lines) != 2:
            raise common.DeployError("two lines expected")
        version_number(lines[0])
        return lines[0], build_number(lines[1], str(marker))
    except common.DeployError:
        raise common.DeployError(f"Invalid installed marker {marker}") from None


def uninstalled_delivery(state, name):
    """(version, build) an explicit uninstall removed, from its record, or None.

    The record is written before the marker is removed, so a retry once the
    marker is gone still knows what it removed. An empty record (one line)
    names no delivery. tools/runtime.py uninstalled_delivery reads the same
    record and must accept exactly the same bytes: a cut off one could name
    another build.
    """
    record = uninstalled_path(state, name)
    content = record.read_bytes()
    if content == b"\n":
        return None
    version, _, build = content.decode("utf-8", "replace")[:-1].partition("\n")
    if (
        content != delivery_record(version, build).encode("utf-8")
        or not common.VERSION.fullmatch(version)
        or not BUILD.fullmatch(build)
    ):
        raise common.DeployError(f"Invalid uninstall record {record}; ask for help")
    return version, int(build)


def installed_version(state, name):
    """Return the completed install's version, or None while not installed."""
    delivery = installed_delivery(state, name)
    return delivery[0] if delivery else None


def load_installed_metadata(state):
    """Read every installed descriptor strictly; temporary files start with a dot.

    A descriptor is written before its completion marker, so this includes
    a component whose install has not finished. installed_version gives its
    last completed version; pending work also distinguishes failed reinstalls.
    """
    directory = state / "metadata"
    if directory.is_symlink():
        raise common.DeployError(f"Refuse symlinked installed metadata: {directory}")
    descriptors = {}
    if not directory.exists():
        return descriptors
    for path in sorted(directory.iterdir()):
        if path.name.startswith("."):
            continue
        name = path.name[: -len(".json")] if path.name.endswith(".json") else ""
        try:
            if path.is_symlink() or not path.is_file():
                raise ValueError("regular file required")
            check_id(name, str(path))
            descriptor = check_descriptor(json.loads(path.read_text()), str(path))
            if descriptor["name"] != name:
                raise ValueError("name")
        except (OSError, ValueError, common.DeployError):
            raise common.DeployError(f"Invalid installed metadata {path}") from None
        descriptors[name] = descriptor
    return descriptors


def installed_components(state, descriptors):
    """Names with a completion marker; each must have installed metadata."""
    directory = state / "installed"
    if directory.is_symlink():
        raise common.DeployError(f"Refuse symlinked installed markers: {directory}")
    if not directory.exists():
        return []
    names = []
    for marker in sorted(directory.iterdir()):
        if marker.name.startswith("."):
            continue  # An interrupted atomic write leaves only a temporary file.
        check_id(marker.name, str(marker))
        if marker.name not in descriptors:
            raise common.DeployError(
                f"Missing installed metadata {metadata_path(state, marker.name)} for {marker}"
            )
        names.append(marker.name)
    return names


def dependents(descriptors, state, name):
    """Completed installs whose recorded requirements name this component."""
    return [
        other
        for other in installed_components(state, descriptors)
        if name in descriptors[other]["requires"]
    ]
