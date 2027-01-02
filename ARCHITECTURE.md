# Deployment architecture

Use the root `./deploy.sh prepare|install|uninstall` and `./deploy.sh init-config
<component>` commands. The wrapper changes to its own directory and executes
`python3 -B -m deployment`, so callers need not enter a release directory and
trusted code creates no `.pyc`/`__pycache__`. `./build-bundle.sh` is the stable
build entrypoint and also uses `-B`.

## Modules

| Module | Responsibility |
| --- | --- |
| `deployment/__main__.py` | Minimal CLI delegation |
| `deployment/cli.py` | argparse subcommands, exit codes, concise errors and the journal audit lines |
| `deployment/arguments.py` | argparse conventions shared with `bundle.py`: `Usage:`/`ERROR:`, exit codes, repeated flags and `--` refused |
| `deployment/output.py` | Operator message convention: standard-library logging to stdout/stderr, `--verbose`, journal audit trail |
| `deployment/status.py` | Read-only installed marker/descriptor/pending report, dependency ordering and bounded user-unit state queries; text/JSON output and status exit code, without config or credential reads |
| `deployment/common.py` | Release paths, the account's identity home, production path slots, name rules, shared constants and DeployError |
| `deployment/layout.py` | Production paths outside the login home (backlog 64): reads the bootstrap file `~/.<product>/<product>.env` as data, validates the root-owned `/var/lib/<product>` and the account's `state/`, `config/`, `storage/`, assigns `common.STATE`/`QUADLET_DIR`/`FILES_DIR` and checks the user manager's `XDG_*` |
| `deployment/catalog.py` | Read and validate the component model: catalog, compiled bundle descriptor and installed metadata; dependency order, role owners, the product name (`product_name`, `unit_name`) and per-component paths (`component_paths`) |
| `deployment/render.py` | Config/YAML loading and validation, generated-secret helpers, file groups, manifests, images and import archives |
| `deployment/templates.py` | Shared single-pass substitution for ConfigMap data, Secret recipes and internally resolved Quadlet names, scoped input policies and private composition from loaded file Secrets; no writes or host commands |
| `deployment/health.py` | Waits after each restart until the unit's app containers run and are healthy (podman inspect state only) |
| `deployment/registrations.py` | Public route and client registrations (staging, comparison, writing) and the pending-operation record (retry state); used by install and uninstall, imports neither |
| `deployment/deploy.py` | Initialization, DB/host checks, dependency/version checks, Quadlet/systemd and component lifecycle |
| `tools/admin.py`, `tools/runtime.py`, `rpms.py` | Backlog 69 RPM delivery: `rpms.py` wraps each release `./build-bundle.sh` assembled as an unsigned release RPM named with its content ID, builds the tools RPM and writes `dist/delivery/` (backlog 95.3); `<product>-admin` (root) preflights the host, installs the delivered RPMs with dnf, prepares the host with `prepare-host.sh` removes releases the runtime account no longer needs and, with `--remove`, all releases of an uninstalled component (`tools/removal_check.py` checks that as the account); `<product>` (runtime account) installs the newest release of each component through its own `deploy.sh`, and removes one with `--uninstall`. |
| `scripts/prepare-host.sh` | Explicit root host setup for an existing login account (`--user`): root-owned `/var/lib/<product>`, the account's `state/`/`config/`/`storage/`, subordinate IDs, SELinux equivalence, linger, port and the `user@<uid>` drop-in with `XDG_CONFIG_HOME`/`XDG_DATA_HOME`; drops to the account's UID/GID without groups/capabilities before descendant directory/lock preparation and relabeling. Its embedded Python helper (a here-document, because fapolicyd denies reading untrusted Python files before trust) uses directory descriptors and exclusive lock creation; it does not inspect application data. |

`common.ROOT` is the directory above the package, both in source and unpacked
bundles. `common.HOME` follows the account's user-database home and is used only
for identity checks and the bootstrap file. `common.STATE`, `QUADLET_DIR` and
`FILES_DIR` are unset (`None`) until `layout.select()` assigns them for a
production command; source dev and bundle building never assign them. There
are no lifecycle actions during package import. `deploy.sh init-layout` is an explicit runtime-account
operation before selection: identity and the prepared root are validated, then
`layout.initialize` exclusively creates the private bootstrap (or validates and
retains it). It never selects paths, initializes config or queries systemd.
 Modules share these explicit
paths without circular imports or a dependency framework.

