# Product contracts and review guide

This is the shared review baseline for implementation agents and human reviewers.
Read it with [ARCHITECTURE.md](../ARCHITECTURE.md), [README.md](../README.md), the
[test instructions](../tests/README.md), [acceptance instructions](../acceptance/README.md)
and the relevant [backlog item](../BACKLOG.md). Review the product contract and
complete affected lifecycle, not just the changed lines or passing demo tests.

## 1. Product contracts

These are requirements, not a claim that every requirement is implemented today.
The known gaps below explicitly identify outstanding work.

| Contract | Required behavior |
| --- | --- |
| Component versions | A delivery is component + version + build (backlog 88). The version is the `version` key of `components/<id>/component.yaml` (backlog 99; a `components/<id>/VERSION` file is not read) unless `./build-bundle.sh --version <component>=<version>` gives it for one build (no catalog override or root source version); it is required only where it is used (backlog 89): a production build needs it for each built component and each direct dependency of one (its version enters the range), and no other component's version or image variables (backlog 95.2: `catalog.source_descriptors(root, versions, selected)` and `bundle.manifest_images` for the built components only; the catalog's structure, cycles and secret guard still cover the whole catalog); a `--version` for any catalog component is checked (unknown or invalid is refused); it interprets the key only without `--version` (an invalid `--version` never falls back to it); dev interprets it only for `@@COMPONENT_VERSION@@` and ignores an unused one. `catalog.dev_version_variables(root)` and `catalog.build_version_variables(root, selected, versions)` are supported interfaces for integrations that compute external versions (backlog 102): each lists `{component: NAME}` for the external versions dev or a build needs through `render.version_variable`, which `component_version` also uses; dev's use is `render.image_uses_version`, built on `render.image_source`, the same source choice `resolve_images` makes per placeholder (the version is still looked up only when its placeholder is reached), and a build's is `catalog.build_components`, the selection `source_descriptors` uses (components with a `--version` skipped by key). Neither reads an environment variable's value (override presence comes from the names alone) or imports `bundle`/`rpms`. One reader of the file, `render.component_declarations`, checks it wherever the catalog is loaded, for every component and also with `--version` (a regular file, no link, valid YAML without duplicate keys, a nonempty mapping of only `version` and `images`, the images' structure); `render.component_version` resolves and validates the value of `version` only where it is used: one valid version as text, or exactly one `@@$NAME@@` whose exported variable holds one (backlog 97.1: only that variable is read, unset or invalid is refused with no fallback, and `--version` means the key and its variable are not read), never showing the text or the value; only `X.Y.Z` and `X.Y.Z-<label>.<n>` are accepted, every number without leading zeros (one spelling per version), with one grammar per side (`common.VERSION`, ordered by `catalog.version_number`, and `tools/host.py` for the tools RPM, both tested against one table: rc.2 < rc.10 < final). Every release has a build number: `--build` is optional (backlog 103), its default 1 set in one place, `bundle.build` (also for Python callers; omission is `None`, never `build or 1`), and an explicit value, also an empty one, is validated by `catalog.build_number` and never replaced by the default; the number is a positive integer without leading zeros, in every descriptor, the RPM Release and the names `<product>-<component>-<version>-<build>-<content ID>` (RPM Version with `~` for a prerelease); dependency ranges and `@@COMPONENT_VERSION@@` use the effective version. Ordering is version, then build, everywhere (admin selection, runtime upgrade/refusal, retirement). Status, journal, uninstall record, pending record and installed marker (`version\nbuild\n`) carry the build. Releases retain their informational root `VERSION`, `<component>_version.txt` (`<version>.<git hash>`, the hash from `--git-hash` or `git rev-parse --short=8 HEAD`, then the build time; it describes the component delivery, not the application image, backlog 95.1) and compiled descriptors. RPM is the only delivery format (backlog 95.3): `./build-bundle.sh` assembles each release in a private stage and `rpms.release_rpm` wraps it, after `rpmbuild` and `skopeo` were found (before any pull), the finished `bundle.yaml` passed `catalog.check_descriptor` and equals the build's descriptor, and the tree holds only regular files and directories. A version and build can be built again with other content, and no build needs an earlier RPM or record (backlog 109.3). `rpms.bundle_content` gives the content ID, a SHA256 over every file with its executable bit except `bundle.yaml` and `images/`, only the first line (version and Git hash) of exactly `<component>_version.txt` at the release root, the descriptor with its dependency ranges, and the image names and IDs, whose configurations list the layers. It is computed once, last in `bundle.build_release`, stored whole as the descriptor's `content` (`None` in a source descriptor), and its first 12 digits end the release's name, so other content is another RPM, package and directory. It tells releases apart and never orders them. An RPM enters `dist/rpm/` complete (a rename from a private directory) and may replace one with the same content, which differs only in the build time. The tools RPM keeps one content per `tools/VERSION`, recorded in `<rpm>.bundle.sha256`, which is published first with a hard link that never replaces a file (`dist/` needs hard links) and claims the version, also against a concurrent run; other content is refused. On the server the administrator command still refuses a delivery whose version and build are installed with other files, a rebuild with only another build time included, and one that holds two contents for one version and build, whatever else it holds. `dist/delivery/` is removed at the start of a run, also of one refused for its command line (not `--help`), and one that cannot be removed stops the run before any pull (`rpms.clear_delivery`); it is assembled in a private (0700) directory and gets the caller's umask when published; it holds exactly one successful run's RPMs, and runs sharing it run one after another (no lock). `--tools` builds only the tools RPM; `dist/delivery/` holds it as `<product>-tools.rpm`, a copy of the versioned file in `dist/rpm/` (one exact path to type; never found by a pattern). An uninstall retry after the marker is gone reports the removed delivery from its uninstall record. An older build still installed as a release is reported as installed; once retired it is refused as older (decision 6). |
| Declarative components | Selected YAML declarations and component files define components, dependencies and roles; adding, renaming or removing components requires only component files and catalog YAML, with no generic Python/shell edits. |
| Independent images | Externally built images work without application source in `apps/`; demo builds and demo credential provisioning are explicit. |
| Image references | `@@NAME@@` from `config/images.yaml` and the built-in `@@COMPONENT_VERSION@@` (the component's effective version: `--version`, else the `version` in its `component.yaml`) are resolved only in container/initContainer `image` fields and only at build time, by one resolver (`render.load_manifest`) that every source-manifest reader uses: validate, prepare, dev, pull/build helpers and `bundle.py`. `@@COMPONENT_VERSION@@` without a usable version is refused naming the manifest, container, component, `component.yaml` path and the fix (backlog 89). No fallback to settings or dev/production config; an image variable outside an `image` field, a name that is also a component setting, an unknown name and a resolved reference with `@@`, whitespace or a URL scheme are refused; `render.resolve_images` applies the same reference checks to a literal image, so validate, prepare and the bundle build refuse it alike. A `config/images.yaml` value's `@@$NAME@@` is resolved only when a manifest being read uses that variable (`render.image_value`). Backlogs 97.2 and 99: a component's optional `component.yaml` holds only `version` and `images:` (`render.component_declarations`, read with `render.config_layer`; `catalog.load_catalog` checks every file's structure and that a name is declared by one component only, each time the catalog is loaded, so also in partial builds); a declaration is visible only to its own component's image fields, may use only `@@COMPONENT_VERSION@@`, is resolved only when used, and may not share a name with `config/images.yaml` or a component setting; `<NAME>_OVERRIDE` replaces only a declaration, in dev and builds alike; a declaration ends its image right after the registry's `/` and is a whole relative `<path>:<tag>`, as is an override (`render.check_relative_image`: no registry part, path parts as the container reference grammar, a tag, no digest); after the images are resolved, any image variable or declaration left anywhere in the documents, also under a ConfigMap key called `image`, is refused, and an override is refused naming the variable, never its value; `bundle.build_release` names each override it used; releases do not contain `component.yaml`. A build checks each built component's images on its own before any output (backlog 95.2). Bundles ship resolved manifests (written with `yaml.safe_dump_all`) and the same `images.txt`, never `config/images.yaml`; the images themselves are one OCI layout per release, `images/`, the only format: registry images are copied from the registry with `--preserve-digests` (the image ID and a health check are kept) and `localhost/` images from Podman's storage, an image for another platform than `rpms.PLATFORM` is refused, and install asks the layout for each image by name (`deploy.load_images`), which also moves the name from another image; production config never holds image values. Published image tags are immutable: a changed image behind the same tag gives the release another content ID, but components that share the tag share the image on the server. [Contract](COMPONENTS.md#image-versions-configimagesyaml). |
| Process environment (`@@$NAME@@`) | One resolver (`templates.environment_value`/`environment_text`, reading only referenced names from `common.ENVIRON`) in the existing paths: settings after the layers are merged (`render.resolve_settings`: `component_defaults`, `catalog.operator_config`, `gateway_settings`), the template pass (`templates.reference`/`config_value`: `ENVIRONMENT`, overrides, `ConfigMap` text, `MOUNTS` files; checked with their place in `environment.with_recipes`, which `check-environment` also runs, and `mounts.with_recipes`), whole manifest values (`render.replace`) and image fields at build time (`render.resolve_images`). One pass: a value is text, never a placeholder (a value with `@@` is refused); a missing variable stops naming it and its place, never a value; the resolver's own messages never show a value, while a value that becomes an identifier (image, container or resource name) is not confidential and shows in later messages and in Podman/systemd output (product owner, 2026-11-12). Bundles keep the references; `init-config` writes them; the environment record holds resolved overrides, so a new exported value reinstalls the component and an unchanged one does not. Backlog 86. |
| Literal `@@` (`@@@@`) | One pattern (`templates.PART`, `@@@@` before `@@...@@`) reads every template once, left to right; `substitute` writes `@@` for an escape and never reads its output again; escapes name no setting, variable or secret (`tokens`, `placeholders`, `environment.secret_ids`). Inserted values holding `@@` stay refused everywhere (`substitute`, `render.replace`, image variables). The unfilled-placeholder check reads the source (`render.check_unresolved`), not the output. A setting is resolved once (`component_defaults`' `resolved`). Secret files mounted as `MOUNTS` sources and credential bytes are never changed. Backlog 87. |
| Isolated offline bundles | An unpacked bundle works without the original checkout or sibling source/release directories; target installation does not fetch dependencies or images. |
| Authoritative production config | Explicit `init-config` creates persistent config atomically (a partial file never becomes `config.yaml`); `--set KEY=VALUE` puts the runtime command's answers for the release's own scalar settings into that new config and is refused once it exists; subsequent production operations use it and never write it. Its values win; a top-level setting or a `SECRET_FILES`/`VOLUME_FILES` ID it lacks comes from the release's `config.defaults.yaml` (`catalog.operator_config`), and install/validate print those names. Automatic init-config is not existing functionality. There are no customer installations, so no code migrates or detects earlier formats or layouts. |
| Component dev config | Source dev merges the component defaults and the developer's untracked `config/dev.yaml` in that order (`render.dev_layer`): a setting replaces the whole value; a `SECRET_FILES`/`VOLUME_FILES` ID replaces only that ID's sources in the component it starts with, which must declare it, and an ID of no component is refused (`render.dev_file_ids`). Its reserved `overrides` block is per-component `ENVIRONMENT` overrides, read once by `deploy.dev_settings` (`environment.read_dev_overrides`) and passed explicitly to the catalog and every `ENVIRONMENT` reader; `render.dev_layer` skips it, so it is never a setting. The gateway's `PUBLIC_ORIGIN`/`HTTPS_PORT` remain authoritative; another component's defaults may not declare them. Validate, prepare and dev credential tooling share this flow. `config/dev.yaml` never initializes production config and never ships in bundles; generated dev config is output only. There is no shared defaults file and no per-component dev file. |
| Dev state | Dev `prepare` (direct, and through `dev/dev.sh up`) compares the current user's pods with the previous `build/install.yaml` after every component's declarations are validated (`deploy.check_dev_declarations`) and before the database guard, any generation or write (`dev_state.check`, backlog 100). Inputs: the product from `catalog.product_name`, the new Pod names from the effective documents, the previous file (a link, special or unreadable file is refused; missing, empty, not YAML, without Pods, or with a duplicate or invalid Pod name is no usable list; nothing of it is shown, it holds Secret values) and one read-only `podman pod ps --format json` (`Name`, `Networks`: the infra container's networks; every name must match Podman's own `NameRegex`, wider than the project's resource names; a failed command or malformed answer is refused, never taken as no pods; Podman's output is never shown). Refused: without a usable list, a pod on the product network or with a new name; with one, a listed pod still live but no longer prepared, a listed and new name not on the product network alone, and a live new name the list lacks (decision D3, on any network). One `ERROR:` line names the pods and their networks and the README's "Recovering the dev state"; it never suggests force removal. Afterwards the database guard runs for every component, then the portable component files are checked again (backlog 93.1) before the first write. `dev/demo-credentials.sh` keeps `deploy.check_dev_components` (declarations, then databases; no pod listing). `dev/dev.sh down` without the file prints the recovery reference and calls no Podman (D4). Validate and production never list pods. A snapshot, not a lock: identical names on the product network are an ordinary repeat even from another checkout; standalone containers and Secret-only collisions are outside it. |
| Dev database seeding | `dev/seed-db.sh <component> <file>` (`dev/seed_db.py`, development only, never release content) finds the component's one PostgreSQL container from its literal source Pod names (every source document checked with `render.check_component_names`) (each declared once) in the prepared `build/install.yaml` (ordinary containers, `deploy.postgres_binding`, `envFrom` with ConfigMap values and Secret key names only), and streams the file to a fixed script through `podman exec -i`. The script uses only the container's `POSTGRES_USER`, `POSTGRES_DB` (as `PGDATABASE`, never `-d`) and `POSTGRES_PASSWORD_FILE`, reads the password before `psql -w` starts, pins loopback (`PGHOSTADDR`, no `PGSERVICE`) and runs `--single-transaction` with `ON_ERROR_STOP`. Nothing is rendered or written; no other container. Any error reading `bundles.yaml`, a manifest or the prepared file names only the path, without a traceback (the prepared file holds Secret values). psql's output is never shown: a failure gives a fixed message per status and, for an SQL error, the line of the first `ERROR:`. Lab-verified in `normal-443b571` (`03-dev-seed`). Backlog 81. |
| Bundled file references | `component_file` selects public immutable content under the current component's `files/` in the selected source/release, with explicit component context. Keep logical references in persistent config; reject traversal, symlinks throughout selected trees, special files, generation and database password use before delivery. Validation reads no source bytes. Ordinary `path` semantics and private-source guards remain; imported volumes overwrite matching files and retain unlisted ones. |
| Credential retention | Generate missing secrets only when allowed; preserve valid existing credentials byte-for-byte. Do not expose credentials or complete connection strings in logs. Secret-template values are recomputed from retained sources, never independently persisted. |
| Production release authentication | Target (backlog 69 phase 2): release and tools RPMs signed and checked against the product's own pinned key before installation, trust or execution; a signature from another imported key never authorizes, and checksums alone never authorize production installation. **Phase 1 exception (product owner, [2026-10-26](../BACKLOG.md#phasing-decision-product-owner-2026-10-26)):** unsigned RPMs; the one explicit setting that turns dnf's signature check off is `DNF` in `tools/admin.py` (`--setopt=localpkg_gpgcheck=0`); the manual's ordinary tools line leaves the host's policy in force, and its lines with the setting are only for a site that accepted the exception, and for repair. Interim protections: delivery on trusted media, decisions on a root-only copy, release RPMs whose only scriptlet is the erase guard. Nothing is signed on the build side in phase 1 (the bundle archive and its signature are gone, backlog 95.3). Review phase 1 changes for anything that would make phase 2 harder. |
| Signing provisioning | Validate public CA subject/lifetimes before writes; share CA creation across modes and retain complete existing CA/credentials when settings change. Refuse an explicit CA subject that differs from the retained CA, and explain that CA lifetime applies only to new CAs. The certificate script's signing PFX mode is separate from deploy/validate, supports arbitrary component IDs and works via stdin offline. Retain external PFX/PEM before issuance; read the private password file without exposing its value. Publish private files without clobbering existing credentials; deliver only the declared PFX, never provisioning keys/passwords implicitly. |
| Secret values | Only `ENVIRONMENT` lines and `MOUNTS` files compose settings and same-component file Secrets, through internal `SECRET_TEMPLATES` recipes in the transient effective config (`deployment/templates.py`); `SECRET_TEMPLATES` in any config file is refused (`render.validate_config`). Validate declarations before generation and read no secret bytes during validate. Reject unsafe substituted values without values in errors; output only Opaque Secrets in existing 0600 install YAML, never plain env values or ConfigMaps. |
| ConfigMap inline values | Compose only ConfigMap `data` using public string/integer config; refuse Secret references and recursive expansion without printing values. Keep whole-value behavior elsewhere and preserve shell/nginx dollar syntax. Init, validate and lifecycle share declaration checks; the lab checks the actual consuming container, including renamed products. |
| Signing PFX in install | `certificate: signing-pfx` on a `SECRET_FILES` path (`deployment/certificates.py`): the delivered PFX, else a delivered PEM pair, else a new key with a self-signed certificate. The declaration is the permission to issue; a plain missing `path` is still an error. The delivered `pfx-password` is always required and never reaches a command line, message or undeclared mount. Links and files other accounts can read are refused. `render.check_delivered` checks every delivered certificate, password and substituted text before the first file is made (dev: for all components before the first write). A new key is encrypted on disk; the PFX is published in one step and never replaced. |
| New generated files | `render.generate_secrets` publishes a new value only when it is complete and synchronized (`render.publish_new`: a private file in the component's config directory, linked to its name without replacing one that is there), so an interruption leaves it missing or complete. An existing nonempty file is kept whatever its length; nothing is rotated. A fragment left by a release from before this rule cannot be told from a supplied value. |
| Shared network file | The first install creates `<product>.network` complete and with mode 0644 through the same `render.publish_new`, in the Quadlet directory. An existing one is never written: the same text is kept, another text is refused before any write (`deploy.check_shared_network`), and nothing deletes it. |
| Written installed files | The installed YAML, import archives, unit file, registrations and records are written and synchronized under a private name and then renamed (`render.replacing`), so an error or a power loss leaves the complete old file or the complete new one. After a power loss the private file can be left, with secrets in it and outside what `--delete-data` removes, so every install and uninstall first removes such files (`remove_unfinished_writes`): only regular files with a name `replacing` gives, only in the directories where they are made, never through a link, and never one that another command holds locked (one made in the same instant can go; that command then stops and keeps the old file). An API secret is never copied to the working directory, and `<product> --uninstall` removes a credential copy that an interrupted move left. During a write both the old and the new file need space. The private name of a registration is made in `state/`, because another file beside a registration makes it invalid; the registration directories must be on the same mount as `state/`. `config.yaml` and generated secrets are never replaced (`publish_new`). The set of files is not one unit: the pending record makes the next run write all of it again (known gap below). |
| Lost generated files | `deploy.check_generated_present` (install, after the database preflight; not `validate`, because the installed YAML holds secret values): a missing `generate` or `certificate` file that the installed YAML or import archive holds is refused, never made anew. A completed install whose YAML or archive is gone too is also refused. `generate` names have one spelling, so the names compare. Not covered: after an uninstall that kept the credentials, and dev. |
| Digest of an Identity secret | `@@sha256:<id>/<key>@@`, only as a whole `ENVIRONMENT` value naming a secret of `identity:`; it makes the component require Identity. `deploy.secret_digests` reads the installed Identity's YAML (dev: its rendering) and hashes the text `@@secret:...@@` inserts, in install only; it refuses when Identity does not receive that text unchanged. Environment files cannot add or change the line. The key itself never reaches the consumer. [Contract](COMPONENTS.md#sha-256-of-an-identity-secret). |
| API secret registrations | A component is an API when identity's `ENVIRONMENT` line `ApiResources__<n>__ApiSecrets__0__Value` names one of its secrets as the whole value `@@secret:<id>/<key>@@`; the owner is the listed component whose ID begins the secret ID (Secret IDs carry their component prefix). Only that identity line may name another component's secret. The API declares the secret in its own `SECRET_FILES` (staging refuses a missing declaration or key before any write) and both sides receive it byte for byte, without hashing. One line per API, one `<n>` per API, one container; the catalog compiles `{API: {index, secret}}` into Identity's descriptor (`api_secrets`) and refuses foreign use, duplicate lines, unowned secrets and a removed `api.yaml`, before any write. The platform injects `envFrom` `<identity>-apis` and renders it with the lines of installed APIs only. The installed, rendered Identity's mapping is authoritative: install refuses an API it does not list and an Identity release that drops an installed API. The private registration `apis/<id>/value` is written after generation; staging and validate never read values. Changes, removal and uninstall rebuild only `<identity>-apis` (atomic YAML replacement, added if missing) and restart the API first, then Identity; values never appear in output or errors. Identity code hashes once and leaves an absent secret inactive. [Contract](COMPONENTS.md#api-secrets). Backlog 72 lab evidence (`fd99d31`, `0ece0c1`) is historical for the earlier `api.yaml` form; the first backlog 77 form (`@@api-secret:`) was lab-verified by the c77 runs (`0459e5a`, renamed on `6210670`; [evidence](../acceptance/RESULTS.md)); the current declared-secret form is lab-verified by the c77b runs (`318d394`); manual API secret rotation on PROD is not automated. |
| Database safety | Missing password plus existing database volume is refused. Inspection failure is not evidence of absence. Server and client receive the same password. |
| Retry | Durable pending work survives a new process and is acknowledged only after required work succeeds. |
| Isolation | Operate on the selected component's resources/state; preserve sibling data and registrations and avoid sibling app restarts. |
| Compatibility | Preserve host Python 3.6, checksums, offline delivery, version/dependency rules, SELinux and fapolicyd behavior. |
| Operator usability | An administrator/installer with limited Linux experience can complete ordinary tasks quickly and correctly using one manual, without oral help or internal architecture knowledge. Apply the separate [operator review](#7-mandatory-operator-and-procedure-understanding-review), including distinct AI and human evidence. Green automated acceptance alone does not establish usability. |
| Host preparation | `sudo <product>-admin <directory>` (tools RPM, `tools/admin.py`): preflight before any change naming who acts (OS, SELinux, firewalld, fapolicyd with `rpmdb` trust, `rpm-plugin-fapolicyd`, `subj_cache_size`, `/etc/resolv.conf` (a file the account can read, else Podman starts no container), journald, an ordinary account without sudo or privileged groups); a missing package hides only the checks that need its programs, and each check names all its problems, not only the first; a listener on the HTTPS port on every IPv4 address stops the preflight, any other (one address, or every IPv6 address, which may or may not take IPv4 too) only warns, since the runtime user chooses the product's address later; only on a prepared host are the runtime account's own listeners left out, each by itself (the running product); the free disk space is an estimate for the release packages not yet installed and only warns, also when it cannot be made (`space_warnings`), while dnf refuses packages that do not fit; the warnings are repeated just above `PASS`; decisions only on a root-only private copy of the RPMs; newest per component, refusing older (version, then build) than installed and any delivered build that is installed with other content (not only the newest delivered one), reinstalling an identical package that fails `rpm -V`; newer tools first; one offline dnf transaction; the persistent journal; `scripts/prepare-host.sh` from the tools RPM; `/etc/<product>/host.conf` (`0644`) as the one source of the port, in a root-owned `/etc/<product>` that every run creates or repairs to `0755` after refusing a link, a non-directory or another owner (`root_directory`, which also keeps `/run/<product>` root-owned `0700`); `host.conf` and `/run/<product>/erase-authorization` (`0600`) are published by `publish`: a stale `<name>.partial` file or link is removed (a directory stops the command, nothing is removed recursively), the new file is created exclusively with its mode set explicitly and renamed over the name, so root never writes through a planted link and an interrupted write is completed by a repeat; the atomic replacement requires one admin command at a time (the manual says so; no lock); the port is never read through a link: `host.configured_port` reads only from a root-owned `/etc/<product>` that no other account can write in (a group- or world-writable one is refused before the admin command's repair; a root-only `0700` is read and then repaired), opens `host.conf` with `O_NOFOLLOW` and refuses anything but a regular file owned by root that no other account can write, and invalid UTF-8, closing the file on every path, and a port outside 1024–65535 (`host.port_number`, also the check of the asked port), for the admin command (before preflight; a missing file means the port is asked, on a first installation or when recreating a lost `host.conf`, where the manual requires the original port) and the runtime command (before `init-layout`, where a missing file also stops, naming the original-port remedy) (backlog 105); objects another account, systemd or a container reads get their mode explicitly, so a strict umask (`077`, `027`) of the administrator or the account is supported without a process-wide umask (backlog 104); one `deploy.sh --help` run per newest release as the account, each with a time limit and an output cap (fapolicyd trust); retirement last (older than the component's completed and recorded versions, no pending record for it, never the newest release; the versions come from the newest release's `deploy.sh status --json` run as the account with a time limit and an output cap (`run_bounded`), and root reads only that checked JSON (this product, unique components, a valid pending record, exit 0 or 1) and keeps everything when it cannot; the JSON is the account's report, not proof, which is why the newest release is never removed whatever it says; one `dnf remove` per package through `/run/<product>/erase-authorization`, which names the package and the live administrator process (PID and start time) and is consumed by the package's guard, so it is used once and never outlives its command; then only that package and its tree may be gone, and a release tree without its package stops every later run's retirement step until someone inspects it). Delivered `<component>/credentials/` are handed over after `check_trust` and before retirement: read as root with safe opens, checked against the installed release packages, and written to `incoming/` only through a `setpriv` child as the account (identical kept, different refused before any copy); a credential stop retires nothing and prints no `PASS`. The directory's content decides the path, with no option: each process opens the directory once and reads it only through that descriptor (a link at its top is refused before any change); newly installed tools are a new process that opens the path again, so the manual requires the medium to stay mounted and unchanged until the command ends, and a path changed exactly at that restart is not detected; an unreadable RPM file stops the command, named as delivered, before any question; the package metadata of the private copies, not file names, says whether it holds this product's packages; a directory with credentials and no package of this product only hands them over (a prepared host, no installation, removal, host preparation or retirement; `--user`/`--port` refused when given at all); one with neither is refused (backlog 106; the delivery on a loop-mounted `ro,noexec,nosuid,nodev` ISO image and a tools upgrade through the admin command lab-verified in `rpm-manual-a146b2d` (fapolicyd P1) and `rpm-manual-p2-a146b2d` (P2) with tools `0.3.16`; the refusals of a link, an unreadable RPM file and another product's RPM, and a path changed during the run, have product tests only; the fixed matrix passed on `f8e551f`, the same code). `prepare-host.sh`: trust the root-controlled `/var/lib` anchor; root creates only the root-owned `/var/lib/<product>` and the account's `state/`, `incoming/`, `config/`, `storage/` directly beneath it, refusing links and foreign owners before chown/chmod. Descendant directory/lock creation and both relabel operations run as a non-root numeric account UID/GID without supplementary groups or capabilities, with no privilege acquisition or root retry. Reject managed links/foreign-owned objects; preserve lock bytes, existing subordinate IDs, the account's home/shell and populated storage labels. `<product>` (the runtime account, never root, only the owner of `state/`) runs each newest release's own `deploy.sh` in dependency order (`status --json` and every refusal first, then a warning when the disks may be too small for the images of every component this run installs that is not complete, a resumed one and an Identity installed before a returning component included, with `TMPDIR` when it is an absolute path instead of `/var/tmp` (`warn_space`, an estimate that never stops), then `init-layout`, a pending install finished and the status read again, `init-config`, `install`, `status`); `deploy.sh init-layout` syncs a private temporary file and atomically publishes the bootstrap without replacing an existing file. It moves credentials from `incoming/` to `state/` (identical kept, different refused before any copy, a link or another file type at any level of either path refused; a lock on the open `incoming/` directory, which ends with the process, runs one move of the account at a time; a copy is written directly in `state/`, where no component has files, because a release can generate any name under `state/<component>/`; it is then linked to its name and never replaces a file that appeared meanwhile; the incoming copy is removed only after both sides are read again and are identical, otherwise both are kept and nothing is installed; only a program that writes there without the lock, in the instant between that read and the removal, is not detected, contents never printed) and names, below the status table, each component it does not install now whose delivered files wait in `incoming/`, or could not be checked, with the cause (when a completed component's delivered files all match `state/`, it removes those copies instead and writes nothing in `state/`; matching files do not prove that a running container uses them). Lab-verified on `443b571` by running the manual literally in `rpm-manual-443b571` (fapolicyd P1) and `rpm-manual-p2-443b571` (P2) and by the fixed matrix: retirement there passed through the bounded status report, its validation and the live erase authorization; the orphan-tree stop and a limit being reached have local tests only; human verification remains item 68. |
| Production layout | An existing login account (any name) runs one product. Its home holds only `~/.<product>/<product>.env`, read by `layout.select()` as private data (no execution, unknown keys ignored, values never logged). Everything else is under `/var/lib/<product>`: root-owned `releases/` (one RPM-installed tree per release), the account's `state/`, `incoming/` (delivered credentials, backlog 69), `config/` (`XDG_CONFIG_HOME`) and `storage/` (`XDG_DATA_HOME`); root-owned `/etc/<product>/host.conf` holds the HTTPS port set by `<product>-admin`. The user manager gets the same two values from a root-owned `user@<uid>` drop-in, and lifecycle commands refuse a mismatch. That drop-in and one for `user-runtime-dir@<uid>` repeat a start that fails at boot, because fapolicyd can deny either; only failures that come quickly end at systemd's start limit; a file with a line the script does not write is refused (backlog 111). Root never reads the bootstrap file. Source dev and bundle building never select production paths. No migration of the earlier service-home layout. |
| CLI entry point | Source and new offline releases expose only executable `deploy.sh`, which changes to its own directory and execs `python3 -B -m deployment` with unchanged arguments and exit status. The Python module remains `deployment.deploy`; callers and checksums use the wrapper filename. No old-name alias is shipped. [Verification](../acceptance/RESULTS.md). `deployment/cli.py` parses with argparse subcommands (backlog 73) through `deployment/arguments.py`, shared with `bundle.py`: one parser per command with only its own arguments, `allow_abbrev=False`, flags repeated anywhere on the line and the `--` separator refused, per-command `--help` (exit 0, stdout), `Usage:`/`ERROR:` prefixes. The accepted forms are a release interface (newer tools call older releases): `validate`, `prepare`, `install`, `init-layout`, `uninstall [<component>] [--delete-data]` in either order, `init-config <component>`, `status [--json]`, plus `--verbose`. Usage errors exit 2 with the `Usage:` line and `ERROR:` on stderr; failures exit 1. New command lines use the same pattern; no third-party CLI library. |
| Operator messages | One convention (backlog 74), through `deployment/output.py` (standard-library `logging`, format `%(message)s`): `[OK]` for a completed step and a final `PASS:` line on stdout; `WARNING:`/`ERROR:` on stderr with the next action in the same message; `+ command` host lines at `DEBUG` (`--verbose`). Data (status table, `--json`, rendered output) stays `print` on stdout. Handlers resolve `sys.stdout`/`sys.stderr` when writing. State-changing commands (`init-layout`, `init-config`, `install`, `uninstall`, `prepare-host.sh`) write a start and a result line to the journal (`journalctl -t <product>`; one syslog datagram per line from `output.JournalHandler`, `logger` in shell); the line names the executing bundle's version and build and, for uninstall, the removed version and build (of an install that was given up, the one that did not complete); a missing or refusing journal never stops or clutters a command. No secret value, connection string or config content in any handler. `HOST-PHASE:` lines name `prepare-host.sh`'s phase in the administrator command's output. Ctrl+C ends `deploy.sh`, `<product>-admin` and `<product>` with `ERROR: Interrupted; run the same command again to continue` (exit 130) and a failed or interrupted journal line, never a traceback; finished work and a pending record are kept. An `[OK]` line reports what was done and never asks for a step the operator does not take; repeating `<product>-admin` adds no firewalld rule that is already there. Parsed markers are an interface: the harness's `[OK] validated <component>;` and `PASS:` lines; change them only together with their readers. |
| Quadlet templates | `@@UNIT_NAME@@` and `@@PRODUCT_NAME@@` resolve only from internal unit/catalog names; `@@PODMAN_HOSTS_CONFIG@@` resolves only to the current release's regular `quadlet/containers-hosts.conf`, with systemd Environment path escaping. All use one nonrecursive pass; arbitrary config/Secret access and obsolete `{name}`/`{product}` are refused. Preserve literal braces, shell `${...}`, systemd specifiers and rendered bytes. Validate both templates before host queries or persistent changes, including repeated same-version installs. [Verification](../acceptance/RESULTS.md). |
| Installed status | `./deploy.sh status [--json]` reads the selected product's installed markers/descriptors and pending record under `STATE` (selected without the bootstrap file, `layout.select_state`, so the runtime command reads it and refuses before `init-layout`), never config/credentials or incoming release versions. Query only bounded user-unit states; preserve all files and pending work. Show missing/mismatched markers or a pending attempt for the component as incomplete, including same-version reinstalls with an active old service. Retain the completed version; persist the attempt after image verification and before installed metadata or service files change, and clear it only after the completion marker is durable, even without registration owners. Return 1 for empty, pending, incomplete or non-active state. An explicit uninstall leaves `state/uninstalled/<id>` (backlog 85; `catalog.uninstalled_path`, written before the marker is removed, removed by the next completed install of that component); `status --json` lists it as `uninstalled`; the runtime command reads `state/uninstalled/` itself (`tools/runtime.py` `uninstalled`, since the status report may come from an older release), its automatic selection (`selected`) leaves those components out, and it refuses any install while an uninstall is pending. A retry after the marker is gone keeps the recorded version. [Verification](../acceptance/RESULTS.md). |
| Validation | `./deploy.sh validate` and the lifecycle share one validation (`validate_component`, staging, `install_checks`, `install_preconditions`, and `check_quadlet_templates`, which each lifecycle function calls once per component; install in `install_checks`, before the user-manager query, and it renders both templates again for the files it writes before secret generation); the command writes nothing, reads no credential contents and runs no host command. Container-only fields listed in [README](../README.md) are refused directly under Pod `spec` through the shared `render.pod_specs` shape check, including bundle image discovery. This is a focused guard, not full schema validation. `validate_component` makes the effective config itself and returns it with the effective documents, so both always use the same environment. A rule for an `ENVIRONMENT` line alone belongs in `environment.with_recipes`, one against the manifests' containers in `environment.check_containers`; `check-environment` runs both too, but leaves the container rules to install when a container name comes from a setting, which only the config decides. A new declaration check belongs in one of those functions, never inline in `apply_component_install`; a validate-only check names where the lifecycle does the same. Install handles one component: `install_components` reads the release descriptor and calls `service_user()` once, and passes the component's effective config and documents directly to `apply_component_install` and its steps (backlog 93.3); owners, changed owners, pending work and restart order stay collections. |
| Product name | `product:` in `bundles.yaml` is the only source of the installation's names. Code builds unit, network, Quadlet, temporary-directory and archive names from `catalog.product_name()` / `catalog.unit_name()` (or the descriptor's `product`), never from a literal. There is no standalone mode: `prepare` needs the source checkout's `components/` and `bundles.yaml`, `install` an unpacked component bundle. It names the installation root `/var/lib/<product>` and the bootstrap file; the runtime account is passed explicitly (`prepare-host.sh --user`) and need not match it (the harness uses `<product>-ops`). One account runs one product (`check_same_product`, one drop-in per account). Image names come from the manifests and `config/images.yaml` (the demo's are neutral `localhost/demo-*`) and `PUBLIC_ORIGIN` from config; neither is derived from the product name. |
| Catalog | `bundles.yaml` names `gateway:` and `identity:`; `components` is a plain list of IDs; `catalog.load_catalog` checks every listed component's directory (inside the checkout, no link, a non-link `manifests/` with a `*.yaml`) before reading its files, and `dev/seed-db.sh` checks its one component the same way (`catalog.component_directory`); dev uses its entries in `dependency_order` and needs no versions or ranges, and only a production build compiles descriptors (`source_descriptors`, backlog 89); dependencies come only from the gateway and identity rules (no `requires`). `catalog.derive_entries` derives the normalized `public_from`, `routes`, `clients`, `apis`, `accepts` and `api_secrets` from those names, `route.conf`, `client.yaml` and identity's `ENVIRONMENT` API secret lines, never from manifests; descriptors keep the normalized form. The earlier map form with per-component fields (`requires`, `upgrade`, `shares`, ...) is refused with their replacement rule; descriptors have neither field; `validate` prints the derived lines. A received registration volume must be mounted by a container (`render.check_imported_mounted`). A target's environment file (backlog 85) selects what `<product> --environment <name>` deploys (`tools/runtime.py` `environment_releases`: every listed component and dependency installed in a compatible version, dependencies listed, no listed component uninstalled on purpose (`check_none_uninstalled`; one whose install is unfinished counts as coming back, so the same command finishes it), then `check-environment` in every listed release, all before the first change and before `init-layout`; Identity first in `install_order`); `check-environment` derives the descriptor in the environment (`catalog.environment_descriptor`: every dependency listed, also Identity for an API the installed Identity registers; only Identity names another component's secret); a completed component is installed again when `check-environment --json` at its turn finds its environment effect changed (`deploy.environment_applied`: version, descriptor in the environment, and `deploy.environment_effect` recorded in `state/environment/<id>.json`: the component's overrides and, for an API, the secret line Identity names it with; written just before the marker and removed by uninstall); a pending install is finished first and the status read again, so the resumed component is decided in order after Identity like any other; `check-environment --json` prints only the JSON; the record also holds the environment's name, and an install without `--environment` of a component whose record shows overrides or an API secret line is refused before any change (`deploy.check_installed_without_environment`, naming `<product> --environment <env> <id>`; the runtime command stops before `init-layout`, `tools/runtime.py` `environment_installs`, after an unfinished uninstall's own message); both readers (`deploy.environment_records`, `tools/runtime.py` `environment_installs`) read the whole `state/environment/` by one contract: only a missing directory means no records; a directory that is not one, a link, or unreadable is refused; every name but a dot file is `<id>.json`, a regular file with exactly the three fields; `check-environment` (also `--json`) applies the same check, so an invalid record is never "applied" and stops the runtime command in its checks; a first environment install interrupted before its record exists is not protected (the manual says to repeat it with the option); unlisted components are left as they are. Bundles carry the neutral descriptor with the catalog's `identity`. `./build-bundle.sh` writes `dist/delivery/` with exactly its run's RPMs, published complete or not at all, and reuses an existing RPM only while it wraps the same content (`rpms.bundle_content`: every release file including `deployment/`, `scripts/` and `quadlet/`, the version file's first line, the descriptor with its dependency ranges, the image IDs and layers; `tools_content`). Selection never uninstalls; an API is uninstalled before an Identity release without its line. |
| Component config | Each component has one `config.defaults.yaml`. Its top part (settings, `SECRET_FILES`, `VOLUME_FILES`) is what `init-config` copies to the operator's `config.yaml`; `ENVIRONMENT` (container -> variables) belongs to the release, is read only from the release's file (`environment.read`) and is dropped by `render.merge_config`; the operator's or a dev file's `ENVIRONMENT` is refused. Values are read as written text (`environment.TextLoader`). A component's configuration is validated once, where it is assembled (`render.validate_component_config`: from `render.resolved_defaults` in dev, through `render.component_defaults`, and in `init-config`; from `deploy.install_checks` for install and a bundle's `validate`, before the user-manager query); `render.effective_config` only adds derived settings and the recipes. `render.effective_documents` checks the recipes and, again, that the component files exist: they can disappear after validation, and it is dev `prepare`'s last check before its first write (backlog 93.1). `render.config_layer` reports any YAML reading failure, a constructor's Python error included, as `invalid YAML` without the value. In `config/dev.yaml`, `SECRET_FILES` and `VOLUME_FILES` must be maps, checked in one place (`render.dev_yaml`) before any ID is read. Each container lowers to the ConfigMap `<component>-<container>-env`, a transient `SECRET_TEMPLATES` recipe for the Secret `<component>-<container>-env-secret`, and appended `envFrom` (`deployment/environment.py`, from `render.effective_config` and `render.effective_documents`). Refused before writes: unknown/ambiguous container, hand-written `envFrom` in the same container, a variable also in manifest `env` (case-insensitive), `:` keys, lists/maps, unknown placeholders, undeclared or foreign secrets, `@@CLIENT_ID@@`/`@@CLIENT_BASE_PATH@@` without `client.yaml` (they come only from it and cannot be config), unsafe values, `SECRET_TEMPLATES` in a config file, and a generated Secret name equal to a `SECRET_FILES`/`VOLUME_FILES` ID. `POSTGRES_PASSWORD*` is allowed: `deploy.postgres_binding` reads the container's manifest `env` and its `ENVIRONMENT` entries (`deploy.environment_entries`: ConfigMap values, Secret recipe key names only), so the one database check applies wherever it is declared (backlog 83). Secrets have one form: a declared `SECRET_FILES` source with its path and `@@secret:<id>/<key>@@`. Recipes are never written to `config.yaml`. Environment overrides (backlogs 84 and 85): the target's environment file `state/<environment>.yaml` (`components:` required, `overrides:`; `environment.read_environment_file`, which also refuses an override outside `components:`) or dev's `overrides` block add or replace single variables per component and container; `environment.read(component, env_overrides)` is the one merge (no deletion, YAML null refused, case collisions refused, only `ENVIRONMENT`; settings, `SECRET_FILES` and `VOLUME_FILES` keep `config.yaml` then release-defaults precedence), and the same `environment.Overrides` value reaches recipes, ConfigMaps, the summary and, on the target, `catalog.environment_descriptor` (Identity's `api_secrets` from its merged lines and the listed components; another component is an API exactly when the installed Identity lists it). Bundles and RPMs are built without any environment; `deploy.sh install|validate|init-config --environment <name>` reads the file again each time (`deploy.target_environment`, nothing remembered) and `deploy.sh check-environment <name>` checks a release against it without config or writes. `config.yaml` never holds overrides (`render.validate_config` refuses `overrides`). [Contract](COMPONENTS.md#environment-overrides-the-targets-environment-file). `MOUNTS` (container -> container path: source) is release-owned the same way (`deployment/mounts.py`), with two kinds of source told apart by `mounts.secret_reference`: a component file under `files/` is rendered (same placeholders and value rules as `ENVIRONMENT`) into the Secret `<component>-<container>-files`, mounted from the added Pod volume `<container>-files`; a secret file, exactly `@@secret:<id>/<key>@@` of the component's own `SECRET_FILES` (backlog 80), mounts that existing Secret unchanged (no copy, no substitution or decoding; binary files keep their bytes) from one added Pod volume `<id>-mount` per Pod, and counts as a use of the Secret. Selected Secret keys (`deploy.check_selected_keys`: `mounts.check_keys` names the `MOUNTS` line, then `render.check_secret_keys` for manifest `items[].key`) are checked by `validate` and by `prepare` and `install` before their first write; not by `init-config` or the dev preflight of `dev/demo-credentials.sh`, which run before credentials are delivered. Every file is mounted read-only (`subPath`), in regular and init containers. Refused before writes: unknown container, non-absolute or already mounted path, taken volume name; for files: missing or outside `files/`, duplicate file name, unknown settings, undeclared or foreign secrets; for secret files: text around the reference, undeclared or foreign Secret, a key the sources do not provide. [Contract](COMPONENTS.md#one-config-file-per-component-configdefaultsyaml). |
| Public settings | `PUBLIC_ORIGIN` and `HTTPS_PORT` are set only in the gateway's `config.yaml`. Every other component (normalized `public_from`) reads them from there at init-config (validation only), validate, install and registration staging (`catalog.operator_config`, `catalog.gateway_settings`), and in dev from the gateway's effective dev config; its own `config.yaml` or `config.defaults.yaml` may not set them. No other setting is shared. Errors name the setting, the file and the gateway, never values. Every install renders again, so changing the gateway's values takes effect by reinstalling the components. Reserved names (`PUBLIC_HOSTNAME`, `SECRET_FILES`, `VOLUME_FILES`, `SECRET_TEMPLATES`, `ENVIRONMENT`, `MOUNTS`) are documented in docs/COMPONENTS.md, "Reserved configuration names". |
| Public origin from containers | Containers reach the public origin through the proxy's host name in the product network; `IP_ADDRESS` only publishes the host port. Dev `kube play` and Quadlet's Service environment select the source/release-local `quadlet/containers-hosts.conf` via `CONTAINERS_CONF_OVERRIDE`: `base_hosts_file = "none"`, `no_hosts = false`. Podman must generate localhost/container entries while excluding host `/etc/hosts` lines, without editing normal user/system configuration. `spec.hostAliases` remains refused to protect network DNS authority. Certificate tooling refuses a retained web certificate for a different requested name. The prior `--no-hosts` implementation passed 472/472 matrix steps and functional loopback checks, but three PROD images could not resolve localhost. The replacement passed focused whoami 46/46 and normal 125/125 at `e99c6be`, plus operator-reported manual DEV/PROD localhost/loopback checks. Dev restarts use `dev/dev.sh restart <pod>...`, which selects the same override; a plain `podman pod restart`/`start` without it is not covered by the pass. [Contract](COMPONENTS.md#reaching-the-public-origin-from-a-container), [evidence and retest](../acceptance/RESULTS.md). |

Before the first real customer installation, existing dev/lab installations may
be discarded; no migration code, aliases or old-layout fallback are required for
the current changes (including items 20, 21, 54 and 64). After the first real customer
installation, incompatible changes must provide a migration and verification
procedure that preserves customer data and credentials. This temporary exemption
must not become a permanent no-migration policy. Older backlog exemptions apply
only to the pre-customer phase. This does not remove normal restart/redeploy/retry or data-retention requirements within
the supported model.

Evidence: `acceptance/RESULTS.md` holds only the latest real results for the
current code; each run replaces its row. Older reports and results live in the
git history and never count as verification of newer code.

### Known gaps

Open gaps only; a resolved gap is removed (its history is in git).

| Gap | Owner |
| --- | --- |
| Upgrades from earlier code are lab-verified from tools 0.3.25 and 0.3.32 (`--upgrade-from`, on `31efa77`) for platform, identity, app1 and help on P1. Not verified: the delivery on a real server, app2, app3, an environment file, P2, an interruption during the upgrade, and an upgrade that changes the platform or identity version. Deliveries with Identity before 0.4.16 have no ordinary upgrade | [Backlog 108](../BACKLOG.md#1082-upgrade-from-real-historical-deliveries) |
| The whole catalog delivered and running together, app3 through the manual included (`--whole-catalog`), is lab-verified on `f1935dc`, P1. Not verified: P2, an upgrade of the whole catalog and an interrupted first installation of it | [Backlog 108](../BACKLOG.md#1087-deliver-and-run-the-whole-catalog-together) |
| Recovery from each refusal, a real full disk included, is lab-verified (`--recovery`, on `c978b2c`) for platform, identity, app1 and help on P1. Not verified: a full system disk, a disk that fills between two writes of one installation, a full disk during an uninstall, an environment file (so also the refusal for several uninstalled components in one, backlog 115), app2, app3 and P2 | [Backlog 108](../BACKLOG.md#1084-follow-each-refusal-through-recovery) |
| Giving up an install that never starts is lab-verified for an upgrade whose init container fails, and for an interrupted first installation after a reboot, whose unit systemd does not know (`--recovery` `17-*` and `19-*` on `36374ef`). Only product tests cover giving up an app whose container crashes after its start, and an app's own pods that outlive its unit | [Backlog 118](../BACKLOG.md#118-a-release-that-cannot-start-blocks-a-newer-platform) |
| Replacing a certificate in use (HTTPS, the signing PFX, an app's own) follows the manual's "Replace a certificate": the refusal in step 7 names the files, the operator moves them away, and the same command takes the new ones. Lab-verified on P1 (`--recovery` `20-*` on `36374ef`); going back to the old files, an expired certificate, another CA and an environment file are not. Nothing warns before a certificate expires, and nothing checks that a new HTTPS certificate fits its key or name before the restart. Other credentials in use cannot be replaced | [Backlog 45](../BACKLOG.md#45-production-pki-from-the-certificate-provisioning-tool) (45c), [108.6](../BACKLOG.md#1086-review-lifecycle-and-operator-experience-independently) |
| A reboot during an upgrade can start the old application with new import files. The product owner accepted this risk. Retrying cannot undo database changes. Recovery from a consistent pre-upgrade backup still needs verification. | [Decision 119](../BACKLOG.md#119-a-restart-can-combine-an-old-application-with-a-new-import-archive), [backup and restore](../BACKLOG.md#3-database-backup-and-credential-recovery-procedures) |
| Sequences of operations (`test_sequences.py`) run on a simulated host. Not covered: an environment file, Identity and its registrations, a new major platform version and a write that stops halfway. Three chosen sequences, two with a reboot in an unfinished installation, are lab-verified on P1 (`--recovery` `17-*` to `19-*` on `36374ef`); repeating an interrupted installation directly after a reboot is not | [Backlog 108](../BACKLOG.md#1085-exercise-repeatable-sequences-of-operations) |
| PostgreSQL data mount and explicit Secret items mapping restrict supported layouts | Backlog 7 |
| The dev state check (backlog 100): `03-dev-state` passed on Podman 5.8.2 (`normal-3af785a`) with running pods and a pod without infra; a pod on several networks and a stopped pod in the real `podman pod ps --format json` listing have product tests only (shape taken from the Podman 5.8.2 source). By design it does not cover standalone containers, Secret-only collisions or two checkouts with identical pod names and network | [Backlog 100](../BACKLOG.md#100-detect-an-inconsistent-podman-development-state-before-startup) |
| YAML readers other than `render.config_layer` (manifests, image discovery's `config.defaults.yaml`, the text-preserving `environment.load`) can end with a Python traceback that shows the value for some constructor or escape errors | [Backlog 94](../BACKLOG.md#94-sanitized-failures-from-every-yaml-reader) |
| Malformed `SECRET_FILES` or `VOLUME_FILES` values in `config/dev.yaml` (a number, boolean, list or text) are refused with one `ERROR:` (`render.dev_yaml`, backlog 93.1); product tests only. The ordinary configuration paths of 93.1 are lab-verified, last in `normal-2a87271-r3` and `renamed-2a87271-r3`; the refusal itself runs before any Podman command, and the lab does not trigger it. | [Backlog 93](../BACKLOG.md#93-simplify-configuration-loading-manifest-processing-and-single-component-install) |
| An invalid declared version or a linked `component.yaml` has product tests only (backlogs 89 and 99). Dev without component versions (backlog 90) was last lab-verified in `normal-9a8d241` by removing the source `VERSION` files; since backlog 99 the `03-versionless-*` steps remove the `version` key instead, and their lab run is pending | [Backlog 99](../BACKLOG.md#99-component-version-and-image-declarations-in-one-componentyaml) |
| A missing tools module makes `<product>-admin` end with Python's "can't open file" instead of an `ERROR:` line (the manual describes the symptom and its repair); `rpms.tools_content()` does not cover the generated `WRAPPER`, `TOOLS_SPEC` and `GUARD`, so a change to them alone reuses the published tools RPM | [Backlog 91](../BACKLOG.md#91-a-clear-message-when-a-tools-module-is-missing) |
| The content ID in release names (backlog 109.3) has product and harness tests and a trial with real RPMs in a container, no lab run. The server cannot yet take other content under an installed version and build, and also refuses the same content built at another time | [Backlog 109.3](../BACKLOG.md#1093-rebuild-a-component-and-confirm-replacement-on-the-server) |
| Backlog 95 is lab-verified by the full matrix on `2a87271` (every scenario builds with `./build-bundle.sh` and installs the release RPMs; component-only builds). Product and harness tests only: the refusals before any pull (no `rpmbuild`, a release tree with a link or special file, a descriptor that differs from the build's), the tools' content record against a concurrent run, a `dist/delivery/` that cannot be removed, and an uninstall retry reported from its uninstall record | [Backlog 95](../BACKLOG.md#95-simplify-version-reporting-independent-component-builds-and-rpm-only-delivery) |
| A composed image reference with an empty path part (`registry/docker//team/web:1`) passes validate, prepare and the build, and a manifest key with an image placeholder is shipped by a build (both predate 97.2) | [Backlog 98](../BACKLOG.md#98-check-composed-image-references-and-manifest-keys-before-a-build) |
| Builds of one component version (backlog 88) are lab-verified, last in `identity-2a87271-r3`; a concurrent build of the same number and an interruption at any other moment than after build 42's descriptor have product tests only, and a `dist/` without hard links is untested (no dedicated message) | [Backlog 88](../BACKLOG.md#88-several-builds-of-the-same-component-version) |
| Target environments (backlog 85) are lab-verified on `443b571` (`--whoami`: the file on the target and the API registration through it; normal: the app1 upgrade with the `lab` file; `--rpm-manual`: the manual's environment, uninstall and `dist/delivery/` steps). `--whoami` steps `10-environment-plain`, `-records`, `-rotate` and `-pending` (lab-verified in `whoami-443b571`) cover option C's refusal, invalid environment records, another API secret line for the same version and a pending API with a changed file. Product tests only: the same refusal when an installed component's record is missing (both commands stop before any change), an option C refusal triggered by a real upgrade, a rotated secret line with other bytes | Backlog 85 |
| fapolicyd 1.4.x can deny a Podman launch (`pattern=ld_so`, `203/EXEC`) after a subject cache slot collision once PIDs exceed `subj_cache_size`; seen twice in the lab, both times a healthcheck with PID 16988 (`normal-fcd1680`, `renamed-0582238-20261224-0734`); the mechanism was provoked on PROD with 1.4.5 (10 of 10 starts in an active process's slot denied, 0 of 6000 in another). In the same test 2.0.1 deferred 3000 events and denied nothing; other loads are not tested. No product remedy; the remaining risk is accepted | [Backlog 96](../BACKLOG.md#96-fapolicyd-ld_so-denials-from-subject-cache-slot-collisions-above-pid-subj_cache_size) |
| fapolicyd 1.4.5 can deny one of the runtime account's units while it starts at boot; the repeated start is lab-verified with a provoked failure (`--rpm-manual` on `fadec15`, P1 and P2), by hand after a real denial outside a boot (1.4.5, P2), and after two real denials at boot of the account's `user-runtime-dir@` (`33847b3`, P2). With 2.0.1 the units started after fapolicyd was ready in six reboots; an account without the product's `After=` was denied. A denial still makes a lab run NOT CLEAN | [Backlog 111](../BACKLOG.md#111-fapolicyd-can-deny-a-user-manager-at-boot) |
| A strict umask (`077`, `027`): `077` for the administrator and the runtime account is lab-verified in the `--rpm-manual` runs on `fadec15` (P1 and P2: host preparation, installation, upgrade, interruption, credentials and tools repair); `027` has product tests only; the fixed matrix with `022` is CLEAN PASS on `fadec15` and `255796f` | [Backlog 104](../BACKLOG.md#104-install-and-run-correctly-under-a-strict-umask) |
| The disk warnings are estimates. Lab-verified, and large enough, for a first installation and an upgrade with everything on one disk (`33847b3`). Not measured there: `/tmp` or `/var/tmp` on a file system of its own. The runtime command does not count the temporary room for a complete component that is installed again | [Backlog 116.2](../BACKLOG.md#1162-offer-a-read-only-readiness-check) |
| Server preparation on a minimal OL9.8 VM used OS installation media. That run covered missing packages, fapolicyd and DNS. The site's package availability and the revised instructions for a configured package source still need verification. | [Backlog 116.1](../BACKLOG.md#1161-establish-the-starting-point-and-the-offline-package-path) |
| Demo apps connect to PostgreSQL as the image's superuser | Backlog 35 |
| Demo containers run as container root without `securityContext` or resource limits | Backlog 36 |
| Accepted exposure: Secret-derived env values are visible to the service user/root in runtime inspection and process environments; use file mounts when the app supports them | Backlog 41; [contract](COMPONENTS.md#secret-values-in-environment-and-mounts) |
| Credentials are not encrypted at rest (sources, rendered YAML, Secret volumes, Identity keys) | Backlog 37 |
| The first command of an installation (`<product>-tools.rpm` by one exact path, without the signature setting) and the forms for a copied delivery are lab-verified on `48b6f51` (`--rpm-manual` and `--install-probe`, P1 and P2). Product tests only: an interruption of the first installation at each transaction. Outstanding: an operator who follows the manual alone | [Backlog 114](../BACKLOG.md#114-simplify-the-first-offline-installation-for-administrators) |
| Release RPMs are unsigned in phase 1 | Backlog 69 phase 2 (signatures checked against the product's own key); interim protections in the release authentication contract |
| Production installation as an existing login account with product files outside the home | Backlog 69 RPM flow: the manual's commands lab-verified literally on fapolicyd P1 and P2 (`--rpm-manual`: real SSH login, stops, interruption, upgrade, retirement, tools repair); the fixed matrix installs every release with `<product>-admin`; human verification remains item 68; a reboot with a fresh login remains item 67 |
| One self-contained procedure usable without Linux expertise or oral assistance | Backlog 65–69; the RPM manual (backlog 69 WP5) has an [AI walkthrough](../acceptance/OPERATOR-REVIEW.md) with five open findings (medium identification, the long tools command, editing `config.yaml` with `vi`, offline OS packages, mounting not done by a person; the manual's other blocks, `umount` included, passed literally in `--rpm-manual` on P1 and P2, where the lab loop-mounts the image instead of the device and mount lines). Unassisted human trial remains outstanding (item 68); earlier assisted installation and automated matrix results do not close this gap. |
| A host `/etc/hosts` line mapping the public host name to loopback is copied into containers, so backends cannot reach the public origin (`IDX10204`) | Backlog 76: original public-origin/loopback checks and 472/472 matrix steps passed, but PROD localhost failed in three images. Dev/Quadlet now select the bundled `base_hosts_file = "none"` policy through `CONTAINERS_CONF_OVERRIDE`; requested lab scope complete at `e99c6be`: focused 46/46, normal 125/125 and operator-reported DEV/PROD localhost/loopback checks. Direct DEV Podman restart requires the explicit override (the first attempt failed without it); `dev/dev.sh restart` supplies it, and the whoami smoke steps use it. [Evidence and retest](../acceptance/RESULTS.md) |

## 2. Challenge demo assumptions

For component-model changes, verify both a renamed product (for example gateway,
login-service, orders, inventory and manual) and a minimal worker with no gateway,
Identity, public URL, database, certificates or apps directory. Use declarative
configuration and application inputs, not patches to generic deployment code.
Other changes should use the relevant focused cases, not automatically run every
possible scenario.

| Variation | Expected result |
| --- | --- |
| Add/rename a selected component | No Python component-list edit; validate safe IDs rather than silently rewriting them. |
| Exclude a component | No implicit render/build/install or image validation of that directory. |
| Remove a service definition | Remove its component directory/catalog entry and adjust YAML dependents; repeated builds exclude stale outputs. Installed production state remains until explicit uninstall. |
| Invalid image in an unselected directory | Selected build is unaffected. |
| Gateway/help only | No Identity or app-database requirement. |
| Empty/missing apps directory with external images | No implicit demo build or provisioning. |
| Configured PVC or Secret binding | Same effective values in validation, preflight and runtime. |
| Alternative resource kind/wrapper | Consistent supported lifecycle or clear rejection before side effects. |

Distinguish component IDs, image names, resource names, public URLs and OIDC
client IDs. Explain deliberate protocol constraints; do not infer generic support
from fixtures that repeat demo names. For supported Podman behavior, consult the
project's supported-version evidence and verify runtime where necessary.

## 3. Trace information across the lifecycle

| Information | Trace to review |
| --- | --- |
| Component/dependencies | Source declarations -> bundled metadata -> install checks -> durable installed metadata -> upgrade/uninstall checks |
| Manifest values | Effective config -> placeholder replacement -> validation/preflight -> selected Secret keys (`deploy.check_selected_keys`; `render.materialize` checks them again before generation, because they depend on files) -> materialized documents -> YAML serialized once by the caller (dev: after config and the removal of the earlier dev registrations, before import archives, new registrations and `build/install.yaml`; install: after credential generation, before the images are loaded, the pending record, metadata, registrations and the component's YAML; backlog 93.2) -> runtime |
| Database password | Declared source -> existing-volume check -> allowed generation -> Secret -> server and client |
| Route/client | Declaration -> planned change -> pending state -> persistent registration -> import -> owner restart/check -> acknowledgement |
| API secret | API's `SECRET_FILES` + identity's `ApiResources__<n>__ApiSecrets__0__Value` line -> catalog mapping in Identity's descriptor -> staged membership and declaration check -> generation -> private registration -> `<identity>-apis` (owner render or YAML rewrite) -> API then Identity restart -> acknowledgement |
| Volumes | Validated resources -> installed YAML -> durable uninstall plan -> scoped deletion |
| Images | Selected manifests including init-containers -> registry pull/local availability -> archive -> offline load -> availability check |

For each trace, identify the authoritative source, validation point, derived
representations, persistence boundary and deletion behavior. Check that all
consumers use the same effective values. Installed dependency/owner information
must remain usable without the original source catalog or sibling release.

## 4. Review removal and failure paths

- The selected release's registration set is authoritative for that component.
  Removing a route/client must update active indexes/imports; omission of an
  unrelated component from the source catalog must not delete its registrations.
- Persist required owner work before writes/deletions can hide its necessity.
  Retry in a fresh process with the same persistent state, including after
  import-write, service-restart and subsequent-check failures.
- Reject invalid declarations before side effects whenever validation does not
  require generated bytes. Do not promise rollback of arbitrary I/O failures or
  delete existing credentials as cleanup.
- Preserve config, credentials and database volumes on ordinary uninstall.
  With --delete-data, remove only the selected component's relevant state/data.
- An uninstall that stopped is finished by the same command, also after a reboot
  and after the rendered YAML is gone. Every attempt stops the unit and checks unit
  and pods (`deploy.stop_service`). A failed systemd or Podman query stops it and
  keeps the pending record; it is never read as absence.
- `deploy.sh uninstall --delete-data` deletes every `<id>-*` volume Podman lists,
  also those only an earlier release declared, before it clears
  `state/pending-operation.json`. That record is the only one of an unfinished
  deletion. It blocks other work and `--remove`, and holds the data choice, which a
  retry must repeat. Without it, a later command never deletes data that was kept.
- `<product> --uninstall <component>` only delegates to the newest installed release's
  `deploy.sh uninstall`. Every installed release must therefore do the above and read
  this record, since any of them may answer `status`: do not mix them with releases
  from before it. A change to the record after the first customer installation
  needs a migration.
- Volumes are deleted by name, so Podman must answer for the product's own storage.
  `layout.select` and `host.local_podman` drop the login's Podman settings, and
  the runtime command's `podman` calls get the product's XDG paths (`service_run`).
- Component IDs that are another ID plus `-` are refused on a host, also
  against uninstalled components (`host.check_names`); volume ownership is
  decided by that prefix alone. `deploy.sh uninstall --delete-data` checks it again
  before the first change (`deploy.check_volume_names`). The administrator command refuses before the
  package is installed (`admin.check_new_names`), since a package that was never
  activated cannot be removed and could block the removal of what it requires.
- `<product>-admin --remove <component>` is the only way the newest release is
  erased. Targets come from the argument and the RPM database, never from the
  account. `tools/removal_check.py`, run as the account before each erase, can
  only veto; its answer is one of `admin.ANSWERS`, nothing else it wrote is
  shown, and a timeout, failed query, unreadable path or invalid record keeps
  the packages. It runs once more after the last erase, which then
  needs the uninstall record, of which the release and the tools accept exactly the
  same bytes; a damaged one keeps pending work and packages. Root reads a remaining
  release's `requires` only from a root-owned regular file. Remaining dependents' packages and
  packages outside the product are checked before the first erase. Automatic
  retirement is unchanged.
- An uninstalled component returns through the runtime command in the recorded
  version and build or newer; in an older one only when a successful query finds
  neither `state/<id>` nor an `<id>-*` volume and nothing is unfinished
  (`runtime.check_not_older`). No record of the deletion is kept: the state
  itself decides. After the last refusal and before any new data, the uninstall
  record is set to the accepted delivery (`accept_older`), so a repeat continues
  and a still older delivery is refused. A direct `deploy.sh install` and an
  external database are not covered.
- An API that leaves an environment is uninstalled, which removes its value from
  Identity. Identity's own release lines may name an API the file does not list;
  an override's may not (`catalog.environment_descriptor`). A returning
  component named with `--environment` is preceded by an installed Identity that
  lacks the environment's effect (`runtime.install`), or it would be installed
  unregistered.
- Refuse conflicting retry flags/operations clearly. Never acknowledge or remove
  another operation's pending work.
- An unfinished install blocks every other component, so `<product>` finishes it
  first. When its newest release needs a newer version of what is installed, the
  release that began it does so (`runtime.resumed_release`);
  `<product>-admin` keeps that package until then (`admin.keep_reason`).
- `uninstall` of that same component gives the install up (`deploy.uninstall`): one
  replacement of the pending record turns it into the uninstall, with the owners the
  install had not restarted. Before that, the uninstall record is set to the newest
  version that can have changed the data (`deploy.removed_delivery`). Partly written
  registrations of the component are not read, except that links are refused.
  Dependents still refuse, and another component's unfinished install is never given
  up.
- Every uninstall reads the installed marker and the uninstall record before its first
  change. After the stop it asks Podman: pods that are left, or a query that fails,
  stop it with its pending work and before any file goes (`deploy.stop_service`). A
  unit systemd has not loaded (exit 5) is accepted only then. Pods are never forced
  away.
- When a field, layout or placeholder leaves the product, search `acceptance/`
  (lab code and harness tests) for it in the same change and add it to
  `REMOVED` in `acceptance/test_removed_concepts.py`. Harness fixtures are built
  from the real code, not written by hand (backlog 78,
  [acceptance README](../acceptance/README.md#local-checks-of-the-test-harness)).
- An acceptance check must prove what it reports. A new or changed check names
  the product defect it catches and has a local negative test that fails when
  exactly that defect is present (for example: the wrong password fails for
  another reason, a rendering is consistently wrong, Identity still accepts a
  removed client). Checks written as `assert` do nothing in optimized Python, so
  the shared HTTPS checks in `dev/` refuse to start there. Expected values come from the scenario's inputs or
  authoritative state, never from the product output under test. A failing
  lab run is fixed in the product or by making the check more precise, never
  by widening what the check accepts.

| Registration change | Extra owner restarts |
| --- | --- |
| None, with no pending work | None |
| Route only, including removal | Route owner |
| Client only, including removal | Client owner |
| Both | Both owners |
| Pending work from a prior failure | Owners with unfinished work |

These are additional registration-owner actions, not a claim that the selected
application never restarts. Sibling applications must not restart as a side effect.

### Questions for a server that is already installed

For a change that affects installation, upgrade, removal, stored state or a refusal,
answer these in the review, each with its evidence level (section 5) or as a gap:

1. Which real earlier release was upgraded, and from which commit? A release built from
   today's code with a higher number is not an earlier release.
2. What happens from a partial installation, on a repeat, after an interruption at each
   change, and after a reboot before the repeat?
3. What if the operator decides differently the second time: other components, another
   answer, data deleted instead of kept, an older or a newer delivery?
4. What happens on removal and on reinstallation, with the data kept and deleted?
5. What happens when something on the server grows old or is lost: a certificate that
   expires, a key that must be replaced, a file missing after a restore?
6. For each refusal: who acts, with which command in the manual, and does **exactly the
   same command** pass afterwards? Follow the remedy through the code. A remedy that
   another check refuses is a dead end, also when both messages are right on their own.
7. Which assumptions do the tests share with the code? Name one that a real host could
   break, and how it would be noticed.

A refusal without a supported way forward is a finding, even when refusing is right. It
gets a remedy in the manual, or an explicit product decision that there is none.

## 5. Assess evidence, including the tests themselves

Review shared assumptions between tests and implementation. A mock accepting any
volume name does not verify that the correct volume was inspected. Tests repeating
only shipped component names cannot demonstrate configurable names. Assert the
arguments and state transitions relevant to the contract, not just exit status.

| Evidence | What it establishes |
| --- | --- |
| Unit/product tests | Validation, planning, command arguments, file changes and injected failure/retry behavior |
| Acceptance-harness tests | Scenario wiring, assertions and failure reporting |
| Real acceptance runs | Actual Podman/systemd, mounts, init-containers, proxy, OIDC, database and persistence behavior |
| AI operator walkthrough | Missing instructions, assumptions and comprehension barriers found by following the manual literally; neither runtime verification nor proof of human usability |
| Unassisted human trial | Observed ability of a person in the target audience to complete the tested tasks with that manual/version; record time, mistakes, stops and explanations needed, without generalizing beyond the trial |

Run `python3 -B tests/run.py platform --isolate` for platform coverage without
application source or shipped component declarations; `demo` covers shipped apps
and `all` runs both groups. See tests/README.md for offline prerequisites.

Use fresh isolated fixtures, and fresh processes for retry coverage. Add focused
regressions for fixed defects. Component-model work also requires runnable real
acceptance scenarios for renamed apps, not just renamed fixture strings. Implement
and document scenarios even if the current agent cannot run the lab. Record exact
commands/prerequisites and mark unexecuted scenarios as outstanding. Never reset
unrelated environments.

Use existing project test and CI conventions for appropriate automated gates.
State which checks actually ran, with results and scope. Do not claim green CI,
real container verification or new enforcement merely because a guide was added.
Record real runs only in `acceptance/RESULTS.md`, replacing the earlier row.

## 6. Mandatory understandability review

For implementation work, explicitly review the final affected flow separately
from automated checks. Assess whether a moderately experienced Python
developer can understand the flow, diagnose a failure, change a rule and
test the change without relying on an advanced AI agent. The developer
should be able to answer these questions without guessing hidden conventions.

1. Where does the authoritative component/config model come from, and what
   metadata is derived for bundles and installed state?
2. What is validated before writes, generation or host actions? Which checks
   necessarily require generated bytes?
3. Which functions decide the work, and which perform side effects?
4. Why is their order safe, and when is completion recorded?
5. What durable state lets a new process resume after each failure boundary?
6. Which behavior is explicitly demo/application-specific, and why?

Trace one successful operation and one failure/retry relevant to the change,
naming functions and state ownership. Prefer small named functions, explicit data
and ordinary control flow. Comments should explain why constraints/order matter.
New or changed comments and docstrings follow [AGENTS.md](../AGENTS.md)
"Source code comments and documentation": no backlog or task references,
and the reason is stated in the comment itself.
Keep the current module structure as a starting point. A small helper can be
justified by readability; a plugin system, class hierarchy or generic transaction
engine is not required by the current findings.

Pick a likely maintenance task as required by [AGENTS.md](../AGENTS.md).
Before and after the change, show where a developer would edit a rule,
what else must agree and how to verify a retry. If the combined changes
create competing rules or hidden ordering, simplify the affected path.
Explain what became easier and what still needs care. Passing tests alone
cannot establish this.

### When a failure needs more code

Keep confirmed defects separate from optional improvements. Require a
concrete scenario for any new mechanism. Assess severity separately from
the proposed response. Give the trigger, what was
observed or inferred, the likely impact and the existing way out. Say when
frequency is unknown. For an unusual failure, compare the maintenance cost
of automatic recovery with stopping safely and giving a workable next step.

Recommend a fix now or later, a documented manual procedure, recovery from
backup, or acceptance without further action. Distinguish a proposal from a
recorded product owner decision. Revisit accepted risks when evidence or
requirements change. Keep existing protections while a decision is pending.

A restore is viable only if it has been tested for the affected data,
credentials and installation state, and the downtime and possible loss of
changes are acceptable. It cannot undo disclosure of a secret. See
[the interrupted upgrade decision](../BACKLOG.md#119-a-restart-can-combine-an-old-application-with-a-new-import-archive)
and [the outstanding restore test](../BACKLOG.md#3-database-backup-and-credential-recovery-procedures).

## 7. Mandatory operator and procedure-understanding review

This is a separate assessment in addition to code review, the developer-facing
understandability review in section 6, and automated acceptance tests. The target
operator is a human administrator or installer with limited Linux experience,
not a developer who knows the implementation. Ordinary setup, installation,
checks, upgrade and recovery should be quick and correct using **one simple
manual**, without oral assistance, an AI agent or knowledge of the internal
architecture.

Start on an installed Oracle Linux 9 server with working storage, networking
and administrator access. The site owns OS installation and package sources.
Check the path with packages already installed and the path with missing
packages available through the site's configured `dnf`. If availability is
unknown, the manual must say who confirms it and where to resume. Keep
product delivery media separate from OS provisioning. Trace the operator's
work through the first HTTPS check.

Apply this review to changes affecting operator commands, prerequisites,
diagnostics, recovery or instructions, including documentation-only changes.
For other changes state why operator impact is not applicable. Keep separate
outcomes for the AI walkthrough and human trial; never treat one as the other.

### Procedure checklist

- Every step states machine, user, required access, command and expected result.
  Make account/machine switches explicit, including a fresh SSH session.
- Commands can be copied directly after a single, clearly explained substitution
  step. Collect replacement values in one place and use one consistent example;
  do not assume remembered shell variables, functions or working directories.
- Check prerequisites before changes. Explain exactly how to remedy a missing
  prerequisite, who does it and which command resumes the procedure. Identify
  checks that necessarily happen later and the partial state they can leave.
- Put all ordinary task instructions and necessary credential-path choices in
  the one manual, in execution order. The operator must not assemble a sequence
  from other documents. Linked documents may explain design and advanced topics.
- Errors explain what failed, the operator's next action and the next command
  to run, with its machine/user context. An internal exception name or a generic
  instruction to inspect configuration is not enough.
- Explain recovery after interruption and which commands are safe to repeat,
  which preserve existing work, and which must not be repeated blindly.
- Common diagnosis must not require displaying or sharing passwords, private
  keys, tokens, complete connection strings or unfiltered potentially sensitive
  logs. Give bounded safe diagnostics and say what can be shared.
- Ordinary tasks require few commands and account switches. Record command and
  manual-edit counts per task. If the manual becomes complicated, assess and
  document whether the tool or workflow needs simplification; adding more prose
  or hiding many manual steps in a large pasted script is not sufficient alone.

### Paper manual and closed networks

Assume the operator may follow a **printed** manual in a closed lab, possibly
at a console only, and may hold both the administrator and runtime accounts.
Ordinary steps must be typeable without copy/paste: short commands, prompts
with defaults instead of long option lists, digests and fingerprints compared
rather than typed, and account switches by a real login, not `su -` or
`sudo -iu`. Record typed characters as well as commands per task. A procedure
that only works by pasting large blocks has a finding (backlog 69).

### Two separately documented assessments

1. **AI walkthrough:** start only from the manual's stated prerequisites and
   follow the commands in order, including success and interruption/retry paths.
   Do not fill gaps from source code, architectural knowledge or earlier chat.
   Record the first blocker and any downstream conditional findings: missing
   steps, hidden assumptions, ambiguous terms and Linux knowledge beyond the
   audience. Identify the manual revision, tasks, step references, findings and
   remedies, and distinguish static reasoning from commands actually executed.
2. **Human trial:** a person with limited Linux experience uses the same manual
   on a fresh disposable test host without oral assistance. Record the tested
   revision, declared starting state, relevant experience, tasks, elapsed time
   (separating machine waits where possible), errors, stopping points and every
   requested/received explanation. Record actual command/edit counts. If help is
   supplied, mark that task assisted, fix the procedure and repeat the affected
   task unassisted. If no qualifying trial took place, explicitly report
   **outstanding verification**, with the intended tasks and starting state.

Store both assessments with the change's acceptance evidence and link them from
the relevant backlog item. Use pass, findings or not performed per assessment;
do not infer a human pass from an AI pass, an assisted demonstration or green
automated tests. A human pass is scoped to its tested tasks/manual/host. Do not
declare the operator flow customer-ready while required human verification is
outstanding or unresolved findings prevent unassisted completion.

### Independent walkthrough on an installed server

Neither assessment above starts from a server with history. When a change affects what
an operator does there, one of them must. The reviewer has not worked on the change and
gets only:

- a goal in the operator's words, for example "add Identity and Help, and keep
  everything that is there";
- a lab server where an earlier release has been used, with accounts to log in with;
- the new delivery, the manual and the worksheet.

Keep back the source code, the backlog and what is expected to go wrong. The one who
prepares the server knows it, so that person is not the reviewer; an AI agent runs in a
directory without the repository. The reviewer stops rather than improvises. Record the
starting release, the first blocker, commands, role changes, time, and the final checks:
the goal, the data and the credentials from before. State whether a person or an AI did
it, and whether the commands ran on a real host. `--walkthrough` prepares such a server and
checks it afterwards ([description](../acceptance/README.md#a-reviewer-does-the-upgrade)).

### Same procedure in manual and acceptance harness

Automated acceptance must execute the same preparation command and operator
flow as the manual. Use shared command blocks or a checked mapping from manual
step IDs to executable harness commands, with tests that fail on drift; a
comment saying the flows are equivalent is not a gate. Cover initial
execution, repeated execution and continuation after interruption, plus real
SSH login as the runtime account without sudo or manually injected login/XDG
environment. The first-run path must include the documented tool bootstrap.
Today this is `--rpm-manual` (`acceptance/manual_run.py`: the manual's step
IDs mapped in `STEPS`, checked by `acceptance/test_manual_run.py`).

The harness may reset disposable VMs, deliver test artifacts and provision a
lab-only SSH key. Its declared starting state may supply documented OS/account
prerequisites. It must not independently create product directories, pin keys,
populate journal/drop-in/bootstrap state or call lower-level preparation helpers
to bypass manual steps. If a prerequisite is absent, test the same diagnosis,
documented remedy and continuation rather than silently repairing it in the
harness. Keep fault injection outside protected release code and retain trust
rules. Record test infrastructure separately from the operator's procedure.

These tests establish execution and retry behavior for the documented path.
They do not establish that a human finds the manual understandable or quick.

## Delivery and maintenance

For each change report: relevant contracts, findings/fixes, meaningful regression
evidence, code-understandability outcome, separate AI operator and human-trial
outcomes (or justified non-applicability), and remaining gaps. Mark non-applicable
areas briefly rather than inventing work. Do not fix unrelated backlog items as
incidental scope expansion. Documentation-only work needs consistency/link checks
and git diff --check, not runtime tests merely to satisfy this template.

When closing a known gap, update its status/reference here and in the backlog,
linking to actual verification where available. Keep contracts here as the shared
source; backlog items add task-specific requirements instead of copying this
guide wholesale. Update tests and existing CI gates as implementations land.
