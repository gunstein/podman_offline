"""Route, client and API registrations, and the pending-operation record.

Install and uninstall use these; they do not depend on either. Staging
builds the registrations in a temporary directory, the pending record
(pending-operation.json) lists owners that still have to restart, and only
then are registrations written or deleted in the state directory (common.STATE).

Route and client registrations are public. An API registration is a
directory apis/<component>/ with value: the API's generated secret, private
like the API component's own secret files. Which owner variable receives it
comes from the owner's descriptor (api_secrets), never from the registration.
Staging and validation never read value; it is read when the owner's Secret
is rendered.
"""

import base64
import json
import os
import re
import shutil
import ssl
import tempfile
from pathlib import Path

import yaml

from . import catalog, common, templates
from . import render as rendering


def registration_stage(
    components, directory, known, state=None, configs=None, leaving=None
):
    """Stage existing and proposed registrations without changing live state.

    known maps component IDs to descriptors: installed metadata plus the incoming
    bundle in production; in dev, the source catalog's normalized entries
    (catalog.load_catalog), which have the same role fields. Each existing registration
    must belong to a known component; the role owners come from accepts.

    For the selected components the release files are authoritative: their
    installed registrations are never copied, and a role the release no longer
    declares is returned in removals. Absence for any other component never
    means removal. Returns (imports, updates, removals).

    leaving names a component that is being uninstalled: its registrations are
    left out, since an install that stopped can have written only a part of them.

    configs (dev) maps each component to its config before it is written; dev
    registrations then come only from the catalog, so existing ones are ignored.

    A selected component's API registration needs its secret value, which may
    not be generated yet: staging checks that the owner's descriptor has a line
    for the API and that the API's config declares the secret that line names,
    and api_updates adds the registration after generation. Staging never
    reads registered values.
    """
    state = state or common.STATE
    left_out = {*components, leaving}
    owners = catalog.role_owners(known, "registration owners")
    for name in catalog.ROLES:
        source = state / name
        if source.is_symlink():
            raise common.DeployError(
                f"Refuse symlinked shared registration directory: {source}"
            )
        # API registrations are private; routes and clients are public.
        (directory / name).mkdir(mode=0o700 if name == "apis" else 0o777)
        if configs is not None or not source.exists():
            continue
        for path in sorted(source.iterdir()):
            if path.is_symlink():
                raise common.DeployError(
                    f"Refuse symlinked public registration: {path}"
                )
            if name == "routes":
                owner = path.name[: -len(".conf")] if path.suffix == ".conf" else ""
                if not path.is_file() or owner not in known:
                    raise common.DeployError(
                        f"Unexpected public route registration: {path}"
                    )
                if owner not in left_out:
                    shutil.copy2(path, directory / name / path.name)
                continue
            if name == "apis":
                if path.name not in known:
                    raise common.DeployError(f"Unexpected API registration: {path}")
                # The selected component's own registration is rebuilt from its
                # release below; an interrupted earlier attempt may have left it
                # without value.
                check_api_registration(path, partial=path.name in left_out)
                if path.name not in left_out:
                    # Its value stays where it is; owner_secrets reads it there.
                    (directory / name / path.name).mkdir(mode=0o700)
                continue
            if not path.is_dir() or path.name not in known:
                raise common.DeployError(
                    f"Unexpected public client registration: {path}"
                )
            files = [path / "client.json", path / "client.crt"]
            for public in files:
                if public.is_symlink():
                    raise common.DeployError(
                        f"Refuse symlinked public client file: {public}"
                    )
            if path.name in left_out:
                continue  # The release decides, even after a partial prior write.
            target = directory / name / path.name
            target.mkdir()
            for public in files:
                shutil.copy2(public, target / public.name)
    updates, removals = {}, set()
    for component in components:
        for role, relative in (
            ("routes", "routes/" + component + ".conf"),
            ("clients", "clients/" + component),
            ("apis", "apis/" + component),
        ):
            if known[component][role] is None and (
                (state / relative).exists() or (state / relative).is_symlink()
            ):
                removals.add(relative)
        source = common.ROOT / "components" / component
        declared = {
            role: source / filename
            for role, filename in catalog.ROLE_FILES.items()
            if known[component][role] is not None
        }
        for role, filename in catalog.ROLE_FILES.items():
            if (role in declared) != (source / filename).is_file():
                raise common.DeployError(
                    f"{source / filename} must exist exactly when {component} declares {role}"
                )
        api_line = api_secret_line(component, known)
        if not declared and api_line is None:
            continue
        config_path = catalog.state_paths(component, state)[0]
        if configs is None:
            config = catalog.operator_config(known[component], config_path, state)[0]
        else:
            config = configs[component]
        if api_line is not None:
            check_api_source(component, api_line, config, config_path)
        if "routes" in declared:
            updates["routes/" + component + ".conf"] = declared["routes"].read_bytes()
        if "clients" in declared:
            updates.update(
                client_registration(component, declared["clients"], config, config_path)
            )
    for relative, data in updates.items():
        target = directory / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(data)
    routes = directory / "routes/installed.conf"
    routes.write_text(
        "\n".join(
            path.read_text()
            for path in sorted((directory / "routes").glob("*.conf"))
            if path != routes
        ),
        encoding="utf-8",
    )
    client_dirs = sorted(
        path for path in (directory / "clients").iterdir() if path.is_dir()
    )
    client_ids = [registered_client_id(path / "client.json") for path in client_dirs]
    duplicates = sorted({value for value in client_ids if client_ids.count(value) > 1})
    if duplicates:
        raise common.DeployError(
            "OIDC client IDs must be unique across components: " + ", ".join(duplicates)
        )
    index = directory / "clients/installed.json"
    index.write_text(
        json.dumps([path.name + "/client.json" for path in client_dirs]),
        encoding="utf-8",
    )
    # Imports overwrite files without deleting old entries; only these current indexes are read.
    imports = {}
    if owners["routes"]:
        imports[known[owners["routes"]]["accepts"]["routes"]] = [routes]
    if owners["clients"]:
        imports[known[owners["clients"]]["accepts"]["clients"]] = client_dirs + [index]
    if owners["apis"]:
        # A Secret, not a volume: owner_secrets renders it from the staged
        # API names, with values from staging or else from the state directory.
        imports[known[owners["apis"]]["accepts"]["apis"]] = [
            directory / "apis",
            state / "apis",
        ]
    return imports, updates, removals