In source dev, `deploy.dev_settings()` walks the catalog in dependency order,
refuses the gateway's public keys in another component's defaults, and calls
`render.component_defaults(dev=True)`: `render.merged_defaults` reads the
component defaults (`merge_config`) and applies `config/dev.yaml` over them
(`render.dev_layer`), then the gateway's public values are added.
Validate, prepare and demo credential preflight use this same flow. Bundle guards
inspect each layer separately to protect private sources even when a later map
replaces them; they do not construct a second effective config. Production
`init-config` merges only defaults and owner values; later operations read the
persistent config, and `catalog.operator_config` adds a setting or file-group
ID it lacks from the release defaults (nothing is written). Neither dev layer ships in bundles.

Rendering is split so validation visibly precedes side effects (0.4.10).
`registrations.registration_stage()` reads and validates routes and client
registrations into a temporary directory and writes nothing else. Install runs
it before steps 1–4 below; dev `prepare` runs steps 1–2 for every component
(`deploy.check_dev_declarations`), then compares the live pods with the
previous `build/install.yaml` (`dev_state.check`, backlog 100: one read-only
`podman pod ps`; a lost or unusable file with pods on the product network, a
pod no longer prepared or on another network, or a live pod with a new name
that the previous file does not list stops it), then step 3 for every
component, checks the portable component files again (the host queries take
time, backlog 93.1), then step 4, the staging, its first write and step 5.

1. `render.effective_config()` adds the derived `PUBLIC_HOSTNAME`, the client
   settings and the `ENVIRONMENT`/`MOUNTS` recipes to a config that is already
   validated. `render.validate_component_config()` runs once, where the
   config is assembled: `render.resolved_defaults()` in dev (through
   `render.component_defaults()`) and `init-config` (which keeps the
   unresolved `render.merged_defaults()` text to write), and
   `deploy.install_checks()` for install and a bundle's `validate` (before
   the user-manager query). `render.effective_documents()` checks the
   component files again (they may have gone since) and the added recipes.
2. `render.effective_documents()` returns the manifests as they will be
   installed, with whole-value placeholders replaced and public ConfigMap `data`
   composed by the shared substitution callback, and checks everything decidable from
   declarations: resource kinds, Pod field placement, names after substitution,
   pull policy, mounts, duplicates and the links to config and imported registration volumes. It
   writes nothing.
3. `deploy.database_preflight()` reads those documents, so Podman is asked
   about the configured volume. In production install it is the first Podman
   query when a database check is needed (the user-manager environment is
   checked earlier); dev `prepare` lists the pods before it.
4. `deploy.check_selected_keys()` checks the Secret keys the Pods select,
   from declarations (the `MOUNTS` line first).
5. `render.materialize()` then checks the component's own files and the
   selected Secret keys again (both depend on files that can change after
   step 4, also by the operation itself: `registrations.api_updates` can
   generate a source whose keys were unknown), creates allowed missing
   secrets, reads the file
   groups, composes the `ENVIRONMENT`/`MOUNTS` Secrets using those loaded file bytes (checks that
   need file bytes run here), and returns the documents and
   import volumes. The caller serializes the documents once. Dev `prepare`
   serializes all components after the cross-component link check; by then
   it has rewritten `build/dev/<component>/config.yaml`, removed the earlier
   dev registrations and may have generated credentials, but it has not yet
   written import archives, the new registrations or `build/install.yaml`,
   so a failure leaves the earlier archives and `install.yaml` unchanged and
   the next successful `prepare` restores the rest. Install serializes in
   `deploy.materialize_component_manifests()`, after credentials may have
   been generated and before the images are loaded, the pending record, installed
   metadata, registrations and the component's YAML and Quadlet.

Install and dev `prepare` call `deploy.validate_component()` (step 2 plus the
PostgreSQL layout, from declarations only), then `deploy.database_preflight()`
and `deploy.check_selected_keys()`, before any generation.
The Quadlet templates are not part of `validate_component()`: each lifecycle
function calls `check_quadlet_templates()` once per component (install in
`install_checks()`, before the user-manager query). Install renders both
templates again for the files it writes, before secret generation (the
network in `install_preconditions()`, the unit in `apply_component_install()`).
`./deploy.sh validate` (`deployment/validation.py`) runs `validate_component()`,
the same staging and, in a bundle, `install_checks()` and
`install_preconditions()` (shared network, image archive, image names), but no
volume query: it writes nothing and runs no host command. It reports the first
finding per component. Its only earlier-than-lifecycle checks are declared file
sources by existence and type and the database password declaration; each is
commented with where install or prepare does the same. A new declaration check
belongs in `validate_component()`, `install_checks()` or
`install_preconditions()`, never inline in `apply_component_install()`. Install also checks the image
archive and that every image is fully qualified before step 5. General secret
generation never performs database volume checks.

