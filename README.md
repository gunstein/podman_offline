# Rootless offline Podman demo

Build on a machine with network, transfer checksummed bundles, then install as
one service user on an offline host. Python 3.6+ and PyYAML 5.4.1/6.x are the only
product Python requirements. Podman 5.x, Quadlet, systemd, OpenSSL and Bash are
required on the target. The demo uses Duende IdentityServer, PostgreSQL, two Todo
instances, nginx and a static help app.

Planned work is tracked in [BACKLOG.md](BACKLOG.md).

The deploy package and lifecycle flow are described in [ARCHITECTURE.md](ARCHITECTURE.md).
The root `./deploy.sh` command runs `python3 -B -m deployment` from its own directory,
including when called from outside the release. It creates no Python bytecode.

## Components and bundles

Components are declared, not built into the tools: `bundles.yaml` lists the
product's components, their dependencies, version sources and roles, and
`components/<id>/` holds each one's manifests, defaults and registrations.
Adding, renaming or removing a component changes only those files. See
[components and the catalog](docs/COMPONENTS.md) for the schema, the installed
metadata and complete add/remove examples. The shipped demo product is:

| Bundle (release) | Components | Dependencies | Public paths |
| --- | --- | --- | --- |
| `myproduct-platform-<v>-<build>` | platform | none | HTTPS proxy and routing |
| `myproduct-identity-<v>-<build>` | identity | platform | `/identity/` |
| `myproduct-app1-<v>-<build>` | app1 | platform + identity | `/app1/` |
| `myproduct-app2-<v>-<build>` | app2 | platform + identity | `/app2/` |
| `myproduct-app3-<v>-<build>` | app3 (.NET/TypeScript whoami, backlog 71; not in the fixed acceptance matrix) | platform + identity | `/app3/` |
| `myproduct-help-<v>-<build>` | help | platform | `/help/` |