def registered_client_id(path):
    """Read the OIDC client ID of one staged public registration."""
    try:
        client_id = json.loads(path.read_text(encoding="utf-8")).get("Id")
    except (OSError, ValueError, AttributeError):
        client_id = None
    if not isinstance(client_id, str) or not client_id:
        raise common.DeployError(
            f"Invalid public client registration: {path.parent.name}"
        )
    return client_id


CLIENT_PATH = re.compile(r"^(/[a-z0-9][a-z0-9-]*)+$")


CLIENT_KEYS = {"id", "base_path", "scopes", "certificate"}


def client_descriptor(path):
    """Read and check client.yaml: id, base_path, scopes and certificate.

    The app receives id and base_path through ENVIRONMENT lines that use
    @@CLIENT_ID@@ and @@CLIENT_BASE_PATH@@ (render.with_client_settings).
    """
    metadata = rendering.load_yaml(path)
    if (
        not isinstance(metadata, dict)
        or set(metadata) != CLIENT_KEYS
        or not isinstance(metadata["id"], str)
        or not common.ID.fullmatch(metadata["id"])
        or not isinstance(metadata["base_path"], str)
        or not CLIENT_PATH.fullmatch(metadata["base_path"])
        or metadata["scopes"] != ["openid", "profile", metadata["id"]]
        or not isinstance(metadata["certificate"], str)
        or Path(metadata["certificate"]).is_absolute()
        or ".." in Path(metadata["certificate"]).parts
    ):
        raise common.DeployError(
            f"Invalid public client descriptor: {path}; expected id, "
            "base_path (/path), scopes [openid, profile, <id>] and a relative "
            "certificate"
        )
    return metadata