Only `Pod`, `ConfigMap`, `PersistentVolumeClaim` and `Secret` documents are
supported. `render.pod_specs()` is the one traversal of pod specs and refuses
every other kind first, so a `Deployment` cannot pass some lifecycle checks and
skip others ([components](docs/COMPONENTS.md#manifest-resource-kinds)).

## Declared component model (0.4.9)

The component model is data. `bundles.yaml` (the catalog) names the gateway
and identity and lists the component IDs; `catalog.derive_entries()` derives
the dependencies and the normalized `public_from`
contract and route/client/API roles from those names and each component's
files (backlog 77); [docs/COMPONENTS.md](docs/COMPONENTS.md) is the schema
reference. `catalog.py` is the single reader and validator:

1. `load_catalog()` checks IDs, the list form, each component's directory
   (inside the checkout, before its files are read), role files, derived
   dependencies, cycles and role owners; dev uses these entries in dependency
   order. It checks every listed component's `component.yaml` structure.
   A production build calls `source_descriptors()` for the selected
   components. It resolves versions for those components and their direct
   dependencies, then compiles one descriptor per selected component
   with its effective version and dependency ranges.
2. `bundle.py` writes that descriptor as the bundle's `bundle.yaml`;
   `load_bundle_descriptor()` reads it on the target.
3. `deploy.write_installed_metadata()` records it as `metadata/<id>.json`;
   `load_installed_metadata()`, `installed_components()` and `dependents()` read
   it back strictly. A completion marker without metadata is an error.

Decisions read only these descriptors: `check_not_downgrade()` (every install
renders; an older version is refused), `check_dependencies_installed()` /
`check_dependents()` (version ranges), `catalog.operator_config()`
(`public_from`: `PUBLIC_ORIGIN`/`HTTPS_PORT` read from the gateway's
`config.yaml`), `role_owners()` (who accepts routes
and clients), `registration_stage()` (which registrations exist and which owner
imports them) and `restart_order()` (reverse dependency order). No module names
a demo component. The demo's certificate and user provisioning is the explicit
`dev/demo-credentials.sh` / `dev/generate-certificates.sh`, which product bundles do not contain.

## Lifecycle

`install_components()` validates before any write. `service_user()` checks
the account and selects the installation root once; the release descriptor
(`bundle_descriptor()`) is read once and passed on. `install_checks()` then
checks both Quadlet templates, the installed metadata plus this descriptor as
one set of known components (conflicting owners refused), pending conflicts,
dependency and dependent ranges and the declared `public_from` settings.
`production_environment(root)` then checks the runtime and queries the
systemd user-manager environment for that root. Install stages and validates
registrations in a temporary directory (`registration_stage`), and only then
checks the effective manifests (`validate_component`), the DB state
(`database_preflight`, before image loading and secret generation) and the
selected Secret keys (`check_selected_keys`). Install handles one component:
its effective config and documents go directly to
`apply_component_install()` and its steps (backlog 93.3); collections remain
only where several components are real (installed descriptors, registration
owners, changed owners, pending work, restart order).

The incoming release is authoritative for its own registrations: staging never
copies the selected component's installed route or client, and a role the
release no longer declares becomes a removal. Absence for any other component
never means removal.

`apply_component_install()` then reads as explicit steps:

1. Check the existing shared network, the image archive and that every image
   is fully qualified, render the unit's `.kube` template (as the network
   template, before generation, so a template changed after
   `install_checks()` stops the install before any write), then materialize the validated manifests once
   (`render.materialize`: generate missing secrets, return the documents) and
   serialize them to YAML (`materialize_component_manifests`).
2. Load this bundle's archive and verify every image of the validated
   documents.
3. Persist the install attempt with `begin_install()`, then write the installed
   metadata, so registrations name a known component.
4. Record unfinished registration owners, including owners of removed
   registrations, then write or delete public registrations.
5. Write the rendered YAML, its import archives, Quadlets and changed owner
   imports.
6. Reload systemd, restart the component and then changed owners
   (`restart_order`), check `is-active` and acknowledge each owner.
7. Write the completed version marker, then clear the pending install record.

The pending record remains even when no registration owners need work. Owner
acknowledgement only removes owners; it never closes the install attempt. Thus a
failed same-version reinstall remains incomplete in `status` while the previous
completed version stays available. A retry renders again like every install.

The sequence describes the established behavior, including secret materialization
before image loading and possible persistent file changes before a service
failure. It is not rollback or permission to move safety checks earlier/later.
Image failures leave deployed registrations/services untouched. Route changes
restart the route owner and client changes the client owner; unchanged
registrations with no pending work restart no owner. Sibling apps remain
running.

Because owners are saved before a removed registration disappears, a retry in
a new process still rebuilds their imports and restarts them.
`restart_service()` and `acknowledge_owner()` are shared by install and
uninstall.

Uninstall records its validated own volume inventory, deletion choice, stop
checkpoint and unfinished owners (`uninstall_plan()`) before destructive work. It can resume after
YAML, markers or data are gone. The private `pending-operation.json` persists
across process runs; conflicts are refused rather than guessed away. See
[retry safety](acceptance/RESULTS.md). Run one lifecycle command at a time.

Source dev preparation uses the same defaults, registration indexes and renderer
against `build/dev/<component>`. There is no standalone mode: `prepare` needs
`components/` and `bundles.yaml`, `install` an unpacked component bundle.

## Sequence diagrams

The Mermaid diagrams below are maintained directly with the architecture.

### `./deploy.sh install` from an unpacked bundle

Declaration checks precede the read-only systemd user-manager environment query.
Staging and effective-manifest validation precede database Podman queries and
secret generation. After image verification, `pending-operation.json` is saved
before installed metadata or service files change and retained through restarts
and the completion-marker write.

```mermaid
sequenceDiagram
    autonumber
    actor Op as Operator
    participant CLI as cli.main
    participant D as deploy.install_components
    participant C as catalog
    participant R as render.py
    participant G as registrations.py
    participant P as deploy.apply_component_install
    participant H as Podman / systemd
    participant S as Installation root

    Op->>CLI: ./deploy.sh install
    CLI->>D: install()
    D->>S: service_user: account checks, select the installation root (once)
    D->>C: load_bundle_descriptor (bundle.yaml, once)
    Note over D: install_checks (no writes, no host commands)
    D->>C: load_installed_metadata, environment_descriptor
    D->>D: check_quadlet_templates (.kube, .network)
    D->>G: check_pending (pending-operation.json)
    D->>C: check_same_product, check_id_prefixes, check_owners
    D->>C: installed_version / dependents
    Note over D: check_dependencies_installed, check_dependents
    D->>C: operator_config: load_config, gateway's public settings,<br/>release defaults
    Note over D: check_not_downgrade
    D->>R: validate_component_config
    D->>H: production_environment(root): check user-manager environment (read-only)
    D->>G: registration_stage (temp dir): imports, updates, removals
    D->>R: effective_config, effective_documents
    Note over R: kinds, placeholders, names, pull policy,<br/>mounts, duplicates, links - no writes
    D->>H: database_preflight: podman volume exists (configured name)
    D->>D: check_selected_keys (MOUNTS first, then manifest keys)
    D->>P: apply_component_install (descriptor, effective config, documents)
    P->>S: install_preconditions: shared network, image archive, find_images
    P->>S: render the unit's .kube template (before generation)
    P->>R: materialize: recheck files and Secret keys, generate missing secrets,<br/>read files, return documents
    P->>P: materialize_component_manifests: serialize the YAML
    P->>H: podman pull oci:images:name (each image)
    P->>G: begin_install: persist pending attempt, even without owners
    P->>S: write metadata/ID.json
    P->>G: apply_registration_updates: save_pending,<br/>then write/delete routes/ and clients/
    P->>S: write rendered YAML, import archives, rendered .kube, owner imports
    P->>H: daemon-reload, restart component then owners (restart_order),<br/>each waiting for healthy containers (health.py)
    P->>G: acknowledge_owner for each owner, retain pending attempt
    P->>S: write installed/ID (completion)
    P->>G: clear_pending after durable completion marker
```

### `./build-bundle.sh` in the source checkout

For each required version, `catalog.source_descriptors()` uses
`--version <component>=<version>` when given. Otherwise it reads the
`version` in its `components/<id>/component.yaml` (`render.component_version`,
backlog 99), validates it (`X.Y.Z` or `X.Y.Z-<label>.<n>`) and compiles dependency
ranges into bundle metadata. `bundle.build()` adds the build number
(`--build`, 1 when omitted) to every descriptor and writes `<component>_version.txt` with
`<version>.<git hash>` and the build time; the delivery identity is component,
version and build (backlog 88). `build_release()` adds the content ID
(`rpms.bundle_content`) last: version and build order releases, and the content
ID tells two of the same version and build apart. Installed metadata keeps this version independently
of the source files. Component names as arguments
(`./build-bundle.sh app1`) build only those releases after the same catalog
validation. Every release is delivered as an RPM (backlog 95.3):
`dist/rpm/` holds the RPMs this checkout has built, and no build needs an earlier
one; `dist/delivery/` holds exactly this run's RPMs, removed at the start of a run. Without `bundles.yaml`,
`bundle.build()` refuses to build; without `rpmbuild` or `skopeo`, or
without `podman` for a `localhost/` image, it stops before any pull. `builder/Containerfile`
has the tools for a [build in a container](README.md#build-in-a-container). `./build-bundle.sh --tools` builds only the tools RPM.

```mermaid
sequenceDiagram
    autonumber
    actor Dev as Developer
    participant B as bundle.build
    participant C as catalog
    participant R as render.py
    participant G as generated_secret_guard
    participant BR as bundle.build_release
    participant H as Podman
    participant P as rpms
    participant FS as build/ and dist/

    Dev->>B: ./build-bundle.sh [--build <n>]
    B->>FS: remove dist/delivery/
    B->>P: require_command (rpmbuild, skopeo)
    B->>C: source_descriptors (bundles.yaml, role files; versions of the built components and their direct dependencies)
    C-->>B: the built components' descriptors in dependency order
    B->>R: manifest_images (the built components only)
    B->>G: guard every catalog component's secrets
    B->>FS: private stage build/bundle/run-*, removed afterwards
    loop each descriptor
        B->>BR: build_release(descriptor, git hash, build time)
        BR->>FS: copy deploy.sh, deployment/, own component, scripts, quadlet
        BR->>FS: write VERSION and <component>_version.txt
        BR->>FS: skopeo copy (each registry image) into images/
        BR->>H: podman push (each localhost/ image) into images/
        BR->>P: bundle_content: the content ID of all files (without the build time),<br/>the descriptor with its ranges and the image IDs
        BR->>FS: write bundle.yaml (compiled descriptor with the content ID), name the release
        BR-->>B: release, its descriptor
        B->>P: release_rpm(release, descriptor)
        P->>P: check bundle.yaml and file types
        P->>FS: rpmbuild in a private directory, move the finished RPM into dist/rpm/
    end
    B->>P: tools_rpm, then write_delivery
    P->>FS: reuse the tools RPM with the same files; refuse other files under its version
    P->>FS: dist/delivery/ with exactly this run's RPMs
```

## Persistent state and trust

Component config and `credentials/`, imported archives, registration directories,
installed metadata and markers and retry metadata belong to `/var/lib/<product>/state`;
Quadlets to `config/` and Podman data to `storage/` beside it (backlog 64). Shared CA/network ownership is unchanged. Release code, defaults, manifests
and images are disposable; production never writes release defaults into
existing config or credentials, and uses them only for names the config lacks
(`catalog.operator_config`).

Each release ships the complete `deployment/` package and only its own
resources/images. Bytecode and private state, including aliases to
declared secrets/credential files, stay out of releases.

Each release reaches the target as an RPM (backlog 69, phase 1 unsigned) that
installs the bundle unchanged at
`/var/lib/<product>/releases/<product>-<component>-<version>-<build>-<content ID>`;
all of it is the package name, so builds install side by side, and
they are ordered by version, then build (RPM Version with `~` for a
prerelease, RPM Release the build). The RPM database
owns the tree: fapolicyd trusts its files through `rpmdb`, `rpm -V` detects a
changed file, and the package's only scriptlet is an erase guard that refuses
removal unless the administrator command has just authorized exactly that
package. The administrator command decides on a root-only copy of the
delivered RPMs (newest per component, never older than installed, one content
per build), installs them in one offline dnf transaction, runs each newest
release once as the runtime account (trust check) and removes a release only
once a newer one of its component is completed (`deploy.sh status --json` as
the account). Phase 2 adds signatures checked against the product's own key.

Normal deploy commands run as the service user against read-only release inputs.
Config/credentials and lifecycle pending records remain owned by deploy. An
older release survives the upgrade until the runtime account has completed the
newer one.

No migration code or old-layout fallback is added before the first real customer
installation; current lab installations may be discarded. Incompatible changes
after that milestone must provide migration preserving customer data/credentials.
Verification: the `--rpm-manual` scenario and the fixed matrix, which installs
every release with the administrator command; see [results](acceptance/RESULTS.md).

## Production paths outside the login home (backlog 64)

Production runs rootless as an existing login account whose name, UID and home
need not match the product. Its home holds only the bootstrap file
`~/.<product>/<product>.env`; every other product file is under the
root-owned installation root `/var/lib/<product>` (0755):

| Path | Owner | Holds |
| --- | --- | --- |
| `releases/` | root | one RPM-installed tree per release (`rpms.py`) |
| `incoming/` | account, 0700 | credentials delivered by `<product>-admin <directory>` or `scp`, until `<product>` moves them to `state/` |
| `state/` (`common.STATE`) | account, 0700 | config, credentials, import archives, metadata, markers, registrations, `pending-operation.json` |
| `config/` | account, 0700 | `XDG_CONFIG_HOME`: `containers/systemd/` Quadlets (`common.QUADLET_DIR`), CNI lock |
| `storage/` | account, 0700 | `XDG_DATA_HOME`: Podman graphroot `containers/storage`, volumes, caches |

`deploy.service_user()` is the single entry for production commands
(init-config, validate, install, uninstall). It refuses root,
a `HOME` other than the registered home and the source checkout, then calls
`layout.select(product)` with the release descriptor's product:

1. `read_bootstrap()` opens the file with `O_NOFOLLOW`; the directory must be the
   account's with mode 0700, the file a single-link regular 0600 file of at
   most 64 KiB. Lines are `KEY=VALUE`, comments and blank lines; one pair of
   surrounding quotes is removed; nothing is expanded or executed. Only
   `INSTALL_ROOT` is supported and required once; unknown keys (application
   settings) are ignored, never logged, exported or forwarded. Errors name the
   line and key, never a value.
2. `install_root()` accepts exactly `/var/lib/<product>`.
3. `check_root()` requires the root and every ancestor to be root-owned
   directories without group/other write or ACLs, and `state/`, `config/` and
   `storage/` to be the account's 0700 directories without ACLs.
4. `check_home_unused()` refuses product Quadlets left in the login home: no
   second installation is silently created and nothing is migrated.
5. The common paths are assigned and the deploy process exports
   `XDG_CONFIG_HOME`/`XDG_DATA_HOME` to its own children (Podman) only.

Validate stops there (no host command). Lifecycle commands then call
`production_environment()` with the root `service_user()` selected, which also runs the read-only
`systemctl --user show-environment` (`layout.check_user_manager`): the manager
must carry the same two values. They come from the root-owned drop-in
`user@<uid>.service.d/podman-offline-<product>.conf` written by
`prepare-host.sh`. systemd 252 passes the user manager's environment to user
generators, so the Quadlet generator reads `config/containers/systemd`, and
services started at boot use the same graphroot; the OL9 lab `check` step
verifies both (unit `SourcePath`, `podman info` graphroot, container layers)
before and after reboot. A terminal export could not reach either. The
drop-in also repeats a failed start, as does one for `user-runtime-dir@<uid>.service`,
because fapolicyd can deny either while it starts at boot. It redirects the XDG directories of that account's user manager only (one
product per account); login shells keep their defaults, so interactive Podman
diagnostics set the two variables explicitly (operator guide).

Root never reads the bootstrap file: `prepare-host.sh` derives
`/var/lib/<product>` from the product name of the tools RPM and validated
arguments; deploy compares the user's setting with that prepared root and with
the user manager. Source dev (`build/dev`, `dev/dev.sh`) and bundle building
never call `layout.select()`, so a present bootstrap file cannot change them
(`catalog.state_paths()` serves dev registration paths without Quadlet paths).
Component bundles include `docs/PRODUCTION-INSTALL.md`.

## Private app file delivery (0.4.4)

App `credentials/todo/` files, including the session key and private OIDC client
key, use `SECRET_FILES` (`app1-signing` / `app2-signing`). The backend alone mounts
the Secret read-only at `/certificates`, with explicit keys and file mode `0400`
for the current container-root process. These files no longer use `VOLUME_FILES`
or a signing-PVC import archive. Shared route/client imports keep their existing
public archive normalization. Source files, credential generation, persistent
config precedence and lifecycle retry state are unchanged.

Identity no longer generates or delivers the unused API-secret environment
value. Its API scopes, signing credentials, users and database are unchanged.
There are no new images, automatic migration, credential cleanup or rotation.
Real Podman permissions/isolation remain unverified; see
[credential delivery verification](acceptance/RESULTS.md).

## Explicit signing PFX provisioning (backlog 44)

`dev/generate-certificates.sh --root DIR --component ID --purpose signing --pfx`
is an explicit operator action, separate from deploy's generation/validation.
It embeds the certificate implementation in the shell helper so stdin
execution on offline targets needs no source checkout or additional module.
Legacy demo recipes remain unchanged and the shipped Identity still reads PEM.

The private `credentials/signing/pfx-password` is provisioned first. After path,
mode and password checks, a per-root lock serializes explicit signing calls.
`provision()` chooses retained/external PFX, then PEM, then existing/new local CA
issuance. `verify_pfx()` checks private-key accessibility, the leaf certificate
and any supplied PEM; `publish()` uses an atomic hard link without overwrite.
Private scratch files are removed on ordinary success/failure. Export failure
retains PEM/password for retry; interrupted pair publication fails closed until
the operator restores the partial pair. No deploy state or completion marker is
changed by provisioning. The source credentials stay outside disposable releases.

An individual-file SECRET_FILES source delivers only the PFX through the existing
binary Secret pipeline and 0600 install YAML; the mount/path is the application's
contract. No source/password/CA delivery or application-specific branch is added
to deployment/. The current helper can be invoked explicitly in dev/production,
using separate roots, or consume external credentials. `certificate_tool` validates
CA subject and both lifetimes before writes. All issuance modes share `ensure_ca()`;
settings affect only newly created material, while existing complete credentials
remain unchanged. Demo CA defaults remain available. Tool delivery and renewal
are separate items 45b/45c. See [PFX credentials](docs/PFX-CREDENTIALS.md)
for commands, precedence, failure recovery and pending real runtime checks.

## Supported layout checks (0.4.5)

Lifecycle commands, dev preparation and the certificate script no longer inspect
historical core/combined-platform paths, services, markers or volumes. There is
no old-layout detector, migration, fallback or automatic cleanup. The supported
component graph and ordinary version/dependency contracts are unchanged. Current
DB preflight still refuses a missing password for an existing database volume;
private path checks, pending-operation validation and scoped deletion remain.
Certificate preparation no longer requires Podman just to check obsolete volumes.

The active acceptance runner no longer offers historical migration/refusal
scenarios. Pinned 0.2.0 fixtures and verification reports remain unchanged;
[cleanup verification](acceptance/RESULTS.md) lists the retained
historical references and current checks.

## File sources and generation (0.4.6)

`SECRET_FILES` and `VOLUME_FILES` each map resource IDs to lists of sources:
`{path: credentials/database, generate: [password]}` creates the missing local
password and delivers files from that directory. `{path: ../clients}` only reads
prepared files. Multiple file/directory sources are supported by one model.
`{component_file: sql/010-reference.sql}` instead selects immutable public content
under the current component's `files/` in `common.ROOT`. `resolve_file_source`
handles both source kinds, with explicit component context passed through config,
validation, key discovery and materialization. It checks portable source ancestors
and complete trees without reading bytes; config/lifecycle validation reuses the
delivery type/key checks before generation. `init-config` retains logical references;
later releases supply their own bytes. Ordinary `path` bases are unchanged.
`file_group_sources()` validates the structure; `generated_secret_paths()` resolves
and validates generation without creating or reading files. Generation still
occurs at the same lifecycle boundary after database preflight. The obsolete
separate top-level field and string-only source entries are rejected.

Bundle protection follows every ordinary declared Secret source and generated file,
including generation under VOLUME_FILES and symlink aliases outside credentials/.
Explicit `component_file` Secret inputs are public bundle content; another private
declaration protecting the same file still blocks bundling it. Reference resolution
does not execute SQL. The demo's declared init container runs its delivered files;
the generic lifecycle and its durable retry state do not change.
No config migration/fallback or eager credential creation is introduced.
Persistent config precedence, mounts/names, images and the current component
architecture remain unchanged. See
[file-source verification](acceptance/RESULTS.md) for results and limits.

## Derived Secret values (0.4.12 Identity)

`environment.with_recipes()` and `mounts.with_recipes()` turn each container's
`ENVIRONMENT` secret lines and `MOUNTS` files into internal recipes
(`SECRET_TEMPLATES` in the transient effective config, Secret name -> key ->
text); no config file may contain them. `templates.validate()` checks syntax
and config inputs against file-key names; `render.check_templates()` runs it in
`effective_documents()`. `templates.documents()` consumes the already loaded file
Secret documents inside `materialize()`, after generation and database preflight.
It returns Opaque Secrets without separate persistent files or logs. Names, links,
key validation and uninstall inventory include these Secrets. File sources used
only by templates count as consumed; template-to-template references are refused.

The password file remains authoritative and byte-preserved. Derived values are
recomputed only when an install renders; an ordinary systemd restart keeps the
installed YAML. Changing a file does not
rotate a PostgreSQL role's password. Backup/restore pairs DB data with credentials
and config; derived values can be recreated. Rendered YAML and Podman storage
contain recoverable values, and env delivery exposes them to runtime inspection.

Identity receives `ConnectionStrings__Default` through `ENVIRONMENT` (envFrom) and
no longer has an in-image builder or database-password mount. Its PostgreSQL
pod still uses the original password file. Python apps retain file consumption.
No new fapolicyd/SELinux rules or host/runtime dependencies are introduced.
See [secret values](docs/COMPONENTS.md#secret-values-in-environment-and-mounts) and backlog 41 for
input restrictions and the pending real lab verification. The operator explicitly
deferred the prerequisite probe to the lab run after local implementation.

## Public ConfigMap composition (0.4.12 platform)

`templates.substitute()` uses a standard-library regex replacement callback for
both private recipes and ConfigMap `data` strings. `config_text()` resolves only
ordinary string/integer config and explicitly refuses Secret references. Secret
validation/materialization supply their own resolver and retain their input
character rules. There are no expression, recursion or dollar-template semantics.

`render.configmap_data()` inspects original values to distinguish inline text
from whole-value placeholders. This prevents a value inserted by `replace()`
from being interpreted as another recipe, preserves whole-value type/conversion
behavior, and keeps `replace()` unchanged. `validate_component_config()` uses the
same helper before init-config writes; `effective_documents()` uses it before
lifecycle generation. The existing unresolved-marker check still rejects inline
placeholders in every other field.

The platform settings ConfigMap now carries public `PUBLIC_ENDPOINT`; its proxy
receives it with the existing `envFrom`. Lab `healthy()` follows that reference
and checks the rendered value against its public inputs and the running
container's `printenv`, including the renamed gateway. No image, private file,
trust policy or runtime dependency changes are needed. Real lab verification
remains pending under backlog 41.

## Standard nginx proxy (0.4.7)

Platform now references the stock `docker.io/library/nginx:1.28-alpine` image.
Its public ConfigMap template and the short shell startup command live entirely
in platform manifests; apps/proxy/ is removed. The startup command uses the
container's DNS and a two-variable envsubst whitelist before exec nginx. TLS,
public route imports, dynamic upstreams and health/port settings are preserved.
No deployment renderer, app build/pull helper or bundle builder code changed.
The existing image discovery/pull/archive path handles nginx as a registry image.
Explicit data deletion also removes mounted ConfigMap volumes declared by the
selected component; environment-only ConfigMaps add no volume to that list.
The validated names are saved in the existing uninstall pending record before
any destructive steps, so retry still works after the rendered YAML is removed.
Ordinary uninstall retains these volumes along with the component's other data.
See [proxy verification](acceptance/RESULTS.md) for scope, source review and
checks; real nginx/Podman/SELinux behavior still requires the lab.

## App1 schema initialization (0.4.8)

App1 retains separate database and Todo pods. Sorted manifest order places the
database first in dev and production. The Todo pod's `prepare-database` init
container uses the shared backend image and database password Secret to create
the Todo table idempotently. Podman init type `always` reruns preparation on pod
start; failure prevents ordinary Todo containers from starting. Connection/SQL
timeouts, an availability deadline and a hard process alarm bound the init step.

The app1 backend checks the table under `TODO_SCHEMA_MODE=external`; app2 retains
backend-driven creation using the same DDL. The shared image becomes 0.2.2 and
app/help release VERSION becomes 0.4.8. Platform/Identity versions stay 0.4.7.
No host lifecycle/render/build code, credentials, volumes or dependency rules
change. The existing database-runtime lab action also exercises real init and
replay with a retained row in its disposable database. See
[init verification](acceptance/RESULTS.md) for local tests and runtime gaps.
