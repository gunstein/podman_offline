# Components and the catalog

A product is a set of components. Each component is one directory under
`components/` and one entry in `bundles.yaml`, and it becomes one offline
bundle. The deploy tools read these declarations; they contain no list of
component names. The six shipped components (`platform`, `identity`, `app1`,
`app2`, `app3`, `help`) are one demo product, not a built-in model. `app3` is
the .NET/TypeScript demo of backlog 71; the fixed acceptance matrix installs
the other five.

## Three representations of one model

| Where | File | Written by | Read by |
| --- | --- | --- | --- |
| Source checkout | `bundles.yaml` (the catalog) | you | `./deploy.sh validate`, `./deploy.sh prepare`, `dev/dev.sh`, `./build-bundle.sh`, image helpers |
| Unpacked bundle | `bundle.yaml` (one compiled descriptor) | `./build-bundle.sh` | `init-config`, `validate`, `install`, `uninstall` |
| Target host | `/var/lib/<product>/state/metadata/<id>.json` | `install` | later installs and uninstalls of any component |

`deployment/catalog.py` validates all three with the same rules. The compiled
descriptor adds what the target cannot look up: the component's version and the
version ranges of its dependencies. Installed metadata lets a target find the
dependents and registration owners of a component without the source checkout,
and without the release directories of other components.

## The catalog: `bundles.yaml`

```yaml
product: myproduct          # required; names the whole installation
gateway: platform           # optional: the reverse proxy component
identity: identity          # optional: the component that registers OIDC clients and API secrets
components: [platform, identity, app1, reports]   # component IDs only
```

A component has no fields in the catalog. Everything else is derived from
`gateway:`, `identity:` and the component's files (backlog 77):

| Rule | Result |
| --- | --- |
| The gateway | Receives every `route.conf` in the volume `<gateway>-routes`, which its manifests must mount. |
| Every other component, when a gateway is set | Reads the gateway's `PUBLIC_ORIGIN` and `HTTPS_PORT` and requires the gateway. |
| A component with `route.conf` | Registers it with the gateway. Without a gateway, or on the gateway itself, it is refused. |
| A component with `client.yaml` | Registers it with identity and requires identity. It needs a gateway (the redirect URI uses the public origin); not on the gateway or identity itself. |
| A component whose secret identity's `ApiResources__<n>__ApiSecrets__0__Value` line names | Is an API: identity receives that secret ([API secrets](#api-secrets)) and the API requires identity. |
| Identity | Receives clients in `<identity>-clients` only while some component has `client.yaml`, and API secrets in the platform-rendered Secret `<identity>-apis` only while some component is an API. |
| A component with none of these files | Has no link to identity and does not depend on it. |

Dependencies exist only through these rules: the gateway, then identity. The
earlier map form with per-component fields (`requires`, `upgrade`, `shares`,
`public_from`, `routes`, `clients`, `apis`, `accepts`) is refused; there is
only one way to write a catalog. An explicit dependency between two
applications is not supported now (product owner, 2026-10-31). `./deploy.sh validate` prints what was derived:

```text
[OK] platform: receives routes in platform-routes
[OK] app3: public settings and routes from platform; client.yaml -> identity; API secret -> identity; requires platform, identity
[OK] help: public settings and routes from platform; requires platform
```

Unknown fields, duplicate keys and invalid values are refused before any file,
secret, image or service is touched. Errors name the file, the component and
the rule. The normalized result is compiled into each `bundle.yaml` exactly as
before, so targets never derive anything themselves.

### Product name

`product:` names everything the installation creates: the releases
`<product>-<id>-<version>-<build>` and their RPMs, the installation root
`/var/lib/<product>` with the bootstrap file `~/.<product>/<product>.env` of the
explicitly chosen runtime account (backlog 64), the units `<product>-<id>.service` with their Quadlet
files, and the shared network `<product>`. It is compiled into every
`bundle.yaml` and installed metadata, so the target needs no other setting;
install and uninstall refuse a bundle whose product differs from the installed
components'. Use lowercase letters, digits and inner hyphens, a letter first and
at most 32 characters. The demo uses `myproduct`; the renamed acceptance product
uses `shop`.

### Component IDs

IDs use lowercase letters, digits and inner hyphens: `my-identity` is valid,
`my_identity` and `MyIdentity` are not. An ID becomes the prefix of every Pod,
Secret, PVC and ConfigMap the component owns, its systemd unit
(`<product>-<id>.service`) and directory names, so names are checked, never
rewritten. `installed`, `metadata`, `routes`, `clients`, `apis` and `files` are
reserved for shared state on the target. No ID may be another ID followed by
`-`: with `orders` and `orders-data`, the name `orders-data-db` would belong to
both, so their volumes could be confused. The catalog and install refuse such a
pair, also against already installed components.

Component IDs, image names, resource names, public URL paths and OIDC client
IDs are separate things. Only resource names carry the component ID; for
example the renamed acceptance product serves component `inventory` at `/stock`
with client ID `inventory` and component `orders` with client ID `orders-web`.

### Selection