def check_client_route(directory):
    """route.conf, if present, must have a location for client.yaml's base_path.

    A mismatch otherwise shows only as an OIDC failure at login.
    """
    path = directory / "client.yaml"
    if not path.is_file():
        return
    base_path = client_descriptor(path)["base_path"]
    route = directory / "route.conf"
    if route.is_file() and not re.search(
        r"\blocation\s+(=\s*)?" + re.escape(base_path) + r"[/\s{]",
        route.read_text(encoding="utf-8"),
    ):
        raise common.DeployError(
            f"{route} has no location for base_path {base_path} from {path}"
        )


def client_registration(component, path, config, config_path):
    """Build one public OIDC client registration from client.yaml.

    Protocol of the existing apps and Identity: the app requests its client ID
    as a scope, so scopes are exactly [openid, profile, <id>], and the redirect
    URI is PUBLIC_ORIGIN + base_path + /auth/callback. The client ID and
    base_path must match the app's settings (check_client_identity compares
    them when client.yaml names the variables); they may differ from the
    component ID. Only public certificates are accepted.
    """
    metadata = client_descriptor(path)
    certificate = rendering.resolve_path(metadata["certificate"], config_path.parent)
    try:
        certificate_bytes = certificate.read_bytes()
    except OSError:
        raise common.DeployError(
            f"Missing public client certificate {certificate} (certificate in {path})"
        ) from None
    try:
        ssl.PEM_cert_to_DER_cert(certificate_bytes.decode("ascii"))
    except (ValueError, UnicodeError):
        raise common.DeployError(
            f"Expected a public PEM certificate in {certificate}"
        ) from None
    rendering.public_origin(config.get("PUBLIC_ORIGIN"), config_path)
    origin = config["PUBLIC_ORIGIN"].rstrip("/")
    prefix = "clients/" + component + "/"
    return {
        prefix + "client.crt": certificate_bytes,
        prefix + "client.json": json.dumps(
            {
                "Id": metadata["id"],
                "RedirectUris": [origin + metadata["base_path"] + "/auth/callback"],
                "Scopes": metadata["scopes"],
                "Certificate": "client.crt",
            },
            sort_keys=True,
        ).encode("utf-8"),
    }


def check_api_registration(directory, partial=False):
    """An API registration is a directory holding only the file value.

    partial: the registration is about to be rewritten (the API being
    installed), so a missing value from an interrupted attempt is accepted.
    """
    names = (
        []
        if directory.is_symlink() or not directory.is_dir()
        else [path.name for path in directory.iterdir()]
    )
    value = directory / "value"
    if (
        directory.is_symlink()
        or not directory.is_dir()
        or names not in ([["value"], []] if partial else [["value"]])
        or value.is_symlink()
        or (names and not value.is_file())
    ):
        raise common.DeployError(
            f"Invalid API registration: {directory} must be a directory holding "
            "only the file value; restore it from backup or remove it, then run "
            "the same install again"
        )


def api_secret_line(component, known):
    """Identity's line for this API ({"index", "secret"}), or None for a non-API.

    The installed (or incoming) Identity's descriptor is the only mapping; an
    API it does not list is refused before anything is written.
    """
    owner = known[component]["apis"]
    if owner is None:
        return None
    line = known.get(owner, {}).get("api_secrets", {}).get(component)
    if line is None:
        raise common.DeployError(
            f"{component} is an API of {owner}, but the {owner} release has no "
            f"ApiResources__<n>__ApiSecrets__0__Value line naming a {component} "
            f"secret; install the {owner} release that lists {component} first"
        )
    return line


def check_api_source(component, line, config, config_path):
    """The secret Identity's line names must be declared in the API's config; no reads."""
    group, key = line["secret"].split("/")
    where = f"identity's ApiResources__{line['index']}__ApiSecrets__0__Value"
    if group not in rendering.file_group_sources(config, common.SECRET_FILES):
        raise common.DeployError(
            f"{where} names {line['secret']}; declare {common.SECRET_FILES}.{group} "
            f"in {config_path}"
        )
    keys = rendering.secret_keys(config, config_path, [], component).get(group)
    # None: a missing source, reported with its path by the file checks.
    if keys is not None and key not in keys:
        raise common.DeployError(
            f"{where} names {line['secret']}, but {common.SECRET_FILES}.{group} in "
            f"{config_path} provides no key {key!r}"
        )