Each release is delivered as one RPM (see [Release RPMs](#release-rpms-backlog-69-phase-1)).

### Product name

`product:` in `bundles.yaml` names the whole installation. The demo uses
`myproduct`; to install the same product as, for example, `hubbabubba`, change
only that line and rebuild the bundles. Every name the installation gives the
host then follows it:

| What | Name |
| --- | --- |
| Releases, their RPMs and release folders | `hubbabubba-<component>-<version>-<build>` |
| Installation root (state, Quadlets, storage, releases) | `/var/lib/hubbabubba` |
| Bootstrap file in the runtime account's home | `~/.hubbabubba/hubbabubba.env` |
| Component units and Quadlet files | `hubbabubba-<component>.service`, `.kube`, `.yaml` |
| Shared Podman network | `hubbabubba` (`hubbabubba.network`) |

`./deploy.sh` reads the name from the bundle; the only other target setting is
the bootstrap file `~/.<product>/<product>.env` (backlog 64). Lowercase letters,
digits and inner hyphens, a letter first, at most 32 characters. The runtime
account is an existing login account chosen explicitly with
`prepare-host.sh --user <account>`; its name, UID and home need not match the
product (this README calls it the service user). One account runs one product:
install refuses a bundle of another product before any write. There is no rename
of an existing installation; install the renamed product on a fresh account.
Image names are not derived from it: each component's manifests name their
images, and the demo's are neutral (`localhost/demo-*`), as is the demo CA
(`Demo Development CA`). `PUBLIC_ORIGIN` (demo default
`https://myproduct-proxy:8443`) is configuration you set to your own DNS name.
Below, `myproduct` is the demo's product name.

Installations made before product names (0.4.10 and older) have no product in
their installed metadata. This release refuses them with a message naming the
file; there is no migration. Remove such an installation with its own releases,
or install on a new service user. Installations in the earlier service-home
layout (`/var/lib/<user>` as home) are not migrated to the backlog 64 layout
either; production commands refuse product Quadlets found in the login home.

Platform owns the HTTPS proxy, web TLS and public route imports. Identity owns
IdentityServer, its PostgreSQL database, signing keys, API secret, demo users,
Data Protection and public client registrations. Each Todo owns its PostgreSQL
pod, frontend/backend pod, private client key and session material. Both apps
share Identity users but have separate clients, database volumes and cookies.
With all components installed there are 8 pods, 10 app containers and 2 app1 init
containers (schema preparation, then SQL seeding). The root
path `/` returns 404; use `/app1/`, `/app2/` or `/help/`.

In `bundles.yaml`, `gateway: platform` and `identity: identity` name the
receivers; the apps and help register with them through their `route.conf`,
`client.yaml` and Identity's API secret line ([the catalog](docs/COMPONENTS.md#the-catalog-bundlesyaml)). Each demo component
declares its version in its own `components/<id>/component.yaml`
(`version: '1.2.3'`, or a prerelease such as `'1.2.1-rc.2'`), next to any
image it names there. The version is optional: dev needs it only for
`@@COMPONENT_VERSION@@`, and a build needs a version for each component it
builds and each of their direct dependencies, from `--version` or this
file.
Every install renders
the component again; an older version than the installed one is refused. All Pod, Secret, PVC and ConfigMap
names must start with their component prefix; the renderer rejects other names
before writes.

Each component has its own `<product>-<component>` Quadlet service. The identical
`<product>.network` is shared and never removed by component uninstall. Install
platform, then Identity, then either app. Help needs only platform; the proxy
starts without Identity DNS. Bundles contain only their own resources and images.
Only a component's own bundle upgrades it. Installing renders the component again
at an equal or newer version; a downgrade is refused. New required settings are
checked when that component is rendered. Apps retry their databases for 60 seconds.

| Registration change | Owner restarted (demo) |
| --- | --- |
| Public route only | route owner (platform) |
| OIDC metadata/public certificate only | client owner (identity) |
| Both | both owners, client owner first |
| Neither | neither |

The selected app itself restarts on install, before the owners. Public indexes control active
registrations even when old files remain in imported volumes. An app's private
client key never goes to Identity. Issuer, public paths, client IDs, scopes and
cookies retain their existing values.

The supported layout has separate platform and Identity bundles. No existing
installation needs migration from the former core or combined platform layouts.
Deploy and certificate preparation do not scan for those historical paths,
markers or volume names. They neither migrate nor clean up unrelated state.
Normal upgrades in the current model retain config, credentials and data;
current dependency/version checks, database preflight and retry validation remain
in force. See [layout cleanup verification](acceptance/RESULTS.md).

Every `bundle.yaml` is the compiled descriptor of its component and declares
exact dependencies with inclusive `min` and exclusive `before` ranges, for
example `{platform: {min: 0.4.11, before: 0.5.0}, identity: {min: 0.4.11, before:
0.5.0}}` for app1/app2. For 0.x, compatibility follows the minor series; for
1.x and later, the declared major series. The installed descriptor is retained
privately under `metadata/`, independently of old release directories. Incoming dependencies and every installed dependent's range must
allow a shared upgrade. Missing, malformed or incompatible metadata refuses
before mutation. See [Identity verification](acceptance/RESULTS.md) for
coverage, local evidence and pending lab commands.

## Configuration and initialization

Some setting names have built-in meaning (`PUBLIC_ORIGIN`, `HTTPS_PORT`,
`PUBLIC_HOSTNAME`, `SECRET_FILES`, `VOLUME_FILES`); every other name only
replaces its placeholder in each component separately. `PUBLIC_ORIGIN` and
`HTTPS_PORT` are set only in platform's `config.yaml`; every other component
reads them from there. See [reserved configuration
names](docs/COMPONENTS.md#reserved-configuration-names).

| File | Role |
| --- | --- |
| `config/dev.yaml.example` | Small example of local dev overrides |
| `config/dev.yaml` | Developer overrides, ignored by Git and excluded from bundles |
| `components/<component>/config.defaults.yaml` | Component settings, secret and volume references, `ENVIRONMENT` and `MOUNTS` |
| `/var/lib/myproduct/state/<component>/config.yaml` | Authoritative persistent production config |
| `/var/lib/myproduct/state/<environment>.yaml` | The target's environment file: its components and `ENVIRONMENT` overrides, deployed with `myproduct --environment <environment>` ([environment overrides](docs/COMPONENTS.md#environment-overrides-the-targets-environment-file)) |

Dev merges the component defaults and then the developer's own
`config/dev.yaml`, which applies to every component. A setting there replaces
the whole value. A `SECRET_FILES` or `VOLUME_FILES` ID there replaces only that
ID's source list, in the component whose ID it starts with; the component must
already declare the ID. No recursive merge or list concatenation takes place.
The reserved `overrides` block adds or replaces single container variables
(`overrides: <component>: ENVIRONMENT: <container>: <variables>`), merged into
`ENVIRONMENT` exactly as a target environment file is
([environment overrides](docs/COMPONENTS.md#environment-overrides-the-targets-environment-file));
it is not a setting and never reaches `build/dev/<component>/config.yaml`.
A text value may name an exported variable of your shell as `@@$NAME@@`, for
example `PUBLIC_ORIGIN: "https://@@$HOSTNAME@@:8443"` after
`export HOSTNAME="$(hostname -f)"`
([environment variables](docs/COMPONENTS.md#environment-variables-name)). Duplicate YAML keys are rejected in each source
file. Missing `config/dev.yaml` means no overrides; an invalid one fails.
Production initialization, validation and install never read it, even if a file
is copied into a release by hand. `IP_ADDRESS` belongs to platform because only
its proxy binds the host address. A component may not set the gateway's
`PUBLIC_ORIGIN` or `HTTPS_PORT` in its own defaults; a global dev value reaches
the gateway and, through it, every component.

For a renamed component `orders`, if `components/orders/config.defaults.yaml`
contains:

```yaml
VOLUME_FILES:
  orders-seed:
  - path: seed/reference.sql
```

then `config/dev.yaml` can give that ID a dev input as well, repeating the
shipped entry:

```yaml
VOLUME_FILES:
  orders-seed:
  - path: seed/reference.sql
  - path: seed/dev-sample.sql
```

Only `orders-seed` changes; other IDs and other components keep their own
sources. An ID that no component declares is refused. Relative sources resolve from `build/dev/orders/`, so these example files must
exist under `build/dev/orders/seed/`, not beside the override file. Generated
`build/dev/<component>/config.yaml` is output and is never another input layer.
For shipped files, use `component_file` as described below. Adding a dev layer
does not change ordinary `path` resolution.

The demo's app1 ConfigMap supplies `DEMO_CONFIG_LAYER=component-dev` in dev and
`defaults` in production; app2 has no such key. This public marker does not
change application behavior. Bundles exclude the dev override files and do not
collect external local inputs from them. A component's whole `files/` directory
is still packaged, including harmless dev-only files stored there; selection
for container delivery is separate from packaging.

`<product>` runs it for a component without config. By hand, as the runtime
account, with the installed release:

```sh
bash /var/lib/myproduct/releases/myproduct-platform-<version>-<build>/deploy.sh init-config platform
```

Only components included in that bundle may be initialized. The command writes
one complete persistent config, mode 0600 in a private 0700 component directory,
without generating secrets, copying certificates, loading images or starting
services. Symlink paths are rejected. An existing file is retained exactly,
even if empty or invalid; installation still validates it.

On a fresh host, initialize platform from its own bundle, edit its settings, prepare
its credentials and install it. For app1/app2, next initialize and install Identity
from its own bundle before either app. For a platform/help-only setup, install
help after platform; Identity and the apps are not required. Prepare each
component’s certificates/credentials with the certificate script, edit
component-specific settings, then install. app3 is registered with Identity
only when the target deploys an environment file that registers it (the
demo's `config/whoami.yaml`, backlog 85). It generates the secret it shares
with Identity at its first install (`app3-api-secret` in app3's `config.yaml`,
file `credentials/api-secret/value`). To reuse a value, or to rotate it, write
it there as the runtime account (mode 0600, one line, no trailing newline)
and run `./deploy.sh install` from the app3 bundle; app3 restarts, then
Identity. `PUBLIC_ORIGIN` and `HTTPS_PORT` are set only in platform's
`config.yaml`; every other component (Identity, the apps and help) reads them
from there at init-config, validate and install, and its own `config.yaml` may
not contain them. To change the public address, edit platform's `config.yaml`
and install the components again. An invalid platform config or missing setting
fails instead of falling back to release defaults. If platform is installed but
its config file is missing, restore that authoritative file from a private
backup first. A help bundle cannot install platform or run without installed
platform.

Production install and upgrade read the persistent component config. The
operator's values always win; a setting, or a `SECRET_FILES`/`VOLUME_FILES`
ID, that the persistent file lacks is taken from the new
release's `config.defaults.yaml` (a new generated secret is then generated).
The file itself is never written; install and validate print which names came
from the release. A key that neither has fails before image operations with the
file path and key name, without its value. Explicit edits take effect when that
component is rendered during installation. An equal-platform app/help install keeps
installed platform YAML/Quadlet; use a controlled newer-platform release to apply changes
that require rendering platform again. Public route/client imports are updated
independently and restart their respective owners without upgrading their versions.

Relative paths in all three file settings resolve from the materialized config
folder: `/var/lib/myproduct/state/<component>/` in production and
`build/dev/<component>/` in dev, never from the defaults file. Existing absolute
and `~` paths remain supported for secret/volume inputs. Generated secrets must
stay confined to that component’s config folder, including through symlinks.
Initialization writes path references only; credentials must be prepared separately.

Manifests are rendered before Podman sees them. Whole-value placeholders such as
`Clients__0__AllowedCorsOrigins__0: '@@ALLOWED_CORS_ORIGIN@@'` require a complete
config value, for example `ALLOWED_CORS_ORIGIN: "https://example.test"`.
They preserve YAML types; ConfigMap data is converted to text. ConfigMap `data`
values also accept inline `@@NAME@@` placeholders, including in multi-line files.
Other manifest fields still require whole values. Dollar-style nginx/shell
variables are preserved. Missing inputs identify their key without exposing values;
Secret references are allowed only in `ENVIRONMENT` and `MOUNTS`; a `MOUNTS`
source that is exactly `@@secret:<id>/<key>@@` mounts that Secret file
unchanged (backlog 80). See
[ConfigMap inline values](docs/COMPONENTS.md#configmap-inline-values).

The registry acceptance test still uses one explicit `config.yaml`. The product
itself does not; it uses the component config model described above. Older acceptance
reports under `~/podman-offline-acceptance-runs/` may still mention the old
configuration names; those reports are kept unchanged.

## Run locally

```sh
./dev/build-images.sh
./dev/pull-images.sh
cp config/dev.yaml.example config/dev.yaml   # optional local overrides; an existing
                                             # dev.yaml needs the example's overrides
                                             # block for app3's Identity registration
chmod 600 config/dev.yaml
./dev/demo-credentials.sh                    # demo only: CA, certificates, users
./deploy.sh validate                            # every component, no writes or Podman
./dev/dev.sh up
python3 -m venv .venv-app
.venv-app/bin/pip install -r apps/todo-backend/requirements.txt
APP_BASE_PATH=/app1 .venv-app/bin/python dev/smoke-test.py
APP_BASE_PATH=/app2 .venv-app/bin/python dev/smoke-test.py
SMOKE_RESTART_COMMAND='dev/dev.sh restart app3-whoami' .venv-app/bin/python dev/whoami-smoke-test.py
./dev/dev.sh down
```

An Identity image that requires a signing PFX declares it, and it is made at the
first install when it is not delivered: see
[signing PFX](docs/PFX-CREDENTIALS.md).

`dev/demo-credentials.sh` creates missing demo credentials under `build/dev/`
and reuses them on later runs; it is demo provisioning, not part of the generic
dev lifecycle. `./deploy.sh validate` checks every catalog component with its dev
config (manifests, placeholders, links, images, PostgreSQL layout, declared file
sources by existence and type, route and client registrations) and reports the
first finding of each component; a placeholder or YAML file that cannot be read
while dev config is assembled stops the run, as it stops `prepare`. It writes
nothing, generates no secret, reads no credential contents and runs no Podman
or systemd command; `prepare` and `install` start with the same checks. In an
unpacked bundle it runs as the service user, reads the bootstrap file and checks
the prepared installation root, but needs no runtime directory. `dev/dev.sh up` runs `./deploy.sh prepare` for the catalog's
components in dependency order, followed by `podman kube play`. Before it
writes anything, `prepare` compares your pods with the previous
`build/install.yaml` (see [Recovering the dev state](#recovering-the-dev-state)).
Run `dev/dev.sh down` before removing a component from the catalog: it stops what
the last prepare rendered.

### Recovering the dev state

`build/` is not only generated output:

- Generated again by every `prepare`: `build/dev/<component>/config.yaml`,
  import archives in `build/dev/<component>/files/`, the registrations and
  `build/install.yaml`. `dev/dev.sh down` stops exactly the pods that
  `build/install.yaml` names; without it, down stops nothing.
- Credentials: generated or delivered once, such as database passwords under
  `build/dev/<component>/credentials/` and the demo CA in `build/dev/PKI`. A
  database volume keeps the password it was created with; a new one does not
  open it.
- Private inputs from elsewhere, such as
  `build/dev/sts/dev-inputs/900-dev-users.sql`: restore them from their source.

Run `./dev/dev.sh down` **before** you delete or move `build/`, remove a
component from `bundles.yaml`, rename a Pod or change `product:`.

`./deploy.sh prepare` and `./dev/dev.sh up` list your pods (`podman pod ps`)
and compare them with the previous `build/install.yaml` before they write
anything. They stop with one `ERROR:` line, and change nothing, when:

- `build/install.yaml` is missing or unusable, but a pod is still on the
  product network or already has a name the new files use;
- a pod from the previous file still exists but is no longer prepared, or is
  not on the product network alone (after a change of `product:`, for example);
- a pod has a name the new files use, but the previous file does not list
  it: starting would replace it, and it may belong to another checkout.

The check cannot tell two checkouts apart when their pod names and network
are the same, and it does not look at standalone containers or Secrets.

To recover, as the same user, from the checkout that started the pods:

1. Inspect what runs: `podman pod ps`, `podman ps -a --pod` and
   `podman secret ls`.
2. `./dev/dev.sh down` removes every pod and Secret that `build/install.yaml`
   names, whoever started it. Run it only after you have confirmed that each
   of them belongs to this checkout's installation. A refused prepare leaves
   the file unchanged, so this also works after you changed the catalog or
   `product:`.
3. If `build/install.yaml` is gone, put the whole `build/` directory back
   from where you moved it. A backup can be older than the installation and
   name pods or Secrets that now belong to another one: confirm each name as
   in step 2 before you run `./dev/dev.sh down`. If you cannot confirm the
   file, do not run down; remove only the pods you have confirmed are this
   checkout's: `podman pod stop <pod>`, then `podman pod rm <pod>`. Volumes
   are kept; never remove a volume to get past this check.
4. Before you start again, put back the original credentials and private
   inputs that belong to the kept volumes. If a database password is missing
   while its volume exists, `prepare` refuses rather than generate a new one.
5. A pod that belongs to another checkout or product is removed from that
   checkout. Stopping it is not enough: a stopped pod is still listed and
   still refused. Then run `./dev/dev.sh up` again.

### Seed a development database

To load local data into one component's dev database, run a SQL file after
`./dev/dev.sh up`, once the component's migrations (its migration init
container) have completed:

```sh
./dev/dev.sh up
./dev/seed-db.sh identity ~/dev-inputs/identity/populate.sql
```

- `identity` is the catalog component ID. The command finds the component's
  one PostgreSQL container in `build/install.yaml` and runs `psql` in it with
  `podman exec`; it starts no other container and changes no file.
- It connects as the database's `POSTGRES_USER` with the password the
  container already has, the superuser the image created. A script that needs
  another owner for what it creates uses `SET ROLE` itself.
- The whole file is one transaction: if a statement fails, its row and schema
  changes are rolled back (used sequence values stay used). Statements that
  cannot run in a transaction (`CREATE DATABASE`, `VACUUM`, `CREATE INDEX
  CONCURRENTLY`, `ALTER SYSTEM`) fail, and the file must not contain its own
  `BEGIN`/`COMMIT`.
- It runs every time you invoke it and does not check for migrations. Write
  the SQL so that it can run again (for example `ON CONFLICT DO NOTHING`); a
  script run too early fails on the missing tables.
- A failure shows a fixed message with the next step; for an SQL error, the
  line psql reports, never psql's own message, which can contain seed data.
- Development only. Data that must exist in every installation belongs in
  the release, run by an init container such as app1's `seed-database`.

Manifest structure validation rejects these container-only fields directly under
Pod `spec`: `env`, `envFrom`, `command`, `args`, `image`, `imagePullPolicy`,
`volumeMounts`, `volumeDevices`, `ports`, `workingDir`,
`livenessProbe`, `readinessProbe`, `startupProbe`, `lifecycle`, `stdin`,
`stdinOnce`, `tty`, `terminationMessagePath` and `terminationMessagePolicy`.
Place them inside the intended `spec.containers[]` or `spec.initContainers[]`
entry. Both YAML sequence indentation styles work. This is a focused structural
guard, not full Kubernetes schema validation; other Pod fields and arbitrary
ConfigMap/Secret keys and annotations remain supported. Bundle building uses
the same guard before image operations. See [verification](acceptance/RESULTS.md).
The same guard refuses Pod `spec.hostAliases` so aliases cannot bypass public-origin
network DNS (backlog 76; [how containers reach the public origin](docs/COMPONENTS.md#reaching-the-public-origin-from-a-container)).

Run `./deploy.sh prepare` from the source checkout; product bundles reject dev
prepare and use persistent config through install, and `install` runs only from
an unpacked component bundle. Component prepare merges the component
defaults and optional `config/dev.yaml`.
The local overrides apply to every rendered component. Generated config under
`build/dev/<component>/` is output, never an input layer; credentials and data
are retained between renders. Keys and import archives also live there. `build/install.yaml` is private
(0600). Down preserves data volumes. Do not delete dev credentials while keeping
the corresponding database volumes: their initialized passwords would differ.
The default HTTPS name is `myproduct-proxy:8443`; the smoke test maps it locally
without editing `/etc/hosts`. A manual browser needs suitable DNS/hosts and CA
trust; a host `/etc/hosts` line such as `127.0.0.1 <public host name>` serves
only the browser: pods use a bundled `base_hosts_file = "none"` override to
generate localhost entries without copying the host's file, and resolve the name to
the proxy ([details](docs/COMPONENTS.md#reaching-the-public-origin-from-a-container)).
Restart a dev pod with `dev/dev.sh restart <pod>...`: Podman rewrites
`/etc/hosts` on every start, and a plain `podman pod restart` would copy the
host's lines in again ([details](docs/COMPONENTS.md#reaching-the-public-origin-from-a-container)).
After changing `PUBLIC_ORIGIN`, `dev/demo-credentials.sh` refuses a retained
web certificate for the old name; remove `web.crt` and `web.key` as it says.
Each app uses `/app1/` or `/app2/`; help is public at `/help/`.

Smoke tests use actual HTTPS, OIDC code/PKCE/private_key_jwt, user isolation,
CRUD, CSRF and help navigation. They withhold auth URLs and response bodies on
failure. Set `PUBLIC_ORIGIN`, `CONNECT_IP`, `SMOKE_CA_FILE` and
`SMOKE_PASSWORD_DIR` when checking another installation. JavaScript behavior
still needs a browser check; this is an HTTP integration test.

## Images and offline bundles

Manifests are the only image list. The build reads containers/initContainers
structurally, deduplicates and sorts full names. Every container must use
`imagePullPolicy: Never`; short names are rejected. Registry addresses and
shared versions may come from `config/images.yaml` and `@@COMPONENT_VERSION@@`
from the component's version (`--version`, else the `version` in its
`component.yaml`; in dev that `version`, needed only then), only in `image`
fields and resolved at build
time ([image versions](docs/COMPONENTS.md#image-versions-configimagesyaml));
a bundle contains only literal images.

To change an image: edit `config/images.yaml` (or the component's `component.yaml`),
run `./dev/pull-images.sh` and `./dev/dev.sh up`. A release with other images
is delivered as a new build (`--build`) or a new component version.

- `localhost/<name>:<tag>` is prepared locally before bundling. The demo build
  helper discovers `localhost/demo-<app>:<tag>` from manifests and builds
  `apps/<app>/Containerfile`; the PostgreSQL alias is pulled/tagged explicitly.
- All other full names, including `localhost:<port>/...`, are registry sources.
  Bundling pulls each with `--policy=always` before save. A failed pull stops;
  no cached-image or build fallback is used.

A registry can be any OCI-compatible container registry. Build and publish
those images in your external pipeline, then put their full immutable tags in
component manifests, for example `registry.example.test/team/todo:1.2.3`.
Log in with `podman login <registry>` beforehand; no credentials are handled in
code. For an internal CA use `/etc/containers/certs.d/<registry>/ca.crt` (or the
user-specific certs.d directory). Never disable TLS verification. Prefer tags
that are never reused; digest pinning is deferred until save/load/name behavior
has been verified. Demo localhost tags may be rebuilt while developing an
unreleased version; published release tags must remain immutable.

```sh
./build-bundle.sh
ls dist/delivery/        # this run's release RPMs and the tools RPM
```

A delivery is identified by component, version and build (backlog 88).
Omit `--build` to use build 1 for every component in this run (backlog 103).
To change the content of a published version, use a higher unused number
for that version, for example `--build 2`. The number must be a positive
integer without leading zeros. An empty value (`--build=`) is invalid.
See [build numbers](#build-numbers) before rebuilding a release.

A component's version is the
`version` in its `components/<id>/component.yaml` unless `--version
<component>=<version>` gives it (repeatable). That `version` may name an
exported variable, `version: '@@$APP1_VERSION@@'`, so the offline copy's
scripts can export the version they compute (MinVer with the component's
tag prefix) instead of passing `--version`; this repository has no other
version source. Versions are `X.Y.Z` or `X.Y.Z-<label>.<n>`, every number without
leading zeros. The effective version is used twice: in each dependent's
recorded dependency range (app1 built with `--version identity=1.4.0-rc.2`
requires Identity `1.4.0-rc.2` up to `2.0.0`), and for
`@@COMPONENT_VERSION@@` in the component's own image fields. A build needs
the versions of the components it builds and of their direct dependencies
only, and resolves only the built components' images: `./build-bundle.sh app1
--build 42 --version app1=1.2.3` needs no version or `@@$NAME@@` variable of
app2, app3 or help. A `--version` for any other catalog component is
accepted and checked; one for an unknown component, or an invalid one, is
refused.
`--git-hash <hash>` (default: `git rev-parse --short=8 HEAD`, at least 8
characters) goes into the
release's `<component>_version.txt`, two lines: `<version>.<git hash>` and
the build time. A published image tag is immutable: the release RPM records
the image content of its build.

A hotfix of one component, here Identity, rebuilt under a version already
delivered:

```sh
ls dist/rpm/ | grep identity-1.2.1-rc.2-        # builds 41 and older exist
./build-bundle.sh identity --build 42 --version identity=1.2.1-rc.2
```

`dist/delivery/` then holds that release's RPM and the tools RPM. A build
has one content (backlog 95.3): `dist/rpm/` records the content of every
build, a rerun of the same build with the same content reuses its RPM, and
other content under a built build number is refused ("give it a new build
number"), including changed dependency ranges. The build time is not part
of that content, so a run interrupted after it claimed the build number
(for example during `rpmbuild`) is completed by running the same command
again. A build job that starts from a clean checkout restores `dist/rpm/`
first. `dist/` must be on a file system with hard links (for example ext4
or XFS, not exFAT): a build is published with a link that never replaces an
existing file.

`./build-bundle.sh` builds the release RPM of every catalog
component; `./build-bundle.sh app1 help` builds only the named
components, after validating the whole catalog's structure. `dist/rpm/`
keeps every RPM ever built, for example for uninstalling a removed
component; `dist/delivery/` holds exactly the last successful run's RPMs and
is removed at the start of every run, also one refused for its command
line (`--help` changes nothing), so a refused run leaves none; if it cannot
be removed, the run stops before building anything. Runs
that share a `dist/` run one after another. A delivery that mixes builds of
different runs is assembled from `dist/rpm/` by the build system that
delivers it (backlog 95 decision 8). Bundles are environment-neutral: a
target's environment file selects its components and overrides at
deployment ([environment overrides](docs/COMPONENTS.md#environment-overrides-the-targets-environment-file)).
The demo's `config/whoami.yaml` is such a file (platform, identity and app3,
with app3's Identity registration). Only catalog components are scanned for
images. Each release contains its component's `config.defaults.yaml`, only its
component,
`deploy.sh`/`deployment/`, scripts, Quadlet templates, the compiled `bundle.yaml`,
an informational `VERSION`, `<component>_version.txt` and its own
images: `images/` is one OCI image layout, where a layer that several images use is
stored once, and `images.txt` lists their names.
Only regular files and directories are shipped. Apps/dev/tests/acceptance and local
config, passwords and keys are not shipped. Optional component `files/` is for
public product payloads. Declarations in common/component defaults and local/materialized dev config prevent generated
secrets from being copied into releases, including through symlink aliases. Keep
private files out of shipped directories and retain their declarations.

### Build numbers

Omitting `--build` always means `--build 1`. The command never looks up
the next number. If you have already delivered build 42 of a version,
use `--build 43` for changed content if 43 is still unused. Keep giving
an explicit number for that version. For a new component version you can
start at 1 again.

- **Between tags.** With MinVer's `-i` (`--ignore-height`), two commits
  after the same stable tag `1.2.0` can both give `1.2.1-alpha.0`. Check
  the version returned by your own script. A different recorded Git hash
  alone changes the content, as can a change to a shipped file such as
  `README.md`, an image or a dependency range.
- **Across build machines.** Keep or restore `dist/rpm/` for each job.
  The builder refuses changed content for a build it has on record.
  Without that record, a second job can publish different content under
  the same name. A fresh target receiving just one copy cannot detect
  this. Agree on unused numbers across jobs or use a new version.
- **Retry or redelivery.** Retry an interrupted build with the same
  number and inputs. The build record ignores the build time. To deliver
  a finished build again, send its original RPM. The target compares
  installed and delivered files. Even a different time written into
  `<component>_version.txt` can cause it to reject a rebuilt RPM.
- **Older builds.** If build 42 is installed, delivering build 1 alone
  never downgrades the component. If the matching build 1 RPM is still
  installed, the administrator command recognises it as installed.
  Otherwise it refuses the older or conflicting package.

In an offline wrapper, check whether `BUILD_NUMBER` is set. Leave the
default to the builder. Pass an empty value through so the builder can
report the error.

```sh
if [ "${BUILD_NUMBER+x}" = x ]; then
    ./build-bundle.sh platform --build "$BUILD_NUMBER"
else
    ./build-bundle.sh platform
fi
```

### Release RPMs (backlog 69, phase 1)

`./build-bundle.sh` assembles each release in a private directory and wraps
it in an unsigned RPM,
`dist/rpm/<product>-<component>-<version>-<build>-<rpm version>-<build>.noarch.rpm`
(RPM Version is the version with a prerelease `-` written `~`, so `1.3.0-rc.2`
sorts before `1.3.0`; RPM Release is the build), or reuses one that already wraps
the same content, and writes `dist/delivery/`
with exactly this run's RPMs and the tools RPM: deliver that directory, with all
components or only those a customer needs ([deliveries](docs/COMPONENTS.md#deliveries)).
It needs `rpmbuild` (package `rpm-build`) and `skopeo` on the build machine; without
them the build stops before fetching any image. Skopeo copies every registry image
from the registry itself for `linux/amd64`, with its image ID unchanged, and uses the
same login (`podman login <registry>`) and CA files as Podman. `localhost/` images are
copied from the Podman storage of the user who builds. RPM is the only delivery format
(backlog 95.3): there is no separate archive. The RPM
installs the release unchanged under
`/var/lib/<product>/releases/<product>-<component>-<version>-<build>/`; version
and build are part of the package name, so builds install side by side, and a
newer build of the same version is an upgrade (version first, then build). fapolicyd
trusts the files through the RPM database. The payload is compressed with
zstd level 3 (OL9's default level 19 takes minutes per release with images).
The RPM has no generated
dependencies and no scriptlet except the erase guard: a plain `dnf remove` or
`rpm -e` is refused unless `/run/<product>/erase-authorization` names exactly
that package (written by the administrator command for one removal, backlog
69 WP4). A build
has one content; an existing RPM of the same name is never replaced (it is
reused while it wraps the same content), so a changed release needs a new
build number. `dist/rpm/` is that record (product owner, 2026-12-10): a build
job that starts from a clean checkout keeps or restores it first.

Every run also builds (or reuses) the tools RPM
`dist/rpm/<product>-tools-<version>-1.noarch.rpm` (`--tools` alone builds only
it; version in `tools/VERSION`). `dist/delivery/` gets a copy named
`<product>-tools.rpm`, without the version, so the first command of an
installation can be printed once and names one file, also beside a component
called `tools-api`. Deliver that directory as it is, never merged with an earlier
one. Raise the version whenever a file it carries changes (`TOOLS_FILES` in
`rpms.py`), or the run is refused. The RPM installs the administrator command; the
operator's commands and their warnings are in `docs/PRODUCTION-INSTALL.md`:

```sh
# In the directory of the copied delivery; for a medium, /mnt/myproduct-tools.rpm and /mnt.
sudo dnf --disablerepo='*' install ./myproduct-tools.rpm   # new server only
sudo myproduct-admin .                     # every delivery, credentials included; asks account and port once
```

Where the server requires signed packages, the first line stops on the unsigned
tools. The manual gives the line with `--setopt=localpkg_gpgcheck=0` only there,
for a site that has accepted the exception.

`myproduct-admin <directory>` stops before any component or server setting is
changed when the host lacks
something (Oracle Linux 9, SELinux Enforcing, firewalld, fapolicyd with
`rpmdb` trust, `rpm-plugin-fapolicyd` and `subj_cache_size >= 16381`,
journald, an ordinary runtime account without sudo or privileged groups, a free
HTTPS port) and
says who must act. It copies this product's RPMs into a private directory,
installs newer tools first and restarts, then installs the newest release of
each component with one offline `dnf` transaction. It refuses an RPM older than
the installed version of its component, or one installed under the same name
and version with other content, and reinstalls an identical one that fails
`rpm -V`. It prepares the host (`scripts/prepare-host.sh`, a persistent
journal, `/etc/<product>/host.conf` with the port) and runs each newest
release once as the runtime account, so a release fapolicyd does not trust
stops there. The runtime account and port are not changed after the first
preparation. When the directory holds `<component>/credentials/...`, the
command then copies them into `/var/lib/<product>/incoming/` with the same
layout as the runtime account (0600 files), before retirement; a file that
already exists with other content stops the copy, and nothing is retired
until the repeat completes. A directory with credentials and no product RPM
only hands them over, on a prepared host for components with an installed
release; a directory with neither is refused. Signature checking is off in phase 1 (`DNF` in `tools/admin.py`);
phase 2 of backlog 69 signs the RPMs and checks them against the product's
own key before installation.

Last, each run removes the older releases the runtime account no longer needs
(WP4): a release older than the component's completed version, when no
unfinished installation of the component is pending. The newest release of a
component is never removed. The newest release's `deploy.sh status --json`,
run as the runtime account, gives those versions; root reads only that output,
and a release stays (with a `WARNING:`) when it cannot be read, for example
before the runtime account's first run. Each removal is its own `dnf remove`,
allowed by a single-use authorization for exactly that package; the command
then checks that only that package and its tree are gone. So after an upgrade
the older release stays until the next `sudo myproduct-admin /mnt` (a repeat
is safe and installs nothing new); an interrupted removal is completed by a
repeat.

`sudo myproduct-admin --remove <component>` is the explicit exception: it
erases every release of one component, the newest included, after the runtime
account has uninstalled it. The argument and the RPM database alone decide
what is erased. It stops while another component's package requires this one,
or when a package outside the product needs it (`rpm -e --test`). Before each
erase `tools/removal_check.py` runs as the runtime account in that account's
systemd user manager and checks the uninstall record, everything an install
writes, the unit and the pods; a failed query keeps the packages. There is no
lock against the runtime account's own commands, so run one command at a time.
The tools, the prepared host and kept data stay.

The runtime account then logs in (console or SSH) and runs one command, also
after an interruption or a new delivery (WP3, `tools/runtime.py`):

```sh
myproduct                    # asks the public address and IP address once
myproduct help               # installs one component again with its config
myproduct --uninstall help   # removes one component, see "Upgrade and uninstall"
```

It uses the newest installed release of each component, in dependency order,
each through its own `deploy.sh`: `init-layout`, then `status --json`; a
pending component first, then every component not installed in its release's
version (completed ones are skipped). A component without config gets one
from `init-config`; for the gateway the answers and the port from `host.conf`
are written into the new config in one step (`init-config <component> --set
KEY=VALUE`), so an interruption before that asks again. Delivered credentials
move from `incoming/<component>/` to `state/<component>/` (identical files
kept, a different one stops, the incoming copy is removed once verified), then
`deploy.sh install` and finally `status`. For a completed component that is not installed now,
delivered files that all match those in `state/` are removed from `incoming/`; with
any other file there, a warning names the command that takes them. Without a terminal, a missing answer
names its option (`--public-origin`, `--ip-address`). The
[production manual](docs/PRODUCTION-INSTALL.md) describes this flow (WP5).

### Build in a container

`builder/Containerfile` has the tools `./build-bundle.sh` needs and no container engine. The
checkout is mounted when the container runs, so the same builder serves every version of the
product, and the commands and their options are the ones above.

Every image of the components you build must be in a registry. A `localhost/` image is
refused, since only the machine that made it has it. The demo's components have such images,
so build them directly with `./build-bundle.sh`.

**1. Make the builder**, once, where the OS packages can be fetched. Give an approved Oracle
Linux 9 image with `--from <image>` if the public one cannot be used:

```sh
podman build -t localhost/rpm-builder builder
```

**2. Log in to the registry**, once, with an account that can only read. Those who run the
registry give you `ca.crt`, the certificate of its internal CA; without one, leave out the
`cp` line. The directory is outside the checkout and only you can open it:

```sh
registry=registry.example.test
access="$HOME/rpm-builder"
install -d -m 700 "$access" "$access/certs.d" "$access/certs.d/$registry"
cp ca.crt "$access/certs.d/$registry/"
podman login --cert-dir "$access/certs.d/$registry" --authfile "$access/auth.json" "$registry"
```

**3. Note what builds the delivery**, and keep it with the delivery's record: the builder's ID
and digest and the versions of its tools. Using the ID from here on keeps it the same builder:

```sh
builder=$(podman image inspect --format '{{.Id}}' localhost/rpm-builder)
podman image inspect --format '{{.Id}} {{.Digest}}' "$builder"
podman run --rm --pull=never "$builder" \
    sh -c 'rpm -q git-core python3 python3-pyyaml rpm-build skopeo; skopeo --version'
```

**4. Build**, in the checkout and the same terminal, as the user who is to own the RPMs. Here
a component `reports`, whose images are in the registry:

```sh
access="$HOME/rpm-builder"
podman run --rm --pull=never --userns=keep-id \
    --cap-drop=all --security-opt=no-new-privileges \
    -v "$PWD:/work:z" \
    -v "$access/auth.json:/run/auth.json:ro,Z" \
    -v "$access/certs.d:/etc/containers/certs.d:ro,Z" \
    -e REGISTRY_AUTH_FILE=/run/auth.json \
    "$builder" ./build-bundle.sh reports --build 42
```

- `dist/delivery/` in the checkout is what to deliver. Keep `dist/` between runs, as for
  every build ([build numbers](#build-numbers)).
- **Disk space.** `build/` holds each release while it is put together, images included.
  `dist/` holds another copy of it while its RPM is made, every RPM built and the delivery.
  The container's own `/tmp` and `/var/tmp` must be writable, but hold only small files.
  Measure with your own images.
- `:z` and `:Z` change the SELinux labels of the mounted files so that the container can read
  them; use them only on directories made for this. `:Z` is for one container at a time: jobs
  that run at the same time each need their own login directory.
- `--tools` needs no image, login or network: leave out the last two mounts and `-e`, and add
  `--network=none`.
- Podman passes the host's proxy variables on. If the registry is not reached through the
  proxy, name it in `NO_PROXY` or add `--http-proxy=false`. An exported variable that a
  version or an image name uses must be passed on too, with `-e <NAME>`.
- Without the checkout's `.git`, give `--git-hash`. The build time in
  `<component>_version.txt` is in UTC.

### Installation compatibility

Until the first real customer installation, existing development/lab installations
may be discarded. A host prepared by the earlier `release.py` flow (removed in
backlog 69 WP6) is not converted: use a fresh host. Nothing migrates or cleans
up old installations automatically.

After the first real customer installation, incompatible changes must include an
explicit migration and verification procedure preserving customer data and
credentials. The current permission to discard lab installations is temporary.

### Quadlet templates

`quadlet/template.kube` and `quadlet/template.network` use `@@UNIT_NAME@@` and
`@@PRODUCT_NAME@@`, including inline/repeated occurrences. These are internal
values: the unit is `<product>-<component>` and the shared network uses the product
from the catalog/bundle descriptor. Config settings with these names cannot
override them.

The marker spelling is shared with YAML, ConfigMap and Secret templates, but
Quadlet permits those internal names plus `@@PODMAN_HOSTS_CONFIG@@`, the
systemd-escaped absolute path to the current release's regular
`quadlet/containers-hosts.conf`. It has no component-config or Secret resolver. Unknown/malformed markers and the obsolete `{name}` / `{product}`
markers fail with template-path diagnostics. Literal braces, shell `${...}` and
systemd `%` specifiers are preserved. Both templates are checked by validate and
the lifecycle before generation, output or host commands; install checks them
before querying the user manager, also on a repeated same-version install.
See [verification](acceptance/RESULTS.md).

## Proxy from YAML

Platform uses `docker.io/library/nginx:1.28-alpine` directly, the same nginx
series/base tag previously used for the custom proxy image. There is no
`apps/proxy/` build recipe. The other application images still use the existing
`dev/build-images.sh`; `dev/pull-images.sh` fetches standard nginx, and the bundle
builder includes it in the platform release's `images/`. Production
loads it and uses `imagePullPolicy: Never`.

`components/platform/manifests/20-proxy-config.yaml` holds the public nginx
template in ConfigMap `platform-proxy-config`. The pod mounts it read-only at
`/etc/nginx/proxy-template`. Its startup command in `80-proxy.yaml` reads the
first nameserver from the container's `/etc/resolv.conf`, substitutes only
`HTTPS_PORT` and `DNS_SERVER` with envsubst, writes the runtime config to
`/etc/nginx/conf.d/default.conf` and executes `nginx -g 'daemon off;'` as the
main process. No host script or custom nginx image is needed.

The existing TLS Secret and route PVC remain read-only at `/run/secrets/web`
and `/routes`. The template includes `/routes/installed.conf`; app/Identity
routes stay separate public registrations. Variable upstreams and runtime DNS
allow platform/help without Identity or apps, and later app additions without
hardcoded backend addresses. The renderer still replaces only whole `@@...@@`
values; nginx variable substitution is explicitly limited at container startup.
See [proxy verification](acceptance/RESULTS.md) for local checks and pending
real-container/lab verification.

## Config, secrets and persistence

Component `credentials/` directories contain passwords, session keys, private
keys and certificates, whether generated locally or supplied externally.
`SECRET_FILES` and `VOLUME_FILES` describe how files reach containers; optional
`generate` on each source selects files deploy creates. Dev uses
`build/dev/<component>/credentials/`; production uses
`/var/lib/myproduct/state/<component>/credentials/`. Shared `PKI/private` stays in place.
Release 0.4.1 uses this layout for fresh state only, with no path migration,
aliases or fallback. Container mounts, Secret/PVC names and image tags are unchanged.
See [credential-path verification](acceptance/RESULTS.md) for results
and remaining historical references.

`PUBLIC_ORIGIN` must be an HTTPS origin with no credentials, path, query or fragment.
Invalid values are rejected with the config path and field name; their contents
are never included in the error.

Prod reads `<state>/platform/config.yaml`, `<state>/identity/config.yaml`,
`<state>/app1/config.yaml`, `<state>/app2/config.yaml` and `<state>/help/config.yaml`,
where `<state>` is `/var/lib/<product>/state` (backlog 64). Relative `SECRET_FILES`/`VOLUME_FILES` paths are resolved
from that config's directory; absolute paths and `~` are supported. Config keys
are strings, ordinary values are text/integers and `HTTPS_PORT` is an integer.
Duplicate YAML keys, inline placeholders outside the allowed fields, unresolved
references, missing mounts
and colliding Secret/PVC/ConfigMap names are rejected. Whole `@@NAME@@` values
preserve int/string types; ConfigMap data becomes text.

`SECRET_FILES` maps resource IDs to lists of source mappings, each with exactly one
of `path` or `component_file`; only `path` permits optional `generate` or
`certificate` ([signing PFX](docs/PFX-CREDENTIALS.md)).
It encodes file contents into Secrets (about 375 kB per id).
Directories expand one level; nested directories are not allowed for Secrets.
A Secret's keys are its file names (and `generate` names); every key a pod
selects (`secret.items[].key`, `secretKeyRef.key`) must be one of them, or
`validate`, `prepare` and `install` refuse before generating anything, naming
the keys that exist. Only names are read, never contents.
`ENVIRONMENT` lines and `MOUNTS` files compose complete private values from
`@@NAME@@` config inputs and `@@secret:<secret-files-id>/<file-key>@@` file
inputs; `SECRET_TEMPLATES` in a config file is refused. Operators may supply a
declared `SECRET_FILES` source after `init-config`; it must exist before install,
and `validate`/`install` report a missing file. Results are recomputed
when the component renders, with no separate persistent derived file, and are
encoded in the same 0600 YAML. Environment
values remain visible to the service user and root in Podman inspection and
process environments. See the [schema, example and input restrictions](docs/COMPONENTS.md#secret-values-in-environment-and-mounts).
Within YAML, only ConfigMap `data` accepts embedded placeholders (besides `ENVIRONMENT` and `MOUNTS` files); other
manifest fields keep whole-value replacement. ConfigMaps accept only ordinary
string/integer config inputs and refuse `@@secret:...@@`. `validate` never reads Secret contents. Systemd restarts do not
recompute templates; an install does.

`VOLUME_FILES` creates private import tar archives and PVCs. Import archives
normalize ownership, modes and timestamps (mtime 0), so identical imported
content has a stable checksum across fresh staging directories. Podman imports at
start, overwriting matching files while preserving app-created/unlisted files.
Symlinks in product output/state paths are refused to prevent sibling writes.

Both delivery groups use the same declaration format:

```yaml
SECRET_FILES:
  app2-database-password:
  - path: credentials/database
    generate:
    - password
  app2-signing:
  - path: credentials/todo
    generate:
    - session-key
```

`path` can identify a file or a directory. Multiple sources may be listed under
one resource ID. Without `generate`, the source must already exist: certificates
and private keys are still prepared separately by the certificate script or
provided externally. With `generate`, `path` identifies a directory and each
listed filename is relative to that directory. The example creates
`credentials/database/password` and `credentials/todo/session-key` if missing,
then delivers the files from those directories through their respective Secrets.
Other existing files in a declared directory are delivered as before.

The same source list works in `VOLUME_FILES`, including optional `generate`:

```yaml
VOLUME_FILES:
  identity-clients:
  - path: ../clients
```

Generated files must stay under the config directory: absolute, tilde,
traversing and symlink-escaping generation paths are rejected. Provided sources
without generation still support relative/absolute paths and `~`. Missing
selected files are created exclusively with 32 random alphanumeric characters,
mode `0600` and private parents. Existing nonempty files are retained; empty
files and duplicate generation declarations are errors. No values are logged.
Add new source/generate declarations explicitly to authoritative persistent
config during ordinary future upgrades; never replace old database passwords.
Back these files up with the database and other persistent state.

`GENERATED_SECRETS` and string-only source lists are no longer valid config.
There is no migration, fallback or automatic rewrite of persistent config.

```text
~/.myproduct/myproduct.env                  login home: bootstrap file only (0700/0600)

/var/lib/myproduct/                         installation root, root-owned 0755
├── releases/myproduct-<bundle>-<version>-<build>/  root-owned, one RPM-installed tree per release
├── incoming/                               service user, 0700; delivered credentials
├── config/                                 service user, 0700; XDG_CONFIG_HOME
│   └── containers/systemd/                 scoped .kube/.yaml + shared .network
├── storage/                                service user, 0700; XDG_DATA_HOME
│   └── containers/storage/                 images, DB data and secret volumes
└── state/                                  service user, 0700
    ├── platform/, identity/, app1/, app2/, app3/, help/
    │   ├── config.yaml                    0600, retained across releases
    │   ├── credentials/                   0700, passwords/keys/certificates retained
    │   └── files/                         0700; import archives 0600
    ├── PKI/private/                       0700; shared demo CA
    ├── routes/<component>.conf            public route registrations
    ├── clients/<component>/               public OIDC metadata/certificate
    ├── metadata/<component>.json          installed descriptor (dependencies, roles), 0600
    ├── installed/<component>              installed version, written last, 0600
    └── pending-operation.json             retry record while an operation is unfinished
```

Proxy and identity consume imported volumes, not host bind mounts. The renderer
collects public registrations into current route/client indexes. Only those
indexes are used at runtime: Podman imports do not delete removed files, so stale
files left in volumes must not keep an uninstalled route/client active.

The certificate script creates the shared demo CA and platform web TLS pair once.
Identity owns its signing PFX and demo-user passwords. Deploy makes the PFX and generates database passwords separately. Each app gets
its own client private key/certificate and database password. Database passwords,
session keys use source-level `generate`. Identity receives only public client
certificates. Its signing key and each Todo's private signing/session material
are delivered through their own backend-only Secrets.
`PKI/private/ca.key` on the target is for the demo only. In real prod, issue
certificates elsewhere and deliver them to the persistent component paths.
See [PKI](PKI/README.md). PostgreSQL's entrypoint creates a superuser in each
separate cluster; each app creates/owns its tables, with no migration/GRANT role.
Duende needs an appropriate [production license](https://docs.duendesoftware.com/identityserver/overview/licensing/).
Local Todo logout clears only that app's session; shared identity SSO remains.

### Portable component files

Both delivery maps support `component_file` for public files shipped under the
selected component's `files/`. The same declaration works in source dev and an
unpacked offline bundle:

```yaml
# components/sts/config.defaults.yaml
VOLUME_FILES:
  sts-migrations:
  - component_file: sql/010-reference.sql
```

This selects `components/sts/files/sql/010-reference.sql` in the checkout or the
bundle running `deploy.sh`. It never uses the current working directory, another
release, or the original build checkout. `init-config` retains this logical
reference in persistent config. An upgrade reads the new selected bundle's bytes
without editing config; changed defaults still never replace existing config.
Keep referenced names stable, or explicitly edit persistent config when changing
the declaration. Missing current-release files fail; there is no old-file fallback.

For an organisation's `sts` migration container, shipped migrations can use the
reference above while a sensitive dev-only seed stays outside `files/`:

```yaml
# config/dev.yaml (local, untracked; contains no secret values)
VOLUME_FILES:
  sts-migrations:
  - component_file: sql/010-reference.sql
  - path: dev-inputs/900-dev-users.sql
```

The relative `path` resolves from `build/dev/sts/`, so each developer places the
file at `build/dev/sts/dev-inputs/900-dev-users.sql`. `build/` is ignored by Git,
and the tracked dev file contains no machine-specific path. The dev file repeats
the shipped entry because it replaces that ID's whole source list. The external seed is not
collected into bundles and is not needed in production.
Test passwords belong in external/generated `credentials/` inputs. Every file
under the component's `files/` is packaged, even when production config does not
select it, so never put private dev users, passwords or customer data there.

`component_file` is an immutable input and cannot use `generate`. Absolute,
tilde and traversing component references, missing component context, symlinks
(including ancestors and nested children) and special files are refused before
generation. Directories follow the existing delivery rules: Secrets allow only
one level of files; volumes allow trees; delivered names and duplicate checks
are unchanged. `SECRET_FILES` may also use `component_file`, for example a public
CA certificate, with the same key/size limits. This explicitly declares public
bundle content, even though delivery uses a Secret. Real credentials and database
passwords must use external/generated sources. Ordinary `path` still supports
relative/absolute paths and `~`, with its existing config-directory base.

Deploy delivers bytes through the existing Secrets or import archives/PVCs; it
does not template or execute SQL or bind-mount build-machine files. The migration
container decides how to execute its inputs. Podman imports overwrite matching
files but retain unlisted files: removing a source from a later config/release
does not remove its old copy in the volume. Account for that in migration design:
run an explicit list of expected files or record applied migrations in a history
table, rather than executing every file found in the volume. The demo's wildcard
is acceptable only because its files are idempotent.

With the releases installed from their RPMs, run as the service user (the
release directories may be anywhere accessible):

```sh
/var/lib/myproduct/releases/myproduct-sts-1.0.0-1/deploy.sh init-config sts
/var/lib/myproduct/releases/myproduct-sts-1.0.0-1/deploy.sh validate
/var/lib/myproduct/releases/myproduct-sts-1.0.0-1/deploy.sh install
# A later installed release, with the same persistent config:
/var/lib/myproduct/releases/myproduct-sts-1.0.1-1/deploy.sh validate
/var/lib/myproduct/releases/myproduct-sts-1.0.1-1/deploy.sh install
```

The app1 demo runs a read-only seed PVC in `seed-database` after
`prepare-database`, using the existing Postgres image and password Secret.
Idempotent SQL upserts a public `reference` marker. A second file,
`/seed-secret/020-report-role.sql`, is a `MOUNTS` template: install fills in
`DB_NAME` and the generated `app1-report-password`, and the SQL creates the
read-only login `todo_report` with it.
Each file runs with `ON_ERROR_STOP` and `--single-transaction`: a SQL error stops
startup and rolls back that whole file, while files that already completed stay
committed. Restart/retry replays the sorted SQL list. This example
provides no migration history or automatic rollback. See
[verification](acceptance/RESULTS.md).

### From source YAML to container configuration

Source manifests are templates, not the complete configuration Podman runs.
Deploy combines them with the component's persistent production config and input
files on the host. Whole-value placeholders such as `@@DB_HOST@@` become concrete
config values. `SECRET_FILES` embeds file content in generated Secret documents;
`VOLUME_FILES` delivers file content in separate import archives referenced by
generated PVC documents.

```mermaid
flowchart TD
    MANIFEST["`Source manifests
    components/component/manifests/*.yaml
    Describe containers, mounts and resources
    May contain placeholders such as @@DB_HOST@@`"]

    CONFIG["`Persistent production config
    /var/lib/myproduct/state/component/config.yaml
    Contains values and references to input files
    Examples: DB_HOST, SECRET_FILES, VOLUME_FILES`"]

    FILES["`Credential files and other inputs
    Passwords, private keys, certificates and payloads
    External paths or current component files/
    Config selects which files to deliver`"]

    RENDER["`Deploy reads and validates inputs
    Replaces placeholders with config values
    Creates declared missing secrets when permitted
    deployment/render.py: effective_documents(), materialize()`"]

    SECRET["`SECRET_FILES
    Reads the selected files
    Base64-encodes their contents
    Adds Secret documents to generated YAML`"]

    VOLUME["`VOLUME_FILES
    Packages selected files into import archives
    Creates PVC documents referring to those archives
    File contents are not embedded in YAML`"]

    YAML["`Rendered component YAML
    Concrete values with no unresolved placeholders
    Secret contents and PVC archive references
    Sensitive when it contains secrets`"]

    ARCHIVE["`Separate import archives
    /var/lib/myproduct/state/component/files/*.tar
    Contain files selected through VOLUME_FILES
    Sensitive when they contain private files`"]

    PODMAN["`Podman starts the component
    Reads rendered YAML through the component's Quadlet
    Imports archives into named volumes
    Supplies configuration and mounted files to containers`"]

    MANIFEST --> RENDER
    CONFIG --> RENDER
    FILES --> RENDER
    RENDER -->|Rendered manifests| YAML
    RENDER --> SECRET
    SECRET -->|File contents as Secret data| YAML
    RENDER --> VOLUME
    VOLUME -->|PVC with archive path| YAML
    VOLUME -->|Actual file contents| ARCHIVE
    YAML --> PODMAN
    ARCHIVE --> PODMAN
```

`component` in the diagram stands for the selected component, such as `app1`.
In development, `./deploy.sh prepare` uses materialized config and credentials under
`build/dev/` and writes the combined `build/install.yaml` for `podman kube play`.
Production install uses persistent config and writes component-specific YAML for
Quadlet. The diagram shows data flow; validation and image checks still gate the
installation steps described in [ARCHITECTURE.md](ARCHITECTURE.md).

Base64 is encoding, not encryption: generated YAML containing Secret data must
be protected along with credential files and private import archives. A PVC's
YAML contains the archive reference, not the files inside it. Missing-secret
generation is controlled by source-level `generate` and lifecycle preflight;
certificates must already have been prepared separately. The following diagrams
show how specific credentials pass through these two delivery mechanisms.

### Password and session-key flow

Read these diagrams from creation, through persistent host files and container
delivery, to application use. Paths starting with `credentials/` are relative to
the component's persistent directory: `/var/lib/myproduct/state/<component>/` in prod
or `build/dev/<component>/` in dev. Code paths are relative to the repository root.
Production uses the existing component `config.yaml`; release defaults fill
only the names it lacks and are never written into it.

Original credentials have persistent source files, including passwords and
session keys. Derived connection strings are recreated from those sources and
config. A secret value is confidential information; a Kubernetes `Secret`
is one delivery mechanism. App session keys and private client keys are delivered
through app-specific Secrets; public registration directories still use PVC imports.

```mermaid
flowchart TD
    CONFIG["`Config declares files, delivery and Secret recipes
    SECRET_FILES / VOLUME_FILES sources with optional generate
    ENVIRONMENT and MOUNTS for composed private values`"]

    GENERATE["`Deploy creates missing secret files
    32 cryptographically random alphanumeric characters
    Existing nonempty files are retained
    deployment/render.py: generate_secrets()`"]

    DBFILE["`Database password: persistent text file
    Apps: credentials/database/password
    Identity: credentials/identity-db/password
    Created with owner-only access, mode 0600`"]

    SESSIONFILE["`Session key: persistent text file
    credentials/todo/session-key
    Independent keys for app1 and app2
    Created with owner-only access, mode 0600`"]

    SECRET["`SECRET_FILES creates a Secret in YAML
    File content is base64-encoded, not encrypted
    Mounted as a password file in the containers
    deployment/render.py: secret_documents()`"]

    APPSECRET["`SECRET_FILES delivers private app files
    Session key travels with the app's client files
    Secret app1-signing or app2-signing
    Read-only mount with file mode 0400`"]

    DATABASE["`PostgreSQL and Python clients read the password file
    /run/secrets/database/password
    PostgreSQL: first database initialization
    Python clients: database.py`"]

    TEMPLATE["`ENVIRONMENT composes Identity configuration
    Retained password plus DB_* config
    Base64 Secret in existing private YAML`"]

    IDENTITY["`Identity reads ConnectionStrings__Default
    Delivered through envFrom
    Visible in runtime environment inspection`"]

    BACKEND["`Backend reads the session key at startup
    /certificates/session-key becomes Flask SECRET_KEY
    Signs and verifies session cookies
    apps/todo-backend/app.py`"]

    BROWSER["`Browser stores and sends the signed cookie
    Session key never leaves the backend for the browser
    HttpOnly prevents JavaScript from reading the cookie
    A separate CSRF token protects modifying requests`"]

    CONFIG --> GENERATE
    GENERATE --> DBFILE
    GENERATE --> SESSIONFILE
    DBFILE --> SECRET --> DATABASE
    DBFILE --> TEMPLATE --> IDENTITY
    CONFIG --> TEMPLATE
    SESSIONFILE --> APPSECRET --> BACKEND
    BACKEND -->|Signed cookie in response| BROWSER
    BROWSER -->|Cookie on later requests| BACKEND
```

`deployment/deploy.py: database_preflight()` runs after manifest validation and
before generation, on the effective manifest (placeholders replaced). A missing
database password with an existing database volume stops installation; deploy
does not invent a replacement password for retained database state. A container
that sets any `POSTGRES_PASSWORD*` variable (in its manifest `env` or through
`ENVIRONMENT`, backlog 83) or mounts `/var/lib/postgresql/data` counts as a
database container and must use `POSTGRES_PASSWORD_FILE` with a mounted Secret; any other password layout is refused before generation. The
Secret may be mounted as the file's directory in the manifest, or as the single
file through `MOUNTS` (backlog 82, [example](docs/COMPONENTS.md#converting-a-service)).

The session key is an application-wide signing key, not a per-user password or
the key used to authenticate the app to Identity. Flask stores signed session
data in the browser cookie; signing does not encrypt that data. The backend reads
the key into memory at startup. Keeping the same key across restarts and upgrades
allows existing cookies to remain verifiable. Changing it requires a deliberate
session-invalidation or rotation policy.

App session keys and private client keys are delivered through `SECRET_FILES` as
`app1-signing` / `app2-signing`, mounted read-only only in the backend at
`/certificates`. The Secret volume specifies `defaultMode: 256` (octal `0400`)
and explicit file keys. The current backend image runs as container root; the
owner-only files are intended for UID/GID 0 inside that rootless container. A
future non-root image requires a matching ownership/delivery design and tests.
No app signing-PVC or private credential import archive is generated. General
public import archives retain their existing normalized modes.

Persistent source files remain private and are not rotated at restart, upgrade
or retry. Rendered YAML contains base64-encoded credentials and is written with
mode `0600`; base64 is not encryption. A Secret does not promise encrypted or
memory-only Podman storage. Actual file ownership, modes and mount isolation
remain subject to [target verification](acceptance/RESULTS.md).

### Certificate and private-key flow

Certificate preparation is a separate operator step before `deploy.sh install`.
The demo uses `dev/generate-certificates.sh --root /var/lib/myproduct/state
<component> <DNS-hostname>`; see the complete commands below. It is demo
provisioning and is not part of the product bundles (which ship the host setup
helper `scripts/prepare-host.sh`); copy it from
the source checkout to the target and
run it on stdin. The script creates
a shared demo CA under `PKI/private/` and missing component certificate/key pairs.
Run credential provisioning explicitly before `dev/dev.sh up`; the generic dev
launcher does not issue certificates. Production can deliver external files or
invoke the explicit signing helper with its own persistent root/CA. Supported
delivery of the HTTPS certificate step remains backlog 45b. Deploy loads the
prepared files; the only certificate it makes is the signing PFX.

The demo recipes write separate PEM files: `.crt` contains the public certificate
and `.key` contains the private key. The signing PFX, its password
provisioning and external-file precedence are documented in
[PFX credentials](docs/PFX-CREDENTIALS.md); its
[complete provisioning](docs/PFX-CREDENTIALS.md#complete-provisioning-for-a-product-with-its-own-identity-image)
section gives the full order (password file, proxy TLS with CA settings, signing
PFX) with the script. Existing nonempty pairs are retained,
incomplete pairs cause an error, and rerunning does not automatically renew
certificates. The following diagram shows the demo flow.

```mermaid
flowchart TD
    ISSUE["`Prepare certificates and private keys
    Demo: OpenSSL and a shared demo CA
    dev/generate-certificates.sh: issue_component()
    Token signing: made by install with OpenSSL
    Production: prepare externally issued certificates`"]

    TLSFILES["`Platform: persistent HTTPS files
    credentials/web/web.crt and web.key
    Public certificate identifies the HTTPS server
    Private key belongs to the proxy`"]

    SIGNFILES["`Identity: persistent token-signing files
    credentials/signing/signing-cert.pfx and pfx-password
    Public certificate and private signing key
    Separate purpose from HTTPS and client authentication`"]

    CLIENTFILES["`App: persistent client-authentication files
    credentials/todo/todo-client.crt and todo-client.key
    Each app has its own pair
    ca.crt provides CA trust for the app's HTTPS requests`"]

    TLSSECRET["`SECRET_FILES delivers TLS files
    Secret content in generated YAML
    Files mounted in the proxy container
    Platform config.defaults.yaml and manifests`"]

    SIGNSECRET["`SECRET_FILES delivers token-signing files
    Mounted under /run/secrets/signing
    deployment/render.py: secret_documents()
    Identity config.defaults.yaml and manifests`"]

    CLIENTSECRET["`SECRET_FILES delivers the app's client files
    App-specific Secret, file mode 0400
    Mounted read-only at /certificates in backend
    App config.defaults.yaml and 60-todo.yaml`"]

    PUBLIC["`Register only the public client certificate
    Client metadata and certificate stored under clients/
    Imported into Identity through its clients PVC
    deployment/registrations.py: registration_stage()`"]

    HTTPS["`Proxy uses certificate and key for HTTPS
    Browser checks the server certificate
    Browser must trust its issuer
    components/platform/manifests/`"]

    TOKENS["`Identity signs tokens with its private key
    Recipients validate with the public signing key
    apps/identity/Program.cs`"]

    AUTH["`App authenticates to Identity with private_key_jwt
    App signs with its private client key
    Identity checks the registered public certificate
    todo-backend/app.py and identity/Program.cs`"]

    ISSUE --> TLSFILES
    ISSUE --> SIGNFILES
    ISSUE --> CLIENTFILES
    TLSFILES --> TLSSECRET --> HTTPS
    SIGNFILES --> SIGNSECRET --> TOKENS
    CLIENTFILES --> CLIENTSECRET --> AUTH
    CLIENTFILES -->|Public certificate only; never the private key| PUBLIC
    PUBLIC --> AUTH
```

The diagrams omit demo-user password creation. The unused Identity API-secret
generation and environment delivery have been removed. API scopes, client
certificate authentication and Identity token signing are unchanged.

The session-cookie example is specific to the Flask Todo backend. A different
application must explicitly consume its credential files using its own framework;
deploy and Podman do not infer a file's purpose from the name `session-key`.

## Command line and messages

`./deploy.sh` accepts exactly these forms (backlog 73); each has its own
`--help`:

```text
./deploy.sh validate | prepare | install | init-layout
./deploy.sh uninstall [<component>] [--delete-data]
./deploy.sh init-config <component>
./deploy.sh status [--json]
```

`--verbose` (before or after the command) also shows each host command as a
`+ podman ...` line. `./build-bundle.sh [<component> ...] [--build <n>] [--verbose]` works
the same way. Exit codes: 0 success (also `--help`), 1 failure, 2 usage error.
Usage errors print the command's `Usage:` line and an `ERROR:` line on stderr,
for both commands; abbreviated or repeated options (anywhere on the line) and
the `--` separator are refused.

Messages follow one convention (backlog 74; [review guide](docs/REVIEW_GUIDE.md)):
`[OK] ...` for a completed step and a final `PASS: ...` line on stdout,
`WARNING: ...` and `ERROR: ...` with the next action on stderr. Data such as
the `status` table and `--json` is plain stdout. `init-layout`, `init-config`,
`install` and `uninstall` also write one line when they start and one with the
result to the runtime account's journal, and `prepare-host.sh` does the same
as root; support can read them with:

```sh
journalctl -t <product>
```

These lines name the command, the component and the version of the bundle
that ran it, for example `uninstall app1 (bundle 1.0.0): completed; removed
installed version 1.1.0`, never config or secret values. Without a journal
socket the commands work as before.

## First production installation

**Operator guide:** follow the
[production installation manual](docs/PRODUCTION-INSTALL.md) (backlog 69,
RPM delivery): the administrator installs the tools RPM once, then runs
`sudo <product>-admin <directory>` for every delivery, credentials included;
the runtime account logs in and runs `<product>`
(see [Release RPMs](#release-rpms-backlog-69-phase-1)). It installs as an
existing login account whose home only holds `~/.<product>/<product>.env`;
everything else lives under `/var/lib/<product>`. See
[verification](acceptance/RESULTS.md). This section is the reference behind
the manual.

The administrator command makes the journal persistent (creating
`/var/log/journal` on a fresh OL9 host, so the runtime account can read its
services' logs with `journalctl --user`) and then runs `scripts/prepare-host.sh`
from the tools RPM with the account and port. Never add the account to
`systemd-journal` or `adm` instead.

prepare-host requires `--user` naming an existing non-root account and never
changes its home, shell or login. Under the root-owned `/var/lib/<product>`
(0755) it creates the account's `state/`, `incoming/`, `config/` and
`storage/` (0700), keeps
existing non-overlapping subuid/subgid ranges (adding one only when missing),
enables linger and opens the HTTPS port permanently. It installs the root-owned
drop-in `/etc/systemd/system/user@<uid>.service.d/podman-offline-<product>.conf`
with `XDG_CONFIG_HOME=/var/lib/<product>/config` and
`XDG_DATA_HOME=/var/lib/<product>/storage`. It then reads the running user
manager's environment (`systemctl --user -M <account>@ show-environment`):
a stopped manager is started, one without the two values is restarted, and the
script fails unless the manager finally carries them. A repeat therefore also
completes a run that stopped after writing the drop-in. The Quadlet generator,
every service and boot-time starts use that Podman configuration and storage. A
drop-in with any line prepare-host does not write is refused and kept; the message
names the file, not its contents. A second product for the same account is refused.

fapolicyd can deny one of the account's two systemd units while it starts at
boot (`pattern=ld_so`, `203/EXEC`), and systemd would leave the product down.
The same drop-in therefore has `Restart=on-failure`, and
`user-runtime-dir@<uid>.service.d/podman-offline-<product>.conf` has
`OnFailure=user@<uid>.service` and `After=fapolicyd.service`: the start is
repeated, and where fapolicyd reports when it is ready (`Type=notify`) it waits
instead. The denial stays in the audit log; no rule changes. A lasting failure
that comes quickly ends at systemd's start limit (five starts in ten seconds);
a slower one is repeated until `systemctl stop user@<uid>.service`. If the unit
that removes `/run/user/<uid>` fails after a stop, systemd starts the manager
again.

SELinux stays Enforcing. Storage outside the normal home uses Podman's [troubleshooting guide, point 11](https://github.com/containers/podman/blob/v5.8.2/troubleshooting.md#11-podman-run-fails-with-cannot-open-shared-object-file):
`/var/lib/containers` is mapped to `/var/lib/<product>/storage/containers`.
Unexpected existing equivalences fail instead of being deleted automatically.
Recursive restorecon excludes storage; only the storage directory itself is
restored nonrecursively. Never run recursive or force restorecon on filled storage.

Host preparation is repeated by every administrator command; it does not
close previously opened ports. Below the account's directories, directory/lock creation
and both `restorecon` operations run as the service UID/GID through RPM-provided
`setpriv` (util-linux), with no supplementary groups or capabilities and with
privilege acquisition disabled. Managed directory paths and the CNI lock refuse
symbolic links, wrong object types and objects owned by another account. Existing
regular CNI locks are preserved without replacement or truncation.

If preparation refuses a path or cannot relabel it, inspect the named path before
retrying. There is no automatic root ownership repair or root relabel fallback.
Earlier valid steps can remain after failure; retry after correcting the unsafe
condition. If the service account is suspected compromised, inspect its
directories under `/var/lib/<product>` before rerunning host preparation. This limits host-preparation authority; it is
not recovery from a compromised account.

The release trees under `/var/lib/<product>/releases/` belong to their RPMs:
root-owned, `0755` directories and `0644`/`0755` files, trusted by fapolicyd
through the RPM database, checked with `rpm -V` by the administrator command
and removed only by it. Do not copy, modify or chmod a release tree.

`<product>` runs each release's own `deploy.sh` as the runtime account. Each
install validates the user database home, the bootstrap file and installation
root, the runtime and the user manager's `XDG_CONFIG_HOME`/`XDG_DATA_HOME`,
renders, loads/verifies images, writes component imports/units and calls
`systemctl --user`. It then waits up to 150 s until every app container of
the restarted units is running and, where it has a health check, healthy; an
unhealthy container or the timeout fails the install with the container's
name and state (run `<product>` again after fixing the cause; owners are
retried). The gateway's `PUBLIC_ORIGIN` decides the proxy pod's host name, so
app pods resolve that same HTTPS name internally. Installing help or an app
updates the shared routing/client imports and restarts only their changed
owners (platform for routes, Identity for clients), keeping the other
services and their data.

## Installed component status

From any unpacked component bundle for the product, log in as its runtime account
and run:

```sh
./deploy.sh status
./deploy.sh status --json
```

The command reads `/var/lib/<product>/state/` and lists components in dependency
order, with their completed version, unit name, systemd state and installation
completion. The bundle supplies the code and product identity; its own version,
config defaults and component selection do not override installed state.
Product name and pending operation/component/owners follow the text rows.

A missing completion marker is shown as `incomplete`, with version `-`. If an
upgrade wrote newer metadata before completion, the old completed version stays
visible alongside the recorded target version. A pending attempt also makes its
component `incomplete` when both versions match, including a failed reinstall
while the old service remains active. Config and credentials are never
read; pending work is reported and retained for the normal lifecycle retry.
The only host queries are bounded `systemctl --user is-active` calls. This reports
systemd unit state; application health remains covered by install/acceptance checks.

Exit 0 requires a nonempty installation with every recorded component complete
and active and no pending operation. Empty installations, unfinished work,
non-active units and unavailable user systemd return 1. Usage errors return 2.
No production environment repair or restart is performed.

JSON contains `product`, `components` and `pending` (null or
`{operation, component, owners}`). Each component has `name`, `version` (null
without a completion marker), `recorded_version`, `unit`, `state` and `complete`.
Malformed/foreign-product state is refused with an error; arbitrary subprocess
diagnostics are never emitted as a unit state. See [verification](acceptance/RESULTS.md).

## Upgrade and uninstall

An upgrade is a new delivery: the administrator runs `sudo <product>-admin
<directory>` with the newer release RPMs, then the runtime account runs
`<product>`, which installs every component whose newest installed release is
not yet its completed version, in dependency order. Persistent config and
credentials are reused; nothing is copied from the release defaults again.
The older release stays installed while it is the completed version, and the
next administrator command removes it once the newer one is completed. Identity,
help or an app can be upgraded alone: only its RPM is delivered, and an
unchanged route or client leaves platform and Identity running.

Failed lifecycle commands can be repeated from the same component's installed
release. Run `<product>` again (it resumes the pending component first), or repeat `<product> --uninstall <component>` with
exactly the original `--delete-data` choice. The private
`<state>/pending-operation.json` records the install attempt and unfinished
registration owners, or the scoped uninstall plan, before relevant changes.
An install remains pending even with no owners, until all required work succeeds
and the completed version marker is durably written. Required imports are rebuilt
and owners restart until the existing `is-active` check succeeds. Confirmed owners are
removed from pending work individually; uninstall remains resumable after its
YAML or data has been removed. Config and credentials remain untouched unless
the original uninstall explicitly requested data deletion.

An install record also names the version that last published files. Every
install renders the component, so any bundle that is not a downgrade may finish
it.

Uninstalling a component whose install is unfinished gives that install up. The
uninstall takes over its unfinished registration owners, and `uninstalled/<component>`
names the version that was given up, since it can have changed the data. This is the
way out when a release never starts.

An unfinished operation blocks other component installs/uninstalls and config
initialization, with a message naming the component and command to finish first.
A changed deletion flag, invalid record or symlinked state is refused. Do not
delete/edit the pending file to bypass the check. Run one lifecycle command at a
time; the record is retry metadata, not a concurrency lock or rollback mechanism.
It cannot reconstruct unknown partial operations performed by older installers.
See [retry verification](acceptance/RESULTS.md) for coverage and limits.

A changed help route restarts platform explicitly, without changing platform
version or restarting app services. Back up databases and private persistent
state; none of it belongs to a release tree.

The runtime account uninstalls a component by name:

```sh
myproduct --uninstall <component>
# Destructive option: also delete this component's data/secret volumes and state.
myproduct --uninstall <component> --delete-data
```

The command runs `deploy.sh uninstall` of that component's newest installed
release. Every attempt stops the service and checks that unit and pods are down,
since a reboot can have started it again. `--delete-data` deletes and names every
volume of the component, also one that only an earlier release declared.
`state/pending-operation.json` stays until the last volume is gone; meanwhile only
the same command, with the same `--delete-data` choice, is accepted, and `--remove`
keeps the packages. A completed uninstall that kept the data is never turned into a
deletion: `--delete-data` is then refused while the state directory or a volume of
the component is there.

Every volume name starts with its component's ID, so an ID that is another ID
plus `-` is refused, also when that other component is uninstalled and its
packages are gone. `<product>-admin` checks a new component's name before it
installs any release package: against the packages, and against the uninstalled
components, which `removal_check.py` lists as the runtime account. `deploy.sh
uninstall --delete-data` checks the names again before it changes anything. Both it
and the runtime command drop the variables that select a Podman service or storage
(`PODMAN_VARIABLES`), so a login that points Podman elsewhere
cannot make them query or delete from another storage.

The release's own `deploy.sh uninstall [<component>] [--delete-data]` accepts only the bundle's own
component. The bundle of a component removed from the source catalog still
uninstalls it; keep that earlier bundle until the component is removed.

Choose one of those commands. Default uninstall retains data/config/credentials
for reinstall. It removes only the own service, version marker, route and public
client; only the changed registration owners reload their imports. Network and sibling data/units
are retained. The release RPM stays installed until
`sudo <product>-admin --remove <component>`. Afterwards `<product> <component>`
accepts the uninstalled version and build or a newer one, from the
uninstall record. It accepts an older one only when neither `state/<component>`
nor a `<component>-*` volume is left, as after `--delete-data`; it then writes the
accepted delivery to the record before it creates any data, so an interrupted
installation continues and a still older delivery is refused. A release's own
`deploy.sh install` checks none of this, and a database outside the product is
not seen. Identity cannot be removed while either app remains; help
does not block it. Platform cannot be removed while Identity, apps or help remain.
After removing dependents, uninstall Identity and platform from their own bundles.

Podman Secret contents also remain in named volumes after down/stop; removed
Secret keys can remain there. The private home/storage restricts host access.
Explicit own-data deletion removes those volumes too. Never enable KubeDownForce:
it can delete database volumes. At final host removal, an administrator uninstalls
all components, removes their release RPMs with `--remove`, then the tools RPM (not
supported yet: its erase guard refuses it) and the `/var/lib/<product>` tree, the `user@<uid>.service.d/podman-offline-<product>.conf`
and `user-runtime-dir@<uid>.service.d/podman-offline-<product>.conf` drop-ins and the account's `~/.<product>/` directory, disables linger with
`loginctl disable-linger <user>` when nothing else needs it, and removes the
storage fcontext equivalence with
`semanage fcontext -d /var/lib/<product>/storage/containers`. The login account
itself is the organisation's and is kept. These are destructive operator
choices, not bundle install steps.

fapolicyd 1.4.x remembers each process in the cache slot PID modulo
`subj_cache_size`. If another active process has the same slot, a process can be
evicted while it starts, and rule `deny_audit perm=any pattern=ld_so : all` then
denies it, for example systemd's launch of Podman (`203/EXEC`,
`subj_trust=unknown`). A larger cache can make that rarer but does not exclude it
once PIDs exceed the cache size, as they can on a server that has run for a while.
fapolicyd 2.0.1 normally lets the other process wait instead and had no such denial
in the same test
([results](acceptance/RESULTS.md#subject-cache-collisions-backlog-96)); it is not
required. Set `subj_cache_size = 16381` in
`/etc/fapolicyd/fapolicyd.conf` and `systemctl restart fapolicyd` before
installing; `prepare-host.sh` warns when it is smaller. This tunes the cache
only and does not change any rule. With 4099 the lab showed six early
evictions per acceptance run (`fapolicyd-cli --check-status`). In the two
denials of a health check in the lab, one check was missed and a later one ran. A
denial during an installation, an upgrade or a recovery can leave a service down;
that was not tested. Keep the audit and journal evidence and follow "If a command
stops" in the [operator manual](docs/PRODUCTION-INSTALL.md#if-a-command-stops).

Rootless is the only production mode. On the OL9.8 lab, rootful crun fails with
fapolicyd rule 5 while loading libraries after its detached-mount clone; see
[Red Hat's symptom](https://access.redhat.com/solutions/7072618).
With allow_filesystem_mark=0, rootless container namespaces are outside fapolicyd's
observation, not approved by it. SELinux remains Enforcing. Host systemd health
launchers still need clean audit evidence; no security rules are weakened.

## Health checks and acceptance

Every ordinary container has one exec liveness probe: initial delay 10 seconds,
period 10, timeout 5, six failures (0.4.10; previously 90/30/5/3). A container
is usually healthy about 10 seconds after a start, still has about 70 seconds
to finish starting before it is restarted, and a hung container is restarted
after about 90 seconds. Status is starting until the first check succeeds after
each restart. PostgreSQL uses pg_isready, identity checks its local /health
via Bash /dev/tcp, backend uses Python against local /livez, frontend/help use
local wget and proxy uses wget against its own HTTPS /livez. No probe depends on
another pod. Backend /api/health checks the database only for e2e/control.

As the runtime account, with the product's Podman settings:

```sh
export XDG_CONFIG_HOME=/var/lib/myproduct/config XDG_DATA_HOME=/var/lib/myproduct/storage
podman ps
podman inspect --format '{{.State.Health.Status}}' app1-todo-backend
podman healthcheck run app1-todo-backend
/usr/lib/systemd/user-generators/podman-user-generator --dryrun
```

systemctl is-active is not an individual container health check. Linger must
keep the rootless timer/user instance alive. Local
[unit tests](tests/README.md) need no Podman; the
[acceptance harness](acceptance/README.md) tests clean dev-to-offline-prod snapshots,
registry-only downloads, HTTPS, crash/hang recovery, reboot and upgrades.
Previous monolithic run-23 passed on 2277a71; component acceptance results must
be recorded separately and old evidence is never changed.

## Adding an app

Follow the add/remove examples in [components and the catalog](docs/COMPONENTS.md):
a component directory plus a `bundles.yaml` entry, with no Python or shell
changes. For a new demo-style app also consider:

| Need | Files and changes |
| --- | --- |
| Image | A full registry tag in the manifest (optionally with variables from `config/images.yaml`), or `apps/<app>/Containerfile` for a local `localhost/demo-<app>` demo image. |
| Config | `components/<id>/config.defaults.yaml` for initialization and dev. Operators explicitly edit existing prod config; never overwrite credentials. |
| Pod/health | Prefixed Pod/Secret/PVC/ConfigMap names, Never pull policy, Always restart and the agreed exec liveness timings. |
| Database | Own PostgreSQL pod/PVC/password; do not reuse another app's cluster/password. |
| Settings | One `config.defaults.yaml`: settings and `SECRET_FILES` at the top, each container's variables under `ENVIRONMENT`, files with secrets under `MOUNTS` ([checklist](docs/COMPONENTS.md#converting-a-service)). |
| Proxy/OIDC | `route.conf` and `client.yaml` in the component; the catalog derives the rest. |
| API secret | The API declares the secret in `SECRET_FILES`; both sides name it as `@@secret:<id>/<key>@@` ([API secrets](docs/COMPONENTS.md#api-secrets)). |
| Credentials | Prepare them yourself, or extend the demo provisioning script deliberately. |
| E2E | Extend dev/smoke-test.py and acceptance/markers.py with new app/isolation/persistence checks. |
| Docs | Update overview, tests/README and acceptance/README. |


## App1 database init container

App1's `app1-postgres` is a separate pod, declared in `40-postgres.yaml` before
`app1-todo` in `60-todo.yaml`. Both dev's combined kube YAML and production's
component YAML retain this order. PostgreSQL starts independently; the Todo
pod's init container never waits for a regular container in its own pod.

`prepare-database` runs `python /app/schema.py` from the same versioned backend
image. It connects to the configured database using the same mounted
`app1-database-password` Secret as PostgreSQL and the backend, then executes
`CREATE TABLE IF NOT EXISTS todos`. It mounts no client signing/session files.
Connection attempts have a two-second timeout, availability retries stop after
60 seconds, SQL/lock waits are limited to five seconds, and the init process has
a hard 75-second limit. Failures exit nonzero with a sanitized diagnostic.

Podman must complete init successfully before starting the Todo backend/frontend.
The pod annotation selects init type `always`, so a pod start reruns the
idempotent preparation. App1's backend uses `TODO_SCHEMA_MODE=external`: it
checks the required table and columns and refuses startup if they are missing;
it does not create them as a substitute for init. Repeating init preserves
existing rows, IDs, database volumes and credential bytes. After fixing a failed
database/credential setup, retry the same dev or bundle install command.

App2 still creates its own Todo table from backend startup. Both apps use
`localhost/demo-todo-backend:0.2.2`; rebuild it on the build machine with
`dev/build-images.sh`. Existing manifest discovery includes it once in each
app's release (`images/`), covering both app1 init and backend. No packages or images
are fetched on the target. Other images, component dependencies, data ownership
and platform/Identity services are unchanged. See
[init verification](acceptance/RESULTS.md) for local evidence and pending lab checks.

## PostgreSQL configuration and credentials

Host, port, user and database name are ordinary component configuration. The
password is generated once by `generate: [password]` on its `SECRET_FILES` source
and retained as persistent secret state. That same declaration delivers it as
a Kubernetes Secret. PostgreSQL uses
that Secret for first initialization, and its client uses the same password.
Applications requiring a complete connection string write it as an
`ENVIRONMENT` line, as Identity demonstrates; a file with the password (SQL, for
example) is a `MOUNTS` file.

Each database-owning component has `DB_HOST`, `DB_PORT`, `DB_USER` and `DB_NAME`
in its `config.defaults.yaml`. The port must be quoted text containing an integer
from 1 through 65535. A top-level dev `DB_PORT` override applies to all database
components; help can carry that unused value without requiring a database. Server `POSTGRES_USER`, `POSTGRES_DB` and `PGPORT`, and client
`DB_*` environment values use whole-value placeholders; password placeholders are confined to `ENVIRONMENT` and `MOUNTS`. Complete connection
strings appear only as base64 Secret data in the existing private install YAML.

| Owner | DB host | User / database | Persistent password below component directory | Secret / key | PostgreSQL volume | Client |
| --- | --- | --- | --- | --- | --- | --- |
| identity | identity-postgres | identity / identity | credentials/identity-db/password | identity-database-password / password | identity-data | Identity |
| app1 | app1-postgres | todo / todo | credentials/database/password | app1-database-password / password | app1-data | app1 Todo backend |
| app2 | app2-postgres | todo / todo | credentials/database/password | app2-database-password / password | app2-data | app2 Todo backend |

The component directory is `/var/lib/myproduct/state/<component>` in production and
`build/dev/<component>` in dev. DB settings belong to each component's own defaults.
The table documents default identities; manifests/config remain the source of
truth. The two Todo users have the same name in **different clusters** and have
independently generated credentials.

Identity's `ENVIRONMENT` line `ConnectionStrings__Default` (in its
`config.defaults.yaml`, backlog 77) composes the retained password and ordinary
`DB_*` config into the connection string. The container receives it through the
platform's generated Secret and uses only that complete environment value,
matching unmodified .NET images. `--database-check` connects with the same value and emits
only pass/fail diagnostics (exit 0/2/3; missing/invalid config exits 1).
The former in-image `DatabaseEnvironment.cs` builder is removed in Identity 0.2.2.
Upgrading an existing Identity needs no config change: the connection string
comes with the release, and the operator's `config.yaml` keeps only the `DB_*`
settings and the password source.

The Todo examples keep an alternative application interface: `database.py` reads
the same `DB_*` values and mounted Secret file, and passes separate keyword
parameters to `psycopg`. It does not use .NET connection-string syntax. Dev and
production use the same images, secret keys, parameter validation and startup code.

For the file-based Python clients, password files must contain nonempty UTF-8 text. Like the PostgreSQL image’s
[`file_env`](https://github.com/docker-library/postgres/blob/master/17/bookworm/docker-entrypoint.sh)
shell command substitution, clients remove **only trailing LF bytes**;
spaces, tabs, dollar signs, semicolons, quotes and equals signs are preserved.
Embedded LF, CR (including CRLF) and NUL are rejected because initdb's password-file
interface cannot safely represent multiline credentials consistently. Existing
files are never rewritten to normalize them. `ENVIRONMENT` and `MOUNTS` instead reject semicolons, quotes, control characters and
leading/trailing whitespace in substituted values; generated passwords satisfy
this rule. Psycopg receives keyword arguments and retains its broader input support. Passwords are not restricted to the
new generator's alphanumeric alphabet.

Before component rendering or secret generation, deploy derives the server's
password Secret and database PVC from its manifest. If the file exists, it must
be valid and is retained byte-for-byte. If it is missing, `podman volume exists`
must explicitly report absence before generation is allowed. An existing volume
is conservatively treated as retained database state, even if empty or there is
no installed marker. Podman failures stop the operation. The error names the file
and volume and tells the operator to restore the password from backup, or to ask the
supplier. No volume is deleted, inspected for reinitialization,
or repaired automatically. Dev preparation now needs access to its rootless Podman
volume store when a DB password is missing; `dev/dev.sh up` performs this preflight
before creating certificate state, and `./deploy.sh prepare` performs it before
config output or any generated secrets. Ordinary YAML rendering has no Podman lookup.

PostgreSQL does not update an existing user's password when its Secret file changes.
Client startup verifies authentication with an actual connection. Npgsql reports
SQLSTATE 28P01 for wrong passwords. Psycopg/libpq can omit SQLSTATE during
handshake failure; its private PostgreSQL FATAL password-authentication reply is
classified without printing it. DNS/network failures do not match that reply. Mismatches fail
with a sanitized authentication error; no `ALTER ROLE`, privilege changes or automatic
recovery occurs. Back up and restore the database volume **and** its password file
together. A lost password cannot be replaced with a fresh random password for an
existing database.

### Historical database-password upgrade

The 0.2.0-to-0.2.1 manual database-config upgrade applies only to the former core
layout. Its original instructions and evidence are retained at
[commit 511099e](https://github.com/gunstein/podman_offline/tree/511099e7e056d0d18c4ade95067c30a54c48bec4).
These are historical instructions, not a migration procedure for the current
layout. The current release contains no migration or old-layout refusal scan;
no existing installations require such an upgrade. Historical reports and
fixtures retain their original names and results.

Credentials in the runtime environment are sensitive: do not dump environment,
full inspect objects or connection strings during diagnosis. Administrators and
people with container runtime access can access that state. Acceptance emits only
bounded pass/fail observations and authentication classification, with private input
kept out of argv and evidence.

Password rotation is a separate future task. For each row above it must coordinate
the database user's password, persistent password file and running clients. Session
keys, demo-user passwords, OIDC keys and certificates have different lifecycles.
This release implements no rotation command, dual credentials or rollback framework.

### Certificate issuance settings

`dev/generate-certificates.sh` accepts `--ca-subject '/CN=Organisation CA'`,
`--ca-days 3650` and `--cert-days 365` before its component arguments. All modes
share CA creation and validate settings before writes. Existing credentials and
CAs are retained; changed settings apply only to new material. Use a separate
`--root` per environment and protect/back up `PKI/private/ca.key` (0600).
See [CA configuration and retention](docs/PFX-CREDENTIALS.md#ca-subject-and-certificate-lifetimes-backlog-45a).

Platform tests without demo source: `python3 -B tests/run.py platform --isolate`.
Use `demo` or `all` for the other groups; see [offline test instructions](tests/README.md).