The catalog is the product. Only listed components are prepared, started in
dev, scanned for images, built, bundled and guarded. A target runs the
components its environment file lists ([the components of a target
environment](#the-components-of-a-target-environment)). A directory under
`components/` without a catalog entry is ignored, even if it is invalid. A
listed component whose directory is missing is an error, not a silent removal.

### Dependencies and order

Every component except the gateway depends on the gateway, and a component
with `client.yaml` or an API secret depends on identity. Components are
processed in dependency order: dependencies first, otherwise in catalog order.
Manifests inside a component keep their file order.

Each bundle records a version range for every dependency, computed from that
dependency's version when the bundle is built: the same minor series while the
version is 0.x (`0.4.2` gives `{min: 0.4.2, before: 0.5.0}`), otherwise the same
major series. The dependency's version is its effective version for this
build (`--version`, else its declared `version`), so a prerelease such as
`1.4.0-rc.2` gives `{min: 1.4.0-rc.2, before: 2.0.0}`. Install refuses a missing or incompatible dependency, and an
upgrade that would break the recorded range of an installed dependent.
Uninstall refuses while an installed component still requires it.

### Versions and upgrades

A component's source version is the `version` key of its optional
[`components/<id>/component.yaml`](#a-components-version-and-own-images-componentyaml)
(backlog 99). Give one version as text, for example `version: '1.2.3'` or
`version: '1.2.1-rc.2'`; `version_file` is not accepted in `bundles.yaml`,
and a `components/<id>/VERSION` file is not read. The value may instead be
exactly one `@@$NAME@@`, for example `version: '@@$ORDERS_VERSION@@'`, when
a tool such as MinVer exports the version: the named
[environment variable](#environment-variables-name) must then hold one
valid version wherever the version is used (backlog 97.1). Only the named
variable is read. An unset or invalid variable stops resolution without a fallback.
The error names the variable and `component.yaml` and withholds the value.
Quote references starting with `@` to make the file valid YAML.
A partial reference such as `1.2.@@$PATCH@@` or a YAML number such as
`version: 1.2` is invalid when the version is needed.
The version is needed only where it is used (backlog 89): by a production
build without `--version` for that component when it builds it or one of
its direct dependents (backlog 95.2), and in dev only by
`@@COMPONENT_VERSION@@`. Only there is it checked: a version nothing uses is
never interpreted, and its variable is never read. The file itself is
checked by every command that loads the catalog. A component whose images
have explicit tags or come from `config/images.yaml` works in dev without a
version. `./build-bundle.sh --version
<component>=<version>` replaces it for one build, for example a prerelease
`1.3.0-rc.2`; accepted versions are `X.Y.Z` and `X.Y.Z-<label>.<n>` (a
lowercase label; no number with a leading zero, so one version has one
spelling), ordered as `rc.2 < rc.10 <
1.3.0`. Every build also has a build number (`--build <n>`, 1 when it is
omitted; backlog 103), so the
delivery identity is component, version and build, and builds are ordered by
version, then build (backlog 88). Components released together keep the same
number in their separate files. A build refuses a missing or invalid version
of a component it builds or of a direct dependency of one, and an invalid
`--version` for any component, before any output; other components need no
version and their image variables are not resolved. Each bundle retains an
informational root `VERSION` and `<component>_version.txt`
(`<version>.<git hash>`, then the build time);
installed metadata stores its compiled version, so existing installations need
no migration.

Every install renders and restarts the component again, also at the same
version and build, so a changed `config.yaml` or a replaced credential takes effect by
installing again. An older version or build than the installed one is refused
(backlog 77 removed the earlier `upgrade:` choice).

#### Finding the external versions an operation needs

Integrations can use the two supported functions below to find the
external versions to compute. Their helpers are internal. For both,
`root` is the checkout directory as a `pathlib.Path`, such as `common.ROOT`.
They return a dictionary `{component: NAME}` in catalog order for needed
versions declared as `version: '@@$NAME@@'`. They read source files and
never read environment variable values. Dev also checks override names.
A variable is listed even if already set, once per component that needs it.
The caller keeps exported values and decides how to compute missing ones.
Literal, missing and other forms give no entry. The command itself checks
each version it uses.

`deployment.catalog.dev_version_variables(root)` lists the components whose
dev images use their version: `@@COMPONENT_VERSION@@` in a container or init
container image, directly or through a `component.yaml` image that no
`<NAME>_OVERRIDE` replaces (only the presence of the override's name is
checked, as dev does). A version dev does not use is not listed and not
interpreted.

`deployment.catalog.build_version_variables(root, selected=(), versions=None)`
accepts an iterable of component IDs as `selected` (empty for all) and
the build's `--version` arguments as a `{component: version}` mapping
(`None` for no explicit versions). It considers the built components and
their direct dependencies, skipping those with an explicit version.
Only the keys of `versions` are used. The build itself checks the values.

```python
from deployment import catalog, common

for_dev = catalog.dev_version_variables(common.ROOT)
for_build = catalog.build_version_variables(common.ROOT, ["orders"], {})
# for_build == {"login-service": "LOGIN_VERSION", "orders": "ORDERS_VERSION"}
```

Both functions report catalog errors and invalid variable names in
needed references. The build query also rejects unknown selected IDs.
The dev query reads every manifest, even after finding a version use.
Handle `common.DeployError` for validation failures, `yaml.YAMLError` for
invalid YAML and `OSError` for file access errors. Diagnostics may name
files, keys and IDs but never show exported values. Neither function
imports `bundle.py` or `rpms.py`.

### Public settings

`PUBLIC_ORIGIN` and `HTTPS_PORT` are written once, in the gateway's
`config.yaml`. Every other component reads them from there when it is
validated, installed or prepared in dev; its own `config.yaml` does not hold
them, and a copy there is refused ("is read from gateway's config.yaml; remove
it here"). `init-config` checks the installed gateway's values but writes none
of them. To change the public address, edit the gateway's `config.yaml` and
install the components again. Without a gateway, a component that uses them
sets them in its own config. No other setting is shared between components.

### Component dev configuration

Source dev merges the component defaults, then the developer's local
`config/dev.yaml` (untracked, for every component). A setting replaces the
whole value; a `SECRET_FILES`/`VOLUME_FILES` ID replaces only that ID's source
list in the component it starts with, which must declare it. Its reserved
`overrides` block adds or replaces container variables as a target environment
file does ([environment overrides](#environment-overrides-the-targets-environment-file));
it is no setting and never reaches `build/dev/<id>/config.yaml`. The file is
excluded from bundles and never read by production `init-config`, `validate`
or `install`.

Every other component gets the gateway's effective dev `PUBLIC_ORIGIN` and
`HTTPS_PORT`, as production reads them from the gateway's `config.yaml`. A
component that sets either in its own `config.defaults.yaml` is refused. The
gateway's effective dev config includes `config/dev.yaml`, so a global value
reaches every component identically.

Relative file sources still resolve from `build/dev/<id>/`; generated config
there is output, never an input layer. See the [configuration examples and
precedence](../README.md#configuration-and-initialization). Portable shipped-file
references use `component_file` as described below.

### Bundled component file references

`SECRET_FILES` and `VOLUME_FILES` sources have exactly one of `path` or
`component_file`. The latter is relative to `components/<id>/files/` in the source
checkout or selected bundle (`common.ROOT`), with explicit current-component
context. It is retained logically in initialized config, so a newer bundle can
deliver changed bytes without config edits. Missing files fail; no source, sibling
or old-release fallback exists. Stable reference names remain part of the
operator's retained config contract.

A generated file, or a PFX with `certificate: signing-pfx`
([signing PFX](PFX-CREDENTIALS.md)), is made only while it is new. If it is
missing and the installed release uses it, `install` stops and asks for the
backup. Dev makes a new one. Write a `generate` name in its shortest form (`key`,
not `./key`); another spelling is refused.

`component_file` cannot generate credentials or supply a database password.
Symlinks and special files throughout selected trees, absolute/traversing paths
and missing component context are refused before writes. Delivery remains the
existing Secret/import-archive/PVC flow, with existing names, duplicate, type and
size rules. Secret delivery of a component file explicitly selects public bundle
content; external/generated credentials stay protected by the bundle guard.
Validation inspects names/types without reading input bytes.

For `sts`, use `component_file: sql/010-reference.sql` for shipped migrations in
`config.defaults.yaml`. A `config/dev.yaml` entry for the same ID can repeat that reference and add
`path: ~/dev-inputs/sts/900-dev-users.sql` for a sensitive local dev seed outside
`files/`. Production needs only the shipped input; the local path is neither
packaged nor read there. All of `files/` ships, including dev-only files stored
there. Test passwords must stay in external/generated credentials. See the
[complete sts example and offline upgrade commands](../README.md#portable-component-files).

Input resolution never executes or templates SQL. The consuming image owns that
behavior. Import volumes retain unlisted files, so removing a migration source
does not remove its old imported copy; run an explicit file list or keep a
history table instead of executing everything in the volume. The demo runs each
idempotent file in its own transaction (`--single-transaction`), so a failed file
rolls back while completed files stay committed; it adds no migration framework
or cross-file rollback guarantee.

### Reserved configuration names

All settings are written the same way, but these names have built-in meaning.
The tools must know them to validate values, derive the hostname and build
redirect URIs, so they cannot be renamed:

| Name | What the tools do with it |
| --- | --- |
| `PUBLIC_ORIGIN` | Validated as an HTTPS origin; set only in the gateway's `config.yaml` and read from there by every other component; OIDC redirect URIs are built from it |
| `HTTPS_PORT` | Validated as a port 1-65535; set and read like `PUBLIC_ORIGIN` |
| `PUBLIC_HOSTNAME` | Always derived from `PUBLIC_ORIGIN`; setting it is an error |
| `SECRET_FILES`, `VOLUME_FILES` | File-source declarations, not placeholder values |
| `SECRET_TEMPLATES` | Refused in every config file; the platform's internal name for the Secrets it renders from `ENVIRONMENT` and `MOUNTS` |
| `ENVIRONMENT`, `MOUNTS` | Each container's environment and mounted files; only in the release's `config.defaults.yaml`, never in the operator's `config.yaml` or a dev file |
| `overrides` | Only in `config/dev.yaml` and a target environment file `/var/lib/<product>/state/<environment>.yaml`: per-component `ENVIRONMENT` overrides ([environment overrides](#environment-overrides-the-targets-environment-file)); never a setting |
| `COMPONENT_VERSION` | Only in a container `image`: the component's version (`--version`, else the `version` in its `component.yaml`) ([image versions](#image-versions-configimagesyaml)) |
| Any other name, e.g. `PUBLIC_MY_SETTING` | Only replaces `@@NAME@@` in its own component |

A name in `config/images.yaml` is an image variable and cannot also be a
setting in a component's `config.defaults.yaml`.

A `PUBLIC_` prefix has no meaning of its own. `catalog.PUBLIC_KEYS` holds the
two public names in code.

### Registrations: routes, OIDC clients and API secrets

| Registration | In the component | Received by |
| --- | --- | --- |
| Route | `route.conf`, an nginx location block | the gateway: volume `<gateway>-routes` with `installed.conf`, every route concatenated |
| OIDC client | `client.yaml` | identity: volume `<identity>-clients`, one directory per component plus `installed.json` |
| API secret | the API's own declared secret, named on identity's `ApiResources__<n>__ApiSecrets__0__Value` line | identity: Secret `<identity>-apis`, one key per API |

The receiving component's manifests must mount the volume in a container
(declaring it as a Pod volume is not enough; `validate` refuses that). Both
are rebuilt from the current registrations on every change, so removed
registrations do not stay active.

`client.yaml` follows the protocol of the existing apps and Identity:

```yaml
id: orders-web                 # any valid ID, unique across clients
base_path: /orders             # redirect URI is origin + base_path + /auth/callback
scopes: [openid, profile, orders-web]   # the app requests its client ID as a scope
certificate: credentials/client/client.crt   # public certificate, relative to the config folder
```

Only public certificates are accepted. The app receives the id and base path
from this file through `ENVIRONMENT`, so they are written only here:

```yaml
ENVIRONMENT:
  backend:
    APP_ID: '@@CLIENT_ID@@'
    BASE_PATH: '@@CLIENT_BASE_PATH@@'
```

`CLIENT_ID` and `CLIENT_BASE_PATH` exist only for a component with
`client.yaml` and cannot be set in config. `route.conf` must have a `location`
for `base_path`; `validate`, `prepare` and `install` check that first, because
a mismatch would otherwise show only as an OIDC failure at login.

Restarts follow the changes: no change restarts no owner, a route change the
gateway, a client change identity, an API secret change identity. The selected
component restarts first and the receivers after it, so a gateway publishes a
route only once the service behind it is back. Unrelated components never
restart.

## One config file per component: `config.defaults.yaml`

A component has one config file. Its top part holds the settings and secrets
the operator owns; `ENVIRONMENT` holds the environment of each container,
which belongs to the release:

```yaml
# components/orders/config.defaults.yaml

# Settings the operator may change: init-config copies them to config.yaml.
DB_HOST: orders-postgres
SECRET_FILES:
  orders-database-password:
  - path: credentials/database
    generate: [password]

# The environment of each container. It comes with the release and is never
# copied to config.yaml.
ENVIRONMENT:
  backend:
    ASPNETCORE_HTTP_PORTS: 5000
    Authentication__Authority: '@@PUBLIC_ORIGIN@@/identity'
    ConnectionStrings__Default: 'Host=@@DB_HOST@@;Database=orders;Username=orders;Password=@@secret:orders-database-password/password@@'
```

- `init-config` copies everything except `ENVIRONMENT` to the operator's
  `config.yaml`; the operator's file may not contain `ENVIRONMENT`. A new
  release therefore always brings its own environment, while the operator's
  values stay.
- Placeholders: `@@NAME@@` is a setting from the top part (or a shared public
  setting); `@@secret:<id>/<key>@@` is the file `<key>` of `SECRET_FILES.<id>`;
  `@@$NAME@@` is a variable of the process environment
  ([environment variables](#environment-variables-name)); `@@@@` is a literal
  `@@` ([a literal @@](#a-literal--in-templates)). There is no other form,
  and a secret is always declared in `SECRET_FILES` with its path.
- Every value is the text as written: `UMASK: 0022`, `ENABLED: yes` and
  `VERSION: 1.10` reach the container unchanged. Quote values that start with
  `@@`.
- Lines without a secret become the ConfigMap `<component>-<container>-env`;
  lines with one become the Secret `<component>-<container>-env-secret`. The
  platform adds `envFrom` for both to that container; nobody writes those
  names. `./deploy.sh validate` shows each container without values:

  ```text
  [OK] orders/backend: ENVIRONMENT -> 2 settings (ConfigMap orders-backend-env), 1 secret (Secret orders-backend-env-secret: orders-database-password)
  ```

Rules, each refused before anything is written with the file and the next step:

- `<container>` must be exactly one container (regular or init) of the
  component. A container in `ENVIRONMENT` has no hand-written `envFrom`, and a
  variable may not be both here and in the manifest's `env` (compared ignoring
  case, as .NET does).
- Keys: letters, digits, `_`, `-`, `.`, not starting with a digit; use `__`
  instead of `:`. Values: one line of text, no lists or maps.
- A secret must be declared in this component's `SECRET_FILES`; the error lists
  the declared IDs. A component uses only its own secrets (IDs starting with
  its own ID); the one exception is identity's API secret line below.
- Values follow the [secret value](#secret-values-in-environment-and-mounts) text rules: no
  surrounding spaces, quotes, `;`, control characters or `@@` in a substituted
  value. A secret that does not fit uses `secretKeyRef` in the manifest.
- `POSTGRES_PASSWORD_FILE` may be an `ENVIRONMENT` line (backlog 83): the
  platform's database check reads the container's effective environment.
  Declare it either in `ENVIRONMENT` or in the container's manifest `env`,
  never both. The same database password protection applies in both cases.

### Environment overrides: the target's environment file

One product is delivered to several environments (backlogs 84 and 85). Each
target may run a different set of components, and a few container variables
(log levels, feature switches, limits, the registration of an optional API)
may differ, while every other declaration is shared. Bundles and RPMs are
built once, without any environment; the target's own environment file
decides at deployment. The common values stay in the component's
`config.defaults.yaml`:

```yaml
# components/app1/config.defaults.yaml
ENVIRONMENT:
  app:
    Logging__LogLevel__Default: Information
    Features__Reports: "false"
```

The operator places the environment file in the runtime account's state
directory, `/var/lib/<product>/state/<environment>.yaml`
([manual](PRODUCTION-INSTALL.md#6-place-the-environment-file)):

```yaml
# /var/lib/myproduct/state/prod1.yaml
components: [platform, identity, app1]
overrides:
  app1:
    ENVIRONMENT:
      app:
        Features__Reports: "true"
        Reports__MaxRows: "500"
```

and deploys it with `<product> --environment prod1`. app1's container `app`
then gets `Logging__LogLevel__Default: Information` (kept),
`Features__Reports: "true"` (replaced) and `Reports__MaxRows: "500"` (added),
as the generated ConfigMap `app1-app-env`. The same bundles serve prod2 with
another file. In dev, the same block is the reserved `overrides` key of
`config/dev.yaml`, next to its settings and file-source overrides:

```yaml
# config/dev.yaml
PUBLIC_ORIGIN: https://dev.example.test:8443
HTTPS_PORT: 8443

overrides:
  app1:
    ENVIRONMENT:
      app:
        Logging__LogLevel__Default: Debug
```

How overrides merge (`environment.merge`):

- Per component, container and variable. A variable with the same name
  replaces the common value; a new one is added; every other variable and
  container stays as declared. A container may get its first variables from
  an override; it must exist exactly once (regular or init container).
- There is no deletion. A variable only some environments need belongs in
  their files, not in the common declarations. An empty mapping (`{}`) has no
  effect, but the component and container it names must still exist.
- Values are text, as in `config.defaults.yaml`: `Enabled: true` and
  `MaxRows: 500` reach the container as `true` and `500`, `''` is an empty
  value and `'null'` is the text `null`. A missing value (`Name:`, `Name:
  null` or `Name: ~`) is refused.
- A name that differs from a common one only in case is refused, as within
  one file; there is no rule for which spelling wins.
- A component entry holds only `ENVIRONMENT`. Images, manifests, `MOUNTS`,
  settings, `SECRET_FILES` and `VOLUME_FILES` cannot be overridden. Every
  other rule above applies to the merged variables: declared secrets of the
  component, identity's API secret lines, settings placeholders, manifest
  `env` and `envFrom`, the database password check.
- Errors name the file, component, container and variable, never a value.

The precedence on the target, each layer for its own kind of value:

| Value | Source, in order |
| --- | --- |
| Settings, `SECRET_FILES`, `VOLUME_FILES` | the operator's `state/<id>/config.yaml`, then the release's `config.defaults.yaml` for what it lacks (`catalog.operator_config`); the gateway's public settings |
| `ENVIRONMENT` | the release's `config.defaults.yaml`, then the environment file's `overrides:` per variable |
| `MOUNTS`, manifests, images, roles | the release only |

The environment file never reaches `config.yaml`, and no deployment rewrites
`config.yaml`.

#### The components of a target environment

`components:` is required on the target: it lists the components this
installation runs (the target has no source catalog, and every release ever
delivered is no substitute for one). `<product> --environment prod1`:

- checks, before it changes anything, that every listed component and every
  dependency of one has an installed release package in a compatible version
  and that a dependency is listed too; otherwise it names what is missing and
  changes nothing (the administrator installs the packages, then the same
  command runs again). Nothing is added, fetched or left out silently;
- refuses a listed component the runtime user uninstalled on purpose
  (`state/uninstalled/<id>`), unless it is named (`<product> --environment
  prod1 <id>` installs it again, after Identity when Identity lacks the
  environment's settings);
- runs `deploy.sh check-environment prod1` in every listed release: the
  file's structure, an override of a component outside `components:`, and
  each release's merged `ENVIRONMENT` against its own manifests and
  declarations (containers, secrets, placeholders, Identity's API lines;
  containers are left to install when a container name comes from a setting),
  and the dependencies the environment gives a release: an API the
  installed Identity registers needs Identity listed too. Only Identity may
  name another component's secret, also in an override. These checks come
  before anything is written, the account's bootstrap file included;
- then installs the listed components in dependency order, Identity before
  every component it does not itself depend on, each with `deploy.sh
  init-config|install --environment prod1`. A component already installed in
  its release's version is installed again only when the environment's
  effect on it changed: its overrides, or its API role after Identity's
  install (`deploy.sh check-environment prod1 --json`, at its turn). A
  component not listed is left as it is: deploying a smaller environment
  never stops or uninstalls one.

The selection is not remembered: every run, and every `deploy.sh` it calls,
reads the file as it is now, so a retry after an interruption is the same
command, and an edited file takes effect with the next run. Each install
records only what it applied from the environment to its own component
(`state/environment/<id>.json`, removed by uninstall): its overrides and,
for an API, the secret line Identity names it with. It is the one way to
tell an unchanged component from one whose overrides, or whose secret in
Identity, changed in the same version. An unfinished install is finished
first; then every listed component is decided in order, that one too. `<product>` without `--environment` keeps its
behavior, every installed release with its release declarations, with one
stop (product owner, 2026-11-10): a component whose last install got
overrides or an API secret line from an environment is not installed
without it, because that would remove them silently (an API would lose its
registration with Identity). `<product>` stops before its first install and
`deploy.sh install` refuses, both naming `--environment <name>` from the
record, which holds the environment's name for this. After `deploy.sh
uninstall` the record is gone. An invalid record (not a regular file, not
exactly its three fields, or any other name than `<id>.json`), or a
records directory that is not a readable directory, stops both, before
any change. So does a missing record of an installed component: every
completed install has one, so its loss means a damaged or partly restored
state, not an install without an environment. The record is
written when an install completes, so a component's first install with an
environment, interrupted before that, is repeated with the same option.

The bundle's `bundle.yaml` is environment-neutral and names the catalog's
Identity (`identity`). Only the API roles depend on an environment, so they
are derived on the target (`catalog.environment_descriptor`): Identity
derives `api_secrets` from its merged `ENVIRONMENT`, with the environment's
`components:` as the listed components (an Identity line naming a component
not listed is refused, "no listed component owns ...", unless the release's own
lines register that API: such a line has no value while the API is
uninstalled, so a file without the API needs no other Identity release); any other component
is an API of Identity exactly when the installed Identity's `api_secrets`
names it, and then requires the installed Identity's series. The installed
descriptor in `metadata/` records the result, and install refuses an
Identity release without the line of an installed API (uninstall the API
first).

An optional API keeps Identity's `ApiResources__<n>__*` lines out of
Identity's `config.defaults.yaml`: each environment file that lists the API
adds them as an override of Identity. In the demo, app3 is that API: its
lines are in `config/whoami.yaml` (platform, identity and app3, the file the
`--whoami` lab scenario places on the target) and, for dev, in
`config/dev.yaml.example`'s overrides. Without them app3 runs unregistered
and Identity refuses its calls.

Removing a component is an explicit `<product> --uninstall <component>`
([manual](PRODUCTION-INSTALL.md#9-remove-a-component)). For an API this also
removes its secret from Identity. Then delete it from `components:`, with its
overrides and the lines an override of Identity has for it; the next run
installs Identity again without them. To bring it back, restore the file and
run `<product> --environment prod1 <id>`: an installed Identity that lacks the
file's settings is installed first, so that the API is registered. The uninstall
writes `state/uninstalled/<id>` (the removed version, kept by a retry),
which `status` shows and which the runtime command reads itself.

Troubleshooting: a misspelled name stops the deployment before anything
changes, naming the file and the place:

```text
ERROR: /var/lib/myproduct/state/prod1.yaml: overrides.app1.ENVIRONMENT.ap: the component must have exactly one container named ap; it has 0
ERROR: no release package of app9. Nothing was changed. The administrator installs the myproduct release packages (sudo myproduct-admin <delivery directory>); then run the same command again
```

Correct the container name (it is in the component's manifests) or the
component ID in the file, or have the missing package delivered, and run the
same command again.

#### Deliveries

`./build-bundle.sh` wraps each release it builds as a release RPM (or
reuses one that already wraps the same content) and writes `dist/delivery/`
with exactly that run's RPMs and the tools RPM: the directory the supplier
delivers as it is, with the tools as `<product>-tools.rpm`, with all components (`./build-bundle.sh`) or only those
a customer needs (`./build-bundle.sh platform help`). A delivery
that mixes builds of different runs is assembled from `dist/rpm/` by the
build system that delivers it (backlog 95 decision 8).
`dist/rpm/` keeps every RPM ever built, is the record of what each build
contains (product owner, 2026-12-10; a build job that starts from a clean
checkout keeps or restores it first) and is never delivered. One build
has one content: an existing RPM is reused only while it wraps the
component's current content, recorded beside it as `<rpm>.bundle.sha256`
(every file of the release, including its own `deploy.sh`, `deployment/`,
`scripts/` and `quadlet/`, with only the first line of
`<component>_version.txt`, so not the build time; its descriptor with the
dependency version ranges; and its images' names and IDs, which cover
their layers; for the tools RPM, its files). A change to the shared code, or
a dependency's new version that changes a range, therefore needs a new build
of every component delivered with it. Other content under the same build is
refused with "give ... a new build number" (a build without `--build` is
build 1; see the README's
[build numbers](../README.md#build-numbers) for builds in separate jobs and
mixed numbers); the tools RPM needs a new
`tools/VERSION`. A run interrupted after it claimed a build is completed by
running it again. A refused or failed run leaves no delivery directory.

### Files with secrets: `MOUNTS`

`MOUNTS` puts single files into a container without `volumes` or
`volumeMounts` in the manifest. Each line is a path in the container and one
of two kinds of source:

| Source | Example | What arrives in the container |
| --- | --- | --- |
| Component file | `sql/10-roles.sql` | The file under `components/<id>/files/`, **rendered**: `@@...@@` is filled in at install |
| Secret file | `'@@secret:orders-trust-chain/ca.crt@@'` | One key of the component's own `SECRET_FILES` Secret, **unchanged**: the same bytes as the delivered or generated file |

A complete example: the `migrate` init container gets SQL that creates a
role with a generated password (rendered) and the CA certificate it uses to
reach the database (unchanged), and the `web` container gets the same CA
certificate:

```yaml
# components/orders/config.defaults.yaml
SECRET_FILES:
  orders-database-password:
  - path: credentials/database
    generate:
    - password
  orders-trust-chain:
  - path: credentials/trust-chain   # ca.crt, delivered
# Files mounted into each container. They come with the release; a component
# file's @@...@@ is filled in at install. Never copied to config.yaml.
MOUNTS:
  migrate:
    /sql/10-roles.sql: sql/10-roles.sql                       # component file
    /run/secrets/ca.crt: '@@secret:orders-trust-chain/ca.crt@@'  # secret file
  web:
    /etc/ssl/certs/orders-ca.pem: '@@secret:orders-trust-chain/ca.crt@@'
```

```sql
-- components/orders/files/sql/10-roles.sql
ALTER ROLE @@DB_USER@@ PASSWORD '@@secret:orders-database-password/password@@';
```

Component files:

- The placeholders are those of `ENVIRONMENT`: a setting or this component's
  own declared secret, with the same text rules for the substituted value.
  The rest of the file is copied as written; it must be UTF-8 text.
- A container's component files go into the Secret
  `<component>-<container>-files`, mounted from the Pod volume
  `<container>-files`.

Secret files:

- The source is exactly one whole reference `@@secret:<secret-id>/<key>@@` to
  the component's own `SECRET_FILES`; nothing else may be around it. The
  existing Secret is mounted itself (no copy): no substitution, decoding or
  trimming, so a binary file such as a PFX or a final newline arrives as
  delivered. The key is a file name of the source (or a `generate` name).
  `validate`, `prepare` and `install` check it before anything is written;
  `init-config` does not, because credentials may be delivered after it.
- Each Secret gets one Pod volume `<secret-id>-mount`, shared by the
  containers of that Pod; the same key may be mounted at several paths and in
  several containers. The mount counts as a use of the Secret.

For both, the platform adds the volumes and mounts each file read-only
(`subPath`) at its path, in regular and init containers alike; nobody writes
the volume names. `validate` reads no secret content and shows:

```text
[OK] orders/migrate: MOUNTS -> /sql/10-roles.sql, /run/secrets/ca.crt (Secret orders-migrate-files: orders-database-password; unchanged from Secret orders-trust-chain)
[OK] orders/web: MOUNTS -> /etc/ssl/certs/orders-ca.pem (unchanged from Secret orders-trust-chain)
```

- Refused before anything is written, naming the `MOUNTS` line: a container
  that is not exactly one container of the component, a path that is not
  absolute, a path the manifest already mounts, a Pod volume already named
  `<container>-files` or `<secret-id>-mount`; for a component file, a file
  outside `files/` or missing, two files with the same file name in one
  container, unknown settings, undeclared or another component's secrets;
  for a secret file, text around the reference, a Secret not in
  `SECRET_FILES`, another component's Secret, and (from `validate`,
  `prepare` and `install`) a key its sources do not provide:

  ```text
  components/orders/config.defaults.yaml: MOUNTS.web./etc/ssl/certs/orders-ca.pem: orders-trust-chain has no key ca.pem; it provides ca.crt. Fix the key, or deliver a file named ca.pem in orders-trust-chain's source
  ```
- The demo: app1's `seed-database` init container gets
  `/seed-secret/020-report-role.sql`, which creates the login `todo_report`
  with the generated `app1-report-password`; the acceptance run logs in with it.
- `init-config` does not copy `MOUNTS`, and the operator's `config.yaml` may
  not contain it. A file the operator owns, or a directory tree, is a
  `VOLUME_FILES` or `SECRET_FILES` source instead.

### API secrets

An API backend and Identity must hold the same secret. The API declares it
like any other secret, and both sides name it:

```yaml
# components/orders/config.defaults.yaml
SECRET_FILES:
  orders-api-secret:                 # shared with identity
  - path: credentials/api-secret
    generate: [value]
ENVIRONMENT:
  backend:
    Authentication__ApiSecret: '@@secret:orders-api-secret/value@@'

# components/identity/config.defaults.yaml
ENVIRONMENT:
  app:
    ApiResources__0__Name: orders-api
    ApiResources__0__Scopes__0: orders
    ApiResources__0__ApiSecrets__0__Value: '@@secret:orders-api-secret/value@@'
```

- The identity line is the declaration: a component is an API when identity's
  `ApiResources__<n>__ApiSecrets__0__Value` line names one of its secrets
  (Identity is Duende). The secret ID starts with the API's ID, so the owner
  is visible in the name. The reference is the whole value, each API has one
  line and its own `<n>`, all in one container.
- The API's config must declare that secret and key; install refuses it before
  any write otherwise. It is generated like any other `generate` source and
  kept byte for byte; both sides receive it unchanged.
- The platform delivers identity's lines in the Secret `<identity>-apis`,
  which it injects into that container. It holds only the lines of installed
  APIs; until the API is installed, identity's resource has no secret and
  stays inactive. No component declares that name.
- When identity is built, the mapping `{API: {index, secret}}` is compiled into
  its `bundle.yaml` (`api_secrets`). The installed, rendered identity's mapping
  is the only one: an API it does not list is refused ("install the identity
  release that lists it first") and an identity release that drops an
  installed API is refused. A newer identity may move an API to another `<n>`;
  the values follow by API.
- `validate` shows each link without values:

  ```text
  [OK] API secret app3-api-secret/value: declared by app3, delivered to identity ApiResources__0__ApiSecrets__0__Value while app3 is installed
  ```

Requirements on the application code, shown in the demo:

- Identity hashes each API secret exactly once while loading it,
  Base64(SHA-256(UTF-8(value))), which Duende compares. It leaves an API
  resource without a secret inactive (that API is not installed yet) and stops
  on an empty secret without printing it.
- The API's health check must not need a successful introspection: the API
  restarts before Identity when the secret changes.

The registration is a private (0700) directory `apis/<id>/` in state holding
`value` (0600). An Identity that is installed separately has only
`<identity>-apis` replaced in its installed YAML (published atomically; added
if missing), then restarts. If that YAML cannot be read, install stops with the
pending record intact: restore the file from backup and run
`./deploy.sh install` from the same bundle again.

To reuse an existing value, write it to the declared path (the demo's
`credentials/api-secret/value`) as the runtime account before the first
install: mode 0600, one line, no trailing newline, not through shell history.
Rotating means replacing that file and installing the API again: the API
restarts first, then Identity; the same bundle version is enough, because
every install renders again. Uninstalling the API, or
installing an API release built while identity had no line for it, removes
its value from `<identity>-apis`; identity's name and scopes for it stay and
the resource is inactive.

### SHA-256 of an Identity secret

A component that must recognise a key of Identity's without holding it gets the
key's SHA-256:

```yaml
# components/identity/config.defaults.yaml: the owner
SECRET_FILES:
  identity-audit-key:
  - path: credentials/audit
    generate: [key]
ENVIRONMENT:
  app:
    Audit__Key: '@@secret:identity-audit-key/key@@'

# components/app1/config.defaults.yaml: gets only the digest
ENVIRONMENT:
  backend:
    AUDIT_KEY_SHA256: '@@sha256:identity-audit-key/key@@'
```

- The value is 64 lowercase hexadecimal characters: the SHA-256 of exactly the
  text `@@secret:...@@` gives Identity, so without final newlines. It is a whole
  `ENVIRONMENT` value and may name only a secret of `identity:` in
  `bundles.yaml`.
- The component requires Identity because of the line, so Identity is installed
  first. Install reads the key the installed Identity runs with, delivers the
  digest in the generated Secret and stores no other copy. An Identity release
  without the key stops the install before any change.
- Identity must receive the key unchanged: as a whole `ENVIRONMENT` value, as
  above, or as a mounted Secret file. Otherwise the consumer's install stops,
  because the digest would not match.
- The line belongs to the release: an environment file can neither add nor
  change one.
- If the key, or how Identity receives it, changes, install Identity, then every
  component with the line: until then they hold the old digest.

## Converting a service

1. Add the component's ID to the list in `bundles.yaml` and create
   `manifests/`, and `components/<id>/component.yaml` with its `version`
   unless every build gives `--version` and no image uses
   `@@COMPONENT_VERSION@@`.
2. Write `components/<id>/config.defaults.yaml`: settings and `SECRET_FILES`
   at the top, each container's variables under `ENVIRONMENT` (with
   `@@CLIENT_ID@@`/`@@CLIENT_BASE_PATH@@` for an app with `client.yaml`), and
   files with passwords under `MOUNTS`. A PostgreSQL database reads its
   password from the file `POSTGRES_PASSWORD_FILE` names: the variable holds a
   public path, never the password, which stays in a `SECRET_FILES` file. Both
   the variable and the file can be declared in `config.defaults.yaml`
   (backlogs 82 and 83; demo app2):

   ```yaml
   # config.defaults.yaml
   SECRET_FILES:
     orders-database-password:
     - path: credentials/database
       generate:
       - password
   ENVIRONMENT:
     db:
       POSTGRES_PASSWORD_FILE: /run/secrets/database/password
   MOUNTS:
     db:
       /run/secrets/database/password: '@@secret:orders-database-password/password@@'
   ```

   ```yaml
   # manifests/40-postgres.yaml, container db (no password variable or volume)
   volumeMounts:
   - name: data
     mountPath: /var/lib/postgresql/data      # a PersistentVolumeClaim
   ```

   Declare `POSTGRES_PASSWORD_FILE` either in `ENVIRONMENT` or in the
   container's manifest `env`, never both. The same database password
   protection applies in both cases. The database checks follow either mount to the same claim, Secret and key
   (`deploy.postgres_binding`): an existing database volume without the
   password file still stops before a new password is generated. Mounting the
   Secret as the directory `/run/secrets/database` in the manifest (demo app1)
   works as before.
3. Declare each secret in `SECRET_FILES` with its path (and `generate:` for a
   generated one) and use `@@secret:<id>/<key>@@`.
4. Add `route.conf` for a path behind the gateway, `client.yaml` for OIDC
   sign-in, and for an API Identity must authenticate a declared secret named
   on identity's `ApiResources__<n>__ApiSecrets__0__Value` line (and the two
   code requirements above).
5. An init container that needs the database waits for it first, then runs
   idempotent steps. The database manifest has a lower number, but that only
   orders submission, not readiness, and `pg_isready` does not prove that
   credentials or migrations work:

   ```yaml
   metadata:
     name: orders-web
     annotations:
       io.podman.annotations.init.container.type: always
   spec:
     initContainers:
     - name: wait-for-database
       image: localhost/demo-postgres:17.11       # the database image has pg_isready
       imagePullPolicy: Never
       command: ["sh", "-c", "for i in $(seq 1 60); do pg_isready -h orders-postgres -p 5432 -t 2 && exit 0; sleep 2; done; echo 'database did not answer' >&2; exit 1"]
     - name: migrate
       ...
   ```

6. Run `./deploy.sh validate` and read the derived lines, then
   `dev/dev.sh up`. app3 is the converted example to copy.

## Secret values in ENVIRONMENT and MOUNTS

A secret reaches a container in one of three ways. `@@secret:<id>/<key>@@` in
an `ENVIRONMENT` line or a `MOUNTS` component file is substituted into text
that the platform renders into the generated Secrets
(`<component>-<container>-env-secret`, `<component>-<container>-files`); the
rules below apply to that value. A `MOUNTS` line whose whole source is
`@@secret:<id>/<key>@@` mounts the `SECRET_FILES` Secret's file itself,
unchanged; nothing below applies to it. A manifest may also mount or
reference a `SECRET_FILES` Secret directly (`secretName`, `secretKeyRef`). No config file can define other composed
Secrets: `SECRET_TEMPLATES` in a config file is refused.

`@@NAME@@` reads this component's effective text or integer setting (including
`PUBLIC_ORIGIN`/`HTTPS_PORT` from the gateway); `@@secret:<id>/<key>@@` reads a
file key of this component's `SECRET_FILES`, including a generated one. A
declared source without `generate` may be supplied by the operator after
`init-config`; it must exist before install. `validate` and `install` report a
missing source file without reading or printing its contents. Substitution is
one pass: no references to other values, recursive expansion, expressions or
commands.

The renderer removes trailing LF bytes from a secret input, matching PostgreSQL's
`file_env`; it never rewrites the source file. Substituted values containing
semicolons, single or double quotes, control characters, leading/trailing
whitespace, or placeholder markers (`@@`) are refused without including their
values in diagnostics; the text around them (a connection string, SQL in a
`MOUNTS` file) may contain anything. Generated alphanumeric passwords satisfy
this rule. The renderer does not escape for connection strings, URLs or other
target formats. An existing database password failing the rule must be changed
through a coordinated database-role/password-file/client rotation or recovery
procedure (backlog 2/3), never by deleting the file and letting install
regenerate it.

`validate` checks the placeholders and file-key declarations without reading
credentials. Secret bytes are checked only during materialization after
database preflight and permitted generation. Derived values have no separate
persistent source: config plus the original password file are authoritative.
Every install recomputes values; a systemd restart uses the last installed YAML.
A new release can add a setting or a `SECRET_FILES` ID in its
`config.defaults.yaml`: an existing installation whose `config.yaml` lacks it
uses the release's value, without writing the file; the operator's values win.

The output is an Opaque Secret in the existing 0600 install YAML. Base64 is not
encryption; protect YAML, source files, Podman storage and backups. Environment
values are visible to the service user/root through `podman inspect`, process
environments and child processes. `MOUNTS` files avoid the extra environment
copy but still require suitable container ownership/modes. No new credential
files, network services, SELinux exceptions or fapolicyd trust rules are needed.

## Reaching the public origin from a container

A backend calls Duende (or any routed service) through the public origin, as in
Kubernetes. Inside the product network the public host name resolves to the
proxy:

1. `PUBLIC_ORIGIN` gives the derived `PUBLIC_HOSTNAME`.
2. The platform proxy Pod sets `hostname: '@@PUBLIC_HOSTNAME@@'`
   (`components/platform/manifests/80-proxy.yaml`).
3. Podman registers that host name with the proxy's internal address in the
   network's DNS (aardvark-dns; rootless:
   `$XDG_RUNTIME_DIR/containers/networks/aardvark-dns/<network>`).
4. Other containers resolve the name there and connect to nginx on
   `HTTPS_PORT` inside the network. `IP_ADDRESS` (the Pod's `hostIP`) only
   publishes the port on the host for browsers; containers never use it.

By default Podman copies the host's `/etc/hosts` into every container, and
`/etc/hosts` is read before DNS. A host line such as
`127.0.0.1 <public host name>` (common on developer VDIs, or added for a local
browser) would then send each container to its own loopback. Pods therefore
use `quadlet/containers-hosts.conf`, passed through the process environment
variable `CONTAINERS_CONF_OVERRIDE`. It sets `[containers] base_hosts_file =
"none"` and `no_hosts = false`: Podman generates localhost and container entries
without copying the host's lines. This replaces `--no-hosts`, which left some
images without `/etc/hosts` and made localhost depend on external DNS in the
lab. Public host names still resolve through the product network's DNS.

Podman rewrites `/etc/hosts` each time a container starts, so every starting
command must select the override. Dev selects the absolute source-tree path
only for its own commands, never in the calling shell:

- `dev/dev.sh up` (`kube play`);
- `dev/dev.sh restart <pod>...` (`podman pod restart`). A plain
  `podman pod restart` or `podman pod start` would copy the host's lines in again.

Installed components restart through `systemctl --user restart <unit>`, which
inherits the override from the unit.

An installed unit's `[Service] Environment=` selects the immutable copy in
that component's own release. The internal Quadlet token
`@@PODMAN_HOSTS_CONFIG@@` resolves to that file, with systemd path escaping;
it cannot come from component config. Bundles include the file in their
checksums. Relocating a bundle before install resolves its new path; retain
the installed release while its unit uses it, as required for release code.
The normal system/user configuration is still loaded first. No user's
`containers.conf` or config directory is edited. The project's invocation
selects its own `CONTAINERS_CONF_OVERRIDE`; it does not merge an inherited
extra-override file. Pod `spec.hostAliases` remains refused by the shared
validation/bundle guard so aliases cannot override public-origin network DNS.

Install new bundles for all affected components when updating an existing
installation; upgrading only an app does not rewrite its owners' units. No installed
release is modified in place.

The `--no-hosts` version passed the six-scenario matrix, but three PROD
containers could not resolve localhost. The replacement passed focused whoami
46/46 and normal 125/125 at `e99c6be`, with operator-reported manual DEV/PROD
localhost and loopback checks. DEV restart requires the explicit policy above;
`dev/dev.sh restart` supplies it.
The failed first attempt and the successful scope are recorded in
[latest results](../acceptance/RESULTS.md).

Symptom of a container that cannot reach the public origin: the backend
rejects every token with `IDX10204` (no expected issuer, because the discovery
document could not be fetched) and `WWW-Authenticate: ... The issuer '...' is
invalid`, often without `IDX20803`. Check from the backend Pod:

```sh
podman exec <backend-container> getent hosts <public host name>   # proxy's internal address
podman inspect <proxy-container> --format '{{range .NetworkSettings.Networks}}{{.IPAddress}}{{end}}'
```

## Trusting the environment's CA in a backend

A backend that signs in through Duende is an OIDC client: it calls Duende
server to server (discovery, keys, token exchange) through the public HTTPS
origin and must trust the CA that issued the proxy certificate. As in the
original Kubernetes installation, mount the public chain from one Secret as two
single files in the system certificate directory; .NET on Linux reads every
file there, and `subPath` adds the files without hiding the image's own CAs.
The chain holds public certificates only and signs nothing. Demo `app3`
(backlog 71) uses this pattern; its
[verification](../acceptance/RESULTS.md)
also records the internal alternative and what it needs.

Component config (the Secret name must start with the component ID; the
original `<product>-ingress-trust-chain` is refused). The two files are
`MOUNTS` secret files of the `backend` container, so the manifest has no
volume for them:

```yaml
SECRET_FILES:
  billing-ingress-trust-chain:
  - path: credentials/trust-chain   # root.crt and ca.crt
MOUNTS:
  backend:
    /etc/ssl/certs/myproduct-root.pem: '@@secret:billing-ingress-trust-chain/root.crt@@'
    /etc/ssl/certs/myproduct-ca.pem: '@@secret:billing-ingress-trust-chain/ca.crt@@'
```

The mount file names are free text; only the Secret name has a prefix rule. Keep
the files below `credentials/`, although they are public: a delivery holds only
`<component>/credentials/...`, so production cannot receive a file elsewhere.

Provide the files from the **environment's own CA**, never from the source
checkout. `dev/generate-certificates.sh` creates one CA per root, and the demo
PKI has one level, so its CA is both the root and the only issuing CA. In dev,
after `dev/demo-credentials.sh` (or your own dev provisioning, outside generic
`dev/dev.sh`):

```sh
install -d -m 0700 build/dev/billing/credentials/trust-chain
install -m 0600 build/dev/PKI/private/ca.crt build/dev/billing/credentials/trust-chain/root.crt
install -m 0600 build/dev/PKI/private/ca.crt build/dev/billing/credentials/trust-chain/ca.crt
```

In production the two files come with the delivery, in
`billing/credentials/trust-chain/`. In a lab without one, as the runtime user
after `init-config billing`:

```sh
install -d -m 0700 /var/lib/myproduct/state/billing/credentials/trust-chain
install -m 0600 /var/lib/myproduct/state/PKI/private/ca.crt /var/lib/myproduct/state/billing/credentials/trust-chain/root.crt
install -m 0600 /var/lib/myproduct/state/PKI/private/ca.crt /var/lib/myproduct/state/billing/credentials/trust-chain/ca.crt
```

`validate` and `install` name a missing file before anything is written. The
backend must call Duende with the host name in `web.crt` (the one in
`PUBLIC_ORIGIN`). `subPath` with a Secret volume under `podman kube play` is
verified separately on the lab host; see
[trust chain verification](../acceptance/RESULTS.md).

Checking the chain from inside the backend container: `openssl s_client` does
not find a CA mounted under `/etc/ssl/certs` by an ordinary file name (it uses
the bundle and hashed names), so it reports `num=20`/`21` even when .NET trusts
the chain. Name the file explicitly:

```sh
h=<public host name>
openssl s_client -connect "$h:<HTTPS_PORT>" -servername "$h" -verify_hostname "$h" \
  -CAfile /etc/ssl/certs/myproduct-root.pem </dev/null 2>&1 | grep 'Verify return code'
```

`0 (ok)` is expected. `62` (hostname mismatch) means the web certificate was
issued for an earlier `PUBLIC_ORIGIN`: in dev, `dev/demo-credentials.sh` and
`dev/generate-certificates.sh platform <host>` refuse such a retained
certificate and say to remove `web.crt` and `web.key` so a new one is issued
from the same CA. In production the operator replaces the provided web
certificate.

## ConfigMap inline values

A ConfigMap's `data` values can combine ordinary configuration values, including
in multi-line file content:

```yaml
apiVersion: v1
kind: ConfigMap
metadata:
  name: orders-settings
data:
  DB_HOST: '@@DB_HOST@@'
  API_URL: 'http://@@API_HOST@@:@@API_PORT@@/v1'
  client.conf: |
    server=@@API_HOST@@
    port=@@API_PORT@@
```

Inline inputs must be strings or integers and the result is always text.
Whole-value replacement retains its existing type behavior before ConfigMap data
is converted with `str()`. The same single-pass substitution function serves
Secret recipes and ConfigMaps, but ConfigMaps have no access to Secret contents:
`@@secret:<id>/<file>@@` is refused with a pointer to `ENVIRONMENT`.
Keep private input in `SECRET_FILES`, not ordinary public config.

ConfigMap public text does not use the Secret recipe's character restrictions:
quotes, semicolons and multi-line text remain valid. There is no recursive
expansion or escape syntax for `@@`; malformed markers or markers remaining in
a substituted value are refused. Dollar syntax such as `${HTTPS_PORT}`, `$host`
and shell/nginx templates is preserved verbatim.

Outside ConfigMap `data`, `ENVIRONMENT` and `MOUNTS` files, fields such as container
`env.value`, images, names, volume bindings and ConfigMap metadata still require
whole-value placeholders. Validation is shared by initialization, validate and
rendering before generation or host commands. Config changes take effect at
the component's next install; a plain restart uses the installed YAML.

The demo's platform ConfigMap supplies `PUBLIC_ENDPOINT` from
`PUBLIC_HOSTNAME` and `HTTPS_PORT`. The acceptance health check verifies both the
rendered value and `printenv PUBLIC_ENDPOINT` inside the consuming proxy. It
follows the ConfigMap reference, so the same check covers the renamed `shop`
gateway and all six scenarios without generic deploy-code changes.

## Environment variables: `@@$NAME@@`

`@@$NAME@@` is the variable `NAME` of the environment of the process that
runs the command (backlog 86). It works wherever text is filled in, and only
there:

| Place | Resolved | From |
| --- | --- | --- |
| A setting (top-level text) in `config.defaults.yaml`, `config/dev.yaml` or the operator's `config.yaml` | after the layers are merged, before anything is validated or derived | the developer's shell in dev; the runtime user's shell on the target |
| `ENVIRONMENT` lines and their overrides | when the line is rendered; `check-environment` checks that each variable is set | as above |
| `ConfigMap` data text, and a whole manifest value `"@@$NAME@@"` | when the manifests are rendered | as above |
| A file rendered through `MOUNTS` | when its Secret is composed | as above |
| An image field, a `config/images.yaml` value | when the manifests are read: build, pull, dev | the build or dev process; a bundle ships the literal image |
| A component's `version` in `component.yaml`, as its whole value ([versions](#versions-and-upgrades)) | where the version is used: a build without `--version`, dev's `@@COMPONENT_VERSION@@` | the build or dev process; a bundle ships the resolved version |

A bundle keeps every other reference as written, so the build machine's
values never reach a target, and the target's installed YAML holds the
resolved values, so a service started later by systemd does not depend on
anyone's shell. `SECRET_FILES` and `VOLUME_FILES` entries, Secret IDs,
component lists and other structure are never filled in.

```yaml
# config/dev.yaml
PUBLIC_ORIGIN: "https://@@$HOSTNAME@@:8443"
overrides:
  app1:
    ENVIRONMENT:
      backend:
        Logging__LogLevel__Default: "@@$APP_LOG_LEVEL@@"
```

```sh
export HOSTNAME="$(hostname -f)"   # a name clients reach and the certificate covers
export APP_LOG_LEVEL=Debug
./dev/demo-credentials.sh && ./dev/dev.sh up
```

- A shell variable reaches the command only when exported. Nothing runs
  `hostname` or picks another value: a variable that is not set stops the
  command, naming the variable and the place ("export it ..., then run the
  command again"). An exported empty variable is empty text, and the place's
  own checks decide whether that is valid.
- Names are `[A-Za-z_][A-Za-z0-9_]*` and case-sensitive. Only the
  variables a value names are read.
- A value is plain text: no number, boolean or YAML is read from it (so
  `HTTPS_PORT`, an integer, cannot come from one), nothing in it runs, and it
  is never read as a placeholder; a value containing `@@` is refused. The
  container's own `$NAME` and `${NAME}` stay as written.
- The layers are merged first: a default that `config/dev.yaml` or
  `config.yaml` replaces needs no variable.
- An inserted value follows the place's rules, as a setting's would (an
  `ENVIRONMENT` value without surrounding spaces or quotes, for example).
  The messages about a variable itself (not set, invalid name, `@@` in it,
  an unsafe or refused value) never show its value. A value that becomes a
  name (an image reference, a container or resource name) is no secret:
  later messages, Podman, systemd and the installed YAML show it like any
  name. A variable does not make a value secret:
  credentials belong in `SECRET_FILES` with `@@secret:<id>/<key>@@`.
- `init-config` checks the resolved values but writes the references into
  `config.yaml`, so the next command uses the value exported then.
- `dev/demo-credentials.sh` takes the certificate's host name from the same
  resolved `PUBLIC_ORIGIN` the deployment uses.

On the target, export the variables in the runtime user's shell before
`<product>`. An unchanged reference with a new value: the environment
record holds the resolved overrides, so `<product> --environment <name>`
installs a component again when a variable its overrides use has a new
value, and not otherwise. A reference in `config.yaml` or in the release's
own `ENVIRONMENT` follows the rule for any config change: run
`<product> --environment <name> <component>` (or `<product> <component>`).

## A literal `@@` in templates

In template text `@@@@` is a literal `@@`; that is the only escape:

```sql
-- components/orders/files/init.sql, rendered through MOUNTS
SELECT @@@@VERSION;
-- Literal @@@@DB_USER@@@@; configured value @@DB_USER@@
```

becomes, with `DB_USER: orders`:

```sql
SELECT @@VERSION;
-- Literal @@DB_USER@@; configured value orders
```

- Each template is read once, left to right, and at every `@@` the escape
  is tried first. The result is output and is never read as a template
  again, so `@@@@NAME@@@@`, `@@@@$HOSTNAME@@@@` and
  `@@@@secret:db/password@@@@` give the text `@@NAME@@`, `@@$HOSTNAME@@`
  and `@@secret:db/password@@`: nothing is looked up, no secret is read.
- Runs of `@`: four are `@@`, eight are `@@@@`; six are `@@` and a stray
  `@@`, a malformed placeholder. A `@@` that is neither an escape nor part
  of a placeholder is still refused.
- Templates: settings (top-level text), `ENVIRONMENT` lines and overrides,
  `ConfigMap` data, other manifest text (escapes only; a placeholder there
  is still a whole value), image fields and `config/images.yaml` values,
  files rendered through `MOUNTS`, and the Quadlet templates.
- Not templates, never changed: a `SECRET_FILES` file mounted with
  `@@secret:<id>/<key>@@` as a `MOUNTS` source, every credential file,
  `VOLUME_FILES` archives and any other file.
- A value put into a template (a setting, an exported variable, a secret,
  an image variable) is never template text, so a value holding `@@` is
  still refused where it is put. Escaping makes the characters literal; the
  place's own rules still apply: an image reference may not contain `@@`.
- Bundles ship the template text as written; the target applies the escape
  once.

## Image versions: `config/images.yaml`

Shared registry addresses and image versions are set in one file at the root
of the source checkout, and each manifest says where it uses them:

```yaml
# config/images.yaml
ARTIFACTORY_1: artifactory1.example.test/docker
ARTIFACTORY_2: artifactory2.example.test:8443/docker-remote
POSTGRES_VER: '17.11'
```

```yaml
# components/orders/manifests/40-postgres.yaml
    image: '@@ARTIFACTORY_1@@/postgres:@@POSTGRES_VER@@'
# components/orders/manifests/60-web.yaml
    image: '@@ARTIFACTORY_2@@/team/orders:@@COMPONENT_VERSION@@'
```

- Names use `A-Z`, `0-9` and `_` and start with a letter; the
  [reserved configuration names](#reserved-configuration-names) are refused.
  Values are
  nonempty text: quote a value YAML would read as a number (`'17.11'`). A
  value may hold a registry host with port and path, not only a tag.
- `@@COMPONENT_VERSION@@` is built in: the component's version for this build
  (`--version`, else the `version` in its `component.yaml`), for an image
  released together with its component. In dev it is that `version` (or the
  variable it names), which it then requires.
- `@@$NAME@@` (an image field, or inside a `config/images.yaml` value) is the
  variable of the building process ([environment variables](#environment-variables-name)):
  the bundle ships the literal result. A `config/images.yaml` value is
  resolved only when an image of a component being built, pulled or run in
  dev uses it, so building one component needs only its own exported
  variables (backlog 95.2).
- Several registries are ordinary variables. Changing one changes only the
  images that use it; literal images are never changed.
- Placeholders work only in the `image` of `containers` and
  `initContainers`. An image variable anywhere else in a manifest is refused,
  and so is an image name that is neither in `config/images.yaml` nor
  [declared by the component](#a-components-version-and-own-images-componentyaml): settings,
  `config/dev.yaml` and the operator's `config.yaml` never fill an image.
  Plain literal images need no variables and no file.
- The resolved image must not contain `@@`, whitespace or a URL scheme
  (`https://`); give only the registry host and path. The same holds for a
  literal image.
- Every reader of source manifests resolves the same way: `./deploy.sh
  validate`, `prepare`, `dev/dev.sh up`, `dev/pull-images.sh`,
  `dev/build-images.sh` and `./build-bundle.sh`. A bundle's manifests are
  written from the resolved documents (YAML comments are not kept) and its
  `images.txt` lists the same images. `config/images.yaml` is not shipped;
  production config never holds image values.

To change an image, edit `config/images.yaml` or the component's
`component.yaml` (its `version` for a `@@COMPONENT_VERSION@@` image), then run `dev/pull-images.sh` and
`dev/dev.sh up`. A release whose images changed is delivered as a new build:
the build refuses changed image content for a build that already exists, so
a published image tag must stay immutable.

### A component's version and own images: `component.yaml`

A component declares its version and may name its own images in an optional
`components/<id>/component.yaml` (backlogs 97.2 and 99). Both top-level keys
are optional: a component has only `version`, only `images`, both, or no
file. `version` is described under [versions](#versions-and-upgrades). Name
an image under `images` when it must be replaceable on its own, for example
by a developer's local build. A component with one own image can keep
`@@COMPONENT_VERSION@@` directly in its manifest instead.

```yaml
# components/orders/component.yaml
version: '1.3.0'

images:
  ORDERS_WEB_IMAGE: team/orders-web:@@COMPONENT_VERSION@@
  ORDERS_REPORTS_IMAGE: team/orders-reports:2.3.0
```

A version that an external tool exports, such as MinVer in an offline copy,
is named instead: `version: '@@$ORDERS_VERSION@@'`. A component with only
third-party images needs only `version: '1.2.3'`.

```yaml
# components/orders/manifests/60-web.yaml
    image: '@@ARTIFACTORY_2@@/@@ORDERS_WEB_IMAGE@@'
```

```sh
ORDERS_WEB_IMAGE_OVERRIDE=team/orders-web:local ./dev/dev.sh up
```

- The file holds only `version` and `images`. `images` is a map of name to a relative image
  `<path>:<tag>`: no registry (the manifest gives it, from
  `config/images.yaml`), a tag, no digest. A value may use only
  `@@COMPONENT_VERSION@@`. Names follow the rules of `config/images.yaml`;
  a name may not also be a `config/images.yaml` variable, a setting of the
  component, or a name another component declares.
- A declaration is visible only to its own component's manifests, only in
  an `image` field, and is resolved only when an image uses it, so an
  unused one needs no version.
- `<NAME>_OVERRIDE`, when exported, replaces that one declaration in dev and
  in builds alike; the manifest's registry stays. It must be a relative
  `<path>:<tag>` as well, and is refused, naming the variable but not its
  value, otherwise. Only declared names have an override, and nothing scans
  the environment, so a misspelt override is not detected.
- `./build-bundle.sh` names each override it used
  (`orders: image override ORDERS_WEB_IMAGE_OVERRIDE used`), because a
  leftover export changes the release. Releases do not contain
  `component.yaml`: their manifests and `images.txt` hold the resolved images.
- Every command that loads the catalog refuses, for every component, a link
  or other non-regular file, invalid YAML, duplicate keys, an empty file or
  `{}`, another top-level key, an invalid name, and an image value that is
  not text or uses another placeholder; delete the file to declare nothing.
  These checks apply even to a component that is not built and with
  `--version`, because the file also declares images. `version` itself is
  checked only where it is used, and a declaration's resolved
  `<path>:<tag>` and an override only where an image uses them.
- In the manifest the name is the whole rest of the image after the
  registry and `/` (`'@@ARTIFACTORY_2@@/@@ORDERS_WEB_IMAGE@@'`): a tag,
  digest or other text after it is refused.

## Manifest resource kinds

A component's `manifests/*.yaml` may contain only `Pod`, `ConfigMap`,
`PersistentVolumeClaim` and `Secret` documents (empty documents are ignored).
Every other kind, such as `Deployment` or `List`, and a document without a
`kind` is refused by `./build-bundle.sh`, `prepare` and `install` before any
Podman call or write. The lifecycle checks (resource names, pull policy, mounts,
images, database preflight, uninstall cleanup) read Pods only, so another kind
would pass some checks and skip others.

## Installed state

```text
/var/lib/<product>/state/
├── <id>/config.yaml        authoritative config (init-config, then you)
├── metadata/<id>.json      compiled descriptor, written before registrations
├── installed/<id>          last completed version; retained during retries
├── routes/<id>.conf        registered routes
├── clients/<id>/           registered public client files
├── apis/<id>/              registered API: index, and value for the owner (private)
└── pending-operation.json  install attempt/owners or scoped uninstall work
```

Quadlets live in `/var/lib/<product>/config/containers/systemd/` and Podman
storage in `/var/lib/<product>/storage/`; see
[the production layout](../README.md#config-secrets-and-persistence).

`installed/<id>` without `metadata/<id>.json` is an error. Metadata without the
marker is an unfinished install that a retry completes, or an uninstall gives up. Removing a component
from a new source catalog never changes installed state; only an explicit
uninstall from that component's bundle does.

Run `./deploy.sh status` (or `status --json`) from any same-product component
bundle as the runtime account to inspect this state without reading config or
credentials. Rows follow installed descriptor dependencies and show the completion
marker's version, the product-prefixed unit and its systemd state. Missing markers
and a marker older than its metadata are shown as incomplete; JSON keeps both
`version` and `recorded_version`. A component with a pending attempt is incomplete
even when the versions match and its old service is active. The install record is
saved after image verification, before installed metadata or service files change,
and cleared only after the completion marker is durably written, including
installs with no registration owners. Pending install/uninstall work remains visible
even after the selected component's metadata has been removed, and is never
acknowledged by status. The installation root and bootstrap file must already be
prepared; status runs no init-config, Podman or lifecycle operation.

Exit 0 means all listed components are complete and active, the set is nonempty,
and no operation is pending. Other status findings return 1; invalid CLI arguments
return 2. See [command/output details](../README.md#installed-component-status).

## Demo provisioning

Generic tools never create certificates or demo users. For the shipped demo:

```sh
./dev/build-images.sh && ./dev/pull-images.sh
dev/demo-credentials.sh && ./deploy.sh validate && dev/dev.sh up
```

After adding or changing a component, run `./deploy.sh validate` first: it
reports the first finding of every component (file, document or container and
the declaration it expected) without writing anything or calling Podman.

`dev/demo-credentials.sh` runs `dev/generate-certificates.sh` for the six
demo components. Another product prepares its own credentials in
`build/dev/<id>/` (dev) or `/var/lib/<product>/state/<id>/` (production) before
prepare or install.

## Example: add a service with an external image

Add `components/reports/component.yaml` with its release version (dev does
not need it while the image has an explicit tag; a build without `--version`
does):

```yaml
version: '1.0.0'
```

Add `components/reports/manifests/10-reports.yaml`:

```yaml
apiVersion: v1
kind: Pod
metadata:
  name: reports-web
spec:
  containers:
  - name: web
    image: registry.example.com/team/reports:1.4.0
    imagePullPolicy: Never
```

The image may use [image variables](#image-versions-configimagesyaml)
instead, such as `'@@REGISTRY@@/team/reports:@@COMPONENT_VERSION@@'`.

Add `components/reports/route.conf`:

```nginx
location /reports/ {
    set $reports_upstream reports-web:8080;
    proxy_pass http://$reports_upstream;
}
```

Add its ID to the list in `bundles.yaml` (the gateway, `route.conf` and its
dependency are derived):

```yaml
components: [platform, identity, app1, app2, app3, help, reports]
```

No Python or shell file changes. `./deploy.sh prepare` and `dev/dev.sh up` start
it; `./build-bundle.sh` pulls the image, saves it in the release
`<product>-reports-<version>-<build>` and delivers its RPM in
`dist/delivery/` with the others; `./build-bundle.sh reports` builds
only that release. On the target: `./deploy.sh init-config reports`,
prepare any credentials, then `./deploy.sh install` from that release. Installing
it restarts `reports` and `platform`.

A worker without a gateway needs only the manifest and its ID in the list.

## Example: remove a service

1. Stop the dev product while the service is still rendered: `dev/dev.sh down`.
   This stops only what the last prepare rendered and keeps volumes.
2. Remove its ID from the catalog list and `components/<id>/` (and identity's
   `ApiResources__<n>__ApiSecrets__0__Value` line if it was an API). A remaining reference fails before any write and names the declaration.
3. `./deploy.sh validate`, `dev/dev.sh up` and `./build-bundle.sh`. The service is gone from
   `build/install.yaml`, the dev route/client imports and
   `dist/delivery/`. Its earlier RPMs stay in `dist/rpm/` for hosts that
   still run the service.
4. On a target, run `<product> --uninstall <id>`; its installed release does the
   work (`--delete-data` also deletes its volumes and private state). Other
   components and their registrations stay.

Dev data volumes of a removed service are not deleted; remove them with
`podman volume rm <id>-...` when they are no longer needed.