def api_value(path, where):
    """Read one registered value; errors never include it."""
    try:
        value = path.read_bytes().decode("utf-8")
    except (OSError, UnicodeError):
        raise common.DeployError(f"Invalid API registration value: {where}") from None
    if not value:
        raise common.DeployError(f"Invalid API registration value: {where}")
    return value


def api_registration(component, line, config, config_path):
    """Build one private API registration from the secret Identity's line names.

    Call after the component's secrets are generated. The file is used byte
    for byte, as the API's own ENVIRONMENT recipe gives it to the API; text a recipe
    would change (a trailing newline) or refuse is refused here, so both sides
    see the same value. Identity receives the raw value and hashes it itself.
    """
    check_api_source(component, line, config, config_path)
    group, key = line["secret"].split("/")
    where = f"API secret {line['secret']} of {component}"
    items = rendering.load_file_group(
        {common.SECRET_FILES: {group: config[common.SECRET_FILES][group]}},
        common.SECRET_FILES,
        config_path.parent,
        component,
    )[group]
    item = next((item for item in items if item.name == key), None)
    if item is None:
        raise common.DeployError(f"{where}: missing source file")
    try:
        secret = item.read_bytes().decode("utf-8")
    except (OSError, UnicodeError):
        raise common.DeployError(f"{where}: unreadable or invalid UTF-8") from None
    if not secret:
        raise common.DeployError(f"{where}: empty secret")
    try:
        templates.check_text(secret, where, "the API secret")
    except common.DeployError:
        raise common.DeployError(
            f"{where}: an API secret must be one line of text without a trailing "
            "newline, surrounding spaces, quotes, ; or control characters "
            f"({item})"
        ) from None
    return {"apis/" + component + "/value": secret.encode("utf-8")}


def api_updates(components, known, imports, configs):
    """Stage the API registrations of components whose secrets now exist.

    configs maps each rendered component to (config, config_path); its secrets
    are generated here if missing (dev renders the owner before the API).
    Returns the updates; the staged copies feed owner_secrets.
    """
    owner = catalog.role_owners(known, "registration owners")["apis"]
    updates = {}
    for component in components:
        if known[component]["apis"] is None:
            continue
        staged = imports[known[owner]["accepts"]["apis"]][0] / component
        config, config_path = configs[component]
        rendering.generate_secrets(config, config_path.parent)
        update = api_registration(
            component, api_secret_line(component, known), config, config_path
        )
        staged.mkdir(mode=0o700)
        rendering.write_private(
            staged / "value", str(update["apis/" + component + "/value"], "utf-8")
        )
        updates.update(update)
    return updates


def owner_secrets(component, imports, known):
    """Render the registration Secret this component accepts, or nothing.

    One key per registered API: ApiResources__<n>__ApiSecrets__0__Value, with
    <n> from this owner's descriptor (api_secrets). The value comes from
    staging (this install's API) or else the installed registration.
    """
    name = known[component]["accepts"].get("apis")
    if name is None:
        return []
    mapping = known[component]["api_secrets"]
    data = {}
    if name in imports:
        staged, installed = imports[name]
        for directory in sorted(path for path in staged.iterdir() if path.is_dir()):
            value = directory / "value"
            if not value.is_file():
                value = installed / directory.name / "value"
                if value.is_symlink():
                    raise common.DeployError(
                        f"Refuse symlinked API registration: {value}"
                    )
            if directory.name not in mapping:
                raise common.DeployError(
                    f"{component} has no line for the registered API "
                    f"{directory.name}; uninstall {directory.name} or install a "
                    f"{component} release that lists it"
                )
            index = mapping[directory.name]["index"]
            key = f"ApiResources__{index}__ApiSecrets__0__Value"
            data[key] = base64.b64encode(
                api_value(value, directory.name).encode("utf-8")
            ).decode("ascii")
    doc = {
        "apiVersion": "v1",
        "kind": "Secret",
        "metadata": {"name": name},
        "type": "Opaque",
        "data": data,
    }
    if len(yaml.safe_dump(doc)) > common.MAX_SECRET_SIZE:
        raise common.DeployError(f"Registration Secret {name} is too large")
    return [doc]


def write_registrations(updates, state=None, removals=()):
    """Write changed public registrations privately and delete removed ones.

    Unchanged files are kept. Callers record owner work first (save_pending),
    because a deleted registration no longer shows that its owner must restart.
    """
    state = state or common.STATE
    if any(
        (state / relative).is_symlink() for relative in list(updates) + list(removals)
    ):
        raise common.DeployError("Refuse symlinked public registration output")
    for relative, data in updates.items():
        target = state / relative
        if target.is_file() and target.read_bytes() == data:
            continue
        for parent in reversed(list(Path(relative).parents)[:-1]):
            (state / parent).mkdir(mode=0o700, exist_ok=True)
        target.parent.chmod(0o700)
        # Another name beside a registration would make it invalid.
        rendering.write_private(target, data.decode("utf-8"), work=state)
    for relative in sorted(removals):
        target = state / relative
        if target.is_dir():
            for child in target.iterdir():
                if child.is_symlink() or not child.is_file():
                    raise common.DeployError(
                        f"Refuse unexpected public registration file: {child}"
                    )
            shutil.rmtree(str(target))
        elif target.exists():
            target.unlink()


def component_imports(component, imports, known):
    """Return the registration archives this component accepts, if any."""
    selected = {
        volume: imports[volume]
        for role, volume in known[component]["accepts"].items()
        if volume in imports and role not in catalog.SECRET_ROLES
    }
    return selected or None


def registration_changes(updates, owners, state=None, removals=()):
    """Compare before writing so unfinished owners can be recorded first.

    Returns the owners that must rebuild their imports and restart. A removed
    registration whose role no known component accepts has no owner to
    restart; recording None would make the pending record unreadable.
    """
    changed = {owners[relative.split("/", 1)[0]] for relative in removals}
    for relative, data in updates.items():
        target = (state or common.STATE) / relative
        if target.is_symlink():
            raise common.DeployError("Refuse symlinked public registration output")
        if not target.is_file() or target.read_bytes() != data:
            changed.add(owners[relative.split("/", 1)[0]])
    return changed - {None}


def begin_install(component, descriptor):
    """Keep the attempt pending until its completion marker is durably written.

    Even with no registration owners, a reinstall can change deployed files
    while its old version marker and running service still look successful.
    The record names the version and build whose files this attempt
    publishes; a rendering release that resumes another delivery's attempt
    takes it over.
    """
    product = descriptor["product"]
    delivery = {"version": descriptor["version"], "build": descriptor["build"]}
    pending = check_pending("install", component, product)
    if pending is not None and any(pending[k] != v for k, v in delivery.items()):
        pending = dict(pending, **delivery)
        save_pending(pending)
    if pending is None:
        save_pending(
            {
                "operation": "install",
                "component": component,
                "product": product,
                "owners": [],
                **delivery,
            }
        )


def apply_registration_updates(component, descriptor, updates, removals, owners):
    """Record unfinished owners durably before writing or deleting registrations."""
    product = descriptor["product"]
    pending = check_pending("install", component, product)
    changed = registration_changes(updates, owners, removals=removals) | set(
        pending["owners"] if pending else []
    )
    if changed:
        pending = {
            "operation": "install",
            "component": component,
            "product": product,
            "version": descriptor["version"],
            "build": descriptor["build"],
            "owners": sorted(changed),
        }
        save_pending(pending)
    write_registrations(updates, removals=removals)
    return changed, pending


def pending_path():
    """Keep retry metadata outside releases; never traverse a symlinked state path."""
    path = common.STATE / "pending-operation.json"
    if any(parent.is_symlink() for parent in [path] + list(path.parents)):
        raise common.DeployError("Refuse symlinked pending-operation state")
    return path


def load_pending():
    """Accept only the small, component-scoped install/uninstall retry record.

    The record names its product: when the last component's metadata is
    already gone, it is the only place that still says whose work this is.
    """
    path = pending_path()
    if not path.exists():
        return None
    try:
        if not path.is_file() or path.stat().st_mode & 0o077:
            raise ValueError("private regular file required")
        state = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(state, dict):
            raise TypeError("record required")
        operation = state.get("operation")
        keys = {"operation", "component", "product", "owners"}
        if operation == "uninstall":
            keys.update(("delete_data", "volumes", "stopped"))
        elif operation != "install":
            raise ValueError("operation")
        else:
            keys.update(("version", "build"))
            catalog.version_number(state.get("version"))
            if not isinstance(state.get("build"), int):
                raise TypeError("build")
            catalog.build_number(state["build"], "build")
        component = state.get("component")
        if (
            set(state) != keys
            or not isinstance(component, str)
            or not common.ID.fullmatch(component)
            or not isinstance(state["product"], str)
            or not common.PRODUCT.fullmatch(state["product"])
        ):
            raise ValueError("component/fields")
        owners = state["owners"]
        # Owners are checked against the descriptors when the operation resumes.
        if (
            not isinstance(owners, list)
            or any(
                not isinstance(owner, str) or not common.ID.fullmatch(owner)
                for owner in owners
            )
            or len(set(owners)) != len(owners)
            or component in owners
        ):
            raise ValueError("owners")
        if operation == "uninstall":
            volumes = state["volumes"]
            if (
                type(state["delete_data"]) is not bool
                or type(state["stopped"]) is not bool
                or not isinstance(volumes, list)
                or any(
                    not isinstance(name, str)
                    or not common.ID.fullmatch(name)
                    or not name.startswith(component + "-")
                    for name in volumes
                )
                or len(set(volumes)) != len(volumes)
            ):
                raise ValueError("uninstall fields")
    except (OSError, ValueError, TypeError, UnicodeError, common.DeployError):
        raise common.DeployError(
            "Invalid pending-operation state; no changes made"
        ) from None
    return state


def check_pending(operation, component, product, delete_data=False):
    """Reject conflicting lifecycle commands; resume only the recorded operation.

    product is the bundle's product; another product's bundle never resumes or
    clears the record, even with the same component ID. An install record
    names the version and build that last published files; every retry renders again.
    """
    state = load_pending()
    if state is None:
        return None
    if state["product"] != product:
        raise common.DeployError(
            "Pending "
            + state["operation"]
            + " of "
            + state["component"]
            + " belongs to product "
            + state["product"]
            + "; this bundle belongs to "
            + product
            + ". Finish it with that product's bundle"
        )
    if state["operation"] != operation or state["component"] != component:
        flag = " --delete-data" if state.get("delete_data") else ""
        raise common.DeployError(
            "Pending "
            + state["operation"]
            + " for "
            + state["component"]
            + "; finish with that component's bundle: ./deploy.sh "
            + state["operation"]
            + flag
        )
    if operation == "uninstall" and state["delete_data"] != delete_data:
        raise common.DeployError(
            "Pending uninstall requires the same --delete-data choice"
        )
    return state


def sync_pending_directory():
    """Make journal replacement/removal durable before proceeding to side effects."""
    descriptor = os.open(str(common.STATE), os.O_RDONLY | os.O_DIRECTORY)
    try:
        os.fsync(descriptor)
    finally:
        os.close(descriptor)


def save_pending(state):
    """Atomically replace private metadata; an interrupted write retains the old record."""
    path = pending_path()
    descriptor, temporary = tempfile.mkstemp(prefix=".pending-", dir=str(common.STATE))
    try:
        with os.fdopen(descriptor, "w", encoding="utf-8") as stream:
            json.dump(state, stream, sort_keys=True)
            stream.write("\n")
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, str(path))
        sync_pending_directory()
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)


def clear_pending():
    """Remove only the successfully completed current operation's record."""
    pending_path().unlink()
    sync_pending_directory()


def acknowledge_owner(state, owner):
    """Record that one owner's restart finished, so a retry skips only that owner.

    Both lifecycle operations still have final steps after the last owner;
    only the operation itself clears its record after those steps succeed.
    """
    state["owners"].remove(owner)
    save_pending(state)
