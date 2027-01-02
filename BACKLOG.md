# Backlog

Use [the review guide](docs/REVIEW_GUIDE.md) for product contracts, lifecycle
review, evidence levels and the required understandability check. Follow
[AGENTS.md](AGENTS.md) when implementing or reviewing these tasks.

Planned work, not implemented behavior. Each item requires separate implementation
and verification. Item numbers are stable references, not execution priority.

## Next priorities (2027-01-02)

1. [109. Build production RPMs in an unprivileged container](#109-build-production-rpms-in-an-unprivileged-container).
   109.1 is done: each release holds its images as one OCI layout. The builder
   container (109.2) is done. Next is [109.3](#1093-rebuild-a-component-and-confirm-replacement-on-the-server),
   rebuilding without shared history and confirming replacements on the server.
2. [116. Prepare a physical server](#116-prepare-a-physical-server-for-offline-installation)
   and [68. Run the human operator trial](#68-human-operator-trial-on-a-fresh-vm).
   Start with a working Oracle Linux 9 server. Follow the printed manual
   through product preparation, first installation (114) and the HTTPS
   check. Record VM and physical server results separately.
3. [3. Back up and restore an installation](#3-database-backup-and-credential-recovery-procedures).
   Test recovery from a pre-upgrade backup before relying on it at a customer site.
4. [108.3. Keep a lab host with history](#1083-keep-a-lab-host-with-history).
   Carry the same data across successive deliveries and upgrades.
5. [45c. Certificate renewal and expiry](#45c-renewal-and-expiry-medium-after-item-39).
   Warn before expiry and verify a replacement before restarting the service.

## Status

Open items follow, newest first. Finished and superseded items were removed on
2026-10-31; their full text is in the git history (`git log -p -- BACKLOG.md`).

| Item | Title | State |
| --- | --- | --- |
| 1 | Deploy maintainability refactor | done |
| 4 | Migration from retained monolithic 0.1.x installations | superseded |
| 6 | Runtime connection strings for existing .NET images | superseded |
| 8 | Rename core to platform | done |
| 9 | Extract Identity into a separate component and bundle | done |
| 11 | Plan an explicit retained core-to-platform migration | superseded |
| 12 | Rename component credential paths | done |
| 14 | Tighten app credential delivery and remove unused API secret | done |
| 15 | Remove obsolete legacy layout refusal checks | done |
| 16 | Combine secret generation and file delivery declarations | done |
| 17 | Use an init container for database preparation in one demo app | done |
| 18 | Move proxy configuration out of apps and use stock nginx from YAML | done |
| 19 | Remove branches whose changes are already in main | done |
| 20 | Make components and bundles declarative instead of hardcoding demo names | done |
| 21 | Fix manifest validation gaps and removal of obsolete registrations | done |
| 23 | Explicit side-effect-free validation command for YAML, secrets, volumes and placeholders | done |
| 25 | Smaller follow-ups from the item 20 review | done |
| 26 | Make reserved configuration names and shared settings visible | done |
| 27 | Declare the product name instead of hardcoding `myproduct` | done |
| 28 | Clarify the `install_standalone` docstring | done |
| 29 | fapolicyd denies systemd's Podman launch just after a trust update | done; the remedy leaves a residual risk, see item 96 |
| 31 | Refuse component IDs that are prefixes of each other | done |
| 32 | Move registration and pending-record code out of deploy.py | done |
| 33 | Refuse Secret item keys that no source provides | done |
| 34 | Wait for healthy containers after install and upgrade | done |
| 38 | Sign bundles so the target can authenticate them | done |
| 40 | One version file per component in its own directory | done |
| 41 | Build Secret and ConfigMap values from templates at install time | done |
| 43 | Separate reusable platform tests from demo application tests | done |
| 46 | Prevent root host preparation from following service-user symlinks | done |
| 56 | Add component-specific dev configuration overrides | removed again by backlog 77 (no per-component dev file) |
| 58 | Clarify global dev overrides of owner-shared settings | done |
| 61 | Verify Secret-derived environment values in init containers | done |
| 70 | Provision a component's CA trust chain from the environment's PKI | done |
| 71 | Add a .NET and TypeScript demo app that signs in through Duende | done |
| 72 | Register API resource secrets with Identity | done |
| 76 | Reach the public origin from containers when the host maps it to loopback | done |

## 119. A restart can combine an old application with a new import archive

**Risk accepted by the product owner, 2026-12-31.** No change to the installer
is planned for this case. Revisit the decision if a customer requires recovery
without restoring a backup or cannot accept the downtime or loss of changes
since the backup.

An external review of `e69c1d4` identified an existing risk. An upgrade
replaces the import archives, then the YAML, then the unit file. If power
fails after the archives change but before the YAML changes, systemd can
start the old application with the new release's `VOLUME_FILES` on reboot.
For example, the old application could run new SQL against its database.

The installer must still support retrying interrupted installations. It
does not guarantee that all files switch releases together. Repeating the
command cannot undo database changes already made by the application.
If data may be inconsistent, keep the service out of use, restore the
installation to a consistent pre-upgrade point and repeat the upgrade.
[Item 3](#3-database-backup-and-credential-recovery-procedures) must demonstrate
that recovery before a customer site relies on it. The simulated host in
`test_sequences.py` does not check archive contents.

## 118. A release that cannot start blocks a newer platform

**Done 2026-12-29 (tools `0.3.50`), lab-verified on `3066124`
([result](acceptance/RESULTS.md#a-release-that-never-starts-backlog-118)).** Found the same day by
[108.5](#1085-exercise-repeatable-sequences-of-operations), in a product test.

An app was installed, but its containers never became healthy. The unfinished install
blocked every other component. If the supplier's correction came with a newer platform
that the corrected app needs, nothing could go first: the app needed the platform, the
platform waited for the app, and `myproduct --uninstall` asked to finish the install.

**Decision (product owner, 2026-12-29):** `myproduct --uninstall <component>` gives up
an unfinished install, with data kept unless `--delete-data` is given. The operator
then upgrades the platform and installs the app again. It is one known command, and a
way out when no correction exists. Not chosen: installing the platform while an app's
install is unfinished, which needs a record for two unfinished operations.

- Giving up an upgrade removes the earlier version too. It cannot simply run again: the
  new version can have changed the data. The uninstall record therefore names the
  version that was given up, and an older delivery is refused while the data is there.
- The code is in each release's `deploy.sh`, not only in the tools. A release built
  before this refuses as it did, and changes nothing.
- A platform or Identity upgrade that never starts cannot be given up while others
  need it. It needs no other component, so its correction can be installed directly.
- The journal line of an uninstall says `removed <version>`, no longer `removed
  installed`, since an install that was given up never completed.

An independent review before the merge found, and these are fixed with tests:

- an uninstall could finish while pods were left, when systemd did not know the unit;
- a damaged uninstall record was found only after the data was deleted;
- with an environment file, a component that was coming back after an uninstall could
  not be finished by the ordinary command (also in 108.5's correction);
- a linked client file was no longer refused, and the installation was reported as
  given up before that was recorded.

Product tests stop a first install and an upgrade at every change and give each up, and
stop the giving up at every change and repeat it.

In the lab, `--recovery` `17-*` has a release whose init container really fails, then
`--uninstall`, the newer platform and the corrected release
([description](acceptance/README.md#recovery-from-each-refusal)). Not run there: an app
container that crashes after its start, which has only product tests for giving up.
Giving up a first installation has since passed there too (`19-*`).

## 117. A repeated delivery warns about credentials already in use

**Done 2026-12-29 (tools `0.3.42`), lab-verified on `f1935dc`**
([whole catalog, P1](acceptance/RESULTS.md#the-whole-catalog-in-one-delivery);
[the manual, P1 and P2](acceptance/RESULTS.md#first-installation-from-one-exact-file-name)). Found while building
[108.7](#1087-deliver-and-run-the-whole-catalog-together) and confirmed by an
independent review. When an administrator runs `sudo myproduct-admin /mnt`
again with the same delivery, the same credentials are copied to `incoming/`
once more. `myproduct` then installs nothing, but warns for each component that
`incoming/` holds delivered files it does not use yet, and names a command that
installs the component again. The files are identical to those in use, so an
operator who follows the warning restarts the component for nothing.

The runtime command now compares the files, because only its account may read
`state/`. When all of a completed component's delivered files match those in
`state/`, it removes the copies from `incoming/`, so no extra copy of a private
key stays there, and it writes nothing in `state/`. The warning remains for a new
or different file and for an uninstalled component; files that cannot be checked
get a warning with the cause.

Limits, accepted: matching files do not prove that a running container uses them
(the manual says when to install the component again), and with an environment
file only its components are looked at.

`--rpm-manual` had delivered files that matched and required the warning. It now
removes the platform's certificate first, so that a file really is missing.
`--whole-catalog` requires that the repeat gives no warning and leaves no copy.

## 116. Prepare a physical server for offline installation

**High priority, open. Scope agreed with the product owner on 2026-12-31.**
The site supplies a working Oracle Linux 9 server with storage, hostname,
networking and administrator access. Firmware, partitioning, OS installation
and initial network configuration are outside the product's scope.

Start with an administrator with limited Linux experience, the site's account
and network details, a trusted delivery and the printed
[production manual](docs/PRODUCTION-INSTALL.md). Follow product preparation
through the first successful runtime installation and HTTPS check. Preserve
support for existing OL9 servers. Require no Internet or preinstalled product
helper.

**Confirm package availability at the site.** The working assumption is that
the required OS packages are already installed or available on the server
through approved, configured local or internal sources. The site provides
these sources and signature checks. If neither option is available, the
system administrator supplies the prerequisites before the operator resumes.
Keep OS media setup out of the product procedure. Product deliveries may
still arrive on a DVD or USB stick or be copied to the server.

[114](#114-simplify-the-first-offline-installation-for-administrators) starts
with the OS prerequisites in place. Find out what it takes to get there.
Today the tools RPM itself needs Python, PyYAML, util-linux, rpm and dnf
([rpms.py](rpms.py)). The installed administrator command therefore cannot
diagnose every missing prerequisite before its own installation.
Keep the existing automation in [prepare-host.sh](scripts/prepare-host.sh)
for directories, subordinate IDs, SELinux labels, systemd and the firewall.
Do not ask the operator to repeat that work by hand.

### 116.1 Establish the starting point and the offline package path

1. Compare a newly installed minimal OL9 server with the lab baseline.
   Identify packages needed before the tools RPM, checks at step 3 and
   work the product already automates.
2. Verify the printed steps with all packages installed and with packages
   available through the site's configured `dnf`. Check that an unavailable
   package leads to a clear handoff and retry. Preserve signature checks.
3. Use the worksheet to confirm the login account, public name, certificate,
   address and port. Include a real login check.

**Earlier evidence, 2026-12-28.** An AI agent used OS media on an emulated
VM ([results](acceptance/RESULTS.md#minimal-server-from-the-ol9-dvd)).
The table below describes that trial. The site's package source, physical
server, accounts and the revised operator procedure remain unverified.

What a "Minimal Install" of OL9.8 (393 packages) has, and what it lacks. The
baseline column follows from the
[lab preparation](acceptance/README.md) and earlier runs; the snapshot itself
was not inspected:

| Subject | Minimal server | Acceptance baseline | Who supplied it in the trial |
| --- | --- | --- | --- |
| Needed by the tools RPM | `python3-pyyaml` missing; `python3`, `util-linux`, `rpm`, `dnf` present | installed online before the snapshot | administrator, from the DVD |
| Needed before step 3 | `podman`, `fapolicyd`, `rpm-plugin-fapolicyd`, `policycoreutils-python-utils` missing, and `shadow-utils-subid`, which came with `podman` | the same | administrator, from the DVD |
| Oracle's signing key | file present, not in the RPM database: dnf refuses every package | imported by earlier online use | administrator |
| fapolicyd | installed neither started nor enabled; `subj_cache_size = 4099` | active; the harness sets the cache | security administrator |
| **`/etc/resolv.conf`** | **absent when no DNS server is configured; no component can start** | present, so the lab never sees it | system administrator |
| Default route | may be absent; then step 7 asks for the IP address without a suggestion, unlike the manual's example | present | network administrator |
| SELinux, firewalld, sshd, chronyd, sudo | enforcing and active | the same | the OS installation |
| Persistent journal, subordinate IDs, port, directories, linger | absent | absent or set by the harness | the product (step 3) |

Problems found:

1. **Fixed in tools 0.3.39.** Without `/etc/resolv.conf` step 7 failed in Podman (`failed to stat
   resolv.conf path`) after a preflight that passed. The preflight now stops when
   the runtime account cannot read the file, and the manual's error table has the
   remedy. With DHCP or a static address, with or without a gateway, NetworkManager made no file until a DNS server was set. An empty file
   was enough, also after a reboot.
2. Before step 2 can work, `python3-pyyaml` must be there, so the preflight cannot
   name everything. The manual now says so and prepares the packages first.
   **Fixed in tools 0.3.41:** missing packages hid the preflight's other checks. It now
   skips only what needs a missing program, and says so.
3. **Fixed in tools 0.3.39.** A server without fapolicyd was told to start it and got
   a raw `[Errno 2]` for its settings file. The preflight now names `fapolicyd` and
   `rpm-plugin-fapolicyd` with the other missing packages.
4. **Fixed.** The manual gave no command for installing the packages or starting
   fapolicyd.

The OL9.8 DVD supplied the packages in that trial. This establishes what
was missing on the minimal VM. It does not establish what the site supplies.

### 116.2 Offer a read-only readiness check

**Done 2026-12-29, in the ordinary preflight (tools 0.3.48); lab-verified on `33847b3`
([result](acceptance/RESULTS.md#five-runs-on-33847b3)).**

**Decision (product owner, 2026-12-29):** no separate `--check`; the ordinary preflight
is extended instead. The tools come with the delivery, and a directory with only the
tools RPM already works with `sudo myproduct-admin <directory>`: it runs the whole
preflight and stops on any problem. If there is none it also prepares the server, warns
that no release is installed and ends with `PASS`. `--check` would only have added the
same answer without preparing the server.

- The checks of fapolicyd's settings, of journald's and of the account name all their
  problems, not only the first.
- Another program that listens on the HTTPS port on every IPv4 address stops the
  preflight. On one address, or on every IPv6 address, it gives a warning: the runtime
  user chooses the product's address in step 7, and the kernel does not say whether an
  IPv6 listener takes IPv4 too. On a prepared server the runtime account's own
  listeners count as the running product, so another program of that account is not
  found there.
- Too little free disk space gives a warning before anything is installed: about twice
  the size of the releases that are not installed yet, and the largest once more in
  `/var/tmp`. Space on a shared file system is added up. It is an estimate, because
  images share layers, so it never stops. dnf still refuses packages that do not fit.
  It was large enough in a first installation and an upgrade in the lab.
- These warnings are repeated just above `PASS`.

Left out: the journal's and the delivery copy's space, local addressing, name resolution
and the clock. The public name and the address are first chosen in step 7; the login
check in the browser after it tests them. The clock is not checked anywhere.

The administrator's estimate counts packages that are not installed, so it is gone when
step 3 is repeated. The runtime command therefore makes its own before it changes
anything: the images of the components that are not complete, in Podman's storage, and
the largest archive once more in `/var/tmp`, or in the runtime user's `TMPDIR`. It only
warns, and goes on. A complete component that is installed again is not counted,
although Podman may need temporary room for it too.

Lab-verified on OL9.8:

- the port occupied, on fapolicyd P1 and P2 (`--rpm-manual`);
- little disk space, and step 3 repeated before step 7 (`--recovery`);
- the highest disk use
  [compared with the estimate](acceptance/RESULTS.md#disk-use-beside-the-estimate-backlog-1162).
  Step 3's warning asked for more than the two commands used together: 5450 against
  4130 MiB for the whole catalog, 2210 against 1570 for an upgrade. A repeated
  installation of platform used 45 MiB in `/var/tmp` that is not estimated.

The estimate is kept as it is: a closer one would have to read the layers of every
image, for a warning that stops nothing.

The original task:

Evaluate `sudo myproduct-admin --check` after tools installation, before a
component delivery is available. Reuse the normal checks and account/port
selection. Report all independent problems together, who fixes each, how to
retry and which checks could not run. Distinguish blockers from warnings.
Return failure for unmet required checks. Do not install, repair, retire,
write product state, copy credentials, change policy or restart services.

- Check OS packages, services, SELinux, fapolicyd, journal and account.
  Keep ordinary installation self-checking even after an earlier pass.
- Show free space on the filesystems backing the product, temporary files,
  journal and delivery copy when known. Use existing parent paths on a new
  host. Count shared space once. Include simultaneous old and new releases
  during upgrades. Separate measured space from estimates and defer
  delivery-specific sizing until the delivery is known. Relate failures to
  [108](#108-test-upgrades-and-recovery-on-existing-installations).
- Check local addressing, name resolution, HTTPS port use and clock where
  possible offline. Avoid false failures when the public name differs from
  the host name, the product already owns the port or no external time
  source is reachable. Identify what needs a later end-to-end check.

### 116.3 Evaluate optional changes with the site administrator

These are proposals for separate decisions. Keep them out of the read-only
check. First measure which manual steps actually cause difficulty.

- For a low fapolicyd subject cache, compare the manual edit with an
  explicitly approved correction. Show the proposed change and restart
  impact first. Preserve other settings, provide recovery on failure and
  verify the service afterwards. Never weaken security rules.
- Consider offering local runtime account creation only where site policy
  permits it. Preserve centrally managed accounts, the separate login and
  the existing restrictions on privileges. Never collect or log passwords.
- Leave OS provisioning, including any Kickstart profile, to the site.

### 116.4 Evidence and completion

- Use negative tests for each check and verify that a check leaves the
  host unchanged. Cover a missing tool alongside an independent failure,
  shared and separate filesystems, insufficient space, an occupied port,
  a prepared server, an interrupted installation and a clean repeat.
- Start on an installed OL9 host. Exercise both package cases in 116.1
  without preconfiguring the product. Record the starting profile, approved
  package sources, corrections, commands, edits, account switches and active
  time. Verify that no Internet access is required and product RPM installation
  uses only the delivery. Separate simulated checks, VM results and physical
  host evidence.
- Use the ordinary preflight in 116.2. Preserve the two first-use
  administrator commands in 114 and the single command for upgrades.
  Include the new preparation tasks in
  [68](#68-human-operator-trial-on-a-fresh-vm). Record human assistance and
  outstanding physical verification explicitly. Do not close on a prepared
  VM or an AI walkthrough alone.

## 114. Simplify the first offline installation for administrators

**High priority, open. Implemented and lab-verified 2026-12-28; the operator trial
remains.**
The delivery holds the tools as `<product>-tools.rpm` (`dist/rpm/` keeps the
versioned name), the manual prints one form for a copied delivery and one for
a medium, and the setting that turns dnf's signature check off is only in the
lines for an accepted exception and for repair. `--rpm-manual` now also installs
and upgrades from copied directories on a reset server without tools;
`--install-probe` requires the refusal where signing is required and the refusal
of older tools. The interruption points of 114.2 are product-tested with the retry
and a clean repeat (`test_admin.py`); a stop is only simulated there. The tools RPM's content is unchanged (0.3.37).
[The five runs on `48b6f51`](acceptance/RESULTS.md#first-installation-from-one-exact-file-name)
(`--install-probe` and `--rpm-manual` on P1 and P2, `--renamed-product`) were CLEAN
PASS, and all but the last passed again on `606e6b2`. Two [AI trials](acceptance/OPERATOR-REVIEW.md) of the printed commands from a
copied delivery led to clearer copying, editing and deletion in the manual. Still
needed before closing: the comparison in the
[operator trial](#68-human-operator-trial-on-a-fresh-vm), as
[114.4](#1144-evidence-required-before-closing) says.

Revisit the first command in
[106](#106-one-installation-command-per-role). Keep the existing procedure
until a replacement is chosen and verified.

### Product owner decision (2026-12-27) — option A for 114

Support a fresh offline Oracle Linux 9 server with the documented OS
prerequisites and **no preinstalled product tools**. The first delivery
must include the tools needed to install the product. Do not require a
custom server image, a site helper or a separate tools delivery beforehand.

- From the copied delivery directory, two short administrator commands
  are acceptable on first use. The first installs the tools. The second
  installs the delivery and prepares the host.
- Once the tools are installed, use one administrator command for ordinary
  installations and upgrades. The command handles a tools upgrade itself.
  After an interruption, resume from the actual installed state.
- Preserve offline operation, host security policy and the separate
  runtime login. The command below is a technical recommendation.

Option A here describes the starting state of the server. It does not
select the script proposal called alternative A in item 106.

### Recommended procedure for 114

**Technical recommendation (2026-12-27).** Apply this design to the
implementation and verification work below. The current
[production manual](docs/PRODUCTION-INSTALL.md#2-install-the-tools-new-server-only)
remains authoritative until the replacement has passed review and lab
verification. The examples here are for the proposed delivery layout only.

The administrator is standing in the trusted, unchanged copy of the
delivery. No mount or unmount is needed. On a known new server run the
first line, inspect DNF's proposed transaction, then confirm only if the
sole product package is `myproduct-tools` and the operation is a new
installation. Stop on any unexpected package, replacement, removal or
downgrade. Wait for DNF to finish successfully before typing the second line.

```sh
sudo dnf --disablerepo='*' install ./myproduct-tools.rpm
sudo myproduct-admin .
```

- On a prepared server, including upgrades, **run only the second line**.
  Keep the delivery in place until the final admin `PASS`. On first
  preparation expect the existing account and port questions. The runtime
  user then logs in separately and follows the existing environment steps.
- When unsure, try the admin command. If it cannot start, use the repair
  table. Never infer absence from “command not found” alone. After a stop
  between the two commands, try admin first. Never repeat the whole pair
  blindly. No `-y` in the manual.
- For actual media substitute `/mnt/myproduct-tools.rpm` and `/mnt`
  respectively. Preserve read-only, `noexec` operation. Only mount and
  unmount actual media. Do not introduce a separate product mode for copies.

The copied-directory tools line drops from 87 to 56 characters with
`myproduct`. It removes the package glob and the normal need to type
`--setopt`. The remaining option disables all configured repositories.
The operator must still type the quoted star exactly. Measure typing
errors on paper in [68](#68-human-operator-trial-on-a-fresh-vm). Character counts alone
cannot establish that the usability problem is solved.

**Signature policy and the existing phase 1 exception.** Accept only
deliveries that stayed in trusted hands. Explain before step 2 that the
packages are unsigned and the installed admin still uses the explicit
override in `tools/admin.py`. Where signing is required, stop unless the
security administrator has accepted the existing exception for the whole
installation. Do not advise changing host configuration. A signature error
is not an instruction to disable checks.

Keep the following **exception only** in the troubleshooting section for
sites with that explicit approval and `localpkg_gpgcheck=1`. Use it only
after checking that tools are absent or in the manual's checked upgrade
case. If RPM policy still refuses, stop and contact the security
administrator. Never retry automatically or use `--nogpgcheck`.

```sh
sudo dnf --disablerepo='*' --setopt=localpkg_gpgcheck=0 install ./myproduct-tools.rpm
```

For identical-version repair, retain the existing, explicitly documented
phase 1 `reinstall` procedure with the same approval boundary and the
exact filename. Do not add a second exception to the admin command.
Leave a clear point before package installation for
[69 phase 2](#69-paper-first-installation-for-closed-networks) to verify
the product key against the independent fingerprint and authenticate
the RPM with that key. Neither an arbitrary imported key nor a digest
alone establishes product identity.

### 114.1 Evidence and choice of approach

Analysis against `5e2d383`, tools 0.3.35. Product requirements and the
DNF decision in [69](#69-paper-first-installation-for-closed-networks)
rule out requiring a preinstalled helper or a local product repository.
Use the existing administrator command once the tools RPM supplies it.
The administrator cannot use code inside that RPM to install it initially.

**Local comparison, 2026-12-27.** Tested without root using DNF 4.23.0
on Debian, RPM 4.20.1, isolated RPM databases, the real unsigned cedar
tools RPM and synthetic prerequisite providers. Applied the CLI options,
loaded repository metadata, resolved the transaction and checked local
package signatures via DNF's Python API. The enabled test repository used
only a local `file://` path. These are solver and signature results.
No DNF transaction, sudo, OL9 policy or network traffic was tested here.

| Candidate or case | Observation and decision |
| --- | --- |
| Plain `dnf install ./cedar-tools.rpm` | Tried to load metadata from the enabled unavailable repository despite all dependencies being present. Reject. |
| `dnf -C install` | Failed with an empty cache and a required enabled repository. With populated metadata it selected a repository provider for missing `python3-pyyaml`. Reject even when the server is disconnected. |
| `--repo=@commandline` | DNF rejected the unknown repo. Do not rely on an internal package origin as a repo ID. |
| `--disablerepo='*'` and the exact file | No enabled repositories. Selected only tools with prerequisites present. A missing provider caused a dependency error even with repository metadata available. Keep this option. |
| Strict local signature checking | The unsigned RPM failed the signature check. The existing explicit override allowed it in this fixture. Keep the approved exception separate from normal use. |
| Installed 0.3.35, delivery 0.3.35 | Install selected nothing. Reinstall selected the tools file. Preserve a separate repair procedure. |
| Installed synthetic 0.3.36, delivery 0.3.35 | Install still selected the older RPM. The historical OL9 probe P-3 actually downgraded newer tools. The new name does not prevent this. |
| Missing file or link | A missing path failed. DNF followed a synthetic symlink. Use a fresh, trusted directory of regular files. DNF cannot enforce the later admin command's link checks. |

[DNF command options](https://dnf.readthedocs.io/en/latest/command_ref.html)
and [local package policy](https://dnf.readthedocs.io/en/latest/conf_ref.html)
explain the distinction. Keep DNF for both steps.
[Oracle's DNF guidance](https://docs.oracle.com/en/operating-systems/oracle-linux/software-management/sfw-mgmt-AboutDNFUtility.html)
also advises against using RPM directly for installation. RPM queries
remain useful for repair.

**Why a fixed delivery name.** With a valid component named `tools-api`,
shell expansion of `./cedar-tools-*.rpm` produced two files. DNF selected
both `cedar-tools` and `cedar-tools-api-1.2.3-1` when given those two RPMs.
This would put a component in the tools transaction before preflight.
Printing an exact versioned path would fix selection but requires a
version-specific sheet. The stable name allows a reusable printed command
and unambiguous selection in a supplier-built delivery. It does not
authenticate a renamed file. Never merge deliveries into a shared folder.

**Why no supplier script.** The 106.0 P1/P2 lab on `ff657e3` refused
direct execution on the `noexec` ISO. Running the script through `sh`
worked even on P2 but would execute supplier code as root before phase 2
could authenticate it. Copying a script does not solve that. Do not
replace the script with a supplier-controlled root command file, DNF
configuration, alias or RPM scriptlet.

**Reuse check.** In a disposable prototype the renamed product `cedar`
built the real `tools-api` release and a byte-identical `cedar-tools.rpm`
copy. A tools-only build published just the same stable name and returned
the versioned archive path. From a path containing spaces, the existing
admin entry with `.` installed the release once across two calls on a
simulated host. Earlier checks using a renamed copy also covered older and
newer installed tools, unreadable releases and credentials only. The
fixture preinstalls tools and captures restart. None of this replaces a
fresh-host installation test.

The prototype passed all 96 existing admin tests. The initial 117-test
run had four assertion failures and three errors from the old delivery
names and two direct callers of the changed copy function. After adapting
those tests and the bundle and renamed-product expectations, all 71 tests
in `test_rpms`, `DeliveryTests`, `test_bundle` and `test_product_changes`
passed in the disposable copy. The prototype is not part of this commit.
Manual and acceptance harness changes remain to be implemented and tested.

### 114.2 Preserve the installation and retry rules

Use this table as test cases for the chosen procedure. Observe the RPM
database and transactions, host files, credentials and printed next step.
A successful exit alone missed the downgrade in P-3 (0.3.14 to 0.3.13).

| Starting condition | Required outcome |
| --- | --- |
| No tools, complete delivery | Install only the intended product tools package first. No component transaction before admin preflight. Ask account and port once on an uninterrupted run. |
| Tools absent, wrong directory, missing or ambiguous tools, credentials alone, or a missing OS dependency | Give a specific next action. Locate the correct directory, request a complete delivery or obtain the named OS dependency from the site administrator. No arbitrary RPM choice, network fallback or component changes. |
| Same healthy tools, with or without a prepared host | Run the admin command. Skip unchanged packages. Do any unfinished host preparation. Reuse the prepared account and saved port when available. |
| Installed tools older | Let the installed admin validate the delivery and decide. For an accepted upgrade install tools first, restart, preflight again and only then install releases. Preserve directory, answers and verbose flag. |
| Installed tools newer than those delivered | Refuse downgrade. Request matching or newer tools. Never repeat the initial DNF line here, even after interruption. |
| Same version with different packaged content | Refuse the conflict. Ask the supplier for a new build or version. Do not treat this as local damage. |
| Same version damaged, admin starts | Exercise existing verification and repair with identical media. Check the package afterwards with `rpm -V`. |
| Admin missing or cannot start | Follow the manual's repair table. Query installed tools first. Distinguish absent, same, older, newer and multiple results. A query failure or missing executable alone is not proof of absence. Stop on uncertainty. |
| Prepared host, credentials only | Preserve the existing hand-over and repeat. No installation, repair, preflight or retirement. Never print credential values. |
| Interrupted transaction or restart | End the process, then start a fresh one. Check actual installed state. After successful tools installation continue with admin. If damaged, use repair. Preserve existing data, permissions and credentials. |

Inject stops before DNF, after tools commit but before admin starts,
at tools restart, after the release transaction and before host preparation
finishes. Check the retry, then a second clean repeat. A new process can
ask again if answers were never persisted. Do not promise rollback of a
completed tools transaction when a later preflight fails. Keep one admin
command running at a time. No new state file or completion flag is needed.

### 114.3 Implementation handoff

Read [AGENTS.md](AGENTS.md), [the review guide](docs/REVIEW_GUIDE.md),
[the manual](docs/PRODUCTION-INSTALL.md) and this item. Implement the
selected procedure in the following order. Keep each change with its
tests. The proposed command applies to new deliveries. Existing media
must use their matching instructions. Do not add alias files, migration
logic or automatic format detection.

#### A. Publish one exact tools path

1. Add a regression in [test_admin.py](tests/platform_tests/test_admin.py)
   using a copy of the `AdminFixture` product with the only component
   renamed from `worker` to `tools-api` before `write_product`. Use the
   real RPMs. Assert that the new delivery has exactly the release and
   `cedar-tools.rpm`. Compare bytes with the versioned archive, check
   `rpm -qp` and reject a symlink in the test. The old builder must fail
   this test because the exact path is missing.
2. In [bundle.py](bundle.py) get `product = catalog.product_name(ROOT)`
   once where the tools are built in each of `build` and `build_tools`.
   Keep using `rpms.tools_rpm(product, ROOT, DIST)`. In `build` pass the
   release pairs `[(path, path.name) for path in built]` followed by
   `(tools, product + "-tools.rpm")` to `write_delivery`. In `build_tools`
   pass just the tools pair in a list. Return the existing archive paths
   unchanged, `built` and `[tools]` respectively.
3. In [rpms.py](rpms.py) change just the input and copy loop of
   `write_delivery` to use those source paths and destination basenames.
   Construct the names only in trusted build code. Preserve private staging,
   `copy2`, publication by rename, umask, cleanup and failure behaviour.
   Keep `tools_rpm_file`, `dist/rpm/`, metadata, version, package payload,
   archive reuse and all release filenames intact. No new tools version
   is needed for this change. Never scan a prefix to identify tools.
4. Update both direct test callers of `write_delivery` in
   [test_rpms.py](tests/platform_tests/test_rpms.py) and
   [test_environment_components.py](tests/platform_tests/test_environment_components.py).
   Check the new delivery listings in both and in
   [test_bundle.py](tests/platform_tests/test_bundle.py) and
   [test_product_changes.py](tests/platform_tests/test_product_changes.py).
   Check full, selected, tools-only, failed and repeated builds. Retain
   checks for archive collisions and different content under one version.
   In `test_admin.py` keep the assertion that `build_tools()` **returns**
   the versioned path. Check the one published copy separately.

#### B. Keep the existing installer and change the manual

- Leave [tools/admin.py](tools/admin.py) and [tools/host.py](tools/host.py)
  alone. `scan` already accepts the product prefix and `.rpm` suffix.
  `delivered` queries the private copies. `select` checks installed state,
  `install_packages` upgrades tools before releases and `restart` reopens
  the directory. Do not duplicate these decisions or change the early
  return for credentials. Exercise `.` from a path with spaces with the
  existing fixture. Verify the captured restart arguments and simulate
  re-entry. Test the repeated command after the first successful run.
- In the manual's prerequisites, name one regular `myproduct-tools.rpm`.
  Use a clean supplier delivery with no links or stale files. In steps
  1–4 give the copy instructions first. Preserve explicit examples for
  mounted media. Keep `tools` and `admin` for the existing mounted scenario
  with exact paths. Add `tools-copy` and `admin-copy` for the two literal
  lines above. The two forms differ only by location. Preserve the
  warning before the first DNF command and explain what to check at the
  confirmation prompt. A new server is the only ordinary use of step 2.
- Update the tools-only example in step 9, “If a command stops” and
  “Repair the tools”. Keep `tools-version` for `rpm -q myproduct-tools`.
  Add `tools-file-version` for `rpm -qp /mnt/myproduct-tools.rpm` with
  the copied-path substitution. The version is no longer in the filename.
  Show what two equal package names with versions look like. Compare the
  complete name, version, release and architecture. Stop on a wrong
  product, ambiguous result, unreadable file or uncertain comparison.
  Keep the absent, identical, older and newer repair rows. Use the
  stable path in `tools-reinstall`. Add `tools-exception` for the approved
  exception, with the same location substitution. Print the next action
  for a missing dependency, wrong directory, signature refusal and
  interrupted transaction. Do not suggest the exception for an unknown
  GPG error. Keep one everyday path visible to the operator.
- Update [README.md](README.md) and the review guide's authentication and
  delivery contracts. Distinguish the archive from the delivered copy and
  the normal command from the approved exception. Preserve historical
  evidence and dates. Do not claim new lab coverage in advance.
- In [test_manual.py](tests/platform_tests/test_manual.py) and
  [test_manual_run.py](acceptance/test_manual_run.py), extract the actual
  printed blocks. Run them through Bash with a recording sudo stub in a
  temporary directory, never real sudo. Assert the complete argument list
  including literal `--disablerepo=*`, one exact path, the intended
  action and absence of `-y`. Include a renamed product, `tools-api`,
  a decoy versioned RPM, both locations and the repair command. Replacing
  the exact path by the old wildcard must fail this assertion.

#### C. Keep lab inputs and assertions honest

1. In [remote.sh](acceptance/remote.sh) change the tools match in
   `delivered_releases` to exact equality and fix the sorted
   `dist/delivery` listing. In [test_renamed.py](acceptance/test_renamed.py)
   distinguish delivery fixtures from archive fixtures. Preserve the
   versioned `release-rpm` action, `dist/release-*` and the fixed matrix's
   internal tools transfer in [acceptance.py](acceptance/acceptance.py).
   A global replacement of tools filenames will break these paths.
2. In [manual_run.py](acceptance/manual_run.py) keep versioned older
   and newer test fixtures distinct. In `tools_fixtures_script` copy
   from each clone's `dist/rpm/<product>-tools-<version>-1.noarch.rpm`.
   When assembling the first ISO copy only the selected older fixture to
   the stable destination name. For the upgrade ISO copy the explicit
   help release and current tools from the build separately, giving only
   tools the stable name. Do not copy an extra tools RPM via `*.rpm`.
   Update `declared`, image assertions and tests. Verify RPM versions
   independently of the common filename. Preserve exact content and mode
   checks, including credentials-only media.
3. Map the new block IDs in `STEPS`. Keep the mounted flow, check the
   extra repair query against the expected version and keep
   `check_tools_upgrade` strict. Exercise the copied commands from a
   separate clean starting state using the same scenario helpers. Use a
   quoted `cd` with `&&` in the **same remote shell** as each command.
   Do not assume SSH preserves cwd. Keep the DNF confirmation and
   `Complete!` checks. Check RPM state after step 2 and before step 3.
   Only tools may have been installed. Verify `journal_entry` matches
   the literal dot for the copy and the actual location for media.
   Never accept arbitrary paths or raw log text.
4. In [install_probe.py](acceptance/install_probe.py) select the ordinary
   and exception blocks explicitly in `tools_line`. Remove the old
   string deletion of `--setopt`. Retain the probe's noninteractive
   adaptation only there. In `iso` include `.rpm` files, match the
   exact stable name and require a release. Do not drop the new tools
   file by filtering on `.noarch.rpm`. Keep versioned P-3 fixture paths.
   Under P-6 require the unsigned normal attempt to fail for signing
   with tools still absent, then the authorised lab exception to succeed
   on the reference profile with the expected version and clean verification.
   An unrelated error must fail the case. P-3's deliberate misuse of
   raw DNF over newer tools is a control. Separately prove that the
   supported admin path refuses that downgrade and preserves the version.
   Update [test_install_probe.py](acceptance/test_install_probe.py),
   manual scenario tests and the acceptance README. Do not weaken audit
   or failure checks to accommodate the new filenames.

### 114.4 Evidence required before closing

Run the focused tests in the [test environment](tests/README.md), then
the full suite and applicable contribution checks. Use Python 3.6-compatible
code on the offline target. Keep backlog numbers out of code and tests.

```sh
unset PYTHONOPTIMIZE
PYTHONPATH=.:tests python3 -B -m unittest platform_tests.test_admin platform_tests.test_manual \
  platform_tests.test_rpms platform_tests.test_environment_components \
  platform_tests.test_bundle platform_tests.test_product_changes
python3 -B -m unittest discover -s acceptance -p 'test_*.py'
python3 -B tests/run.py all
git diff --check
```

- On an authorised OL9 lab run, cover a copied path with spaces and a
  read-only `noexec` ISO, SELinux enforcing, umask 0077, P1 and P2
  (`--strict-fapolicyd`). Include a renamed product. Record source SHA,
  actual versions, starting state, transactions, denials and the result
  of each retry. Check for attempted repository access with empty cache
  and an enabled controlled test repository. Never contact a public repo.
- Use `--install-probe` for comparisons and `--rpm-manual` for the literal
  workflow with real answers, login, with and without an environment,
  upgrade and repair. Before the first step verify the tools RPM and
  admin command are both absent. Run the printed bootstrap as part of the
  scenario. Record the already-installed case separately.
  A fixture with only a lower `tools/VERSION` demonstrates sequencing.
  Test older code separately for compatibility.
- In the [operator trial](#68-human-operator-trial-on-a-fresh-vm) compare
  the printed baseline and proposed procedure on equivalent fresh hosts.
  Record corrections, help, time excluding waits and whether the operator
  could recover unaided. Report separately what became simpler for the
  person installing and what the supplier or site now has to maintain.
  Keep 114 open if the original typing problem remains.

## 115. Two refusals with a misleading next step

**Fixed 2026-12-28 in tools 0.3.36; the second is lab-verified, the first is not.**
Found by 108.4. Neither lost data.

1. **Two uninstalled components in one environment file.** Each one's refusal named the
   other one's command, which was refused too. One message now names them all, with
   the order to put them back in, one at a time, each with its overrides and API
   lines. Product tests follow the message and step 9 of the manual to the end with the
   reader the releases use, also for the demo's `config/whoami.yaml` with an API. No lab
   scenario covers it: `--recovery` uses no environment file.
2. **Full disk while `myproduct-admin` copies credentials.** The operator got a Python
   traceback, which the manual gives as the sign of damaged tools. Now one `ERROR:`
   line names the file and the cause. A product test makes a real write fail and
   repeats it; `--recovery` `07-manual-admin-disk-full` did so with a full disk on
   `5d29efe`.

Close this item when the first is verified in the lab with an environment file, or
that gap is accepted.

## 113. Optional simplifications from the quality review

**Registration staging is implemented under [75](#75-make-python-lifecycle-code-easier-to-follow-diagnose-and-change) (2026-12-31), which also assesses the first two product proposals below.**
The other suggestions remain optional. These are maintenance proposals from
[110.5](https://github.com/gunstein/podman_offline/blob/a0df0ad974e57ac2ba449e98f219050c522d026a/reviews/110/110.5/README.md#developer-walkthrough--changing-the-environment-record),
not defects. That report names the functions, risks and tests of each. It
describes `1393db2`, before the fixes of 110.7, so check each proposal against the
current code first. Consider the optional proposals when changing related code. Drop any that
no longer make the code easier to understand.

Product:

- One packaged reader of the environment records for the tools and the releases,
  when the record format next changes. If sharing needs format switches, keep both
  readers and their paired tests. Not recommended now (75, slice 3).
- One index of component status per report in `tools/runtime.py`, instead of
  rebuilding it for each component. Implemented (75, C1).
- Check exported variables in `MOUNTS` files in `check-environment` too. Today a missing one
  is refused at the component's turn, when earlier components may be installed. This changes
  behavior: every listed component is checked, so a variable missing for one that is
  installed and would be left alone would block an upgrade of another. Postponed (75, D5).
- Remove the uninstall record without a delivery (one empty line), from both readers and
  `check_not_older`. It is written only if both the marker and the record are lost during an
  uninstall. Needs a product owner decision (75, slice 2).

Tests and acceptance harness:

- One acceptance-only Python file for the crash and hang checks that
  `acceptance/remote.sh` now repeats. Verify both on PROD before adopting it.
- One test helper for the secret keys that two catalog fixtures both derive.
- Explicit replies per component in the `FakeReleases` test double.

Keep the boundaries the report lists under "Boundaries to keep", such as separate
readers for root-owned and runtime-owned files.

## 112. Collect fapolicyd evidence in the acceptance lab

**Built 2026-12-24. Lab on `8285da8`: five runs CLEAN PASS, with samples from both
sides of all seven reboots ([results](acceptance/RESULTS.md#fapolicyd-in-the-runs-on-8285da8-backlog-96-111-and-112)).
Two provoked denials on PROD were recorded with the right rule, unit and owner.**
Lab only: no new operator steps, product settings or policy changes. `acceptance/fapolicyd_evidence.py` runs on PROD before
and after each reboot and at every audit check, before the check, and
`REPORT.md` summarises it ([README](acceptance/README.md)). Beyond the criteria
it records the last PID and which processes share a denied PID's cache slot
(PID modulo cache size), which [96](#96-fapolicyd-ld_so-denials-from-subject-cache-slot-collisions-above-pid-subj_cache_size)
needs. A process that ended before the collection is not seen, and its field
names are those of 1.4.5; another name in 2.0.1 shows as unavailable. An
independent review of `f1063d3` found, before any lab run, that an event only the
collection saw could still give CLEAN PASS, that private text and damaged lines
were not handled, and that `ausearch --raw` answers "no matches" differently from
`-i`. These are fixed with regression tests.

Before, a failed `audit_events check` exited the shell before the counters were
read, and the final counters belong to the current daemon. They cannot tell us
whether a process was evicted before a reboot.

### Acceptance criteria

- Collect diagnostics even if the audit check fails or the lookup errors.
  Preserve the original failure and the audit output. Report unavailable
  statistics explicitly. Missing data must never appear as zero.
- Record status before and after each PROD reboot and at the existing audit
  steps. Associate each sample with its step, boot ID, daemon PID and start
  time, fapolicyd version, profile, effective cache size, total and early
  subject evictions and maximum queue depth. Compare counters only within
  the same daemon lifetime.
- For each denial, retain the audit event and relevant journal lines with
  timestamps, PID, executable, rule and unit where available. Distinguish a
  product process, a systemd unit for the runtime account and other host
  activity. A root process can start a unit for another UID. Mark uncertain
  attribution as unknown. Keep credentials and unrelated output out of logs.
- Test clean results, denials, lookup errors, unavailable status and a reboot
  that resets counters. Include a second, unrelated denial alongside a
  recovered start. Verify both remain visible and the run stays NOT CLEAN.
  Confirm on a lab reboot that evidence from both boots survives in the report.

Keep the existing FANOTIFY, AVC and USER_AVC checks. No account, rule or
successful recovery exempts an event from the acceptance gate.

## 111. fapolicyd can deny a user manager at boot

This item was 108 on its branch until 2026-12-23; commit messages before the merge
of `main` use that number.

Status: **remedy implemented and lab-verified with a provoked failure on P1 and P2
(tools `0.3.24`, `fadec15`, 2026-12-23), which includes the changes after its
review. Recovery from a real, provoked denial was verified by hand on 1.4.5 with P2
on 2026-12-24, also that it fails without the remedy. fapolicyd 2.0.1 was tested the
same day: it has the denial too, but the runtime account's units start after it is
ready. The planned work is done; the exact cause is inferred.** Found in
`rpm-manual-p2-533a4d6-20261223-1352` (P2, `11-prod-audit`). Not caused by item
107, and no process of the product was denied. The product owner decided on
2026-12-23 to keep it a separate item: it does not hold back item 107. An
independent analysis (2026-12-23) is included below; its claims about
fapolicyd's source, the P1 rule and the packages were checked again.

### Observation

PROD, `fapolicyd-1.4.5-1.1.el9_8`, `systemd-252-67.0.2.el9_8.4`, the boot after
`11-reboot-unfinished` (journal and audit log, 2026-12-23, VM time):

| Time | Event |
| --- | --- |
| 14:13:15.916 | systemd: `Started File Access Policy Daemon` |
| 14:13:16.528 | `user-runtime-dir@1000.service` starts |
| 14:13:16.567 | PID 785 `(time-dir)` calls `execve` for `systemd-user-runtime-dir` |
| 14:13:16.575 | fapolicyd: `Starting to listen for events` |
| 14:13:16.582 | `Failed at step EXEC ... Operation not permitted` (203/EXEC), rule `pattern=ld_so` |
| 14:13:16.584 | `user-runtime-dir@1001.service` (the runtime account) starts and succeeds |
| 14:13:16.593 | `user@1000.service/start failed with result 'dependency'` |

### Cause

Most likely, not proven: fapolicyd set its watch between the kernel's opening
of the program and of its loader. Facts from the source (v1.4.5):

- A process whose first seen event is the execution of `ld.so` is taken for a
  standalone loader run (`new_event`, `subj_pattern_test`), which
  `pattern=ld_so` denies.
- `init_fanotify` sets the watches before `Starting to listen for events` is
  logged, so that line is slightly later than the start of the watch. The moment
  of the watch and of the two openings was not recorded.
- `subj_trust=unknown` only means that no earlier rule had looked the trust up.

The PIDs are far below `subj_cache_size`, so item 96's slot collision is very
unlikely and a larger cache does not help.

*Why P2.* The default rules, and so P1, have `allow perm=any uid=0 trust=1 : all`
before the `ld_so` rule, and the first matching rule decides. The denied process
is root's and its program is still the trusted systemd, so P1 should allow it.
P2 removes that rule. Not measured. A process of the runtime account itself
(`systemd --user`, Podman) has no such rule on either profile.

### Consequence

In the first run it hit UID 1000, the lab's administrator. That user manager
stayed down until the next SSH login, 1.7 s later, started it. The runtime
account's unit started 9 ms after fapolicyd began to listen.

*Second run* (`rpm-manual-p2-752917a-20261223-1605`): one such denial at each of
its two reboots (16:15:45.574, PID 787; 16:16:15.831, PID 789). After the
second, `11-user-manager` found the system `degraded` and the runtime account's
`user@<uid>.service` `inactive`. The journal was not collected, so that this
denial was for that account is inferred from the two. No service of the product
can start without that manager, and nothing retries: it stays down until
someone logs in as the runtime account or starts `user@<uid>.service`. (That
boot had no component installed; the lab has not seen an installed product stay
down.)

*Third run, the first with a denial after the remedy*
(`rpm-manual-p2-fadec15-20261223-2147`, tools `0.3.24`, NOT CLEAN for this alone):
at the last of its three reboots (22:57:59.500, PID 788) the denial hit
`user-runtime-dir@1000`, the lab's administrator again. That account has none of
the product's settings; it came back 1.2 s later, most likely through the next
SSH login. `user-runtime-dir@1001` started 1 ms after fapolicyd began to
listen, and the runtime account's manager ran without a restart
(`NRestarts=0`, `11-empty-journal`), so that boot did not show the repair of a
real denial. fapolicyd was reported started 0.63 s before it listened.

In the initial sample before the remedy, three of six P2 boots and none of
four P1 boots had a denial. Later runs are listed under Verification below.
These small samples do not establish a production failure rate.

### Vendor fix

Oracle's OL9 appstream has `fapolicyd-2.0.1-1.el9` (built 2026-09-03; read
2026-12-23). Read from the unpacked package; the lab has since run it (see
Verification), and it does not remove the denial for units without `After=`:

- its unit is `Type=notify`; 1.4.5's is `Type=forking`. The source (v2.0) sends
  `READY=1` after `init_fanotify`, so systemd reports it started only when it
  watches. With 1.4.5 systemd reported it 0.66 s too early.
- it defers an event that would evict a process still being classified, which is
  the fix item 96 asks about;
- its sample rules still have the root rule and the `ld_so` rule.

### Decided

Product owner, 2026-12-23: which fapolicyd an offline server has is outside our
control, so the product cannot depend on 2.0.1. The lab may test with it.
Consequence: an older fapolicyd is not a preflight stop.

The product owner decided the same day to build the remedy below.

### Remedy

`prepare-host.sh` makes systemd settings for
the runtime account's two units, the same on every server:

1. `After=fapolicyd.service` on `user-runtime-dir@<uid>.service`, which
   `user@<uid>.service` follows. When both starts are queued and fapolicyd
   signals readiness after setting its watches, this should prevent the
   suspected timing overlap for that account. Verify this with Oracle's
   2.0.1 package. On 1.4.5 the ordering alone is insufficient.
2. A new start after a denial, for 1.4.5: `OnFailure=user@<uid>.service` on
   `user-runtime-dir@<uid>.service`, and `Restart=on-failure` on
   `user@<uid>.service`, whose own program can be denied too, also with the
   default rules. fapolicyd watches by then. The denial stays in the audit log.

What stops working without it: a server with strict rules can stay down after a
reboot until someone logs in. Two settings are needed because two units can be
hit; `Restart=` on the first does not start the second again.

Known limits, accepted by the product owner on 2026-12-23. Each was seen with
stand-in units in a real systemd 255 (an independent review of `49e739f` found
them in the source of 252):

- Only failures that come quickly end at systemd's start limit (five starts in
  ten seconds). One that takes three seconds is repeated without end, until
  `systemctl stop user@<uid>.service`. Kept: the account has linger, so its
  manager is meant to run.
- If a stop of `user-runtime-dir@<uid>` itself fails, systemd starts the
  manager again, also after a deliberate stop.
- If a unit that `user-runtime-dir@<uid>` *requires* always fails, systemd
  repeats the start thousands of times a second. systemd's own units have no
  such requirement beyond the basic system and the account's slice, so it takes
  a setting someone adds. Not guarded: it would need another unit.

Settings files with a line `prepare-host.sh` does not write are refused, so a
server prepared by older tools gets the new settings without a manual step, and
nobody's own settings are lost.

The same review led to tools `0.3.23`: no write through a leftover temporary
link, strict content again, another product is seen in both directories, and the
lab steps require the settings in effect, the cause of each new start, the start
limit in the journal and an HTTP success. The upgrade from real `0.3.21` tools
has a product test on the file's text only: the lab builds its older tools from
the same code.

Report product recovery separately from the audit verdict. A recovered
denial still makes the run NOT CLEAN.

### Verification

- `--rpm-manual` (`11-start-faults` to `11-start-limits`, and a journal step
  after each reboot): both units made to fail once at boot, the installed
  product answers over HTTPS without a login as the account, a stop holds, a
  failure that comes quickly ends. These steps passed on P1 and P2 on `49e739f`
  and `fadec15` ([results](acceptance/RESULTS.md)). None of the six boots on
  `49e739f` had a denial; on `fadec15` one of P2's three had. None of the six on
  `8285da8` had one.

- By hand on 1.4.5 with P2, 2026-12-24
  ([results](acceptance/RESULTS.md#recovery-from-a-real-denial-backlog-111)): after a
  real fapolicyd denial in either unit, systemd started the manager again by that
  unit's own setting and the product answered over HTTPS without a login. Without
  the setting it stayed down in both cases. So both settings are needed.
- The lab administrator's unit starts at boot because the lab setup enables linger
  for that account ([README](acceptance/README.md)). That is not a product matter.

- `--rpm-manual` with fapolicyd 2.0.1 on `bdde79d`, 2026-12-24
  ([results](acceptance/RESULTS.md#fapolicyd-201-backlog-111)): P1 CLEAN PASS, P2
  NOT CLEAN. **2.0.1 has the denial too**, here for the lab administrator's unit,
  which has no `After=`. The runtime account's unit started after fapolicyd was
  ready in all six reboots. So with 2.0.1 `After=` keeps that account out of the
  interval; with 1.4.5, which reports itself ready too early, the new start repairs it.

### What remains open

No planned work. On 2026-12-29 the original denial hit the runtime account's
`user-runtime-dir@<uid>` at two reboots of one P2 run with 1.4.5, and `OnFailure=`
started its manager again both times, without a login
([results](acceptance/RESULTS.md#two-real-denials-at-boot)). Not shown: HTTPS after such
a boot, and a real denial of `user@<uid>` itself during a boot. The interval between the
watch and the kernel's two openings is still inferred, though the denials before the
ready message on both versions support it.

It hit the lab administrator's unit again the same evening, at one of three reboots on `ed501e1`
([results](acceptance/RESULTS.md#one-denial-at-boot-for-another-account)).

Any other account with linger on a customer's server can be hit in the same way,
on both versions. The product does not change other accounts. In the lab a
P2 run could therefore be NOT CLEAN because of the lab administrator alone. Since
2026-12-30 the harness turns that account's linger off on PROD after each rollback; no
step there needs it. The P2 run after that, on `f519bbf`, was CLEAN PASS. The gate stays as it is, for
every account: read the owner in `REPORT.md`.

Reopen if the runtime account is hit with 2.0.1 or a recovery fails.

Keep support for 1.4.5. Preserve fapolicyd rules, SELinux and the audit gate.
A passing rerun is no evidence that the fault is gone.

## 110. Independent product quality and robustness review

Status: **done** (2026-12-27), requested by the product owner on 2026-12-23.
The [review reports](https://github.com/gunstein/podman_offline/blob/a0df0ad974e57ac2ba449e98f219050c522d026a/reviews/110/README.md) of 110.1–110.6 are on the branch
`review/backlog-110` (`a0df0ad`), not on `main`; keep that branch. The 21 findings
are fixed and lab-verified under [110.7](#1107-fix-confirmed-defects-in-small-changes).
Followed up elsewhere: upgrades from real deliveries and a full disk in
[108](#108-test-upgrades-and-recovery-on-existing-installations), an unassisted
operator in [68](#68-human-operator-trial-on-a-fresh-vm), and the optional
simplifications in [113](#113-optional-simplifications-from-the-quality-review).

Find failures that can lose data, expose credentials, leave a server down or
give an operator a false success. Follow one delivery from build through
offline installation, reboot, upgrade, removal and reinstall. Use the
[review guide](docs/REVIEW_GUIDE.md) to check each guarantee against both the
implementation and the test that claims to prove it.

Keep 110.1–110.6 read-only in the repository. Run fault injection and mutations
in disposable copies or lab VMs. Keep fapolicyd, SELinux and the audit checks
in force. Report findings before making fixes.

### 110.1 Establish the static analysis baseline

Run the [contributor checks](tests/README.md#contributor-checks) and the
[acceptance checks](acceptance/README.md#local-checks-of-the-test-harness).
Record the revision, tool versions, commands and coverage gaps. Check Python
entry points such as `bundle.py` and shell scripts outside the usual scope.
Try additional Ruff security rules and assess whether tools such as Semgrep
find distinct defects. Separate existing findings from regressions and false
positives. Do not add runtime dependencies to the offline server.

### 110.2 Review privileged operations and secrets

Trace what root reads, trusts, writes and removes, including paths supplied by
the runtime account. Check ownership, permissions, links, temporary files and
atomic replacement. Use synthetic secrets to test error output, journals and
acceptance evidence. Include an unexpected `Environment=` line in an existing
systemd drop-in and check that refusal does not print its value.

### 110.3 Check interruption, retry and data integrity

At each persistent change, identify what a fresh process can rely on. Interrupt
installation, upgrade, uninstall and removal around those changes. Exercise
disk-full errors, missing state, reboot and retries with changed arguments,
including a missing `--environment` on resume. Verify that retained data,
credentials and unrelated components survive. Include an upgrade from a real
earlier tools revision so the test exercises the previous implementation.

### 110.4 Challenge the tests

Introduce one defect at a time in a disposable copy. For example, omit an
ownership check, ignore a failed command, remove a required systemd setting
or return the wrong release over HTTPS. Identify which product or harness
test fails and why. Check expected values against scenario inputs or
independent state. Record defects that pass undetected, tests that fail for
another reason and claims that need real Podman or systemd verification.

### 110.5 Find opportunities to simplify

Trace an ordinary operator task and a likely developer change through the
product, acceptance harness and manual. Look for steps, files and decisions
that could be removed. Keep this review read-only and report proposals in
110.6 before any changes in 110.7.

For each proposal, name the affected files and functions, explain what makes
the current code hard to maintain and show the smallest change that would
help. Estimate the effect on code size and maintenance effort, including any
new dependencies. Describe the risks, the behavior to preserve and the tests
that protect it. Flag missing coverage. Explain when keeping similar code
separate makes the result easier to understand or safer to change.

#### 110.5.1 Detect duplicated code and repeated implementation patterns

Look for copied blocks and near duplicates in Python, shell scripts and tests.
Compare variations in validation order, error handling and cleanup. Check
whether a previous fix reached every copy.

#### 110.5.2 Identify equivalent functionality across Python modules

Find functions that make the same decision even when their code looks
different. Compare how callers validate paths and ownership, read YAML,
compare versions, run commands and record persistent state. Check whether
they agree on missing, invalid and partially written inputs.

#### 110.5.3 Identify opportunities for shared functions and modules

For each candidate, show which callers could use one implementation, where
it would live and what each caller would still decide. Prefer an existing
function when it fits. Check whether sharing would require extra flags,
hidden defaults or special cases that outweigh the benefit.

#### 110.5.4 Simplify control flow and reduce function complexity

Look for deeply nested branches, long parameter lists, repeated conversions
and functions that mix planning with host changes. Trace both success and
interruption to verify that validation still precedes writes and that retries
can recover from every partial change.

#### 110.5.5 Identify dead code and unnecessary abstractions

Check unused helpers, forwarding wrappers, obsolete special cases and state
that can be derived from an authoritative source. Check command entry points,
generated scripts, packaged releases and supported integrations before
classifying code as unused.

#### 110.5.6 Simplify test code, fixtures and test maintenance

Look for repeated setup, test data and assertions that can be shared or
parameterized while keeping individual failures easy to diagnose. Simplify
test doubles that reproduce product logic. Keep expected results independent
of the implementation under test and preserve distinct failure scenarios.

#### 110.5.7 Review module boundaries and dependency direction

Trace imports and packaging across build tools, administrator commands,
runtime commands and standalone releases. Check whether embedded Python
can move into a regular module within the existing delivery constraints.
Preserve the separation between root and the runtime account. Verify that
a release still works offline without the source checkout or sibling releases.

### 110.6 Report and prioritize findings

For each finding give severity, file and line or function, trigger, expected
and actual behavior, impact, smallest proposed fix and regression test.
Distinguish reproduced failures from source-based risks and accepted limits.
Report product tests, harness tests, lab runs and outstanding verification
separately. Cross-reference existing backlog items to avoid duplicate work.

### 110.7 Fix confirmed defects in small changes

Address prioritized findings separately. Demonstrate each regression test
failing for the intended reason before the fix and passing afterwards. Repeat
the affected lifecycle checks and update the relevant contracts, manual and
evidence. Keep new automated checks only where they catch a concrete defect
that existing checks miss.

Status: **implemented and lab-verified on `083cb1b`** (2026-12-27,
[results](acceptance/RESULTS.md#product-matrix)): all ten scenarios CLEAN PASS,
app2 in its second run; its first was stopped by the fault of
[96](#96-fapolicyd-ld_so-denials-from-subject-cache-slot-collisions-above-pid-subj_cache_size). The 21 prioritized
findings are fixed in separate commits on the 110.7 branch, each with a test
that fails on the earlier code or, for a missing check, that catches the omission
in a changed copy (for the Help version in 110.4 F1 the old checks had to be run
in an adapted copy, because the test uses a new function). Two independent
reviews found eleven more defects and limits, mostly in the rewritten credential
move and the acceptance checks; the last one before the lab was a move that
deleted a generated secret whose name ends in `.partial`. They are fixed, except
that a move waiting for its lock does not notice that root replaced `incoming/`
itself; no command does that. A full disk
and an upgrade from a real earlier delivery on real hosts are not verified for
these changes; they have local tests only. Items 68, 108 and 45b stay open, and the
optional simplifications of 110.5 are now [113](#113-optional-simplifications-from-the-quality-review). An interrupted
*first* installation with an environment still has to be repeated with the same
option; the pending record does not name the environment.

## 109. Build production RPMs in an unprivileged container

**Planned, high priority.** The supplier must be able to build a customer
installation by running the project's production build in a container.
The build network is restricted. It can reach approved internal services
such as the image registry. The customer server stays offline.

### Outcome and scope

A clean job gets a versioned builder image, a checkout, the requested
components and build inputs, and registry access. Under 109.3 it needs no
earlier publication history.
It runs `./build-bundle.sh` and exports `dist/delivery/`. A second job can
start in a fresh container and repeat the build safely. An operator installs
the resulting RPMs using the [production manual](docs/PRODUCTION-INSTALL.md),
without access to the builder, registry or application source.

- Run the build as a non-root user without privileged mode, a host engine
  socket, a mounted host image store or a nested container engine. Use the
  existing product commands. Preserve direct builds and the local demo.
- Application pipelines already publish the application images. This job
  packages them. Building applications, creating customer credentials,
  signing policy, customer-specific configuration and publication to the
  organisation's artifact service remain separate concerns.
- **Try Skopeo first.** It may already be available internally. Confirm the
  actual package, version and permitted base image in the closed network.
  Crane is not used (product owner, 2027-01-01). Skopeo is not a customer prerequisite.
  The release's image format is an OCI layout (109.1).

### 109.1. Ship each release's images as one OCI layout

**Done (2027-01-02):** reviewed, and [five lab runs](acceptance/RESULTS.md#five-runs-on-9018699)
passed, an upgrade from the last releases with a Docker archive among them. Skopeo fetches registry images without a
container engine, which the restricted builder needs, and one OCI layout stores a layer that
several images use once. Each component keeps its own RPM, and no operator command changes.
The checks that remain before production use are at the end of the
[implementation](#implementation-2027-01-01).

An upgrade from an existing RPM must work. Keep existing RPMs intact. No migration
of an old release's private files. Keep customer images and credentials out of the home lab.

#### Results of the experiment (2027-01-01)

**Decided by the product owner (2027-01-01): one OCI layout per component release, as the only
format.** Crane and separate Docker archives are out. The implementation starts now, with Podman
5.8.2 as the reference. The Skopeo available at work and the customers' Podman are verified
before production use. The builder container (109.2) waits until packing and loading are
reviewed and verified in the lab. See the [implementation](#implementation-2027-01-01).

The review of this recommendation (2027-01-01) supports it, on these conditions:

| Check | When |
| --- | --- |
| `--image-layout` on the real VMs | Done: [CLEAN PASS](acceptance/RESULTS.md#image-layouts-backlog-1091) on `743cded` |
| The Skopeo version available at work | Before production use |
| The customers' oldest Podman; if older than 5.8.2, with images in both formats | Before production use |
| A representative customer component | Before production use |
| The real Artifactory with login and CA | Before production use |
| Actual disk use of build and installation | Before production use |

- Always copy from the registry with `--preserve-digests`, and stop when it fails. No
  conversion, other layout or other tool takes over.
- Images in Docker's format are accepted; suppliers need not change theirs. The OCI
  specification does not promise that every tool reads Docker manifests in a layout, which is
  why the oldest Podman matters.
- Proposed by the review: a minimum Podman version as a requirement on the customer's server.
  There is no customer installation yet, so this avoids compatibility code.
- When 109.6 covers the finished solution, remove `--image-layout` and keep these checks in
  the permanent registry scenario: wrong login, unknown CA, wrong architecture, image ID and
  `HEALTHCHECK`, another image under the tag, damaged content with a retry, and an init
  container and application started offline. The measurements stay here.

The product owner's build environment (2027-01-01): the RPMs are built in a dedicated
container, started by a Jenkins job and also on developer and test machines. All production
images are in Artifactory. The same unprivileged container must therefore work in all three
places. Local demo images still come from Podman's storage in a direct build.

Setup: a container of `docker.io/library/oraclelinux:9` (9.9) with Oracle's packages
`skopeo-1.22.2-6.el9_9` and `podman-5.8.5-6.0.1.el9_9` (`podman --version` says 5.8.2), on an
Ubuntu host. A private registry with a test CA and a password. The builder ran as UID 1000
without capabilities, with `no-new-privileges` and a read-only root, and without an engine.
The "customer" was rootless Podman with empty storage and no network, in a privileged
container. This is not a lab run: no SELinux, fapolicyd, systemd, Quadlet or `deploy.sh`.

```bash
skopeo copy --src-authfile "$auth" --src-cert-dir "$certs" \
  "docker://$image" "docker-archive:$archive:$image"
podman load -i "$archive"
```

| Question | Result |
| --- | --- |
| Podman in the same builder | Fails: `podman pull` cannot map the image's owners without subordinate UIDs |
| Several images in one archive | Skopeo refuses: `docker-archive doesn't support modifying existing images` |
| `--additional-tag` | Puts a second name on the *same* image. Load and `podman image exists` both pass, and the init container gets the application's content |
| Same content as Podman | `Config`, `RepoTags` and `Layers` equal those of `podman save -m`, for OCI and Docker images. `rpms.image_identity` is therefore the same if the entries are collected and sorted |
| Repeated export | The one archive that was exported twice was byte-identical |
| Offline load | Same image IDs, names and `linux/amd64` as the reference. Both images ran with `--pull=never` |
| Repeat, and retry after a truncated second archive | Load again with the same command |
| Changed or truncated archive | `podman load` fails, and the image is absent |
| Archive without a name, with an older image under the tag | Load and `podman image exists` pass, and the old image stays |
| Wrong password, no login, unknown CA, missing tag, registry down | Each stops with a distinct message and leaves no archive |
| Multi-platform image | Takes the builder's architecture unless `--override-arch` is given. A missing variant is refused |
| Single-platform image of another architecture | **Accepted without a message**, also with `--override-arch` |
| Digest instead of a tag, or both | Refused. The demo catalog uses tags only |
| `localhost/...` from Podman's storage | `skopeo copy containers-storage:...` and `podman save` of one image give the same manifest |

Size and time for four images of 0.9 GB together: two on the same .NET base, PostgreSQL and
nginx. One run each, on a local registry, so the times are only indicative.

| Layout | Files | RPM | Build | Offline load |
| --- | --- | --- | --- | --- |
| One archive, `podman save -m` (before) | 927 MiB | 353 MiB | 12 s with pull | 4.2 s |
| One Docker archive per image | 1144 MiB | 435 MiB (+23 %) | 9 s | 4.8 s |
| One OCI layout for all | 418 MiB | 393 MiB (+11 %) | 1 s | 10.9 s |

**Several .NET images on one base.** Five images on `aspnet:8.0`, each with 20 MB of its own
that cannot be compressed; one is for an init container. 307 MiB of layers, 211 MiB of them
shared. The Skopeo jobs fetched from the private registry, as the restricted builder:

| Layout | Files | RPM | Highest disk use of the job | Offline load |
| --- | --- | --- | --- | --- |
| One archive, `podman save -m` (before) | 307 MiB | 175 MiB | 789 MiB | 1.8 s |
| One Docker archive per image | 1151 MiB | 494 MiB (**+182 %**) | 2798 MiB | 2.4 s |
| One OCI layout | 186 MiB | 186 MiB (+6 %) | 558 MiB | 3.5 s |

The growth of the second follows from the number of images on the base, so it is
large for a customer component with several .NET services. The OCI layout grows
little whatever the number, since it has each layer once; the rest is the registry's gzip
against the RPM's zstd.

**The OCI layout needs `--preserve-digests`.** Without it Skopeo converts an image in
Docker's format: the image ID is another, and a `HEALTHCHECK` is lost without a message. With
it the layout holds the registry's own manifests, and Podman loads the same image IDs as from
`podman save`.

The scripts of `--image-layout` ran here against a real registry, builder and rootless
Podman, all in an Oracle Linux 9.9 container: every layout, all failures, and a Pod whose init
container and application came from the loaded images. With `--preserve-digests` taken out, the
build stopped because the layouts held different images. Systemd, SELinux, `dnf` on a real
server, the demo's own images and the harness around the scripts were stand-ins or absent.

**On the lab's VMs** (`743cded`, 2027-01-01, Oracle Linux 9.8, Podman 5.8.2) every step passed
for all three layouts, with SELinux enforcing and fapolicyd active on PROD:

| | One archive (before) | One archive per image | One OCI layout |
| --- | --- | --- | --- |
| RPM, five .NET images | 175 MiB | 494 MiB (+182 %) | 186 MiB (+6 %) |
| RPMs, the six demo components | 796 MiB | 796 MiB | 910 MiB (+14 %) |
| RPMs, all together | 971 MiB | 1290 MiB (+33 %) | 1096 MiB (+13 %) |
| Highest disk use of a build job | 1026 MiB | 1665 MiB | 701 MiB |
| Offline load of the five images | 4.7 s | 5.1 s | 6.2 s |
| Temporary space in `/var/tmp` during it | 290 MiB | 299 MiB | 110 MiB |

No demo component's images share a layer, so there the OCI layout only costs: 13-15 %, the
registry's gzip against zstd.

The cost in size can be estimated from the registry's manifests alone, without a download:
`skopeo inspect` lists each layer's digest and compressed size. For the four images above that
gives +22 %, against +23 % measured on the RPMs.

Not verified: a real customer component, the supplier's own Skopeo package, Artifactory and
a Podman other than 5.8.2.

#### Implementation (2027-01-01)

Where marked *tried*, checked with Skopeo 1.22.2 and Podman 5.8.2 on
Oracle Linux 9.9 in containers.

**The idea.** Skopeo writes the layout and Podman reads it. The product never writes, merges or
unpacks images. The layout names each image, so Podman can be asked for one by name.

| Place | Before | Now |
| --- | --- | --- |
| `bundle.build_release` | `podman pull`, then one `podman save -m` to `images/images.tar`, and `images.txt` | One copy per image into the OCI layout `images/`; `images.txt` stays beside it as a readable list (product owner, 2027-01-01) |
| `rpms.bundle_content` | Every file except `images.tar`; `RepoTags`, `Config` and `Layers` from the archive | Every file outside `images/`; each image's name and ID from the layout |
| `deploy.load_and_verify_images`, now `load_images` | `podman load`, then `podman image exists` per image | `podman pull --quiet oci:<release>/images:<image>` per image |
| `deploy.image_archive` | `images/images.tar` exists | `images/index.json` exists |
| `runtime.warn_space`, `admin.py`'s warning | The archive's size is the unpacked size | File sizes times three in storage, once in `/var/tmp` |

**Packing.** The place an image comes from decides the command; there is no fallback:

- A registry image: `skopeo copy --preserve-digests --override-os linux --override-arch amd64
  docker://<image> oci:<directory>:<image>`. Login and CA come from the files that
  `podman login` and Podman use already, so there is no new setting.
- A `localhost/` image, for the local demo: `podman push --format v2s2 <image>
  oci:<directory>:<image>`. *Tried:* the image IDs and a health check are kept for images in both
  formats.
- A missing Skopeo stops the build before any output, beside the check of `rpmbuild`, but not
  `--tools`. Errors keep naming the image and the login or CA, never the registry's answer.
- `dev/pull-images.sh` keeps `podman pull`: it fills the developer's storage, and is not a build.
- Run both in the release directory with a relative path. A colon in the checkout's path is
  otherwise read as the end of the path (*tried* with Podman).
- The RPM stays as it is: an OCI layout is only directories and regular files.

**Identity.** An image ID is the SHA-256 of the image's configuration, which lists the digest of
every unpacked layer. Name and ID are therefore the whole identity, and `Layers` can go. The
same image compressed otherwise is the same build; another layer under the same tag has another
ID and is refused. Reading it is about ten lines of JSON in place of the search through the
archive. The same function refuses an image that is not `linux/amd64`, since Skopeo accepts a
single-platform image of another architecture without a message. It also refuses a layout whose
names are not exactly those of `images.txt`, so a wrong copy never uses a build number. Existing `.bundle.sha256`
records stay: the release's code is part of the content, so a new build number is needed anyway.

**Loading.** Podman itself closes the gap that needed an ID check for Docker archives. *Tried:*

| Case | Podman |
| --- | --- |
| Name not in the layout, an older image under the tag | Fails: `no descriptor found for reference`; the old image is not accepted |
| Name in the layout, another image under the tag | The tag moves to the release's image |
| Missing, truncated or changed blob; no `index.json` | Fails in under a second, and the image is not loaded |
| Retry after a partial load | The same command finishes |
| Image loaded already from an old `images.tar` | Same ID, no extra storage and no dangling image |

So exit status 0 means that the name is the release's image, and reading the layout's IDs in
`deploy.py` would only repeat it. So would `podman image exists`, which accepts any image under
the name; the product owner decided to remove it (2027-01-01). The load stays where it is: after generated secrets, before
the pending record and any change of services.

**Disk estimate.** The blobs are compressed, and no file says how large they become. Measured
unpacked size: 2.3-2.7 times for the demo's components, 1.7 for the synthetic one. The
estimate is three times the size in Podman's storage: one constant in `tools/host.py` for both
commands. The warning never stops, so a guess that is a little high is enough; recording the exact size would need another
file and a decompression in the build. In `/var/tmp` Podman holds the compressed layers of one
image: 110 MiB of 186 measured, so the largest release's size is enough. `warn_space` adds up
the files under `images/` and knows no format, so new tools also handle an old release on the
same server.

**Upgrade from existing RPMs.** No code is needed, because each release brings the `deploy.sh`
that reads its own images:

- Old and new releases stand side by side. An interrupted old installation is finished by the
  old release's code.
- New tools with an old release: only the disk estimate touches the images, and it is too high.
- Old tools with a new release: the estimate says `could not be estimated` and the installation
  continues. A delivery always brings its own tools, so this is rare.
- *Tried* with RPMs of the demo's platform, Identity and app1, built before and after the
  change, both installed: the new releases' images got the same IDs, without extra storage or
  dangling images. The lab run of `--upgrade-from c3038712` added
  systemd, SELinux and the commands around the load.

**What becomes simpler, and what is added.** Gone: the search through the archive
and `Layers`. Added: Skopeo as a requirement for building, a platform
check, and the factor three. No new file, setting, state, mode or abstraction.

**Verified locally.** Product and harness tests. In Oracle Linux 9.9 containers: real builds with
both sources, the load above, the whole registry scenario, and loading on a full file system,
whose messages `--recovery` now expects.

**Remaining:** 109.2-109.6, the builder container. Then remove `--image-layout`.

**Needed from the product owner:**

- Before production use: the Skopeo version at work (nothing older than 1.22.2 has been tried)
  and the customers' oldest Podman. State the minimum in the manual's requirements, as both the
  RPM's version and the command's, which differ (5.8.5 and 5.8.2 in Oracle Linux 9.9). No check is
  needed: a Podman that cannot read a layout stops before services change.
- The customers' architecture (`linux/amd64` assumed). The question of sharing publication
  history was resolved by [109.3](#1093-rebuild-a-component-and-confirm-replacement-on-the-server).

**A gap found on the way, outside this work.** A manifest with a literal digest (`name@sha256:...`)
builds today but cannot be installed: `podman save -m` loses the name, and `podman image exists`
then fails. With a layout the digest of one platform's image works, but that of a multi-platform
list still fails at the customer. The image variables already refuse digests, and the demo has none.

### 109.2. Package the build tools and reuse the existing entry point

**Done (2027-01-02) and reviewed.** Not run in the lab: 109.6 does that, with this
Containerfile and these instructions. `builder/Containerfile` and
[its instructions](README.md#build-in-a-container). `./build-bundle.sh` runs in it unchanged. One
product change: without Podman, a `localhost/` image is refused by name before anything is built.

- No wrapper script, setting or state: the `podman run` line is the interface, and CI gives the
  same mounts in its own way (109.5).
- *Tried* in Oracle Linux 9.9 containers, with small stand-ins for the demo's images in a
  registry with a login and an internal CA, on a network without internet: the whole catalog, one
  component, a repeat, another version, `--tools` without a network, a read-only root and a missing
  login. Rootless Podman 5.8.2 ran the documented steps on a host that did not trust the
  registry's CA, with a real PostgreSQL image. Two differences: the builder was built from the
  same Containerfile beforehand and loaded, and the password came from `--password-stdin`. The caller owned and could remove
  every file.
- The builder's identity and tool versions are noted by hand here. CI records them in 109.5.
  They stay out of the RPMs' content, or a new builder would refuse every existing build.
- Not tried: SELinux labels (`:z`), a real server, and the base image and packages at work.

The task as planned:

- Supply a small Containerfile and instructions for building and identifying
  the builder from approved sources. Start with an OL9-compatible base,
  Bash, Python, PyYAML, rpm-build, Git and the selected transfer tool.
  Record the builder digest and tool versions for each release job.
  Run without public downloads or package installation at job startup.
- Mount the project at run time so the checkout supplies the matching
  scripts, templates, manifests and documentation. Document writable
  `build/`, `dist/`, temporary space, file ownership and SELinux labeling.
  Verify that the invoking user can collect the RPMs and clean up afterwards.
- Keep the existing CLI for all components, selected components and
  `--tools`. Retain `--build`, `--version`, `--git-hash`, environment
  overrides, validation order, exit codes and diagnostics. A tools-only
  build needs no registry, registry credentials or application images.
- Use the existing manifest and version resolvers, including init containers.
  Resolve only selected images and the required versions. Keep whole-catalog
  validation and secret checks. Isolate image transfer in a small function.
  Preserve the distinction between locally prepared `localhost/...` and
  registry `localhost:<port>/...`. Explain how local demos continue to work.
  If a registry-only job encounters a local image, report the offending
  reference and remedy before publication. Never silently substitute a tag.

### 109.3. Rebuild a component and confirm replacement on the server

**In progress. Product owner decisions, 2027-01-02.** 109.3a is done and reviewed.
109.3b to 109.3d are implemented and reviewed one at a time on a branch. Nothing of
this goes to `main` before the whole solution is reviewed and approved.
This replaces the plan to restore every job's publication history.
It revises the one-content rule for component RPMs in 88, 95 and 103.
Keep the version ordering, explicit build number checks and default from item 103.
Simplicity is an acceptance criterion: a moderately experienced Python developer must
be able to maintain the result.

#### Decided by the product owner

- The component version is primary. `--build` stays optional with default 1. The same
  version and build may be built again with other content. The last successful build is
  the one to deliver, and no build needs the history of earlier ones.
- The Git hash counts as content. The build time does not.
- Single components can still be built, carried and installed alone. Those who install
  are responsible for delivering what a component needs. The existing dependency checks
  stay.
- The administrator is asked only when **both** version and build are equal and the
  content differs. The default answer is no.
- No compatibility with releases from before this change: no migration code, no old
  marker formats and no support for the old RPM names. Lab machines are installed again,
  and `--upgrade-from` later starts from a commit with the new format. Ordinary later
  upgrades and deliveries of single components must still work.
- The tools may be updated before the question. After a no they may stay updated, but no
  component and no credential is changed, and the administrator is told so clearly.
- Existing protections are not removed before the new solution covers the same need.

#### What the supplier and installer can rely on

The supplier can run `./build-bundle.sh reports`, correct a manifest or
an image, and run the same command again. The latest successful output
is the one to deliver. No earlier RPMs, claims, shared history or manual
number change are needed. This applies to direct and container builds.
An earlier delivery already at a customer remains usable. The offline
server cannot tell which of two media was produced last.

Compare **component version first**, then **numeric build** only within
that version. Omitted `--build` still means 1, exactly like `--build 1`.
Ask for replacement only when **both** fields match and content differs.
Compare against the newest accepted release, including an upgrade already
staged by the administrator. Do not fall back to an
older completed version to make a downgrade appear eligible.

| Existing component | Delivery | Required action |
| --- | --- | --- |
| Absent | 1.2.3 build 1 | Normal installation, subject to retained-data and uninstall rules |
| 1.2.3 build 42 | 1.2.4 build 1 | Normal upgrade |
| 1.2.4 build 1 | 1.2.3 build 99 | Refuse downgrade |
| 1.2.3 build 41 | 1.2.3 build 42 | Normal upgrade without a replacement question |
| 1.2.3 build 42 | 1.2.3 build 41 or omitted (1) | Refuse downgrade, no override |
| 1.2.3 build 1, A | 1.2.3 build 1, A | Ordinary repeat, no replacement question or unnecessary restart |
| 1.2.3 build 1, A | 1.2.3 build 1, B | Warn and ask before replacing. Default no. Yes authorizes only A → B |
| B accepted, runtime unfinished | B again | Continue the approved work, no second question for the same target |
| B accepted | Earlier medium A with the same version and build | Warn again. Never silently reactivate A, even if A's RPM is still present |

A and B mean different effective content. The same rules apply at an
explicit equal build such as 42. Preserve the existing first-install,
repair, pending work, environment, credential and explicitly requested
reinstall paths. A no-op here means no work solely because the RPM was
rebuilt. `--tools` and the tools RPM remain separately versioned.
Changed tools require a higher `tools/VERSION`, never this exception.

**Content identity, decided 2027-01-02.** Two releases are the same when these are equal:
the path, content and executability of every file, the normalized descriptor with its
dependency ranges, and the name and ID of every image (`rpms.image_identity`, so another
compression alone never counts). The Git hash counts. The build time in exactly
`<component>_version.txt` at the release root does not. Use the full SHA256 internally and
a shorter form where people read it. Different contents have different RPMs and release
directories. Neither the identity, the Git hash nor the time orders releases.

#### Why the old plan fails

On `186636de`, take a test component `reports` at `1.2.3`. Build twice without
`--build`, changing one shipped file in B. With the same workspace
`rpms.built_or_reused` refuses B. In a clean workspace B builds, but
`tools/admin.py:select` rejects it as "installed with other content".
If that check alone is removed, the same RPM name and path still collide.
Even forcing a reinstall can leave the old service running while
`tools/runtime.py:complete` reports success from A's version and build.
Conversely, a clean rebuild of A at a different time can look different to
`admin.content` because it ignores RPM file mtimes but compares the
digest of the whole two-line version file. The builder ignores line two.

#### How to decide which release to use

1. **Which output does the supplier deliver?** The complete output of
   the last successful job selected for delivery. A failed job never
   supersedes it. For concurrent jobs the publisher must serialize promotion
   per component and version and identify the winning job. An isolated build
   cannot discover which other jobs succeeded. No shared counter, history
   restore, clock ordering, Jenkins or Artifactory dependency in the product.
2. **Is this the same content?** Compare the effective component payload.
   A content identifier proves neither age nor authenticity. Two different
   payloads can have the same Git hash, build number and timestamp.
3. **Which release did this server accept, and which one actually finished?**
   Admin chooses the target. The runtime account records completion only
   after the required work succeeds. Installing an RPM alone does not change
   the running component. Until completion these answers can differ.

#### Implementation plan and review points

The outcomes above govern the work. The design below is a recommendation.
Keep the existing commands and the separation of administrator and runtime
accounts. Use separate reviewable commits. Keep the old refusal in force
until the entire replacement path can handle the new identity.

**109.3a. Define equality and prove the RPM approach first.** Done.

**Result of 109.3a (2027-01-02, independently reviewed).** A prototype outside the
repository changed the builder, both commands and the release code. It was tried in Oracle
Linux 9.9 containers with real RPM 4.16, dnf, systemd user services and rootless Podman 5.8,
with two components. Where the review changed a conclusion, the text below says so.

- *Identity.* Repeated builds had one ID and different RPM bytes. A changed file, mode, Git
  hash or image behind the same tag each gave another ID. The executable bit is new: the
  earlier `bundle_content` missed a change of it. The prototype hashed the image files, so the
  review kept `image_identity`, which another compression does not change.
- *Name.* `<product>-<component>-<version>-<build>-<id>` for the package and its directory. The
  package name tells RPM and the erase guard which content is meant. Two RPMs with one ID but
  different files are refused. Replacing in place was rejected: the running service uses its
  release directory (`CONTAINERS_CONF_OVERRIDE` in the Quadlet unit), so A must stay until B runs.
- *The administrator's choice needs a small record of its own.* The prototype used the number
  RPM gives every installed package (`DBINSTANCE`). The review rejected that as the only
  source: rebuilding the RPM database reads packages without a stated order, and a manual
  reinstallation of an old RPM would change the choice without the administrator being asked.
  The installation time does not work either: two installations had the same second.
- *When the operator can still cancel.* The question comes before dnf. No, Enter, end of input,
  no terminal and Ctrl+C (130) left the packages unchanged. A dnf killed while it unpacked B
  never registered B, left A whole and could be repeated. New tools are installed before the
  question, since the earlier tools do not know the new names. A no then leaves the tools updated.
- *What the runtime account completed.* The ID is a third line in `state/installed/<id>`. Pending
  work already covers the time in between, so the descriptor and the pending record keep their
  fields. An install killed half-way was completed by the next command, and only the replaced
  component restarted. A was then removed by the next administrator command. A direct
  `deploy.sh install` of a retained A is seen as another content, and the next command returns to B.
- *A gap found.* Images are loaded before the pending record is written. When B was stopped
  there and the administrator chose A again, A counted as complete, but its tag named B's image,
  and the next restart ran it. Writing the pending record first closed the gap. A failed image
  load then blocks other components until it is repeated or given up, as other failures do.
- *Cost.* For components the `.bundle.sha256` records, the claim and the mandatory reuse in
  `dist/rpm/` go away. The tools keep them.
- *Consequence of counting the Git hash.* After any commit, a rebuild of every component asks
  about every component, also unchanged ones. Build the changed component alone.
- *Not tried.* SELinux, fapolicyd, the host checks and preparation, a reboot, `--environment`,
  owners of registrations, uninstall and `--remove` with two equal pairs, and large images.

#### Findings of the review, and where they are fixed

| Finding | Severity | Fixed in |
| --- | --- | --- |
| F1. `DBINSTANCE` cannot be the only source of the administrator's choice. Use a small, atomic, root-owned record of the accepted content. Keep apart: installed RPMs, accepted content, content the runtime user completed, and an installation in progress | High | 109.3c, 109.3d |
| F2. `resumed_release()` in `tools/runtime.py` can take another content depending on RPM order when A and B share version and build. The pending record must hold the content identity, and every function that writes the record must preserve it. An accepted, compatible correction must still be able to take over a failed installation | High | 109.3d |
| F3. `deploy.sh install` from a retained release can activate content the administrator has not accepted. Refuse it before images are loaded or services change, and support legitimate resumption | High | 109.3d |
| F4. A delivery with two contents for one version and build, and a higher build, was accepted in four of six orders. Check every delivered identity before choosing the highest eligible build | Medium | 109.3b (the refusal), kept in 109.3c |
| F5. The prototype's comparison of installed files also exempted other files that end with the same name. Exempt only the build time in the exact version file at the release root. The Git hash still counts, and mode, owner and every other file are still checked | Medium | 109.3b (the identity), 109.3c (the server) |
| F6. Keep `begin_install()` before `load_images()`. Examine a restart after an image tag moved but before the installation finished, several components with the same tag, and what that does to a component that is not upgraded. Published image tags stay immutable. Extend only for a need that is shown | Medium | 109.3d |
| F7. The question must tell completed, already accepted and newly delivered content apart when they differ. Show component, version, build, content ID, Git hash and the build time when known. One question for all, default no, no approval without a terminal. Journal the decision and the identities. Say that content accepted earlier may be replaced by older content | Medium | 109.3c |
| F8. Read and check a marker's version, build and content ID together in one function, and read a marker once | Low | 109.3d |

**109.3b. Build from either an empty or a reused workspace.**

- The descriptor in `bundle.yaml` gets the key `content`, the full SHA256. The release
  directory, the RPM package and the RPM file end with its first 12 digits:
  `<product>-<component>-<version>-<build>-<12 digits>`. Names stay practical: with the
  longest product name (32) and a version such as `10.20.30-alpha.10`, a component ID can
  have about 150 characters before a file name is too long.
- `rpms.bundle_content` calculates the identity once, as the last step of the release.
- No record, claim or reuse of earlier component RPMs. The tools RPM keeps its control.
- An RPM enters `dist/rpm/` complete or not at all. `dist/delivery/` holds just this
  successful run's RPMs and is removed at the start of a run, so a failed run leaves none.
  Deliver only after a successful command and never choose by pattern, time or order.
- The server keeps refusing other content under an installed version and build until 109.3c
  and 109.3d handle it. It also still refuses the same content built at another time.

**Result of 109.3b (2027-01-02, awaiting independent review).** Implemented as above, in
tools 0.3.58. Product and harness tests cover repeated builds, a clean and a reused
workspace, every kind of changed content, an interrupted build and all six orders of F4.
Six deliveries with real RPMs were tried in an Oracle Linux 9.9 container with the two
commands: first installation, a repeat, a higher build and a prerelease were installed, and
the earlier releases removed. Refused, with nothing changed, were other content, the same
content built at another time, two contents in one delivery (also beside a higher build) and a
plain `rpm -e`. The host checks were bypassed there. The acceptance harness is adapted to the
new names, but has not been run in the lab.

**109.3c. Plan the entire delivery before changing the server.**

- Decided: one question for all replacements, default no, and the tools may be updated
  first. Findings F1, F4, F5 and F7 apply.
- The same content built at another time, or with images compressed in another way, has the
  same package name but different files. Treat it as installed, without weakening
  `rpm -V`, the check of mode and owner, or the detection of a copied content ID.
- Trace `tools/admin.py:install_delivery` → `delivered` → `preflight` →
  `install_packages` / `select`. Decide on the root-only RPM copies and
  installed RPM metadata. Validate the entire candidate set first. Refuse
  conflicting candidates for the same component, version and build.
  An identical duplicate may collapse. A conflict within a delivery is
  different from replacing an installed component. Keep selection of
  the highest eligible pair for multi-build media. Today `select` (lines
  713–722) can report success for an older build delivered alone if it is
  still installed beside a newer one. Refuse that request without
  disturbing the package retained for recovery.
- Give one grouped warning in `<product>-admin` for all replacements,
  before changing any component, preparing the host, copying credentials
  into `incoming/` or retiring anything. Show each component, version,
  installed and proposed build, abbreviated distinct content IDs, Git and
  build time when known. Distinguish a previously accepted but unfinished
  release from a completed one. Explain that the next runtime command can
  restart services and affect data. Explicitly flag possible reversion if
  the incoming build appears older. Dates can be missing, in different time
  zones or wrong. Give no assurance of freshness.
  Use a direct question such as "Replace these components? [y/N]".
- Require an explicit yes. No, Enter, invalid input, EOF, Ctrl+C and no
  terminal must leave the installation unchanged and return a non-success
  result (preserve exit 130 for Ctrl+C). No ordinary unattended command,
  piped input or DNF auto-answer may consent. If automation needs an option,
  scope it to the exact reviewed plan. Do not add a blanket force switch.
  Audit the decision and identities through the existing journal without
  sensitive values. A rejection must also leave unrelated upgrades untouched.
- Handle the tools upgrade explicitly. Today's `install_packages` calls
  `select` before upgrading tools, then `restart` reopens the delivery.
  Verify how the previous tools parse new packages. Never carry a bare yes
  across a re-read or permit changed media to use an old approval.
  With current tools, plan before the first mutation. If old tools must be
  updated first, separate and document that prerequisite and test it.
  Avoid silently ignoring a component or claiming cancellation undid an
  already completed tools upgrade.

**109.3d. Activate the exact approved content and recover after a stop.**

- Findings F1, F2, F3, F6 and F8 apply.
- With side-by-side RPMs, `host.newest_releases` cannot break ties.
  A higher version or build still wins. For equal pairs, use one explicit
  administrator choice that survives process exit, reboot and removal of the
  medium. Prefer a small atomic, root-owned record readable by the runtime
  account, bound to product, component, pair and exact RPM content. Reuse
  existing authoritative state if it can express this safely. An RPM list
  alone cannot say which of two equal builds was accepted. Never order by
  digest, timestamp, RPM query order or file name.
- Define the commit point. For example, keep A selected while staging B,
  verify the target and trust, then publish the choice atomically. A crash
  after DNF but before the choice must not select B by accident. Missing,
  stale or ambiguous evidence must stop with a safe next command. A repeat
  of the administrator command with B must recover. A third payload C
  requires fresh consent. Keep choice and package removal consistent.
  Runtime-owned files must never authorize a root action. Keep root out of
  the runtime user's state tree and validate bounded status as today.
  A repeated admin run with the same selected B must finish interrupted
  work without making the operator approve B again.
- Follow the exact identity through `tools/host.py`, `admin.check_trust`,
  `tools/runtime.py:releases`, `complete`, `selected`, `resumed_release`,
  `--environment`, disk warnings and actual image loading. Verify that
  `deploy.sh install` from a retained tree cannot silently undo the choice.
  Preserve `deployment/deploy.py:check_not_downgrade`. Handle partial
  deliveries where the first component supplying status is unchanged.
- Trace `deployment/catalog.py` (strict descriptor and marker readers),
  `registrations.begin_install`, owner updates and strict pending keys,
  `deploy.apply_component_install`, `write_installed_marker` and
  `status.collect`. Distinguish completed A, recorded B and pending work
  even when both numbers match. Never label A as completed B. Preserve
  unfinished owners and dependency recovery (118), including a corrective
  delivery when an install cannot start. Only mark B complete after all
  required restarts and durable writes. Keep the existing recovery limits
  in 119 explicit. A safe refusal before consent is different from rollback
  after a service has changed data.
- Update `admin.runtime_report`, `keep_reason`, `retire`, `--remove` and
  uninstall/reinstall with retained data together. Keep the selected,
  completed, recorded and pending releases while needed. On uncertain
  status, keep them. Retire A only after B is safely complete, using the
  existing erase authorization. Test subsequent removal and reinstall
  without a stale choice. Do not revive intentionally uninstalled components.
- No upgrade from releases before this change (decided above). Later upgrades between
  releases with the new format must work, also when only some components are delivered.

#### Acceptance and handoff

1. **Builder.** Run jobs A, A again at another time, B and a failed C in
   both clean and reused workspaces. Test omitted and explicit 1, explicit
   42, Git-only, file, executable mode, dependency range, same-tag image
   change and failed image transfer. Confirm no historical input, no stale
   export, unchanged tools rules, correct retries and serialized publication.
2. **Administrator.** Exercise every row above plus two replacements with
   a normal upgrade and credentials in one delivery. One question, no
   partial changes on refusal. Test terminal and unattended operation,
   swapped media on tools restart, damaged installed files, equal duplicates,
   conflicting RPMs, an ambiguous choice and changed content claiming A's ID.
   Capture safe output, journal and exit status.
3. **Runtime.** In fresh processes interrupt after RPM staging, choice,
   image load, pending write, descriptor, service restart and marker write.
   Re-run admin then runtime and also retry runtime alone where supported.
   Check the actual running image ID and changed file, active service,
   status and journal, preserved data, credentials and config, unchanged
   siblings and the exact releases retained or retired. Repeat B with no
   extra restart. Include pending correction, uninstall and environment cases.
4. **Regression and lab.** Extend `tests/platform_tests/test_bundle.py`,
   `test_rpms.py`, `test_admin.py`, `test_runtime.py`, `test_status.py`
   and `test_sequences.py` where the behavior lives. Update the old refusal
   assertions in the Identity scenario and the manual command mapping.
   Bump `tools/VERSION` when changing files in `rpms.TOOLS_FILES`.
   Run platform in isolation, demo and harness tests. Reuse `--identity-only`
   for 41 → 42 → changed 42, refusal, confirmation, interruption and retry.
   Retain the lower-build refusal case even when its RPM is still present.
   Exercise the real administrator and runtime commands on offline OL9 with
   SELinux enforcing and fapolicyd, including the relevant `--rpm-manual` and recovery paths. Check RPM ownership,
   erase protection, reboot and actual service health. Set a commit for `--upgrade-from`
   when there is a later one than the first with the new format. This changes the
   installer and needs its own evidence. Repeat with the builder in 109.6.
5. **Documentation.** Update CLI help, README, ARCHITECTURE.md,
   docs/COMPONENTS.md, docs/REVIEW_GUIDE.md and docs/PRODUCTION-INSTALL.md
   (steps 3, 7, 9 and troubleshooting). Replace the current advice to remove
   an installed component to resolve this conflict. Explain how to decline,
   retry, check which content is active and handle older media. Keep the
   operator commands short. Record product, harness, lab, independent
   walkthrough and human verification separately, including work outstanding.

**Order of work.** 109.3b, then an independent review. Then 109.3c and 109.3d. Real lab
runs are needed before the final approval, and the whole journey with the builder container
stays in 109.6. Until the installer can apply a replacement safely, it must refuse it.

### 109.4. Handle registry access and the target platform

- Mount a read-only credential file and internal CA trust material for the
  job. Use scoped registry read access, TLS verification and noninteractive
  authentication. Keep tokens, passwords and private keys out of image layers,
  build context, command arguments, logs, RPMs and exported artifacts.
  Exercise failure paths with synthetic credentials and check for leaks.
- Preserve fresh registry lookup. An untrusted CA, denied access, missing
  tag, unavailable registry or incomplete download must stop the build.
  Test with cached content present. Give a useful image-specific error
  without printing raw registry responses. No insecure retry or local build.
- Confirm the customer OS and CPU architecture. Explicitly select and verify
  the target variant of a multi-platform image independently of the runner.
  A `noarch` RPM can contain architecture-specific images. Test a wrong
  single-platform image and a missing variant. If several target platforms
  are required, settle how builds remain uniquely identified before publishing
  different payloads. Never reuse a build identity for a different platform.

### 109.5. Document the build system integration

Provide a copyable local container invocation and an equivalent example for
a restricted CI job. Describe the inputs, mount points, permissions, network
access, builder version, publication of the successful job, retry and artifact
collection without restoring history. Show how the publisher handles competing
jobs and keeps the last good output when a new job fails.
Demonstrate a full build, one component with a dependency, and tools alone.
Only the RPMs from this successful job's `dist/delivery/` go to the customer.

Keep MinVer, .NET, internal Artifactory addresses and organisation-specific
scripts in the offline integration as agreed in item 102. Reuse
`deployment.catalog.build_version_variables` where needed. Show how CI can
provide versions, build number and the deployment checkout's Git hash even
without `.git` in the workspace. An internal derived image may supply local
tools. Keep the generic build independent of that image and CI vendor.

### 109.6. Prove the complete customer journey

**Home lab decision (2027-01-01).** Keep the existing DEV and PROD VMs.
Extend the [registry scenario](acceptance/README.md#registry-source-acceptance)
so one acceptance command can run the full path below. No third VM, local
Artifactory installation or Jenkins server is needed.

1. On DEV, start the existing temporary registry and the builder as separate
   containers on a private network. Give the registry a DNS name and a TLS
   certificate for that name signed by a lab CA. Require authentication.
   Use synthetic repository paths like `registry.lab.test/docker-prod/team/app:1.2.3`.
2. Prepare the builder image and publish all demo images, including init
   images, before starting the restricted job. Allow the builder to reach
   only the lab registry. Mount the test credentials and CA read-only.
   Use the same builder and entry point for a manual run and a fresh
   automated job, without a host engine socket or image store.
3. Verify manifest and blob reads in the registry logs. Exercise the failures
   in [109.4](#1094-handle-registry-access-and-the-target-platform), including
   missing credentials, a stopped registry and a wrong architecture. No failed
   job may deliver RPMs. Keep the direct local demo tests.
4. Transfer the successful job's RPMs to offline PROD through the existing
   controller. Follow the production manual. PROD gets no registry access,
   lab CA or login. Verify the loaded image IDs, including the init image.
   Clean up the temporary registry, network, credentials and certificates
   automatically on success and failure.

At work, verify the actual Artifactory paths, authentication and CA, permitted
builder image and Skopeo package, Jenkins restrictions and publication
from clean jobs. Record those results separately from the home lab runs.

| Test | Evidence required |
| --- | --- |
| Product tests | Exact inputs, selected and repeated image names, failures, content checks, retries and tools-only isolation |
| Harness tests | Negative cases catch an omitted init image, stale target tag, wrong architecture, skipped replacement and stale delivery |
| Restricted build job | Real non-root run with no engine access, approved packages and only internal network access. Record any unverified differences from the organisation's runner |
| Clean offline OL9 host | Install the container-built RPMs through the manual with SELinux enforcing and fapolicyd active. Prove image identity, service health and restart after reboot |
| Existing OL9 installation | Use a real earlier Podman-built release as in [108](#108-test-upgrades-and-recovery-on-existing-installations). Upgrade one component, verify data and credentials, repeat and confirm unaffected services stay up. Exercise refusal and acceptance of changed content at the same version and build (109.3) |

Run [108.7](#1087-deliver-and-run-the-whole-catalog-together) with the
container-built delivery. Reuse the same transfer and offline checks, without
rebuilding the RPMs on the host. Record the builder digest with the result.

Record reproducible commands, source revision, builder identity and actual
results under the [review guide](docs/REVIEW_GUIDE.md). Keep unexecuted
closed-network checks visible. Review the supplier's procedure and trace a
developer change to image handling from resolution through offline load.
Update the build and archive documentation for the selected design.

## 108. Test upgrades and recovery on existing installations

**Planned, high priority. Requested by the product owner on 2026-12-23.**
Start with 108.1 and 108.2. Extend the existing tests and acceptance harness.
Keep the clean P1 and P2 runs reproducible. Track each part separately.

### First regression to reproduce

A physical server already had tools and Platform. A delivery contained the
same Platform version and build with different content. The server correctly
refused it with `is installed with other content`. The operator could
uninstall Platform, but the installed RPM still blocked the replacement.
A test ending at the refusal would have passed.

Reproduce this on an isolated OL9 host with only tools and Platform, using
two independently built lab deliveries. Verify that the refusal leaves the
running installation intact. Follow [step 9 of the production manual](docs/PRODUCTION-INSTALL.md)
once [107](#107-remove-a-component-and-all-its-release-rpms) provides it.
Upgrade only the tools first if needed. With supplier approval for replacement,
uninstall Platform keeping data, remove its RPMs, verify tools still work with
zero releases, deliver the replacement and activate it. Check HTTPS, retained
configuration, credential fingerprints and a previously written data value.
Repeat from the snapshot with deliberate data deletion and check that only
the selected data is gone. Record the first blocked step until the whole
journey works. Preserve the collision check and the rule that suppliers
publish changed content under a new version or build.

### 108.1. Map starting states to tests

**Done 2026-12-27.** The map is
[Starting states and their tests](acceptance/README.md#starting-states-and-their-tests).
Its last column is the list of gaps for 108.2 to 108.5.

In [the acceptance README](acceptance/README.md), map each starting state and
action to the expected outcome, test or lab step, evidence level and gaps.
Include the following cases, combining rows where one test proves both.

| Starting state | Exercise |
| --- | --- |
| Clean host, tools only, Platform only, partial product | First install, add missing components, repeat |
| Existing release | Identical delivery, conflicting content, higher build of the same version, newer version |
| Older tools and releases | Tools alone, one component, whole product, retirement with multiple RPMs present |
| Component uninstalled | RPM retained or removed, data kept or deleted, reinstall including after the last release is gone |
| Existing environment, edited config, certificates and database | Upgrade and check effective settings, credentials and stored data |
| Interrupted install, uninstall or RPM removal | Fresh login, reboot, repeat and verify completion |

Mark what uses simulated state, real historical code and a real host separately.
Use fast tests for combinations and reserve the lab for host behavior and
representative complete journeys. Record unsupported cases explicitly.

### 108.2. Upgrade from real historical deliveries

**Lab-verified 2026-12-27 from two earlier deliveries; the production-approved one is
missing.** Both runs on `31efa77` were CLEAN PASS
([results](acceptance/RESULTS.md#upgrade-from-real-earlier-deliveries)).
[`--upgrade-from <commit>`](acceptance/README.md#upgrade-from-a-real-earlier-delivery)
builds the delivery of an earlier commit, installs it by that commit's manual, and
upgrades the tools alone, one component and the whole product, followed by a reboot.
Checked without a lab: the deliveries of `1393db2`, `7609ec8` and the checkout were
built with real `rpmbuild` and stand-in images, and the packages coexist in an RPM
database. Two independent reviews found checks that could pass on a wrong upgrade
(another component's service container replaced, a container or component lost,
another image under the same tag, one of two equal packages lost) or quote a damaged
private file in a log; they are fixed with negative tests.

There are no release tags, so the baselines are commits on `main`, by tools version:

- Three versions back: `7609ec8` (tools 0.3.32), CLEAN PASS.
- Older reference: `1393db2` (tools 0.3.25), CLEAN PASS; most code changed
  since. No older tools version can be used.
- The preceding version, `58bc443` (tools 0.3.34), is accepted but not planned:
  little changed since.
- Before tools 0.3.25, Identity is 0.4.15. Its upgrade needs a new signing credential
  and a hand-edited `config.yaml` ([45b](#45b-provision-credentials-on-the-target)),
  accepted because no customer had it: an unsupported path.
- Last production-approved delivery: not recorded. The commit on the physical
  server in the first regression above is needed to test it or to call it unsupported.

Pin archived RPMs or rebuild from identified historical commits with their
original inputs. Use the old tools, releases and corresponding instructions
to prepare and populate the host. Record source revisions, artifact digests,
versions, builds and the starting inventory. Run the candidate delivery
offline using the current manual. Retain the existing tests that vary only
`tools/VERSION` for package ordering. They cannot prove compatibility with
older code or the state it wrote.

Start with the preceding real release. Add the release three versions back,
a selected older reference and the last production-approved delivery when
available. Deduplicate identical baselines. Record missing artifacts or an
unsupported upgrade path as gaps. Demonstrate one tools-only upgrade with
the old component still running and one component upgrade with retained data.
Check the full RPM inventory before and after, actual service health,
unaffected siblings and persistence through reboot.

### 108.3. Keep a lab host with history

Use a dedicated long-lived P3 VM outside the normal clean-host reset.
Snapshot before upgrades and record the delivery sequence and starting
snapshot so failures can be replayed. Across runs install Platform, add
Help, upgrade tools alone, upgrade Platform, uninstall Help, add Identity,
reinstall Help and upgrade the product. Keep the same data throughout.
Prove that two successive runs use the retained state. Exercise destructive
variants on disposable clones. Never reset an unrelated host.

### 108.4. Follow each refusal through recovery

**Done 2026-12-28.** Lab-verified on `5d29efe`
([result](acceptance/RESULTS.md#recovery-from-each-refusal)). [`--recovery`](acceptance/README.md#recovery-from-each-refusal)
refuses each command, checks the reason, the manual's row and that nothing changed,
carries out the remedy and repeats exactly the same command. A remedy that repeats
the same refusal, a refusal never followed up, a lost package, a changed file and an
incomplete generated secret each have a local negative test. Checked without a lab:
the deliveries were built with real `rpmbuild` and stand-in images, and the full disk
was made on a real XFS file system, where the product's writers of secrets and
records left nothing incomplete and succeeded when repeated. Podman 4.9 on such a full
file system showed that `podman load` fails also when the image is there already, so
the upgrade stops there and not at a record.

The manual lacked the way on from four of these refusals: a missing credential, a
missing dependency in either form, and a full disk. It did not say that replacing the
platform's packages takes a delivery with every other component. Both are added.
Two defects in the product's own messages were found and fixed:
[115](#115-two-refusals-with-a-misleading-next-step).

The replacement is tried with data kept; the deliberate deletion follows in the same
run, for app1 alone, not from the snapshot again. What the scenario does not cover is
in its description.

Changed after that run (tools 0.3.37): the warning about delivered credentials that
wait comes below the status table, two packages of one build in one delivery have
their own message and manual row, and the scenario accepts a full disk only on the
product's own file system and counts anonymous volumes. `--recovery` was CLEAN PASS
again with these (`recovery-9e3fe21`). The message for two packages of one build has
product tests only.

For each expected operator-facing refusal in these journeys verify the
reason, absence of unintended changes and the next action as the indicated
role. Execute the documented remedy and retry to a working end state.
Where supplier input is needed, supply the corrected delivery or file in
the scenario. Flag loops, missing instructions and requests for impossible
actions. Cover missing credentials, a missing dependency, conflicting
content and interrupted work. Include removal of a dependent component
before its dependency. A successful refusal alone does not prove recovery.

Include a full disk on a real host, during installation and during an upgrade:
free space, repeat the same command and check that generated secrets, records and
retained data are complete.

### 108.5. Exercise repeatable sequences of operations

**Done 2026-12-29; the replay is lab-verified, latest on `36374ef`, P1
([result](acceptance/RESULTS.md#a-reboot-in-an-unfinished-installation-backlog-1085)).**
[`test_sequences.py`](tests/platform_tests/test_sequences.py) runs both commands and
the releases' real lifecycle code on one simulated host: `rpm`, `dnf`, systemd and
Podman are simulated. A gateway, an app with a database and a worker with a delivered
key each have four builds. 25 seeds give sequences of up to 14 operations. A separate
test stops each command of one product life before every change it makes and repeats
it. The expected state is the test's own model. A failure prints the seed and a list
of actions that can be replayed.

Found and fixed in tools `0.3.49`, each with a short deterministic test:

1. A refused `myproduct --uninstall platform --delete-data` left its deletion record.
   `myproduct-admin --remove` of any other component then stopped and asked for the
   interrupted command, whose repeat was refused and left the record again.
2. An app's install was interrupted, and the next delivery had a newer platform that
   the new app needs. `myproduct` tried to finish the install with the new app, which
   the old platform refused, and the unfinished install kept the platform from being
   upgraded. It now finishes with the release that began it (seen in the lab too:
   `--recovery` `17-manual-runtime-still-blocked`).

Also found, fixed in `0.3.50`: [118](#118-a-release-that-cannot-start-blocks-a-newer-platform).
The review found that the sequences accepted data lost by a refused deletion, and a lost
route of another component. Both are now checked, with a broken product as proof.

Accepted: when a delivery that also holds older, still installed builds is repeated
after those are retired, it is refused as older. Its work is done by then.

Not covered by the random sequences: an environment file (two short tests have one),
Identity and its registrations, a new major version
of the platform and a write that stops halfway.

Start with a small seeded Python test using existing fixtures. Vary delivery,
activation, upgrade, repeat, uninstall, removal, interruption and retry.
Record the seed, starting state and ordered actions without secrets. Replay
a failing sequence and retain a short deterministic regression. After each
step check the expected dependencies, package inventory, unrelated data,
credentials and ability to continue, allowing documented intermediate states.
Derive expectations from the scenario independently of product decisions.
Replay selected sequences on a disposable VM for reboot and service behavior.

The replay is three short sequences at the end of `--recovery`
([description](acceptance/README.md#recovery-from-each-refusal)), chosen for what the
simulated host cannot show; a new scenario was not needed. `17` (lab-verified, see 118):
a start that fails, given up. `18`: an upgrade whose container crashes, a reboot, and a
newer delivery that finishes it. `19`: a first installation that is interrupted, a
reboot, and giving it up. An uninstall that a reboot interrupts is in `--rpm-manual` `11-*`.
All three have passed. Not replayed: an environment file, a changed
Identity, P2, an app's own pods that outlive its unit, and repeating an interrupted
installation directly after a reboot.

### 108.6. Review lifecycle and operator experience independently

**Done 2026-12-30.** [The review guide](docs/REVIEW_GUIDE.md#questions-for-a-server-that-is-already-installed)
has the questions and how the independent walkthrough is done. The refusals are read
against the manual, below. A human trial remains, as item 68.

*The walkthrough.* An AI agent with only the manual upgraded an installation of tools
0.3.25 with a user's data, added Help and replaced the web certificate on `0dafa7f`:
CLEAN PASS. It had to work out two things that "Replace a certificate" did not say when
the certificate comes with an upgrade: that the administrator's part is already done, and that `myproduct`
must be run again for the other components. An external review of `b026603` had found the
same by reading. **Fixed** in the manual; no command changed. The assessment therefore had
a finding although the server's checks passed. Two more, from a review of the new text, are
fixed too: a second certificate can wait behind a `PASS`, and repeating step 3 after going
back brings the rejected certificate again. **The corrected manual is
verified:** on `6103854` a new agent, with its terminal logged, also replaced Identity's
signing certificate (`--walkthrough --two-certificates`). CLEAN PASS and no new finding
([result](acceptance/RESULTS.md#a-reviewer-does-the-upgrade-backlog-1086)). Both components
got a new build there, so each stopped at its certificate. A certificate that waits behind
a `PASS`, for a component whose build is unchanged, is covered by a product test with a
simulated host (`test_a_second_certificate_can_wait_behind_a_pass`).

*Refusals without a way forward.* **All five findings are closed.** Every error the two commands and the releases' install,
status and uninstall code can raise was listed by a script and compared with the manual
(2026-12-30, on `c950070`). The remedies were followed by reading, by the agent that knows
the code, not on a host. Only the refusal and the way round it in finding 1 were tried,
with the runtime command's real file handling in a temporary directory.

1. **A credential in use could not be replaced (dead end).** A delivered file that differs
   from the one in `state/` stops step 7, and the manual said that replacing it was not
   part of it. An expired HTTPS certificate therefore had no remedy. With an expired
   signing PFX every install and upgrade of Identity stopped and asked for a new one, which
   was then refused. **Fixed 2026-12-30 (tools `0.3.51`)** for certificates: the manual has
   ["Replace a certificate"](docs/PRODUCTION-INSTALL.md#replace-a-certificate), and both
   messages name it. No new command: the refusal says which files are replaced, so the
   operator confirms them by moving them away. A database password must never be replaced
   this way ([2](#2-postgresql-password-rotation)). Lab-verified on
   `36374ef`, P1 ([result](acceptance/RESULTS.md#certificates-replaced-while-in-use-backlog-1086)).
   Left to 45c: a warning before a certificate expires, and a check that a new HTTPS
   certificate fits its key and name before the restart.
2. **Three messages named a script the manual does not have**
   (`scripts/prepare-host.sh`, in `deployment/layout.py`). Fixed: they name
   `sudo <product>-admin <delivery directory>` and a delivery that holds RPM files, since
   one of only credentials prepares nothing. A root directory with the wrong owner or mode
   is refused there too, so that message asks the system administrator to inspect it.
3. **Some messages name `./deploy.sh install`,** which the manual tells the operator not
   to use. The one that can reach the operator, for a damaged installed YAML of an owner,
   now says to run the same command again. Another component's unfinished install reached
   the operator as well, after the named component's delivered credentials were moved. The
   runtime command now refuses first, with its own commands, also when Identity would
   come before the unfinished component. What is left (an unfinished
   first install) answers someone who uses `deploy.sh` directly.
4. **A lost database password had no row in the manual,** and the message named a recovery
   procedure that does not exist. Fixed: the backup, or the supplier.
5. **The installed YAML, the import archives, the unit file and the registrations were
   written in place** (review 2026-12-30, older than the certificate work). A power loss
   during that write could leave a half-written file, and the component might not start
   until the same command was repeated. Fixed: they are written beside the file and
   renamed. What a power loss leaves under a private name can hold a secret, so the next
   install or uninstall removes it. Ordinary use, full disks and interruptions are
   lab-verified on `36374ef`, P1; no lab step cuts the power during a write. The files are still replaced one at a time
   ([119](#119-a-restart-can-combine-an-old-application-with-a-new-import-archive)).

Refused on purpose, with no way on a prepared server: another runtime account and
another HTTPS port. The manual says so for the port. Asking the supplier, or for help, is
the documented end for damaged state records and for files no package owns.

Extend [the review guide](docs/REVIEW_GUIDE.md) for relevant changes.
Ask which real earlier release was exercised, what happens on a partial
installation, repeat, interruption, reboot, changed operator decision,
removal and reinstall, and which assumptions the tests share with the code.
Identify any refusal with no supported way forward.

Give an independent reviewer a goal, an existing lab installation, the
delivery and the operator manual. Withhold source code and expected faults
during the walkthrough. For example, add Identity and Help to an older
Platform installation while retaining data. Record the first blocker,
commands, role changes, time and final checks. Distinguish AI walkthroughs
from unassisted human trials and actual host execution.

### 108.7. Deliver and run the whole catalog together

**Done 2026-12-29, lab-verified on `d0549f7`, P1** ([results](acceptance/RESULTS.md#the-whole-catalog-in-one-delivery)).
The scenario is `--whole-catalog` ([description](acceptance/README.md#the-whole-catalog-in-one-delivery)).
Building it showed that app3 could not be delivered as the manual says: its CA
chain lay in `app3/cert/`, while a delivery holds only
`<component>/credentials/...`. It is now `app3/credentials/trust-chain/`
(app3 `0.1.4`).

Run this scenario with the current builder independently of
item 109. The normal run builds the whole catalog but `transfer_bundles`
omits app3. `--whoami` exercises app3 with only Platform and Identity.
`--rpm-manual` sends Platform and Help together. Keep those focused tests.
Add one run that follows the same complete delivery from DEV to offline PROD.

1. Before building, read the product and expected components from the DEV
   checkout's [bundles.yaml](bundles.yaml). Today these are platform,
   identity, app1, app2, app3 and help. Derive membership from the catalog
   alone, never from a fixed list, a directory listing or the build output.
   Record the expected versions and builds from the scenario inputs.
2. Run `./build-bundle.sh` once without component arguments. Require exactly
   one matching release RPM per catalog entry and one matching tools RPM in
   `dist/delivery/`. Check package identities and record file digests on DEV.
3. Transfer that directory as one delivery through the controller. Reuse
   the manual scenario's read-only medium and compare the full RPM inventory
   and digests on PROD before installation. No per-component transfers,
   rebuilding, filling gaps from `dist/rpm/` or source checkout on PROD.
   Supply the documented credentials separately from the RPM inventory.
4. On a clean isolated OL9 host follow the [production manual](docs/PRODUCTION-INSTALL.md)
   using its checked command blocks. Bootstrap tools once, run one
   `sudo myproduct-admin /mnt` for the whole delivery, then use a real
   runtime login. Supply a lab environment file listing every catalog entry
   and preserving the Identity overrides from [whoami.yaml](config/whoami.yaml)
   for app3. The existing three-component file alone is insufficient.
   Run `myproduct --environment prod1` once for the whole product.
5. Compare installed RPMs and active component versions and builds against
   the original expectations. Require all components healthy together.
   Check HTTPS routing, Help, app1 and app2 with their databases, and app3
   sign-in and API registration with Identity on that same installation.
   Keep demo-specific probes separate from generic membership checks.
6. Repeat the admin and runtime steps with the same delivery and environment.
   Verify unchanged packages, service invocation IDs, configuration, credential
   fingerprints and test data. Reboot PROD, confirm a new boot ID and repeat
   the complete inventory, health, application and persistence checks before
   any manual repair or redeployment.

Add harness tests with an extra catalog entry and with missing, duplicate,
unexpected or altered packages. Fail if a component is omitted from the
environment, inactive after reboot or needlessly restarted on repeat, even
when the commands report PASS. Document the run command, VM resets and
evidence in the [acceptance README](acceptance/README.md). Record the
expected, transferred and running sets and the revision for each real run.

### Evidence for completion

For each part record the exact reproducer and outstanding gaps. Add a local
negative test for each new harness check, including a lost unrelated RPM
and a remedy that repeats the same refusal. Show that the check fails for
the intended reason. Keep real results in [acceptance/RESULTS.md](acceptance/RESULTS.md)
under the existing reporting rules. Track product fixes separately. This
item adds test coverage without changing supported upgrade or removal rules.

## 107. Remove a component and all its release RPMs

**All three parts implemented and lab-verified (tools `0.3.24`, 2026-12-24).
Requested by the product owner on 2026-12-22.** Part 1 (tools `0.3.17`): `myproduct
--uninstall <component> [--delete-data]`, F3, the leftover volumes and the
tools-only upgrade beside a conflicting release. Part 2 (tools `0.3.18`):
`myproduct-admin --remove <component>` and the refusal of an older release than
the uninstalled one. `--rpm-manual` with tools `0.3.21` (`533a4d6`, 2026-12-23;
[results](acceptance/RESULTS.md)) was CLEAN PASS on P1; on P2 every step of this
item passed, but the final audit found a fapolicyd denial of a systemd process
at boot (item 111). With item 111's remedy both are CLEAN PASS (`49e739f`,
tools `0.3.22`). Still without a lab run: an
uninstall with a release older than this item. With part 3 (tools `0.3.24`) the
fixed matrix is CLEAN PASS on `fadec15` and `255796f`, the same product code, and
`--rpm-manual` on P1; on P2 again every step but the final audit passed
(item 111).

Part 3 (F1 and F4), as built after a review against the code (2026-12-23):

- **F1.** The evidence is the planned one. Two things are simpler than the plan.
  The uninstall record is not set to the form without a delivery, which part 2
  refuses once there is data, but to the accepted older delivery. The removal of
  the newer RPMs needs no check, because the runtime command always uses the
  newest installed package.
- **F4, removal.** The uninstall already took the secret from Identity. A line in
  the environment file is deleted by the operator. A line in Identity's own
  release may stay (product owner, 2026-12-23): it has no value while the API is
  uninstalled, and no new Identity release is needed. Accepted consequence: the
  API's name and scopes stay in Identity, and an API that is only deleted from
  the file, not uninstalled, keeps running and stays registered.
- **F4, return.** `myproduct --environment prod1 <api>` completed but left the
  API unregistered, since Identity had been installed without its line. Identity
  is now installed first when it lacks the environment's settings.

Lab steps, all passed: `10-older-app1` and `10-older-e2e` (normal, `--first-app
app2` and `--status-retry`, `255796f`), `10-environment-remove` and `-return`
(`--whoami`, `fadec15`). Product tests only: a line in Identity's own release, an older release's leftover
volume as the reason for a refusal, and a release older than this item.

An independent review of parts 1 and 2 (2026-12-22) reproduced several faults,
fixed in tools `0.3.19`: a completed uninstall that kept data could become a
deletion when its state directory had been moved; `--remove` accepted a
component whose data deletion was unfinished; volumes could belong to an
earlier component with an overlapping ID; the login's Podman settings chose
the storage; an unreadable path counted as absent; root followed a link in a
damaged release tree; a wrong `--delete-data` choice stopped the service before
it was refused. The new record `state/pending-deletion.txt` was needed because
`deploy.sh` cleared its own record before the last volumes were deleted;
[75](#slice-2-interrupted-removal-b1-implemented-2026-12-31) has since removed it. No lock was added: older releases would ignore it.
The direct `deploy.sh` commands of a release check neither overlapping IDs of
uninstalled components nor the unfinished deletion.

A second review fixed in tools `0.3.20`: the deletion record now needs
supporting state, so it can neither lock the product nor turn kept data into a
deletion; only named Podman variables are dropped; the
administrator's messages no longer suggest a run without the environment.
`test_retry.py` runs `myproduct --uninstall` over the real `deploy.sh` code.

A third review fixed in tools `0.3.21`: a component whose name overlaps with an
earlier one is refused before its package is installed, because such a package
could neither be removed nor be used and could block removing what it requires;
the messages about installing again include the environment file; the lab
compares every package on the host around an erase.

- Known limit: after a deletion was interrupted before it began, a release's
  own `deploy.sh uninstall` that keeps the data and a moved data directory look
  like an unfinished deletion. The message then says that finishing it deletes
  all data and when to ask for help. Older releases do not record which it was.
- Known gap, older than this item: `myproduct` without `--environment` resumes
  a first install that was begun with one, without its overrides. The pending
  record does not name the environment.

An administrator needs to remove the last release of one component from an
offline server, including when it is the only component of the product.
Keep the tools installed and the host prepared for the next delivery.
This is an explicit operator action. Never infer it from an omitted RPM,
a smaller environment file, an inactive service or a failed upgrade.

### Why this matters now

The test server has tools and Platform. A delivery contains a Platform RPM
with the same product, component, version and build but different files.
The administrator sees `is installed with other content` and wants to
remove Platform completely before trying the replacement. Today even a
successful runtime uninstall leaves that RPM in the RPM database. Repeating
the delivery therefore hits the same refusal. Neither a forced erase nor
an artificial build just to dislodge the old RPM is an acceptable procedure.

**Success case.** Start on that existing server. Remove Platform from
runtime and remove every Platform release RPM and its package-owned tree.
Prove the tools still work with zero releases. Accept the replacement as
a fresh package installation and explicitly activate Platform again. Test
both retaining existing data and deliberately resetting component-owned
data. Also support removing one leaf while the rest of a product stays up.

This extends [69](#69-paper-first-installation-for-closed-networks)
decision 3 only for an explicit removal. Keep automatic retirement
conservative, including its newest-release rule. Keep decisions 4 and 7,
items 88 and 95 and the existing delivery checks. A live collision must
still fail. Never overwrite a published build, edit `dist/rpm/`, relax
the digest check or turn a delivery into an implicit uninstall. A target
without the removed RPM cannot attest to its previous contents. Explain
that suppliers still publish changed releases under a new version or build.

### Review of the plan (2026-12-22)

The plan was reviewed against `af19288`; the sections below include the
findings. The volume finding (107.2) and F3 were reproduced with the product
test fixtures, which simulate Podman and systemd. Nothing was run on a real host.

**Proposed delivery order.** Deliver and verify each part separately. The
first two resolve the RPM collision.

1. Uninstall through `myproduct`, with F3 and the volume finding (107.1, 107.2).
   Implemented, reviewed and lab-verified.
2. `--remove` (107.3, 107.4). Implemented, reviewed and lab-verified.
3. Downgrade after a reset (F1) and API removal from an environment (F4).
   Implemented and lab-verified; the outcome is described above and replaces
   the proposals in F1 and F4 where they differ.

Each part includes its share of 107.5.

**Decisions (product owner, 2026-12-22):**

- `--delete-data` through the new command also deletes the component's volumes
  that the installed release no longer declares, and names each one it deleted
  (107.2).
- `--remove` does not support a delivery that was never activated. It refuses
  with an explanation (107.3).

### Operator contract

Keep [106](#106-one-installation-command-per-role)'s one command per role.
Use the following options in the manual and tests. Once the new tools are installed, removal needs no
version, build number, release path or delivery medium.

| Step on the server | Example | Expected effect |
| --- | --- | --- |
| Runtime account, ordinary uninstall | `myproduct --uninstall platform` | Stop and unregister Platform. Retain its data, config and credentials for reinstall. |
| Runtime account, destructive alternative to the first step | `myproduct --uninstall platform --delete-data` | After backup and an explicit choice, use the existing scoped data deletion during uninstall. |
| Administrator, after runtime uninstall | `sudo myproduct-admin --remove platform` | Show the exact packages and scope, then remove only this product's Platform releases, including the newest. |
| Administrator, when reinstalling | `sudo myproduct-admin /mnt` | Install the new delivery normally. Keep tools, runtime account and original HTTPS port. |
| Runtime account, when reinstalling | `myproduct platform` | Explicitly restore the component using retained or newly supplied inputs. Only a completed install clears the uninstall record. |

With a target environment, document removal from `components` and
`overrides`, the last-component case, and adding the entry back before
`myproduct --environment prod1 platform`. Never silently edit the file.
Explain that uninstall interrupts service and what a gateway outage means.
Tell operators to choose the data policy **before** uninstall, back up
private state and databases first, and use an isolated test host for reset.
The two runtime rows are alternatives. An admin package erase cannot change
a completed keep-data uninstall into a data purge. To install an older
version or build, choose `--delete-data` at uninstall and complete the
reset described in F1. Never delete data automatically on downgrade.

The manual must also explain:

- After a keep-data uninstall, a later wish to downgrade requires installing
  the same or a newer delivery again, then uninstalling with `--delete-data`.
- Replacing Platform's RPM in a product with several components requires
  removing every dependent first, leaf by leaf, and installing them again.
- `--delete-data` also deletes the keys and certificates in `state/<id>`,
  including any that [45b](#45b-provision-credentials-on-the-target) creates
  on the target. Name them in the backup step.

### 107.1 Trace existing hosts and make the new command reachable

Use `d0367cf` (tools `0.3.16`) as the reference. Read the
[manual](docs/PRODUCTION-INSTALL.md#9-remove-a-component), the
[uninstall contract](README.md#upgrade-and-uninstall), items 13, 69, 85,
95, 104–106 and the [review guide](docs/REVIEW_GUIDE.md).

- **Bootstrap trap.** `tools/admin.py:install_packages` calls `select`
  before updating tools. A conflicting Platform RPM in the same directory
  blocks the tools upgrade too. Bump `tools/VERSION` and prove a supported
  offline upgrade using a separate directory with just the newer tools RPM
  via the existing admin command. Keep the replacement delivery separate.
  Verify preflight, re-execution and normal retirement. Omit obsolete tools
  from the subsequent delivery to avoid a downgrade refusal. Do not repeat
  the new-host bootstrap over installed tools.
- The old component RPM must remain usable for uninstall. Check its
  `deploy.sh uninstall`, status schema and installed `%preun` guard. A new
  release cannot be a prerequisite for removing the old one. Record which
  combinations have been verified and how unsupported ones fail safely.
- Use the existing argparse and error conventions. Preserve existing
  `<product> <component>` and `<product>-admin <directory>` meanings,
  including a component called `uninstall` or directory called `remove`.
  Give `--uninstall` and `--remove` one required component argument each.
  Accept `--delete-data` only with `--uninstall`. Refuse missing operands,
  malformed IDs, repeated options, extra arguments and mixed install/remove
  options before any change. Test both original positional names as well.

**Acceptance.** Reproduce the original refusal with real RPMs, upgrade the
tools independently and reach the removal flow without touching the
conflicting release. Add parser and old-release regression tests.

### 107.2 Remove runtime resources as the runtime account

- In `tools/runtime.py`, dispatch uninstall separately from installation.
  Resolve the selected component's own newest installed release through
  `tools/host.py`. Delegate to its existing `deploy.sh uninstall` with the
  exact data choice. Never install another queued release, import credentials
  or require the source catalog to remove a retired component.
- Reuse `deployment/deploy.py:uninstall_plan` and `uninstall`. Preserve
  installed-dependency checks, the durable pending plan, service stop,
  Quadlet cleanup, route/client/API removal, registration owner updates
  and acknowledgement order. Refuse dependents by name before stopping
  anything. Never cascade. Complete a pending first install before removal.
  An interrupted uninstall resumes with the original data choice, even
  after its YAML or marker is gone. No unrelated service restart.
- Default retention includes config, credentials and volumes. The existing
  `--delete-data` option covers the validated component state and volume
  plan. Account separately for staged `incoming/<id>` files and any other
  retained material that could be reapplied. Report what remains and how
  to handle a conflict. Never silently import stale secrets into a reset.
  Preserve the shared network, other components, shared CA, user storage,
  environment files, host preparation and tools. No host-wide teardown.
- **Volumes an earlier release left behind.** `uninstall_plan` takes the
  volumes from the installed YAML only. A volume that a newer release stopped
  declaring survives `--delete-data`, although the uninstall is recorded as
  complete. An older release would then start against that old data. After the
  delegated uninstall, list the remaining `<id>-*` volumes in the product's
  storage (component IDs are never prefixes of each other), delete them and
  name each one. Only `--delete-data` does this; a keep-data uninstall leaves
  them. If a volume cannot be listed or deleted, stop with an error and name
  what remains. An interruption or failure after the delegated uninstall leaves
  no pending record, and the old `deploy.sh` then answers `is not installed`.
  Repeating the same command must still finish the deletion, but must never
  turn a completed keep-data uninstall into a purge: when `state/<id>` still
  exists, refuse and explain. Test both, and that a sibling's volumes stay.
- **Podman environment.** Podman's storage is `/var/lib/<product>/storage`,
  but only `deploy.sh` and the user manager set `XDG_DATA_HOME` and
  `XDG_CONFIG_HOME`. A direct `podman` call from `tools/runtime.py` or
  `tools/admin.py` must set both, or it reads another storage and reports
  that nothing exists. Test that a query against the wrong storage cannot
  pass as absence.
- Preserve `state/uninstalled/<id>` across package removal and redelivery.
  Ordinary startup must not resurrect an intentionally removed component.
  Explain the explicit reinstall command, including for the only component.
  If other components await Platform, show how to activate Platform before
  running the general install command. A repeat of a completed uninstall
  must not delete retained data.

**F3. Resume after a reboot.** In `deployment/deploy.py:uninstall`, a stop
can be recorded as `stopped=True` while both the YAML and the Quadlet still
exist. The unit is wanted by `default.target` and may run again after a
reboot. A fresh process on the baseline skips the stop in this state.
On retry, check the actual unit and pod before deleting files or data.
Stop a restarted service and verify it is down. Distinguish an already
removed unit from a failed query. Keep the pending plan on uncertainty.
Cover the old release too, where upgrading tools cannot change `uninstall`.
The runtime command stops the unit and verifies unit and pod before it resumes
a pending uninstall, whatever the plan says (`tools/runtime.py:stop_resumed`;
since [75](#slice-2-interrupted-removal-b1-implemented-2026-12-31), `deploy.sh` does this on every attempt).
That one place covers every release. A first attempt is left to `deploy.sh`,
which refuses dependents before it stops anything.
Keep retries after the YAML and unit are gone working.

**F4. Remove an API from a target environment.** Before uninstall, check
where Identity's `ApiResources__<n>__ApiSecrets__0__Value` for the API
comes from. Removing only the API's own entries can leave Identity pointing
at an unlisted component. Then `catalog.environment_descriptor` rejects
the next environment run. Have the supplier provide the revised settings
and, if the reference comes from release defaults, a compatible Identity
release without that reference. Check the effective mapping after merging
overrides. Removing an override can expose a default again.

1. Uninstall the API while the installed Identity still registers it.
2. Remove the API from `components` and its own overrides, and remove the
   reference under Identity's overrides if present. Have the administrator
   deliver the revised Identity RPM if needed before the next environment run.
3. Apply the reduced environment and verify the remaining components. For
   reinstall, restore the list, settings and required RPMs. Prove that
   explicit activation restores the API registration. Account for
   `runtime.environment_releases` refusing a separate Identity install
   while the file lists an intentionally uninstalled API. Never require
   the operator to delete the uninstall record to get past that check.

**Acceptance.** Exercise a renamed gateway, a leaf, Identity with clients,
active and stopped units, both data choices and interruption during owner
refresh. Verify exact retained resources, absence of removed registrations
and refusal of conflicting retries. Test with and without an environment.

#### Reinstall after retention or reset (F1)

After the last RPM and installed marker are gone, `admin.select` and
`deploy.check_not_downgrade` no longer see a version to compare against.
An older release could start against a newer database schema.

- Use the existing `state/uninstalled/<id>` delivery via
  `catalog.uninstalled_delivery` or the equivalent check in tools for an
  older release. Compare version first, then build, using the existing
  ordering. Enforce the check as the runtime account before config changes,
  credential import, image loading or service start. Cover explicit install
  with and without an environment and document coverage of direct
  `deploy.sh install` on existing releases.
- With retained data, refuse a downgrade and name the required delivery.
  Keep the record and data intact. For a removed `2.0.0` build 3, test
  refusal of `1.0.0` and `2.0.0` build 2, and acceptance of the same build
  or newer. Keep the live RPM collision and supplier publication checks.

**Decision (product owner, 2026-12-22).** Allow an older version or build
after an explicit, completed `--delete-data` uninstall has removed all
relevant component-managed data, including database volumes, and the
administrator has removed all of that component's release RPMs. The
operator can then deliver the older release and explicitly activate it.
The same or a newer delivery remains allowed with either data choice.
External databases are outside `--delete-data`. The manual must tell the
operator to arrange their backup and reset separately before downgrading.

- **Proposed evidence: check the actual state, store no reset record.** When
  an older delivery is activated, the runtime command requires all of: a valid
  uninstall record, no pending operation, no `state/<id>`, and a successful
  volume query in the product's storage that finds no `<id>-*` volume. This
  works when an old release performed the uninstall and after RPM removal and
  redelivery. A later keep-data uninstall leaves `state/<id>`, so an earlier
  reset cannot authorize it. No single one of these, a request or an absent
  RPM establishes a reset. If a check fails or cannot run, keep the refusal.
- Once the downgrade is accepted, and before `init-config` creates
  `state/<id>`, rewrite the uninstall record to its existing one-line form,
  which names no delivery (`catalog.uninstalled_delivery`). An interrupted
  activation can then be repeated, and the component still stays out of
  ordinary runs until a completed install clears the record. Reject any other
  content as corrupt.
- Scope the exception to this component. Keep normal RPM selection and
  collision checks.
- Repeat the build 3 tests above after a verified reset. Permit both
  older deliveries, including in a fresh login. Interrupt deletion, retry
  with the original flag and verify that no downgrade is allowed while
  work remains. After reinstall, uninstall with data retained and prove
  that the previous reset cannot authorize a further downgrade.
- Interrupt an accepted older activation right after `init-config` and repeat
  it in a fresh login. It must continue, not be refused as a downgrade.

### 107.3 Decide whether package removal is safe

- Authorize only the exact product and component explicitly requested by
  the administrator. Enumerate releases from the trusted RPM inventory
  using `host.installed`, `host.package` and the verified release paths.
  Never use a prefix match, shell glob, arbitrary package name or runtime
  output as the erase list. Exclude the tools RPM, even for ambiguous names.
- Run required checks with bounded output and timeout as the prepared
  account. Distinguish a valid empty result from failed execution and missing
  state. Never run user-controlled code as root or have root follow
  user-owned paths. Treat the results as untrusted safety checks.
  They can veto removal but cannot grant authority or expand its scope.
- **Probe the admin-side checks in the lab before building on them.**
  `run_release` clears the environment and sets no `XDG_RUNTIME_DIR`, so
  `systemctl --user` may be unavailable. `as_account` uses `--no-new-privs`,
  which may stop rootless Podman when the account has no Podman process
  running, as after the last uninstall. Test both with zero components, after
  a reboot and under both fapolicyd profiles. Record what works, and never
  read a failed query as absence. The implementation therefore starts the check
  with `systemd-run --user`, so it runs in the account's user manager and not
  as a child of `--no-new-privs`.
- **One source for the decision.** The checks in F2 are needed for old releases
  anyway, so `--remove` uses only them and not the release's status report.
  `runtime_report` discards the uninstall list and pending owners, and needs
  an installed release. Automatic retirement keeps using it.
- **F2. Check old releases independently.** On `d0367cf`, status lists
  uninstall record names without validating their contents. It queries
  units only for components with installed descriptors. A corrupt record
  and leftover environment metadata can give the same report as a clean
  uninstall. Have the new tools perform bounded checks as the account,
  including when the only release is old. Require the following evidence
  before the first erase and recheck at the mutation boundary.
  - For a completed uninstall, validate the removed version and build.
    Accept the one-line form that names no delivery (see F1). Refuse a
    zero-byte, malformed, linked or unreadable record.
  - Without an uninstall record, refuse before the first erase. The component
    is still installed or was never activated. Name the next step: run
    `myproduct --uninstall <component>`, and if it was never activated, first
    activate it with `myproduct <component>`. Do not try to prove that a
    delivery was never used.
  - Also check for pending work, installed markers, descriptors,
    environment records, registrations, Quadlet and rendered YAML, and
    query the actual unit and pods even when status lists no components.
    Distinguish retained data from active resources. Refuse contradictory
    evidence, a timeout or an unavailable manager. Test each refusal
    against unchanged RPM ownership.
- Refuse active or still-installed runtime state, unfinished operations,
  residual installed metadata, unresolved dependencies, malformed reports,
  mismatched product/account and unsafe or inconsistent release trees.
  A stopped unit or a missing marker alone proves nothing. On uncertainty stop
  before erasing and give the recovery action. Never fabricate a marker or an
  uninstall record.
- Check both dependency views. `catalog.dependents` sees completed installs.
  `tools/runtime.py:install_order` considers remaining package descriptors
  before skipping uninstalled components. Removing Platform while a dependent
  RPM remains can break later commands even if that app is stopped or
  uninstalled. Prefer refusing with the exact dependents and leaf-first
  procedure. Ensure unrelated products and valid remaining selections work.
- **Overlap policy: no lock.** Releases already installed run their own
  `deploy.sh`, which would not honour one. Recheck immediately before each
  erase, and document one command at a time, as the manual already requires.
  State the remaining gap: a runtime user who starts an install during the
  erase can disrupt their own component, and a repeat must diagnose it.
  Demonstrate a safe interruption before enabling the newest-release exception.

**Acceptance.** Prove every refusal leaves package ownership unchanged.
Test a lying or incomplete account report, links, timeouts, pending owners,
similar package names, multiple versions and an uninstalled dependent whose
RPM remains. Test a delivery that was never activated: refusal, then removal
after activation and uninstall. Verify that a runtime account cannot trigger package removal.

### 107.4 Erase exactly the selected releases and recover on retry

- Keep `tools/admin.py:retire` and `keep_reason` conservative. Use a separate
  explicit selection path and reuse `remove`, `root_directory`, `publish`
  and `rpms.py:GUARD`. Preserve single-use authorization for precisely one
  package and live admin process. Clean up on failure. Plain RPM/DNF erase
  remains refused, including for the newest release and the tools package.
- Preflight the whole removal set and prevent collateral DNF removals,
  including dependency cleanup. A post-transaction check alone is too late.
  Use offline transactions, oldest first and newest last, so an interruption
  leaves the release that can uninstall. Verify RPM inventory and
  package-owned trees after each erase. Never recursively delete an unowned
  or leftover tree.
- On interruption, name completed work and the exact retry command. Re-read
  inventory and runtime state in a fresh process. Handle a stale authorization,
  failure between packages and a stop after the last erase when no release
  remains to provide status. A repeat with no target packages and no residual
  tree must be a safe no-op. Distinguish unknown or already absent names
  from a verified removal. Never report success on an inconsistent result.
- Preserve journal start, result and interruption reporting. Name the
  component, affected deliveries, data policy where known, remaining state
  and next role. Keep credentials, configuration values and raw untrusted
  output out of messages.

**Acceptance.** Exercise real guarded RPM erases, failure before and after
each transaction, stale and mismatched authorizations, orphan detection,
strict umask, surviving siblings and the zero-release case. Confirm that
automatic retirement still never erases the newest release.

### 107.5 Prove the operator journey end to end

1. Extend the platform admin, runtime, RPM, status and uninstall tests.
   Start with `tests/platform_tests/test_admin.py`, `test_runtime.py` and
   `test_rpms.py`. Cover the cases above. Add negative harness tests
   that fail independently when a package, registration, credential, volume
   or service is incorrectly retained, changed or removed.
2. Update the [paper manual](docs/PRODUCTION-INSTALL.md), README, help and
   review contracts in the implementation change. Show one example per role,
   the tools-only upgrade, retention versus reset, staged credential conflicts,
   failure recovery and explicit reinstall. Distinguish automatic retirement
   from requested removal. No release directory guessing or manual RPM surgery.
3. Run the manual literally on disposable offline OL9 hosts with SELinux
   Enforcing and both fapolicyd profiles (`--rpm-manual` on P1 and P2).
   Start with the old tools and only Platform. Use two isolated test builds
   with the same RPM identity and different file contents, outside the
   supplier publication history.
   Prove refusal before removal, actual absence of the package and tree
   after removal, then installation of the replacement. Verify the new
   content independently, explicit activation, HTTPS and status after reboot.
4. Repeat with a renamed multi-component product, pending work, dependency
   refusals, a leaf-only removal and same-version redelivery. Check that
   retained data survives reinstall, reset removes only its intended data,
   and another component stays healthy. Exercise F1 and F2 on the old release.
   Use a database component to prove an older delivery is refused with
   retained data and runs with a fresh database after the explicit reset.
   Include a volume that only the older release declares.
   For F3 interrupt after saving the stop and before removing the YAML,
   reboot, check for a restarted unit, then retry in a new login. Verify
   the unit and pod are gone before RPM removal. For F4 cover an override
   and a release default separately. Run the reduced environment twice,
   verify the API registration is gone and check a sibling still works.
5. Run the fixed matrix and record product, harness, real lab, AI
   walkthrough and human trial evidence
   separately. Keep only the latest real results in `acceptance/RESULTS.md`.
   Record gaps honestly. No prior lab run verifies this feature.

## 106. One installation command per role

Status: **implemented and closed by the product owner (2026-12-22); final
code lab-verified by `--rpm-manual` on P1 and P2 (`a146b2d`, tools `0.3.16`,
2026-12-22) and by the fixed matrix (`f8e551f`, the same code); later tools
passed again on `49e739f` and `752917a` (2026-12-23)**. History:
**alternative D decided (product owner, 2026-12-21; see "Decisions"); independent review of the item incorporated the same day;
questions 4–10 decided the same day; the lab probe 106.0 ran CLEAN PASS on
P1 and P2 (`ff657e3`, see "Lab probe (106.0)"); the product owner
confirmed decision 6 with that evidence and the manual text against
running the tools line over installed tools (2026-12-21); 106.1
and 106.2 implemented (tools `0.3.14`); 106.3 `--rpm-manual` CLEAN PASS on
P1 and P2 (`02a35c8`, 2026-12-22, see "Lab run (106.3)")**, and again on `a146b2d` with
the review fixes. Requested by the
product owner on 2026-12-21. Priority: high. The code map uses the branch
at `fa6f4b4` (tools `0.3.13`, including item 105's refusal of a linked
`host.conf`, `0e6c90a`). Related items:
[69](#69-paper-first-installation-for-closed-networks) (RPM delivery, one
command per role, phase 2 signing),
[66](#66-install-sets-several-signed-bundles-through-one-entry-point)
(superseded by 69),
[91](#91-a-clear-message-when-a-tools-module-is-missing) (missing tools
module),
[104](#104-install-and-run-correctly-under-a-strict-umask) (strict umask),
[105](#105-write-root-owned-host-files-without-following-a-planted-link)
(root-owned host files) and
[68](#68-human-operator-trial-on-a-fresh-vm) (human trial).

Labels: *exists* is repository behaviour on `fa6f4b4`; *observed* is earlier
lab evidence (historical, never verification of this item); *decided* is a
recorded product owner decision; *proposed* is a suggestion of this item
that still needs a decision or implementation; *to verify* needs the lab
probe (106.0) or the lab run (106.3) before it is relied on.

### Background and need

*Stated (product owner, 2026-12-21).* Today the administrator must know that
a tools RPM exists, that it is installed first and once per server, and then
run further commands in the right order. That is knowledge an operator who
only installs the product should not need. The operator should receive one
delivery and start the installation with one simple command; the system
handles the order itself. The same administrator command is used for the
first installation, upgrades and a repeat after an interruption. The runtime
user then logs in and runs `myproduct`.

The request gave `sudo /mnt/install.sh` as an example of the wanted
experience, with the technical solution open; it has since been decided
(alternative D below).

*Requirements (product owner, 2026-12-21).*

1. The operator does not need to know about RPMs or the installation order.
2. One delivery holds everything the installation needs, except documented
   OS prerequisites and separately delivered secrets.
3. The same command works for the first installation and later deliveries.
4. A repeat after an interruption completes the installation without
   damaging the existing one.
5. Components can still be built and delivered independently.
6. Existing installation logic is reused; nothing in `admin.py` or
   `runtime.py` is duplicated.
7. Existing security requirements are kept; a security policy is never
   weakened to simplify installation.
8. Installation works offline.
9. The operator never edits or writes installation scripts.
10. The solution is simple to understand and maintain.

### Today's operator flow (*exists*)

From [docs/PRODUCTION-INSTALL.md](docs/PRODUCTION-INSTALL.md):

| Step | Who | Command | When |
| --- | --- | --- | --- |
| 1 | administrator | `lsblk`, `sudo mount -o ro /dev/sdb1 /mnt` | every delivery on a medium |
| 2 | administrator | `sudo dnf --disablerepo='*' --setopt=localpkg_gpgcheck=0 install /mnt/myproduct-tools-*.rpm` (90 characters, quoting and a glob) | once per server |
| 3 | administrator | `sudo myproduct-admin /mnt` | every delivery |
| 4 | administrator | `sudo myproduct-admin --credentials /mnt`, then `sudo umount /mnt` | when the delivery holds credentials |
| 5–6 | runtime user | log in; place the environment file if there is one | |
| 7 | runtime user | `myproduct` (or `myproduct --environment prod1`) | every delivery |
| repair | administrator | `rpm -q myproduct-tools`, a decision table, `dnf ... reinstall ...` | when the admin command does not start |

The operator has to know three things beyond "run the command": that step 2
exists and is needed only on a new server, that credentials are a separate
command, and the tools repair table. The
[AI walkthrough](acceptance/OPERATOR-REVIEW.md) lists the tools line as open
finding 2 (long, quoting and a glob; phase 2 adds a key import).

### Map of the existing code

| Where | What exists | Reuse |
| --- | --- | --- |
| `tools/admin.py` `install` | `answers` (account and port, asked once, then from the host; since item 105 a linked `host.conf` is refused there), `preflight` (OS, SELinux, firewalld, fapolicyd with `rpmdb` trust, `rpm-plugin-fapolicyd`, `subj_cache_size`, journald, account), `install_packages`, `prepare_host`, `check_trust`, `retire`, then `[OK] next: log in as <account> ... and run <product>` | unchanged for an RPM delivery; one call added (106.1) |
| `tools/admin.py` `install_packages` / `select` | copies the delivery's RPMs to a root-only directory and decides from the copies: newest build per component, refuses an older or changed one, reinstalls a damaged identical one; **newer tools first**: installs the delivered tools with dnf and `execv`s the new `<product>-admin` with the same answers; then the releases offline, in a `reinstall` and an `install` transaction when both are needed | unchanged: a tools upgrade during a delivery is already automatic. The restart after newer tools has a product test only up to the `execv` (`test_newer_tools_are_installed_first_and_started_again`) and is not lab-verified (`acceptance/RESULTS.md`) |
| `tools/admin.py` `hand_over_credentials` (`--credentials`) | `read_credentials` reads `<directory>/<component>/credentials/` as root with safe opens and refuses a component without an **installed release package** (not the same as installed or active for the runtime account); `WRITE_INCOMING` writes `incoming/` through a `setpriv` child as the account, keeps identical files, refuses different ones before any copy, writes each file through a `.partial` name; **a directory without credentials is an error** (`No <component>/credentials/ directory`) and the host must already be prepared | `read_credentials` and `WRITE_INCOMING` unchanged; the "no credentials" error and the entry checks change (106.1) |
| `tools/admin.py` `DNF` | `--disablerepo=*` (offline, never contacts an enabled repository) and `--setopt=localpkg_gpgcheck=0` (the one explicit phase 1 setting that turns dnf's check of local packages off) | unchanged |
| `tools/admin.py` `main`, `parser` | argparse through `deployment/arguments.py`; root check; `ERROR:` lines; Ctrl+C says to repeat the same command | `--credentials` removed (decision 2) |
| `tools/runtime.py` | `<product>` as the runtime account in its own login: `init-layout`, pending first, `init-config` with the answers, credentials from `incoming/` (`move_credentials`), `install` in dependency order, `status`; an interrupted copy in `incoming/` names `--credentials` in its message | unchanged except that one message text (106.1) |
| `tools/host.py` | product name, package naming, installed packages, `host.conf` port (refuses a link, item 105) | unchanged |
| `scripts/prepare-host.sh` | root-owned `/var/lib/<product>` and the account's `state/`, `incoming/`, `config/`, `storage/`; SELinux labels; linger; firewall port | unchanged |
| `rpms.py` | release RPMs and the tools RPM (`/usr/sbin/<product>-admin`, `/usr/bin/<product>`, modules under `/usr/libexec/<product>-tools/`), `Requires: python3, python3-pyyaml, util-linux, rpm, dnf`; the erase guard; `write_delivery` writes `dist/delivery/` with exactly one run's RPMs, with versioned file names | unchanged |
| `bundle.py` / `./build-bundle.sh` | builds selected components (each independently, `--version`, `--build`) and the tools RPM; `--tools` builds only the tools | unchanged |
| `acceptance/manual_run.py` | `--rpm-manual`: runs the manual's command blocks literally by step ID (`STEPS`), typed prompts, real SSH login, stops, interruption, upgrade, retirement and the tools repair, P1 and P2. Today the credentials are on the delivery medium from the start; the scenario relies on the runtime command stopping for missing credentials before `--credentials` runs (`07-manual-runtime-no-credentials`) | reworked (106.1) |
| Backlog 66 | superseded by 69 (install sets through `<product>-admin` + `<product>`) | nothing left to build |
| Backlog 69 | decided: RPM delivery, one command per role, plain directory, phase 1 unsigned, phase 2 signing deferred **not dropped**; "supplier code must not run before the key is checked" (chosen direction, bootstrap) | constraint for this item |
| Backlog 91 | decided, not implemented: one `ERROR:` line when a tools module is missing | independent; the repair path for damaged tools |
| Backlog 104, 105 | strict umask and safe root writes in `prepare_host`; a linked `host.conf` refused | constraints; nothing to change here |

What already meets the requirements (*exists*): requirement 3 for every
delivery after the first (one admin command, tools upgraded by it, the
restart not yet lab-verified), 4 (every command repeats safely), 5
(independent builds; the admin command takes the newest build per component
from any mix of RPMs in one directory), 6, 8 and 9; the final "next" line.

What is actually missing:

- **M1. The first installation of the tools.** No product code can run
  before the tools RPM is installed, so the first command on a new server is
  an OS command (`dnf`), typed by the operator. The product's preflight
  cannot run before it either.
- **M2. Credentials are a second admin command.** The same directory is
  given twice, once with `--credentials`.
- **M3. The tools repair is a separate procedure** with a decision table.
  Item 91 improves its message; its "not installed" row is the same action
  as M1.
- **M4. Assembling one delivery from independent builds** is a manual
  supplier task: each build run writes its own `dist/delivery/`; the
  supplier copies the RPMs of several runs, the credentials and an
  environment file into one directory. No product code checks the result
  before it reaches the server (the admin command does, on the server).

### Credentials after the hand-over (*exists*, unchanged by this item)

The hand-over only places files in `incoming/`. The runtime command takes a
component's files when it installs that component (`move_credentials`). A
component that is already complete in its release's version and build is
skipped by plain `<product>`, so its new files stay in `incoming/` and the
command ends with a `WARNING:` naming `<product> <component>` (with an
environment file `<product> --environment prod1 <component>`). A delivered
file that differs from the one in `state/` stops that command before
anything is copied; the files in `state/` are never replaced silently, and
the manual's stops table says how to resolve it. This item keeps that
behaviour (decision 10) and the manual must show it for a credential
delivery to an installed component.

### Security constraints that decide the design

*Observed (item 69 lab, 2026-10-25, P1 default policy; historical).*
Untrusted shell scripts run for everyone (rule `allow perm=any all :
ftype=text/x-shellscript`) and root may run untrusted Python; fapolicyd does
not protect a delivered `setup.sh`, so authenticity must come from a
signature check. RPM-installed files are trusted through `trust = rpmdb`.
Mounted media and ISO file systems were not part of that run.

*Exists.* The P2 profile (`acceptance/fapolicyd-strict.sh`) removes exactly
that shell-script rule and the two root rules, and sets `trust = rpmdb`,
`integrity = sha256`. *Lab-verified (106.0):* fapolicyd watches `iso9660`
in both profiles, yet P2 does not stop `sudo sh <medium>/install.sh`: the
trusted `sh` only opens the script, `text/x-shellscript` is not among
`%languages`, and the last rule `allow perm=open all : all` allows the
open. P2 denies executing untrusted files, not reading a script.

*Decided (item 69).* The design builds only on `trust = rpmdb` and no other
permissive rule; a site is never asked to relax its policy. Phase 2 signs
the RPMs and verifies them against the product's own key, and on a new
server "supplier code must not run before the key is checked" (the bootstrap
uses OS tools only).

| Setting | `sudo /mnt/install.sh` | `sudo sh /mnt/install.sh` | `sudo dnf ... install /mnt/<tools>.rpm`, then `sudo myproduct-admin /mnt` |
| --- | --- | --- | --- |
| Medium mounted `noexec` (common in CIS/STIG profiles for removable media) | refused: `sudo: unable to execute ...: Permission denied`, no audit record (lab, P-1) | not affected: ran as root (lab, P-2) | nothing is executed from the medium; installs and completes from a `noexec` ISO mount (lab, P-3, P-5) |
| fapolicyd P1 | refused by `noexec` before fapolicyd is reached (lab) | allowed (lab) | trusted through rpmdb; lab-verified from a copied directory (`--rpm-manual`) and from a mounted ISO (106.0) |
| fapolicyd P2 | refused by `noexec` (lab) | **allowed** (lab): the script is opened, not executed; see above | as P1 (lab) |
| SELinux Enforcing | no AVC; the refusal is the mount's (lab, label `iso9660_t`) | no AVC (lab) | no AVC from the ISO mount (lab) |
| Strict umask (077) | umask 0077 in the session and under `sudo` in every case (lab) | as left | item 104; no effect seen from the medium (lab) |
| Phase 1, unsigned | the script is unauthenticated root code, like the unsigned tools RPM (accepted phase 1 exception) | same | the documented phase 1 exception |
| Phase 2, signed | **conflicts with the decided bootstrap**: supplier code runs as root before any signature is checked, and a script has no RPM signature | same | fits: OS tools verify the tools RPM first; the admin command then verifies every package |

The phase 2 conflict alone rules alternative A out, whatever the probe
shows for P1 and P2.

Feeding supplier code to a privileged shell on standard input
(`sudo sh < /mnt/install.sh`) is excluded as well. The calling shell still
opens the file, and that access may or may not be checked depending on the
policy; the installation must not depend on policy-specific differences
between ways of starting code.

`localpkg_gpgcheck` (*exists*, phase 1 exception): the tools line and `DNF`
set `localpkg_gpgcheck=0` on the command line, which overrides that dnf
setting in `/etc/dnf/dnf.conf`. *Lab-verified (P-6):* with
`localpkg_gpgcheck=1` in effect and `%_pkgverify_level` `digest` (OL9's
default), the line without its `--setopt` is refused (`Package
myproduct-tools-0.3.13-1.noarch.rpm is not signed`, `Error: GPG check
FAILED`, exit 1), and the line as documented installs the unsigned
package (exit 0, no event). The RPM policy does not stop it; on such a
host the documented line overrides the site's requirement. The product's preflight cannot guard the first tools installation,
because it is part of the tools; what a host that requires signed local
packages means for phase 1 is decided in decision 6.

### Alternatives

| | A. `install.sh` in the delivery | B. Installation RPM / RPM-based starter | C. Tools pre-installed in the server baseline | D. One product command per delivery (**decided**) |
| --- | --- | --- | --- | --- |
| Idea | a short script that installs or upgrades the tools RPM with dnf and then `exec`s `<product>-admin "$dir"` | an RPM whose scriptlet starts the installation, or a tools RPM that triggers the admin command | the organisation's server build or system administrator installs `<product>-tools` with the OS prerequisites | `sudo myproduct-admin /mnt` is the only product command for every delivery, credentials included (M2); on a new server the manual's tools line comes first, prompted by a note beside the command and by the `command not found` stop |
| Operator | one command on P1 without `noexec`; elsewhere it fails, and a second documented way would be needed | the first command is still a dnf command; no prompts possible inside an RPM transaction | one command per delivery for the operator; the tools step moves to another person and document | one command per delivery; on a new server one extra documented line |
| Developer | a new delivered script, its tests, its place in the build | scriptlets cannot run dnf (the RPM database is locked during the transaction); an asynchronous `systemd-run` from a scriptlet loses the prompts and the output | nothing to build | removes `--credentials`; small change to `install`; manual and harness changes |
| Security | fails or needs a policy change on a strict host; unauthenticated root code before any check | scriptlet code as root (the release RPMs deliberately have only the erase guard) | meets the same security constraints as D; the tools come through the organisation's controlled channel | unchanged boundaries; nothing executes from the medium |
| New code | script + build + tests + harness | large | none | small (106.1, 106.2) |
| Reuse | calls the admin command | poor | full | full |
| Upgrade / interruption | delegated to dnf and the admin command | hard to repeat safely | as today | as today; `dnf install` of installed tools does nothing |
| Phase 2 signing | conflicts with the decided bootstrap | the starter RPM must itself be verified first: same bootstrap | fits | fits; the phase 2 bootstrap replaces the one tools line |

Delivery form (decision 8):

- **A directory (recommended, *exists*):** RPMs, optional environment file
  and `<component>/credentials/` folders, on a medium (USB, DVD) or copied.
  The admin command reads it directly; nothing is unpacked on the server.
  Phase 2 signatures are per RPM, so a directory of signed RPMs plus the key
  fits without a further envelope.
- **One archive file:** needs an extraction step on the server (where, as
  whom, which umask, disk space, a link or `..` in the archive), an extra
  command and a new safety surface; integrity would need its own signature
  (the bundle archive and its signature were removed by backlog 95.3).
  Not recommended.
- **An ISO image of the directory:** a transport form the supplier can burn
  or write to USB; on the server it is the same directory. No product change.

### Decisions (product owner, 2026-12-21)

1. **Alternative D.** `sudo <product>-admin <directory>` is the one product
   command for the administrator on every delivery. No `install.sh`, no
   installation RPM and no automation of the runtime step are built. On a
   new server the documented tools line comes first (106.2). Pre-installing
   the tools in a server's baseline (C) remains each customer's
   organisational choice and needs no product change.
2. **Credentials in the main command.** The admin command hands over any
   `<component>/credentials/` in the directory; `--credentials` is removed;
   a credentials-only directory uses the same command (106.1). What else
   that command does for a credentials-only directory is decision 9.
3. **Order of work.** The lab probe 106.0 comes before the product changes
   of 106.1 and 106.2. It confirms the decided flow (P-3 to P-6) and records
   evidence for the rejected `install.sh` (P-1, P-2); a result that
   contradicts the decision goes back to the product owner.

Questions 4–10 below were decided the same day by accepting the
item's recommendations:

4. **Versioned tools file name.** The tools RPM keeps its versioned name in
   `dist/rpm/` and `dist/delivery/`; the manual's tools line keeps its glob.
5. **Assembling a delivery** from independent builds stays a documented
   supplier task: one directory with the builds' RPMs, the environment file,
   the credential folders and exactly one tools RPM, the newest. No
   build-side command now.
6. **Hosts that require signed local packages:** the customer's requirement
   is respected. The manual's prerequisites name that phase 1 RPMs are
   unsigned and need the customer's acceptance on such a host; the product
   does not try to detect or override it beyond today's documented
   `--setopt`. P-6 records what actually happens. *Confirmed with the P-6
   evidence (2026-12-21), together with findings 2 and 3 of the probe: the
   manual (106.2) says plainly not to run the tools line where the tools
   are installed.*
7. **Runtime user:** one command, `myproduct`, in the account's own login,
   no automation (already decision 1).
8. **Delivery form:** a directory, on a medium or copied; an ISO image only
   as a transport form.
9. **Credentials-only and empty directories:** a directory with
   credentials and no product RPM only hands them over (no installation,
   removal, host preparation or retirement; it needs a prepared host and an
   installed release of each component addressed). A directory with
   neither product RPMs nor credentials is refused. The transition from
   older tools is documented, without compatibility code.
10. **New credentials for an installed component:** today's behaviour stays;
    the runtime user runs the named `myproduct <component>` command to take
    them. Automatic reinstallation would be its own item.
11. **Repeated hand-over of credentials already in `state/`** (2026-12-22):
    today's behaviour stays; see 106.1.

Questions 1–3 of the first version of this item are closed by decisions 1
and 2.

### Decided flow and its details

**106.1 Credentials in `sudo <product>-admin <directory>`** (*decided*;
details *proposed* where marked)

- RPM delivery, order: `answers`, `preflight`,
  `install_packages`, `prepare_host`, `check_trust`, credential hand-over,
  `retire`, the "next" line, `PASS`. The releases must be installed before
  the credential folders are checked against them, and `incoming/` must
  exist. A credential stop leaves the installed packages in place, starts
  no retirement and reports no `PASS`; the repeat after the fix continues.
- The delivery is read once: the same scan finds the product RPMs and the
  credential folders. A delivery without credentials is normal. Reuse
  `read_credentials` and `WRITE_INCOMING` with their checks; only the
  "no credentials" error goes.
- Credentials-only directory, no product RPM (decision 9):
  keep today's narrow effect. It needs a prepared host and an installed
  release of each component addressed; it hands over the credentials and
  does not install or remove RPMs, prepare the host again or retire. This
  is decided from the directory's content, with no option or setting. Like
  today's `--credentials`, it does not run `answers`, so item 105's
  `host.conf` check is not part of it.
- A directory with neither product RPMs nor credentials (decision 9):
  refused with one `ERROR:` naming the directory and the expected layout. Today the admin command accepts it (nothing installed,
  host prepared again, retirement); the manual's "repeat step 3" for
  retirement is with the delivery mounted, so it still holds RPMs.
- Messages: a successful hand-over still ends with
  `[OK] credentials are in /var/lib/<product>/incoming for <account>`; the
  runtime command's message for an interrupted copy no longer names
  `--credentials` (`tools/runtime.py`, text only).
- Transition (decision 9; documentation, no compatibility code): a server
  whose tools predate this item ignores credentials in a credentials-only
  directory and can still report `PASS`. The supplier delivers the new
  tools (with any RPM delivery) before the first credentials-only delivery
  under the new manual, and the manual's expected output names the
  credentials line, so its absence is visible.

*Implemented (tools `0.3.14`; lab-verified in 106.3).*
`install` scans the directory once (`scan`: product RPMs and
`credential_folders`), refuses a directory with neither, hands over
credentials-only directories without `answers`, preflight or retirement
(`--user`/`--port` refused there), and in an RPM delivery calls
`hand_over_credentials` between `check_trust` and `retire`.
`--credentials` is gone (an unknown option, exit 2). The manual's step 3
carries the credentials lines and the credentials-only paragraph with the
transition note; step 4 is "Remove the medium" with the `scp`
alternative. `--rpm-manual` runs both first-installation scenarios of the
test plan, one per profile: on P1 the credentials come with the RPMs; on
P2 they come in a credentials-only directory after the runtime stop. On
both, a credentials-only repeat and a different file on another medium
(refused, no `PASS`) follow. Criterion 10 has separate product tests of the
admin hand-over and of the runtime command's warning and installation, not
one test of both; the lab keeps the `scp` form for it. Criterion 9 is
partly covered: a product test starts from the state an interrupted
hand-over leaves; no lab step interrupts the admin command's hand-over.

*Decided (product owner, 2026-12-22, decision 11):* the repeated hand-over
keeps its behaviour. An admin run on a delivery that still holds credentials
the runtime user has already moved to `state/` copies them into `incoming/`
again. Plain `myproduct` then warns that the component does not use them
yet, and the named `myproduct <component>` finds them identical, removes the
copies and reinstalls the component. Files that differ from `state/` stop
that command before anything is copied, so a credential in use is never
overwritten. The cost is an unnecessary warning and restart. If it proves a
nuisance in practice, the runtime command, not the admin command, should
remove identical copies, so root need not read the account's files; that
would be its own item.

**106.2 The tools line in the manual** (*decided*: D; text *proposed*)

- The ordinary flow is `sudo myproduct-admin /mnt`, with a note beside it:
  on a new server, sudo may report that this command is not found; then
  follow "Install the tools" once and repeat this command.
- The stops table gets the `command not found` row: on a new server,
  install the tools and repeat; if the command is still not found, or the
  tools are already installed, follow "Repair the tools".
- "Repair the tools" keeps its distinction between missing, damaged, older
  and newer tools; an ordinary `dnf install` of the same version does not
  restore a missing file (item 91 covers the message).
- The tools RPM keeps its versioned file name in `dist/rpm/` and
  `dist/delivery/`, and the tools line its glob (decision 4). A
  supplier-assembled delivery holds exactly one tools RPM, the newest
  (decision 5).

*Implemented (manual text and tests; lab-verified in 106.3).* Step 2 is
"Install the tools (new server only)", says to go on with step 3 when
unsure, and says plainly never to run the line where the tools are
installed (P-3). Step 3 has the `command not found` note; the stops table
has its row, sending a repeated stop or earlier installed tools to "Repair
the tools", which keeps its four cases and says why step 2 does not repair
tools of the same version. "Before you begin" names exactly one tools RPM,
the newest (decision 5), and that on a host requiring signed local packages
steps 2 and 3 install the unsigned packages anyway and need the security
administrator's acceptance (decision 6). `test_manual` checks the note, the
row, the warning and the prerequisite; `--rpm-manual` runs the admin
command before the tools (`06-manual-admin-no-tools`) and requires the
documented stop. Step IDs are unchanged. The walkthrough counts in
`acceptance/OPERATOR-REVIEW.md` are recounted.

*106.3 harness.* `--rpm-manual` delivers every
delivery as an ISO image written on DEV and mounted at `/mnt` with
`ro,noexec,nosuid,nodev`; the manual's `umount` line runs before each next
medium (`check_medium` requires the options, the content and the modes:
RPMs `0644`, credentials private, all root-owned). The first medium carries
a tools RPM one patch version older than `tools/VERSION`, built from a clone
of the checkout with only that file changed (as the probe's fixtures); the
upgrade medium carries this checkout's tools, so `09-manual-admin-upgrade`
is a real tools upgrade through the admin command, which must install and
start the newer tools and continue to `PASS` (`check_tools_upgrade`). Both
tools packages hold the same code: the transition from tools that predate
106.1 (criterion 15) stays a review and manual check. The fixed matrix is
unchanged. The tools fixture script and the version arithmetic moved from
the probe to `manual_run.py`, which both scenarios use.

*Lab run (106.3).* `rpm-manual-02a35c8` (P1, 80 steps) and
`rpm-manual-p2-02a35c8` (P2, 82 steps), 2026-12-22: CLEAN PASS, SELinux
Enforcing, umask 0077, every delivery on a loop-mounted
`ro,noexec,nosuid,nodev` ISO image, tools `0.3.13` upgraded to `0.3.14`
by the admin command. Details are in `acceptance/RESULTS.md`. The first
attempt on `b641cf4` stopped on both profiles at
`09-manual-admin-retire-repeat` on a harness expectation (platform reported
from the upgrade medium, which holds only help); `02a35c8` fixed the
expectation with a scenario test.

*Independent review (2026-12-22) and its fixes (tools `0.3.15`, local tests
only; the lab run above predates them).* The review of `b641cf4` found:
another product's RPM whose file name starts with `<product>-` made the
command take the RPM path, prepare the host and retire releases (F1); a
linked component folder was passed over, so the run ended with `PASS`
without its credentials (F2); the delivery path was opened three times, so
a path changed during the run could mix two deliveries (F4); an empty
`--user` was accepted for credentials only (F9); the harness's admin
repeats expected platform from the upgrade medium (F3, fixed in `02a35c8`
before the lab run). The command now opens the delivery once and reads
everything through that descriptor; the package metadata of the private
copies, not the file names, decides between the RPM path, credentials only
and the refusal; any link at the top of the delivery is refused before any
change; `--user`/`--port` count when given at all. `test_admin` has a test
for each, failing on the previous code. The harness keeps each image file
`0600` in a `0700` folder on every host (F5), requires each medium to hold
exactly the scenario's declared entries and types, checks the order of a
tools upgrade (no release before the tools; the release installed by the
started tools after their preflight) and that a credentials-only run shows
no preflight or host preparation, and checks `incoming/` on P1 right after
the first admin command (F6). The manual separates a credentials-only
delivery under "Before you begin", makes "Repair the tools" the named
exception to step 2's warning, requires a delivery with RPM files to
recreate a lost `host.conf`, and stops at the supplier when a delivered
credential is meant to replace one in use (F7, F8). Needs a new
`--rpm-manual` run on P1 and P2.

*Follow-up review of `a60ff3e` (2026-12-22) and its fixes (tools `0.3.16`,
local tests only).* The single open covers one process: newly installed
tools open the path again, so a path changed exactly at that restart
installs from the new directory, packages and credentials alike. The manual
now requires the medium to stay mounted and unchanged until the command
ends; carrying the directory over the restart is not built, because the
supported delivery is a read-only medium or a copy that nobody changes, and
the check would need a new argument between tools versions (R1). "If a
command stops" no longer says that every command can be repeated: an
interrupted step 2 goes to "Repair the tools" (R2). The lab's credentials
check compares the certificate as well as the key (R3). The delivery's
descriptor is closed also when the private directory cannot be created
(R4). An unreadable RPM file is named as delivered, not as its private copy,
and the manual gives the order: delivered files, questions, preflight,
installation (R5). Credentials only, and what its medium shows, is
described also for a component whose first installation stopped on missing
credentials (R6). Stale lab statements are corrected (R7).

*Lab run of the final code.* `rpm-manual-a146b2d` (P1, 81 steps) and
`rpm-manual-p2-a146b2d` (P2, 82 steps), 2026-12-22: CLEAN PASS, tools
`0.3.15` upgraded to `0.3.16`. `a146b2d` differs from the closing commit
`9237e3b` only in this file. The fixed matrix followed on `f8e551f` (the
same code), eight runs, all CLEAN PASS. Details are in
`acceptance/RESULTS.md`.

Verification still outstanding: the
upgrade from tools that really predate 106.1 (criterion 15, a separate
check: both lab tools versions hold the same code); a comparison of the
host state before and after a credentials-only delivery; and an
interruption during the admin command's own hand-over (criterion 9).

**Runtime user** (*decided*: no automation). One command, `myproduct`, in
the account's own login. Automating it from the admin command would need
the account's systemd session, `XDG_RUNTIME_DIR` and D-Bus outside a real
login (the item 69 lab showed that `sudo -iu` gives no user session), would
move the runtime questions, the environment file and exported `@@$NAME@@`
values into the root command, and would blur the role separation the review
guide relies on.

What becomes simpler: one admin command per delivery, credentials included;
the operator no longer decides when credentials need their own command; the
admin command loses an option. Administrator commands after mounting,
counted honestly (today, then D): a first installation with credentials
3 (tools line, admin, `--credentials`), then 2, or 3 when the note is
missed and the first attempt stops with `command not found`; without
credentials 2, then 2 or 3; a later delivery with credentials 2, then 1. The gain on a new server is that the order is given by the
manual and the stop, not by knowing it. Complexity added: one call and the
content check in `install`, the narrow credentials-only path; no new
setting, mode, file format or state record.

### Implementation tasks

| Task | Content | Size | Complexity |
| --- | --- | --- | --- |
| 106.0 Lab probe (before any product change) | see "Lab probe" below; probe only, no product code | one lab session; a small probe script and fixtures under `acceptance/` | medium (baselines, ISO and test packages) |
| 106.1 Credentials in the main command | `tools/admin.py` (`install`, the content check, the credentials-only path, the empty-directory refusal, removal of `--credentials` and its usage line); the message in `tools/runtime.py`; `tools/VERSION`; `tests/platform_tests/test_admin.py`, `tests/platform_tests/test_manual.py`; `docs/PRODUCTION-INSTALL.md` steps 3–4, everyday tasks and stops; `README.md` and `ARCHITECTURE.md` (`--credentials`); `acceptance/manual_run.py` and `acceptance/test_manual_run.py` (both scenarios below); `acceptance/README.md`; `acceptance/test_removed_concepts.py` (`--credentials` gone); review guide "Host preparation" contract | about 40–80 product lines, 120–250 test and harness lines | medium (order of stops, the two paths, the harness rework) |
| 106.2 Manual for the tools line | `docs/PRODUCTION-INSTALL.md` (note, stop row, "Repair the tools"; the prerequisite that unsigned phase 1 RPMs need the customer's acceptance where local packages must be signed, decision 6; the supplier's delivery layout, decision 5); `test_manual`; `manual_run.py` (`STEPS`); walkthrough counts in `acceptance/OPERATOR-REVIEW.md` | manual text, 20–60 test and harness lines | low |
| 106.3 Lab run | `--rpm-manual` on P1 and P2 with the item 104 strict umask, the delivery on a read-only `noexec` mount, and a real tools upgrade between two tools versions; the fixed matrix | lab | as item 104 |

`docs/RPM-DELIVERY-PLAN.md` and `docs/INSTALL-SET-PLAN.md` are historical
plans; they get no change beyond what their existing status notes require.

### Acceptance criteria

| # | Case | Expected | Level |
| --- | --- | --- | --- |
| 1 | New server, tools not installed, delivery on a read-only `noexec` mount | the manual's tools line, then `sudo myproduct-admin /mnt`, completes; a first attempt without tools stops with `command not found` and the manual's row resolves it; nothing executed from the medium | real lab |
| 2 | First installation with credentials in the delivery | one admin command installs, prepares the host and puts the credentials in `incoming/`; `myproduct` then installs without a credential stop | product test and real lab |
| 3 | RPM delivery without credentials | completes; no credential message, no error | product test |
| 4 | Credentials-only directory on a prepared host | credentials handed over; no RPM installed **or removed**, no host preparation, no retirement; identical repeat says `is already there` | product test and real lab |
| 5 | Credentials-only directory on an unprepared host, or for a component without an installed release | refused naming what is missing; nothing changed | product test |
| 6 | A directory with neither product RPMs nor credentials, or only another product's files | refused with one `ERROR:` | product test |
| 7 | A delivered credential differs from one in `incoming/` | stops before copying, naming the file; installed packages stay; no retirement and no `PASS`; the repeat after the fix completes | product test |
| 8 | A credential stop while an older release qualifies for retirement | nothing retired until the stop is resolved | product test |
| 9 | Interruption at each stage (tools, releases, host preparation, credentials with several files, retirement) | a new process with the same command completes; files already in `incoming/` intact | product tests; real lab (interruption step) |
| 10 | New credentials for an already completed component | the admin command hands them over; plain `myproduct` warns and names `myproduct <component>`, which takes them; with an environment file the named command carries `--environment prod1` | product test and real lab |
| 11 | A delivered credential differs from the one in `state/` | the runtime command stops before copying; `state/` unchanged; the manual's row resolves it | existing product test; real lab |
| 12 | A repeat after the runtime command consumed the files | no change to `state/`; no hidden credential change | product test |
| 13 | Upgrade with newer tools and releases | one admin command; the tools upgrade first and the new command continues to `PASS` with the same answers | product test beyond the `execv`; real lab with two tools versions |
| 14 | Interrupted tools upgrade so that the admin command does not start | "Repair the tools" restores it | real lab (existing repair step) |
| 15 | Tools from before this item, credentials-only directory | the missing credentials line is visible in the documented expected output; the transition is documented | review and manual check |
| 16 | fapolicyd P1 and P2, SELinux Enforcing, umask `077` for both roles | criteria 1–14 without unexpected FANOTIFY or AVC denials | real lab |
| 17 | `--credentials` | refused as an unknown option | product test |
| 18 | Scope | no new script, setting, state record or operating mode; one product command per role | review |
| 19 | Operator review | count every command including failed attempts, typed characters, account switches and manual edits: a first installation with credentials needs no more commands than today; a later delivery with credentials needs one admin command fewer; the operator never decides the installation order | AI walkthrough; human trial stays item 68 |

### Lab probe (106.0)

A bounded probe on an OL9 VM, SELinux Enforcing. Each case starts from its
declared baseline: a rollback to `clean-agent`, then for P2
`acceptance/fapolicyd-strict.sh` before anything of the product is
installed (the script requires that). P-4, P-1 and P-2 run first, with no
tools; the P-3 states follow in order, each reached by a declared setup
step (the newer fixture installed, then a downgrade to the older one) whose
installed version is checked; P-5 follows; P-6 runs after a second rollback
and the same preparation. The delivery is a read-only
loop-mounted ISO image (`-o ro,noexec,nosuid,nodev`) holding the current
tools RPM, the release RPMs (platform and help) and a harmless probe `install.sh` with mode
`0755` that writes one line and runs `rpm -q <product>-tools`. Tools
packages of an older and a newer version are built for the probe from the
current tools with another `tools/VERSION` in a probe checkout
(`./build-bundle.sh --tools`); they are probe fixtures, not deliveries.
The image is written with `xorriso` on DEV and must keep file names,
case and modes.

Record for every case: the exit status and message; the effective mount
options and file system type (`findmnt`); `ls -Z` of the mount point, the
script and the RPMs; the effective umask under `sudo`; the effective
fapolicyd rules (`fapolicyd-cli --list`), `trust`, `integrity` and the
watched file systems; the effective dnf and RPM verification settings; the
installed tools version and `rpm -V` before and after; `ausearch -m
FANOTIFY,AVC,USER_AVC` since the case started. Denials expected in P-1 and P-2 are
reported apart from any denial in the supported path.

| Case | Baseline | Question |
| --- | --- | --- |
| P-1 `sudo /mnt/install.sh` | no tools | is direct execution refused on the `noexec` mount, and what do `sudo` and the audit records report? |
| P-2 `sudo sh /mnt/install.sh` | no tools | allowed on P1, denied on P2? |
| P-4 `sudo myproduct-admin /mnt` | no tools (run before any tools installation) | the exact message the operator sees, for the note and the stops table |
| P-3 the tools line | no tools; the same version; an older one; a newer one installed | installs, upgrades, or reports nothing to do; exit status and message for each |
| P-5 `sudo myproduct-admin /mnt` from the ISO mount after the tools line | tools installed, a valid runtime account, `subj_cache_size` and the documented OS prerequisites | completes on P1 and P2 without denials |
| P-6 the tools line with `localpkg_gpgcheck=1` in `/etc/dnf/dnf.conf`, with and without the line's `--setopt` | no tools | what the setopt overrides, whether the RPM verification policy still refuses an unsigned package, what the operator sees (decision 6) |

P-1 and P-2 record evidence for the rejected `install.sh`; P-3 to P-6
confirm the decided flow. The probe is not verification of 106.1 or 106.2
(106.3 is).

*Exists.* `acceptance/install_probe.py`, run by
`acceptance/acceptance.py --install-probe` (with `--strict-fapolicyd` for
P2); the steps and what each requires are in
[acceptance/README.md](acceptance/README.md). `04-iso` installs `xorriso`
on DEV, which is rolled back before every run.
The tools line is the manual's, with `sudo -n` and `-y` for the answer the
operator types. Recorded cases (P-1, P-2, P-4, P-6) fail only when the
probe cannot record or a case does not start from its declared state
(checked before its command); P-3 with a newer version installed records
the version left and the exit status and requires no event; the supported
path (P-3, P-5) fails on any FANOTIFY, AVC or USER_AVC event. The final
audit step collects without the check, because P-1 and P-2 may be denied
on purpose. Local checks: `acceptance/test_install_probe.py`.

*Lab results (`ff657e3`, 2026-12-21).* `install-probe-p1-ff657e3-20261221-2027`
(41 steps) and `install-probe-p2-ff657e3-20261221-2027` (43 steps), both
CLEAN PASS, recorded the same results; no case had a FANOTIFY, AVC or
USER_AVC record ([acceptance/RESULTS.md](acceptance/RESULTS.md)). Mount
`iso9660 ro,nosuid,nodev,noexec`, label `iso9660_t`; fapolicyd watches
`iso9660` in both profiles; umask 0077 in the session and under `sudo`.

| Case | Result (P1 and P2) |
| --- | --- |
| P-4 admin command without tools | exit 1, `sudo: myproduct-admin: command not found` |
| P-1 `sudo /mnt/probe/install.sh` | exit 1, `sudo: unable to execute /mnt/probe/install.sh: Permission denied` (`noexec`) |
| P-2 `sudo sh /mnt/probe/install.sh` | exit 0, ran as root, also on P2 |
| P-3 no tools | exit 0, installed 0.3.13 |
| P-3 same version | exit 0, `Package ... is already installed.`, `Nothing to do.` |
| P-3 newer (0.3.14) installed | exit 0, **downgraded to 0.3.13** without asking |
| P-3 older (0.3.12) installed | exit 0, upgraded to 0.3.13 |
| P-5 admin command after the tools line | exit 0, `PASS: myproduct-admin completed`; tools unchanged (`rpm -V`) |
| P-6 `localpkg_gpgcheck=1`, line without `--setopt` | exit 1, `... is not signed`, `Error: GPG check FAILED` |
| P-6 `localpkg_gpgcheck=1`, line as documented | exit 0, installed the unsigned 0.3.13 |

Findings for the product owner (not decided):

1. **The decided flow works from a restricted medium.** The tools line and
   the admin command install and complete from a read-only `noexec` ISO
   on P1 and P2 with no denial; nothing has to run from the medium. P-4's
   message is the one the 106.2 note and stops table describe.
2. **The tools line downgrades newer tools** (P-3). `dnf install` of a
   named RPM file replaces a newer installed version, exit 0. The line is
   safe only where no tools, or the same or an older version, are
   installed. 106.2 already directs it to new servers and sends newer
   tools to "Repair the tools"; the manual must say plainly not to run it
   where the tools are installed.
3. **On a host that requires signed local packages, the documented line
   installs unsigned tools anyway** (P-6). This is what decision 6 accepts
   as the phase 1 exception with a stated prerequisite; the lab confirms
   that the RPM policy does not stop it, so the prerequisite text is the
   only safeguard until phase 2 signing. The product owner should confirm
   decision 6 with this evidence.
4. **`install.sh` is not stopped by P2** (P-2, `sudo sh`); only `noexec`
   stops the direct form (P-1). This does not change the decision against
   alternative A, which rests on the phase 2 conflict, and the earlier
   expectation in the security table is corrected above.

### Product and lab test plan

- Product tests (`tests/platform_tests/test_admin.py`): criteria 2–9, 12,
  13 and 17 with the existing fake host; the order of package
  installation, host preparation, credentials and retirement; the
  continuation after the simulated tools restart, not only the `execv`.
- Runtime (`tests/platform_tests/test_runtime.py`): criterion 10's warning and the component install
  taking the files, with and without an environment.
- Manual drift (`test_manual`): the manual's commands parse with the real
  parser; no `--credentials`; the note and the `command not found` row
  exist.
- Harness (`acceptance/test_manual_run.py`, `manual_run.py`): `STEPS`
  matches the manual. Two first-installation scenarios replace today's:
  credentials on the delivery medium with the RPMs, and a delivery without
  credentials followed by a separate credentials-only delivery (the
  runtime stop before the credentials keeps its place there). Add a
  credential delivery to an installed component (criterion 10).
- `acceptance/test_removed_concepts.py`: `--credentials` stays gone.
- Real lab (106.3): `--rpm-manual` on P1 and P2 with the delivery on a
  read-only `noexec` mount, the item 104 strict umask, and a tools upgrade
  between two real tools versions; then the fixed matrix.
  `acceptance/RESULTS.md` gets only the new results.

### Understandability review (of this plan)

Operator, first installation on a new strict server with credentials
(static walkthrough, OS and accounts prepared): mount the medium, read the
note, install the tools, run the admin command, answer account and port,
log in as the runtime user, run `myproduct`, answer public address and IP
address. Understandable; the note beside the command keeps an expected
`command not found` from looking like a defect. No human trial yet
(item 68).

Developer, a likely later change to credential validation: still only
`read_credentials` (safe reading), the hand-over, `WRITE_INCOMING`
(writing as the account) and `move_credentials` (into `state/`). No new
class, configuration file, manifest or state record; the only new logic is
deciding from the delivery's content which existing steps run.

### Open questions for the product owner

None. Questions 1–10 are closed by decisions 1–10 above, and the repeated
hand-over by decision 11. A lab result that contradicts a decision goes back
to the product owner (decision 3).

### Out of scope

Signing (item 69 phase 2), the tools module message (item 91), a setting
command (decided against on 2026-11-07), internal package repositories,
credential rotation, and changes to `runtime.py` beyond one message text.

## 105. Write root-owned host files without following a planted link

Status: **implemented and reviewed five times; ordinary install, repeat and
retirement (case 5) lab-verified with item 104 on 2026-12-22** (`a146b2d` and
`f8e551f`, tools `0.3.16`); the other cases have product tests, as planned. Found in the independent
review of item 104 on 2026-12-21; decided by the product owner the same day. The code map uses the branch at `982c0b7` (tools
`0.3.12`); `main` at `9258845` behaves the same. Related items include
46 (done; the same class of problem in `prepare-host.sh`, text in the git
history) and
[104](#104-install-and-run-correctly-under-a-strict-umask).

### Background

*Exists.* `tools/admin.py` `prepare_host` writes the port as root through
a fixed temporary name, then renames it:

```python
partial = directory / "host.conf.partial"
partial.write_text(...)   # follows a link at that name
partial.chmod(0o644)      # follows it too
os.replace(str(partial), str(host_conf(product)))
```

If `/etc/<product>/host.conf.partial` already exists as a symbolic link,
root writes the port text into the link's target and gives that target
mode `0644`. `os.replace` then moves the link itself to `host.conf`, so
`host.conf` points to the other file afterwards. Only an account that can
write in `/etc/<product>` can plant such a link. Since item 104 the
directory must be owned by root and gets mode `0755` before the write, so
the link must have been planted while the directory was writable by
another account, or by root itself (for example a leftover from manual
work).

*Exists.* The reviewer reproduced the overwrite in an isolated test
directory on `9258845` and on `ca88512`.

*Exists, same pattern.* `retire` writes `/run/<product>/erase-authorization`
through `erase-authorization.partial` with `write_text` and `os.replace`,
after `mkdir(mode=0o700, exist_ok=True)`, which neither checks nor repairs
an existing directory. `/run` is root-owned and only root writes under
`/run/<product>`, so this is lower risk; it is listed so the decision
covers both writers.

*Exists, already safe.* The `--credentials` child writes `incoming/` files
with `os.open(..., dir_fd=...)` and refuses links (`O_NOFOLLOW`), and
`prepare-host.sh` refuses links and foreign owners before changing modes
(item 46).

### Goal

Root never writes through, changes the mode of, or publishes a link that
it did not create when it writes a host file.

### Decisions (product owner, 2026-12-21)

1. **Remove a stale temporary name and continue.** If the temporary name
   (`host.conf.partial`, `erase-authorization.partial`) exists as a regular
   file, a symbolic link or a hard link, the command removes that name and
   continues; removing a name never follows a link, so the target is left
   unchanged. If a directory has that name, the command stops with a
   message naming the path. No recursive removal.
2. **Both writers in this item.** `host.conf` in `/etc/<product>` and
   `erase-authorization` in `/run/<product>` use the same safe write. The
   access modes stay different: `/etc/<product>` `0755` with `host.conf`
   `0644` (the runtime account reads it), `/run/<product>` `0700` (root
   only).
3. **Exclusive creation.** The new temporary file is created exclusively,
   so the write never opens an existing file, symbolic link or hard link.
4. **Keep publication and recovery.** The file is still published
   atomically with a rename over the final name, and a repeat of
   `sudo <product>-admin` after an interruption completes the write.
5. **No new lock.** Concurrent admin runs are considered within today's
   supported operation (one administrator runs the command; dnf serializes
   its own transactions). No locking mechanism is added without a concrete
   need.
6. **Simplest implementation.** No general refactoring.
7. **Refuse a linked `host.conf`** (product owner, 2026-12-21, after the
   implementation review). Reading the port never follows a link: if
   `/etc/<product>/host.conf` is a link or any other non-regular file,
   the command stops before any change and asks the administrator to
   inspect and correct it. This applies to every reader of the port
   (`host.configured_port`: the administrator command and the runtime
   command). Implemented by reading only from a root-owned
   `/etc/<product>` that no other account can write in (`0700` is read and
   later repaired by the administrator command), opening `host.conf` with
   `O_NOFOLLOW` and checking the open file with `fstat` (a regular file
   owned by root that no other account can write; invalid UTF-8 is
   refused with the same remedy). The runtime
   command reads it before `init-layout`, also when no new gateway config
   needs the port, so a broken `host.conf` stops every run before its
   first change.
8. **The runtime command requires `host.conf`** (product owner, 2026-12-21,
   after the fourth review). Every runtime run needs a valid `host.conf`
   before its first change, also one that creates no gateway config: a
   missing file stops it before `init-layout` and tells the administrator
   to run `sudo <product>-admin <delivery directory>` with the original
   HTTPS port. The administrator command still accepts a missing file
   (a first installation asks for the port). The manual tells the
   administrator to give the original port when recreating `host.conf`.
9. **The port read has the asked port's range** (same decision). The port
   in `host.conf` must be 1024–65535, checked by the same `port_number`
   (moved to `tools/host.py`) that checks the operator's answer and
   `--port`; outside it, both commands stop before any change.
   `prepare-host.sh` keeps its own check.

### Proposed implementation

- One small helper in `tools/admin.py`, used by `prepare_host` and
  `retire`: given the directory, the final name, the text and the mode,
  remove a stale `<name>.partial` unless it is a directory (then stop
  naming it), create it with
  `os.open(..., O_WRONLY | O_CREAT | O_EXCL | O_CLOEXEC, mode)` (`O_EXCL`
  also refuses a symbolic link, so `O_NOFOLLOW` adds nothing),
  write, `fchmod` to the mode (the umask must not reduce it, item 104),
  `fsync`, close, then `os.replace` onto the final name. Use names relative
  to the directory as the existing `--credentials` child does only if it
  keeps the helper simpler; the directory itself is checked first.
- `/run/<product>`: check it as `public_directory` checks `/etc/<product>`
  (a root-owned directory, not a link) and give it mode `0700` explicitly,
  also when it exists. Prefer a parameter for the mode over a second
  function.
- Give `erase-authorization` mode `0600` explicitly (proposed): only
  root reads it, from the package's erase guard; today its mode comes from
  the umask, inside the `0700` directory.
- Raise `tools/VERSION`.
- Concurrency (decision 5): complete, atomic replacement requires one
  admin command at a time; the manual's step 3 says so. Two runs at the
  same time never write through a link, but the review of the
  implementation showed that one can publish the other's unfinished file
  (for example an empty `host.conf`, left so if the other run is also
  interrupted before writing). A repeat then stops at the invalid
  `host.conf` ("has no HTTPS_PORT line"): the administrator must inspect and
  correct it before retrying. No lock; the helper's docstring states this.

### Acceptance criteria

| # | Case | Expected | Level |
| --- | --- | --- | --- |
| 1 | `host.conf.partial` is a symbolic link to another file | The link is removed; the other file's content and mode are unchanged; `host.conf` is a regular `0644` file with the port | Product test |
| 2 | `host.conf.partial` is a hard link to another file, or a regular file left by an interrupted run | The name is removed and the run completes; a hard-linked file's content and mode are unchanged; `host.conf` holds the port | Product test |
| 2a | `host.conf.partial` is a directory (empty or not) | The command stops naming the path; the directory and its content are unchanged | Product test |
| 3 | `host.conf` itself is a link (to a file with or without a valid port, or dangling), a directory or a FIFO; `/etc/<product>` a link, a file or writable by others | The administrator and the runtime command stop before any change (the runtime command before `init-layout` and before finishing an unfinished install), naming the path; the link and its target are unchanged (decision 7). The write itself would also replace a link without following it (`os.replace`), kept as a regression test | Product test |
| 3a | `host.conf` is missing on a prepared host: first installation, an unfinished install, a named component, `--environment` | The runtime command stops before `init-layout` naming the file and the original-port remedy; the administrator command still installs a new host (decision 8) | Product test |
| 3b | `host.conf` holds `HTTPS_PORT=` `0`, `80`, `1023`, `65536`, `99999` or a very long number; `1024` and `65535` | Out of range: the administrator command stops before preflight and package installation, the runtime command before `init-layout`, after `status --json` and any applicable read-only environment checks; the bounds are read (decision 9) | Product test |
| 4 | The same cases for `erase-authorization.partial` | As 1, 2 and 2a; the retirement's authorization still works once and is removed afterwards | Product test |
| 4a | `/run/<product>` is a link, not a directory, owned by another account, or has another mode | A link, non-directory or foreign owner is refused naming the path; an existing root-owned directory gets `0700` | Product test |
| 4b | Interruption after the temporary file is written, before the rename | A repeat removes it and completes; `host.conf` is never partly written | Product test |
| 4c | Under umask `077` and `027` | `host.conf` `0644`, `/etc/<product>` `0755`, `/run/<product>` `0700`, `erase-authorization` `0600` | Product test |
| 5 | Strict umask (item 104) and ordinary install, repeat and retirement | Unchanged results | Existing tests and the next lab run |
| 6 | Scope | One helper, no lock, no recursive removal, no general refactoring | Review |

### Out of scope

A general audit of every root write on the host, and changes to
`prepare-host.sh` (item 46 covers it).

## 104. Install and run correctly under a strict umask

Status: **implemented and reviewed; lab-verified with umask `077` by
`--rpm-manual` on P1 and P2 (`a146b2d`) and with umask `022` by the fixed
matrix (`f8e551f`), 2026-12-22, and again on `49e739f` and `752917a`
(2026-12-23)**. Requested by the product
owner on 2026-12-21 after the first installation on a physical offline
server. The code map uses `main` at `d81f92b` (tools `0.3.11`). Related
items include
[68](#68-human-operator-trial-on-a-fresh-vm) (human test of the
manual),
[69](#69-paper-first-installation-for-closed-networks) (RPM delivery
and host preparation) and
[96](#96-fapolicyd-ld_so-denials-from-subject-cache-slot-collisions-above-pid-subj_cache_size)
(another host setting the lab did not exercise at first).

The labels *exists*, *observed* and *stated* distinguish repository
behaviour, what happened on the server and the product owner's account.
*Decided* identifies the requirements and *proposed* describes how to meet
them.

### Background

*Observed.* On a physical Oracle Linux 9 server, `sudo sms-admin
~/levering` completed after the `subj_cache_size` fix. The runtime
account's first `sms` then stopped with:

```text
Errno 13: Permission denied /etc/sms/host.conf
```

The administrator's `umask` was `0077`, and `/etc/sms` was `drwx------`
(root only). `host.conf` itself was `0644`. `sudo chmod 755 /etc/sms` is
the manual workaround on that server.

*Exists.* `tools/admin.py` `prepare_host` creates the directory with
`directory.mkdir(mode=0o755, exist_ok=True)`. The kernel removes the
caller's umask bits from that mode, and sudo keeps a stricter user umask
(its default `umask 0022` setting is combined with the user's, not
substituted for it). The file is given its mode explicitly
(`partial.chmod(0o644)`); the directory is not, and an existing directory
is never corrected. `/usr/bin/<product>` (`tools/runtime.py`) reads the
port through `host.configured_port` as the runtime account, so it cannot
pass a root-only `/etc/<product>`.

*Exists.* The acceptance VMs run every account with OL9's default umask
`0022`, and no product test runs host preparation under another umask.
`test_admin.py` checks the mode of `host.conf` but not of its directory.
The harness uses `umask 077` only for its own files and for files it
writes as the runtime account.

*Stated.* Hardened servers (for example with a CIS or STIG profile) often
set `077` or `027` for every account. Customer servers are expected to be
hardened.

### Goal

The production manual works unchanged on a server where the
administrator and the runtime account have a strict umask (`077` or
`027`), and this is proven by tests and by a lab run.

### Decisions (product owner, 2026-12-21)

1. **Handle it in the product.** A strict umask of the administrator or the
   runtime account is a supported server configuration. The operator is
   not asked to change it, and the manual gains no umask step.
2. **Test it.** The fix needs regression tests at the product level and a
   real lab run with a strict umask; documentation alone is not enough.
3. **Repair on rerun.** A server installed with the defect is repaired by
   the next `sudo <product>-admin <directory>` with the fixed tools, without
   manual commands.

### What exists (`d81f92b`)

Objects that another account, systemd or a container must read, and how
their mode is set today:

| Created by | Object | Mode today | Strict umask |
| --- | --- | --- | --- |
| `tools/admin.py` `prepare_host` | `/etc/<product>/` | `mkdir(0o755)`, no chmod, existing kept | **defect**: `0700`, the runtime account cannot read `host.conf` |
| `tools/admin.py` `prepare_host` | `/etc/<product>/host.conf` | explicit `chmod(0o644)` | correct |
| `tools/admin.py` `prepare_host` | `/var/log/journal` | `mkdir(0o755)`, then `systemd-tmpfiles --create --prefix /var/log/journal` | expected correct (systemd's tmpfiles rule sets the mode); not verified under `077` |
| `scripts/prepare-host.sh` | `/var/lib/<product>`, the account's directories, the systemd drop-in | `umask 077` at the top and explicit `mkdir -m`, `install -d -m`, `chmod` | correct by reading |
| tools and release RPMs | installed files | modes from the package | not affected by umask |
| `--credentials` (`setpriv` child as the account) | `incoming/` files and directories | explicit `0600`/`0700` | correct (private on purpose) |
| `deployment/` as the runtime account | records, rendered files, quadlets, volume archives | explicit `0600`/`0700` for private files; quadlets `chmod(0o644)`; volume archive members `0644`/`0755` (`render.py`) | correct by reading; staged registration directories (`registrations.py`, `mkdir(0o777)`) and other default-mode writes reach containers only through those archives or Secrets; not verified under `077` |

Only the first row is a confirmed defect. The runtime rows are reviewed by
reading only. Podman, systemd user units and the containers themselves have
never run under a strict runtime umask.

### Proposed implementation

- In `prepare_host`, give `/etc/<product>` mode `0755` explicitly after
  creating it, also when it already exists (decision 3). Refuse a link or a
  non-directory there and an owner other than root, consistent with the
  host checks in `prepare-host.sh`, before changing the mode.
- Keep `host.conf`'s explicit `0644`.
- Do not set a process-wide umask in the tools or in `deploy.sh`. An
  explicit mode where another account must read is the existing pattern,
  and a global umask would also change what private files get by default.
  Reassess only if the lab run finds several runtime objects that need it.
- Fix any further object the lab run finds in the same way, with a test
  for each.
- `tools/admin.py` changes, so raise `tools/VERSION` (`0.3.12` unless a
  later version is already used).
- Update the "Host preparation" contract in `docs/REVIEW_GUIDE.md` with
  the umask rule (objects another account reads get their mode explicitly;
  a strict umask is supported) and the lab evidence.
- No manual change is expected. Add a troubleshooting row only if a
  situation remains that the operator must fix.

### Acceptance criteria

| # | Case | Expected | Level |
| --- | --- | --- | --- |
| 1 | Host preparation with umask `077` and with `027`, no `/etc/<product>` | Directory `0755` root-owned, `host.conf` `0644` | Product test |
| 2 | Existing `/etc/<product>` with mode `0700` | Mode `0755` after the next run; `host.conf` rewritten as before | Product test |
| 3 | `/etc/<product>` is a link, a file or owned by another account | Refused with a message naming the path; nothing changed there | Product test |
| 4 | Runtime command reads the port as a non-root account after case 1 | Port read; no permission error | Product test (as far as the test environment allows) or lab |
| 5 | The whole `--rpm-manual` flow with umask `077` for the administrator and the runtime account | Clean pass, including upgrade, interruption, credentials and the tools repair | Real lab |
| 6 | Existing scenarios with umask `0022` | Unchanged results | Real lab (fixed matrix) |
| 7 | A server installed with tools `0.3.11` under umask `077` | Delivery with the fixed tools repairs `/etc/<product>`; `<product>` then runs | Real lab or documented manual check |
| 8 | Scope | No global umask, no new setting, no manual step for the operator | Review |

### Test and lab plan

Product tests in `tests/platform_tests/test_admin.py`: run `prepare_host`
under `os.umask(0o077)` and `0o027` (restore the previous umask in
`addCleanup`), check the directory and file modes, the repair of an
existing `0700` directory and the refusals. Keep the existing assertion on
`host.conf`.

Lab: run the `--rpm-manual` scenario with umask `077` for the
administrator and the runtime account. Proposed: make the strict umask
part of that scenario's server setup (for example a profile file that sets
`umask 077` for interactive and SSH logins) instead of adding a new flag;
the fixed matrix keeps covering `0022`. The setup must reach the real SSH
login of the runtime account and the administrator's `sudo` commands, and
the report must show the umask each account had. Also run the fixed
matrix to show case 6.

The scenario checks the mask in the SSH session before each manual
command, including under sudo for administrator steps, and checks the
running user manager and service units after installation. It must also
read a service journal record as the runtime account, without logging its
content. Changing the existing directory to `0700` tests the same
directory repair as an older installation. A real tools upgrade from
0.3.11 is still a separate lab or documented manual check for criterion 7.

If the lab finds a runtime object with a wrong mode, fix it in the product
as above and repeat the run; a harness-side workaround is not acceptable.

### Estimate and risk

The confirmed defect is a few product lines and 40–80 test lines. The lab
setup is the larger part. The risk is unknown runtime objects: Podman,
systemd user units and container volumes have never run under a strict
umask, so the lab run may find more.

### Out of scope

Other hardening settings (for example `noexec` mounts, stricter SELinux
booleans or a full CIS profile), changes to the private modes of
credentials and records, and a general mode audit beyond what this item
and its lab run find. A full hardened-profile lab scenario can be a
separate item.

## 103. Make the build number optional for component builds

Status: **implemented and reviewed**. Requested by the product
owner on 2026-12-21. No lab run planned (decision 7): the product tests
establish that an omitted number gives the same release and content record
as explicit build 1. The code map uses `main` at `1bfb02d`. The item 102
branch at `ca7b48e` has the same `bundle.py` and `rpms.py`. Related items include
[88](#88-several-builds-of-the-same-component-version),
[95](#95-simplify-version-reporting-independent-component-builds-and-rpm-only-delivery),
[99](#99-component-version-and-image-declarations-in-one-componentyaml) and
[102](#102-separate-external-component-version-discovery-from-environment-specific-version-calculation).

The labels *exists* and *stated* distinguish repository behaviour from
the product owner's account of the offline copy. *Decided* identifies the
requirements and *proposed* describes how to meet them.

### Background

*Exists.* Item 88 introduced build numbers so that one component version
can be delivered several times with different content. The component
build command currently requires `--build`.

*Stated.* The offline wrapper takes its number from `BUILD_NUMBER`.

```bash
BUILD_NUMBER=1 ./bundle-component.sh platform
```

The offline copy uses MinVer for component versions. Its scripts are
outside this repository. Builds may run on different servers from different
checkouts without shared build records. Selecting the next number from the local
`dist/rpm/` would miss builds made elsewhere.

### Goal

Build a component without supplying a separate build number.

```bash
./build-bundle.sh platform
```

An explicit build number stays available for several deliveries of one
version.

### Decisions (product owner, 2026-12-21)

1. **Default build number 1.** Without `--build`, every built component
   gets build number `1`. Given the same inputs, `./build-bundle.sh platform`
   and `./build-bundle.sh --build 1 platform` give the same release identity
   and content record (`<rpm>.bundle.sha256`). The build time is excluded
   on the build side only (item 95 decision 2).
2. **Revision of item 88 decision 2.** Only the requirement to supply the
   number changes. Every release still has a build number. Identity
   (component, version, build), ordering (version, then build), RPM
   `Release`, installed and pending records and the one-content rule stay
   in force, including the refinements in item 95 decisions 2 and 7.
3. **Explicit numbers unchanged.** For component builds, `--build <n>`
   still requires a positive decimal integer without leading zeros. An
   invalid value, including an empty string, never selects the default.
4. **One place for the default.** The product build command owns it. The
   offline wrapper omits the option when `BUILD_NUMBER` is unset and
   passes `--build "$BUILD_NUMBER"` when set, even if empty.
5. **No numbering state.** Choosing the default requires no counter file,
   shared storage, service, network access, Git history, timestamp or
   inspection of installed releases. Publication records still apply.
6. **Documented limitation, no extra check.** Conflict detection depends
   on the records available to the build job and the packages available
   to the target (item 88 decision 5). The supplier coordinates identities
   across jobs. Document the limits and the mixed-number rule below.
7. **Lab.** No new lab run for argument handling, the default and
   documentation alone, provided local tests establish equivalence to
   explicit build 1. Installation, upgrade, retry and recovery stay unchanged.

### What exists (`1bfb02d`)

| Concern | Where | Behaviour |
| --- | --- | --- |
| Requirement | `bundle.main` lines 475–476 | Without `--tools`, `args.build is None` is a usage error: "the following arguments are required: --build" (exit 2, `dist/delivery/` removed) |
| Validation | `bundle.build` lines 331, 345–353 → `deployment/catalog.py` lines 97, 118–127 | After clearing the delivery and checking for `bundles.yaml`, `catalog.build_number` accepts text matching `catalog.BUILD` `[1-9][0-9]*` or a positive integer excluding booleans. It rejects `None` and `''` before the `rpmbuild` check |
| Tools | `bundle.main` lines 471–474, 488–491 | `--tools` selects `build_tools`. Components, versions and nonempty build or Git hash arguments conflict with it. The truth test lets `--tools --build ''` through today |
| Repeats | `bundle.py` lines 463–467, `deployment/arguments.py` lines 62–65 | Both `--build n` and `--build=n` count towards the single occurrence allowed |
| Text | `bundle.py` lines 7, 334, 401, 419–424 | Usage shows a mandatory option in help and usage errors. Help suggests CI or the next unused number. The Python docstring calls the number required |
| Identity | `bundle.py` lines 246–247, 364, `catalog.release_name`, `rpms.release_rpm` | The descriptor, release name and RPM carry the build. The version file contains only `<version>.<git hash>` and the local build time |
| Publication | `rpms.bundle_content`, `built_or_reused`, `same_content` | The record covers the first line of the version file, shipped files, descriptor including dependency ranges and image identity. A matching published RPM is reused. A matching claim can be completed after interruption. Different content is refused |
| Tests requiring the option | `tests/platform_tests/test_bundle.py` line 475 and `test_cli_output.py` lines 136, 148–150 | The first rejects `[]`. The second expects mandatory usage and rejects `["app1"]`. Keep its separate mixed-spelling repeat case |
| Current instructions | `README.md` lines 476–530, 575–579 and 1234, `docs/COMPONENTS.md` line 147 and “Deliveries”, `ARCHITECTURE.md` line 301, `docs/REVIEW_GUIDE.md` line 16 (“Component versions”) | Distinguish the optional CLI argument from the mandatory release field. Existing examples with explicit numbers remain valid |

### Consequences to document

- **MinVer between tags.** Item 95 records a component tag prefix and
  `-i` (`--ignore-height`). With [MinVer's documented defaults](https://github.com/adamralph/minver#can-i-ignore-the-height-of-the-latest-tag-or-root-commit),
  two untagged commits that resolve to the same latest stable component tag
  `1.2.0` can both yield `1.2.1-alpha.0`. Confirm this with the actual
  offline script, version, options and tags before relying on it. The
  default would assign both builds number 1. A different recorded Git hash
  alone changes the content record, even with identical images. Changes to
  shipped files (including `README.md`), image IDs or dependency ranges can
  also change it.
- **Independent jobs.** A retained or restored `dist/rpm/` detects a
  conflict even on another host. Without the record, even the same host
  can build a different RPM under the same name. A fresh target receiving
  only one copy cannot detect a publication elsewhere. The administrator
  command compares duplicate deliveries and installed packages using file
  digests and metadata (`admin.content`, `admin.select`).
  The target can reject an independently rebuilt RPM even with an equal
  build record because the version file's timestamp changes its digest.
  For redelivery, distribute the original RPM. Keep or restore
  `dist/rpm/` for build-side protection (item 88 decisions 4 and 5).
- **Mixing numbers.** Omission always means 1, including after build 42.
  The builder checks any existing claim for 1, without looking for the
  highest number. If 42 is installed and 1 is offered alone, the target
  refuses 1 as older unless 1 is itself still installed with matching
  content. In that case it is already installed and never activated as an
  upgrade (item 88 decision 6). For changed content use a newer component
  version or an unused higher build number for the same version. Once
  numbering explicitly, keep doing so for that version. Retry the same
  build with its original number. Explicit `--build 1` and omission are
  interchangeable.

### Proposed implementation

- In `bundle.build`, use
  `catalog.build_number(1 if build is None else build, "--build")` at the
  existing validation point. This covers both Python callers and the CLI.
  An argparse default of 1 would also reach the `--tools` conflict check.
  `build or 1` would hide an empty argument or an invalid Python value
  such as 0 or `False`. Keep `catalog.build_number(None, ...)` invalid.
- In `bundle.main`, remove only the missing-option error. Preserve the
  repeat check, tools dispatch, delivery cleanup and error handling.
- Show `[--build <number>]` in `USAGE`. Explain the default and when to
  supply a number in help. Align the module and function docstrings.
- At implementation, update the current instructions listed above, put
  the consequences and the offline wrapper example in the README and
  cross-reference this revision from item 88 decision 2. Preserve the
  historical code maps. The offline wrapper itself is outside this repo.
- Keep `rpms.py`, `catalog.py`, descriptor formats, RPM naming and layout,
  installed and pending formats, administrator and runtime code unchanged.

### Acceptance criteria

| # | Case | Expected | Level |
| --- | --- | --- | --- |
| 1 | One component without `--build`, via CLI and Python | Build 1 in the descriptor, release name and RPM `Release`. Version file still has `<version>.<git hash>` and time only | Product test |
| 2 | Omitted, `--build 1` and `--build=1` with otherwise identical inputs | Same RPM name and content record. Subsequent runs reuse the original RPM even at a later time | Product test |
| 3 | Several selected components and a full build (no arguments) | Every selected release gets build 1. Selection and dependency ranges are unchanged | Product test |
| 4 | Explicit higher number, e.g. `--build 42` | Descriptor, release name and RPM use 42. A later omission still selects 1 | Product test |
| 5 | Component build with `0`, `-1`, `''`, `01`, `1.0`, `abc` or `--build=` | Exit 1 with “invalid build number”. Earlier delivery removed, no pull, new claim or RPM | Product test |
| 6 | Bare `--build` at end or repeated option including mixed spellings | Exit 2 with usage, earlier delivery removed, no build. `--help` exits 0 and preserves delivery | Product test |
| 7 | `--version worker=1.2.3` overriding a different version without `--build` | Override takes effect with build 1. Naming the same component twice with `--version` still fails with exit 2 | Product test |
| 8 | Change only the recorded Git hash and rebuild with the default in the same `dist/rpm/` | Exit 1, original RPM and claim intact, no `dist/delivery/` | Product test |
| 9 | Two clean build directories with identical inputs and no `--build` | Each builds independently with the same RPM name and content record. No byte equality required across jobs | Product test |
| 10 | Target receives different content under an installed identity | Administrator rejects the conflict before installation | Existing admin tests |
| 11 | Upgrade, older build, interruption and retry | Version then build ordering, the still-installed exception and recovery remain as in items 88 and 95 | Existing tests |
| 12 | `--tools` alone or combined with a component, `--build 1`, `--version worker=1.2.3` or `--git-hash abc1234` | Alone builds only tools. Each combination exits 2 and clears delivery | Existing tests |
| 13 | Scope | One default in `bundle.build`. No new state, dependency or configuration | Review |
| 14 | Help, usage and current documentation | Option shown as optional. Help states default 1. Build instructions cover explicit numbers, MinVer, independent jobs and mixing numbers | Test and review |

### Test and lab plan

Move the empty command line out of `test_bundle.py`'s usage errors and
test it as a full build. In `test_cli_output.py`, update usage, remove
the obsolete comment and move the component-only case out of the refused
list. A mocked `build` should receive `None` for omission. Verify the
effective number through the real `bundle.build` as well.

Use existing fixtures and non-demo names. Fix the Git hash in comparisons,
vary the time and check reuse by observing that no new RPM is built.
Seed a previous delivery for refusal cases. Keep default coverage runnable
without `rpmbuild`. Where available, query the real RPM header in
`test_rpms.py` (its helper supplies 1 by default, so pass `None` explicitly
or call `bundle.build` directly). Reuse existing admin and retry coverage.
Run `python3 -B tests/run.py all`, `python3 -B tests/run.py platform --isolate`,
the harness tests and lint per `tests/README.md`. Include `bundle.py` in
the lint checks and compare findings with the implementation base.

The RPM manual (`docs/PRODUCTION-INSTALL.md`) covers installation only.
Its lab setup builds with `--build 1` (`acceptance/remote.sh`, line 3804).
Other lab builders supply numbers on the CLI or via `bundle.build`
(`remote.sh` line 2375 and `seed_upgrade.py` line 66). Those paths do
not exercise omission.
Decision 7 applies only while local tests prove the same release contract.
If that evidence is missing or packaging, publication, install or recovery
changes, reassess scope and run the affected lab flow with an omitted
number before claiming verification. Repeating an explicit-only run
cannot establish the default.

### Estimate and risk

Roughly 5–10 product lines in `bundle.py`, 60–120 test lines with fixture
reuse and 20–40 documentation lines. The main risk is reusing an identity
across jobs. The README ships in each release, so even the documentation
update can require a higher build for an already published version.

### Out of scope

Automatic numbering, MinVer changes, allowing different content under
one identity and general refactoring are outside this item. Leave the
existing `--tools --build ''` behaviour alone. It bypasses the component
build path and changing it would alter the tools interface.

## 102. Separate external component version discovery from environment-specific version calculation

Status: **102.1 and 102.2 implemented and reviewed. Lab verification pending.**
(requested by the product owner, 2026-12-21; code map against `main` at
`1bfb02d`; open questions decided the same day, decisions 11–14). Labels:
*exists* (code on `1bfb02d`), *stated* (the product owner's description of
the offline copy; its scripts are not in this repository and were not read),
*decided* (the product owner's decisions below) and *proposed* (the
original design before implementation).

### Implementation (2026-12-21)

- **102.1** (`a19d5fc`): `render.version_variable` (the reference shape,
  used by `component_version`), `catalog.build_components` (the selection,
  used by `source_descriptors`) and `catalog.build_version_variables`.
- **102.2** (`36aaee0`): `render.image_containers` (the Pod walk,
  used by `resolve_images`), `render.image_source` (the source of one image
  placeholder: environment, version, override, declaration or variable;
  `resolve_images` dispatches on it inside its callback, so the version is
  still looked up only when its placeholder is reached), and
  `render.image_uses_version` and `catalog.dev_version_variables` on top.
  `render.checked_yaml` is `config_layer`'s value-free YAML failure
  handling, extracted so the dev query reads manifests the same way.
  The proposed `version_use` became `image_source`: one classifier serves
  the resolver and the query, so neither repeats the other's rule.
- Review fixes: consume the selected IDs once so iterators work. Check
  every manifest for read errors even after the first use of a version.
- Size after review: 189 lines added and 40 removed in `deployment/`
  against `526221d` (including docstrings, ignoring whitespace with
  `git diff -w --numstat`). `docs/COMPONENTS.md` documents the two
  supported interfaces. The review guide records the contract.
- Tests: `tests/platform_tests/test_version_discovery.py` (26 tests),
  including agreement with `source_descriptors` and with the resolver
  (`bundle.manifest_images`), a trapped environment that fails on any
  value read, a value-free manifest error, the registry-first error order
  and no `bundle`/`rpms` import. Mutations of the override rule, the use
  check, the declaration rule and key-only access each fail them.

### Background (stated)

The offline copy of this product has its own scripts that connect the
product to the organisation's build system: `dev.sh`,
`bundle-component.sh`, `load-environment.sh`, `minver_version.sh` and
`git_describe.sh`. They stay in the offline copy. It uses
`components/<id>/component.yaml` as this repository does
([item 99](#99-component-version-and-image-declarations-in-one-componentyaml)):
a fixed `version: '1.2.3'`, or an external `version: '@@$APP1_VERSION@@'`.
When an external version is needed and its variable is not already set,
the offline copy computes it with MinVer and exports it before dev or a
build starts.

`load-environment.sh` embeds a sizeable Python block in Bash. It imports
product modules and reads the catalog and each `component.yaml`, finds the
external version variables, works out which components need a version in
dev (including image overrides), selects the built components and their
direct dependencies for a partial build, and leaves out components given
with `--version`. These are examples of repeated rules:

- `re.fullmatch(r"@@\$([A-Za-z_][A-Za-z0-9_]*)@@", version)` repeats the
  shape and the name rule that `render.component_version` and
  `templates.environment_name` own.
- A local `dev_uses_version()` repeats part of `render.resolve_images`'
  image and version resolution.
- Selecting direct dependencies and skipping explicit versions repeat part
  of `catalog.source_descriptors`. The wrapper's actual arguments still
  need confirmation in the offline copy (decision 14).

A change of those rules here would then silently disagree with the offline
copy, which no test in this repository covers.

### Goal

An external integration can ask, for one operation (dev, or a build of
given components with given `--version` values), which components need an
external version and the name of each one's variable, for example:

```python
{"app1": "APP1_VERSION", "identity": "IDENTITY_VERSION"}
```

It does so without its own rules for the `component.yaml` format, version
references, image placeholders, overrides or component dependencies.
Discovery returns names only. It never reads process variable values.
The subsequent product command still consumes the exported values.

### Decisions (product owner, 2026-12-21)

1. All substantial Python code lives in `.py` files: the Python of the
   offline `load-environment.sh` leaves Bash.
2. This repository owns the general rules for components, versions,
   variable references, images and dependencies.
3. MinVer, internal build scripts, Artifactory integration and
   organisation-specific script paths stay the offline copy's
   responsibility.
4. This repository works on its own, without the offline scripts.
5. The offline copy takes new product code from here without local changes
   to the shared product files.
6. The functionality and contracts of items 86, 87, 89, 95, 97 and 99 hold.
7. Existing Python functions and validation rules are reused where
   reasonable.
8. No new configuration file, persistent state file or configuration layer.
9. No new command-line command where existing Python modules and ordinary
   functions cover the need simply.
10. No naming convention that derives a variable such as `APP1_VERSION` from
    the component ID `app1` (as item 97 D1 and item 99 decision 3).
11. **Dev precision (102.2 kept).** MinVer runs only for component versions
    the operation actually needs, also when an image override replaces a
    use.
12. **Shared variable names.** The offline copy refuses automatic
    calculation when several needed components name the same unset
    version variable; an already set variable is kept. No new restriction
    here.
13. **Supported interface.** `dev_version_variables(root)` and
    `build_version_variables(root, selected, versions)` are documented in
    `docs/COMPONENTS.md` as supported interfaces; helper functions stay
    internal.
14. **Offline details.** MinVer behaviour, argument handling and the
    existing offline scripts are settled when the offline integration is
    implemented; they are no precondition for the work here. This
    repository stays independent of MinVer, Artifactory and
    organisation-specific build scripts.

Implement 102.1, then 102.2, in separate commits, each reviewed
independently; the internal helpers below are proposals, and the simplest
implementation that keeps the contracts and avoids duplicated product
logic is chosen. No pull request or merge before review and the agreed
verification.

### What exists (`1bfb02d`)

Function names were checked against the code.

| Concern | Where | Behaviour |
| --- | --- | --- |
| Reading `component.yaml` | `render.component_declarations(component)` | The product reader returns `{}` for an absent file. It rejects links, non-regular files, invalid YAML, duplicate keys, invalid mappings and invalid image declarations. Only `version` and `images` are allowed. It leaves `version` uninterpreted. Called for the whole catalog and again by `resolve_images` per manifest |
| Interpreting `version` | `render.component_version(component, declarations=None)` | Only where used. Missing key, non-text, invalid grammar refused; a whole value that is one `@@$NAME@@` (`templates.PART.fullmatch`, not an escape, starting with `$`) gives the name through `templates.environment_name` and the value through `templates.environment_value`, checked with `common.VERSION`. Shape detection, name check and the value lookup are one block (render.py lines 384–396); there is no function that gives the name without reading the variable |
| Variable names | `templates.ENVIRONMENT_NAME`, `templates.environment_name(inner, where)` | `[A-Za-z_][A-Za-z0-9_]*`; an invalid name refused with a message that shows no value |
| Variable values | `templates.environment_value(name, where)` | Reads only the named variable from `common.ENVIRON` (= `os.environ`); unset or containing `@@` refused, never shown |
| Placeholders | `templates.placeholders(text)`, `templates.malformed`, `templates.PART` | One left-to-right pattern; `@@@@` is an escape, not a placeholder (item 87) |
| When dev needs a version | `render.resolve_images`, closures `effective_version`, `declaration`, `value` (render.py:223–300) | Substitution requests the version at a direct `@@COMPONENT_VERSION@@` or inside a used declaration containing that token if its override is absent. A present override wins even if its value will be refused. No standalone query exists |
| Image fields | The pod and container walk inside `resolve_images` (lines 254–272) | Tolerant of malformed documents; not available on its own |
| Source dev | `deploy.dev_settings` → `catalog.load_catalog(root, env_overrides)`, `render.validate_component_config` and `effective_documents` → `load_manifest` (render.py:694,1660), dev image helpers → `bundle.manifest_images()` | Source validate, prepare and the image helpers cover the catalog without an explicit version. Settings checks can load the same manifest before rendering. The helpers do not apply dev settings |
| Build versions | `catalog.source_descriptors(root, versions=None, selected=())` (catalog.py:705–739) | Checks selection and all explicit versions, then reads declarations for built components and direct dependencies without explicit versions. Only built components get descriptors. `bundle.manifest_images` and `build_release` supply the effective version when resolving their images |
| Catalog and dependencies | `catalog.load_catalog(root, env_overrides=None)` | Whole catalog's structure, directories, `component.yaml` files, image-name owners, derived `requires`, cycles |
| Build arguments | `bundle.parser()`, `version_option`, `bundle.main` (bundle.py:390–397,461–486) | Parsing splits `c=v`. `arguments.parse` and `main` enforce further rules including repeated flags, duplicate component versions, `--tools` combinations and required `--build`. The parser alone is not the command |
| Image list | `bundle.manifest_images(manifests=None, versions=None)` | Resolves and lists images; used by the dev image helpers and the build pre-check. Not a version source |

Other paths and limits:

- `deploy.check_environment` (deploy.py:1428) reads installed release
  manifests. Their images are already literal. Neither this nor validation
  of release settings adds a source version request.
- `render.image_value` uses `templates.setting_text`. A shared
  `config/images.yaml` value may read an export, never a component version
  token. A direct image export, setting or secret is not a version request,
  even if the same variable name also occurs in `version`.
- The three decisions already exist. What is new is the ability to report
  requirements before resolving any values. This is a structural query on
  source inputs, not a prediction of how far a failing command will get.
  An earlier missing registry value can stop a command before it reads
  an otherwise required version. A query describes the current inputs.
  Changing the selection, declarations or override names requires a fresh
  query. A version export that doubles as an image override can itself
  change the result. Check such name collisions in the offline integration.

**Dev → `bundle.py` → `rpms.py`.** Only the dev image helpers
(`dev/pull-images.sh`, `dev/build-images.sh`) import `bundle`, for
`manifest_images` and `pull_images`; `bundle` imports `rpms` at module
level. Importing them requires both files but does not run `rpmbuild`.
`dev/dev.sh up` and `./deploy.sh` do not import either. Moving image
helpers is outside this item. Discovery in `deployment/` needs neither
module. An offline adapter can import `bundle` only in its build path.

### Responsibility

| This repository (decided: 2, 4, 6, 7) | Offline copy (decided: 1, 3, 5) |
| --- | --- |
| What an external version reference is (`version: '@@$NAME@@'`) and its name rule | `required-versions.py` (name stated as an example): parses its arguments, calls the product functions, prints `component NAME` lines |
| Which components an operation needs a version for: dev's use (direct `@@COMPONENT_VERSION@@`, declarations, `<NAME>_OVERRIDE`), a build's built components and direct dependencies, `--version` | `load-environment.sh`: reads those lines, keeps a variable that is already set, computes a missing one and exports it in the calling shell |
| Final validation and resolution of every value, with the existing messages, when the real command runs | Calls of `minver_version.sh` and `git_describe.sh`, internal script paths and build system, and which versions to compute with MinVer |

The proposed offline adapter prints one `component NAME` line per entry. The validated
identifiers contain no spaces. No version or other environment value is
printed. Explicit CLI versions are caller inputs to the build, separate
from this stream. The offline shell exports the computed values to the
subsequent product command.

### Alternatives

| | A: offline only | B: offline only, no dev precision | **C: small shared functions (recommended)** | D: new CLI command here |
| --- | --- | --- | --- | --- |
| Summary | Move the Python block to `required-versions.py`, call existing functions directly; no change here | As A, but dev computes every external version whose variable is unset, used or not | Make the three existing rules callable; two discovery functions here; offline file calls them | `./deploy.sh versions ...` or similar prints the lines |
| Product code | None | None | Roughly 60–100 added lines and 35–60 moved, subject to review | C plus a subcommand, its help and output contract |
| Offline Python | About 60–90 lines: catalog walk, the reference shape (could use `templates.PART` and `environment_name`), the needed set (one line), and a copy of the dev rule with the override check and the image walk | About 30–40 lines: no dev rule | About 25–35 lines: arguments, one call, printing | None; Bash calls the command |
| Duplicated rules | Reference shape, selection and explicit-version filtering, dev image use | Same build and shape decisions as A | Share all three decisions with the product | Same as C |
| Contract cases | All, if the copy stays right | Fails "unused version in dev" and "override replaces the only use": MinVer runs needlessly (and a failing MinVer stops dev) | All | All |
| Decision conflicts | 2 for repeated product rules | 2 and the requested dev cases | None if checks below hold | 9 |

A can move the Python out of Bash immediately. It can use the existing
template parser and name validator, but it still decides which text is an
external reference and which versions a build needs. A small duplication
for builds is feasible, but conflicts with decision 2. Dev additionally
needs the image walk and override rule. Running the real resolver against
invented values to observe its lookups would couple discovery to unrelated
registry inputs and the first error.

B runs MinVer for versions dev does not use. That costs time, and a
calculation that fails stops a dev startup that needs no version. Whether
the offline `minver_version.sh` fails without a matching tag is not known
here: item 95 records that MinVer with `-m 0.3` documents `0.3.0-alpha.0`
when no tag exists, to be confirmed against the version in use (decision
14). Dropping 102.2 while keeping 102.1 is a variant of B for dev only;
decision 11 keeps 102.2.

### Recommended solution (proposed, alternative C)

Expose the three rules that already exist, use them in the product's own
code paths so there is one copy, and add two small functions that combine
them. No new module, CLI command, setting, file or state.

1. **The external version's name, without its value** (`render.py`). Split
   the shape check out of `component_version` into one function, for
   example `version_variable(declarations, component)`: the `NAME` of a
   `version` that is exactly one `@@$NAME@@`, checked with
   `templates.environment_name`; `None` for no file, no `version` key, a
   non-text value or any other text. Keep the exact `templates.PART.fullmatch`
   check, including the escape exclusion. Reject an invalid name
   (`@@$1X@@`) with the existing file and key error. `component_version`
   retains the missing-key, type, value and grammar errors and the real
   lookup. Keep caller context on both the dev and build error paths.
2. **Build selection** (`catalog.py`). Share `build_components(catalog,
   selected)` between discovery and `source_descriptors`. Return both the
   built list in catalog order (empty selection means all) and the set of
   needed names including direct dependencies. Keep unknown selection
   errors. Skip explicit names before interpreting any version declaration.
   Preserve the builder's checks on every explicit version, even for an
   unrelated component, and dependency order for the finished descriptors.
3. **Dev image use** (`render.py`). Share the tolerant `container_images`
   walk over Pod containers and init containers (yield the container for
   its name and in-place update). Share the choice of source for **one
   placeholder** at a time, for example `version_use`: distinguish a direct
   version, a declared image supplied by an override, a declaration using
   the version, and other fields. Only a declared name can select an
   override. For a declaration use its checked source tokens. Ignore
   escaped markers, never scan substituted text.

   Keep resolution lazy. `resolve_images` still checks placement before
   `templates.substitute`, then acts on the selected source in the current
   callback. Resolve a declaration's version inside its own substitution,
   retaining the container, declaration name and path in the error. Keep
   override validation and reporting. Never fetch a version in advance for
   an entire image. For `@@$REG@@/@@APP_IMAGE@@` with both inputs missing,
   the registry error comes first. Discovery can still identify the
   declaration's version requirement without reading `REG`.
4. **Two queries** (`catalog.py`), returning `{component: NAME}` in catalog
   order. Both load the complete catalog and use `component_declarations`.
   They do not resolve images, run host commands, mutate the environment
   or write files.
   - `dev_version_variables(root)` walks sorted `manifests/*.yaml` with
     `render.load_yaml_all`, `container_images` and `templates.placeholders`.
     Check actual use before calling `version_variable`. A component needs
     at most one entry across all files. Use only environment **keys** for
     override presence. On Python's `os.environ` even `name in environ` can
     call `__getitem__`. A local set from iterating the keys once avoids
     value access. Never copy the mapping or log the keys. The real
     resolver still reads the selected override value.
   - `build_version_variables(root, selected=(), versions=None)` uses
     `build_components` and only the keys of the explicit version mapping.
     Skip unrelated and explicit components before calling
     `version_variable`. No manifest scan is needed. The real build
     validates explicit inputs and never falls back to a declaration.

**Errors.** The new raw manifest reader must report the file safely.
`load_yaml_all` can raise exceptions whose text includes source values
(for example `ValueError` for an invalid `!!int`). Contain parser and
constructor errors at the read boundary, using the existing safe diagnostic
convention. Keep the existing command diagnostics unchanged. No general
YAML cleanup here. A malformed external name in a needed key can be
reported by discovery with the file and key. The real command adds its
own context. Discovery need not reproduce unrelated validation failures.

**Offline adapter** (proposed for the offline copy, which owns it by
decision 3). This repository only states what the interface needs:

- Move the Python to `required-versions.py`. It calls one of the two
  queries for an explicit operation (dev, or a build) and prints one
  `component NAME` line per entry.
- For a build, pass the selection and the `--version` values from the
  same arguments the builder gets, parsed with `bundle.parser` and
  `arguments.parse`. The builder stays authoritative for argument
  validation. An invocation that the builder would refuse, `--help` and
  `--tools` must not lead to discovery for every component.
- Finish discovery before printing anything. Report an expected error on
  stderr with a nonzero exit status and without a traceback; the calling
  shell checks the status before using the list.
- Keep a variable that is already set, also an empty one (the product then
  refuses it). Compute only missing names, and refuse a shared unset name
  before any calculation (decision 12).

Exit status, delivery cleanup, logging and the calls of `minver_version.sh`
and `git_describe.sh` (the Git hash, never a component version) remain the
offline copy's own design.

**Shared names.** Two needed components can both declare
`version: '@@$SUITE_VERSION@@'`. The current resolver uses the same export
for both. Return both pairs even when set. Choosing a MinVer tag prefix is
not needed: the offline copy refuses a shared unset name (decision 12). Avoid order-dependent results where the
first export silently decides the second component's version. A version
name that is also some image's `<NAME>_OVERRIDE` would change that image
when exported; the offline copy checks this before exporting automatically.

**Understandability.** An operator with an explicit version for a partial
build supplies it once. Only missing inputs for the remaining required
components need calculation. After correcting a failed calculation, retry
the same command. No saved discovery state or additional operator step.
A developer changing override precedence updates one source choice
and checks both resolution and discovery. The two queries and four private
helpers are a proposal. Combine helpers if that keeps one implementation
of each decision, the lazy callbacks and readable control flow. The two
queries are a supported interface (decision 13).

### Cases

| Case | Expected | Covered by |
| --- | --- | --- |
| Fixed version in `component.yaml` | No entry | `version_variable` returns `None` |
| External reference, needed | `component NAME` with the declared name | Both functions |
| Variable already set, including empty | Still listed. The shell preserves and exports it. The product rejects empty or invalid values when used | Both queries and offline adapter |
| Version unused in dev (only literal tags or `config/images.yaml` images) | No entry; neither the text nor the variable is interpreted | `dev_version_variables` |
| Direct or declared version in a regular or init container | One entry for a needed external version even across multiple images or manifests | `image_uses_version` |
| `<NAME>_OVERRIDE` set for the only declaration that uses the version | No entry in dev (presence only, as the resolver); a build still lists it, because its descriptor needs the version | Both functions |
| Empty or invalid override | Presence suppresses that declaration's default. Resolution rejects the override without fallback. Any independent direct version use still counts | Dev and resolver |
| Full or partial build | All when unselected, otherwise selected components and their direct dependencies only. A dependency's images are resolved only if it too is built | `build_components` |
| Explicit `--version` | No entry for that component; its declared version is not read | `build_version_variables` |
| No `component.yaml`, or no `version` key | No entry; the product command later refuses where the version is needed, with today's message | Unchanged product paths |
| Invalid reference (`@@$1X@@`) | Discovery refuses with the file and key where needed. Product calls retain the full error context. Ignored where unused | `version_variable`, called only after the use is decided |
| Partial reference (`1.2.@@$PATCH@@`), non-text, invalid grammar | No entry; the product command refuses where used, as today | Unchanged product paths |
| `@@$NAME@@` in a manifest image, `config/images.yaml`, settings, `ENVIRONMENT` or `MOUNTS` | No entry from those fields, even if the same name is used elsewhere | Both queries |
| `@@$NAME@@` in a component image declaration | Refused structurally even if unused. Only `@@COMPONENT_VERSION@@` is permitted there | `component_declarations` |
| Escaped `@@@@COMPONENT_VERSION@@@@` in a manifest image | No version request. The resolver rejects the resulting literal marker as an image. Escapes in declarations are structurally invalid | Dev and resolver |
| Shared variable name | One pair per needed component without an explicit version | Both queries. Offline calculation follows decision 12 |
| Catalog or `component.yaml` structure error | Refused by `load_catalog` with today's message | `load_catalog` |
| Renamed product, hyphenated IDs (`login-service`) | Same results; the name is the declared one, never derived | Both functions |

### Relation to other items

- [86](#86-process-environment-variables-in-placeholders-name): rule 1
  (only referenced variables are read) and rule 8 (no value in messages)
  hold. Discovery reads source files and no environment values.
- [87](#87-a-literal--in-templates-): `@@@@` stays an escape; the shape rule
  uses `templates.PART` and `placeholders`, which already apply it.
- [89](#89-remove-the-mandatory-component-version-file-requirement-for-development):
  a version nothing uses is never interpreted, also by discovery.
- [95](#95-simplify-version-reporting-independent-component-builds-and-rpm-only-delivery):
  95.2's selection (built components and direct dependencies) becomes a
  named function that the build and discovery share.
- [97](#97-declarative-component-images-and-external-component-versions) and
  [99](#99-component-version-and-image-declarations-in-one-componentyaml): no
  derived variable names; `<NAME>_OVERRIDE` keeps its presence rule;
  `component.yaml` is unchanged.

### Implementation plan

Review the two parts separately. The build query can ship first. Verify
the last product change in the lab and run the offline checks separately.

- **102.1 Build discovery** (independent): `version_variable` and its use in
  `component_version`; `build_components` and its use in
  `source_descriptors`; `build_version_variables`. Product tests;
  update the review guide's component version contract and describe
  the shipped behaviour. Document the integration interface in
  `docs/COMPONENTS.md` (decision 13).
- **102.2 Dev discovery** (after 102.1; decision 11): `version_use` and `container_images`, `resolve_images` using
  them, `dev_version_variables`. Product tests, including the equivalence
  test below; documentation as in 102.1.
- **Offline** (in the offline copy, after 102.2 or 102.1): `required-versions.py`,
  the Python removed from `load-environment.sh`. Tested there.

No migration, alias or change to the file format, CLI, existing messages
or descriptor semantics. Changes to shipped `deployment/` files change
release content. Use a new build number for a changed release. The affected
modules are outside `rpms.TOOLS_FILES`.

### Acceptance criteria

| # | Case | Expected | Level |
| --- | --- | --- | --- |
| 1 | Cases table | Check product behaviour here and shell policy in the offline copy | Product and offline tests |
| 2 | Dev discovery and resolution | Write the expected component-to-name mapping independently for valid fixtures. Resolve with valid inputs, then unset one required name at a time with unrelated inputs valid. Check the failing container and name. Removing an unused export must not break validation. For a shared name check each consumer in isolation as well | Product test |
| 3 | Build discovery and resolution | Assert the complete expected mapping first. With all required inputs valid, record `source_descriptors` external version lookups and compare the names including repeated uses across components. Then unset one at a time to check refusals. Include full, partial and explicit builds | Product test |
| 4 | No environment value read or printed by discovery | Permit key iteration. Trap value access, including membership implemented via indexing. Use sentinel values for versions, overrides and unrelated names. Check results, exceptions and captured output on success and failure | Product test |
| 5 | Existing behaviour | Existing product, demo and harness tests pass unchanged, including error context. Compare demo versions, images and ranges with the fixed expectations from item 99 | Product and harness tests |
| 6 | No new command, file or setting | Review: no new module, CLI subcommand, configuration file or state | Review |
| 7 | Rules have one copy | Product paths and discovery share external reference recognition, build selection, the container walk and image source choice. No eager version lookup | Review |
| 8 | Documentation | Document the two queries as supported interfaces (decision 13). Update the contracts and remove the known gap once covered | Review |
| 9 | Offline copy | `load-environment.sh` contains no Python. The adapter handles arguments, errors and output without duplicating product rules. Verify the same effective versions | Offline integration tests |

### Test and lab plan

Product tests (next to `tests/platform_tests/test_dev_versions.py`,
`test_catalog.py` and `test_component_images.py`, with fixture components
named other than the demo's, as review guide section 2 asks):

- Include a minimal standalone worker, a renamed product and hyphenated
  IDs with unrelated variable names. Check catalog order, multiple
  manifests, a declaration used only by an init container and shared names.
- Versionless components, fixed and external versions, invalid names used
  and unused, partial references, escaped markers and non-text versions.
  A malformed declaration in an unrelated component still fails the
  structural check. An invalid unused version in a valid file does not.
- Override one of two declarations, then both. Include an undeclared
  override, an empty override, and a direct use beside an overridden
  declaration. Check the original registry-first failure above, invalid
  placement, missing version through a declaration and unchanged override
  reporting. Include a ConfigMap key named `image` and an ordinary
  `config/images.yaml` export. Neither requests a version.
- For partial builds exclude unrelated and solely transitive dependencies.
  Cover explicit versions for a built component and a dependency, and
  invalid or unknown explicit arguments, even outside the selection.
- Exercise criteria 2–4. Include an invalid YAML scalar with a private
  marker. A plain dict alone can hide an implicit value read on membership.
  Also verify the queries without `bundle` or `rpms` imports.
- Run `python3 -B tests/run.py` (all suites) and
  `python3 -B tests/run.py platform --isolate`; lint as usual (ruff, ruff
  format, pyright, vermin for Python 3.6, ShellCheck), compared with `main`.

Harness: run `python3 -B -m unittest discover -s acceptance -p 'test_*.py'`.
No harness changes expected.

Lab: after the last product part, run `normal` (including the versionless
DEV steps, the override, partial builds and upgrades) and `renamed`
(hyphenated IDs) on the same clean commit using
[RESULTS](acceptance/RESULTS.md#product-matrix). These check existing
consumers of the shared logic. They do not exercise the new offline
adapter. Add `--whoami` for changes to shared placeholder handling
that affect its exported variables or escaped text. Run the full matrix for broader resolver
or lifecycle changes. A changed lookup order or diagnostic must be fixed
even if the lab passes. Report only checks actually run on the revision.

Offline integration (in the offline copy, separately): the same effective
versions as before for dev and for full, partial and `--version` builds;
no MinVer call for an unused version, an overridden only use or an
explicit version; already set and shared variables; a failed calculation
stops before pull or build; no value in the adapter's output or logs.

### Estimate and risk

| Part | Product code | Tests | Risk |
| --- | --- | --- | --- |
| 102.1 | About 20–35 lines added, 10–20 moved | 80–140 lines | Low if build checks and error order stay in place |
| 102.2 | About 40–65 lines added, 25–40 moved | 140–240 lines | Medium given lazy substitution, key-only access and safe manifest errors |
| Documentation | About 15–25 lines in `docs/COMPONENTS.md`, the review guide contract | — | Low |

Further risks: the two functions become an interface the offline copy
depends on (mitigated by documentation and tests here); the offline scripts
were not read, so the description of `load-environment.sh` is the product
owner's and its replacement is verified there only. Discovery follows the
source image helpers' catalog without `config/dev.yaml`. Dev overrides
can affect API roles, component checks and settings, but cannot choose
container image fields. Dev validation still checks the merged inputs.

What becomes simpler: one copy of each version rule; `resolve_images`'
version decision becomes a named function; the offline copy loses its
embedded Python and its copies of product rules.

## 101. Remove backlog references from source code and keep them out

Status: **implemented** (requested by the product owner, 2026-12-18,
open points decided the same day; code map against `main` at `67f4f7f`,
implemented on `main` at `74a4d52`; see
[Implementation](#item-101-implementation-2026-12-18)).

### Item 101 implementation (2026-12-18)

- **Cleanup:** on `main` at `74a4d52`, which includes item 100's code, the
  search found 348 hits in 106 files; every hit was read in context and
  rewritten or removed by decisions 3 and 4. A wider search also found
  bare section numbers such as `(100.1)`, `(93.1)` and `gap 6`, a lab
  run name in a test docstring (`acceptance/test_renamed.py`) and the
  unexplained rule labels `R1` and `R2/R3` in the restorecon classifier of
  `acceptance/remote.sh`; they were treated the same way. Kept, as decided:
  `/root/wp0-rules-before.txt` in `acceptance/fapolicyd-strict.sh`, the lab
  versions `97.1.0` and `97.2.0`, linter codes and the fixture
  `run-6-restorecon.log` name.
- **Follow-up after the independent review:** the line-based search missed
  references that span a line break or name a commit or an earlier review.
  On `main` at `a033d30` a follow-up removed the product owner dates split
  over two lines in `rpms.py` and in a `tools/admin.py` docstring, the
  commit references `af22327` and `f09d677` in
  `acceptance/test_manual_run.py` and `1219bb1` in
  `tests/platform_tests/test_template_escapes.py`, and the wording
  "The review's case", "The third review's case" and "The review's two
  cases" in `test_template_escapes.py` and `acceptance/test_renamed.py`;
  the comments now state the behavior directly. An extended multiline
  search (`rg -nUi` over `git ls-files` without Markdown and
  `acceptance/fixtures/`) then covered product owner and decision
  references, backlog, item, phase and work package numbers, review and
  finding labels, dates, history wording such as "previously" and "used
  to", and every 7-40 digit hexadecimal word checked against the Git
  object store. No commit reference remains. Kept after reading in
  context: "what a product owner would edit" in
  `acceptance/renamed_product.py` (a role, not a decision), the
  placeholder hashes `abc1234`, `a1b2c3d`, `c0ffee12`, `f00dcafe` and
  `badbad12` and the key type `ed25519` in tests, the runtime and
  historical-unit terms ("no longer prepared", "historical scenario
  flags"), the validation term "finding", the operational "review STEPS"
  messages of `acceptance/manual_run.py`, dates used as test data and the
  items kept above.
- **Second follow-up after review of the first:** "as before" meaning the
  earlier implementation was removed from `deployment/templates.py`
  (`substitute` docstring) and from `test_validation_order.py`,
  `test_template_escapes.py`, `test_seed_db.py` and
  `test_process_environment.py` in `tests/platform_tests/`; the docstring of
  `test_a_nested_configmap_shape_is_no_configmap` now names the unresolved
  placeholder as the reason for the refusal. Kept: "as before" in
  `acceptance/test_renamed.py` and `acceptance/test_dev_state.py`, which
  compare with the state before the step under test.
  `deployment/templates.py` is not a tools RPM file, so `tools/VERSION`
  stays `0.3.11`.
- **Program text (decision 8):** the two `--help` texts of
  `acceptance/acceptance.py`, the error message of
  `acceptance/manual_run.py demo_version`, the explanations in
  `acceptance/test_removed_concepts.py`, test docstrings and the usage text
  of `acceptance/renamed_product.py`. No product output changed.
- **Rule:** `AGENTS.md` "Source code comments and documentation", and one
  check in `docs/REVIEW_GUIDE.md` section 6.
- **Tools RPM:** `tools/admin.py` and `tools/runtime.py` changed, so
  `tools/VERSION` became `0.3.10`. The follow-up changed a `tools/admin.py`
  docstring again, so `tools/VERSION` is `0.3.11`: no recorded run built or
  delivered `0.3.10`, but a kept `dist/rpm/` record of it cannot be ruled
  out, and one version holds one content.
- **Verification:** the reference search finds no hit. Every changed
  Python file has the same AST as before with docstrings removed, except
  `acceptance/acceptance.py`, `acceptance/manual_run.py` and
  `acceptance/test_removed_concepts.py`, whose only other differences are
  the decision 8 string literals listed above. The seven changed Python
  heredocs of `acceptance/remote.sh` (`CONFIG_LAYERS`, `HEALTHY`,
  `DROP_REGISTRATIONS`, `HELP_BUILD`, `PLATFORM_LIFECYCLE`, `LABELS`,
  `SIBLINGS`) have equal ASTs; every other changed line of the shell, C#
  and other non-Python files is a comment line; changed YAML files load to
  the same data; `bash -n` passes. Product tests 866 OK (39 skipped),
  platform `--isolate` 791 OK, acceptance harness 375 OK (1 skipped); ruff,
  ruff format and pyright have the same findings as `main`;
  `git diff --check` is clean. No lab run (decision 9): equivalence holds
  for every changed file. The follow-up's five Python files have the same
  AST as before with docstrings removed. Product tests 866 OK (39
  skipped), platform `--isolate` 791 OK (38 skipped), acceptance harness
  375 OK (1 skipped); ruff and ruff format pass on the changed files;
  `git diff --check` is clean. No lab run (decision 9). The second
  follow-up's five Python files have the same AST as before with
  docstrings removed; product tests 866 OK (39 skipped), platform
  `--isolate` 791 OK (38 skipped), acceptance harness 375 OK (1 skipped).

### Background and goal

Over time many comments and docstrings have been written as references to
backlog items, for example `# Backlog 97.2: a component's own named images.`
or `"""Resolve component versions (backlog 89, 95.2 and 97.1)."""`. A
reader must then look up the backlog to understand the code. The product
code is also copied into a separate offline project where `BACKLOG.md` may
not exist. Traceability of decisions already lives in the backlog and the
Git history.

Goal: a developer understands every source file without the backlog or the
development history, and new code stays that way. This continues the
maintainability work of
[item 75](#75-make-python-lifecycle-code-easier-to-follow-diagnose-and-change)
for comments, without refactoring code.

### Product owner decisions (2026-12-18)

1. Backlog references are removed from source code.
2. The rule applies to existing and future code.
3. Comments with useful technical information are kept and rewritten to
   stand on their own.
4. Comments that only repeat the code or only point to an earlier task are
   removed when they add nothing.
5. The rule is documented permanently for developers and AI agents.
6. The cleanup does not change product functionality.
7. History references other than backlog numbers (`Product owner, <date>`,
   `decision N`, `(D4)`, `Phase 1/2`) are removed in the same way. Example:
   `Phase 1 delivers unsigned RPMs (product owner decision 2026-10-26)`
   becomes `The RPMs are unsigned, so this is the one place that turns
   dnf's signature check off.` `tools/VERSION` is raised because the tools
   RPM's files change.
8. Program text in the harness and tests that is not product output (the
   harness `--help` texts and error message, the reasons in
   `test_removed_concepts.py`, test docstrings and the printed docstring of
   `renamed_product.py`) also loses its references and states the current
   reason instead.
9. Lab scope: no lab run when verification step 3 proves every changed
   file equivalent; otherwise one `normal` run. No full matrix.

### Current state (`main` at `67f4f7f`)

Searched: every tracked file except Markdown, for `backlog N`, `Backlog N`,
`backlogs N and M`, `backlog item N`, `item(s) N`, `WPn`, `#NN`, a bare
`(95.2)`, internal finding and decision labels (`F2:`, `D1`) and the
related forms listed under *History references other than backlog
numbers*. Hits in product code, demo and configuration, and every
hit outside a comment or docstring, were reviewed one by one; comment hits
in tests and the harness were reviewed by pattern and sample.

Backlog references (`backlog N`, `item N`, `WPn`, bare `(9x.y)`), as
search results: a line-based search counts each match on a line. One
comment can hold several references, and one comment can hold both a
backlog number and a decision number.

| Area | Files | References |
| --- | ---: | ---: |
| Product code (`deployment/`, `bundle.py`, `rpms.py`, `dev/`) | 6 | 20 |
| Demo and configuration (`components/`, `apps/`, `config/`, `bundles.yaml`) | 16 | 19 |
| Product tests (`tests/`: platform 39 files, demo 9, helpers 4) | 52 | 109 |
| Acceptance harness (`acceptance/`) | 24 | 169 |
| **Total** | **98** | **317** |

Two more references are split across a line break
(`acceptance/remote.sh` lines 68–69 and `acceptance/renamed_product.py`
lines 217–218), so the harness has 171 and the total is 319. The
implementation search must also find references split across lines.

Most references: `acceptance/remote.sh` (65), `acceptance/acceptance.py`
(19), `acceptance/test_removed_concepts.py` (14), `acceptance/manual_run.py`
(10), `acceptance/test_renamed.py` (9), then `deployment/render.py`,
`tests/platform_tests/test_runtime.py`, `test_admin.py`, `test_bundle.py`
and `acceptance/test_whoami.py` (6–7 each).

Product code in detail: `deployment/render.py` (6), `bundle.py` (5),
`deployment/catalog.py` (4), `rpms.py` (3, see also below),
`deployment/deploy.py` (1, `item 7`) and `dev/seed_db.py` (1, `item 81`).
`deploy.sh`, `scripts/`, `quadlet/`, `tools/`, Containerfiles and SQL files
have none. Demo: one comment in each `components/*/component.yaml` and in
some `config.defaults.yaml` and manifests, two C# files under `apps/`
(`Program.cs` of identity and whoami-backend), and one comment each in
`config/dev.yaml.example`, `config/images.yaml`, `config/whoami.yaml` and
`bundles.yaml`.

Almost all hits are comments or docstrings. Exceptions that are program
text, not comments:

- `acceptance/acceptance.py`: two `--help` texts (`--whoami`: "check
  backlog 71"; `--rpm-manual`: "backlog 69 WP6").
- `acceptance/manual_run.py`: one error message ends with `(backlog 99)`.
- `acceptance/test_removed_concepts.py`: the replacement explanations in
  its forbidden-pattern table (for example `"backlog 77: only
  config/dev.yaml"`) are shown when the test fails.
- Test docstrings are shown as test descriptions in verbose unittest output.
- `acceptance/renamed_product.py` prints its module docstring (`backlog 71`)
  as usage text.

No product output (error messages, `--help`, logs of `deploy.sh`, `dev.sh`,
the tools or the bundle builder) contains a backlog reference.

History references other than backlog numbers (about 31 search results in
13 files; some are split across lines, for example `rpms.py` lines 32–33
and `tools/admin.py` lines 458–459): `Product owner, 2026-11-10: …`,
`decision 3`, `(backlog 95 decision 7)`, `(D4)`, `Phase 1: unsigned RPMs`
and `phase 2 replaces it`. They are in `tools/admin.py`, `tools/runtime.py`,
`rpms.py`, `deployment/deploy.py`, `bundle.py`, six product test files and
two harness files. Internal finding and decision labels are the same kind
of history, for example `F2:` in
`tests/platform_tests/test_database_preflight.py` line 108, `F1:` in
`tests/platform_tests/test_validate.py` line 326 and `Backlog 89 D1` in
`tests/platform_tests/test_dev_versions.py` line 135. They point to the
same internal history as backlog numbers. Decision 7 includes them.

Not references (kept): the lab's fixture versions `97.1.0` and `97.2.0`
(`acceptance/remote.sh`, `acceptance/test_versionless.py`) are image tag
values that tests assert; `stage`, `step 8` and similar words name current
lifecycle stages; `run-6-restorecon.log` is recorded output; linter codes
such as `# noqa: F401` are tool directives. The file name
`/root/wp0-rules-before.txt` in `acceptance/fapolicyd-strict.sh` (lines 7
and 12) has a historical origin but is an operational path on the lab
host; renaming it is a functional change and stays out of this item.

Dependencies on source text: no inspected test requires the existing
backlog wording. Some checks do read source text, and their contracts must
hold after the rewrite:

- `acceptance/test_renamed.py` (lines 149–152 and 181–184) compares copied
  `component.yaml` files byte for byte;
- `tests/demo_tests/test_whoami_demo.py` (lines 155–196 and 258–267) and
  `tests/demo_tests/test_credential_delivery.py` (lines 176–187) search C#
  sources and configuration as text;
- `acceptance/test_removed_concepts.py` (lines 41–48) searches the harness
  files, comments included, for removed concepts, so a rewritten comment
  must not introduce a forbidden pattern;
- the line-based readers of `component.yaml` (`acceptance/manual_run.py`
  `demo_version`, the Python blocks in `acceptance/remote.sh`) select only
  `version` lines; `acceptance/test_components.py` asserts `# app1` only in
  a fixture it writes itself;
- scripts that use `__doc__` as `argparse` description have no backlog
  reference, except `renamed_product.py` above.

Rerun the affected tests after the rewrite.

### Delivery content and RPM identity

Comment changes are content changes for the build records:

- A component release contains `deploy.sh`, `deployment/`, `scripts/`,
  `quadlet/`, `README.md`, the operator documentation, the compiled
  `bundle.yaml` descriptor, the resolved manifests and the component's
  `config.defaults.yaml`, `route.conf`, `client.yaml` and `files/` where
  present (`bundle.py`). Source `component.yaml` files are not shipped
  (`tests/platform_tests/test_component_images.py` asserts it). Manifests
  are written again with `yaml.safe_dump_all`, so manifest comments do not
  reach the release. `rpms.bundle_content` hashes every file, so a change
  to a file copied into a release changes its content identity: in this
  item `deployment/*.py` and `components/*/config.defaults.yaml`; comment
  changes in `component.yaml` and manifests do not. After the cleanup, rebuilding a release with an existing version and
  build number is refused against an existing `dist/rpm/` record, as for any
  other change. The next delivery uses a new build number, as usual; no
  component version changes. Changed comments in `apps/*/Program.cs` give new
  image layers when the image is rebuilt, which is also covered by a new
  build number.
- The tools RPM contains `tools/admin.py`, `tools/host.py`,
  `tools/runtime.py`, `scripts/prepare-host.sh` and three `deployment/`
  modules (`rpms.TOOLS_FILES`). These have no backlog numbers; only the
  history references in `tools/admin.py` and `tools/runtime.py` touch them.
  Decision 7 changes them, so `tools/VERSION` is raised (rule in `rpms.py`),
  because `tools_content` changes.
- `bundle.py`, `rpms.py`, `dev/`, `config/`, `bundles.yaml`, `tests/` and
  `acceptance/` are not delivered.

### Implementation plan

1. Search again on the latest `main` with the patterns above, plus
   `git grep -nIiE 'backlog|\bWP[0-9]'` on non-Markdown files, and list the
   hits per file.
2. Rewrite or remove per hit, following decisions 3 and 4:
   - keep and rephrase explanations of why a check exists, why a check is
     repeated, security limits, data retention, order between operations,
     limits of Podman, systemd or other tools, and non-obvious assumptions;
   - remove comments that only repeat the code or only name a task;
   - in docstrings, describe what the function or test checks;
   - do not replace a short reference with a history of how the code came to
     be.

   Examples:

   | Before | After |
   | --- | --- |
   | `# Backlog 99: the version is resolved only where it is used.` | `# Resolve the version only when an image or build requires it.` |
   | `# Backlog 93.1: check component files again.` | `# A component file may have disappeared during a database query.`<br>`# Check it again before writing any development state.` |
   | `# Backlog 97.2: load image declarations.` above `declarations = component_declarations(component)` | the line alone, no comment |
   | `"""Read the component version (backlog 97.1 and 99)."""` | `"""Read the component version from component.yaml."""` |

3. Work in reviewable commits by area: product code, demo and configuration,
   product tests, acceptance harness, then the rule in `AGENTS.md` and
   `docs/REVIEW_GUIDE.md`. Do not change code, control flow, interfaces,
   file formats, configuration models or product output (decision 6).
4. Add the permanent rule (below) and the review-guide check.
5. Update this item's status and the review guide's known-gap list if it
   refers to this item.

Not part of this item: Markdown documents (they may keep references where
traceability helps; `README.md`, which ships in every release, is
unchanged), Git history, `acceptance/RESULTS.md`, and general refactoring.

### Permanent rule

In `AGENTS.md`, a new section after "Simplicity is an acceptance criterion":

```markdown
## Source code comments and documentation

Do not reference backlog items, internal task numbers, work packages,
implementation phases, product owner decisions or their dates in
source code comments or docstrings.

Source code must be understandable without access to the project's
backlog or development history. Explain the current behavior, the
reason for a decision or a non-obvious constraint directly.

Preserve important explanations of security, data retention,
validation order and recovery requirements. Remove comments that
merely repeat the code or describe completed implementation work.

Keep references to backlog items and implementation history in
the backlog, commit messages and relevant project documentation.

This rule applies to product code, scripts, configuration examples,
templates, demo applications, tests and the acceptance harness.
Technical identifiers, protocol versions, standards, external
references and numbers that describe current behavior are allowed.
```

In `docs/REVIEW_GUIDE.md` section 6 (understandability review), one check
after "Comments should explain why constraints/order matter.":

```markdown
New or changed comments and docstrings follow [AGENTS.md](../AGENTS.md)
"Source code comments and documentation": no backlog or task references,
and the reason is stated in the comment itself.
```

Other documents: `ARCHITECTURE.md`, `tests/README.md` and
`acceptance/README.md` need no copy of the rule. `AGENTS.md` is read before
every change and the review guide is used in every review, so a third copy
would only have to be kept in step.

No linter, CI job, configuration file or check script is proposed. The
rule is simple to apply in review, a regex check would need exceptions for
values such as `97.1.0` and for Markdown, and a reference in a comment does
not break the product. If references return despite the review check, that
is the concrete need to revisit this.

### Acceptance criteria

- No backlog, item or work-package reference remains in a non-Markdown
  tracked file, except values that are not references (listed in the final
  report).
- Internal decision numbers, finding numbers, implementation-phase
  references and product owner decision dates have been removed from
  comments, docstrings and the harness and test text of decision 8.
- `tools/VERSION` has been raised to a new valid final version.
- Every removed or rewritten comment either still carries its technical
  reason or only repeated the code or named a task (diff review).
- No functional change: Python files and Python heredocs are equivalent
  apart from docstrings, comments and the string literals approved in
  decision 8, and YAML files load to the same data.
- Product output is unchanged. Only the harness and test text approved in
  decision 8 has changed.
- `AGENTS.md` and `docs/REVIEW_GUIDE.md` contain the rule and the review
  check.
- Tests, lint and links pass as in the verification plan.

### Test and verification plan

1. Search the whole repository again for remaining references (step 1's
   patterns) and review the remaining hits.
2. Review the whole diff by hand for preserved technical explanations.
3. Show that no function changed (one-off commands in the report, not new
   scripts in the repository):
   - Python: for each changed `.py` file, `ast.dump` of the old and new
     source with docstrings removed must be equal, except for the string
     literals approved in decision 8. List and review each such literal
     separately; no expression, control flow, argument, regular expression
     or product output may change;
   - Python heredocs in shell files (in `acceptance/remote.sh` for example
     `CONFIG_LAYERS`, `HEALTHY`, `DROP_REGISTRATIONS`, `HELP_BUILD`,
     `PLATFORM_LIFECYCLE` and `SIBLINGS`): extract each changed heredoc, for
     example with `shell_code` from `acceptance/test_acceptance.py`, and
     compare its AST by the same rule;
   - YAML: `yaml.safe_load_all` of the old and new file must be equal;
   - shell, C#, TypeScript and SQL: the diff contains only comment lines,
     and `bash -n` passes for changed shell files. Review other heredocs and
     multiline strings explicitly: a removed `#` inside a string or a data
     heredoc is a data change;
   - `tools/VERSION`: verify the required increase separately.
4. Product tests: `python3 -B tests/run.py all` (includes the demo tests)
   and `python3 -B tests/run.py platform --isolate`.
5. Acceptance harness: `python3 -m unittest discover -s acceptance -p
   'test_*.py'`.
6. Lint: `ruff check` and `ruff format --check` with no new findings
   compared with `main`; `pyright` as before.
7. Markdown: relative links and anchors, and `git diff --check`.

Lab scope (decision 9): no full matrix. When step 3 shows that every
changed file is equivalent by its rule (comments, docstrings and the
reviewed decision 8 literals only, plus the separate `tools/VERSION`
increase), no Podman/systemd behavior can change, and product and harness
tests cover the text that did change. One `normal` run is the
proportionate check only if step 3 cannot prove a changed file equivalent,
in practice `acceptance/remote.sh`, which only the lab runs in full. A
`normal` run does not exercise code that only `--whoami` or
`--renamed-product` runs; such code must then be checked on its own. The
final report states which of these applied.

### Estimate and risk

About 350 references in about 100 files; most are one comment line each.
Estimate 1–2 days including review, larger for `acceptance/remote.sh` and
the test docstrings, where each reference must be read in context.

Risk: low for function, because step 3 proves equivalence mechanically.
The main risk is losing an explanation that a reference carried
implicitly ("why is this here?"). Mitigation: rewrite rather than delete
when in doubt, and review the diff area by area. Secondary risk: a large
diff that conflicts with parallel work; implement on fresh `main` and merge
soon.

## 100. Detect an inconsistent Podman development state before startup

Status: **implemented and verified on the lab** (full matrix CLEAN PASS on
`3af785a`, 2026-12-18, [RESULTS](acceptance/RESULTS.md); requested
by the product owner, 2026-12-17; decisions [below](#item-100-decisions-product-owner-2026-12-17);
code map against `main` at `8ec5301`, the merge of item 99). Labels:
*exists* (code on `8ec5301`), *reported* (the offline incident below, not
reproduced) and *proposed* (this analysis, now implemented as described in
[Implementation](#item-100-implementation-2026-12-17)). Independent of
[item 55](#55-add-an-explicit-component-scoped-dev-reset): this item
detects and explains, item 55 deletes on request.

#### Item 100 decisions (product owner, 2026-12-17)

The recommended options were accepted: **D1** refuse before writes; **D2**
both parts together, implemented against the documented Podman 5.x JSON
listing, with the gap 5 probe recorded as outstanding instead of a
precondition (no Podman in the implementing environment); **D3** refuse a
live pod whose name is new and not in the usable old list, on any network;
**D4** a recovery message for `dev/dev.sh down` without the file; **D5**
credential location stays outside item 100; **D6** no `podman pod rm -f`
in any message.

#### Item 100 implementation (2026-12-17)

- `deployment/dev_state.py` (`check`, `previous_pods`, `live_pods`,
  `conflict`), called by `deploy.prepare_components` between
  `check_dev_declarations` (every component's declarations, no host command)
  and `check_dev_databases`; then `render.check_component_file_sources`
  for every component before the first write (93.1).
  `deploy.check_dev_components` (declarations, then databases) stays the
  preflight of `dev/demo-credentials.sh` and the renamed harness.
- One `podman pod ps --format json`. The Podman 5.8.2 source
  (`cmd/podman/pods/ps.go`, `pkg/domain/entities/types/pods.go`,
  `pkg/domain/infra/abi/pods.go`) prints a JSON list (`[]` when empty)
  of all pods, running or stopped, with `Name` and `Networks` (the infra
  container's networks, `[]` without infra, in no fixed order). `null` is
  read as no networks; a missing key, or a pod or network name outside
  Podman's `NameRegex` (`[a-zA-Z0-9][a-zA-Z0-9_.-]*`, shared by pods and
  networks), is a malformed answer.
- The README section is "Recovering the dev state" (not "Recovering from
  a deleted build directory"): the same steps recover from a changed pod
  set or product name.
- Tests: `tests/platform_tests/test_dev_state.py` (renamed product "shop";
  every refusal compares the whole source tree, absence included, and the
  call log), the updated prepare doubles, and the harness step
  `03-dev-state` (`acceptance/remote.sh`, `acceptance/test_dev_state.py`).
- **Lab (2026-12-18):** all ten runs of the matrix on `3af785a` were
  CLEAN PASS; `03-dev-state` passed on Podman 5.8.2 and parsed the real
  listing for running pods and a pod without infra. The first attempt,
  `normal-96b938f`, failed in the lab probe `init_secret_test.py`, which
  played its dev pod on the default network; `3af785a` plays it on the
  probe's product network. Gap 5 is partly open: a pod on several networks
  and a stopped pod in the real listing have product tests only.

### Background: the reported incident

*Reported* in the offline copy: a developer with a running dev installation
deleted `build/`, updated project files and configuration, and ran
the local `./dev.sh up`. Startup failed while old containers were running.
The exact error, local changes and cause are unknown. A missing database
password with a retained volume could have triggered the existing guard.
Alternatively, a pod omitted from the new configuration could have held a
port. The lab plan tests these hypotheses separately. Neither test can
establish the cause of the original incident.

Developers may expect to be able to regenerate everything under `build/`.
In dev it also holds credentials, private inputs and the file used by
`down`.

### Goal

A developer whose Podman resources no longer match the checkout's dev state
gets one early, understandable `ERROR:` line before anything is written or
started: what was found, which pods are affected, why starting would mix old
and new state, how to inspect it and how to resolve it without losing data.
Repeated `dev/dev.sh up` in the ordinary case stays exactly as it is: no new
command, file, setting or prompt.

### What exists (`8ec5301`)

- **Startup.** [`dev/dev.sh`](dev/dev.sh) lines 11–28 run
  `./deploy.sh prepare`, read `catalog.product_name(common.ROOT)` from
  `bundles.yaml` in a checkout, then run `podman network exists "$product"`
  **or**, on any nonzero exit, `podman network create "$product"`. Finally
  `podman kube play --replace --network "$product" build/install.yaml`
  starts the pods. `restart` calls `podman pod restart`. `down` passes
  `build/install.yaml` to `podman kube down` even if the file is missing.
- **Prepare.** [`deployment/deploy.py`](deployment/deploy.py) lines 505–612.
  `prepare` requires a source checkout. In `prepare_components`:
  1. `dev_settings` reads the catalog and merges dev config in dependency order.
  2. For each component, `check_dev_components` checks effective config,
     Quadlets and declarations, then calls `database_preflight`. The first
     **possible** Podman call is `podman volume exists <claim>` for a missing
     database password. With all passwords present or no bindings there
     is no Podman call in prepare. Only exit 1 means absent. A retained
     volume or a failed query prevents password generation (lines 164–177
     and 371–392). [`dev/demo-credentials.sh`](dev/demo-credentials.sh) also
     calls `check_dev_components` before provisioning.
  3. `check_selected_keys` and registration directory symlink checks precede
     `registrations.registration_stage` in a temporary directory.
  4. The first persistent writes create `build/dev/` if needed, write
     component configs and remove old registration directories.
     `registrations.api_updates` may generate API secrets.
     `render.materialize` generates allowed missing secrets and returns
     documents and volume inputs. After link checks and serialization,
     `write_file_archives` writes archives, then `write_registrations` writes
     registrations. `write_private` writes `build/install.yaml` last (0600).
- **Names.** Step 2 already has the final Pod names after substitution
  ([`render.effective_documents`](deployment/render.py), lines 1664–1684).
  `check_component_names` requires the component prefix, e.g. `app1-todo`.
  Matching component IDs permit a collision if the suffix also matches.
  The product network does not namespace Pod names within one Podman store.
- **Recovery boundary.** Given the inputs, prepare rebuilds
  `build/dev/<id>/config.yaml`, import archives in `<id>/files/`, the
  `routes`, `clients` and `apis` registrations and `build/install.yaml`
  (which contains Secret values). It may generate *new* values for
  `generate:` sources such as session keys and eligible database passwords.
  Demo provisioning creates missing CA material under `build/dev/PKI`,
  certificates and keys, demo user passwords and app3 trust copies.
  Reissuing or regenerating cannot recover original bytes. Retain the
  original credentials with their data. Restore private inputs such as
  `build/dev/sts/dev-inputs/900-dev-users.sql` from their source or backup.
  Shipped component files and inputs outside `build/` survive deletion of
  that directory. See [Run locally](README.md#run-locally) and
  [Portable component files](README.md#portable-component-files).
- **Validation.** `./deploy.sh validate` runs no Podman command and makes
  no persistent changes. Keep it independent of live state.

### Gaps and uncertainties

1. No check compares the previous prepared file with live pods. Losing it
   prevents normal teardown with that file. The database guard can still
   stop startup independently. A previous prepare does not prove that
   `kube play` succeeded or that its pods are still the same instances.
2. In upstream Podman 5.8.2,
   [`--replace`](https://github.com/podman-container-tools/podman/blob/v5.8.2/cmd/podman/kube/play.go#L293)
   calls teardown on the incoming YAML.
   [`PlayKubeDown`](https://github.com/podman-container-tools/podman/blob/v5.8.2/pkg/domain/infra/abi/play.go#L1711)
   collects Pod and Secret names, stops/removes named pods and requests
   removal of named Secrets. Volume removal requires force. A pod omitted
   from the new YAML can survive and hold a port. A plain `prepare` can
   overwrite the old file before any play.
3. Changing `product:` changes the requested network. A retained old name
   can be targeted on its original network, while an omitted pod can stay
   there. The old YAML alone does not identify the previous product network.
4. Teardown by name can affect a different checkout or product under the
   same Podman user. In [`acceptance/acceptance.py`](acceptance/acceptance.py)
   the normal run stops dev before the versionless copy (lines 950–953).
   Renamed runs have a separate reset and lifecycle (lines 967–969, 1086–1092).
   These runs do not exercise a live collision.
5. **Before implementation**, confirm on supported rootless Podman 5.x
   (lab 5.8.2). [Pod ps](https://docs.podman.io/en/v5.8.2/markdown/podman-pod-ps.1.html)
   documents `network=` and `.Networks` (infra container networks). Check
   actual unfiltered output and filtered results for running, stopped,
   multi-network and no-infra pods, including an empty list. Check whether
   labels identify a checkout, how pod and standalone container listings
   differ, and whether the installed build replaces same-named pods and
   Secrets across networks or fails partway. Include a Secret collision
   with distinct pod names. A pod-only check cannot rule that out.
6. Network membership is a conflict signal. Any user of that Podman store
   can attach a pod to the network. Identical old and new names on the
   expected network cannot distinguish two checkouts with matching files.

### Proposed solution

Check in `deploy.prepare_components` for both direct `./deploy.sh prepare`
and `dev/dev.sh up`. Keep `validate` and production independent of this check.
Use the current rootless user's Podman store. No new persistent state.

1. Validate declarations for all components and retain the effective
   documents. A later invalid declaration can now surface before an earlier
   component's database error. No writes or host calls in this phase.
2. Check the old file and live pods below. A refusal takes precedence over
   a database lookup and leaves all existing state untouched.
3. Run the existing `database_preflight` for every component before any
   persistent write. Preserve its refusal and wording when reached.
   Keep the same database protection in `dev/demo-credentials.sh` **before**
   any certificate or password creation. Moving it out of the shared
   `check_dev_components` without updating that caller would bypass it.
4. **Preserve item 93.1 across the new reads.** A later component's
   `component_file` can disappear during an earlier database query. With
   the split loop, all `effective_documents` checks have already run.
   `check_selected_keys` does not cover `VOLUME_FILES` and
   `materialize` runs after the first writes. Recheck portable sources
   with `render.check_component_file_sources` after the last host query
   and before persistent writes. Retain selected-key, symlink and staging
   checks and the existing write order. Keep the regression at
   [test_component_files.py](tests/platform_tests/test_component_files.py#L424).

**Inputs and boundaries**

- Read the product via `catalog.product_name` and new Pod names from the
  effective documents. Read the previous `build/install.yaml` before any
  rewrite. Reuse the sanitized document and Pod shape checks from
  [seed_db.py](dev/seed_db.py#L86) in `deployment/` if practical.
  Keep seed-db's literal source-name checks, documents, Secret key map
  and remedies intact. Its `prepared_pods` accepts zero pods and can
  collapse duplicate names. For this check, missing, empty, malformed,
  no Pod, duplicate or invalid Pod names mean no usable previous list.
  Require valid resource names, without requiring membership in today's
  catalog. Refuse an unreadable file, symlink or special file safely
  before overwrite. Never echo parser text, fields or names from bad YAML.
- Prefer one unfiltered, machine-readable `podman pod ps` snapshot of Pod
  names and networks. Filtering by the current network misses D3.
  Match network names exactly. A failed command, malformed response or
  missing required evidence for a colliding name must stop the operation.
  Distinguish a successful empty result from a failed read. Verify the
  format first (gap 5). Do not assume one command works on every version.
  This check covers pods, including their infra containers. Standalone
  containers and Secret-only collisions remain outside its guarantees.
- Treat the snapshot as a point-in-time check. It cannot prevent concurrent
  changes. Use live Podman names for diagnostics, never old file contents.

**100.1 — missing local state.** Without a usable previous list, refuse
when any pod is on the product network. A missing or empty network alone
does not block startup. If the file is absent, empty or malformed and
there is no relevant live conflict, allow regeneration subject to the
ordinary checks. This is independent of 100.2. With D3 enabled apply the
name check below even on first start.

**100.2 — changed or conflicting pods.** Compare the old and new names with
live pods. A name that no longer exists in Podman requires no teardown.

- Refuse when an old pod still exists but is absent from the new documents.
- Refuse when a live old name is on a different network, including after a
  product rename. Do not infer which checkout owns it.
- **D3:** also refuse when a live pod has a name in the new documents that
  the usable old list does not hold. Both cases are refused, because
  `--replace` would remove that pod and the checkout cannot tell whose it
  is:
  - the pod is on a different network (another product, or this product
    before a rename);
  - the pod is on the product network (another checkout of the same
    product, or a leftover from an older state of this checkout).
  A matching name whose networks are unknown, or include any network other
  than the product network, is refused the same way. Without a usable old
  list, 100.1 already refuses every pod on the product network; D3 then adds
  only the different-network case. An unrelated name on another network is
  irrelevant. The refusal is a possible false positive for a leftover of
  this checkout; the message names the pod and its network and points to
  inspection and the README, and the developer removes the leftover
  deliberately before the next start.
- Allow ordinary repeats with matching names on the expected network,
  changes to images and config, new names without collisions and restarts
  after clean teardown. Identical names and networks plus matching files
  are indistinguishable from an ordinary repeat (gap 6). Do not promise
  checkout isolation.

**Recovery and messages**

One actionable `ERROR:` line on stderr. Example for missing state:

```text
ERROR: build/install.yaml is missing but app1-todo still exists on network myproduct. Inspect it with podman pod ps and see README.md, "Recovering from a deleted build directory", before restarting.
```

Distinguish a missing file, a changed pod set, a network conflict and a
failed query. For inspection failure, ask the developer to check
`podman pod ps` as the same user and retry. Never print raw host output.
For D4, a missing file on `down` must give the same recovery reference
without calling Podman on the missing path.

Only suggest `./dev/dev.sh down` from the original checkout **after** the
developer confirms the previous file matches the installation, including
all pods and Secrets it names. This tears down the whole described set.
For ambiguous ownership or a missing file, direct the developer to
inspection and recovery. Do not suggest force removal or replay an
untrusted file. Keep database volumes and matching credentials together.

**Alternatives and split**

- A shell-only check before prepare misses direct prepare. Checking after
  prepare loses the previous record. A warning still allows the old file
  to be overwritten or a conflicting pod to be replaced. Prefer refusal
  on the conflicts above and explain possible false positives on shared
  networks (D1).
- Keeping today's loop and checking pods afterwards preserves error
  precedence but the database guard can hide the missing-state diagnosis.
  Prefer the split only with both protections in steps 3 and 4.
- A new inventory under `build/` would disappear with that directory.
  Prefixes and shared networks cannot authorize deletion. Automatic
  cleanup is outside this request. Keep credential relocation separate.
- Deliver 100.1 first if necessary (D2), including the read and write
  protections and D4 if accepted. It detects lost state on the current
  network only. It cannot protect against cross-network replacement or
  a stale usable file. Prefer both parts together if gap 5 confirms one
  reliable snapshot can support them.

### Acceptance criteria

1. A first start with no network or an empty one, a clean restart and an
   ordinary repeat succeed without new messages when inputs are valid.
2. In 100.1, missing, empty or unusable previous YAML with running or
   stopped pods on the current network blocks both direct prepare and up.
   The diagnostic identifies the conflict and gives a safe next step.
3. In 100.2, a live omitted or renamed pod, a changed network for a
   retained name and the accepted D3 cases block both paths. A removed
   pod already gone and unrelated pods on other networks do not block.
4. Failed or unusable inspection never counts as absence. Every new
   refusal exits nonzero with one actionable `ERROR:` line on stderr.
   No Secret, raw YAML, parser excerpt or raw Podman response appears.
   With D4 a missing file on down gives recovery guidance.
5. Each new refusal leaves `build/` absent or unchanged, creates no
   credentials and runs only read-only host commands. Recovery with
   verified ownership and restored inputs works without database loss.
6. `validate` still makes no host calls. The database guard applies both
   before demo provisioning and before prepare writes. Item 93.1's
   file-loss regression stays green. Seed-db, versionless dev (89/90/99)
   and renamed product coverage remain intact.

### Test plan

**Product tests.** Generic IDs, renamed product, no `apps/`. Record calls
with a stub on `PATH` as in [test_public_origin_hosts.py](tests/platform_tests/test_public_origin_hosts.py#L119).
Update existing prepare doubles, including `tests/helpers/product_fixture.py`
and the ordered responses in `tests/demo_tests/test_database.py`. A valid
empty inventory must be represented explicitly. Keep product tests
independent of a local Podman installation.

- First start, empty network, ordinary repeat with image/config changes,
  clean down/up, and unrelated pods. Direct prepare and up must agree.
- Missing file with running and stopped pods. Empty, invalid, duplicate,
  no-Pod, unreadable, linked and special files. Test the no-conflict
  branch too. Put a private marker in parser errors and malformed names.
- Missing binary, failed query, empty inventory, malformed and incomplete
  responses. D4 with a missing file. Verify exit status, next step,
  one error line and no disclosure. Ensure `validate` makes no host calls.
- For 100.2 remove a component, rename a Pod, change `product:`, exercise
  collisions with and without an old entry, shared and multiple networks,
  a new name already live on the product network but missing from a usable
  old list (refused under D3, not replaced),
  and an already removed pod. Include two checkouts and document the
  indistinguishable case. Test confirmed recovery and retry.
- With no stale pods, keep the existing missing-password/retained-volume
  and failed-volume-query refusals. With both hazards, verify state
  refusal first and database refusal after pods are gone. Test the demo
  provisioning guard separately. Repeat the file-loss regression during
  the new query and during a volume query. Keep seed-db's failure tests.
- On each refusal compare the full before/after tree, including absence,
  and the stub's call log. No write, generation, teardown or play.

**Harness.** Add a focused `acceptance/remote.sh` action and stub tests
for success, unexpected success of a refused operation and changed state.
Check existing prepare callers in the versionless harness. Include the
normal versionless and renamed scenarios in verification. Record unit,
harness and real lab evidence separately.

**Real rootless lab.** Isolate by disposable account or VM. A unique
product name alone does not isolate Pod and Secret names.

1. **Before implementing**, resolve gap 5 with disposable fixtures. Test
   the installed version's unfiltered snapshot, stopped pods, infra and
   multiple networks. Exercise same-name cross-network replacement,
   omitted pods holding a port, teardown and existing Secrets. Record
   IDs and status, never secret values. Confirm whether D3 is necessary
   and whether one snapshot works. Adjust the estimate before coding.
2. On `8ec5301`, provision and start the demo, write a database marker
   and securely save the matching dev inputs outside `build/`. Simulate
   loss by moving `build/` aside on the same filesystem. Run `up` directly
   and record the result. Test `demo-credentials.sh` independently.
   Its own database preflight can fail before `up`. Separately use a
   database-free fixture with an omitted or renamed pod and retained
   host port. Record actual outcomes without claiming the offline cause.
3. On the implementation repeat with fresh fixtures. Snapshot before and
   after **each** refused prepare/up. Compare stable pod/container IDs,
   status, start times, networks, volume and Secret identities and private
   file state. Exclude elapsed-time strings. Verify `down` without the file
   (D4). After confirmed recovery restore original inputs before any
   reprovisioning, verify database authentication and read the marker.
4. For 100.2 also test removal, rename, changed product and a colliding
   foreign pod. After refusal confirm the previous file is unchanged.
   In the verified original fixture perform down before switching, then
   retry up. Verify the foreign fixture is untouched by the refusal.

Use focused DEV cases plus the existing normal and renamed runs. Expand
to a full matrix if shared production paths change.

### Relationship to item 55

Item 55 plans explicit confirmed reset and retryable cleanup. Share
readers and inspection evidence where useful. Item 55 must establish
ownership independently before deletion. A startup conflict never
authorizes cleanup. No new inventory or dependency on reset in item 100.

### Documentation

Add a short "Recovering from a deleted build directory" under "Run locally".
Distinguish generated outputs, original private inputs and backed-up
credentials. Explain down before changing names, inspection with
`podman pod ps` and `podman ps -a --pod`, recovery from the correct
checkout and the limits of a missing or stale file. Preserve data with
its original credentials (items 3 and 7). Separate teardown from recovery
and future reset (55). Do not advertise an unimplemented command.
Update the review guide contract after implementation.

The reported offline wrapper may pull images before `dev/dev.sh up`.
This proposal protects prepare and startup, not earlier local operations.
No new CLI or change to uninspected offline scripts is proposed.

### Estimate

Planning estimate pending the probes. Allow about 80–120 Python lines
for 100.1 if existing readers suffice. Budget another 30–60 for 100.2,
plus the small D4 shell change, updates to existing stubs, about 15–20
focused test methods with parameterized cases, harness work and docs.
Reassess if a second inspection is required. The main regression risks
are preflight ordering, shared demo provisioning and unsafe recovery advice.

### Decisions for the product owner

Decided on 2026-12-17: the recommended options, see
[Item 100 decisions](#item-100-decisions-product-owner-2026-12-17).

- **D1:** refuse detected conflicts before writes (recommended) or warn.
- **D2:** together if the probe confirms a simple common query, otherwise
  100.1 first with its limits documented.
- **D3:** refuse a live pod whose name is in the new documents but not in the
  usable old list, on any network (recommended). A collision is sufficient
  to refuse. It does not identify an owner; the accepted cost is a refusal
  for a leftover of this checkout, resolved by inspection and deliberate
  removal.
- **D4:** give a short recovery message for missing YAML on down (recommended).
- **D5:** consider credential location separately. Moving credentials is
  outside item 100 and affects demo setup, the harness and item 55.
- **D6:** omit `podman pod rm -f` from the diagnostic (recommended).
  It forcibly removes containers and a name can belong to another checkout.
  Explain inspection and confirmed recovery in the README.

## 99. Component version and image declarations in one `component.yaml`

Status: **implemented; product and harness tests pass, lab verification
pending** (2026-12-17). Decided by the product owner 2026-12-17; code map
against `main` at `feeaedd`, the merge of item 97. Independent review
of `4ebfd3d` completed before implementation. Implemented in
`render.component_declarations`, `render.component_version`,
`render.resolve_images` and `catalog.load_catalog`; the demo, the fixtures and
the acceptance harness declare `version` in `component.yaml`. Not yet run: the
full lab matrix and the DEV release comparison against `feeaedd` described
below. This item replaces the parts of item
97's D1 and D2 that place the version in `components/<id>/VERSION` and limit
`component.yaml` to `images:`; everything else item 97 decided holds.
Labels: *exists* (code on `feeaedd`), *decided* (the product owner's
decisions below) and *proposed* (this analysis).

### Background and goal

Item 97 gave a component two optional source files for one concern:
`components/<id>/VERSION` (one version, or since 97.1 exactly one
`@@$NAME@@`) and `components/<id>/component.yaml` (97.2: only `images:`).
A developer may need both files to understand one image tag. The product
owner decided to declare a component's version and its own images together
in `component.yaml`, also for the intended offline use with MinVer.

Goal: fewer files and concepts for the developer and for the offline copy,
the same resolved versions, images, ranges and deliveries, and no more
product code than today.

### Decisions (product owner, 2026-12-17)

1. **One declarative file.** `components/<id>/component.yaml` has two
   optional top-level keys, `version` and `images`. The file is optional: a
   component has only `version`, only `images`, both, or no file.
2. **A fixed version** (GitHub demo):

   ```yaml
   version: '0.4.15'

   images:
     IDENTITY_IMAGE: demo-identity:@@COMPONENT_VERSION@@
   ```

3. **An external version** (offline copy):

   ```yaml
   version: '@@$APP1_VERSION@@'

   images:
     APP1_CLIENT_IMAGE: my-directory/app1-client:@@COMPONENT_VERSION@@
     APP1_BACKEND_IMAGE: my-directory/app1-backend:@@COMPONENT_VERSION@@
   ```

   MinVer stays a local integration of the offline copy: no dependency on
   MinVer, .NET or the organisation's build system here. No environment
   variable name is derived from a component ID.
4. **Only third-party images:** `version: '1.2.3'` and no `images`.
5. **Own images with their own versions:**

   ```yaml
   version: '1.3.0'

   images:
     WHOAMI_BACKEND_IMAGE: demo-whoami-backend:0.1.1
     WHOAMI_FRONTEND_IMAGE: demo-whoami-frontend:0.1.0
   ```

   The example versions are illustrative; the demo keeps its current
   versions.
6. **`components/<id>/VERSION` is removed as a version source**: no
   backward compatibility, no fallback to an old `VERSION`, no migration
   code, no detection of the old format, no parallel way to declare a
   component version. The demo components are converted. This concerns the
   components' source files only: `tools/VERSION`, the release's root
   `VERSION` and `<component>_version.txt` keep their current function.

Contracts that hold (decided): `--version <component>=<version>` has the
highest priority in an RPM build, and with it no external version variable
needs to be set; dev needs a component's version only where it is used; a
production build needs only the versions of the built components and their
direct dependencies; an unused external version variable is never read; the
version grammar and ordering stay; `@@COMPONENT_VERSION@@` stays usable
directly in manifests and in declarations; `<NAME>_OVERRIDE` works as in
item 97; `config/images.yaml` keeps its role; no recursive substitution; no
value in the resolver's messages; build numbers, content identity, RPM
publication and partial builds are unchanged; production deliveries hold
resolved images and versions and never `component.yaml`; Python 3.6.

### What exists (`feeaedd`)

Product code:

| Concern | Where | Behaviour |
| --- | --- | --- |
| Version reader | `render.component_version(component)` | The only reader of `components/<id>/VERSION`: refuses a link, a missing file, a non-regular file, unreadable or non-UTF-8 content; accepts one `common.VERSION`, or the whole file as one `@@$NAME@@` (97.1), read with `templates.environment_name` and `templates.environment_value`, the value checked with `common.VERSION`; never shows content or value (about 35 lines) |
| Its callers | `render.resolve_images` (`effective_version`, only for `@@COMPONENT_VERSION@@`, in a manifest or in a used declaration without an override); `catalog.source_descriptors` (only for built components and direct dependencies without `--version`) | Each wraps the error with its own fix: "or use an explicit image tag" and "or give ./build-bundle.sh --version" |
| Declarations reader | `render.image_declarations(component)` | Refuses a linked `component.yaml`; missing means `{}`; reads with `render.config_layer` (invalid YAML, duplicate keys and a non-mapping, also an empty file, refused without values); any key but `images` refused; `images` a nonempty map of valid, non-reserved names to nonempty text using only `@@COMPONENT_VERSION@@` |
| Its callers | `catalog.load_catalog` (every listed component's structure and that a name has one owner, each time the catalog is loaded, also in partial builds and with `--version`); `render.resolve_images` (once per manifest) | The file is read again for each manifest; it is small |
| Build | `bundle.build` → `catalog.source_descriptors(ROOT, versions, selected)` → `bundle.manifest_images(versions=...)` per built component → `bundle.build_release` | The descriptor's version enters ranges, the release name, the RPM, the release `VERSION` and `<component>_version.txt`; the release copies an allowlist, so neither component source file is shipped |
| Text naming the file | `bundle.py` module docstring, `resolved_manifests`, `build` docstrings and `--version` help ("instead of its VERSION file"); `render.load_manifest` docstring; `catalog.source_descriptors` docstring; `config/images.yaml` comment | Wording only |

No other product reader: `dev/`, `scripts/`, `tools/`, `quadlet/`,
`deploy.sh` and `build-bundle.sh` never read a component `VERSION`
(`rpms.py` reads `tools/VERSION`, `tools/host.py` and `tools/admin.py`
check RPM metadata). `deploy.dev_settings` calls `catalog.load_catalog`.
A release has neither component source file.

Demo: `VERSION` in all six components (app1 0.4.13, app2 0.4.13, app3
0.1.3, help 0.4.13, identity 0.4.15, platform 0.4.14); `component.yaml` in
identity (`IDENTITY_IMAGE`) and app3 (two whoami images). Only Identity's
comment names `VERSION`.

Tests and harness that create, read, change or remove a component `VERSION`:

| Place | Use |
| --- | --- |
| `tests/helpers/` `bundle_fixture.py`, `component_fixture.py`, `image_fixture.py`, `product_fixture.py` | Write `VERSION` for fixture components |
| `tests/helpers/catalog_fixture.py`, `tests/demo_tests/demo_fixture.py` | Read `VERSION` for expected descriptors |
| `tests/fixtures/catalog/components/*/VERSION`, `tests/platform_tests/test_suite_layout.py` | Five tracked files, each `1.0.0`, copied by `tests/run.py` for `--export` and `--isolate` and required by the layout test |
| `tests/platform_tests/test_dev_versions.py` (14 tests) | Items 89, 95.2 and 97.1: missing, invalid, linked and unused `VERSION`; the `@@$NAME@@` form |
| `tests/platform_tests/test_catalog.py` | `source_descriptors` with and without `VERSION`; link, missing, invalid, non-UTF-8 |
| `tests/platform_tests/test_component_images.py` (23 tests) | 97.2 declarations; `VERSION` for `@@COMPONENT_VERSION@@`; the release's `VERSION` |
| About 25 other product and demo test modules (`test_image_variables.py`, `test_components.py`, `test_bundle.py`, `test_identity.py`, `test_wrappers.py`, `test_retry.py`, `test_platform.py`, `test_images.py`, `test_database.py`, `test_config_demo.py`, `test_seed_db.py`, ...) | Write or read `VERSION` as fixture data, or the release's root `VERSION` (unchanged) |
| `acceptance/renamed_product.py` (`generate`) | Copies `VERSION` and, if present, `component.yaml` |
| `acceptance/seed_upgrade.py` | Writes app1's `VERSION` and requires exactly that file and the SQL to change |
| `acceptance/remote.sh` | `clone` (`cat components/app1/VERSION`); `versionless-generate`, `-dev-up`, `-refusal`, `-version-variable` (items 90, 97.1: delete every `VERSION`, read help's and Identity's first, write help's `@@$LAB_HELP_VERSION@@`); `renamed-registrations-dropped` (raises inventory's patch); `bundle` (Identity's and app1's version); `rpms` (help's and platform's version) |
| `acceptance/acceptance.py`, `acceptance/manual_run.py` | Read app1's, platform's and help's `VERSION` for expected names |
| `acceptance/environment_update_test.py`, `init_secret_test.py`, `registry_test.py` | Write `VERSION` for their fixtures |
| `acceptance/test_versionless.py` (22 tests), `test_renamed.py`, `test_components.py`, `test_manual_run.py` | Harness tests of the above |

The Identity, Help and App3 upgrade builders in `remote.sh` pass
`versions={kind: version}` (`--version`) and never touch `VERSION`; the App1
upgrade goes through `seed_upgrade.py`.

Documentation naming a component `VERSION`: `docs/COMPONENTS.md` (versions
and upgrades, the dependency range paragraph, the `COMPONENT_VERSION` row,
the environment variables table, image versions, the `component.yaml`
section, converting a service, the external image example), `README.md`
(demo versions, images, build), `ARCHITECTURE.md` (build path),
`acceptance/README.md` (versionless steps, demo versions),
`docs/REVIEW_GUIDE.md` (the component versions and image references
contracts, the item 89 known gap), `tests/README.md` (platform export).
Also update stale comments and messages in `acceptance.py`, `remote.sh`,
`test_acceptance.py`, `test_identity.py` and `test_release_builders.py`.

### Proposed implementation

One reader for one file, the version resolved where it is used.

- Rename `render.image_declarations(component)` to
  `render.component_declarations(component)` to reflect both keys.
  `common.component_file` already means a path under `files/`. Keep the
  link check, return `{}` for an absent file, and reject a non-regular
  file before opening it. `config_layer` handles YAML and UTF-8 errors
  but opens the path without a regular-file check.
- Accept a nonempty mapping with only `version` and/or `images`. Keep
  every existing check for a present `images` key. Return the mapping
  without interpreting `version`. Both `catalog.load_catalog` (image
  ownership) and `render.resolve_images` use `.get("images", {})` on
  that mapping. Iterating the top-level keys would treat `version` and
  `images` as image names.
- `render.component_version` checks the mapping's `version` only on
  demand. Distinguish an absent key from a present null. Keep the
  `common.VERSION` and `templates` checks of 97.1. Use the mapping
  already read by `resolve_images` for dev, including repeated references
  in a manifest. For builds, `catalog.source_descriptors` reads the
  mapping through the same reader for the versions it needs to resolve.
  Keep the override and explicit build version checks ahead of lookup.
  Both callers' messages name the `version` key and `component.yaml`.
- Keep the existing component selection and dependency range rules.
- `bundle.build_release` is unchanged: its allowlist already leaves
  `component.yaml` out, and the release root `VERSION` and
  `<component>_version.txt` are written from the descriptor as today.
- No new module, setting, command-line option, configuration layer or
  compatibility path. A leftover `components/<id>/VERSION` is ignored like
  any other file the product does not read (decision 6: no detection of the
  old format).

Catalog validation and "read only where used" (a conflict, resolved here):
the whole catalog's `component.yaml` files are parsed whenever the catalog
loads (97.2), so moving the version into that file means an unused
component's file is read. The proposed rule keeps both contracts:

- **Everywhere** (`load_catalog`): a present file must be regular,
  not a link, and load through `config_layer` as a nonempty mapping
  without duplicate keys. Only `version` and `images` are allowed.
  Check the `images` structure as in 97.2.
- **Where used** (`component_version`): everything about `version`, its
  type, its form and its variable.

This preserves 89 D1 and 95.2 for a value in a loadable mapping. It
cannot preserve ignoring an unusable file. For example, an unquoted
`@@$NAME@@` or a YAML constructor failure prevents loading the whole
file, even with `--version`. A quoted invalid version or a parsed list
is ignored when unused. An explicit build version skips the key and
its environment lookup.
Considered and not proposed: checking the version's form (grammar or one
`@@$NAME@@`, without reading the variable) in `load_catalog`. It is no
simpler, and it would refuse an invalid but unused version in dev, in
partial builds and with `--version`, reversing item 89 D1 and 95.2's rule.

Demo conversion (resolved results unchanged):

| Component | `component.yaml` after |
| --- | --- |
| app1, app2, help | `version: '0.4.13'` (new file) |
| platform | `version: '0.4.14'` (new file) |
| identity | `version: '0.4.15'` added to `IDENTITY_IMAGE` |
| app3 | `version: '0.1.3'` added to the two whoami images |

Delete all six demo `VERSION` files. Update the comments in Identity's
`component.yaml` and `config/images.yaml`.

### Validation

Catalog checks apply to source validate, prepare, dev up, image helpers
and component builds, including partial builds. `--tools` calls
`product_name` without loading the component catalog. The same file
checks apply when a manifest is read directly. "Where used" means a
source image needs `@@COMPONENT_VERSION@@` directly or in a used,
non-overridden declaration, or a build needs the component or a direct
dependency without an explicit version for it.

| Case | Behaviour | Checked |
| --- | --- | --- |
| No `component.yaml` | No version or declarations. Literal images and shared image variables still work. A local declaration reference remains unknown. Supply `--version` if the build needs this version | Where used |
| Only `version` | No declarations | `version` where used |
| Only `images` | Declarations as in 97.2; no version (versionless dev, item 90) | `load_catalog` |
| Both keys | Both | `load_catalog` for `images`; `version` where used |
| Empty or comment-only file | Refused: "must contain KEY: value pairs" (`config_layer`, as today) | `load_catalog` |
| Empty mapping `{}` | Refused: declares neither `version` nor `images`; delete the file | `load_catalog` |
| Unknown key, such as `versions` or `VERSION` | Refused naming the key; the file holds only `version` and `images` | `load_catalog` |
| Link (also dangling), directory or other non-regular file, unreadable or non-UTF-8 file | Refused with path and reason, before opening a link or special file | `load_catalog` |
| Duplicate key, YAML parse or construction failure, top level not a mapping | Refused with path, line when available, no value (`config_layer`) | `load_catalog` |
| `images` empty or not a map, invalid or reserved name, empty or non-text value, disallowed placeholder or escape, name declared by two components | Refused as in 97.2 | `load_catalog` |
| Image name also in `config/images.yaml` or the component's settings | Refused as in 97.2 | Per manifest |
| Invalid relative image or override | Check the selected value as in 97.2 | When the declaration is used |
| `version` missing where needed | Dev: refused naming manifest, container, component, `component.yaml` and the fix (a version, or an explicit image tag). Build: refused naming the component, `component.yaml` and `--version <component>=<version>` before any pull or release assembly | Where used |
| `version` not text (number, boolean, list, mapping, null) | Refused with "quote it, such as '1.2.3'" | Where used |
| Empty or invalid text (`''`, `'1.2'`, `'01.2.3'`, `'1.2.3-RC1'`) | Refused: "does not hold one valid version", value not shown | Where used |
| `version: '@@$NAME@@'`, variable unset | Refused: "environment variable NAME is not set; export it", naming `component.yaml` | Where used |
| Same, variable contains `@@` | Existing `environment_value` refusal ("contains @@"), no substitution | Where used |
| Same, variable empty or otherwise invalid | Refused: "environment variable NAME does not hold one valid version", no fallback or value shown | Where used |
| Invalid variable name (`@@$1X@@`), `1.2.@@$PATCH@@`, two references, `@@NAME@@`, `@@COMPONENT_VERSION@@`, `@@@@` | Refused, as in 97.1 today | Where used |
| A version nothing uses (dev without `@@COMPONENT_VERSION@@`; a partial build that neither builds the component nor depends on it directly) | Never interpreted: an invalid value is not refused and its variable is not read | — |
| Valid `--version c=1.2.3` for a built component or direct dependency, invalid declared value or unset variable | Use 1.2.3 without interpreting the key or reading its variable. File and image structure checks still apply | Build |
| `--version` repeated for one component, invalid or for an unknown component | Refused as today, even for an unselected component. A valid option for a known unrelated component is accepted | CLI for duplicates, `source_descriptors` for names and versions |
| Valid overrides for all declarations using the version, no direct use | Dev needs no version. A component build still needs its descriptor version and direct dependency versions | Dev and build |
| A leftover `components/<id>/VERSION` | Ignored; the documentation says it is no longer read | — |

### Consequences

- **Dev, validate, prepare, image helpers:** for converted inputs, keep
  the same results. Versionless dev (items 89 and 90) stays possible
  with image declarations.
- **Builds:** for the same inputs, keep versions, ranges, descriptors,
  resolved manifests, `images.txt`, release and RPM names, root `VERSION`
  and the first line of `<component>_version.txt`. The second line is the
  build time. Both `deployment/` and `README.md` ship and change the
  content record (`rpms.bundle_content`). Publishing changed content to
  the same `dist/rpm/` requires a new build number for the same version.
- **Production:** no change to the target workflow. Neither component
  source file ships. The informational release root `VERSION` remains.
- **Partial builds and `--version`:** the same selection, subject to
  the shared file checks above.
- **Messages:** "components/<id>/VERSION is missing" and similar become
  messages naming `components/<id>/component.yaml` and its `version`. These
  texts are read by `remote.sh` (`versionless-refusal`,
  `versionless-version-variable`) and the product tests, which change with
  them.
- **Offline copy (expected, scripts not inspected):** a reference such
  as `@@$APP1_VERSION@@` moves to `version: '@@$APP1_VERSION@@'`. MinVer
  can keep exporting the same variable. Any local script that discovers
  variables by reading `VERSION` must change. No local changes to the
  general deployment code are expected.
- **Item 97's text** records what was implemented; its `VERSION` reference
  form (97.1) and the images-only restriction (97.2, D2) are superseded
  here when this item is implemented.

### Acceptance criteria

| # | Case | Expected | Level |
| --- | --- | --- | --- |
| 1 | Every validation case | Refuse before persistent dev writes, pulls, release assembly or publication. Keep the existing cleanup of `dist/delivery/` at build start. Resolver errors never show the declared version text or exported value | Product tests |
| 2 | No product code reads `components/<id>/VERSION` | Search `deployment/`, `bundle.py`, `rpms.py`, `dev/`, `scripts/`, `tools/`, `quadlet/` and both wrappers. A valid leftover file cannot supply a missing version or override a declared version | Product test and review |
| 3 | Demo resolution unchanged | Each demo component's effective version, resolved images and dependency ranges equal a fixed expected table of today's values | Demo product test |
| 4 | Release content unchanged in meaning | Compare each component RPM's `bundle.yaml`, resolved manifests, `images/images.txt`, root `VERSION` and first line of `<component>_version.txt` as described below. Neither component source file ships | Lab comparison (DEV) and `test_rpms.py` |
| 5 | External version | Unset or invalid refused when needed, valid value used in image tags and ranges, explicit build version skips the lookup | Product tests for all cases, lab for dev lookup and refusal |
| 6 | Versionless dev with declarations | The copy runs dev with no top-level `version` in any component declaration file and with Identity's and app3's images retained | Harness test and lab (`03-versionless-*`) |
| 7 | Upgrades | App1 (via `seed_upgrade.py`), Help and Identity upgrades build and install as before | Lab matrix |
| 8 | Renamed product | Same results with hyphenated IDs. Copy `component.yaml` unchanged when present, drop the `VERSION` copy and preserve all other component inputs | Harness (`test_renamed`) and lab renamed |
| 9 | Existing coverage | Every existing test of items 87–90, 95 and 97 keeps its case, rewritten for `component.yaml`; none is dropped without a replacement | Product and harness tests |
| 10 | Documentation | No text tells a developer to write a component `VERSION`; the review guide's contracts and the item 89 known gap describe the new file | Review |

### Test and lab plan

Product tests:

- Convert the five tracked catalog fixtures and the layout assertion.
  Run `python3 -B tests/run.py platform --isolate` as well as the full
  product and harness suites. Update fixture writers and expected
  descriptors, including `demo_fixture.py`. Changing a version must
  preserve any `images` in the same file, and vice versa.
- `test_dev_versions.py` and `test_catalog.py`: distinguish missing,
  null, empty and invalid versions. Ignore invalid values and unset
  references when unused in dev, unrelated to a partial build or
  replaced by `--version` (including a direct dependency). Exercise
  an invalid export containing `@@` and a leftover `VERSION`.
- Replace both old link success cases (unused in dev and dangling
  with `--version`) with refusal for a linked `component.yaml` and
  success for an ignored legacy link. Check non-UTF-8, duplicate keys
  and non-regular files as file errors even with an explicit version.
  Adapt `test_image_variables.py` and the image helper tests too.
- `test_component_images.py`: empty mapping, unknown key with `version`,
  both keys, a declaration's `@@COMPONENT_VERSION@@` from the `version` key.
  An override can remove the last dev use. A direct reference still
  needs a version, as does a build even with every image overridden.
- Demo test (criterion 3) next to `tests/demo_tests/test_bundle_demo.py`.
- Fixture components use other names than the demo's (review guide
  section 2).

Harness:

- On DEV, one short `remote.sh` helper reads a fixed demo version with
  Python and PyYAML for `clone`, `bundle`, `rpms`, `versionless-generate`
  and the inventory RPM name. Keep expected values independent of the
  product resolver. In `renamed-registrations-dropped` update inventory's
  patch in the existing Python block. Update the stub in `test_renamed.py`.
- `versionless-generate` saves the original Help and Identity versions,
  removes each top-level `version` and deletes only files left empty.
  Substitute the saved tags in Help's manifest and Identity's declaration.
  Preserve both app3 declarations. Fail if `@@COMPONENT_VERSION@@`
  remains in any manifest or declaration.
- `versionless-dev-up` checks for a remaining `version` key before startup.
  `versionless-refusal` restores Help's reference with no version and
  checks the missing-version message. Only `versionless-version-variable`
  writes Help's `component.yaml` with `version: '@@$LAB_HELP_VERSION@@'`.
  Check unset, invalid and valid exports, then restore the copy even on
  failure. Keep the running-image checks and the Identity override step.
- `seed_upgrade.py` changes only app1's `version` and reference SQL in
  its isolated checkout. `renamed_product.generate` drops its `VERSION`
  copy. Convert the three acceptance fixture builders.
- Keep the controller standard-library only (`acceptance/README.md`).
  `acceptance.py` and `manual_run.py` only need the demo's fixed versions
  for app1, platform and help. A single strict check of the demo's
  quoted top-level version line suffices. Fail clearly on a mismatch
  and test agreement with parsed demo YAML in the harness suite.
- Adapt `test_versionless.py`, `test_renamed.py`, `test_components.py` and
  `test_manual_run.py`, including negative cases and cleanup checks.

Before the matrix, on DEV with the demo images available, build all six
components in separate clean checkouts of `feeaedd` and the change, each
with its own fresh `dist/`. Use the same `--build`, `--git-hash`, image
inputs and no overrides. Extract the release RPMs separately with
`rpm2cpio` and `cpio` and compare the file sets and contents in criterion
4 by component, including dependency ranges. Record differences and
results with the matrix. Do not compare raw RPMs or content hashes for
equality.

Lab: one complete matrix on one clean implementation commit, with the
ten commands of [RESULTS](acceptance/RESULTS.md#product-matrix).
Specifically check the normal scenario’s
`03-versionless-*` steps (including the external variable and the image
override), the App1, Help and Identity upgrades, the renamed scenario's
`inventory` rebuild, and the `rpms` reuse step. Until the matrix is
CLEAN PASS, the change counts as verified by product and harness tests
only. Lint as usual: ruff, ruff format, pyright, vermin (3.6) and
ShellCheck, compared with `main`.

### Estimate

| Part | Change |
| --- | --- |
| Product code (`render.py`, `catalog.py`, `bundle.py`) | Roughly 10–15 old reader lines removed and 15–25 lines added or changed for the two keys, file checks, lookup and callers. Expect roughly flat size, plus docstrings and `--version` help |
| Demo | 6 `VERSION` files removed, 4 `component.yaml` added, 2 extended; one comment in `config/images.yaml` |
| Product tests | About 30 modules and five tracked fixture files, mainly fixture changes and validation cases |
| Harness | `remote.sh`, `seed_upgrade.py`, `renamed_product.py`, the two controller readers, three fixture builders and their tests |
| Documentation | `docs/COMPONENTS.md`, `README.md`, `ARCHITECTURE.md`, `acceptance/README.md`, `tests/README.md`, `docs/REVIEW_GUIDE.md` and item 97's status |

Simpler afterwards: one optional file per component instead of two, one
reader instead of two, one rule ("`component.yaml` declares the component's
version and own images"). The reader checks file structure and the
version resolver checks only a requested value. No new file type,
command-line option or configuration layer.

### Open questions

None blocking. Checking unused version values in the catalog would
change item 89 D1 and would need a new product owner decision.

## 98. Check composed image references and manifest keys before a build

Status: **open** (found in the review of item 97.2, 2026-12-16; both
behaviours predate 97.2 and are reproduced on `d22596c`).

- **Composed references.** `render.resolve_images` checks a resolved image
  only for `@@`, whitespace, a URL scheme and `render.qualified` (a registry
  host, then `/`). A registry variable ending in `/`, such as
  `REGISTRY: registry.example.no/docker/` with
  `'@@REGISTRY@@/@@WEB_IMAGE@@'`, gives `registry.example.no/docker//team/web:1.4.0`,
  which validate, prepare and a build accept; Podman refuses it only at
  pull or start, possibly after earlier components were pulled.
- **Placeholders in keys.** `render.placeholder_names` reads values, not
  keys, and `render.check_key` runs only when a manifest is rendered. A
  ConfigMap key `'@@WEB_IMAGE@@': example` is refused by validate and
  prepare, but `./build-bundle.sh` ships it unchanged.
- Scope when picked up: decide how far a composed reference is checked (one
  shared check for the whole reference, not a general parser), and whether
  a build runs the manifest key checks before any pull. Product tests for
  both cases; no lab step is needed unless the decision changes a dev or
  install path.

## 97. Declarative component images and external component versions

Status: **implemented, lab-verified and merged** (`feeaedd`, 2026-12-16).
Item 99 (implemented 2026-12-17, lab pending) replaces the `VERSION` file
as the version source, including 97.1's `@@$NAME@@` form, with a `version`
key in `component.yaml`, and lifts 97.2's images-only restriction; the text
below describes the code at `feeaedd`, and `render.image_declarations` is now
`render.component_declarations` (requested by the
product owner, 2026-12-16; code map against `main` at `74505e9`; the product
owner accepted the recommendations D1, D3, D4 and D5 and confirmed the
single-image override (D2) the same day). 97.1 is implemented in
`render.component_version`, 97.2 in `render.image_declarations`,
`render.resolve_images`, `catalog.load_catalog` and `bundle.build_release`,
with the demo's identity and app3 declaring their images. Both have product
and harness tests; the full matrix on `9a8d241` (2026-12-16, ten runs CLEAN
PASS) includes the normal scenario's `03-versionless-version-variable` and
`03-versionless-image-override` steps
([RESULTS](acceptance/RESULTS.md#backlog-97-in-normal-9a8d241)). Labels below: *exists*
(in the code on `74505e9`), *decided* (the product owner's requirements and
the decisions at the end) and *proposed* (this analysis, accepted with
those decisions).

### Need

The offline copy of this project (background in
[item 95](#95-simplify-version-reporting-independent-component-builds-and-rpm-only-delivery))
declares each component's images in a Bash file,
`components/<id>/component.env`:

```bash
COMPONENT_VERSION=$(component_version "${APP1_VERSION:-}") || return 1
export APP1_CLIENT_IMAGE="${APP1_CLIENT_IMAGE_OVERRIDE:-my-directory/app1-client:$COMPONENT_VERSION}"
export APP1_BACKEND_IMAGE="${APP1_BACKEND_IMAGE_OVERRIDE:-my-directory/app1-backend:$COMPONENT_VERSION}"
```

`component_version` returns an explicit version or runs MinVer
(`dotnet minver -m 0.3 -v w -t "<component>-" -i`), and the manifests read
the exported names with `@@$APP1_CLIENT_IMAGE@@` (item 86). Local scripts
(`load-environment.sh`, `bundle-component.sh`, `build-installation.sh`,
`dev.sh`) source these files; they are not in this repository and were not
read for this analysis. A review of the offline change proposed
`component.yaml` instead, so that image and version configuration is
declarative YAML like the rest of a component and the Bash logic is not
repeated per component.

### Requirements (decided, product owner 2026-12-16)

1. A `component.yaml` may be part of this repository; it is optional.
2. `components/<id>/VERSION` stays optional (item 89 unchanged).
3. MinVer stays a local integration of the offline copy: no dependency on
   MinVer, .NET or the organisation's build system here.
4. Prebuilt images of external suppliers, components built one at a time,
   components with only third-party images, version overrides and overrides
   of single images all stay possible; registry addresses are kept in one
   place.
5. Items 88, 89 and 95 hold; the general deployment code moves to the
   offline copy without local code changes.
6. Goal: one simpler configuration model with as little new code and as few
   mechanisms as possible.

### What exists (`74505e9`)

| Concern | Where | Behaviour |
| --- | --- | --- |
| Image variables | `render.image_variables`, `IMAGE_NAME`, `IMAGE_RESERVED` | `config/images.yaml`, optional flat map; names `[A-Z][A-Z0-9_]*`, reserved names and nonempty text checked; read with `render.load_yaml` (an item 94 case) |
| One value | `render.image_value` | A value's `@@$NAME@@` resolved once, only when an image uses it (95.2) |
| Resolution | `render.load_manifest` → `resolve_images` | Only `image` of `containers`/`initContainers`; one pass of `templates.substitute`; `@@NAME@@`, `@@$NAME@@`, `@@COMPONENT_VERSION@@`; an inserted value with `@@` refused (item 87); variable/setting collision, variables outside images, whitespace, URL scheme and unqualified results refused, showing the image as written |
| Component version | `render.component_version` | The only reader of `components/<id>/VERSION`: regular file, one `common.VERSION`, content never shown |
| Effective version | `catalog.source_descriptors(root, versions, selected)`; `bundle.resolved_manifests` | Build: `--version` (any catalog component checked), else `VERSION`, for built components and direct dependencies only. Dev: `VERSION`, only for `@@COMPONENT_VERSION@@` |
| `--version` | `bundle.version_option`, `bundle.main` | `<component>=<version>`, once per component |
| Environment | `templates.environment_value` (item 86) | Reads only referenced names; missing is refused with "export it"; empty is empty text; values never shown |
| YAML mapping reader | `render.config_layer` | Duplicate keys and any reading failure reported without values; refuses a non-mapping (also an empty file) |
| Images of a build | `bundle.manifest_images`, `bundle.build` | Each built component's images checked alone before any pull or output; a component without images is refused (`find_images`: "No images found") |
| Release content | `bundle.build_release` | Copies an allowlist (`config.defaults.yaml`, `route.conf`, `client.yaml`, `files`) and the resolved manifests; `VERSION` and any other component file stay out |
| Dev and helpers | `dev/dev.sh` → `./deploy.sh prepare`; `dev/pull-images.sh`, `dev/build-images.sh` → `bundle.manifest_images` | Every reader resolves through `load_manifest`; no Bash change is needed for a new rule there |
| Renamed product | `acceptance/renamed_product.py` (`generate`) | Copies `VERSION`, `files` and manifests per component explicitly: a new component file needs a line there |

Finding: the four cases of the request already work without a new file.

| Case | Today, no `component.yaml` |
| --- | --- |
| A: own images following the component | `image: '@@DOCKER_REGISTRY_INTERNAL@@/my-directory/app1-client:@@COMPONENT_VERSION@@'` (demo: `help`, `identity`) |
| B: own images with their own versions | Literal tags or `config/images.yaml` variables (demo: `app3`) |
| C: third-party images only | `config/images.yaml` variables (demo: `platform`) |
| D: both | Both in one component (demo: `identity`) |

The gaps are therefore:

- **G1, an external version in dev.** `@@COMPONENT_VERSION@@` in dev needs a
  `VERSION` file; the offline copy has none (MinVer). A build already takes
  `--version`, so `platform` without `VERSION` gets an external version at
  RPM build today (`--version platform=<v>`).
- **G2, an optional override of one image.** `@@$NAME@@` makes a variable
  required; there is no default when it is unset, and no other source may
  fill an image (item 63).

### Alternatives

| | 1: offline only | 2: `component.yaml` as proposed | 3: `config/images.yaml` extended | **R: recommended** |
| --- | --- | --- | --- | --- |
| Summary | No change here; offline converts YAML to exports itself | Optional file with named image declarations, `@@COMPONENT_VERSION@@` in them, `<NAME>_OVERRIDE`, version from `<ID>_VERSION` | `@@COMPONENT_VERSION@@` allowed in values, `<NAME>_OVERRIDE` | 97.1 below; 97.2 (a narrow `component.yaml`) for G2 (confirmed, D2) |
| Files a developer reads for one image | manifest + offline YAML + offline script | manifest, `component.yaml`, `config/images.yaml` | manifest, `config/images.yaml` | 97.1: manifest (+ `config/images.yaml` for registries); 97.2 adds `component.yaml` only for named images |
| Places per value | Duplicated in local tooling | One | One, but component-owned names in a shared file | One |
| New code here | None | Most: reader, scope, second variable source, two version sources | Small, but `@@COMPONENT_VERSION@@` in a shared value means the version of whichever component uses it | 97.1: about 25 lines; 97.2: about 100–150 |
| Validation and lookup | Unchanged here; a second, untested parser offline | Two namespaces, a version priority layer, derived environment names | One namespace, ambiguous version meaning | One namespace per component, no recursion, only referenced variables |
| Testable here | No | Yes | Yes | Yes |
| Offline local code | Grows (a YAML reader) | Least | Little | Little (one MinVer loop) |
| Existing components | None | Optional | Global file grows | None for 97.1; demo moves for 97.2 |

Alternative 1 keeps a parallel mechanism outside the tests. Alternative 3 has
no new file, but puts names owned by one component in the shared file, and
`@@COMPONENT_VERSION@@` in a value shared by two components would silently
take each user's version. Alternative 2 as proposed mostly restates what a
manifest already says (cases A–D), and its version proposal reads
environment variables that no file names. That conflicts with item 86's rule
1: only referenced variables are read. **Assessment: `component.yaml` is
not needed for images or versions; it is justified only as the home of named
images that must be overridable one at a time (G2).**

### Recommended architecture

| File | Responsibility (proposed) |
| --- | --- |
| `bundles.yaml` | Product and components (unchanged) |
| `config/images.yaml` | Registry addresses, images shared by components, third-party versions (unchanged) |
| `components/<id>/VERSION` | Optional version: one version, or (new) exactly one `@@$NAME@@` |
| `components/<id>/component.yaml` | Optional (97.2): this component's named images, overridable one at a time |
| `components/<id>/config.defaults.yaml` | Install-time defaults (unchanged; never images) |
| `components/<id>/manifests/` | Where each image is used; registry from `config/images.yaml` |

#### 97.1 External component versions (decided, D1)

`VERSION` may hold exactly one `@@$NAME@@` instead of a version:

```text
# components/app1/VERSION
@@$APP1_VERSION@@
```

```bash
# Offline, local (MinVer stays outside this repository)
export APP1_VERSION=$(dotnet minver -m 0.3 -v w -t app1- -i)
./dev/dev.sh up            # or ./build-bundle.sh app1 --build 7
```

Rules, all in `render.component_version`, so dev, validate, prepare, pull,
build-images and the build agree:

| Case | Behaviour |
| --- | --- |
| Precedence | `--version` (build), else `VERSION` (its version, or its variable's value). No new layer: the file says where the version comes from |
| `--version` given | `VERSION` is not read; its variable need not be set (existing rule) |
| Variable unset | Refused only where the version is needed (dev `@@COMPONENT_VERSION@@`; build of the component or a direct dependent), with `templates.environment_value`'s "export it" message and the `VERSION` path |
| Empty or invalid value | Refused as "does not hold one valid version", naming `VERSION` and the variable, never the value; no fallback to another source |
| Other forms | `1.2.@@$PATCH@@`, two references, `@@NAME@@`, `@@COMPONENT_VERSION@@`, `@@@@` in `VERSION`: refused |
| Component IDs with `-` or a leading digit | Irrelevant: the developer names the variable |
| Unintended variables in build environments | Only the named variable is read |
| Effective version | Used for `@@COMPONENT_VERSION@@`, dependency ranges, descriptor, RPM, release `VERSION` and `<component>_version.txt` as today (the release `VERSION` holds the value, never the reference) |

The variant not chosen (D1): a derived name `<ID>_VERSION`
(`login-service` → `LOGIN_SERVICE_VERSION`; component IDs have no `_`, so
the mapping is unique) between `--version` and `VERSION`. Its costs: every
component's name is read whether or not a file refers to it, which breaks
item 86's rule 1. Common CI names such as `PLATFORM_VERSION` would be
picked up silently when valid. An ID starting with a digit gives a name a
shell cannot export. It adds a third source and a priority rule. An empty
variable would need a rule (empty means unset, or refused). It needs no
`VERSION` file, which the recommendation does need (one line).

#### 97.2 Named images and single-image overrides (decided, D2–D5)

```yaml
# components/app1/component.yaml
images:
  APP1_CLIENT_IMAGE: my-directory/app1-client:@@COMPONENT_VERSION@@
  APP1_BACKEND_IMAGE: my-directory/app1-backend:@@COMPONENT_VERSION@@
```

```yaml
# components/app1/manifests/60-app.yaml
image: '@@DOCKER_REGISTRY_INTERNAL@@/@@APP1_CLIENT_IMAGE@@'
image: '@@DOCKER_REGISTRY_INTERNAL@@/postgres:@@POSTGRES_VER@@'   # case D
```

```bash
APP1_CLIENT_IMAGE_OVERRIDE=my-directory/app1-client:dev ./dev/dev.sh up
```

- Format: one top-level key, `images`, a map of name to nonempty text. A
  value may use only `@@COMPONENT_VERSION@@`. Registries stay in the
  manifest, so a value never needs another variable. A declaration, after
  `@@COMPONENT_VERSION@@`, and an override are a relative reference
  `<path>:<tag>`: no registry (a first path part with `.` or `:`, or
  `localhost`, is refused, so `docker.io/team/app:1.2.3` cannot become
  `registry.example.no/docker.io/team/app:1.2.3`), a tag in the last part, no
  digest, no whitespace, `@@` or scheme. `render.qualified` checks only the
  composed result, so this is a check of its own, shared by declarations
  and overrides. A structured form
  (`{name, tag: component}`) was considered and rejected: it needs two forms
  for cases A and B.
- Lookup without recursion: an image field's `@@NAME@@` is a
  `config/images.yaml` variable or a declaration of the manifest's own
  component (disjoint sets). A used declaration is resolved first, once,
  with `templates.substitute` allowing only `@@COMPONENT_VERSION@@`. Its
  result is then inserted like any other value: an inserted value with `@@`
  is refused (item 87) and nothing is read twice. Unused declarations are
  never resolved, so they need no version (item 89).
- Override: if `<NAME>_OVERRIDE` is set, it replaces the declaration's text;
  the manifest's registry stays, so nothing is added twice. Only declared
  names are looked up. The value must pass the relative-reference check
  above. The usual reference checks then apply to the composed image,
  showing the image as written, never the value. A misspelt override is not
  detected, because the environment is not scanned (rule 1). Overrides act
  only on declarations (D3), in dev and builds alike, and the build names
  each one it used (D4).
- Reader: `render.config_layer` (duplicates and invalid YAML without values,
  so this reader is not an item 94 case). Two places, each file read once per
  check:
  - With the whole catalog's structure, each time `catalog.load_catalog`
    runs (validate, prepare, dev, image discovery and
    `catalog.source_descriptors` already call it; a build calls it more than
    once, as before 97.2): every `component.yaml`'s structure, names and
    uniqueness across components, no value resolved (95.2).
  - Per manifest (`render.load_manifest`, which knows only its component):
    its own component's declarations, their disjointness from
    `config/images.yaml` and its settings, and the values it uses.
- Release: not shipped (the `build_release` allowlist already leaves it
  out). Manifests and `images/images.txt` hold the same literal references;
  the content record covers the result, so an override that changes an image
  needs a new build (items 88 and 95).

Validation (97.2; 97.1's cases are above):

| Case | Behaviour |
| --- | --- |
| No `component.yaml` | No declarations; a component with only third-party images works |
| Empty or comment-only file | Refused ("must contain KEY: value pairs", as `config_layer` today); delete the file instead |
| Invalid YAML, duplicate keys | `config_layer`'s message with path and line, no value |
| Top-level key other than `images`, `images` not a map, value not nonempty text | Refused naming the file and key |
| Invalid name, reserved name (`IMAGE_RESERVED`) | Refused as for `config/images.yaml` |
| Name also in `config/images.yaml`, or a setting in the component's `config.defaults.yaml` | Refused: one name, one meaning |
| Same name in two components | Refused, because an override is one environment name for the whole catalog |
| `@@COMPONENT_VERSION@@` without a version | Refused as today, naming the declaration, the component and the fix |
| Other placeholder or `@@@@` in a value | Refused: only `@@COMPONENT_VERSION@@` is allowed |
| Declaration or override not a relative `<path>:<tag>` (a registry part, no tag, a digest, empty, `@@`, whitespace, scheme) | Refused, naming the declaration or the variable, not an exported value |
| Declaration no manifest uses | Allowed, never resolved (item 63: no unused-variable warning) |
| A declaration used outside an `image` field | Refused as for image variables today |
| Built component without images | Refused as today ("No images found") |

Order and boundaries (items 93 and 95): checked by `load_manifest`, so in
validate and prepare before anything is written, and in a build for each
built component before the first pull, release or RPM publication.

### Consequences

- Dev: no Bash change here; `dev/dev.sh`, `pull-images.sh` and
  `build-images.sh` resolve through `load_manifest`.
- Build: 97.1 reaches `catalog.source_descriptors` through
  `component_version`; partial builds still need only the built components'
  and their direct dependencies' versions, and other components' variables
  stay unread.
- Production: no change. Literal manifests; no `component.yaml`, `VERSION`
  reference, Git, MinVer, .NET or registry access on the target.
- Offline copy (expected; its scripts were not read): `component.env` goes
  (images move to manifests or `component.yaml`, the version to `VERSION`),
  and so does the `component_version` function. `load-environment.sh`
  shrinks to one loop exporting each `<ID>_VERSION` from MinVer.
  `bundle-component.sh` and `build-installation.sh` no longer pass
  `--version` or image variables and may reduce to that loop plus
  `./build-bundle.sh`. `dev.sh` reduces to that loop plus `./dev/dev.sh up`.

### Demo

97.1: the demo keeps literal `VERSION` files, so a plain dev run needs no
exports; the feature is shown in product tests and in the lab's versionless
copy. 97.2, with resolved images unchanged:

- `platform` stays without a file (case C).
- `identity` gets `IDENTITY_IMAGE: demo-identity:@@COMPONENT_VERSION@@` with
  PostgreSQL from `config/images.yaml` (cases A and D).
- `app3` declares both whoami images (case B), and `WHOAMI_BACKEND_VER`
  leaves `config/images.yaml`.
- `help` keeps its direct `@@COMPONENT_VERSION@@` reference (see D5).
- The shared TODO images and PostgreSQL stay in `config/images.yaml`: a
  declaration belongs to one component.

### Relation to other items

- 63: extended (a second source of image names, scoped to a component); its
  decisions hold (images only in image fields, literal references shipped,
  no unused warning).
- 86: reused for 97.1; rule 1 is the reason against derived names.
- 87: one pass, inserted values never read again.
- 88, 95: content identity, build numbers and partial builds are unchanged.
- 89, 90: versions only where used; versionless dev stays possible.
- 93: validation stays before writes.
- 94: `component.yaml` uses the sanitized reader; `config/images.yaml` and
  manifests remain 94's cases.
- 75: no new module; the change stays in `render.py`.

### Acceptance criteria

| # | Case | Expected | Level |
| --- | --- | --- | --- |
| 1 | `VERSION` = `@@$X@@`, `X=1.2.3`, dev with `@@COMPONENT_VERSION@@` | Image tagged `1.2.3` | Product test; lab |
| 2 | Same, `X` unset, empty or `1.2` | Refused before anything is written; no value shown | Product test; lab (unset) |
| 3 | Build with `--version c=2.0.0` and `X` unset | Built as 2.0.0; `X` never read | Product test |
| 4 | Partial build of one component whose dependency's `VERSION` uses an unset variable | Refused naming the dependency and `--version`; with it set, ranges use it | Product test |
| 5 | Two components, different versions in one run | Each image and descriptor has its own | Product test |
| 6 | Renamed product with hyphenated IDs | Same results | Harness (`test_renamed`); lab renamed |
| 7 | 97.2: cases A–D, with and without `component.yaml` | Resolved manifests and `images.txt` equal to today's for the demo | Product test; lab matrix |
| 8 | 97.2: an override for one image | Only that image changes, registry once; refused with a registry part (`docker.io/team/app:1.2.3`), without a tag, or otherwise invalid | Product test; lab (dev) |
| 9 | 97.2: every row of the validation table | As stated, before the first pull or publication | Product test |
| 10 | Items 87, 89, 90, 95 regressions | Existing product tests pass unchanged; the harness tests that assume the demo's manifest text are adapted in 97.2 with the same coverage (below) | Product and harness tests |
| 11 | RPM | No `component.yaml`; release `VERSION` holds the value | Product test (`test_rpms.py`) |

### Tests and lab

- Product tests next to the existing ones: `test_versions.py`,
  `test_dev_versions.py`, `test_image_variables.py`,
  `test_process_environment.py`, `test_template_escapes.py`,
  `test_rpms.py`, with fixtures that use other component names than the
  demo's.
- Harness:
  - 97.1: the versionless generator (`remote.sh` `versionless-generate`) and
    `test_versionless` gain help's `VERSION` with `@@$LAB_HELP_VERSION@@`
    (lab step below).
  - 97.2: `renamed_product.generate` copies `component.yaml`, and
    `test_renamed` covers it.
  - 97.2 moves demo image text out of the manifests, so harness assumptions
    on that text move with it, keeping their coverage:
    - `remote.sh` `versionless-generate` (lines 1497–1505 on `74505e9`)
      rewrites and greps `localhost/demo-identity:@@COMPONENT_VERSION@@` in
      Identity's manifest. Its check that the copy uses no
      `@@COMPONENT_VERSION@@` must also read `component.yaml`, or the copy
      fails without `VERSION`.
    - `test_versionless`: `test_the_product_resolves_both_image_forms_in_the_copy`
      (line 146) reads the generated Identity manifest, and
      `test_another_component_version_user_fails_the_generation`
      (lines 174–184) edits `demo-whoami-backend:` in app3's manifest.
    - A search of `acceptance/` for `demo-identity` and `demo-whoami` on
      `74505e9` found no other dependence on manifest text; the other hits
      check resolved or running images, which 97.2 leaves unchanged.
- Lab:
  - 97.1: extend the normal scenario's `03-versionless-*` copy, giving help
    `VERSION` = `@@$LAB_HELP_VERSION@@`, checking it unset (refused), then
    set (the running image).
  - 97.2: one dev step with an override, checking the running container's
    image.
  - Both parts change the resolver every scenario's build uses, so one full
    matrix runs after the last part (as for item 95). Earlier parts count as
    verified by product and harness tests only, until then.
- Lint as usual: ruff, ruff format, pyright, vermin and ShellCheck, compared
  with `main`.

### Order and estimate

1. **97.1** (independent; closes G1 and most of the offline Bash): about 25
   lines in `render.component_version`, 100 lines of tests, documentation
   (`docs/COMPONENTS.md` versions and environment tables, the review
   guide's version contract). Nothing removed here.
2. **97.2** (after 97.1): about 100–150 lines in `render.py`, 250–350
   lines of tests, two demo `component.yaml` files, about four manifest
   lines, one line fewer in `config/images.yaml`, one line in the renamed
   generator, documentation.
3. Lab: one full matrix after the last part done.

No separate documentation part: each part carries its own documentation and
the MinVer example (a shell snippet in `docs/COMPONENTS.md`, no script).
Total: this repository gets about 25–175 lines more product code. The
offline copy loses one Bash file per component and the version and override
logic. 97.1 alone is simpler overall; 97.2 adds a mechanism here to remove
one offline.

### Decisions (product owner, 2026-12-16)

- **D1, decided:** an external version is `@@$NAME@@` in `VERSION` (97.1);
  no derived `<ID>_VERSION`. Superseded in part by
  [item 99](#99-component-version-and-image-declarations-in-one-componentyaml):
  the version, also `@@$NAME@@`, moves to `component.yaml`'s `version`; no
  derived name still holds.
- **D2, decided:** a single-image override with a default is a current
  requirement here, so 97.2 and its optional `component.yaml` are done. Item 99
  lifts the restriction of that file to `images:`.
- **D3, decided:** overrides apply only to `component.yaml` declarations;
  `config/images.yaml` values keep `@@$NAME@@`.
- **D4, decided:** overrides follow the same rule in dev and in production
  builds; `./build-bundle.sh` names each override it used (a leftover export
  must be visible).
- **D5, decided:** `@@COMPONENT_VERSION@@` stays allowed directly in
  manifests, so a component with one own image needs no extra file; case A
  can be written two ways.

## 96. fapolicyd ld_so denials from subject cache slot collisions above PID `subj_cache_size`

Status: **mechanism confirmed on PROD with 1.4.5; in the same test 2.0.1 deferred
the competing events and denied nothing. Closed 2026-12-25: the product owner
accepts the remaining risk with 1.4.5.** Found in the
backlog 95 lab run `normal-fcd1680` (revision `fcd1680`, 2026-12-14). Not
caused by backlog 95: nothing in 95 changes process launches or healthchecks.

Oracle's `fapolicyd-2.0.1-1.el9` has the upstream change named below (package and
source read 2026-12-23, tested 2026-12-25); see [111](#111-fapolicyd-can-deny-a-user-manager-at-boot).

### Observation

Step `09-launch-audit-crash` failed on the only FANOTIFY/AVC event of the run:

```text
20:58:29.090 syscall=execve exit=EPERM pid=16988 comm=(podman) exe=/usr/lib/systemd/systemd
FANOTIFY resp=deny fan_info=5 subj_trust=unknown obj_trust=yes
Failed at step EXEC spawning /usr/bin/podman: Operation not permitted (203/EXEC)
```

- The signature is item 29's (`git show 0d18f54 2589710 6bd6c4a`), although the
  lab's prepare-host step had set `subj_cache_size = 16381`.
- Timing, reconstructed from the report's step durations (they sum to the
  recorded run start within 0.5 s): the denial fell about 14 s into
  `09-restart` (about 20:58:15–20:58:43), not in `09-crash`.
- The unit was a Podman healthcheck (`cb0402…-20838fc1….service`). The same
  container got a new healthcheck unit during `09-crash`, so it was most
  likely `app1-todo-backend` (inference; confirm with `podman ps --no-trunc`).
- Effect: one healthcheck run did not happen; no health status was recorded,
  nothing restarted, and the next check passed.
- Later runs (2026-12-15, all ten on `2a87271`, CLEAN PASS, no FANOTIFY or
  AVC event): `11-prod-audit` showed early subject cache evictions in
  `normal-2a87271-r3` (3), `status-retry-2a87271-r3` (2) and
  `app2-2a87271-r3` (1), the three runs with the full step 09, and 0 in the
  other seven (`acceptance/RESULTS.md` in the git history).
  Fact: early evictions happen in ordinary lab runs with the cache at
  16381, and an early eviction does not always end in a denial. Unconfirmed
  hypothesis: whether the reappearing process is denied depends on how far
  its start had come when it was evicted (only then can it look like a
  standalone `ld.so` run). These counts are consistent with the analysis below but do not
  confirm it: the PIDs were not recorded, and a passing rerun is no
  evidence that the denial is gone.
- Matrix on `9a8d241` (2026-12-16, all ten CLEAN PASS, no FANOTIFY or AVC
  event): early evictions in `normal-9a8d241` (2), `identity-9a8d241` (1)
  and `status-retry-9a8d241` (1), and 0 in the other seven, `app2` included
  (`acceptance/RESULTS.md` in the git history).
  Fact: `--identity-only` has no step 09, so early evictions are not limited
  to the runs with the full step 09, and which runs have them varies between
  matrices. The PIDs were again not recorded; these runs neither confirm nor
  reject the analysis below.

- Seen again in `renamed-0582238-20261224-0734` (2026-12-24, 08:34:07.397 VM
  time): the only FANOTIFY/AVC event of the run, a Podman healthcheck, the same
  audit fields and again **PID 16988**. Fact: both denials recorded for this item
  hit the same PID, in different scenarios on different code. That fits a fixed
  long-lived process in slot 607 on the lab's snapshot, and fits a random
  timing fault poorly. It is not proof: PID 607 was not identified, and
  `11-prod-audit` stopped before it recorded the evictions
  ([112](#112-collect-fapolicyd-evidence-in-the-acceptance-lab)).

- Runs on `8285da8` (2026-12-24, the first with evidence per step, all CLEAN
  PASS): early evictions occurred only in the three boots whose last PID was above
  16381 (12, 1 and 1), never in the nine below it. The 12 came within
  `09-markers-crash` and `09-hang`, at PIDs 18558 to 21180. This fits the
  collision analysis, and shows again that an early eviction does not always end
  in a denial. In a later boot of PROD nothing had PID 607; the boot that had the
  denial was gone.

- A denial by the same rule at boot (2026-12-23) has another cause and its own
  item, [111](#111-fapolicyd-can-deny-a-user-manager-at-boot). "A reboot is the
  least exposed case" below holds for slot collisions only.

- The logs of `normal-fcd1680` (read 2026-12-25): fapolicyd counted exactly one
  early eviction, and the run had exactly one denial. `normal-fcd1680-r2` counted
  five without a denial in the logs searched. No warning names PID 16988.

- Seen a third time in the first app2 run on `083cb1b` (2026-12-27, 1.4.5, P1,
  `09-launch-audit-crash`): a Podman healthcheck with **PID 16986**, rule 5
  (`deny_audit perm=any pattern=ld_so : all`), the only denial of the run, with
  one early eviction. The evidence lists the process now in the same slot:
  `systemd-journal`, PID 605 (16986 - 16381). It was read after the denial, so
  that it was the neighbour is very likely, not proven. A journal daemon with PID
  607 would explain PID 16988 above; that was not recorded.

### Confirmation

[Results](acceptance/RESULTS.md#subject-cache-collisions-backlog-96). With 1.4.5
every start in the slot of an active process was denied (10 of 10), and none of
6000 in another slot under the same load, with a cache of 4099. With 2.0.1 all 3000
starts in the neighbour's slot succeeded; fapolicyd counted 3000 deferred events in
that case and none in the others. The signature is that of the two
denied health checks. That those two were such a collision is therefore very
likely, not proven: the process in slot 607 is unknown.

### Analysis

Facts from the fapolicyd source (upstream v1.4.5):

- A subject's cache slot is `pid % subj_cache_size` (`compute_subject_key`,
  `lru.c`); one slot holds one process.
- An event from another PID in an occupied slot evicts the cached subject. If
  that subject is still being built (pattern detection incomplete), it is
  counted as an early eviction, and when the process reappears the dynamic
  loader looks like a standalone execution: rule `pattern=ld_so` denies it
  (`subject_evict_warn` documents this).
- Upstream added protection in fapolicyd 2.0 (commit `ef93474`, "Defer subject
  cache collisions while building"): a competing event normally waits. According to
  the review of the source, a full defer array falls back to eviction, and a traced
  or stale subject can still be evicted.

Most likely cause of the two denials (high confidence): a slot collision. PID 16988
shares slot 607 with PID 607. Below PID `subj_cache_size` every PID has its own
slot, so collisions are impossible; the lab starts PROD from a snapshot with
low PIDs. Item 29's verification run probably stayed below 16381, so it could
not show the residual risk. In this run PROD passed 16381 shortly before
`09-restart`. Longer PROD runs since item 29 reach that point earlier.

Alternatives considered: a trust update just before (no package was installed
during `09-restart`), a full event queue (item 29 measured depth 6 of 800), or
a changed `/proc/<pid>` inode during execve (unconfirmed; it would count the
same way).

### Production risk

On a host that has run for a while, PIDs can exceed 16381 (`pid_max` 4194304), so
active processes can share a slot. With ten containers the product's health checks
are about one Podman launch per second, so there are many opportunities. How often
one is denied in production is not known.

Observed: one missed health check in each of two runs. A denied Podman start during
an installation, an upgrade or crash recovery fails with `203/EXEC` and could leave
a service down. The product's services have `Restart=on-failure`, and an interrupted
installation can be resumed; neither was tested with this denial. A reboot is the
least exposed case: services start while PIDs are low.

A denial needs another process in the same slot that is active within the moment
the start takes. Both recorded denials hit the same PID, so the host's own processes
may matter more than chance.

### Decision

The product owner accepted the remaining risk with 1.4.5 on 2026-12-25; the
supported minimum stays 16381. How often a denial happens in production, and its
effect on an installation, an upgrade or crash recovery, remain unknown. Reasons: the product cannot require 2.0.1 and
must not weaken the rules. A larger cache may reduce the exposure, but its effect is
not measured and it cannot exclude a collision. The README and the operator manual
describe the risk and the protection seen with 2.0.1.

At the next change of `tools/admin.py`: its preflight message says that a smaller
cache "denies Podman at start"; it *can* deny it.

Not planned: more counters in the acceptance evidence, `normal` on both versions,
and a search for PID 607. None would change the choice.

Reopen if a denial interrupts an installation, an upgrade or crash recovery, if
health checks are missed repeatedly, or if 2.0.1 has the same denial.

Constraints: do not weaken fapolicyd rules, SELinux or the acceptance gate;
no retry, sleep or other mechanism that hides the denial; do not raise the
cache size further without measurements. A passing rerun is no evidence.

## 95. Simplify version reporting, independent component builds and RPM-only delivery

Status: **done; 95.1–95.3 implemented and reviewed, merged to `main` as
`6b5b149`, and lab-verified by the full matrix of `acceptance/RESULTS.md` on
`2a87271` (2026-12-15, ten runs CLEAN PASS).** Two harness defects found by
earlier attempts are fixed (`fcd1680`, `2a87271`); a fapolicyd denial in one
attempt was not caused by item 95 and is item 96 (product owner, 2026-12-14:
the eight decisions at the end, after an independent review of the
mapping; decision 5 revised the same day). Mapped
against `main` at `bbc3fdf` (backlog 93 merged and lab-verified); every code
reference below is from that revision and will move. Deliver in three
separately reviewed parts (95.1–95.3), in that order.

### Background (product owner, 2026-12-14)

The project serves two uses: a general Podman-based deployment solution
(this repository) and a separate offline copy of it. The offline copy
already has a Kubernetes build system and should integrate the Podman
solution in a similar, preferably simpler, way:

```text
deployments/
    kubernetes/
    podman/          # mostly this repository's tree
bundling/            # environment-specific, outside this repository
    app1/
        .env                 # COMPONENT_VERSION=${APP1_VERSION:-$(dotnet minver -m 0.3 -v w -t "app1-" -i)}
        docker-images.env    # APP1_CLIENT_IMAGE=${APP1_CLIENT_IMAGE_OVERRIDE:-registry.example.no/app1-client:$COMPONENT_VERSION}
    app2/ ...
    identity/ ...
    bundle-component.sh
    load-environment.sh
```

Component manifests use backlog 86 directly:
`image: '@@$APP1_CLIENT_IMAGE@@'`. Application images are built and
published by others; the deployment project controls neither how nor which
OCI labels they carry. The offline copy's existing scripts already write
`<component_name>_version.txt` with the deployment repository's Git hash
(`git rev-parse --short=8 HEAD`) and a time. MinVer, .NET, internal registry
addresses and the organisation's build system are not general dependencies
of this repository. The general Python code for deployment and bundling must
move to the offline copy without local code changes.

### 95.1 Simplify version reporting

**Revised decision (product owner, 2026-12-14).** Backlog 92 rests on a
misunderstanding: the offline need is traceability of the component
delivery through Git-based version information, not the application's
source revision or build time read from built images. Backlog 92 part 1 is
reverted where it serves only that; part 2 is dropped in its present form.

Backlog 88 stays: the individual component version, an externally computed
version through `--version`, the Git hash from the checkout or `--git-hash`,
the build number `--build`, `<component>_version.txt` written at build time,
and the version and upgrade rules.

Code map (`bbc3fdf`; backlog 92 part 1 is merge `0d1f502`, 29 files,
+1454/−54):

| Location | What backlog 92 added | Decided change |
| --- | --- | --- |
| `deployment/render.py` | `VERSION_CONTAINER`, `version_container()` (about 60 lines), two calls in `effective_documents` (as written and rendered) | Remove |
| `bundle.py` `manifest_images()` | `version_container` per component of the whole catalog | Remove (also simplifies 95.2) |
| `deployment/image_labels.py` (70 lines) | OCI label checks and the two-line format | Remove the module |
| `dev/image_versions.py` (163 lines) | Image IDs of started containers, labels, `build/versions/` | Remove |
| `dev/dev.sh` `up` | `rm -rf build/versions`, `python3 -B dev/image_versions.py` | Remove both lines; `up` is `prepare`, network, `kube play` again |
| `dev/build-images.sh` | Three `--label` options and `git rev-parse HEAD` (Git required to build demo images) | Remove; demo image builds need no Git again |
| `components/{identity,app1,app2,app3,help}/manifests/` | Five `podman-offline.local/version-container` annotations | Remove; `io.podman.annotations.init.container.type` in app1 and every other annotation stay |
| `config/images.yaml` | `WHOAMI_BACKEND_VER: '0.1.1'` (app3's literal tag made a variable for the label) | Keep: an ordinary backlog 63 variable, no 92 logic |
| `tests/platform_tests/test_application_versions.py` (626 lines) | Selection, labels, dev files | Remove |
| `tests/helpers/image_fixture.py` (+42), `tests/demo_tests/test_images_demo.py` (+43 −), `tests/platform_tests/test_public_origin_hosts.py` (+4), `tests/run.py` (export list), `tests/README.md` | Label and selection helpers and cases | Revert the 92 parts; `test_images.py` and the rest of the fixture stay |
| `acceptance/application_files.py` (112), `acceptance/test_application_files.py` (138) | The `03-dev-up`/`03-versionless-dev-up` check of `build/versions/` | Remove both files |
| `acceptance/remote.sh` (lines 1360, 1491), `acceptance/test_versionless.py` (about 23 lines), `acceptance/environment_update_test.py` (8) | Calls of the check, its stub in the versionless test | Revert |
| `README.md`, `docs/COMPONENTS.md` (about 65 lines), `acceptance/README.md`, `ARCHITECTURE.md`, `docs/REVIEW_GUIDE.md` (contract "Application image version", known gap on bundles) | Documentation | Remove the 92 text; the review guide's contract and known gap go |

Image inspection that serves anything else stays: `health.py`'s container
state, `podman image exists` after `podman load`, and `rpms.image_identity`
(content identity, 95.3).

**Version file.** Keep backlog 88's format, written by `bundle.build_release`
in the release root:

```text
1.2.3.a1b2c3d4
2026-12-14T14:30:00
```

Line 1 is `<effective version>.<git hash>`, line 2 the build's local time as
`date +"%Y-%m-%dT%T"`. Two possible differences from the offline copy's
scripts, settled by decision 1:

- Line 1: backlog 88 writes the version and the hash
  (`1.2.3.a1b2c3d4`); the background above only says the offline scripts
  write "the Git hash and a time". Decided: backlog 88's format stays; the
  offline format need not be copied exactly unless another system depends
  on it.
- Hash length: without `--git-hash`, `bundle.checkout_hash()` runs `git
  rev-parse --short HEAD`, whose length follows `core.abbrev` (by default
  Git's automatic, unique abbreviation; no fixed minimum is guaranteed),
  while the offline scripts use `--short=8`. Decided: `--short=8` (one line
  in `checkout_hash`), so both give the same text; the accepted
  `--git-hash` grammar (`[0-9a-f]{4,40}`) stays. `--short=8` gives at least
  8 characters, more where 8 are ambiguous. The harness's expectations
  change in the same commit: `acceptance/remote.sh`
  (`rev-parse --short HEAD` beside the component-only build, about line
  2066) and `acceptance/test_release_builders.py` (its fake `git rev-parse
  --short HEAD`, about line 60). `test_bundle.py`'s
  `test_the_git_hash_comes_from_the_checkout_or_the_option` already covers
  the hash from the checkout; 95.1 extends it to check the exact Git
  arguments (`rev-parse --short=8 HEAD`). The
  `git_hash="abc1234"` values in `test_bundle.py` are explicit hashes
  (`--git-hash`) and stay valid.

**Dev.** After the removal dev neither creates, reads nor removes
`build/versions/`; a directory left by an earlier checkout stays as an
inert, ignored file tree (no cleanup or migration code, AGENTS.md). Dev
writes no version files; the offline copy's
existing scripts generate them if wanted. Dev keeps working without Git and
without `VERSION` files where no manifest uses `@@COMPONENT_VERSION@@`
(backlogs 89, 90); `dev/dev.sh up` works directly once the variables its
manifests reference (`@@$NAME@@`, backlog 86) are exported. No new dev
setting, file or Git requirement.

Acceptance criteria:

| Case | Expected |
| --- | --- |
| A manifest still carrying `podman-offline.local/version-container` | Accepted as an ordinary annotation (no special meaning, no error); dev and bundles leave it unchanged |
| `./dev/dev.sh up` | `prepare`, network, `kube play`; no `build/versions/`, no image inspection |
| `./dev/build-images.sh` without Git | Builds the demo images (no labels) |
| Dev without Git and `VERSION` files (backlog 90 steps) | Unchanged |
| Bundle build | `<component>_version.txt` unchanged in format; the hash from the checkout comes from `git rev-parse --short=8 HEAD` and has at least 8 hexadecimal characters (Git lengthens it when 8 are ambiguous); an explicit `--git-hash` keeps today's grammar |
| Every other annotation, health check and image check | Unchanged |

Size: about 330 production lines and 7 manifest lines removed, no new code;
about 1,000 test and harness lines removed, about 60 adjusted; about 100
documentation lines removed.

### 95.2 Independent component builds

**Need.** Building one component must not need the versions or image
variables of unrelated components:

```sh
export APP1_CLIENT_IMAGE=registry.example.no/app1-client:1.2.3
export APP1_SERVER_IMAGE=registry.example.no/app1-server:1.2.3
./build-bundle.sh app1 --version app1=1.2.3 --git-hash a1b2c3d4 --build 42
```

Code map (`bbc3fdf`), `bundle.build()`:

1. `catalog.source_descriptors(ROOT, versions)` (catalog.py:676) compiles a
   descriptor for **every** catalog component and needs an effective
   version for each: `--version`, else `render.component_version()` reads
   `components/<id>/VERSION`; a missing or invalid one is refused "also in a
   partial build for a component that is not selected" (backlog 89
   requirement 9, whose reason was that "each bundle records dependency
   ranges"; only the direct dependencies' versions enter a bundle's
   `requires`, `compatible_range(versions[dependency])`).
2. `manifest_images(versions=effective)` (bundle.py:89) loads the manifests
   of every catalog component through `resolved_manifests` →
   `render.load_manifest` → `render.resolve_images`, which resolves each
   image's `@@NAME@@`, `@@$NAME@@` (a missing variable is an error,
   `templates.environment_value`) and `@@COMPONENT_VERSION@@`, then runs
   backlog 92's `version_container` and `find_images` on all of them.
3. `build_release()` resolves the built component's manifests again, finds
   its images, pulls and saves them.

`catalog.load_catalog` (structure, directories, role files, derived
dependencies, cycles, owners) and `generated_secret_guard(guarded_directories())`
(private files of every component) read no manifests and need no versions
or variables.

So today `app1` alone needs a version for app2, app3, help, identity and
platform, and `APP2_*` variables if app2's manifests use `@@$NAME@@`.

Decided design (decisions 6 and the revised decision above):

- `source_descriptors` takes the selected components (all for a full
  build) and returns their descriptors; it reads the effective version of
  each selected component and each of their **direct** dependencies only
  (`requires`), as `--version` or `VERSION`. Unknown `--version` names stay
  refused, and every given `--version` stays checked against the grammar;
  a valid `--version` for a known but unrelated component is accepted, and
  a missing version of an unrelated component is ignored (decision 6).
- The pre-check before any output resolves the images of the selected
  components only (`manifest_images` for those components), so a missing
  variable or invalid reference of the built component is still an error
  before anything is pulled or published.
- `load_catalog` and the secret guard keep checking the whole catalog. A
  full build selects every component, so it still validates every
  component's version and manifests.
- The dependency ranges, `check_dependencies_installed`/`check_dependents`
  on the target and `compatible_range` are unchanged.
- No `VERSION` file is needed where `--version` gives a valid version; the
  offline scripts give `--version` for the built component and its direct
  dependencies (for app1: identity and platform, each from its own `.env`).

Backlog 89 requirement 9 is replaced for partial builds (an unselected
component that is not a direct dependency needs no version); backlog 93's
acceptance row "Backlog 92 in bundles" is void with 95.1.

**MinVer and the version grammar (mapping only; no change proposed).** The
grammar is `X.Y.Z` or `X.Y.Z-<lowercase letters>.<n>` without leading zeros
(`common.VERSION`), sorted by `catalog.version_number`, written to RPM as
`~` (`rpms.rpm_version`) and checked again by `tools/host.py`. The
offline `.env` runs MinVer with `-i` (no height), `-m 0.3` and a tag prefix.
According to MinVer's documented behaviour (to be confirmed against the
version in use), that gives the tag's version, or `0.3.0-alpha.0` without a
tag: both supported. Not supported:

| MinVer output | Arises from | Consequence if allowed later |
| --- | --- | --- |
| `1.2.4-alpha.0.5`, `1.2.3-rc.1.5` | without `-i` (height) | Several prerelease parts: `version_number`, `tools/host.py` and their shared table need a multi-part rule; RPM `1.2.4~alpha.0.5` sorts correctly |
| `1.2.3+build.5` | build metadata (`-b`, `MINVERBUILDMETADATA`) | SemVer ignores it in ordering, RPM does not (`+` is a separator, so it sorts after `1.2.3`): ordering would differ between Python and RPM unless it is stripped or refused |
| `1.2.3-rc1`, `1.2.3-beta`, `1.2.3-RC.1`, `1.2.3-preview-1` | tags written so | Today refused; allowing them needs a decision on ordering against RPM's `rpmvercmp` |

A ruled-out version is refused before any output with today's message;
`compatible_range` depends only on major and minor and is unaffected.

Acceptance criteria:

| Case | Expected |
| --- | --- |
| `app1` alone, app2/app3/help without `VERSION` and their `@@$NAME@@` variables unset | Built; descriptor ranges for identity and platform from their `--version` or `VERSION` |
| `app1` alone, a direct dependency without a valid version | Refused before any output, naming the dependency and `--version` |
| `app1` alone, `APP1_CLIENT_IMAGE` unset or invalid | Refused before any pull or output, naming the container and variable |
| `app1` alone, a direct dependency (identity) with a valid version but its own `@@$NAME@@` variables unset | Built: a dependency's images are not resolved |
| `app1 app2`, an invalid image reference in app2 (the last selected) | Refused before the first pull and before any output |
| Full build, any component without a version or with an unresolvable image | Refused before any output, as today |
| Catalog structure error in an unselected component | Refused, as today |
| `--version` for an unknown component, or an invalid one | Refused, as today |
| Built descriptor and release files | Byte for byte as on `main` for the same inputs |

Size: about 30–60 production lines changed in `catalog.py` and `bundle.py`;
about 80–150 test lines; documentation in `README.md`, `docs/COMPONENTS.md`
and the review guide's "Component versions" contract.

### 95.3 RPM-only delivery

**Revised decision (product owner, 2026-12-14).** RPM is the only production
delivery format, here and in the offline copy. A separate
`<product>-<component>-<version>-<build>-offline.tar.gz` is no longer
required, and keeping it as an alternative for hypothetical users is not
wanted. `images/images.tar` (`podman save`) stays; the tar archives for
Podman volume imports and registrations are out of scope.

What already holds: the ordinary production installation, in the lab and
in the manual, installs only RPMs since backlog 69 (`tools/admin.py`,
`acceptance/remote.sh` `prepare_release`); it reads neither the archive,
its `.sha256`, its `.asc` nor the release's inner `checksums.sha256`
(`admin.content` compares `rpm --dump` digests). The exception is a lab
fixture: the registry scenario loads `images/images.tar` from the archive
on PROD (below). Otherwise the archive exists only between
`./build-bundle.sh` and `./build-rpms.sh`.

Code map (`bbc3fdf`):

| Step today | Where | Fate |
| --- | --- | --- |
| Validate, versions, images (pre-check) | `bundle.build` | Stays (95.2 form) |
| Refuse an existing archive; complete an interrupted publication | `bundle.build`, `existing`, `completed_publication` | Replaced by the RPM content record (below) |
| Assemble the release in `build/bundle/run-*/<name>/` with the secret guard; `podman save -m`; `images.txt`; `checksums.sha256` | `bundle.build_release` | Stays, except the inner `checksums.sha256` (removed, decision 3) |
| tar.gz (level 6), `.sha256`, `.asc` (`BUNDLE_SIGNING_KEY`, gpg), hard-link publication | `build_release`, `write_checksum`, `sign` | Removed |
| `dist/current-bundles.txt` (full build only) | `bundle.build` | Removed: the same run writes `dist/delivery/` |
| Check name, `.sha256`, `bundle.yaml` of the archive; unpack with layout checks; compare files with `checksums.sha256` | `rpms.archive_descriptor`, `unpack`, `check_release` | Removed: the tree is the one this run assembled |
| Normalize modes; spec; `rpmbuild` from the tree | `rpms.normalize_modes`, `prepare_rpm`, `rpmbuild` | Stays, on the staged tree |
| Content identity: files, descriptor without ranges, image IDs and layers from `images.tar`'s `manifest.json` (read from inside the archive) | `rpms.bundle_content`, `member_bytes`, `image_identity` | Stays, reading the tree and `images/images.tar` directly; the descriptor now with its ranges (decision 7) and the version file without its time line (decision 2) |
| One build, one content: record `<rpm>.bundle.sha256`, claimed before `rpmbuild`, RPM published by hard link; reuse on same content | `rpms.built_or_reused` | Stays (claim timing, below) |
| Tools RPM, `dist/rpm/` record, `dist/delivery/` with exactly this run's RPMs | `prepare_tools`, `write_delivery` | Stays |
| Archive arguments, default from `current-bundles.txt` | `rpms.parser`, `current_archives`, `build(archives)` | Removed |

**What the archive checks protect, and what replaces them.** `rpms` trusts
an archive only after `archive_descriptor`, `unpack` and `check_release`;
without an archive each check is either redundant or kept at its source:

| Check today | Protects against | After 95.3 |
| --- | --- | --- |
| Archive name and `.sha256` match | A damaged or renamed file between the two commands | Redundant: there is no file between two commands |
| `catalog.check_descriptor` of the archive's `bundle.yaml` | An invalid finished descriptor | Kept: `source_descriptors` compiles the descriptor but does not call `check_descriptor`, and `bundle.build` sets the build number afterwards. The finished descriptor (with its build number) is checked with `catalog.check_descriptor` before the claim |
| Product, name, version and build match the archive's file name | A descriptor from another release or a renamed archive | Redundant: the RPM name is derived from the same descriptor (`rpm_file`). A test keeps "the RPM's `bundle.yaml` equals the checked descriptor" |
| One top directory, only regular files and directories (`unpack`) | Links, devices or extra trees in an archive | Kept, on the finished release directory before the claim: only regular files and directories (reuse `rendering.check_component_file_tree`'s rule). At the source only the component's `files/` is checked today (`check_component_file_tree`); `deploy.sh`, `deployment/`, `scripts/`, `quadlet/` and the release documents are copied with `shutil.copytree`/`copy2`, which follow links, and the documents bypass the secret guard. The final check therefore covers the whole release, not only `files/`; `normalize_modes` sets modes and checks no file types |
| Files equal `checksums.sha256` (`check_release`) | Content changed after the archive was written | Redundant: the content identity is computed from the staged tree just before `rpmbuild` reads it, in the same run |
| All of the above before the build number is claimed | A claim for content that later fails a check | Kept: every check of steps 1–4 below (including the descriptor and file-type checks of the finished release) and the content identity run before the claim |

An ordinary component file named `checksums.sha256` (for example
`components/<id>/files/checksums.sha256`) remains ordinary release content:
it is shipped and included in the content identity like every other
component file, and changing it under the same build number is refused
(`test_environment_components.py`,
`test_the_releases_own_runtime_files_are_its_content`, keeps this). Only the
generated release-root list is removed.

Build flow of the one command:

1. Validate catalog, selected components, versions and declarations (95.2).
2. Resolve, pull and check the selected components' images.
3. Assemble each release in a private directory under `build/bundle/run-*`
   (secret guard unchanged).
4. Write `bundle.yaml`, `<component>_version.txt`, `images/images.tar` and
   `images.txt`; check the finished descriptor and the release's file types;
   compute the content identity.
5. For each release, `rpms.built_or_reused` in today's order: an existing
   RPM with the same record is reused unchanged; otherwise the content
   record `<rpm>.bundle.sha256` is claimed (hard link; other content under
   the name is refused), `rpmbuild` builds from the directory (modes
   normalized as today) and the RPM is published by hard link.
6. Build or reuse the tools RPM, then write `dist/delivery/`.

`dist/delivery/` is removed at the start of the run, before any check, as
`rpms.build` does today: a refused or interrupted run leaves no delivery
that looks current, while `dist/rpm/` keeps every RPM and record already
published (by this run or earlier ones).

`rpmbuild` is needed on the build machine only (it is already for
`./build-rpms.sh`; the lab DEV installs `rpm-build`). The target is
unchanged: same RPM names, payload paths, `%preun` guard, `dist/rpm/` and
`dist/delivery/` principles, DNF/SELinux/fapolicyd integration and phase 2
signing (backlog 69) of the RPMs.

**Interrupted builds and the date line (the central change).** Today the
archive is the build's fixed artifact: `rpms.built_or_reused` claims the
build by publishing the content record, then runs `rpmbuild`, then publishes
the RPM; an interruption after the claim is completed by wrapping the same
archive again, which reproduces the same content. Backlog 88 decision 4
keeps the date line in every content comparison ("retry and re-delivery
reuse the same finished artifact"). Without the archive, a retry assembles
the release again with a new build time, so its content differs from the
claim and the build number would be refused for good.

Decided (decision 2): on the build side, the content identity leaves out
the time line of `<component>_version.txt` (it keeps its first line,
version and Git hash, and everything else). The rule "one build, one
content" then means: same name, same release apart from the build time.
Consequences:

- A retry after an interruption between the claim and the RPM's
  publication (during `rpmbuild`, for example) finds the claim, whose
  record matches the new content apart from the time, builds the RPM and
  publishes it (the delivered bytes carry the retry's time; no RPM with
  another time was ever published). No new state is needed: the record is
  today's.
- A rerun with an existing published RPM and the same content reuses that
  RPM unchanged (re-delivery: the original bytes and date), as
  `./build-rpms.sh` does today.
- Other content under an existing build number is refused, as today.
- Backlog 88's concern (deciding differently on the build host and the
  target) does not arise: the build host never publishes a second RPM for
  one name, and the target keeps comparing real file digests of RPMs.

Rejected alternatives: keep the date in the identity and accept that an
interruption between claim and RPM publication needs a new build number; or
record the build time beside the claim so a retry reproduces it (a second
datum, a new file).

**Dependency ranges and reuse (found in review, decision 7).** The record
leaves out the dependency version ranges by backlog 85 decision 2 ("a
dependency's new version changes those ranges, and an earlier release of
this component stays a valid delivery"). The ranges are not RPM `Requires`;
they are in the release's `bundle.yaml`, which the target checks
(`check_dependencies_installed`). Reproduced on `bbc3fdf` with the product
fixture and a stand-in `rpmbuild`: `orders` 1.0.0 build 42 with identity
1.1.0 (range `>=1.1.0,<2.0.0`), then the same build with identity 2.1.0
(range `>=2.1.0,<3.0.0`): the record is identical, so the first RPM is
reused and delivered, and its `bundle.yaml` refuses the identity 2.1.0 the
second build named. Today this needs two archives with one build number;
with 95.3 an ordinary rerun of the one command reaches it. Decided: the
record includes the ranges, so changed ranges under one build number are
refused ("give it a new build number") like any other content change, with
a regression test; this revises backlog 85 decision 2. Rejected: reuse
only after checking the existing RPM's ranges against this run's versions
(more code, a second rule).

**Deliveries of RPMs with different build numbers (decision 8).** Today
`./build-rpms.sh` wraps any set of existing archives, so one delivery can
hold platform build 12, identity build 42 and app1 build 17. With one
command and one `--build`, `dist/delivery/` holds this run's RPMs (the
selected components and the tools RPM); every earlier RPM stays in
`dist/rpm/`. A customer delivery mixing builds is then the chosen files of
`dist/rpm/` (the `<product>-admin` command installs every product RPM of
the directory it is given). Decided: the offline copy's build system,
which already assembles its Kubernetes deliveries, copies the chosen RPMs
into its delivery directory; this repository adds no selection command.
Backlog 85 decision 2 ("every run writes `dist/delivery/` with exactly the
chosen components' current RPMs") then reads "this run's RPMs".

Further decisions:

- **Command (decision 4):** `./build-bundle.sh` is the one build command;
  the name stays (a bundle is still what is built, delivered as RPM).
  `./build-rpms.sh` is removed.

  ```sh
  ./build-bundle.sh --build 42                          # every component
  ./build-bundle.sh app1 --build 42                     # one component
  ./build-bundle.sh app1 app2 --build 42                # several
  ./build-bundle.sh app1 --version app1=1.2.3 --build 42
  ./build-bundle.sh --tools                             # the tools RPM alone
  ```

  A component build ends with its RPMs and the tools RPM in `dist/rpm/` and
  exactly those in `dist/delivery/`; `--tools` takes no components and no
  `--build`.
- **Modules:** keep `bundle.py` (catalog, versions, images, release
  assembly, content identity input) and `rpms.py` (spec, `rpmbuild`, record,
  publication, tools, delivery) separate, with `bundle.build` calling
  `rpms` for step 5–6. Merging them gives one 1,000-line module with two
  responsibilities; nothing requires it.
- **Inner `checksums.sha256` (decision 3):** its consumers are
  `rpms.check_release` (gone) and the lab's registry fixture; integrity on
  the target is RPM's file digests. Decided: remove it and compute the
  content identity from the files directly; the build-time checks above and
  the RPM content records stay.
- **Signing:** `BUNDLE_SIGNING_KEY`, `sign` and the `.asc` of the archive
  go with the archive (the target never checked them). RPM signing is
  unchanged: backlog 69 phase 1 delivers unsigned RPMs and
  `<product>-admin` installs them as today; phase 2 (signed RPMs, the
  target's check) stays planned, and would sign the RPM in the private
  directory before publication.
- **Concurrent builds:** two guarantees, kept apart.
  - `dist/rpm/`: unchanged principle; private stage per run, the record
    published by hard link decides; a concurrent run with other content is
    refused, with the same content it reuses.
  - `dist/delivery/`: one shared directory, removed at the start of a run
    and renamed into place at its end (`rpms.write_delivery`). Two
    overlapping runs can fail at the rename ("Directory not empty") or
    remove the other run's finished delivery; this holds today as well.
    Runs that share a `dist/delivery/` run one after another (documented
    in the build instructions); no lock is added. A build system that needs
    parallel builds uses separate working copies and copies the RPMs it
    delivers from their `dist/rpm/` (decision 8).

Risks and failure scenarios to test:

| Scenario | Expected |
| --- | --- |
| Interrupted before the claim (checks, pull, `podman save`, assembly) | No record, no RPM; private directories removed; a rerun with the same build number builds |
| Interrupted during `rpmbuild` (after the claim) | Record present, RPM missing; a rerun with the same content (apart from the time) builds and publishes the RPM |
| Rerun after the claim with other content | Refused ("one build has one content"); nothing published |
| RPM published, delivery not written | Rerun reuses the RPM and writes `dist/delivery/` |
| Successful run, then a refused run (missing image variable, invalid version, failed pull, a failure in the second selected component) | `dist/delivery/` absent after the refused run; `dist/rpm/` keeps the first run's RPMs and records; for the failure in the second component, the first component's RPM may be published (its own build, its own content) but no delivery is written |
| Same version and build, changed dependency range | Refused ("give it a new build number"; regression test that fails on `bbc3fdf`, where it is reused) |
| Rerun with changed source, same build number | Refused ("one build has one content"), nothing published |
| Two concurrent builds of one name | `dist/rpm/`: one publishes; the other reuses (same content) or is refused. `dist/delivery/`: not supported, see "Concurrent builds" |
| A credential or generated secret reachable from a component | Refused before any copy (secret guard, unchanged) |
| `dist/rpm/` lost on a clean build job | Reuse of a build number is not detected on the build side, as today (backlog 88 decision 5); `<product>-admin` refuses other content under an installed name |
| `rpmbuild` missing | Refused before any pull or publication |

Acceptance criteria: `./build-bundle.sh app1 --build 42` leaves the app1 and
tools RPMs in `dist/rpm/` and exactly those in `dist/delivery/`, no
`*-offline.tar.gz`, no archive `.sha256` or `.asc` and no
`current-bundles.txt` (the RPM content records `<rpm>.bundle.sha256` stay);
the RPM's payload equals today's release tree for the same inputs except the
removed release-root `checksums.sha256` and the time line; `<product>-admin` and
`<product>` install, upgrade, reinstall and uninstall it unchanged; the
failure table above; `dist/rpm/` (every published RPM and record) and
`dist/delivery/` (exactly one successful run's RPMs, absent after a
refused run) are distinct and documented as such; the lab matrix.

Size: about 150–200 production lines removed (`bundle.py` tar, checksum,
signature and list publication; `rpms.py` archive reading, unpacking,
checks and archive CLI), about 50–100 new or changed (tree-based content,
the combined command); `tests/platform_tests/test_signing.py` (123 lines)
removed; `test_bundle.py`, `test_rpms.py`, `test_wrappers.py` and
`test_environment_components.py` (`stub_rpms`) reworked, about 400–700
lines; harness about 300–500 lines changed. The test and harness work is
the least certain estimate of item 95.

### Tests and acceptance harness

- `tests/helpers/product_fixture.py` `build_and_unpack` (28 files refer to
  it: its definition, 26 test modules and one helper) builds tar.gz archives and extracts them as "unpacked releases". It
  keeps its role, but gets the release tree the RPM would install: a stand-in
  `rpmbuild` copies the tree it is given to the releases directory (product
  tests need no `rpmbuild`); `test_rpms.py` keeps real `rpmbuild` (skipped
  without it).
- Expected values written out in the tests, not computed by the code under
  test; regression tests for 95.2 fail on `bbc3fdf`.
- Harness: `acceptance/remote.sh` (24 matches for the archive name,
  `current-bundles.txt` and `build-rpms.sh`, and the checks around them:
  `04-bundle`, `04-bundle-list`,
  `release-rpm`, the Identity builds 41/42 and their refusal of other
  content, the registry fixture that loads `images.tar` from the archive on
  PROD), `acceptance/acceptance.py` (`current-bundles.txt`),
  `acceptance/test_acceptance.py` (registry transfer of the archive and
  its checksum; the registry fixture's checksums),
  `acceptance/test_renamed.py` (20), `test_release_builders.py`,
  `test_components.py`, `test_registry.py`, `seed_upgrade.py`,
  `registry_test.py`, `init_secret_test.py`; removed concepts added to
  `acceptance/test_removed_concepts.py` (`version-container`,
  `build/versions`, `offline.tar.gz`, `current-bundles.txt`,
  `BUNDLE_SIGNING_KEY`).
- The lab DEV installs `rpm-build` only in the later RPM steps
  (`remote.sh`, `command -v rpmbuild || dnf install rpm-build`); with 95.3
  the first bundle step builds RPMs, so the installation moves before it.
- The registry fixture takes `images/images.tar` from the RPM's payload (or
  the staged release) instead of the archive.

### Lab verification (decision 5)

| Part | Verification | What the final matrix exercises |
| --- | --- | --- |
| 95.1 | Local tests and review; merged without a lab run | Dev steps (`03-dev-up`, versionless, whoami dev); bundles unchanged except the hash from the checkout (`--short=8`) |
| 95.2 | Local regression tests and review | Build-side selection (Identity 41/42 alone, renamed, every component build) |
| 95.3 | Local tests and review, then the full matrix of `acceptance/RESULTS.md` | Every scenario builds and delivers RPMs |

No new scenario. The matrix passed on `2a87271` (2026-12-15); what it
exercised and what has product and harness tests only is in
`acceptance/RESULTS.md` and the review guide's known gap.

### Dependencies and scope

- Backlog 92: part 1 reverted by 95.1, part 2 dropped (its status says so).
- Backlog 88: kept; decision 4 is refined on the build side by 95.3
  (decision 2). Backlog 89 requirement 9: replaced for partial builds by
  95.2. Backlogs 86 and 63: reused unchanged. Backlog 90: its steps stay;
  only the 92 check inside them goes.
- Backlog 93: its simplifications stay; its acceptance rows on backlog 92
  are void.
- Backlog 69 phase 2 (RPM signatures) and its "do not make phase 2 harder"
  rule stay; nothing in 95 signs or turns off a signature check. Its
  "kept as necessary" list names `checksums.sha256` (the release's
  file list), which decision 3 removes.
- Backlog 85 decision 2: the record's exclusion of dependency ranges
  (decision 7) and "exactly the chosen components' current RPMs" in
  `dist/delivery/` (decision 8) are revised by 95.3.
- Backlog 91: owns the related gap that the tools record misses generated
  files (`WRAPPER`, `TOOLS_SPEC`, `GUARD`) and asks to check the same for
  component RPMs; 95.3 changes the component record's input (tree instead
  of archive), so whichever lands second keeps both fixes.
- Backlog 68: its trial commands (`./build-bundle.sh` without `--build`,
  `./build-rpms.sh platform help --tools`) are already outdated and change
  again with 95.3; update them when the trial is prepared.
- Backlog 75: no row depends on the archive or on backlog 92; no change.
- Out of scope: the version grammar (MinVer forms above), target-side
  changes, the registration and volume-import tar archives, new
  configuration files or modes, MinVer/.NET/registry dependencies.

### Recommended order

1. **95.1** (the removal of backlog 92 part 1, and `--short=8` in
   `checkout_hash`): smallest risk, and it takes `version_container`
   out of `manifest_images` before 95.2 changes it.
2. **95.2**: `source_descriptors` and the pre-check for the selected
   components.
3. **95.3**: in two reviewable commits if useful: (a) build the RPM from the
   staged tree and remove the archive path, (b) the combined command, the
   CLI and documentation; one lab matrix at the end.

### Decisions (product owner, 2026-12-14)

1. **Version file:** backlog 88's format stays (`<version>.<git hash>`,
   then the local time as `date +"%Y-%m-%dT%T"`); the hash from the checkout
   is `git rev-parse --short=8`. The offline format is not copied exactly
   unless another system depends on it.
2. **Build time out of the content identity (build side only):** the time
   is informative. A new attempt with otherwise identical content completes
   with the same build number; a published RPM is always reused unchanged,
   with its original time. Revises backlog 88 decision 4 on the build side.
3. **The release's inner `checksums.sha256` is removed.** RPM's file
   digests give integrity on the target; the build-time checks and the RPM
   content records stay.
4. **Command:** `./build-bundle.sh` for every build, including `--tools`
   for the tools RPM alone; `./build-rpms.sh` is removed.
5. **Lab:** each part gets local tests and its own review; one full
   matrix after 95.3 verifies the whole item (revised the same day; the
   first plan ran normal and `--whoami` after 95.1).
6. **`--version` for unrelated components:** a known component with a
   valid version is accepted and checked; an unknown component or an
   invalid version is refused; a missing version of an unrelated component
   is ignored.
7. **Changed dependency ranges need a new build number:** the ranges enter
   the content record (revises backlog 85 decision 2).
8. **Deliveries mixing build numbers** are assembled by the offline build
   system from `dist/rpm/`; this repository produces self-contained RPMs
   that can be combined as needed.

## 94. Sanitized failures from every YAML reader

Status: **proposed, not decided** (found in the second review of backlog
93.1 on `d373408`, 2026-12-13; every case also fails on `cfaf44e`).

### Need

Backlog 93.1 made `render.config_layer` report any failure while reading
YAML as `<path>[ at line N]: invalid YAML`, without the value. Other readers
of the same kind of input still end with a Python traceback whose text can
hold the value:

- a component manifest (`render.load_manifest`, `load_yaml_all`), for
  example `!!int PRIVATEMARKER` in `./deploy.sh validate`;
- `config.defaults.yaml` read by image discovery (`dev/pull-images.sh`), which
  calls `render.load_yaml` directly;
- the text-preserving reader (`environment.load`: `config.defaults.yaml`,
  `config/dev.yaml`, a target environment file), for example an invalid
  escape such as `"\U00110000"`, which raises `ValueError` before
  `config_layer` runs.

### Proposal

Every reader of product YAML reports a reading failure as one `ERROR:` with
the path and, where known, the line, never the value; duplicate-key
diagnostics stay. Keep the different scalar semantics of `TextLoader`
(values as written text) and the SafeLoader readers. Regression tests at the
CLI for each reader. No lab scenario is needed.

## 93. Simplify configuration loading, manifest processing and single-component install

Status: **93.1 implemented and lab-verified 2026-12-13 (`normal-1ec3c1a`,
`renamed-1ec3c1a`); 93.2 implemented and lab-verified 2026-12-13
(`normal-6030f08`, `renamed-6030f08`, `whoami-6030f08`); 93.3 implemented and
lab-verified 2026-12-14 (the full matrix of `acceptance/RESULTS.md`, ten runs
on `92893e4`, all CLEAN PASS); backlog 93 is complete** (product owner, 2026-12-13: approved the corrected
specification below, including the parts 93.1–93.3 and their order). Findings
from an independent maintainability review of `deployment/deploy.py` and
`deployment/render.py`, each checked again against `main` at `1c98e2b`
(line numbers below are from that revision and will move). Start after
backlog 92 part 1, including its review fixes, is merged; check this item
against that merged code and keep its behaviour.
Deliver in three separately reviewed parts (93.1–93.3); each may be split
further.

### Need

A developer with basic Python knowledge should be able to see where a
component's configuration is loaded, where it is validated, where the
effective manifests are produced and where persistent changes begin. Today
the same declarations are read and checked several times per operation,
some checks have two owners, three functions forward the same seven
arguments, and production installation still carries collection shapes for
one incoming component. Little code is unused; the cost is in following
it. The offline copy of the product runs dev only, so the dev path matters as
much as production.

Fewer lines are welcome where they make the code clearer; they are not an
acceptance criterion. A change that makes the code harder to read is dropped
even if it is shorter.

### Evidence (checked on `1c98e2b`)

`./deploy.sh validate` on the demo (six components, fourteen manifests,
`config/dev.yaml` from the example), counted with temporary instrumentation
in memory:

| Call | Count |
| --- | ---: |
| `render.load_manifest` | 42 |
| `render.image_variables` (`config/images.yaml`) | 42 |
| `render.load_yaml` of `config.defaults.yaml` | 53 |
| `render.load_yaml` of `bundles.yaml` | 14 |
| `render.load_yaml` of `config/dev.yaml` | 7 |
| `render.validate_component_config` | 12 |
| `deploy.database_bindings` | 12 |
| `render.secret_keys` | 30 (31 when the demo credentials exist) |
| `render.named_containers` | 12 |
| `catalog.dependency_order` | 2 |

A successful `prepare` gave the same counts except `render.secret_keys`: 38
(`check_templates` 18, `check_secret_keys` 12, `check_selected_keys` 6,
`registrations.check_api_source` 2); a `validate` with the credentials
present adds one call from `check_api_source`. Several of these calls see
different representations of the configuration. The first review reported 23 reads of
`bundle.yaml` in one production install of the renamed fixture's `orders`
(20 through `catalog.product_name`), and an in-memory experiment: without the
call in `render.effective_config`, `prepare` validated the configuration 6
instead of 12 times, loaded manifests 28 instead of 42 times, 225 selected
product tests passed and the 58 generated dev files were byte-identical. None
of this shows a performance problem; it shows repeated work a reader must
follow. Measure again before each part; never make such counts test
expectations.

Confirmed in the code:

- `validate_component_config` runs in `component_defaults` (render.py:422)
  and again in `effective_config` (render.py:1334) for the same dev
  configuration, and in `install_checks` (deploy.py:1167) and again in
  `effective_config` in production; `init_config` reaches both.
- **Defect:** `config/dev.yaml` with `SECRET_FILES: 1` or `VOLUME_FILES: true`
  makes `./deploy.sh validate` and `prepare` end with a Python traceback
  (`TypeError: 'int' object is not iterable`), exit 1, nothing written:
  `render.dev_file_ids` iterates (`layer.get(key) or {}`, render.py:466)
  before `dev_layer` checks the type. A non-empty list (`SECRET_FILES: [a]`)
  is read as a list of IDs and a string (`SECRET_FILES: MARKER`) as its
  letters, each giving a misleading "does not start with a component ID";
  falsy values (`null`, `false`, `0`, `[]`) already reach the type check
  and give "must be a map of IDs".
- `render.placeholders_outside_images` passes a `key` argument it never uses;
  `deploy.check_quadlet_templates` returns a dict no caller uses and runs
  twice per install (`install_checks`, `validate_component`);
  `effective_documents` computes `named_containers(documents)` twice
  although `environment.apply` only adds ConfigMaps and mutates the same
  container dicts; `mounts.apply` returns its unused `documents` argument;
  the pending record returned by `registrations.begin_install` is ignored.
- `deploy.check_manifests` is `validate_component` plus `database_preflight`;
  `database_bindings` is computed by both. `check_selected_keys` computes
  `secret_keys` for `mounts.check_keys`, then `check_secret_keys` computes it
  again.
- `render.materialize` dumps the documents to YAML text (render.py:1574);
  dev (`prepare_components`) parses it straight back, and production keeps
  it from `materialize_component_manifests` until `load_and_verify_images`
  (deploy.py:865) parses it back after `podman load`.
- A manifest is loaded three times per operation because
  `validate_component_config` runs twice and `effective_documents` once;
  image variables are resolved within each load. After 93.1 item 1 it is
  loaded twice.
- `install_components` reads `bundle_descriptor()` twice on one line
  (deploy.py:1184) and calls `service_user()`, then `production_environment()`
  calls it again (deploy.py:688).
- Obsolete text: render.py:291 names "a build environment file
  config/<environment>.yaml" (environments moved to the target, backlog 85);
  render.py:1454 speaks of "standalone prepare/install/validate" (there is no
  standalone mode); render.py:1495, 1507 and 1514 say "accepts in
  bundles.yaml" (roles are derived since backlog 77);
  `test_validation_order.py` asserts the last wording.

### Ownership against backlog 75

Backlog 75 keeps row A (production paths held in module globals), row B's
naming of boundary data (`registration_stage`'s `(imports, updates,
removals)`, the `imports` shapes, named results), rows D (`registration_stage`
and `uninstall` structure) and E (lifecycle diagnostics). This item takes
only the repeated loading and validation, the forwarding functions, the YAML
round trip and, in 93.3, the single-component `checked` mapping of
production install, which row B also names; after 93.3 row B covers what
remains. Neither item changes `registration_stage`'s shape or adds named
result types here.

### Constraints

The AGENTS.md simplicity rules and the review guide's contracts apply. In
addition: no new configuration, settings, command-line options, environment
variables, dependencies or persistent state; no change to the component
model, bundle or RPM format, installed metadata, pending records or markers;
no migration code; no framework, context object, process-wide cache or
`validated=True`-style bypass flag; ordinary functions and explicit control
flow; Python 3.6 where it applies today. A check may move or disappear only
when the same failure is still caught at the required lifecycle boundary,
and the change says which boundary that is. Backlog 92's selection rule
(`render.version_container` on the manifests as written) and dev
application files stay as decided. (Removed since by backlog 95.1.)

### 93.1 Configuration: one validation owner, the dev.yaml defect, small redundancies

1. **Validate a component's configuration once, where it is assembled.**
   The owners are where the configuration first exists complete:
   `component_defaults` (dev and `init_config`) and `install_checks`
   (production install and bundle `validate`). `effective_config` then relies
   on that contract and keeps only what it adds (derived settings,
   ENVIRONMENT and MOUNTS recipes, each still checked where it is
   introduced). The production owner must stay in `install_checks`: the
   configuration is checked there before `production_environment()`'s host
   query, as `install_components` documents. Moving the check into
   `effective_config` instead would move it after that query. Errors that
   `install_checks` and `validate_component_config` detect today are still
   detected before the user-manager query and before persistent writes;
   checks that need declarations derived later (some ENVIRONMENT and MOUNTS
   errors) keep their current failure boundaries. Callers that reach
   `effective_config` with an unvalidated `load_config` result
   (`tests/helpers/render_helper.py`, `acceptance/init_secret_test.py`)
   move to the product's assembly functions or validate explicitly.
   `tests/demo_tests/test_database.py` changes the configuration after
   `component_defaults` (for example a `SECRET_FILES` path) before calling
   `effective_config`; such tests validate after their last change. Keep
   `./deploy.sh validate`'s findings at least as specific as today.
2. **Fix the dev.yaml file-group defect.** Check that `SECRET_FILES` and
   `VOLUME_FILES` in `config/dev.yaml` are maps before the first iteration,
   in one place (today `dev_file_ids` and `dev_layer` each look at them).
   Scalar, list and boolean values give exit 1 and one `ERROR:` naming the
   file and the group ("must be a map of IDs"), no traceback, no value, no
   write, no Podman or systemd command; an absent group stays allowed and
   `null` keeps its current refusal. Regression tests fail on the current code.
3. **`init_config` reads the merged defaults once.** It calls
   `component_defaults` (which merges) and `merged_defaults` again for the
   text it writes. Keep both representations: the unresolved values written
   to `config.yaml` and the resolved ones used to validate. An exported value
   must never be frozen into `config.yaml`. Keep this local to `init_config`:
   merging and the following resolution and validation are separate,
   clearly named functions, and only `init_config` holds both
   representations; no `preloaded_defaults`-style parameter or tuple that
   every caller must handle.
4. **Small confirmed redundancies:** the unused `key` argument; the unused
   return value of `check_quadlet_templates` (both calls stay until 93.3 item
   3); one `named_containers` call in `effective_documents`; `mounts.apply`'s
   unused parameter and return value; `begin_install`'s unused return value
   (keep its durable writes). Check every caller, including tests and
   `acceptance/`.
5. **Obsolete comments and messages** listed above, and any others found on
   the way: describe the current model, name the file a person can change,
   update the tests that assert the old text. No check is weakened because
   its comment is out of date.

Optional, only if it removes code rather than adding a parameter chain: read
the ordinary part of `config/dev.yaml` once per operation. Its `overrides`
block keeps its own text-preserving reader; do not merge readers if scalar
reading, duplicate keys or diagnostics would change.

### 93.2 Manifests: one validation path, keys once, documents until YAML is needed

1. **Remove `check_manifests`.** Its two lifecycle callers
   (`check_dev_components`, `install_components`) call `validate_component`
   and then `database_preflight` themselves, so the order (declarations,
   then the volume query) is visible where it matters. Do not add a new
   forwarding function.
2. **Compute Secret keys once in `check_selected_keys`:** the same keys for
   `mounts.check_keys` and `check_secret_keys`, keeping the MOUNTS error
   first. This is not a goal to compute Secret keys once per operation: the
   other calls (`check_templates`, `registrations.check_api_source`,
   `materialize`) see different representations or stages; change one only
   with that difference shown.
3. **`materialize` returns documents, not YAML text.** YAML is written where
   it is needed (`build/install.yaml`, the installed component YAML); image
   verification after `podman load` reads the documents directly. Preserve
   the production serialization failure boundary: today `yaml.safe_dump_all`
   runs in `materialize`, before `podman load`, the pending record, installed
   metadata and registrations. The final documents must still be serialized
   successfully before the installation attempt is persisted and live
   metadata or registrations change; serialize once and keep the text for
   writing if needed. Written bytes stay identical for the demo and the
   fixtures (check in particular that no shared object makes
   `yaml.safe_dump` write anchors); generated Secret values stay local to
   the operation and never appear in messages or object representations.
4. **Manifest reuse, analysis first.** After 93.1 a manifest is loaded twice
   per operation (configuration validation, effective documents). Reuse a
   loaded manifest only between stages that need the same representation;
   never mutate the manifests as written where checks depend on them
   (backlog 87 escapes, backlog 92's `version_container` on the originals)
   and never substitute twice. If reuse needs a new parameter through
   several layers, leave it.
5. **Checks repeated in `materialize`:** for each, record what it checks,
   whether that can have changed, and which failure it catches. Keep checks
   that need generated bytes, real file types or sizes, and symlink and
   confinement checks where files are read.

Not proposed: returning database bindings from `validate_component` to save
one traversal; it adds a tuple return for little gain. Revisit only if item 1
makes it free.

Implemented (2026-12-13), for the review:

- Items 1–3 as specified. `materialize` returns `(documents, volumes)`. Dev
  serializes all components once, after the cross-component link check and
  before import archives, the new registrations and `build/install.yaml` are
  written (it has already rewritten the dev config, removed the earlier dev
  registrations and possibly generated credentials, as on `main`);
  production serializes each component in `materialize_component_manifests`,
  after possible credential generation and before `podman load`, the pending
  record, metadata and registrations (regression tests in
  `test_validation_order.py` fail when either dump moves later). Image verification reads the validated documents: `materialize`
  adds only Secrets and volume claims, so the Pods and images are the same.
  Production's `rendered` keeps the YAML text, which that boundary requires.
  Dev configurations are separate objects per component, so no object is
  shared across components and no anchors appear; the dev output of the demo
  (58 files) and the renamed product (46 files) was byte-identical before and
  after.
- Item 4, left as it is: `validate_component_config` reads the manifests as
  written (required placeholders, ConfigMaps) where the configuration is
  assembled (`component_defaults`, `install_checks`); `effective_documents`
  reads them again for substitution. Reuse would need the loaded manifests
  passed from those owners through `effective_config` and
  `validate_component`, a new parameter through several layers.
- Item 5: both checks stay in `materialize`, before generation.
  `check_secret_keys` there is not a repetition of `check_selected_keys`:
  `secret_keys` reads directory entries and treats a missing, not generated
  source as having unknown keys, so its result can change after the first
  check. A selected file can disappear (a regression found in review: dev
  and install then wrote a Secret without the key the Pod selects), and the
  operation itself changes the files: `registrations.api_updates` generates
  an API secret, so a second Secret sharing that directory gets known keys
  only then. `check_component_file_sources` stays for the same reason:
  generation is a write and the component files can change after
  validation. Regression tests: `SelectedKeyRecheckTests`
  (`test_validation_order.py`) and
  `test_a_key_missing_from_a_source_generated_during_prepare_is_refused`
  (`test_api_registrations.py`). Only the duplicate computation inside
  `check_selected_keys` was removed. The checks that need the files themselves
  (`load_file_group`, Secret sizes, template values from file bytes) stay
  where the files are read.

### 93.3 Production install of one component

1. **Direct values for the one incoming component.** `install_components`
   builds `checked = {name: (effective, documents)}` and the stages loop over
   it or index `checked[name][1]`. Pass the component's config and documents
   directly through `apply_component_install` and its stages and to
   `validation.validate_bundle`. Keep collections where several components
   are real: installed descriptors, registration owners, changed owners,
   pending work, restart order, the dev catalog, and the tools' selection of
   several releases.
2. **Read the release descriptor once per command function** and reuse it
   locally (deploy.py:1184 and similar). No module-level cache: tests and
   tools use several roots in one process. Keep the release, effective,
   installed and retried descriptors distinct. Threading the product name
   through many calls to save `catalog.product_name` reads is not proposed.
3. **One `service_user()` and one Quadlet template check per install**,
   keeping the order: account and paths, pure declaration checks, then the
   user-manager query, then workload commands. The lifecycle functions own
   when the Quadlet check runs and call the one shared check; no
   `check_quadlets=False`-style parameter on `validate_component`. The
   chosen installation root is passed on where `service_user()` is reused.
4. **Lifecycle order unchanged.** Preserve the existing lifecycle order
   documented in backlog 75 under "Preserved contracts" and in
   `ARCHITECTURE.md`; check it against the code before and after the change.
   In particular, distinguish checking an existing pending record from
   creating a new one: a new installation attempt is persisted only after
   staging, materialization, image loading and image verification, and
   before installed metadata and live registrations are published.
   Uninstall is not in scope.
5. **Owners stay a collection.** An install of `orders` that changes both
   the gateway's route and Identity's client registration still updates and
   restarts both owners and leaves `inventory` untouched; a component name
   is never iterated as if it were a list (`set("orders")`).

Implemented (2026-12-13), for the review:

- Item 1: `install_components` passes the component's effective config and
  documents to `apply_component_install`, which passes them, with the
  component's name, to `install_preconditions`,
  `materialize_component_manifests` (returns one `(YAML text, volumes)`),
  `load_and_verify_images` and `write_component_units_and_imports`;
  `validation.validate_bundle` calls `install_preconditions(documents)`.
  `registrations.api_updates` keeps its collection form (dev passes every
  component); install gives it a one-entry mapping. Changed owners, pending
  work and the restart set stay collections: `restart_component_services`
  restarts `{name} | changed`.
- Item 2: `install_components` and `validate_bundle` read the release
  descriptor once and pass it to `install_checks(release, env_overrides)`,
  which derives the effective descriptor from it. Other command functions
  already read it once.
- Item 3: `service_user()` runs once per command; `production_environment`
  takes the root it selected (install, `init-config`, uninstall).
  `validate_component` no longer checks the Quadlet templates; each
  lifecycle function calls `check_quadlet_templates` itself: install and
  bundle `validate` once in `install_checks` (before the user-manager
  query), dev `prepare`, source `validate` and `init-config` once per
  component just before `validate_component`, where it ran before.
  Removed: the second template check in install and bundle `validate`
  (same function on the same files). Install renders both templates again
  for the files it writes, before generation: the network in
  `install_preconditions` (as before), and, after the review, the unit's
  `.kube` text in `apply_component_install` before
  `materialize_component_manifests` (it was rendered only when written, so a
  template changed after `install_checks` was found after the password,
  `podman load`, the pending record, metadata and registrations). The
  rendered text is passed to `write_component_units_and_imports`;
  regression test
  `test_unit_template_changed_after_the_first_check_stops_before_generation`.
- Item 4: lifecycle order unchanged (checked against the code before and
  after; `test_install_failures` and `test_validation_order` fail when the
  pending record moves before materialization or the image check).
- Item 5: covered by `test_exact_restart_sets_and_sibling_isolation`
  (renamed product). The production install of the renamed fixture (all
  five components, then `orders` with a route and a client change) wrote
  byte-identical state, Quadlets and registrations before and after, with
  the same restarts; the dev output of the demo (58 files) and the renamed
  product (46 files) is byte-identical.

### Acceptance criteria

| Case | Expected |
| --- | --- |
| Demo and renamed product, dev and production, with identical configuration, credentials, paths, input files and runtime conditions | Same `build/install.yaml`, installed YAML, Quadlets, registrations and credentials, byte for byte (only an intended text change in a message differs). Where credentials are generated independently or temporary roots differ, compare the relevant semantics and check credential retention separately; do not normalize unrelated differences away, and do not make generated credentials deterministic in product code |
| `SECRET_FILES`/`VOLUME_FILES` as a number, boolean or list in `config/dev.yaml` | `ERROR:` naming the file and group, exit 1, no traceback, nothing written, no host command |
| Invalid component config (dev, `init-config`, install, bundle `validate`) | Refused at the same point as today, with the same or a more specific message |
| Install with a config error that `install_checks` or `validate_component_config` detects today | Refused before the user-manager query and before any write |
| Dev prepare with an error in the last component | No earlier component's config, credentials or `build/install.yaml` is changed |
| `init-config` with `@@$NAME@@` and `@@@@` values | Written unresolved and escaped as today; the exported value is not frozen into the file |
| Install of `orders` that changes the gateway route and Identity's client registration | Both owners updated and restarted; `inventory` untouched |
| `validate` (source and bundle) | No Podman, systemd, generation or writes |
| Existing database volume, missing password | Refused before generation; a failed inspection is not absence |
| Missing Secret key, MOUNTS secret file | Same refusals and MOUNTS-first message |
| `@@$NAME@@`, `@@@@` in ENVIRONMENT, MOUNTS, ConfigMaps | Resolved once; escapes stay literal |
| Dev without `VERSION` or Git (backlogs 89, 90) | Unchanged |
| Backlog 92 in dev (void since backlog 95.1 removed 92 part 1) | `build/install.yaml` keeps the annotation on the same Pod with unchanged Pod and container names; the same `<component>_version.txt` files; none for a component without the annotation |
| Backlog 92 in bundles | An invalid version-container annotation in an unselected component still refuses a partial bundle build before any output (void since backlog 95.1 removed the annotation check) |
| Interrupted install and uninstall, resumed in a new process | Unchanged pending, owner and completion behaviour |
| Builds of one version (88), target environments (85), configuration-only upgrade | Unchanged |

Tests: use the existing fixtures (temporary checkout, renamed product,
lifecycle and fresh-process retry); compare generated files and state, not
call counts or function names. Regression tests for confirmed defects (the
dev.yaml file groups) fail on the code before the change.
Behaviour-preservation tests pass before and after; show their sensitivity
with focused negative cases or temporary mutations where practical, not by
coupling them to the old implementation. Run `python3 -B tests/run.py all`,
`python3 -B tests/run.py platform --isolate`, the
acceptance-harness tests and the contributor checks of `tests/README.md`
(ruff, ruff format, pyright, vermin, ShellCheck, `git diff --check`), and
report existing findings separately from new ones.

Lab: 93.1 and 93.2 need the normal scenario (with the backlog 90 steps) and
`--renamed-product`; 93.2 also `--whoami` (ENVIRONMENT, MOUNTS, owner YAML).
93.3 needs the full matrix of `acceptance/RESULTS.md`, since it changes the
production install every scenario uses; run it on the finished, reviewed
delivery, not on each commit within the part. No new lab scenario.

Documentation: update `ARCHITECTURE.md` in the same part as the code it
describes, at least `effective_config` validating (93.1), `materialize`
returning YAML, `check_manifests` and the materialization sequence diagram
(93.2), and production's manifest check (93.3), together with the review
guide's contracts and known gaps.

Report per part as AGENTS.md and the review guide require, plus: the data
flow before and after, each removed check or read with the boundary that
still catches its failure, each check deliberately kept and why, and the
production line count before and after.

### Size (estimate, unverified)

| Part | Product code | Tests | Risk |
| --- | --- | --- | --- |
| 93.1 | 40–100 lines changed | 60–140 | Low |
| 93.2 | 80–180 changed | 60–150 | Medium |
| 93.3 | 90–180 changed | 50–130, mostly adjusted | Medium to high |

The estimates are guidance; no net line reduction is required.

### Considered and not taken

- **Reusing the catalog's dependency order** (`load_catalog` and
  `dev_settings` each compute it): two calls per operation, and returning
  ordered entries would change the order every other consumer sees. Not
  worth a contract change.
- **Small classes or named records for `checked`, `rendered` and
  registration results:** backlog 75 row B owns that question; 93.3 removes
  `checked` instead of naming it.
- **One combined YAML reader for `config/dev.yaml`:** the `overrides` block
  needs its text-preserving reader (`environment.TextLoader`).

## 92. Trace the application image build in dev and component bundles

**Superseded by backlog 95.1 (product owner, 2026-12-14); part 1 removed
by 95.1's implementation.** The need was
misunderstood: the offline copy needs traceability of the component
delivery (backlog 88's `<component>_version.txt` with the deployment
repository's Git hash), not the application's revision and build time from
image labels. Part 1 was reverted by 95.1 (95.1 lists what went); part 2 is
dropped. Decisions D1–D3, the application file, the selection annotation,
the label rules and the dev startup steps below no longer apply; backlog 88
is unchanged. The text below is the history of this item.

Status (before 2026-12-14): **part 1 (dev) implemented and lab-verified 2026-12-13
(`normal-4355031`, `whoami-4355031`); part 2 (bundles) not implemented** (product owner, 2026-12-12: the
decisions below, including D1–D3, MinVer support, a warning in dev, an error
in bundles and two separate implementations). Code map checked against
`a079bee`. Part 1: `render.version_container` (the selection rule, also in
the bundle build), `deployment/image_labels.py`, `dev/image_versions.py`
called by `dev/dev.sh up`, the demo's annotations, `WHOAMI_BACKEND_VER` and
labels in `dev/build-images.sh`; the normal scenario's `03-dev-up` and
`03-versionless-dev-up` check `build/versions/`
(`acceptance/application_files.py`). Not checked: the revision and time
formats the offline builds actually produce (their build scripts are not in
this repository); a mismatch goes back to the product owner. The original proposal and its first review notes are in the git
history.

### Need

After `./dev/dev.sh up`, a developer should be able to name the application
version, source commit and build time of the image each application
component runs. An operator should read the same from a component bundle and
from the installed release on an isolated host.

The offline copy of this project runs prebuilt application images from a
private registry. They are built in separate Git repositories, long before a
component is packaged; their build scripts already know the application
version (often from MinVer, with an explicit override), the Git revision and
the build time. The offline copy uses only the development workflow so far,
so the development part must be usable on its own. Neither the source
repository, Git, MinVer nor the application's sources may be needed to read
the information, in dev or on the target.

### What exists and what stays

Backlog 88 writes `<component>_version.txt` in every bundle root: the
effective component version, the deployment checkout's short hash (or
`--git-hash`) and the bundle build's local time. It describes the component
delivery and stays unchanged.

An application image and a component delivery answer different questions.
A configuration-only release keeps its image; two components can share one
image. In the demo at `a079bee`:

| Component | Component version | Application image | Image version |
| --- | --- | --- | --- |
| identity | 0.4.15 | demo-identity | 0.4.15 |
| app1, app2 | 0.4.13 | demo-todo-backend | 0.2.2 |
| app3 | 0.1.3 | demo-whoami-backend | 0.1.1 |
| help | 0.4.13 | demo-help | 0.4.13 |
| platform | 0.4.14 | nginx (stock) | 1.28-alpine |

### Decisions (product owner, 2026-12-12)

| Decision | Decided |
| --- | --- |
| D1 Files | Keep the backlog 88 root file. Add the application file at `build/versions/<component>_version.txt` in dev and `images/<component>_version.txt` in a bundle and the installed release |
| D2 Selection | One explicit Pod annotation per component names the ordinary container that represents the application |
| D3 Source | The application builder sets three standard OCI labels: `org.opencontainers.image.version` (application version), `org.opencontainers.image.revision` (source commit) and `org.opencontainers.image.created` (image build time) |
| Application version | Not the component grammar (it refuses MinVer's `1.2.4-alpha.0.5` and `1.2.3+ci.5`): non-empty text on one line, without whitespace or control characters; shown to people only, never compared |
| Revision | Full Git commit ID in the label (40 or 64 lowercase hexadecimal characters); its first 12 characters in the file |
| Build time | The label in UTC (`YYYY-MM-DDTHH:MM:SSZ`); the file shows `YYYY-MM-DDTHH:MM:SS`, UTC. The root file keeps local time; the documentation states the difference |
| Dev inspection | After the start, from the image IDs of the started containers |
| Missing or invalid labels | Dev: `WARNING:`, no file for that component, startup continues (exit 0). Bundle: `ERROR:`, the build is refused |
| Stock-only component | No application file (platform keeps only its root file) |
| Implementation | Two separately reviewed changes, dev first |

To check at the start of part 1: the revision and time formats the offline
builds actually produce; a mismatch with this table goes back to the product
owner.

### Application file

Two UTF-8 lines, each ending in LF, in the root file's layout:

```text
1.2.4-alpha.0.5.a1b2c3d4e5f6
2026-12-12T09:30:00
```

A bundle then holds both files:

```text
myproduct-app1-0.4.13-42/
    app1_version.txt          0.4.13.b296b84 / bundle build time (backlog 88)
    images/
        images.tar
        images.txt
        app1_version.txt      0.2.2.a1b2c3d4e5f6 / image build time (UTC)
```

For one image, the dev file and the bundle's application file are byte for
byte the same. Neither file is ever read back for a deployment decision.

### Selection (D2)

```yaml
apiVersion: v1
kind: Pod
metadata:
  name: app1-todo
  annotations:
    podman-offline.local/version-container: backend
spec:
  containers:
  - name: backend
    image: '@@LOCAL_REGISTRY@@/demo-todo-backend:@@TODO_BACKEND_VER@@'
```

Nothing in the current model singles out one container: app1 has a backend,
a frontend, init containers and PostgreSQL, and several may carry labels.
Pod annotations are already used and accepted by Podman
(`io.podman.annotations.init.container.type` in app1). Nothing is added to
`bundles.yaml` or `config.defaults.yaml`.

Rules, checked by `./deploy.sh validate` and every manifest reader (no Git,
no Podman): at most one annotation per component across its manifests; the
value names an ordinary container (not an init container) of the same Pod;
an empty, unknown or duplicate value is an `ERROR:` in dev and in a bundle
build. Without the annotation a component works as today. Demo
selections: identity `app`, app1 and app2 `backend`, app3 `backend`, help
`web`; platform none.

### Development startup (part 1)

`./dev/dev.sh up` keeps its order and adds steps 3, 5 and 6:

1. `./deploy.sh prepare`.
2. Create the network as today.
3. Remove `build/versions/`; it holds only these generated files.
4. `podman kube play --replace` as today.
5. For each selected container, read the image ID from the started
   container, then that image's labels.
6. Write the files into a new directory that replaces `build/versions/`.

A failed start leaves no file; a moved tag cannot mislead, since the ID comes
from the running container. An unchanged image gives the same file again.
The logic is a Python command called once from `dev/dev.sh`, not shell.

Warning example:

```text
WARNING: identity: image registry.example.no/identity:1.4.0 is missing
org.opencontainers.image.revision; no identity_version.txt was written.
Rebuild the image with the three OCI labels (docs/COMPONENTS.md).
```

The demo's `dev/build-images.sh` sets the labels from the existing version
inputs (`@@COMPONENT_VERSION@@` for identity and help, `TODO_BACKEND_VER`,
and a new `WHOAMI_BACKEND_VER` in `config/images.yaml` for the literal
`0.1.1`), the checkout's `git rev-parse HEAD` and the build time. The
PostgreSQL retag and stock images are unchanged.

### Bundling (part 2)

`bundle.build_release` writes `images/<component>_version.txt` for a
component with a selection, before `checksums.sha256` and the signature, so
the existing integrity checks and `rpms.bundle_content` cover it (no
`rpms.py` change expected). Missing or invalid labels refuse the build with
`ERROR:` naming component, container, image, label and fix; no archive is
published. Requirement (decided): the file describes the image actually
packaged in `images/images.tar`, not only the image a reference named at
some earlier moment. The technical solution is settled in part 2; one
starting point is `rpms.image_identity`, which already reads the archive's
`manifest.json`, whose `Config` entry names the image configuration with its
labels (the archive is streamed; the configuration may precede
`manifest.json`). A clean build needs no earlier dev run and never copies
dev output.

### Code map (`a079bee`)

| Location | Today | Change |
| --- | --- | --- |
| `dev/dev.sh` | `prepare`, network, `kube play` | Steps 3, 5, 6 (one Python call) |
| `dev/build-images.sh` | Builds demo images, retags PostgreSQL | OCI labels on demo builds |
| `components/*/manifests/` | Pods and images | Five annotations |
| `config/images.yaml` | Image variables | `WHOAMI_BACKEND_VER` |
| `deployment/render.py`, `validation.py` | Manifest reading and checks | Selection rule |
| New small module (or `render.py`) | – | Label checks and the two-line format, used by dev and bundle |
| `bundle.py` | Root file, `podman save -m`, checksums | Application file before checksums |
| `rpms.py` | `bundle_content`, `image_identity` | Expected unchanged; reuse the archive reading if chosen |

### Acceptance criteria

| Case | Expected |
| --- | --- |
| Valid labels, final, prerelease and MinVer versions (`1.2.4-alpha.0.5`, `1.2.3+ci.5`) | Correct two-line file, 12-character revision, UTC time |
| A missing or invalid label (version, revision, time; line breaks, spaces, control characters) | Dev: `WARNING:`, no file, exit 0; bundle: `ERROR:`, nothing published |
| Duplicate, empty, unknown or init-container selection | `ERROR:` from `validate`, dev and bundle |
| No selection; stock-only platform | Today's behaviour; no application file |
| app1: backend selected, frontend and init containers with labels | Only the backend's file |
| app1 and app2 share one image | Identical files |
| Retagged image; a tag moved after the start | The file follows the started container's image ID |
| Failed start; selection removed; repeated start | No stale file; unchanged image, unchanged file |
| Dev with a prebuilt registry image, no Git, no source `VERSION` | Correct file (backlog 89 preserved) |
| Clean bundle build, partial build, stale dev output | File from the packaged image |
| RPM wrap and install; same archive again; changed content, same build | File byte for byte; RPM reused; refused (backlog 88) |
| Configuration-only upgrade | Root file changes, application file does not |
| `validate` without Git or Podman | Unchanged contract |
| Renamed product and components | No demo names in code |

Expected values in tests are written out, not computed by the code under
test. End to end, the lab shows that an image built from application commit
A, pulled into deployment checkout B and later upgraded from C with
configuration only, keeps naming A in its application file while the root
file names B, then C.

### Out of scope

Changes to the backlog 88 release identity (versions, builds, ranges, RPM
names, markers, records, status), the tools RPM, a new development command or
configuration file, Git, MinVer or registry access on the target, versions
derived from tags or fallbacks, a full inventory or SBOM of every image, and
proof of source provenance (labels are the builder's declaration).

### Delivery

- **Part 1, dev:** selection rule, label checks and format, `dev/dev.sh`,
  demo labels and annotations, product tests, dev documentation
  (`README.md`, `docs/COMPONENTS.md`), and a real Podman dev run; backlog
  90's harness step can carry the versionless and prebuilt-image check.
- **Part 2, bundles:** the bundle file, harness assertions (`acceptance/`
  builds and the Identity builds 41 and 42, Whoami configuration-only
  upgrade, `--rpm-manual`), production documentation
  (`docs/PRODUCTION-INSTALL.md`, `ARCHITECTURE.md`, `docs/REVIEW_GUIDE.md`),
  and the lab runs.

Rough size, to be confirmed: part 1 about 120–200 lines of Python and shell
in 3–4 files, five manifest annotations and one `config/images.yaml` line,
250–400 test lines and about 60 documentation lines; part 2 about 30–60
lines in `bundle.py`, more if the labels are read from the archive, 100–200
harness lines and about 60 documentation lines.

## 91. A clear message when a tools module is missing

Status: **decided, not implemented** (product owner, 2026-12-12: approved
with the content record fix below and its build-path independence; found in
the `--rpm-manual` lab runs on `b296b84`).

### Need

When a file of the tools RPM is missing (the lab removes
`/usr/libexec/<product>-tools/admin.py`), `sudo <product>-admin` ends with
Python's own "can't open file '/usr/libexec/<product>-tools/admin.py': [Errno
2] No such file or directory" and exit 2. The manual
(`docs/PRODUCTION-INSTALL.md`, "Repair the tools") describes this symptom and
its `dnf reinstall` remedy, but the message itself does not follow the
operator message convention (`ERROR:` with what happened and what to do), and
an operator with limited Linux experience may not connect it to the manual.

### Scope to decide

- What the operator should see: for example one `ERROR:` line naming the
  missing file and pointing to "Repair the tools" in the manual.
- Where the check belongs: the command wrapper (`rpms.WRAPPER`, a two-line
  `sh` script) is the only part that runs before Python can read
  `admin.py` or `runtime.py`; it is part of the tools RPM, so a change needs
  a new `tools/VERSION`.
- The same applies to `<product>` (`runtime.py`) and to a missing shared
  module (`host.py`, `deployment/`), which fails later with a traceback.
- Keep it small: one `ERROR:` line, for example
  `ERROR: /usr/libexec/<product>-tools/admin.py is missing. Reinstall
  <product>-tools as described in "Repair the tools".`; the wrapper does not
  repeat the list of tools modules.

### The tools content record misses the generated files

Found in the product owner's review (2026-12-12): `rpms.tools_content()`
hashes `tools/VERSION` and the `TOOLS_FILES`, but not the files `rpms.py`
generates into the tools RPM: `WRAPPER` (the two commands), `TOOLS_SPEC` and
`GUARD` (the spec and its `%preun` erase guard). Changing only `WRAPPER`
leaves the fingerprint as it was (`40dfd8c48ac2…` before and after), so an
existing tools RPM is reused ("built before, same content") although its
content would differ. This breaks backlog 88's rule that one build has one
content, and this item changes exactly `WRAPPER`.

- Include the generated tools RPM content (`WRAPPER`, `TOOLS_SPEC`, `GUARD`,
  as written for the product) in `tools_content()`.
- A regression test that changes only `WRAPPER` (and one for the spec text)
  and expects the same `tools/VERSION` to be refused.
- The record must not depend on temporary build paths (product owner,
  2026-12-12): `TOOLS_SPEC` is written with the random staging directory
  (`{tree}`), so the record uses the spec text without it. A regression test
  builds the same tools content from two different temporary directories and
  expects the same record.
- Raise `tools/VERSION` in the implementation; the changed record refuses
  the published 0.3.9 otherwise.
- Component RPMs are built from the same `GUARD` and their own spec text,
  which `rpms.bundle_content` does not cover either; check whether the same
  gap applies there and fix it here or record it separately.

### Verification to adjust

- `acceptance/manual_run.py` step `10-manual-admin-broken` asserts today's
  raw symptom (no `ERROR:`, `admin.py` and "No such file or directory" in the
  output) and must assert the new message instead.
- The manual's symptom text under "Repair the tools".
- A product test of the wrapper's message, and the `--rpm-manual` lab runs.

## 90. Acceptance harness step for development without component VERSION files

Status: **done, lab-verified on `eaa4e0f` (2026-12-13)** (product
owner, 2026-12-12: approved as written; follow-up to backlog 89). The normal
scenario runs seven `03-versionless-*` steps after `03-dev-down`
(`acceptance/README.md`); `acceptance/test_versionless.py` covers them.
`normal-eaa4e0f` (132 steps) was CLEAN PASS
([latest results](acceptance/RESULTS.md)). An invalid or linked `VERSION`
still has product tests only (`docs/REVIEW_GUIDE.md` Known gaps).

### Need

Backlog 89 lets dev run without `components/<id>/VERSION`. On real Podman
this was verified once, manually, on `b296b84` (`acceptance/RESULTS.md` in
the git history, "Backlog 89 in these runs"): a clean export without `VERSION` files, one
literal image tag and one `config/images.yaml` variable, then
`./dev/build-images.sh`, `./dev/pull-images.sh`, `./dev/demo-credentials.sh`,
`./deploy.sh validate` and `prepare`, `./dev/dev.sh up` and
`dev/smoke-test.py` for app1 and app2, and the refusal of
`@@COMPONENT_VERSION@@` without `VERSION`. The lab's dev steps all use the
demo's `VERSION` files, so no scenario would catch a regression that makes
dev need them again.

### Scope

- One harness step (or a few) that repeats the manual check in a copy of the
  checkout on the DEV VM, without changing the product or the demo's
  `VERSION` files in the real checkout.
- Include what the manual check left out: `dev/seed-db.sh` and the app3
  whoami smoke test in that copy.
- Run it with prebuilt images and without Git or the application sources
  during startup, as the offline copy does (backlog 92's part 1 relies on
  the same check).
- Reuse the normal scenario and the existing smoke tests; no new lab
  scenario.
- Harness unit tests for the new steps, and a lab run.

Do it before or together with backlog 92's part 1. (Backlog 95.1 removes
92's check of `build/versions/` from these steps; the steps stay.)

When this is done, the backlog 89 row in `docs/REVIEW_GUIDE.md` Known gaps
can be removed or narrowed to what still has product tests only (an invalid
or linked `VERSION`).

## 89. Remove the mandatory component VERSION file requirement for development

Status: **done, lab-verified on `b296b84` (2026-12-12)**: all ten lab runs
CLEAN PASS and a separate DEV check without `VERSION` files on real Podman
(see [latest results](acceptance/RESULTS.md)). Dev without `VERSION` is a
normal-scenario harness check since backlog 90 (lab-verified on `eaa4e0f`).
Requirement and decisions D1–D3: product owner, 2026-12-11 (this item),
including the stricter link rule and the two simplifications (removing
`confined_file()` and `source_descriptors()`'s `env_overrides`). Product and
acceptance-harness tests pass. The code map
was made on `7a0953b`. Review of `087f080` fixed: `tools/host.py` stayed
byte for byte as published (a change alters the tools RPM's content and
needs a new `tools/VERSION`, backlog 88) until tools 0.3.9 updated its
comment to `deployment.common.VERSION`; and `dev/seed-db.sh` checks its component's directory
(`catalog.component_directory`). `acceptance/database_test.py` and
`bundle.manifest_images(<directory>)` read manifests they are given
without the catalog; both are test and harness helpers.

### Need

The project is also maintained in a separate offline copy. There, components
use prebuilt images from an internal registry, named by literal tags in the
manifests or by values from `config/images.yaml`; the existing build scripts
compute component versions with MinVer (overridable through `.env`) and know
the Git hash. The offline copy uses only the development environment so far;
bundles and RPMs come later. Both copies should run the same `deployment/`
code without a hand-maintained `components/<id>/VERSION` in the offline copy.
Backlog 88 already lets a production build give the version
(`./build-bundle.sh --version <component>=<version>`). What remained before
this item was that dev required every catalog component to have a valid
`VERSION` file, even when nothing in dev used it.

Product owner's model: a component works in dev without `VERSION` when its
manifests do not need the component version to name their images. Both

```yaml
image: registry.example.com/team/identity:1.2.1-rc.2
image: "@@REGISTRY@@/team/identity:@@IDENTITY_TAG@@"
```

work without `components/identity/VERSION`;
`image: "localhost/demo-identity:@@COMPONENT_VERSION@@"` still needs a valid
version, and without it the developer gets a message naming the component,
the manifest and the container that need it. Components with and without
`VERSION` can be in the same catalog.

### Requirements

1. `./deploy.sh validate`, `./deploy.sh prepare`, `./dev/dev.sh up`,
   `./dev/pull-images.sh` and `./dev/build-images.sh` work without `VERSION`
   files when no image field (container or init container) of the
   component uses `@@COMPONENT_VERSION@@`.
2. `dev/demo-credentials.sh` and every other reader of the source catalog
   follow the same rule; see the code map.
3. `@@COMPONENT_VERSION@@` keeps working in containers and init containers.
4. A version that is used is validated by backlog 88's rules (`X.Y.Z` or
   `X.Y.Z-<label>.<n>`, no leading zeros) with one grammar on the deployment
   side (D3).
5. Path protection stays at least as strong as today: every catalog
   component's directory must resolve inside the checkout (also when
   `components/` or a parent is a symlink), must not be a symlink, and must
   have a `manifests/` that is not a symlink and holds a `*.yaml`; this is
   checked before any of the component's files is read, whether or not a
   version is needed, by every command that reads a source component
   (`load_catalog`, and `dev/seed-db.sh` for its one component).
6. Dependencies are still derived from the catalog, and components are
   handled in dependency order (settings, validation, registrations).
7. Dev computes no version-based compatibility ranges between components of
   one checkout.
8. Registrations, nginx routes, Identity clients, API secrets, databases,
   mounts and environment overrides work as before.
9. Bundling still requires a valid effective version for every catalog
   component, built or not, because each bundle records dependency ranges.
   The effective version is the `--version` value when given, and only
   otherwise the `VERSION` file: a valid `--version` builds even with a
   missing, invalid or dangling file (as today); an invalid `--version` is
   refused without falling back to the file. A missing or invalid version
   is refused before any output, also in a partial build for a component
   that is not selected. (Replaced for partial builds by backlog 95.2,
   decided and implemented 2026-12-14: only the built components and their direct
   dependencies, whose versions enter the ranges, need a version.)
10. The GitHub demo works as before; its `VERSION` files stay.
11. Backlog 88's behaviour is unchanged: its test cases, expected results and
    lab scenarios stay valid. Test source may change only where a moved name
    is referenced (D3).

Out of scope: default versions (`0.0.0`, `1.0.0`, `dev`), new configuration
files, new dev options or environment variables for versions, new
`bundles.yaml` settings, MinVer or Git dependencies in the dev framework,
deriving the version from an image tag, a separate dev component model,
migration or compatibility code; and any change to the RPM format, delivery
identity, dependency-range semantics, production installation, upgrade
logic or installed metadata. `<component>_version.txt` stays build
traceability (backlog 88); dev neither needs nor parses it.

### When a VERSION file is read (D1)

| Situation | Result |
| --- | --- |
| Dev, no image uses `@@COMPONENT_VERSION@@`; `VERSION` missing, invalid or a symlink | accepted; the file is not read |
| Dev, `@@COMPONENT_VERSION@@` used; `VERSION` valid (also a prerelease) | accepted, the tag is the version |
| Dev, `@@COMPONENT_VERSION@@` used; `VERSION` missing, invalid, not UTF-8, unreadable or a symlink | refused |
| Bundle, valid `--version`; `VERSION` missing, invalid or dangling | accepted with the `--version` value |
| Bundle, invalid `--version`; `VERSION` valid | refused, no fallback |
| Bundle, no `--version`; `VERSION` missing, invalid or a symlink | refused before any output |

A consumed `VERSION` must be a regular file and not a symlink. Before this
item `confined_file` accepted a link that resolved inside the checkout; refusing
every consumed link is intentional and simpler, because the component
directory itself is then the confinement (requirement 5). The demo's
`VERSION` files are regular files.

### Current code (`7a0953b`)

- `deployment/deploy.py:406` `dev_settings()` calls
  `catalog.source_descriptors(common.ROOT, env_overrides)`. That compiles
  production descriptors: it reads and validates every component's
  `VERSION` (through `confined_file`), computes `requires` ranges with
  `compatible_range`, and is the only caller of `component_directory`
  (directory and `manifests/` checks). Dev reads only the role fields
  (`public_from`, `routes`, `clients`, `apis`, `accepts`, `api_secrets`)
  and relies on the dependency order, for example the gateway's public
  settings merged first (`deploy.py:427`). `name`, `product`, `version`,
  `build`, `identity` and the ranges are unused in dev.
  `registrations.registration_stage` reads `catalog.operator_config()` only
  without `configs`; dev passes `configs`.
- `deployment/catalog.py:230` `load_catalog()` returns the normalized
  entries with exactly those role fields (`requires` as a list of IDs,
  which `dependency_order` accepts), validated and checked for cycles, in
  `bundles.yaml` order (not dependency order). It reads each component's
  registration files (`catalog.py:247`) without checking the component
  directory first. Neither it nor `source_descriptors` checks the directory
  against the checkout root: a `components/` that is a symlink to an outside
  directory is caught today only by `confined_file` on `VERSION`
  (`catalog.py:659`), whose only caller is `source_descriptors`.
- `deployment/render.py:190` `component_version()` reads `VERSION` for
  `@@COMPONENT_VERSION@@` when no version is given (dev, `dev/*-images.sh`,
  `acceptance/database_test.py`). It checks only that the file exists, and
  relies on `source_descriptors` for validation and confinement. `render`
  cannot import `catalog` (catalog imports render; ARCHITECTURE.md
  describes the modules as free of circular imports).
- `deployment/validation.py:65` `validate_catalog()` calls
  `deploy.dev_settings()` and then `catalog.load_catalog()` again, only to
  print `derived_lines` and `api_secret_summary` (no harness step parses
  them; the parsed marker is `[OK] validated <component>;`).
- `bundle.py:98` `manifest_images()` without `versions` (used by
  `dev/pull-images.sh` and `dev/build-images.sh`) calls
  `catalog.source_descriptors(ROOT)` only for the component names; the image
  list is sorted by `render.find_images`. `bundle.build()` (`bundle.py:448`)
  keeps `source_descriptors(ROOT, versions=...)` and resolves every
  effective version before output.
- On the target, bundled manifests have literal images (`bundle.py:262`),
  so `component_version()` is not reached there.
- `catalog.VERSION` is also used as a regex: `rpms.py:339`
  (`tools_rpm_file` refuses a prerelease through the capture groups) and
  `acceptance/test_renamed.py:699` (grammar agreement with the harness).
- Other readers of the source catalog, none needing a version:
  `dev/demo-credentials.sh` and `acceptance/remote.sh:1436` (renamed-product
  credentials) call `dev_settings()` and `check_dev_components()`;
  `dev/seed_db.py:72` calls `catalog_components()`; `dev/dev.sh:15` calls
  `product_name()`; `acceptance/database_test.py` reads manifests through
  `render.load_manifest()`; `acceptance/renamed_product.py` and
  `acceptance/acceptance.py:318` read the demo's `VERSION` files for the lab
  scenarios and stay unchanged.

### Proposed solution

Dev uses the normalized catalog; only the production build compiles
descriptors and reads every component's version.

1. `catalog.load_catalog()` checks every listed component's directory
   (requirement 5) before reading its registration files: the directory
   resolves inside the checkout root, is not a symlink, and has a
   non-symlink `manifests/` with a `*.yaml`. This is `component_directory()`
   with the root check added, moved from `source_descriptors()`, so dev,
   bundling and `bundle.guarded_directories` share it.
2. `deploy.dev_settings()` uses `catalog.load_catalog(common.ROOT,
   env_overrides)` and returns those entries, and builds the settings, in
   `catalog.dependency_order()`. No consumer changes: they read only role
   fields.
3. `validation.validate_catalog()` uses the entries from `dev_settings()`
   and drops its second `load_catalog()` call. The derived lines then
   follow dependency order.
4. `bundle.manifest_images()` without `versions` takes its names from
   `catalog.load_catalog(ROOT)`.
5. `render.component_version()` becomes the one reader of a source
   component's `VERSION`: a regular file, not a symlink, UTF-8, one valid
   version, without echoing the file's content. `catalog.source_descriptors()`
   calls it for every component without a `--version` value, after
   validating the given values. `confined_file()` then has no caller and is
   removed. Messages:
   - dev (from the image): "`<manifest>`: container `<name>` of component
     `<id>` uses @@COMPONENT_VERSION@@: create `components/<id>/VERSION`
     with a version such as 1.2.3 or 1.2.3-rc.1, or use an explicit image
     tag";
   - bundling (no image needed to name it): "component `<id>` needs a
     version: create `components/<id>/VERSION` with a valid version or give
     `--version <id>=<version>`".
   Both say whether the file is missing, a symlink, unreadable or invalid.
6. D3: the grammar (`NUMBER`, `VERSION`) moves to `deployment/common.py`;
   `catalog.version_number()` stays in `catalog.py` and matches
   `common.VERSION`. The new reader, `rpms.py` and
   `acceptance/test_renamed.py` use `common.VERSION`. Comparisons in
   `deploy.py` and `registrations.py` and backlog 88's ordering tests keep
   calling `catalog.version_number()`.
7. `source_descriptors()` loses its `env_overrides` parameter: dev was its
   only caller with it, and production descriptors stay environment-neutral
   (backlog 85).

No new parameter, mode flag, abstraction or file.

### Decisions (product owner, 2026-12-11)

- **D1. Read a `VERSION` file only when it is used.** Decided: yes, with the table above. Dev ignores an unused file, even
  an invalid one; bundling reads it only without `--version`. Directory
  confinement applies regardless.
- **D2. No compatibility ranges in dev.** Decided: yes. Ranges
  protect independently delivered bundles; dev runs one checkout, and no dev
  consumer uses them.
- **D3. Only the version grammar moves to `deployment/common.py`.**
  Decided (the review's third option): move `NUMBER` and `VERSION`
  beside `common.ID` and `common.PRODUCT`; keep `version_number()`,
  `compatible_range()` and their callers in `catalog.py`, and
  `tools/host.py` as it is. One grammar, one reader, no circular import, the
  smallest port to the offline copy (backlog 88 asked to keep version
  parsing where it is). Rejected: moving the whole parser (about 15 call
  sites for no gain here) and a function-level import of `catalog` in
  `render` (a hidden circular import).

Consequence to note (no decision needed): bundling in the offline copy needs
`--version` for every catalog component without `VERSION`, also for
components that are not built (requirement 9); its build scripts already
compute these versions.

### Size

Production files: `deployment/catalog.py`, `deployment/deploy.py`,
`deployment/render.py`, `deployment/validation.py`, `deployment/common.py`,
`bundle.py`, `rpms.py` (one reference). Estimate: about 70–120 changed
production lines; `confined_file()`, one catalog read, the `VERSION` reading
in `source_descriptors()`'s loop and its `env_overrides` parameter go.
Tests: about 150–300 lines in the existing modules and fixtures
(`tests/helpers/product_fixture.py`, `tests/helpers/image_fixture.py`,
`test_catalog.py`, `test_image_variables.py`, `test_bundle.py`,
`test_public_origin_hosts.py`, `tests/demo_tests/test_components_demo.py`);
several fixtures create `VERSION`, so tests remove it explicitly. One harness
reference (`acceptance/test_renamed.py`). Documentation: about 40–80 lines.

### Documentation and review guide contracts to adjust

- `docs/REVIEW_GUIDE.md`: "Component versions" (a version is required where
  it is used: a production build and `@@COMPONENT_VERSION@@`; one reader;
  the precedence of `--version`), "Image references" (the dev refusal
  names component, manifest, container, path and action), "Catalog" (dev
  uses `load_catalog` entries in dependency order; the directory checks are
  there; `source_descriptors` is the production build's), and check
  "Operator messages", "Validation", "Independent images" and "Component
  dev config"; remove the backlog 89 row from Known gaps.
- `ARCHITECTURE.md` (the catalog steps: directory checks in `load_catalog`,
  descriptors only for production builds).
- `docs/COMPONENTS.md`: "Versions and upgrades", the `COMPONENT_VERSION` row,
  "Image versions", "Converting a service" (`VERSION` only when needed) and
  the add-a-component steps.
- `README.md` (component layout; "Registry addresses and shared versions":
  when a local `VERSION` is needed).
- `bundles.yaml` and `config/images.yaml` header comments.
- `acceptance/README.md` (the statement that every component has a
  `VERSION` applies to the shipped demo and its release scenarios);
  `acceptance/acceptance.py:40` (grammar location comment).
- `deployment/registrations.py` docstring of `known` (dev passes normalized
  entries).

### Acceptance criteria

Product tests in temporary checkouts (existing fixtures), at least:

| Case | Expected |
| --- | --- |
| One component without `VERSION`, literal registry image | validate and prepare accepted |
| Every component without `VERSION` | accepted |
| Components with and without `VERSION` mixed | accepted |
| Image variables from `config/images.yaml`, no `VERSION` | accepted |
| Unused `VERSION` invalid, or a symlink | accepted, not read (D1) |
| `@@COMPONENT_VERSION@@` with a valid and with a prerelease `VERSION` | accepted, tag is the version |
| `@@COMPONENT_VERSION@@` without `VERSION` | refused naming component, manifest, container, path and action, through `./deploy.sh validate` and `prepare` |
| `@@COMPONENT_VERSION@@` with `01.2.3`, `1.2`, invalid UTF-8, an unreadable file, a symlink | refused, the content not echoed, no traceback |
| An init container as the only consumer of `@@COMPONENT_VERSION@@` | the same rules; the refusal names the init container |
| `components/` a symlink to a directory outside the checkout | refused before any component file is read |
| A symlinked component directory; a symlinked or empty `manifests/` | each refused |
| Gateway, Identity and dependents listed in reverse dependency order, without `VERSION` | the same order, public settings and registrations as with `VERSION` |
| `dev/demo-credentials.sh` preflight without `VERSION`, literal images | succeeds before issuing anything |
| `dev/build-images.sh` and `dev/pull-images.sh` (recording Podman stub, a registry image and a local demo image) with and without `VERSION` | identical nonempty image lists and commands |
| The same helpers with a needed version missing | refused before any image operation |
| Bundle without `VERSION` and without `--version` | refused before any output |
| Partial bundle, an unselected component without a valid version | refused before any output; then built with `--version` for it (replaced by backlog 95.2: built, unless the component is a direct dependency of a built one) |
| Valid `--version`, `VERSION` missing, invalid or dangling | built with the `--version` value |
| Invalid `--version`, `VERSION` valid | refused, no fallback |
| The demo with its `VERSION` files | unchanged (existing suite, renamed-product harness tests) |

Lab: no new scenario. The existing matrix runs dev and every bundle build
with the demo's `VERSION` files. A normal run (demo, credentials, validation,
dev startup) and an `--identity-only` run (backlog 88's builds and upgrade)
on the implementing commit show requirements 10 and 11; a
`--renamed-product` run is optional. Dev without `VERSION` changes only what
is read before Podman starts, so the temporary-checkout tests are its
evidence.

## 88. Several builds of the same component version

Status: **done, lab-verified on `01e4ded` (2026-12-11) and again on
`b296b84` (2026-12-12)** (requirement and decisions: product owner,
2026-12-10). All ten lab runs, including
`--identity-only` (Identity build 41 → 42) and both `--rpm-manual` profiles,
were CLEAN PASS; see [latest results](acceptance/RESULTS.md) for the
remaining gaps.
The changes are to be carried over later to an older offline copy of this
repository, so keep the diff small, keep version parsing and comparison
where the project already has it, and add no target-host dependencies.
The map of current assumptions below was made on `f4dfd69` and reviewed on
`ab86f85`; check it again before implementing.

### Need

Each component is upgraded independently. During testing a component
version, for example Identity `1.2.1-rc.2`, must be deliverable several
times with different Git hashes without raising the component version by
hand. A new Identity delivery must not require new versions of the other
components. In the offline environment ready-made images come from a
registry and their tag is in the manifest; this item is about the version of
the component bundle and its RPM, and must also work for a component that
uses a ready-made image.

### Build information to keep

The offline build step already knows `COMPONENT_VERSION` and `GIT_HASH`. For
Identity, `IDENTITY_VERSION` may override the value; otherwise MinVer
computes it with the component's tag prefix. Reuse that computed value;
MinVer and Git are needed only on the build side. This repository has no
MinVer step: its component version is `components/<id>/VERSION`.

Every production bundle holds `<component>_version.txt` in its root, with
the name and two-line format the offline environment already uses:

```text
1.2.1-rc.2.a1b2c3d
2026-12-10T09:30:00
```

The first line is literally `${COMPONENT_VERSION}.${GIT_HASH}`; the second is
`date +"%Y-%m-%dT%T"`. The build step has the values separately, so nothing
parses them back out of this file. Maintaining `components/<id>/VERSION` by
hand in addition must not be necessary; a temporary `VERSION` generated by
the build step is acceptable if it makes the change substantially smaller and
never overwrites files in the developer's checkout.

### Required behavior

The component version says which program release a component belongs to. A
numeric build number tells published builds of the same version apart. Reuse
an increasing number from the build system when there is one; document how a
developer or an offline build job gives the number without CI. No separate
counter service.

| Installed Identity | Delivered Identity | Expected result |
| --- | --- | --- |
| 1.2.1-rc.2, build 41 | 1.2.1-rc.2, build 42, new Git hash | Build 42 is selected and installed |
| 1.2.1-rc.2, build 42 | Exactly the same delivery | Today's handling of a repeated install and retry is kept |
| 1.2.1-rc.2, build 42 | 1.2.1-rc.2, build 41 | Build 41 is not selected as an upgrade |
| 1.2.1-rc.2, build 42 | 1.2.1-rc.10, build 1 | rc.10 is newer |
| 1.2.1-rc.10, build 42 | 1.2.1, build 1 | The final release is newer |

Compare the component version first and the build number second. The Git hash
and the date are for traceability only. A component, component version and
build number still name exactly one delivery: publishing other content under
the same combination is refused.

### Constraints for a small implementation

- Reuse the RPM `Release` field for the build number. RPM and Python must
  order versions alike, also `rc.2`, `rc.10` and the final release; cover the
  MinVer formats the project actually uses.
- Carry the build number all the way to the target. Two builds of the same
  version must differ in package name and release path, in the choice of the
  newest delivery, in installation status and on retry; changing only the RPM
  file name is not enough. The operator must be able to see which build is
  installed.
- The component version stays the basis of compatibility between
  components: a new Identity build of the same version alone must not change
  app1's dependency range.
- Keep today's dev and image use. `validate` and `dev/dev.sh up` still work
  from a clean checkout after the documented preparation. Existing manifests
  with `@@COMPONENT_VERSION@@` still get the component version; an explicit
  image name with a tag is used as written.
- No general refactoring and no new target dependencies. `tools/VERSION`
  keeps versioning the administration tools separately (tools RPM `Release:
  1` as today).

### Where the version alone identifies a delivery today (on `f4dfd69`)

Checked again by an independent review on `ab86f85` (only `BACKLOG.md` and
the guide changed since `f4dfd69`). The review kept the main design: a
separate numeric build field, the component version alone for dependencies,
and one RPM and release directory per build.

Format. Only `major.minor.patch` is accepted anywhere, so `1.2.1-rc.2` is
refused before any of the rest matters: `catalog.version_number` (build,
descriptors, `bundle.yaml`, status markers, dependency ranges;
`compatible_range` unpacks exactly three parts) and, in the tools RPM,
`host.VERSION` and `host.version_key`. These are two parsers of the same
rule; the tools RPM ships only `deployment/arguments.py` and `output.py`, not
`catalog.py` (`rpms.TOOLS_FILES`).

Build side:

1. `catalog.source_descriptors` reads `components/<id>/VERSION` and derives
   every dependency range from it (`compatible_range`). The guide's contract
   "Component versions" says no override exists. A dependent's range is thus
   computed from the dependency's version in the checkout: with `0.4.15` in
   `components/identity/VERSION`, app1 records `min: 0.4.15, before: 0.5.0`
   and refuses an Identity `1.2.1-rc.2` built by MinVer.
2. `render.component_version` gives `@@COMPONENT_VERSION@@` from the same
   file, read separately from step 1 (validate, prepare, dev, pull/build
   helpers, `bundle.py`). An explicit version for the descriptor alone would
   give a correctly named bundle with the wrong image tag.
3. `bundle.build`/`build_release`: compiles the whole catalog even for one
   component; release directory and archive
   `<product>-<component>-<version>[-offline.tar.gz]`, the informational root
   `VERSION`, and `bundle.yaml`'s `version`. No `<component>_version.txt`. A
   component-only build leaves `dist/current-bundles.txt` unchanged on
   purpose, and the archive and its `.sha256` are overwritten before any
   publication check.
4. `rpms.build` and `build_rpm` are a separate command: they read the catalog
   again and construct the archive name from the source version, so they can
   wrap another archive than the one just built. Package name
   `<product>-<component>-<version>`, `Version: <version>`, `Release: 1`, file
   `<name>-<version>-1.noarch.rpm`, tree under
   `/var/lib/<product>/releases/<name>`; `check_release` matches
   product/name/version.
5. `rpms.built_or_reused` keys "one version, one content" on the RPM file
   name and can only detect a conflict while the earlier RPM is still in
   `dist/rpm/` of that build host. `bundle_content` hashes the release files
   from `checksums.sha256` but normalizes the image archive (image IDs and
   layers) and leaves out the dependency ranges in `requires`.

Target side:

6. `host.component_of` recognises a release by the name suffix
   `-<version>`, compared directly with `%{VERSION}`; `QUERY` and `Package`
   carry no `%{RELEASE}`; `host.newest_releases` orders by version only.
7. `admin.select`: newest per component, "older than installed" and "same
   name and version with other content" are by version only. Two incoming
   RPMs with the same identity but other content: the loop keeps the first
   before any content is compared (confirmed by calling `select` with two
   candidates and no installed packages). An older package that is still
   installed is reported as installed before the downgrade check.
   `admin.content` compares the real file digests (also a version file and
   `checksums.sha256`). `keep_reason` and `runtime_report` (retirement)
   compare and validate versions only. `admin.remove` already authorizes the
   full N-V-R.
8. `admin.install_packages` runs `dnf install`. For an ordinary package with
   the same Name, dnf replaces the installed one, removing build 41's tree in
   the same transaction; the `%preun` guard only asks for authorization when
   the last instance goes. That breaks "versions install side by side and the
   running one keeps its release tree" (`rpms.py` docstring) and
   administrator-controlled retirement. `installonlypkgs` would allow several
   instances of one name, but removal and its after-check work by package
   name today. A distinct Name and release directory per build is the
   smaller change.
9. `runtime.releases` picks the newest release by version;
   `runtime.complete` and the `versions` map compare versions only, so a
   completed 1.2.1-rc.2 build 41 reports build 42 as "[OK] ... is installed"
   and never installs it.
10. `deploy`: the marker `state/installed/<id>` holds only the version;
    `check_not_downgrade` compares versions only; `environment_applied`
    compares the version, the whole descriptor and the recorded environment
    effect, so it skips build 42 only if the descriptor does not differ.
11. `registrations.begin_install` and `apply_registration_updates`: the
    pending record names the version whose files an attempt publishes; a
    resumed attempt is taken over when the version differs. During an
    install the completed build can be 41 while the recorded one is 42.
12. `status`: `marker_version`, `status --json` (`version`,
    `recorded_version`) and the `COMPONENT VERSION ...` table show no build;
    completed and recorded builds must be shown separately, still from the
    installed state.
13. Dependency checks (`deploy.check_version_requirement`,
    `runtime.compatible`) use component versions, both when app1 is
    installed and when a new Identity is checked against an installed app1:
    keep, but accept the prerelease format.
14. Journal and uninstall: `cli` journal subjects name the bundle version a
    command ran from (`deploy.sh ... (bundle <version>)`); `uninstall`
    reports and records the removed installed version
    (`deploy.uninstall`, the uninstall record). With two builds of one
    version both are ambiguous.
15. Paper manual: `docs/PRODUCTION-INSTALL.md` (remove a component) tells the
    operator to pick a release directory by `<version>`;
    `acceptance/manual_run.py` checks the exact status header.

Demo catalog: app1 requires Identity `min: 0.4.15, before: 0.5.0`, so a
delivery of only Identity `1.2.1-rc.2` to today's demo installation is
refused, correctly. The runtime command runs `status` from the first
component's own release, which reads every installed descriptor with an
exact field list: an old release refuses a descriptor with a new `build`
field.

Acceptance harness: `acceptance.bundle_versions` silently ignores a
`dist/current-bundles.txt` line it does not recognise (a name with
`1.2.1-rc.2-42` drops Identity without an error); `transfer()` constructs the
RPM name with `-1`; `remote.sh` skips the RPM build when the file name
already exists; the Identity probe looks for the component version in the
running program, which is the same in builds 41 and 42.

Other tests that assume it: `tests/platform_tests/test_rpms.py`,
`test_admin.py`, `test_status.py`, `test_retry.py`, `test_deploy.py`,
`test_catalog.py`, `test_image_variables.py`, `test_suite_layout.py`;
`acceptance/remote.sh` (parses "downgrade refused", builds upgraded
releases), `acceptance/test_release_builders.py`, `seed_upgrade.py`.
Documents: the guide's contracts "Component versions", "Image references"
("a release with changed images needs a new component `VERSION`"), "Host
preparation", "Catalog" and the paper-manual contract;
`docs/RPM-DELIVERY-PLAN.md`, `docs/PRODUCTION-INSTALL.md`,
`docs/COMPONENTS.md`, `README.md` (immutable published image tags).

### Design

The main design was kept after review; the decisions below settle its open
points. Implementation details not named there remain proposals.

- One delivery identity: component, version, build. Store the build as its own
  field next to the version wherever the version is stored for a delivery
  (descriptor, installed marker, pending record, uninstall record, status
  JSON) rather than joining them into one string, so dependency ranges keep
  using the version. The build number is a positive decimal integer without
  leading zeros.
- One ordering key `(version key, build)`. The version key accepts `X.Y.Z`
  and the prerelease forms decided in decision 3, numeric
  identifiers compared as numbers, a final release after its prereleases;
  other forms are refused instead of guessed. Keep the two small parsers
  (`catalog` for releases, `host` for tools: the tools RPM does not ship
  `catalog.py`) and run one shared table of cases against both; that is
  easier to carry over than moving modules.
- Build: resolve the effective version of every catalog component once for
  the build and use it for the descriptors, every dependent's dependency
  ranges and `@@COMPONENT_VERSION@@`. The build step takes an explicit
  version per component, for the built components and their dependencies
  alike, and the build number and Git hash for the built components
  (decision 2); the offline repository's existing script computes each
  version the same way (MinVer with the component's tag prefix,
  `IDENTITY_VERSION` overriding Identity's). A component without an
  explicit version keeps `components/<id>/VERSION`, so `validate` and dev do
  not change. `bundle.build_release` writes
  `<component>_version.txt` from the given values; its date is the date of
  the original build.
- Hand-over to RPM: pass the exact archive the selected build produced to
  RPM packaging; read version and build from its checked descriptor and
  verify the archive name and checksum, instead of reconstructing the name
  from the source version. A component-only build must work with builds 41
  and 42 both present and an unchanged `current-bundles.txt`.
- RPM: Name `<product>-<component>-<version>-<build>` and the same release
  directory; `Version:` the component version with `-` written as `~`
  (`1.2.1~rc.2`); `Release: <build>`. The receiver queries Name, Version and
  Release for delivered and installed RPMs, converts the supported RPM
  prerelease spelling back to the component version, and validates the exact
  name suffix and owned path (also for a hyphenated component ID). The tools
  package keeps its existing naming rule.
- Publication: published artifacts are kept where decision 5 says, so reuse
  of a build number is detected also from a clean build job. Refuse other
  content for the same product, component, version and build before replacing
  a published artifact, and before selecting among duplicate incoming RPMs.
  Keep the existing image and dependency-range rules of the build
  fingerprint (revised by backlog 95 decisions 2 and 7, to take effect with
  95.3: the ranges enter the record and the time line leaves it on the
  build side). Retry and re-delivery use the same finished RPM; a
  publication with changed bytes gets a new build number. (Ignoring the date
  line only in `bundle_content` would decide differently on the build host
  and on the target, where `admin.content` compares real file digests.)
- Images: a new build may reuse an unchanged image. When image content
  changes, the component may select a new explicit immutable image tag while
  keeping its component version; `@@COMPONENT_VERSION@@` stays the component
  version for both builds. No `@@BUILD_NUMBER@@`.
- Lifecycle messages: journal lines name the executing delivery (version and
  build); uninstall results name the removed delivery; the uninstall record
  survives retry. The operator still runs the same admin and runtime
  commands.
- Tools: the first rollout of changed admin/runtime tools raises
  `tools/VERSION` once; component rebuilds never raise it (`rpms.py`
  contract).

### Decisions (product owner, 2026-12-10)

The product owner adopted the review's recommendations; decisions 5 and 6
take the smallest variant that keeps today's mechanisms.

1. **Version source.** `components/<id>/VERSION` stays in this repository
   for clean dev and `validate`. A production build gets the explicit
   component version from the existing `.env`/MinVer script (including
   `IDENTITY_VERSION` for Identity). The implementation updates the guide's
   contract "Component versions", which forbids any override today.
2. **Build arguments.** The existing scripts pass `./build-bundle.sh`
   (argparse options) an explicit effective version per component, as
   `<component>=<version>` (for example `--version identity=1.2.1-rc.2`,
   repeatable, each component at most once, only catalog components). This
   is the one mechanism for every component: the components being built and
   the dependencies whose version enters their dependency ranges, so app1
   built alone records a range that accepts the Identity version actually
   delivered. A component without an explicit version uses
   `components/<id>/VERSION`. Build number and Git hash apply only to the
   components being built. The build instructions document where the
   scripts get each version. The build number is always given (a positive decimal integer
   without leading zeros; CI passes its increasing run number, a developer
   or offline job gives the next unused number by hand); no counter service.
   *Revised by [item 103](#103-make-the-build-number-optional-for-component-builds):
   the number may be omitted and is then 1; every release still has one.*
   A full build gives every built component the one build number. Without an explicit
   Git hash the build step uses the short hash of the checkout's `HEAD`
   (Git is needed only on the build side).
3. **Prerelease formats.** The final version `X.Y.Z` and the prerelease
   forms actually delivered: `X.Y.Z-<label>.<n>` (for example `rc.2`). The
   MinVer command in use passes `-i`, which turns off the automatic height
   suffix, so `alpha.0.<n>` is not supported until a real tag, override or
   other build job produces it. Any other form is refused.
4. **Date and repeated builds.** The date line is the original build's date.
   Retry and re-delivery reuse the same finished artifact; bytes that change
   get a new build number. The same rule holds on the build host and the
   target, so the date line is not excluded from any content comparison.
   (Refined by backlog 95 decision 2, to take effect with 95.3: on the
   build side the time line is left out of the content identity, so a retry
   with otherwise identical content completes under the same build number;
   a published RPM is still reused unchanged. The target is unaffected.)
5. **Where published artifacts are kept.** `dist/rpm/` stays the
   publication record, as today: it keeps every RPM ever built with its
   content record, and the RPM step refuses other content under an existing
   name. A build job that starts from a clean checkout restores or keeps
   `dist/rpm/` (for example on a persistent volume) before
   `./build-rpms.sh`; without it, reuse of a build number is not detected on
   the build side, only by `<product>-admin` against an installed package.
   Document this in the build instructions.
6. **Older build still installed.** Delivering an older build whose RPM is
   still installed with the same content gives today's "already installed"
   (`[OK] ... is installed`); after retirement it is refused as older than
   installed. In neither case does the runtime command activate it.

### Verification

Ordering: run the same cases against both Python parsers and RPM's EVR
comparator on the build or lab host: build 9 against 10, `rc.2` against
`rc.10`, final against prerelease, and the existing 0.x dependency upper
bound. The order of `rpm -q` output is not evidence, and no
version-comparison tool is needed on the installation target.

Product/unit tests: build output (`<component>_version.txt`, bundle and RPM
names, `Release`, the effective version in the descriptor, ranges and image
tags); app1 built alone with an explicit Identity version different from the
checkout's `components/identity/VERSION` records a range that accepts that
version, and a dependency without an explicit version keeps its checkout
`VERSION`; an unknown or repeated component in `--version` is refused; the RPM step wrapping the exact archive of a component-only build with
41 and 42 both present; the receiver's parsing of Name/Version/Release,
including a hyphenated component ID; `admin.select` (newer build installed,
same delivery kept or reinstalled after `rpm -V`, two conflicting candidates
on a fresh host refused, a retained earlier build output with other content
refused); runtime, `deploy` and `status` deciding by version and build;
dependency ranges unchanged by a new build; `@@COMPONENT_VERSION@@` and an
explicit registry image both used as written; source `validate` and
`dev/dev.sh up` after the documented preparation with no production build
inputs.

Interruption: interrupt build 42 after its descriptor is recorded and before
its completion marker. Expect completed build 41, recorded build 42 and
incomplete status. Run admin and verify both trees remain. Retry from a
fresh process, verify build 42 is complete, then run admin again and verify
only build 41 is retired. Deliver build 41 both while its RPM is still
installed (expect "already installed") and after retirement (expect a
refusal as older); in neither case may runtime activate it (decision 6).

Real acceptance (the main test). Start from a complete build-aware product
whose app1 delivery records a dependency range that includes Identity
`1.2.1-rc.2` (dev/lab may start afresh before the first customer
installation). Build app1 through the ordinary production build with
Identity's effective version different from the checkout's
`components/identity/VERSION`, and verify app1's recorded range accepts it. Install Identity build 41 in that baseline, then deliver only
Identity build 42 with the same component version and another Git hash
through the ordinary flow (`<product>-admin`, then `<product>`). The harness
transfers the exact artifacts produced by the ordinary build commands and
fails on any unrecognised entry in the bundle list. Builds 41 and 42 have
independently observable payloads, and build 42 is verified through the
running service, not only through the status marker or
`identity_version.txt`. Record app1's installed delivery and container ID
before the upgrade and verify both afterwards. Also check `status` shows
build 42, the release holds the right `identity_version.txt`, the
interruption case above, and refusal of other content under the same build
number. Update the paper manual's release-directory example, its status
header and the executable manual checks.

### Handover

The final report lists the production files that had to change and why,
separately from tests, documentation and demo changes, and provides a bounded
diff to start from in the offline repository.

## 87. A literal `@@` in templates: `@@@@`

Status: **implemented, code review approved, and lab-verified on `3da4d97`
(`main`)** (requirement: product owner, 2026-11-12). All ten lab runs were
CLEAN PASS ([RESULTS](acceptance/RESULTS.md)); `--whoami`'s `10-variables`
found escaped text in an `ENVIRONMENT` override exactly as literal `@@` in
the running container. `--whoami`'s `10-mounts` on `4c8a580` and again on `5c64fd1` (CLEAN PASS)
found escaped text in a `MOUNTS` file of a newer app3 as literal `@@` in the
running container; harness tests show that both steps fail on wrong
results. Product tests only: `ConfigMap` and manifest text, and bundles. Tests:
`tests/platform_tests/test_template_escapes.py`. Shares the parser with
[item 86](#86-process-environment-variables-in-placeholders-name). Review
fixes (on `1219bb1`): `check_unresolved` refuses any `@@` in a key (a key is
never filled in), as the old output check did; the renamed-product
generator renames and drops only real `@@secret:...@@` references
(`templates.PART`), never escaped text. Second review (on `b3a018e`): a
`ConfigMap` data value that is not text (a list or map) is checked like any
other value, as the old output check did. Third review (on `841a3dd`): only
the document itself is a `ConfigMap`; a nested `kind: ConfigMap` mapping is
an ordinary value (`check_unresolved` for the document, `check_values`
below it).

**Decision (product owner, 2026-11-12).** In template text `@@@@` is the
literal `@@`, and nothing else is: one rule, no other escape syntax, flag or
migration. The escaped output is never read as a placeholder again.

| Template text | Output |
| --- | --- |
| `SELECT @@@@VERSION;` | `SELECT @@VERSION;` |
| `@@@@NAME@@@@` | `@@NAME@@` |
| `@@@@$HOSTNAME@@@@` | `@@$HOSTNAME@@` |
| `@@@@secret:db/password@@@@` | `@@secret:db/password@@` |
| `Literal @@@@NAME@@@@; configured value @@NAME@@` (with `NAME: example`) | `Literal @@NAME@@; configured value example` |

The escaped names are not looked up and no secret is read.

### How it is read

One pattern, `templates.PART` (`@@@@|@@(.*?)@@`), reads a template once,
left to right; at each `@@` it tries the escape before a placeholder.
`substitute` writes `@@` for an escape and the value for a placeholder,
and its output is never scanned again. Runs of `@` are therefore fixed:
four are `@@`, eight are `@@@@`, six are `@@` and a stray `@@`, which is a
malformed placeholder. A `@@` that is neither an escape nor part of a
placeholder stays malformed; an unknown placeholder stays refused.

An inserted value (a setting, an exported variable, a secret, an image
variable) is never template source, so it cannot carry an escape: a value
that holds `@@` is refused where it is inserted, as before. Escaping makes
the characters literal; each place's own rules still apply (an image
reference still may not contain `@@`).

The check for unfilled placeholders reads the **source**, not the output
(`render.check_unresolved` instead of searching the rendered YAML for
`@@`): the output may now hold a literal `@@`. It refuses the same
placeholders as before: any not a whole value outside `ConfigMap` data.

### Templates and plain contents

Templates (the escape applies): settings (top-level text, read for
`@@$NAME@@`), `ENVIRONMENT` lines and overrides, `ConfigMap` data text,
other manifest text (only escapes there; placeholders stay whole values),
image fields and `config/images.yaml` values, files rendered through
`MOUNTS`, and the Quadlet templates. Never changed: a `SECRET_FILES` file
mounted with `@@secret:<id>/<key>@@` as a `MOUNTS` source, credential
files, `VOLUME_FILES` archives and any other file.

Bundles ship the template text as written (`@@@@` included); the target
applies the escape once. The operator's `config.yaml` keeps it too; dev's
`build/dev/<component>/config.yaml` holds final values and is never read as
input. A setting is resolved once: the gateway's public settings, already
final, are added after the dependent's own settings are resolved
(`render.component_defaults`' `resolved`).

## 86. Process environment variables in placeholders (`@@$NAME@@`)

Status: **implemented, code review approved, and lab-verified on `3da4d97`
(`main`)** (requirement: product owner, 2026-11-12). All ten lab runs were
CLEAN PASS ([RESULTS](acceptance/RESULTS.md)): `03-dev-up` (an exported dev
public host: refused unset, then the dev config and certificate) and
`--whoami`'s `10-variables` (an override with an exported variable: refused
unset, reinstalled once per new value, not for the same value, the value in
the running container); see [acceptance/README.md](acceptance/README.md). On
`4c8a580` (`--whoami` and normal, CLEAN PASS): `03-dev-up`'s certificate
followed a name of its own (`exported-dev-host.test`), the same value in
`10-variables` left the fingerprint unchanged, and `10-mounts` (an exported
variable in a `MOUNTS` file of a newer app3) was refused unset with nothing
changed, then read in the running container; both runs passed again on
`5c64fd1`. Product tests only: build-host and target-host
values in one bundle, and other places. Tests: `tests/platform_tests/test_process_environment.py` and the demo test
`test_certificates_and_deployment_resolve_one_exported_host_name`. Review
fixes (on `1219bb1`): image errors show the image as written, never the
resolved value (the fully-qualified check runs where that is known); the
manual says that a variable used only by a component's own settings stops
the command at that component, after the ones before it. Second review (on
`b3a018e`): identifiers from a variable showing in later messages (pull,
manifest checks) are accepted by the decision under rule 8. Builds on
the substitution of [item 63](#63-parameterise-image-versions-with-build-time-variables)
(build-time images), [item 84](#84-environment-specific-container-environment-overrides)
(`ENVIRONMENT` overrides) and
[item 85](#85-select-the-components-of-a-target-environment) (target
environments, same-version reinstall).

Fixed gap (found in `whoami-9ba644b`, fixed 2026-11-15):
`dev/demo-credentials.sh` ran `deploy.dev_settings()` without catching
`DeployError`, so a missing variable (the lab's `03-dev-up` refusal without
`DEV_PUBLIC_HOST`) printed a Python traceback around the right message. It
now reports the refusals `deploy.sh` reports (`DeployError`, `YAMLError`,
`OSError`) as `ERROR: <message>` and exits 1 before any certificate; demo
test `test_demo_credentials_report_a_refusal_without_a_traceback` runs the
real script. Not yet run in the lab.

**Decision (product owner, 2026-11-12).** A third placeholder source next to
`@@NAME@@` (a setting, or an image variable in an image field) and
`@@secret:<id>/<key>@@` (a Secret): `@@$NAME@@` is the variable `NAME` of
the environment of the process that runs the command. One syntax, no
`@@env:NAME@@` or alias; plain `$NAME` and `${NAME}` stay untouched for the
container's own shell. It is general, not a case for `PUBLIC_ORIGIN`:

```yaml
PUBLIC_ORIGIN: "https://@@$HOSTNAME@@:8443"
SERVICE_LABEL: "@@$SERVICE_LABEL@@"
LOG_ENDPOINT: "https://@@$LOG_HOST@@:9443"
```

Rules:

1. Only referenced variables are read; the process environment never
   becomes settings.
2. A reference may be the whole text, part of a text, or one of several.
3. Names are `[A-Za-z_][A-Za-z0-9_]*`, case-sensitive; another name after
   `$` is refused.
4. A missing variable stops the command with the variable, the place and
   "export it, then run the command again"; no value is ever printed.
5. An empty variable is empty text; the place's own checks decide whether
   that is valid.
6. Values are text; no boolean, number or YAML is inferred (so
   `HTTPS_PORT`, an integer, cannot come from one).
7. No shell, command substitution, defaults or recursion: a value is used
   as text and is never read as a placeholder. A value that contains `@@`
   is refused, so no inserted value can look like one.
8. The places' own checks (unsafe text in `ENVIRONMENT`, Secret handling)
   stay as they are. A reference does not make a value secret: credentials
   use `SECRET_FILES` and `@@secret:...@@`. **Messages (product owner,
   2026-11-12, after review):** the resolver's own messages (a missing
   variable, an invalid name, a value with `@@`, an unsafe inserted value,
   a refused image) never show a value. A value that becomes an identifier
   (an image reference, a container or resource name) is not confidential:
   later messages, Podman, systemd and the installed YAML show it as they
   show any literal name.
9. Layers are merged first; only the effective value is resolved, so an
   overridden default needs no variable.
10. Literal text and the existing placeholders behave as before.

A shell variable reaches Python only when exported. Nothing runs `hostname`
or falls back to another value:

```sh
export HOSTNAME="$(hostname -f)"
./dev/dev.sh up
```

The developer chooses a host name that clients reach and the certificate
covers.

### Where references work and when they resolve

| Place | Example | Resolved | From |
| --- | --- | --- | --- |
| A setting in `config.defaults.yaml`, `config/dev.yaml` or the operator's `config.yaml` (top-level text, not `SECRET_FILES`/`VOLUME_FILES`) | `PUBLIC_ORIGIN: "https://@@$HOSTNAME@@:8443"` | after the layers are merged, before any validation (`PUBLIC_HOSTNAME`, credentials, rendering): dev `dev_settings`, `init-config`, `validate`, `install` | the command's process: the developer in dev, the runtime user on the target |
| `ENVIRONMENT` lines and their overrides (`config/dev.yaml`, `state/<environment>.yaml`) | `Logging__LogLevel__Default: "@@$APP_LOG_LEVEL@@"` | when the line is rendered (ConfigMap or Secret), after the overrides are merged; `check-environment` checks that each variable is set | as above |
| `ConfigMap` data text and whole manifest values (`"@@$NAME@@"`) | `endpoint: "https://@@$LOG_HOST@@:9443"` | when the manifests are rendered | as above |
| Files rendered through `MOUNTS` | `server=@@$LOG_HOST@@` | when the file's Secret is composed | as above |
| Image fields and `config/images.yaml` values (item 63) | `image: "@@$REGISTRY@@/app:1"` | when the manifests are read: build, pull and dev; the bundle ships the literal reference | the build or dev process |
| Bundles | | never: settings, `ENVIRONMENT`, manifests and `MOUNTS` files keep their references, so the build host's values never reach a target | |

Not places: Secret IDs, `SECRET_FILES`/`VOLUME_FILES` entries, component
lists, keys and other structure. `init-config` validates the resolved values
but writes the references into the operator's `config.yaml`; an existing
config is never changed.

### Same version, new value

An unchanged reference can resolve to another value. item 85's environment
record (`state/environment/<id>.json`) holds the **resolved** overrides, so
`<product> --environment <name>` installs a component again when an
exported value its overrides use has changed, and not when it is the same.
No other value file is added. A reference in `config.yaml` or in the
release's own `ENVIRONMENT` follows the rule for any config change: run
`<product> --environment <name> <component>` (or `<product> <component>`).

### Certificates

`dev/demo-credentials.sh` takes the host name from `deploy.dev_settings()`,
the same resolved `PUBLIC_ORIGIN` the deployment uses;
`dev/generate-certificates.sh` only receives it and keeps refusing a
certificate for another host name. (`dev/prepare-dev-credentials.sh` does
not exist.)

### Implementation scope

One small resolver in `deployment/templates.py` (`environment_value`,
`environment_text`; the process environment is `common.ENVIRON`, the
deploy commands' own environment), used by the existing paths: settings
(`render.resolve_settings`, called by `component_defaults`,
`catalog.operator_config` and `catalog.gateway_settings`), the template
pass (`templates.reference`/`config_value`: `ENVIRONMENT`, `ConfigMap`
text, `MOUNTS` files), whole manifest values (`render.replace`), images
(`render.resolve_images`, `image_variables`), and the environment record
(`deploy.environment_effect`). No configuration file, dependency, migration
or other syntax.

Verification: product tests with explicit values and isolated environments
for every place and rule above, an isolated bundle with different build and
target values, `init-config`, the same-version flow and the retry and
option C rules; harness tests where the harness changes. No lab step is
planned in this item.

## 85. Select the components of a target environment

Status: **implemented and lab-verified, revised model (2026-11-10)**; code
review approved. All ten lab runs on `3da4d97` (`main`, which also carries
items 86 and 87) were CLEAN PASS: the matrix, `--status-retry` and both
`--rpm-manual` runs; see
[RESULTS](acceptance/RESULTS.md). They cover the environment file on the
target, the API registration through it (`--whoami`), the app1 upgrade with
the `lab` file, and the manual's environment, uninstall and `dist/delivery/`
steps. `--whoami` also ran the target-rule steps `10-environment-plain` (option C, with app3 as a named
component), `-records`, `-rotate` (another secret line for the same
version) and `-pending` (a pending API with a changed file). Product tests
only: an option C refusal triggered by a real upgrade, and a rotated secret
line with other bytes. Product tests:
`tests/platform_tests/test_environment_components.py`,
`test_environment_overrides.py`, `test_runtime.py` and the demo tests. It builds on
[item 84](#84-environment-specific-container-environment-overrides).
Fix (2026-11-15, after review of `3937851`): the runtime command read the
environment file with `yaml.safe_load`, so a value only the releases check
(a date that does not exist, an explicit tag such as `!!int`) stopped it with
an unhandled error that could show the value. It now reads the file as text,
as the releases do (`yaml.BaseLoader`); product tests through `runtime.main`
in `test_runtime.py`; tools `VERSION` 0.3.7, which also covers the earlier
item-85 tools changes after 0.3.6. `whoami-9ba644b` and `rpm-manual-9ba644b`
were CLEAN PASS with tools 0.3.7, and so was the full matrix on `443b571`,
including `rpm-manual-p2` with strict fapolicyd
([RESULTS](acceptance/RESULTS.md)).
Review fixes (2026-11-10, on `04151a7`): a changed override or API role
in the same version is installed again (each install records its own
overrides in `state/environment/<id>.json`; `check-environment --json`
compares them at the component's turn); `check-environment` checks the
dependencies the environment gives a release and refuses another
component's secret outside Identity; it needs no bootstrap file, so all
checks precede `init-layout`; the RPM content covers every release file;
the `--rpm-manual` upgrade is delivered from its own directory. Second
review (on `a8e6220`): the record also holds the secret line Identity names
an API with; a pending install is finished first and the status read
again, so it is decided after Identity; `check-environment --json` prints
only the JSON; a component file named `checksums.sha256` is listed;
`release-rpm` delivers the tree's own tools RPM (`./build-rpms.sh --tools`).

**Revised decision (product owner with human reviewers, 2026-11-10).**
Component selection and environment overrides move from the bundle build to
deployment on the target. This replaces the build-time model recorded
below; sections that describe the build-time model are marked
"Superseded".

1. Bundles and RPMs are environment-neutral. A supplier delivers all
   components or only some.
2. The operator places the environment file
   `/var/lib/<product>/state/<name>.yaml` on the target, as the runtime
   user; the state directory, which only that user can open, protects it
   whatever the file's own mode (review, 2026-11-10). It lives outside the release trees, so it survives upgrades,
   RPM installation and release retirement. `components:` is required there;
   `overrides:` keeps item 84's meaning. An override of a component outside
   `components:` is refused.
3. An explicit command applies it: `<product> --environment <name>`. Plain
   `<product>` keeps its behavior (every installed newest release, no
   overrides); a site that always uses one environment puts the command in
   its own script. The selection is not remembered. **Decision (product
   owner, 2026-11-10, option C):** an install without `--environment` of a
   component whose last install got overrides or an API secret line from
   an environment is refused before any change (`<product>` before its
   first install, `deploy.sh install` too), naming that environment; the
   environment record holds its name for this. Otherwise a forgotten flag
   removed the overrides, or an API's registration with Identity, without
   a word. Review fixes (on `4707ddd`, `733f253`, `4902a67`): both readers check
   all of `state/environment/` by one contract (only a missing directory
   means no records; an unreadable one, a link or another name than
   `<id>.json` is refused; `check-environment` checks them too, so an
   invalid record is never reported as applied); `status` needs no bootstrap file, so the runtime command
   refuses before `init-layout`; the message names the component; an
   unfinished uninstall is reported first. Not covered: a first
   environment install interrupted before its record exists (the manual
   says to repeat it with the option); covering it would need the
   environment in the pending record, a separate requirement.
4. Before any change the command checks that every listed component and
   every dependency has an installed release package in a compatible
   version, that every dependency is listed, and that no listed component
   was uninstalled on purpose (stop; the operator removes it from the file
   or installs it with `<product> --environment <name> <component>`). Then
   every listed release runs `./deploy.sh check-environment <name>` (the
   file, the merged declarations and Identity's API lines, without config
   or credentials). A missing package names the component and says the
   administrator installs the release packages and the command is then
   repeated. Nothing is omitted, fetched or added silently.
5. Components outside `components:` are not deployed, stopped or
   uninstalled. Removing one stays the release's own `./deploy.sh
   uninstall` with the existing dependency, registration and data-retention
   rules; the uninstall record (decision 1 below) keeps it out of plain
   `<product>` runs.
6. API roles are derived on the target: Identity's `api_secrets` come from
   its merged `ENVIRONMENT` with the listed components, and another
   component is an API exactly when the installed Identity registers it
   (`catalog.environment_descriptor`). The bundle descriptor carries the
   catalog's `identity` for that. A bundle's own `apis`/`accepts` cannot be
   reused, because they depend on the environment.
7. Deliveries: `./build-rpms.sh [component ...]` writes `dist/delivery/`
   with exactly that run's RPMs and the tools RPM (decision 2 below).
8. The dev workflow (`config/dev.yaml`, its `overrides`) is unchanged.

**Decisions after the first review (product owner, 2026-11-10), still in
force:**

1. An explicit uninstall is remembered in state: `deploy.sh uninstall`
   writes `state/uninstalled/<component>` (the removed version), `status
   --json` reports it as `uninstalled`, the runtime command's automatic run
   leaves the component out although its release stays installed, and
   `<product> <component>` installs it again, which removes the record.
   Without it the next `<product>` run reinstalled the component, because
   nothing else tells "uninstalled on purpose" from "never installed".
   An unfinished uninstall is never reinstalled by the runtime command. The
   runtime command reads `state/uninstalled/` itself: its status report may
   come from an older release that does not know the record.
2. (Revised by backlog 95 decisions 7 and 8, to take effect with 95.3: the
   record includes the dependency version ranges, so changed ranges need a
   new build number; `dist/delivery/` holds one run's RPMs, and a delivery
   mixing build numbers is assembled by the offline build system from
   `dist/rpm/`.)
   A delivery is `dist/delivery/` (revised from `dist/<environment>/delivery/`):
   every `./build-rpms.sh` run writes it again with exactly the chosen
   components' current RPMs and the current tools RPM, and the supplier
   delivers that directory. `dist/rpm/` keeps every RPM ever built (one
   version has one content) and is not delivered: the administrator command
   installs every product RPM of the directory it is given. A reused RPM
   is delivered only while it wraps the component's current content
   (`<rpm>.bundle.sha256`: every file of the release, including its own
   `deploy.sh`, `deployment/`, `scripts/` and `quadlet/` (review,
   2026-11-10), its descriptor without the dependency version ranges, and
   its images' IDs and layer digests; not the archive bytes, which change with every build, and
   not a dependency's range, which a dependency's new version changes);
   other content under the same version is refused ("give it a new
   VERSION"), and the directory is published only when complete. The tools
   RPM is checked the same way.

The text below is the original requirement. Where it describes building for
an environment (`./build-bundle.sh --environment`, `config/<environment>.yaml`
in the source, `dist/<environment>/`, an optional `components:`), the
revised decision above replaces it. **Decisions (product owner, 2026-11-09):**
the format below (fixed top-level keys `components:` and `overrides:`,
already in item 84), and option (a) for Identity registrations of optional
APIs (see "Dependencies and Identity registrations"). Read the latest `main`,
[AGENTS.md](AGENTS.md), [the review guide](docs/REVIEW_GUIDE.md) and item 84
before starting.

Why: some components belong only to certain environments. For example
`prod1` has platform, identity, app1 and app2; `prod2` has platform,
identity and app2, without app1. The developer selects one environment when
building bundles, and that selection decides both its component set and its
item 84 `ENVIRONMENT` overrides. Both live in the same environment file; no
component-selection file or environment catalog is added.

### Format

> Superseded in part by the revised decision: the file is the target's
> `state/<name>.yaml`, not `config/prod1.yaml`, and `components:` is required
> there. The keys and the meaning of `overrides:` are unchanged.

Two fixed top-level keys, both optional, nothing else allowed: a component
list among component-ID keys would mix two kinds of key (a reserved name
that a component could also be called), so item 84's overrides are under
`overrides:`.

```yaml
# config/prod1.yaml
components:            # the environment's component set; omitted = the whole catalog
  - platform
  - identity
  - app1
  - app2
overrides:             # item 84: per component, only ENVIRONMENT
  app1:
    ENVIRONMENT:
      app:
        Features__Reports: "true"
        Reports__MaxRows: "500"
  identity:
    ENVIRONMENT:
      app:
        # app1 is an API: its registration is in the environments that include app1.
        ApiResources__0__Name: app1-api
        ApiResources__0__Scopes__0: app1
        ApiResources__0__ApiSecrets__0__Value: '@@secret:app1-api-secret/value@@'
```

`config/prod2.yaml` (platform, identity and app2) is the example under
"Overrides of the selected components" below.

`config/dev.yaml` keeps its settings, its file-source overrides and item 84's
reserved `overrides` block, unchanged. Dev component selection is outside
this item.

### Overrides of the selected components

`components:` decides which components the environment's product has.
`overrides:` keeps exactly item 84's meaning (existing behavior, see item 84
and [COMPONENTS.md](docs/COMPONENTS.md#environment-overrides-the-targets-environment-file)):
for each selected component it is merged into the `ENVIRONMENT` of that
component's `config.defaults.yaml`. A variable with the same name replaces
the common value, a new variable is added, every other variable stays;
there is no deletion syntax. New in this item: an override of a component
outside `components:` is refused (today overrides are checked against the
whole catalog).

`overrides:` is not a general overlay of the manifests (item 84 rules,
unchanged here):

- `ENVIRONMENT` reaches a container as the generated ConfigMap
  `<component>-<container>-env` and Secret `<component>-<container>-env-secret`
  through `envFrom`, both built from the effective (merged) declarations.
  The manifest's own `env` entries stay as written.
- The same variable in the effective `ENVIRONMENT` and in that container's
  manifest `env` is refused, also when the names differ only in case; a
  container with hand-written `envFrom` cannot use `ENVIRONMENT`.
- Hand-written ConfigMaps get no merge or override mechanism; a ConfigMap
  mounted as files is not changed by overrides. `MOUNTS`, images, manifests,
  settings and file sources cannot be overridden.
- A variable an environment may change must therefore be declared in
  `ENVIRONMENT` (in the common file, or first in the environment's override).

Example (illustrative values, not the shipped demo):

```yaml
# components/app2/config.defaults.yaml (common)
ENVIRONMENT:
  backend:
    Logging__LogLevel__Default: Information
    Features__Export: "false"
```

```yaml
# config/prod2.yaml
components:
  - platform
  - identity
  - app2
overrides:
  app2:
    ENVIRONMENT:
      backend:
        Logging__LogLevel__Default: Debug
        Export__MaxRows: "1000"
```

In prod2, app2's `backend` gets `Logging__LogLevel__Default: Debug`
(replaced), `Features__Export: "false"` (kept) and `Export__MaxRows: "1000"`
(added), as the ConfigMap `app2-backend-env`. app1 is not in prod2, so an
`overrides.app1` entry in this file would be refused.

### Component selection

> Superseded in part: the selection is applied on the target by
> `<product> --environment <name>`, against the installed release packages
> (`tools/runtime.py` `environment_releases`), not at build time. Unknown,
> duplicate and empty lists, missing dependencies and overrides outside the
> set are still refused; "omitted = the whole catalog" no longer applies.

- `bundles.yaml` stays the source catalog of available components and the
  gateway/Identity roles.
- `components:` is a list of catalog IDs. Omitted: the whole catalog. An
  unknown ID or a duplicate is an error naming the file and the ID; an
  explicitly empty list is an error ("list at least one component, or omit
  `components` for the whole catalog").
- Order and install dependencies follow the existing rules (the gateway,
  then Identity; `catalog.derive_entries`).
- A missing required component is an error naming both, for example
  `config/prod2.yaml: app2 requires identity (it has client.yaml); add
  identity to components`. Nothing is added automatically.
- An override for a component outside the set is an error.
- Components outside the set contribute no bundle and no image; their
  manifests are not read and their credentials not required to build the
  selected environment.

Validate the source catalog's structure first, then derive and validate the
effective product from the selected components only.

### Dependencies and Identity registrations

> Still in force: decision (a), registrations of optional APIs in the
> environments that include them. Superseded: "a build without
> `--environment`" below; bundles are neutral, and the API roles are derived
> on the target (`catalog.environment_descriptor`).

Analysis on the current code: `catalog.api_secret_mapping` reads each
component's foreign secret lines (`environment.foreign_lines`). Identity
may name another component's secret only as the whole value of
`ApiResources__<n>__ApiSecrets__0__Value`, and the line's secret ID must
start with the ID of a listed component; otherwise it stops with "no listed
component owns ...". The demo's Identity has app3's registration
(`ApiResources__0__*`, `@@secret:app3-api-secret/value@@`) in its common
`config.defaults.yaml`.

So excluding an API component is not enough while Identity's effective
`ENVIRONMENT` still names its secret: with the selected set as the listed
components, that line fails validation, and it must. Item 84 adds and
replaces but never deletes, so an environment cannot remove a common line.

The treatment, with the existing rules only: **an API's
registration lines live in the environments that include the API**, as
item 84 overrides of Identity (prod1 above). The common Identity
declarations keep no registration of an optional API. Each environment
numbers its own `ApiResources__<n>` (each `<n>` once, all lines in one
container, as today). Registrations or secret references are never
discarded to make a component set pass.

**Decision (a), product owner 2026-11-09:** no deletion syntax. In the demo,
app3's registration lines move out of the common Identity file: into
`config/dev.yaml`'s `overrides` (and `dev.yaml.example`) for dev, and into
each environment that includes app3. A build without `--environment` then
has app3 without its Identity registration, so app3's API calls are refused.
That build passes validation (checked by reading `e822637`:
`catalog.api_secret_mapping` examines only lines that name another
component's secret, so app3's own secret line leaves `apis` empty and adds
no dependency); a product test of this item confirms it. The
documentation says that a product with an optional API always builds with
an environment.

### Build behavior

> Superseded by the revised decision: there is no environment build,
> no `dist/<environment>/` and no `current-bundles.txt`. `./build-rpms.sh
> [component ...]` writes `dist/delivery/` (decision 2 above).

`./build-bundle.sh --environment prod1` builds the whole prod1 set;
`./build-bundle.sh --environment prod1 app1` builds only app1's bundle
within prod1's product (its dependencies stay part of the model). A partial
build of a component outside the selected set is refused.

The environment output directories of item 84 are used. A complete build's
`dist/<environment>/current-bundles.txt` names exactly the selected
environment's bundles; a partial build leaves it unchanged (today's rule).
`dist/` keeps earlier archives on purpose (a removed component may still be
installed somewhere), so stale archives from an earlier, larger set must not
be picked up by accident: everything that takes "the current product" reads
that list. Existing since item 84: `./build-rpms.sh --environment <name>`
(`rpms.py`) takes its archives from `dist/<name>/` and writes
`dist/<name>/rpm/`. Remaining here: `rpms.build` still derives the component
list from the whole source catalog (`catalog.source_descriptors(ROOT)`), so
with a smaller set it would ask for archives of excluded components, or wrap
an archive an earlier, larger set left in `dist/<name>/`. It must wrap
exactly the selected environment's current bundles (the archives
`dist/<name>/current-bundles.txt` names, for the versions of the selected
set), and a selected component missing from that list is an error.

Compiled descriptors describe the selected environment consistently, and
bundles stay usable offline without the source catalog or environment file.

### Production lifecycle

> Still in force, with "a later delivery of that environment" read as "a
> smaller environment file on the target".

Selection at build time never uninstalls anything on a target. If app1 was
installed and a later delivery of that environment omits it, removing app1
stays an explicit uninstall (`deploy.sh uninstall app1`, with the existing
dependency, registration and data-retention rules); the operator manual
says so. With the RPM delivery (item 69), app1's release stays installed and
running until that uninstall, and `<product>-admin` keeps its release (the
retirement rule never removes a component's newest release). Its route and
client registrations stay active until then too. An excluded API is the one
ordering constraint: install refuses an Identity release without the API
secret line of an installed API (`deploy.check_api_secret_lines`, existing),
so the API is uninstalled before the smaller environment's Identity is
installed; the manual names that order.

### Verification

> Superseded where it names builds; the revised model is covered by
> `test_environment_overrides.py` (two environments on one bundle, target
> API registration, the same credential on both sides, refusal before
> changes, the protection against dropping an installed API, retry) and
> `test_environment_components.py` (selected sets, a smaller environment,
> refused releases, deliveries), plus `test_runtime.py` for the command.

Item 84's tests (merge, null, case, containers, compile, isolated install)
stay as they are and are not repeated here. Extend the existing fixtures and
tests to cover:

- two environments with different explicit component sets;
- no `components:` meaning the full catalog;
- unknown, duplicate and empty selections;
- a partial build inside and outside the selected set;
- a missing gateway or Identity dependency;
- an included Identity declaration naming an excluded API's secret
  (refused);
- a valid environment-specific API registration with item 84 overrides
  (prod1 with app1 and its Identity lines; prod2 without both), with
  Identity's descriptor (`api_secrets`, `accepts`) and bundled
  `ENVIRONMENT` matching each environment;
- an override of a component outside the selected set (refused, also an
  empty `{}` entry and in a partial build), and overrides of selected
  components merged as in item 84 (one replaced, one kept, one added);
- a build without `--environment` after app3's lines moved out of the
  common Identity file (passes; app3 has no API registration);
- excluded components with an unavailable image, a malformed manifest or
  missing credentials having no effect on the selected build;
- correct descriptors, image lists and `current-bundles.txt`;
- repeated builds after reducing the set (no stale archive selected,
  `build-rpms.sh --environment` included: it wraps only the listed
  archives);
- isolated installation of the selected bundles;
- an explicit uninstall when an installation moves to a smaller set,
  including an excluded API: the new Identity release is refused until the
  API is uninstalled.

Real acceptance: on a fresh installation, the selected components run and
the excluded component's containers, units and registrations (routes,
clients, API secrets) are absent. Keep product tests, harness tests and real
Podman/systemd evidence separate.

### Planning and simplicity

Reuse the catalog, dependency derivation, bundle selection and item 84's
overrides. No automatic dependency completion, generic manifest overlay or
second product model. The YAML format and the Identity treatment are
decided above; record any change to the dependency rules here before
implementation.

Integration points on `e822637` (recheck before starting):

- `environment.read_environment_file` refuses `components:`; it accepts the
  list and returns it with the `Overrides`.
- `catalog.load_catalog(root, env_overrides)` checks override IDs against the
  whole catalog and reads every listed component's `ENVIRONMENT`
  (`registration_files`); with a selection both use the selected set, so
  Identity's line for an excluded API fails as "no listed component owns".
- `bundle.build` reads every catalog manifest through `manifest_images()`;
  with a selection only the selected components' manifests are read.
  `bundle.check_declarations` already runs only for overridden components.
  `generated_secret_guard(guarded_directories())` reads every catalog
  component's config files (not manifests or credentials) to keep private
  files out of bundles; keeping it over the whole catalog is the simpler
  and safer choice unless a test shows it breaks a requirement above.
- `dev/pull-images.sh` and `dev/build-images.sh` call `manifest_images()`
  for the whole catalog; dev selection is outside this item, so they stay.

## 84. Environment-specific container environment overrides

Status: **implemented and lab-verified on `9c85e2f` for the build-time
model; production application revised by
[item 85](#85-select-the-components-of-a-target-environment)** (code review
approved 2026-11-09; agreed product requirement, high priority, product owner
2026-11-09). The `9c85e2f` matrix and `--rpm-manual` runs passed CLEAN with
overrides compiled into environment bundles; see
[RESULTS](acceptance/RESULTS.md). **Revised 2026-11-10 (product owner with
human reviewers):** bundles no longer carry overrides. In production the
overrides come from the target's environment file
`/var/lib/<product>/state/<name>.yaml` and are applied by `<product>
--environment <name>` (`deploy.sh install|validate|init-config --environment
<name>`), at the same merge point: per variable over the release's
`ENVIRONMENT`. In dev, `config/dev.yaml`'s `overrides` block is unchanged.
The merge, null, case, container and `envFrom` rules below stay in force;
the sections "Build interface and artifact layout" and "Compile the
overrides into the bundle", and the build parts of the validation and
acceptance sections, are superseded. The target application is lab-verified on
`3da4d97` (item 85). The contract is in
[COMPONENTS.md](docs/COMPONENTS.md#environment-overrides-the-targets-environment-file).
The analysis below is based on `8b7161b`. Read the latest `main`, [AGENTS.md](AGENTS.md),
[the review guide](docs/REVIEW_GUIDE.md), the relevant parts of
[COMPONENTS.md](docs/COMPONENTS.md) and this item before starting.

Why (the product owner's decision, recorded here): one product is delivered
to several production environments that need different values for some
container variables (log levels, feature switches, limits) while sharing
every other declaration. Today the only way is to change the common
`config.defaults.yaml` per delivery. The new `config/<environment>.yaml`
files and the reserved `overrides` block in `config/dev.yaml` are the
configuration this requirement adds; nothing else is added.

**Format decision (product owner, 2026-11-09):** an environment file has
fixed top-level keys only: `overrides:` (this item) and `components:`
([item 85](#85-select-the-components-of-a-target-environment), the follow-up
that selects the environment's components). This item implements
`overrides:` and refuses every other top-level key, `components:`
included, with a message that item 85 is not implemented; item 85 then
accepts it. `config/dev.yaml`'s reserved block is named `overrides` too.

### Goal and scope

A product has common component declarations under `components/`. At bundle
build time, the developer can select one environment, such as `prod1` or
`prod2`. That environment can add or replace individual `ENVIRONMENT`
variables for explicitly named containers in explicitly named components.

Dev continues to use `config/dev.yaml`. It gains the same ability to add or
replace container environment variables, while retaining its existing
settings and `SECRET_FILES`/`VOLUME_FILES` source overrides.

Production environment overrides are limited to `ENVIRONMENT`. They cannot
change images, component selection, manifests, routes, mounts, volume
declarations, credential sources or ordinary top-level settings.

Use existing secret references and validation rules. A variable may refer
to an already declared secret. Actual secret values remain
external/generated credentials.

### Configuration format

Common configuration remains in the existing component file:

```yaml
# components/app1/config.defaults.yaml
ENVIRONMENT:
  app:
    Logging__LogLevel__Default: Information
    Features__Reports: "false"
```

A production environment file names components under `overrides:`:

```yaml
# config/prod1.yaml
overrides:
  app1:
    ENVIRONMENT:
      app:
        Features__Reports: "true"
        Reports__MaxRows: "500"
```

```yaml
# config/prod2.yaml
overrides:
  app2:
    ENVIRONMENT:
      backend:
        Logging__LogLevel__Default: Debug
```

The resulting app1 environment for prod1 includes all three variables:

```yaml
Logging__LogLevel__Default: Information
Features__Reports: "true"
Reports__MaxRows: "500"
```

For dev, preserve the existing top-level settings and file-source
overrides. Add one reserved `overrides` block for component-specific
environment overrides:

```yaml
# config/dev.yaml
PUBLIC_ORIGIN: https://dev.example.test:8443
HTTPS_PORT: 8443

overrides:
  app1:
    ENVIRONMENT:
      app:
        Logging__LogLevel__Default: Debug

  app2:
    ENVIRONMENT:
      backend:
        Logging__LogLevel__Default: Trace
```

The contents of `dev.yaml`'s `overrides` have exactly the same structure
and merge rules as `overrides` in a production environment file. The
`overrides` block is a dev-input structure: consume it before ordinary settings validation and
merging. It must not become a setting passed to applications or be written
to generated component `config.yaml` files. This format adds no second dev
override file (backlog 77 removed the per-component dev file). Document
`overrides` as reserved in `config/dev.yaml`.

### Merge and validation rules

1. Read the common `ENVIRONMENT`, then apply one selected override mapping.
2. Merge at component, container and variable level. Replacing one variable
   must preserve all other variables in that container.
3. A variable with the same exact name replaces the common value. A new
   variable is added.
4. Different spellings that collide under the existing case-insensitive
   variable check must fail. Do not invent case-based precedence.
5. A container may receive its first `ENVIRONMENT` entry through an
   override, provided that it exists and is unambiguous in the component's
   manifests.
6. Support regular containers and init containers through the existing
   container lookup.
7. Omitted entries retain the common declarations. An empty override
   mapping has no effect.
8. An explicitly quoted empty string is a valid empty value.
9. YAML null, including an empty assignment, is rejected in overrides.
   There is no deletion syntax. A variable needed only in prod1 belongs in
   `prod1.yaml`.
10. Preserve existing `ENVIRONMENT` text semantics. Boolean-like and
    numeric-looking values must reach the container as the intended text.
    Quoted `"null"` is text, whereas YAML null is invalid.
11. Reject duplicate YAML keys, unknown components, unknown or ambiguous
    containers, and unsupported fields (in an environment file, any
    top-level key other than `overrides`). A production environment component
    entry may contain only `ENVIRONMENT`.
12. Reject names outside the source catalog even during a
    component-selected bundle build.
13. Apply the existing rules for secret declarations, keys, component
    ownership, Identity API secret references, settings placeholders and
    clashes with hand-written manifest `env`/`envFrom`.
14. Replacing a secret-derived variable with a public value, or the
    reverse, must rebuild its effective representation. No obsolete
    generated key or recipe may remain.
15. Error messages name the source file, component, container and variable
    where relevant. Never print variable values, credential bytes or
    complete connection strings.

`environment.TextLoader` currently reads all scalar values as text. It
therefore cannot by itself distinguish YAML null from quoted `"null"`.
Handle this deliberately during override parsing using YAML node/type
information or another small, explicit approach. Do not silently convert
null to the text `"null"`.

### Build interface and artifact layout

> Superseded by item 85's revised decision: there is no
> `./build-bundle.sh --environment`, no `config/<environment>.yaml` in the
> source and no `dist/<environment>/`. The environment file is placed on the
> target and applied by `<product> --environment <name>`.

Add one optional argument to the existing build command:

```sh
./build-bundle.sh --environment prod1
./build-bundle.sh --environment prod1 app1
```

`--environment prod1` selects `config/prod1.yaml`. Use a documented, safe
name grammar that prevents path traversal. Reserve names that collide with
existing config files, including `dev` and `images`. An explicitly selected
missing file is an error. Without `--environment`, build the common
configuration through the existing command behavior.

For selected environments, put artifacts and the current bundle list under
the corresponding output directory:

```text
dist/prod1/
dist/prod1/current-bundles.txt

dist/prod2/
dist/prod2/current-bundles.txt
```

Keep component archive names and production component IDs under the
existing naming rules. Scope staging cleanup to the selected build and
preserve artifacts belonging to other environments. Retain the existing
rule for partial builds and `current-bundles.txt`.

The output directory choice is necessary because multiple environment
builds can contain different bytes for the same component version. Avoid
introducing an additional environment manifest, registry or metadata
database.

Production's existing immutable-release rule still applies. A different
bundle with the same product/component/version cannot replace an already
published release on the same installation. An environment directory on
the build machine does not change this identity rule. Delivering changed
content to an existing installation requires a new component version.
Document this distinction with one short example.

### Compile the overrides into the bundle

> Superseded by item 85's revised decision: bundles carry only the
> release's declarations; the overrides are read from the target's
> environment file at `init-config`, `validate` and `install`.

The selected environment must be fully represented in the bundle's existing
component `config.defaults.yaml`, under `ENVIRONMENT`.

Keep ordinary settings typed as before, and preserve the textual meaning of
every existing `ENVIRONMENT` value when serializing the bundled file.
Reading the entire file through a normal YAML loader and writing it back
can change the meaning of unquoted environment scalars. Test that boundary
explicitly.

Preserve placeholders such as `@@DB_HOST@@` and
`@@secret:app1-password/password@@` for the existing installation-time
resolution. Bundle building must not read secret contents or generate
credentials.

The final bundle must work in isolation after removing the source checkout
and the selected environment file. Production commands read the compiled
declarations already in the bundle. `init-config` continues to produce the
operator's settings file with the existing separation between operator
settings and release-owned `ENVIRONMENT`.

Source files must remain unchanged. Building prod1, then prod2, then the
common configuration must not carry over declarations from a previous
build. Generate checksums and signatures after writing the compiled
declarations.

Item 69 (RPMs): `./build-rpms.sh` wraps the built bundles; it must take the
bundles of the selected environment's output directory, and the RPM keeps
the existing name/version identity rule above.

### Existing code and integration points

The implementation must address all current readers of `ENVIRONMENT`, not
just the code that generates ConfigMaps. On `8b7161b`:

- `deployment/environment.py` reads declarations through `read`,
  `read_defaults` and `load`. `with_recipes` creates secret recipes,
  `apply` generates ConfigMaps and `envFrom`, and `summary` reports
  declarations.
- `environment.foreign_lines` reads declarations separately for Identity's
  foreign secret references.
- `catalog.registration_files`, `load_catalog`, `api_secret_mapping` and
  `derive_entries` use those lines to derive dependencies and API
  registration metadata.
- `render.dev_layer` currently merges ordinary settings and per-ID
  file-source overrides. `merge_config` deliberately omits release-owned
  `ENVIRONMENT` and `MOUNTS`.
- `render.effective_config` invokes `environment.with_recipes`.
  `render.effective_documents` invokes `environment.apply`.
- `deploy.dev_settings` currently builds the catalog before component
  settings. Dev overrides that affect API registrations must be available
  when that catalog is derived.
- `deploy.validate_component` performs declaration checks and
  `database_bindings`. `check_manifests` subsequently performs the runtime
  password/volume guard.
- `bundle.build` derives descriptors before staging. `bundle.build_release`
  currently copies `config.defaults.yaml` unchanged.
- `bundle.parser` uses the shared `deployment.arguments` conventions.
- `dev/dev.sh up` invokes `deploy.sh prepare` and then
  `podman kube play --replace`.

Introduce a small shared operation that produces the effective component
environment mapping from common declarations plus explicit overrides. Reuse
it across the affected consumers.

Keep environment selection explicit in function arguments or a small
operation-local data structure. Do not use a process-global "selected
environment", mutate the source tree or infer production environment
selection from dev configuration.

Each operation must use the same effective declarations for catalog
derivation, validation, secret recipes, generated YAML, summaries and
bundled metadata. In particular, an override of Identity's existing
API-secret environment lines must be reflected in both the catalog
descriptor and the rendered environment. Existing restrictions on foreign
secret use still apply. Do not calculate descriptors from the common
configuration and then package different declarations.

Use ordinary dictionaries and straightforward control flow. Avoid a general
YAML patch engine, overlay framework or configurable merge strategy.

### Validation across the lifecycle

> Build-time checks below are superseded: the same checks run on the
> target in `./deploy.sh check-environment <name>` before the runtime
> command changes anything, and again at `validate`/`install`.

For dev, both `deploy.sh validate` and `prepare` must see the new
overrides. Existing credential preparation callers must see the same dev
declarations where relevant.

During environment bundle builds, validate the selected override and
resulting declarations before publishing archives or invoking image export.
Reuse declaration validation that works without runtime credential
contents or Podman volume queries.

Do not make valid bundles depend on production-specific settings or
credential files being available on the build machine. Distinguish errors
that can be established from declarations from checks that necessarily
belong to installation.

Once installed, use the existing lifecycle for rendering, equal-version
reinstall, downgrade refusal, pending work, retry and uninstall. Verify
that the new compiled declarations flow through these entry points
correctly.

PostgreSQL's password guard must work when `POSTGRES_PASSWORD_FILE` is
added or overridden under `ENVIRONMENT`. A missing password file with an
existing database volume must still stop before generation.

### Product and unit tests

Extend existing suites such as `test_environment.py`,
`test_database_preflight.py`, `test_bundle.py`,
`test_install_environment.py` and the CLI tests. Use generic component
names and explicit expected values. Cover at least:

- Addition and replacement of one variable while sibling variables and
  containers remain intact.
- Overrides for regular and init containers.
- First `ENVIRONMENT` declaration for an existing container.
- Empty string, YAML null, quoted `"null"`, boolean-like and
  numeric-looking text.
- Duplicate keys and case collisions across common and override
  declarations.
- Unknown environment, component and container, ambiguous container, and
  forbidden fields.
- Secret references using existing declarations, invalid references,
  public-to-secret and secret-to-public replacement.
- Identity API mappings derived from the effective declarations.
- All relevant PostgreSQL password-guard outcomes.
- Preservation of existing dev settings and file-source overrides.
- No dev override leakage into bundles.
- Sequential prod1, prod2 and common builds with unchanged source bytes and
  separate output artifacts.
- Correct bundled `ENVIRONMENT` text and preserved ordinary setting types.
- An isolated bundle validating and installing without its source
  environment file.
- Equal-version re-render and retry using the compiled environment.
- Errors containing no test secret marker or complete connection string.

### Acceptance tests and evidence

Extend existing acceptance infrastructure, including the dev environment
update probe (`environment_update_test.py`) where appropriate.

Real dev verification must run `dev/dev.sh up`, add or override a harmless
public variable through `config/dev.yaml`, run `up` again, and verify the
value inside the actual consumer container. Also check a retained common
variable and an init-container consumer.

For production, build an environment-specific bundle, transfer only the
normal installation artifacts (item 69: the release RPMs), install it, and
verify the expected public variable inside the running container. Exercise
a changed environment declaration in a subsequent release while retaining
database data and credentials.

Expectations must be explicit and independent of the merger being tested.
Generated YAML alone is insufficient runtime evidence. Harness tests must
reject missing or incorrect runtime results.

Keep credential contents out of logs. Report product tests,
acceptance-harness tests and real Podman/systemd results separately. Mark
lab work as outstanding if the execution environment cannot run it. Record
only actual lab results in `acceptance/RESULTS.md`.

### Documentation and done when

Update the existing component documentation, README, CLI help and review
contracts with:

- The common, prod1 and dev examples.
- Exact merge behavior and the absence of deletion.
- The distinction between selecting an environment at build time and
  providing production settings/credentials at installation.
- Output directories and immutable release identity.
- A short troubleshooting example for an unknown component or container.

Run the relevant tests and standard checks. Perform the required
understandability review by tracing one successful override and one
rejected override through the normal entry points. A developer with basic
Python knowledge should be able to locate the merge, follow how the result
reaches catalog derivation and rendering, and explain why production does
not need the environment source file.

Done when the behavior works through both the bundle and the dev entry
points, with meaningful regression coverage, documented runtime evidence or
explicitly outstanding lab verification, and a concise operator procedure.

## 83. Allow POSTGRES_PASSWORD_FILE under ENVIRONMENT

Status: **done and lab-verified** (2026-11-06, high priority): normal, app2,
identity, renamed and status-retry passed CLEAN PASS on `df929ac`
([results](acceptance/RESULTS.md)). `deploy.environment_entries` gives
`postgres_binding` the container's `ENVIRONMENT` entries (ConfigMap values,
Secret recipe key names); the `POSTGRES_PASSWORD*` refusal in
`environment.py` is removed. Demo app2 declares `POSTGRES_PASSWORD_FILE` in
`ENVIRONMENT` (app1 in the manifest), and `password-guard` now also requires
the install to complete after the original file is restored. Tests:
`EnvironmentPasswordTests` in `test_database_preflight.py` (every table row
by inheritance plus the refusals), `PasswordGuardCheckTests`.

Need: the operator keeps a component's secret declarations and their use
together in its `config.defaults.yaml`; secret values stay in external or
generated credential files. Both places for the variable are supported (no
migration):

```yaml
ENVIRONMENT:
  db:
    POSTGRES_PASSWORD_FILE: /run/secrets/database/password
MOUNTS:
  db:
    /run/secrets/database/password: '@@secret:app1-db-admin-password/password@@'
```

or, as today, in the manifest's container `env`. The placement is optional;
the database password protection is mandatory.

Current code (checked on `88a86ff`, all in `deployment/deploy.py` unless
named):

- `postgres_binding` finds a database container (a `POSTGRES_PASSWORD*`
  variable or a mount of the PostgreSQL data directory), requires exactly
  `POSTGRES_PASSWORD_FILE` with an absolute path, and follows it to the
  Secret mount (directory or single file), the Secret name and key, and the
  data PVC. It reads only the container's manifest `env`.
- `database_bindings` maps that to the credential file; `database_preflight`
  protects it before generation (`check_database_password`,
  `check_database_volume_absent`, `check_password_provided`). Both receive
  the effective documents, after `environment.apply` has added the generated
  ConfigMap `<component>-<container>-env` (public values) and
  `<component>-<container>-env-secret` (secret lines) with `envFrom`.
- `deployment/environment.py` refuses every `ENVIRONMENT` key starting with
  `POSTGRES_PASSWORD` (`DATABASE_PREFIX`) only because the database check
  does not see `ENVIRONMENT`.
- A variable in both `ENVIRONMENT` and the manifest `env` of one container is
  already refused (case-insensitive).

Decision: no new rule for this variable. The one database rule that exists
applies to the container's effective environment, wherever a variable is
declared:

1. `postgres_binding` reads the container's effective environment: its
   manifest `env`, the values in the platform's generated ConfigMap and the
   key names in its generated env Secret (never Secret values). Everything
   after it is unchanged.
2. The `POSTGRES_PASSWORD*` refusal in `environment.py` is removed. The
   protection is not weakened: a database container whose password comes
   another way (`POSTGRES_PASSWORD`, or `POSTGRES_PASSWORD_FILE` from a
   `@@secret:` line, which lands in the env Secret) is still refused by the
   existing check, now wherever it is declared.
3. Both places at once is refused by the existing duplicate check; no
   precedence rule. The path is checked after setting substitution, so the
   check sees what the container gets.
4. The protection, for both placements (existing behaviour):

   | State | Result |
   | --- | --- |
   | Valid password file | Used unchanged |
   | Existing file empty, unreadable or invalid (a delivered file, or a generated one truncated later) | Stop; never regenerate |
   | File missing, database volume exists | Stop before generating |
   | File missing, no volume | Generate only if declared |
   | Podman cannot tell whether the volume exists | Stop, generate nothing |

   A newly generated password is never empty; the second row is about a
   file that already exists.

No database login, rotation or data change. No new file, field, flag, mount
mode, separate protection path, Podman lookup of other ConfigMaps or
Secrets, rewriting of operator config or migration.

Tests when implemented (extend `tests/platform_tests/test_database_preflight.py`
and the environment tests): `ENVIRONMENT` placement with a `MOUNTS` secret
file; manifest `env` and the directory mount still work; both places refused;
relative path refused; `POSTGRES_PASSWORD` and a `@@secret:` value still
refused, now also from `ENVIRONMENT`; every row of the table for both
placements, with explicit claim, Secret and key (no component names in the
code); no password content in any message. Lifecycle: `validate` and
`init-config` still work without credential files or Podman; dev `prepare`
/ `dev/dev.sh up` and an isolated bundle install run the runtime check
before generation.

Lab (existing fixtures): app2's database uses the `MOUNTS` secret file with
`POSTGRES_PASSWORD_FILE` in the manifest (backlog 82), app1 the directory
mount; `07-database-auth` connects with the password, the markers prove data
across restarts and reboot, and `07-password-guard` (normal, app2, identity)
proves the stop when app2's file is missing and its volume kept. Move app2's
`POSTGRES_PASSWORD_FILE` into `ENVIRONMENT` and keep app1 in the manifest.
Extend `password-guard` so that after restoring the original file the same
install succeeds and app2's data is kept (it now only proves the stop).
Harness tests must refuse missing or wrong runtime evidence; nothing may log
credentials or a full container inspect.

Documentation: `docs/COMPONENTS.md` gets the example and the rule "Declare
`POSTGRES_PASSWORD_FILE` either in `ENVIRONMENT` or in the container's
manifest `env`, never both. The same database password protection applies in
both cases.", and separates the file's path from the password.

Done when both placements work with the protection unchanged, the tests are
green and a real lab run is recorded; product, harness and Podman/systemd
results reported separately.

## 82. Mount a PostgreSQL password through MOUNTS

Status: **done and lab-verified** (2026-11-03, product owner request): the
matrix, `--status-retry` and `--host-setup` passed CLEAN PASS on `53d4591`
([results](acceptance/RESULTS.md)). A `MOUNTS` secret file at the path in
`POSTGRES_PASSWORD_FILE` was refused with "Unsupported PostgreSQL
password/data mounts": `deploy.postgres_binding` looked the password volume
up only at the file's directory, so the single-file mount `MOUNTS` creates
(`mountPath` the file, `subPath` the Secret item) was never found. It now
accepts exactly one of the two mounts and reads the key from `items[].key`
(path and key may differ); anything else, both at once, a wrong `subPath` or
no matching item is refused. The password guard is unchanged: the binding
feeds the same `database_bindings`, `database_password_path`,
`database_preflight` and `check_database_volume_absent`. Demo app2's database
uses it (app1 keeps the directory mount), and the matrix's new
`07-password-guard` step moves app2's password file aside on PROD and
requires install to stop for the kept `app2-data` volume without generating
a password. Product tests in `test_database_preflight.py`; harness test
`PasswordGuardCheckTests`. The renamed-product generator now renames a
`MOUNTS` secret file's reference instead of reading it as a file (missed in
backlog 80, whose only user, app3, is not renamed).

## 81. Explicit development database seeding: `dev/seed-db.sh`

Status: **implemented, code review fixes applied, and lab-verified on
`636997b`** (decided by the product owner, 2026-11-14; error output revised
the same day after the reviews of `9bffe05` and `424fab1`). `dev/seed-db.sh`
and `dev/seed_db.py`; product tests in `tests/platform_tests/test_seed_db.py`,
the lab step `03-dev-seed` (normal) with harness tests in
`acceptance/test_dev_seed.py`; usage in the README's "Seed a development
database". `normal-636997b` was CLEAN PASS (119 steps; again `normal-5c64fd1`,
[RESULTS](acceptance/RESULTS.md)): insert, safe repeat, rollback of a failing
script reported by line only, containers and credentials unchanged; it also
confirmed the `podman exec` user reading the password file and psql's
`psql:<stdin>:N: ERROR:` prefix. Review fixes (on `6cd8814`): a YAML
or shape error in `build/install.yaml` or a source manifest names only the
path; a Pod declared twice is refused by name; the checks follow the item's
order (catalog, SQL file, prepared file, Pod names); the lab step keeps the
command's output private until checked, and its harness stand-ins run the
step's actual SQL and query. Second review (on `736a4cb`): every failure
reading `bundles.yaml`, a source manifest or `build/install.yaml` (parser,
encoding or shape) names only the path, checked through the launcher; every
source document passes the component-name rule; the lab step first removes
its own keys, and the stand-in answers only the step's exact queries. Known
gaps: only literal Pod names; the demo's loopback accepts any password, so
only the product test shows the password is delivered. This replaces the proposal
of 2026-11-02 (a harmless production `populate.sql` selected through a
`VOLUME_FILES` dev override); that proposal is withdrawn.

Need: a developer occasionally loads local data into the development
PostgreSQL database of one component, after its migrations have run:

```sh
./dev/dev.sh up
# after the component's migration init container has completed:
./dev/seed-db.sh identity ~/dev-inputs/identity/populate.sql
```

`identity` is the catalog component ID, not a container name.

Decision:

- The SQL runs through `podman exec` in the component's already running
  database container. No other container, image, network setting or mount.
- Development only for now. Not part of `dev/dev.sh up`, an init container,
  bundle creation or a production installation. A later need on a target
  may come; nothing is built for it now.
- It runs every time it is invoked: no history, markers or "already seeded"
  state. It does not check or wait for migrations; run too early, the SQL
  fails (missing tables) and that is reported as a failure.
- No new YAML files, settings, `DEV_MOUNTS`, empty production SQL files,
  modes or general hook framework.
- Release seeding stays as it is: data that must exist everywhere belongs in
  the release (an init container, like app1's `seed-database`); local
  development data is run with `./dev/seed-db.sh`.
- Errors never show psql's own messages: they can contain seed data, also in
  PostgreSQL's primary message. The command shows a fixed text, the file and
  the failing line number when it is available (below).

### Finding the database

1. The component must be in the catalog's component list
   (`catalog.catalog_components`, which reads no component, so another
   component's invalid files cannot block seeding). The SQL file must exist
   and be readable, and `build/install.yaml` must exist (otherwise: run
   `./dev/dev.sh up`).
2. Read every YAML document of the component's source manifests
   (`components/<id>/manifests/*.yaml`, with render's existing readers) and
   take the names of its Pods; only the names come from there, everything
   else from the prepared `build/install.yaml`. A Pod name that is a
   `@@...@@` placeholder stops the command (only literal Pod names are
   supported; a dev override cannot add a Pod). Before any lookup, the
   source documents pass the existing component-name rule
   (`render.check_component_names`: every resource starts with `<id>-`), so
   a source Pod edited to another component's name after `up` (for example
   `app1-postgres` in identity) stops the command instead of selecting that
   component's running database. A Pod missing from `build/install.yaml`
   stops it with "run `./dev/dev.sh up`".
3. In those prepared Pods, count only ordinary `spec.containers` (never
   `initContainers`: a finished init container may carry the same binding).
   A container is a database when `deploy.postgres_binding()` returns a
   binding for it. Its `envFrom` is resolved against all prepared documents:
   ConfigMap values, and only the key names of referenced Secrets (a modest
   extension of `deploy.environment_entries()` or an equivalent call;
   `postgres_binding()`'s refusal of a Secret-based `POSTGRES_PASSWORD_FILE`
   stays). Exactly one database container is required; zero or several stop
   the command, naming what was found. Its other refusals apply unchanged.
4. The container is `<pod>-<container>`, as `podman kube play` names it. No
   assumed names such as `<component>-postgres`, `db` or
   `credentials/database`.

Nothing is rendered, prepared or repaired. `config/dev.yaml` and
`build/dev/<id>/config.yaml` are not read. Helpers are reused, not copied;
an extension keeps its callers and its password safety checks.

### Running the SQL

```text
podman exec -i <container> sh -c '<fixed script>' < <sql file>
```

The argument list is passed directly (no host shell); the path and the
component never become executable text; the SQL is streamed through stdin
unchanged. The fixed script uses only the container's own environment, the
values the database was started with, and gives each of its own checks a
status of its own (none of psql's or podman's):

```sh
command -v cat >/dev/null 2>&1 && command -v psql >/dev/null 2>&1 || exit 127
[ -n "${POSTGRES_USER:-}" ] || exit 10
[ -n "${POSTGRES_DB:-}" ] || exit 11
[ -n "${POSTGRES_PASSWORD_FILE:-}" ] || exit 12
password=$(cat -- "$POSTGRES_PASSWORD_FILE") || exit 13
[ -n "$password" ] || exit 13
unset PGSERVICE
PGPASSWORD=$password PGDATABASE=$POSTGRES_DB PGCONNECT_TIMEOUT=5 PGHOSTADDR=127.0.0.1
export PGPASSWORD PGDATABASE PGCONNECT_TIMEOUT PGHOSTADDR
exec psql --no-psqlrc -w -h 127.0.0.1 -U "$POSTGRES_USER" \
  --set ON_ERROR_STOP=1 --single-transaction --file=- >/dev/null
```

- psql starts only after the password was read and is non-empty; `-w`
  never prompts. psql takes `PGPORT` from the same environment as the server
  (both default to 5432).
- `POSTGRES_DB` is a literal database name through `PGDATABASE`, never `-d`:
  psql reads a `-d` value with `=` as a connection string, which could
  override `-h 127.0.0.1` and reach another database (`DB_NAME` validation
  allows such text).
- The connection is pinned to loopback: `-h 127.0.0.1` alone is not enough,
  because an inherited `PGHOSTADDR` decides the network address and
  `PGSERVICE` can supply other parameters. The script clears `PGSERVICE` and
  exports `PGHOSTADDR=127.0.0.1`, keeping `-h 127.0.0.1`.
- A missing `cat` or `psql` gives 127 (the image lacks the tools), not 13
  (a credential problem).
- The password never appears in arguments, the host-side environment or
  output; no shell tracing.
- The user is the database's `POSTGRES_USER`, the superuser the image
  created: it can insert into any table and run administrative SQL. A
  script that needs another object owner uses `SET ROLE` itself. No option
  for another user.
- `--single-transaction`: for an ordinary script without its own
  transaction control, a failure rolls back its row and schema changes;
  sequence values it used stay used. Document the exceptions: statements
  that cannot run in a transaction (`CREATE DATABASE`, `VACUUM`, `CREATE
  INDEX CONCURRENTLY`, `ALTER SYSTEM`) fail, and a script must not contain
  its own `BEGIN`/`COMMIT`. Scripts should still be safe to repeat (for
  example `ON CONFLICT DO NOTHING`): a successful run applied again inserts
  again.

### Output and errors

- psql's stdout is discarded. Its stderr is captured by the helper and never
  shown, logged or put into an exception. The only thing taken from it, and
  only on status 3, is a line number: the `N` of the first line that starts
  with `psql:<stdin>:N: ERROR:`, where `N` is a positive ASCII number. A
  NOTICE or WARNING with the same prefix is never used. If no such line is
  recognized, the message has no line number. `N` is the line psql reports
  (for a multi-line statement, psql's line for it). All messages are fixed
  texts with the file and that number only.
- Success prints one line, for example `[OK] seeded identity from <file>`,
  only after exit status 0.
- Every failure returns a nonzero status, a fixed text and the next action:

  | Status | Meaning | Next action in the message |
  | --- | --- | --- |
  | 125 | podman cannot exec (container missing or not running) | run `./dev/dev.sh up` |
  | 126, 127 | the command cannot start in the container, or `cat` or `psql` is missing | the database image must provide `sh`, `cat` and `psql` |
  | 10, 11, 12 | `POSTGRES_USER`, `POSTGRES_DB` or `POSTGRES_PASSWORD_FILE` is not set in the container (named) | the database container must declare it |
  | 13 | the password file is missing, unreadable or empty | restore the existing credential, then run `./dev/dev.sh up`; never generate one |
  | 1 | psql failed on its own | the fixed text only |
  | 2 | connection or authentication failed | check that the database is running and accepts the credential |
  | 3 | the SQL failed, at line N of the file when known | fix the SQL; its changes were rolled back |
  | other | unexpected status, named | the fixed text only |

- No restarts, volumes, or changes to credentials, manifests, registrations
  or `build/` files.

### Implementation

- `dev/seed-db.sh` is a short launcher for a small, readable Python helper
  under `dev/` (arguments, the lookup above, one subprocess call), with
  ordinary functions for (1) finding and validating the database container
  and (2) running the SQL and reporting the status. No embedded Python
  program in the shell script.
- Verify the referenced helpers against the current code before use.
- Add the launcher and the helper to the dev tools `tests/run.py` copies for
  isolated platform tests.
- `dev/seed-db.sh` and its helper never become release content (check the
  bundle's file list; add a test if no existing one covers `dev/`).

### Done when

Product tests (`tests/platform_tests/`), with a renamed component, Pod,
container, Secret ID and password path:

- The one database container is found from the component's manifests and
  `build/install.yaml` and named `<pod>-<container>`, for a directory-mounted
  password, a single-file `MOUNTS` password and `POSTGRES_PASSWORD_FILE`
  through `ENVIRONMENT` (one test each; the binding rules are already
  tested). An init container with the same binding is not counted. A name
  from a referenced Secret is seen by key only. A source Pod renamed to
  another component's Pod that exists in `build/install.yaml` stops the
  command before podman is called, as does one missing from it.
- The command stops before podman is called for a component not in the
  catalog, a missing or unreadable SQL file, a missing `build/install.yaml`,
  zero or several databases, a placeholder Pod name and a Pod missing from
  `build/install.yaml`; another component's invalid files do not stop it.
- With a stub podman recording arguments and stdin: the argument list
  `exec -i <container> sh -c <fixed script>`; the SQL bytes arrive
  unchanged, also from a path with spaces; each status of the table gives
  its message and a nonzero status; `[OK]` only on success.
- Output: a stub that fails with status 3 and writes
  `psql:<stdin>:7: ERROR: ... PRIVATE_MARKER ...` gives a message with line
  7 and without the marker. With a NOTICE on line 2 (also with a marker)
  before that error, the message still names line 7; with only a NOTICE, or
  a prefix that is not a positive number, it names no line. No captured text
  reaches the output or an exception in any case.
- The fixed script, run with real `sh` and a stub psql: `PGPASSWORD` equals
  the file's content for a password with `$`, `'`, `;` and spaces; the
  password is not in psql's arguments; `-w`, `--no-psqlrc`, `ON_ERROR_STOP`,
  `--single-transaction` and `--file=-` are passed, `-d` is not;
  `PGDATABASE` holds `POSTGRES_DB` literally, also a value like
  `host=other dbname=x`; `PGCONNECT_TIMEOUT=5`. With inherited
  `PGHOSTADDR=192.0.2.1` and `PGSERVICE=other`, psql gets
  `PGHOSTADDR=127.0.0.1` and no `PGSERVICE`. A missing variable, and a
  missing, unreadable or empty password file, give their own status and the
  stub psql never starts; a missing `cat` or `psql` gives 127. (The demo's loopback accepts any password, so this
  test, not the lab, proves the password is delivered.)
- `build/` is byte-for-byte unchanged after a success and after a failure.

Acceptance (the normal scenario after `03-dev-up`, the real command against
app1, whose `seed-database` init container creates `demo_seed (name,
value)`; the test SQL lives under `acceptance/`, never under `components/`):

1. `('dev-seed', 'v1')` is inserted; a separate psql query finds it.
2. An `ON CONFLICT DO NOTHING` script run again leaves exactly one such row.
3. A script that inserts `('dev-seed-partial', 'x')` and then fails on a
   known line with `SELECT 'PRIVATE_MARKER'::integer` exits nonzero; the
   message names that line and does not contain `PRIVATE_MARKER`;
   `dev-seed-partial` is absent.
4. Container IDs and start times are unchanged; no new containers.
5. The checksums of `build/dev/*/credentials` are unchanged.

A successful connection alone never counts as proof that the SQL ran.
Lab-only questions: the `podman exec` user can read the password file, and
psql reports the line number with `--file=-` as expected.

Documentation: a short section in the existing development documentation
(the two commands, the component argument, completed migrations, the
superuser credential and `SET ROLE`, repetition and `--single-transaction`
with its exceptions, the fixed error texts with the line number, and the
sentence on release seeding above), and the contract in
[the review guide](docs/REVIEW_GUIDE.md) where development flows are
described. This item's status and known gaps are updated when it is
implemented and again after the lab run.

Delivery: commit and push to a working branch, not to `main`; the product
owner runs the lab from that commit before the merge. Real
Podman/PostgreSQL behavior is outstanding until then.

## 80. Mount a declared secret file directly through MOUNTS

Status: **done and lab-verified** (2026-11-02, high priority, requested by
the product owner): the matrix, `--status-retry` and `--host-setup` passed
CLEAN PASS on `a6197bf` ([results](acceptance/RESULTS.md)), with the
in-container check of app3's two secret files in `--whoami`. `deployment/mounts.py`:
`secret_reference()` tells a secret file from a component file; a secret file
adds the Pod volume `<secret-id>-mount` for the existing Secret, and the key
check and the unused-secret check are the existing ones (`check_secret_keys`,
`check_links`). Demo app3's trust chain now uses it instead of manifest
volumes. Product/unit tests: `test_mounts.py` (paths and volume written out,
rendered and secret files in one container, init container, bytes of a PFX
and a final newline, bundle install twice, uninstall, validate line, errors);
acceptance harness: `whoami-chain-mounts` also requires both mounts to be
read-only, with a local negative test.

Review of `fb4f753` (2026-11-02), fixed with regression tests: a key no
source provides was found only when `materialize` ran, after `prepare` had
written dev config and removed registrations (1); its message named
`config.yaml` and a generated volume instead of the `MOUNTS` line (2); the
"before writes" and "without reading" tests did not prove either (3); and
`test_whoami.py` ran its last class only through discovery (4). The key
check (`deploy.check_selected_keys`) now runs in `prepare` and `install`
right after the preflight and before the first write, and in `validate`; not
in `init-config` or the dev preflight of `dev/demo-credentials.sh`, because a
source that mixes generated and delivered files (app1's `credentials/todo`)
cannot show its delivered keys before delivery. The tests compare the whole
`build/` or `state/` tree before and after a refusal, and block opening the
credential files during `validate`.

Need: a component author mounts one file of a declared `SECRET_FILES` Secret
into a container without writing `volumes` and `volumeMounts` in the
manifest. Decided scope: the existing `MOUNTS` gets a second kind of source,
exactly one whole reference `@@secret:<secret-id>/<key>@@` to one of the
component's own `SECRET_FILES`; no new file, top-level field, syntax,
folder or wildcard mounts, sharing rules, mode or volume-name settings,
migration or framework. A component file under `files/` keeps today's
rendering.

```yaml
SECRET_FILES:
  app-ingress-trust-chain:
  - path: cert
MOUNTS:
  app:
    /sql/create-report-user.sql: sql/create-report-user.sql    # rendered file
    /run/secrets/trust-chain/root.crt: '@@secret:app-ingress-trust-chain/root.crt@@'
```

Required behaviour: the platform mounts the existing Secret itself (no copy),
each key read-only at its path, byte for byte (no substitution or decoding, so
PFX works); regular and init containers by today's naming rules; component
files and secret files together; the same file in several containers or
paths; no volume name for the author to write. Validation: the whole
reference, a declared own Secret, the key when the sources show it (not yet
delivered or generated files keep today's handling), one container of that
name, today's target path rules, no collision with a mount or volume of the
Pod; `validate` reads no secret content and the mount counts as a use of the
Secret. Lifecycle unchanged: `MOUNTS` stays in the release's
`config.defaults.yaml`; init-config, validate, dev, bundle install, same
version reinstall, retry and uninstall keep working without new state.

## 79. Acceptance scenario for a product without a gateway or Identity

Status: **planned, low priority** (2026-11-01, requested by the product owner).
Not implemented. The product owner expects a reverse proxy to be needed in
practice, so this only proves that the optional case works; it does not make
it a supported delivery shape on its own.

Why: `gateway:` and `identity:` are optional in `bundles.yaml`, and the
platform tests cover a product without them (the `WORKER` fixture). Every lab
scenario installs platform, so a product without a gateway has never run on
real Podman/systemd.

Scope:

- A small product in the harness, generated like the renamed product: one
  component with a PostgreSQL Pod and an app Pod whose init container runs a
  `MOUNTS` SQL file (the `orders` example from the product owner's review on
  2026-11-01), no `route.conf`, no `client.yaml`, no `gateway:`/`identity:`.
- Lab steps: build, transfer, host preparation, `init-config`, `validate`,
  `install`, health, the SQL login check (right password accepted, wrong one
  refused over the container address), reboot, repeat install, `uninstall`.
- Check what host preparation needs without a public port: `prepare-host.sh`
  requires `--port` today and opens it in the firewall. Decide with the
  product owner whether the port becomes optional or stays required.

Out of scope: making the demo product itself gateway-less, or documenting it
as a recommended layout.

## 78. Keep the acceptance harness in step with the product

Status: **implemented with local tests** (2026-11-01), requested by the
product owner the same day. The last "done when" condition, a product change
that removes a concept reaching the lab without a harness-only NOT CLEAN, can
only be shown by the next such change.

Delivered:

1. Fixtures from the product: `test_release_builders.py` runs the lab's help,
   identity and platform upgrade builders (`HELP_BUILD`) on a copy of the files
   Git tracks, with the real `bundle.py`; it replaces a hand-written mini
   product in `test_identity.py` that still had `config/common.defaults.yaml`.
2. File-only actions run locally: besides the earlier inventory-drop,
   registry and app1 upgrade-build tests, `renamed-remove-manual` now runs its
   own script on the generated product with the real `bundle.py`; only Podman,
   curl, `dev.sh` and the smoke test are stubbed.
3. Removal sweep: `test_removed_concepts.py` fails when lab code or a harness
   test uses a removed field, layout or placeholder (`REMOVED`, extended in
   the same change that removes one); the review guide's removal checks name it.
4. `test_local_podman.py` checks the postgres image's loopback trust with a
   real container when `LOCAL_PODMAN=1`; skipped otherwise. It has not run on
   real Podman yet (none in the implementation environment).

Why: during backlog 77, five lab runs stopped NOT CLEAN on harness defects,
never on product code, and each cost a 10–30 minute lab run. The harness unit
tests were green because they replaced the product with stubs and hand-written
fixtures that did not follow the product's changes:

| Lab run | Defect | Why the harness tests passed |
| --- | --- | --- |
| `c77-renamed-0459e5a` | inventory-drop popped removed `routes`/`clients` | the scenario tests stub every guest action |
| `whoami-ff53717` | report login over `127.0.0.1`, which the postgres image trusts | depends on the image's `pg_hba.conf`; no real container |
| `c77d-normal-64a2c65` | registry fixture used the removed standalone layout | `bundle.py` was stubbed |
| `c77e-renamed-131f362` | inventory-drop left `@@CLIENT_ID@@` without `client.yaml` | the test checked the catalog, not validation |
| `c77f-status-retry-a57496d` | probe required the removed `upgrade` field | hand-written descriptor fixture |

Fixed one by one (`6210670`, `374a372`, `131f362`, `68fd050`, `e5031cd`;
the matrix on `7f58936` is CLEAN PASS); those fixes already use the real
descriptor, `bundle.py`, `./deploy.sh validate` and the guest action's own
script. This item makes that the rule.

Scope:

1. **Fixtures from the product.** Harness tests build descriptors, catalogs
   and fixture products from the real code (`catalog.source_descriptors`,
   `renamed_product.generate`, the real `bundle.py`), not by hand. Review the
   remaining hand-written fixtures in `acceptance/test_*.py` and replace those
   that copy a product format.
2. **Run file-only DEV actions locally.** The `remote.sh` actions that only
   edit or build files (renamed generate, inventory drop, manual removal, the
   registry fixture's catalog and image lookup) run in a temporary tree in the
   harness tests, with only Podman calls stubbed.
3. **Sweep the harness when a product concept is removed.** When a field,
   layout or placeholder leaves the product, search `acceptance/` for it before
   the change is complete. Add this to the review guide's removal checks
   ([section 4](docs/REVIEW_GUIDE.md#4-review-removal-and-failure-paths)).
4. **Optional local check with real Podman.** A few assumptions about
   container images (such as the postgres image trusting loopback) need a real
   container. Run them when Podman is available locally and skip them
   otherwise; they never replace the lab.

Done when: the four points are in place, a deliberately stale fixture or
removed field makes a harness test fail locally, and the next product change
that removes a concept reaches the lab without a harness-only NOT CLEAN.

## 77. Make a component intuitive to write: env files, mounts and shared secrets

Status: **implemented and verified on real Podman/systemd**: the current code
(`7f58936`, including the review fixes) passed all seven matrix scenarios,
`--status-retry` and `--host-setup` on 2026-11-01 (CLEAN PASS,
[latest results](acceptance/RESULTS.md)).

What a component author writes now ([contract](docs/COMPONENTS.md)):

- `bundles.yaml`: `product`, `gateway`, `identity` and `components: [ids]`.
  Dependencies, routes, clients and API secrets are derived from the files.
- One `config.defaults.yaml` per component: settings, `SECRET_FILES` (with
  path) and `ENVIRONMENT` (each container's variables, shipped with the
  release), and `MOUNTS` for files with secrets (templates under `files/`,
  mounted read-only from a generated Secret). One secret form, `@@secret:<id>/<key>@@`; an API declares its own
  secret and Identity's `ApiResources__<n>__ApiSecrets__0__Value` line names it.
  `@@CLIENT_ID@@`/`@@CLIENT_BASE_PATH@@` come from `client.yaml`.
  `SECRET_TEMPLATES` is only the platform's internal form; a config file that
  contains it is refused.
- `prepare` runs only in the source checkout and `install` only from an
  unpacked component bundle; the standalone mode and `examples/` are gone.
- `PUBLIC_ORIGIN`/`HTTPS_PORT` only in the gateway's `config.yaml`. Every
  install renders again; only a downgrade is refused. Settings or secret IDs
  missing from the operator's `config.yaml` come from the release defaults.

Decisions by the product owner (2026-10-30 and 2026-10-31): config in as few
files as possible, easy to read, no name or path that no file states, only what
is needed now, and no code for earlier formats (there are no customer
installations). The design history is in git.

**Format decision (product owner, 2026-11-01):** the current component format,
described in [docs/COMPONENTS.md](docs/COMPONENTS.md), covers today's needs and
is the base for further work: `bundles.yaml` (product, roles, component list),
one `config.defaults.yaml` per component with `SECRET_FILES`, `VOLUME_FILES`,
`ENVIRONMENT` and `MOUNTS`, `client.yaml` for OIDC clients, and the existing
manifest and file layout. It is not reorganised as a side effect of other work.
A new field, an alternative spelling or a changed meaning needs a concrete use
problem and an explicit product-owner decision. Fixes that bring the code in
line with agreed behaviour, clearer error messages, explanatory comments and
ordinary component content within the format need no format decision. This is
not a permanent freeze: there is no format version, migration code or support
for earlier formats (there are still no customer installations).

Done and verified on real Podman/systemd (`7f58936`, c77g runs):

- `MOUNTS` demo: app1's seed SQL `020-report-role.sql` creates `todo_report`
  with the generated `app1-report-password`; `seed_content` in the acceptance
  run logs in with it (and is refused with a wrong password), in dev and prod
  and in the renamed product. The first real run, `whoami-ff53717`
  (2026-10-31), was NOT CLEAN at
  `03-dev-up`: "a wrong password was accepted". A harness defect: the check
  logged in over `127.0.0.1`, which the postgres image's `pg_hba.conf` trusts
  (initdb's default), so no password was checked. The check now connects to the
  container's own address (`scram-sha-256`); verified against a local
  `postgres:17.11` container and in the lab (`whoami-64a2c65` onwards).
- Independent review of `64a2c65` (2026-11-01), fixed with regression tests
  and verified in the c77g runs: an API install interrupted before its registration
  value blocked the retry (F1); a symlinked directory under `files/` let
  `MOUNTS` and bundles read files from elsewhere (F2); an unknown placeholder
  was repeated in the error (F3); fixed text with `;` in an `ENVIRONMENT` line
  without a secret was refused (F4); a file group in `config/dev.yaml` was
  applied to every component (F5, now per ID in the owning component); the
  status/retry probe read the removed `upgrade` field (F6); `init-config`
  wrote config before checking `ENVIRONMENT`, `MOUNTS` and manifests (F7).
  Removed with it: unused `ENTRY_KEYS`, `FILES_DIR` and image-check branch,
  pending records without version, the special `GENERATED_SECRETS` message,
  the 0.2.0 upgrade harness and stale documentation of removed fields.

Remaining in this item:

- Open from the review: `registration_stage` mixes kept and selected
  registrations and should be split; receiver volume names (`<gateway>-routes`)
  must be repeated in manifests; the production manual still needs a
  paper-friendly bootstrap (backlog 69); a complete add-an-app walkthrough
  tested as an example.
- Not started from the original scope: CA trust profiles, an example
  application for the organisation's SPA/.NET architecture.

## 73. Parse command lines with argparse subcommands

Status: implemented with local tests (2026-10-28); no real Podman/systemd run
yet. Split out of item 69, where the product owner asked for it on 2026-10-26
as part of WP2/WP3.

Delivered: `deployment/cli.py` uses argparse subcommands (one parser per
command, `allow_abbrev=False`, repeated flags refused, per-command `--help`)
and accepts exactly the earlier forms plus `--verbose`; `bundle.py` parses
`[<component> ...] [--verbose]` the same way. Decision on the usage stream:
usage errors now go to stderr (with the `Usage:` line and `ERROR:`), and
`--help` exits 0 on stdout instead of 2; the two wrapper tests and one CLI test
that read usage on stdout changed with it. Tests: `test_cli_output.py`.

Review of `731b97f` (2026-10-29), fixed in the follow-up commit: a repeated
`--verbose` before and after the command passed (subparsers have their own
namespace), `build-bundle.sh` accepted repeats and printed lowercase
`usage:`/`error:`, and `uninstall --` or `init-config -- app1` were accepted
where the old parser refused them. `deployment/arguments.py` now holds the
shared parser (`Usage:`/`ERROR:`), counts repeated flags over the whole line
and refuses `--`; both commands use it.

Implementation remains owned here; [item 75](#75-make-python-lifecycle-code-easier-to-follow-diagnose-and-change)
reuses the resulting parser and does not commission a parallel CLI rewrite.

### Problem

`deploy.sh` (`deployment/cli.py`) parses `sys.argv` by hand: one compound
validity expression decides which forms of `validate`, `prepare`, `install`,
`uninstall [<component>] [--delete-data]`, `init-layout`,
`init-config <component>` and `status [--json]` are accepted. It works for
today's few options but is hard to extend, gives no per-command `--help`, and
every new option (item 66's `install-set`, WP3's `init-config --settings`)
would grow the same condition. `scripts/release.py` uses one flat `argparse`
parser whose options are shared by every operation and checked afterwards
("setup arguments are only accepted for setup").

### Task

Use standard-library `argparse` with subcommands (`add_subparsers`, one parser
per command declaring only its own arguments, `allow_abbrev=False`) for
`deploy.sh`, and for every new command line from its first version: item 66's
install-set entry point and item 69's `<product>-admin` and `<product>`
commands. No third-party CLI library (offline hosts, fapolicyd, Python 3.6).

### Constraints

- Release interface: newer tools call older releases' `deploy.sh`, and the
  manual, the harness and the tests use its current forms. Keep accepting
  exactly those forms with the same meaning.
- Keep the exit codes (2 usage, 1 failure, 3 needs input where defined) and the
  usage and error messages and streams that tests, the harness and the manual
  rely on, or change them together with those consumers. argparse writes usage
  errors to stderr where `cli.py` prints its usage line to stdout today: decide
  once and update the consumers in the same change.
- Component arguments keep their current check (`common.ID`, then the bundle's
  own descriptor); argparse does not validate component names against a list.
- Prompts with defaults for paper operation (item 69) are a separate layer on
  top of parsing: ask only when an option is missing and stdin is a terminal;
  otherwise fail as today.
- `scripts/release.py` is not converted: item 69's WP6 removes that flow.

### Verification

Parser tests per command: every accepted form, unknown and misplaced options,
refused abbreviations, a missing or extra component, `--help` per command and
the exit codes. Existing CLI tests and the acceptance harness pass unchanged
(or are changed together with a deliberate message change). Python 3.6
compatibility (vermin). Update README's command section and the review guide's
"CLI entry point" contract.

## 74. One operator message convention and Python logging

Status: implemented with local tests (2026-10-28); the journal lines are not
yet verified on a real host. Split out of item 69, where the product owner
asked for it on 2026-10-26 as part of WP2/WP3.

Delivered: `deployment/output.py` (standard-library `logging`, `%(message)s`,
INFO to stdout and WARNING/ERROR to stderr through handlers that follow the
current streams, `--verbose` for DEBUG); every operator `print` in
`deployment/` and `bundle.py` goes through it, data stays `print`. Convention
chosen: the existing `[OK]`, a final `PASS: ./deploy.sh <command> completed`,
`WARNING:`/`ERROR:` on stderr; `bundle.py`'s `[WARN]` became `WARNING:` on
stderr. `+ command` lines are DEBUG, so they are hidden without `--verbose`;
the harness's platform-downgrade check, which proves no image operation by
their absence, now asks the old release's `install --help` and passes
`--verbose` only where it exists (older releases print them unconditionally).
Journal: `init-layout`, `init-config`, `install` and `uninstall` write a start
and a result line (one syslog datagram per line, identifier `<product>[pid]`),
naming the executing bundle's version and, for uninstall, the removed
installed version; `prepare-host.sh` does the same with `logger`; neither stops
a command without a journal.

Review of `731b97f` (2026-10-29), fixed in the follow-up commit: on Python
3.6 a failed `SysLogHandler` connection could leave a handler without a
socket, so a later `configure()` or interpreter exit raised; the
`SysLogHandler` is replaced by `output.JournalHandler`, which opens and closes
one datagram socket per line and keeps no state. The downgrade probe passed
`--verbose` to releases that refuse it. The uninstall line named the bundle's
version instead of the removed one. `HOST-PHASE:` and the
harness's `[OK] validated`/`PASS:` lines are documented as parsed interfaces
in the review guide. Outstanding: `journalctl -t <product>` on a real OL9 host
after install and uninstall (the per-user journal must be persistent, item 64),
and a run under a real Python 3.6 (not available where the fix was made).

[Item 75](#75-make-python-lifecycle-code-easier-to-follow-diagnose-and-change) owns
additional lifecycle decision/phase DEBUG context after this infrastructure is
integrated; handlers, streams, audit policy and existing review fixes stay here.

### Problem

Operator output is `print` in Python (about 24 calls in `deployment/`, 5 in
`bundle.py`, 14 in `scripts/release.py`) and `printf`/`echo` in shell, with no
documented convention and no Python `logging`. Prefixes vary (`[OK]`, `PASS:`,
`INFO:`, `START:`, `ERROR:`, `WARNING:`, `HOST-PHASE:`, `+ command`), stdout and
stderr are mixed without a rule, `release.py` parses `HOST-PHASE:` from
`prepare-host.sh`, many assertions in the tests and the acceptance harness match
these strings, and nothing records afterwards what the administrator or runtime
account did, which matters on closed networks.

### Task

- One convention, written into the review guide: completed steps `OK:` (or the
  existing `[OK]`, chosen once), `WARNING:`/`ERROR:` on stderr with the next
  action in the same message, a final `PASS:` line, no secret values. Results
  and data (the `status` table, `--json`, rendered output) stay plain `print`
  on stdout.
- Python: standard-library `logging` (Python 3.6, no extra packages) configured
  once in each command's entry point (`deployment/cli.py`, `bundle.py`), format
  `%(message)s` so visible text is unchanged; `INFO` to stdout,
  `WARNING`/`ERROR` to stderr (two handlers, since the default handler writes
  everything to stderr). `--verbose` (item 73) enables `DEBUG`, which carries
  today's `+ command` lines.
- Audit trail: one line per operator action and result to the journal via
  `logging.handlers.SysLogHandler` (`/dev/log`), identifier `<product>`, so
  support can ask for `journalctl -t <product>`. Shell scripts use
  `logger -t <product>` for the same; their terminal output stays `printf`.
  Without `/dev/log` (tests, containers) the command still works.
- Markers that other code parses (`HOST-PHASE:`, `PASS:`) become a documented,
  tested interface or are replaced by exit codes or `--json`.

### Constraints

- Keep existing messages and streams that tests, the harness and the manual
  rely on, or change them together with those consumers.
- Never log secret values, complete connection strings or config contents,
  also not at `DEBUG` or in the journal (credential-retention contract).
- Not in scope: `scripts/release.py` (removed in item 69's WP6) and
  application/container logs (already in journald through systemd and Podman).

### Verification

Tests for format and stream per message class, `--verbose`, the syslog handler
(with a fake socket), absence of secret values in every handler, and logging
reset between tests (configuration is global). Existing tests and the
acceptance harness pass unchanged. A real Podman/systemd run checks
`journalctl -t <product>` after install and uninstall. Update the review guide
with the convention and README where it shows output.

## 75. Make Python lifecycle code easier to follow, diagnose and change

**Done 2027-01-01 (tools `0.3.56`); closed by the product owner.** Lab-verified: six runs on
`d794f6c`, and three on `1923fb8` with slice 4
([results](acceptance/RESULTS.md#one-run-on-1923fb8)). The goal was to reduce the work
needed to understand and change the existing product before adding features. Two small
proposals that were not carried out moved to
[113](#113-optional-simplifications-from-the-quality-review).

### Assessment and changes

Slice 1 is implemented and was approved in an independent review (2026-12-31).
C1 and C2 of slice 3 (tools `0.3.54`) and B1 of slice 2 (tools `0.3.55`) were
approved in a second review (2027-01-01); its corrections are in tools `0.3.56`. These are maintenance findings, not defects. The one
approved relaxation is the end of support for releases older than B1, below.

#### Slice 1: registration staging (implemented 2026-12-31)

[copy_kept_registrations](deployment/registrations.py#L29-L82) now holds
everything about what is already installed. The rule all three roles share is
one line, `kept = component not in replaced`. Before, it was tested in four
places among three interleaved role branches. A rule for clients alone still
belongs in the client branch, and its developer must also know which
components are replaced and how `registration_stage` finds removals.
[registration_stage](deployment/registrations.py#L85-L201) shows the
rest in order: role directories, kept registrations, declarations and
removals, indexes, imports. Splitting those further was dropped, because the
new functions would mostly pass arguments along.

| Developer question | Before | Now |
| --- | --- | --- |
| Which installed clients are kept? | `left_out`, then its use in each role branch of a 160-line function | The `kept` line |
| What if a client write is interrupted? | A comment in the client branch | The docstring: a component being installed or uninstalled is not read from what is installed, except that links are refused. The release's files write it again. |
| Where is the rule changed? | Up to four conditions | For all roles, the `kept` line. For clients alone, the client branch. |
| Which test shows it? | `test_retry.py`, `test_registration_removal.py` | The same |

```sh
PYTHONPATH=tests python3 -B -m unittest \
  platform_tests.test_retry.RetryTests.test_partial_public_client_write_resumes_from_the_incoming_descriptor \
  platform_tests.test_registration_removal
```

Behavior is unchanged with one exception: with several faults at once, a linked
role directory is named before a fault inside another one. `normal`, `--whoami`
(API registrations), `--renamed-product` and `--rpm-manual` (uninstall) passed on `d794f6c`.

#### Slice 2: interrupted removal (B1 implemented 2026-12-31)

**Main finding at `ebd9b31`.** Two programs shared one deletion. `deploy.sh` deleted the volumes
the installed YAML names and cleared `pending-operation.json`. Only then did
[runtime.uninstall](tools/runtime.py#L1176-L1228) delete volumes that earlier
releases declared. `pending-deletion.txt` existed for that interval. It had to be
written before `deploy.sh` started, so a second set of rules decided whether it
still applied (`resolve_deletion`).

**Now.** The release's `deploy.sh uninstall` does the whole removal:

- Every attempt stops the service and checks unit and pods (`stop_service`).
- `--delete-data` deletes every `<component>-*` volume Podman lists
  (`delete_volumes`), before `pending-operation.json` is cleared. An interruption
  leaves that record, and the same command continues with what is left.
- Before the first change, also when it is run directly, it refuses names that
  overlap with an installed or uninstalled component (`check_volume_names`), and
  another data choice on a retry.
- It drops login settings that point Podman at another storage
  (`layout.PODMAN_VARIABLES`). Before, only `myproduct` did. Deleting by prefix makes
  this matter for a direct `deploy.sh` too. The tools have the same list, because they
  are installed separately; a test compares them.

`pending-deletion.txt` and its functions, `stop_resumed`, the tools' own volume
deletion, the fields `volumes` and `stopped`, and the reading of volumes from the
installed YAML are gone. The tools only delegate.

**Product owner decision (2026-12-31).** Support for releases older than B1 ends
before the first customer installation, without migration code or two record formats.
Config, credentials, databases, registrations and install records keep their format,
so an installation from before B1 upgrades in the ordinary way. `--upgrade-from 7609ec8`
passed on `d794f6c`. Its conditions:

1. Finish any interrupted operation with the old version first. The new releases
   refuse an old uninstall record.
2. Install the new tools and the new release of *every* component.
3. Uninstall nothing until all are upgraded. An old release leaves volumes of still
   earlier releases, and cannot read the new record of an interrupted uninstall.

After the first customer installation a change like this needs a migration.

| Stop or failure | Behavior | Test |
| --- | --- | --- |
| After the service stopped, then a reboot | Stops and checks again | `test_a_service_started_by_a_reboot_is_stopped_before_its_files_go` |
| After the YAML is gone; between two volumes; a volume in use; after the last volume | The same command finishes | `test_each_interruption_is_finished_by_the_same_command` |
| Podman cannot list volumes | Stops, keeps the pending operation | `test_volume_inspection_error_remains_pending_and_is_not_absence` |
| Another `--delete-data` choice | Refused before any change | `test_another_data_choice_is_refused_before_any_change` |
| Overlapping names, or an unreadable uninstall record | Refused before any change | `test_data_that_could_be_another_components_is_not_deleted` |
| A completed removal that kept the data | Never deleted by a later command | `test_data_that_was_kept_is_never_deleted_by_a_later_command` |
| Any other moment | The same command finishes | `test_sequences.py` stops at every change, half of them followed by a reboot |

**The eleven prototype failures**, all in tests of the replaced mechanism:

- Five used `stopped`, `volumes` or `runtime.DELETION`.
- Three had a Podman stand-in without `volume ls`.
- One expected no stop on a retry.
- One expected the tools, not the release, to refuse another data choice.
- One only followed from an earlier failure in the same test.

Each was rewritten for the new behavior. Tests of the tools' own stop and deletion
now test `deploy.sh`.

State during removal, assessed at `ebd9b31`; B1 has since
removed `pending-deletion.txt`. "Release" is the component's `deploy.sh`, "tools" is
`myproduct`, "admin" is `myproduct-admin`:

| State | Written and removed by | Read by | Without it | Another source? |
| --- | --- | --- | --- | --- |
| `pending-operation.json` | Release, for install and uninstall; removed as the last step | Release, status, tools, admin's check | A retry forgets owners to restart and the data choice once YAML and registrations are gone | No |
| `pending-deletion.txt` | Tools, from before `deploy.sh` until the last volume is gone | Tools, admin's check | Volumes of earlier releases stay after an interruption, and a repeat refuses them as kept data | Yes, the pending operation, with B1 |
| `installed/` | Release: last step of an install; removed late in an uninstall | Release, status, tools, admin's check | Completed and started versions cannot be told apart | Partly: metadata plus no pending operation. Not if the pending record is lost. |
| `metadata/` | Release: before registrations; removed after the marker | Release: dependencies, roles, owners | Other components cannot be checked or restarted without their bundles | No |
| `uninstalled/` | Release, before the marker goes; tools for an accepted older delivery; removed by a completed install | Release, status, tools, admin's check | The next `myproduct` reinstalls the component, or an older release starts on newer data | No |
| `environment/` | Release, before the marker; removed after it | Release, tools | An install without `--environment` silently drops settings or an API secret | No |
| `routes/`, `clients/`, `apis/` | Release, after the owners are recorded | Release: staging, the owners' Secret | Owners cannot be rebuilt while another component is installed | No |
| YAML and Quadlet files | Release; removed after the stop | systemd, release | The service does not start. An uninstall reads its volumes there. | Volumes: Podman, with B1 |
| Podman volumes | Podman, when a service starts; removed by release and tools | Database guard, tools | This is the data | No |

Recommendation per mechanism at `ebd9b31`; those that depend on B1 are carried out. Frequencies are unknown unless stated:

| Mechanism | Scenario | Consequence without it | Recovery today | Possible simplification | Recommendation |
| --- | --- | --- | --- | --- | --- |
| `pending-deletion.txt` | A stop between the release's last step and the last old volume. A volume in use caused it in the lab; power loss there is only simulated. | Old data stays although deletion was asked for | Same command | B1 | **Replaced** by B1 |
| `stopped`, `stop_resumed` | Reboot after the stop, before the files go. Exercised in the lab. | Files of a running service are removed | Same command | B1: stop every time, with one check of unit and pods | **Replaced** by B1 |
| `volumes` in the pending record | Retry after the YAML is gone | Volumes are forgotten | Same command | B1: ask Podman | **Replaced** by B1 |
| Refusing a changed data choice | The operator repeats with or without `--delete-data` | Kept data is deleted, or deletion is only half done | Use the first choice | With B1 only the release checks it | **Keep** the refusal, once |
| Giving up an unfinished install | A release never starts and blocks the others ([118](#118-a-release-that-cannot-start-blocks-a-newer-platform)). Exercised in the lab. | No other component can be installed | `--uninstall` | None that keeps the way out. B1 removes its special case for missing YAML. | **Keep** |
| `owners` in the pending record | A failure while the proxy or Identity restarts | A removed address or sign-in stays active | Same command | Restart all owners on a retry: small gain, more downtime | **Keep** |
| Uninstall record without a delivery (one empty line) | Today's code writes it only if both marker and record are lost during an uninstall | None in ordinary use | "Ask for help" | Refuse there, and remove the form from both readers and `check_not_older` | Not done; moved to [113](#113-optional-simplifications-from-the-quality-review) |
| Refusing an older release on kept data | The operator installs an older delivery | An old program runs on a newer database | Deliver the right version, or delete the data | None | **Keep** |
| `removal_check.py` | Packages are erased while something still runs | The release that could uninstall it is gone | Repeat the runtime command | Reviewed after B1, below | **Keep** |
| Direct use of `deploy.sh` between tools commands | Someone ignores the manual | A stale deletion choice | `resolve_deletion` drops it | Nothing left to drop with B1 | **Simplified** by B1 |

Manual recovery or [restore from backup](#3-database-backup-and-credential-recovery-procedures)
is not proposed for any of these. Restore is untested, and B1 keeps automatic
recovery with less code.

#### Slice 3: installation (C1 and C2 implemented 2026-12-31)

At `ebd9b31`, `runtime.install` was 196 lines with 25 `if`
statements. An ordinary first installation or upgrade is a short path: read
status, choose components, then `init-config`, credentials and `deploy.sh install`
for each. It is hard to see, because most of the function handles environments
and unfinished installs.

- **Where it is decided.** `selected` runs before the first change and again
  after a resumed install. `with_identity` can add Identity both times,
  `up_to_date` decides at each component's turn, and `deploy.sh install` can
  refuse. The repeat is needed: finishing an install changes the
  status, and Identity can change what an API needs.
- **How often status is read.** Once, again after a resumed install, and once for
  the final table. That is right. What was repeated is turning the same report
  into a lookup by name, for each component and in several functions (C1).
- **Planning and execution.** They meet at `init-layout`. Before it, only
  `accept_older` writes.
- **In the release.** `install_components` checks and `apply_component_install`
  changes. That division is clear. Keep it.

| Proposal | What gets simpler | Cost or risk | Recommendation |
| --- | --- | --- | --- |
| C1. `status_report` returns the components by name | One lookup, made where status is read, so it can never be older than the report. Replaces those in `complete`, `selected`, `with_identity`, `install`, `resumed_release`, `uninstall` and `deletion_begun`. | The releases' JSON is unchanged | **Done** |
| C2. The check for a dropped environment is a named function, `check_environment_kept` | `install` shows its steps | Same place in the order, same messages | **Done** |
| C3. A named command finishes an unfinished install of another component first, as a run without a name does | Removes the `first_change` search and one refusal with its manual row | The command also takes credentials, applies settings and restarts services of a component that was not named | **Dropped** |
| C4. Leave the dropped-environment check to `deploy.sh install`, which makes it too | Removes the tools' environment record reader and C2's function, about 80 lines | The refusal comes after a change: delivered credentials are already moved, also when one component is named, and earlier components are installed. A new one could start without its settings from the file. | **Dropped** |
| C5. Remove `resumed_release` and let the operator give the install up | 24 lines | The case was seen in the lab. Giving up also stops the version that ran before. | **Keep** |

A shared package file for the two environment record readers (113) is not
recommended now. The tools and each release are installed separately, so it would
still exist in two versions on a server.

#### Slice 4: validating an environment and a configuration

Analysed at `d794f6c` and reviewed, 2027-01-01. Each check suspected of being
a duplicate was removed in a copy, one at a time, and the product test modules that
concern it were run. Differences between the commands were tried with the test fixtures.

**Which checks run when**

| Step | Knows | Checks |
| --- | --- | --- |
| A. Build and dev | The catalog and every component's source | `catalog.load_catalog`; dev also runs D |
| B. `check-environment`, in every listed release before the first change | The release, the environment file, what is installed. Not the operator's `config.yaml`, which a first installation does not have yet | `deploy.check_environment` |
| C. `init-config`, at the component's turn | Also the new configuration and the gateway's public settings | `resolved_defaults`, D |
| D. Declarations, in C, E, dev and `validate` | The complete configuration | `effective_config` and `validate_component` (`effective_documents`, database layout, client route) |
| E. `install`, at the component's turn | Also the delivered credentials and registrations | `install_checks`, D, selected keys, generated files, digests |

`environment.py` and `render.py` hold the rules. `deploy.py` mostly decides when they run.

**Where does a new rule go?**

| Kind of rule | Places to change today |
| --- | --- |
| Names and text of `ENVIRONMENT` lines, also in an environment file | One: `environment.check_values`, or `read_overrides` and `read_environment_file` for the file's own structure |
| A merged line on its own, such as an unset variable | One: `environment.with_recipes`. `check_environment` and every D run it |
| A line against the component's containers | One, if it fits in `environment.check_container`. **Two** if it needs its own function or other input, as `check_client_settings` does: `environment.apply` and `check_environment` each list these checks |
| Manifests | One: `effective_documents`. Not checked at B: a release's manifests are checked in the source checkout, by dev and `validate` |
| The component's configuration | One: `validate_component_config`. Impossible at B |
| What is installed | One: `install_checks`. **Two** if the runtime command must refuse it before the first change |
| A new input to the declaration checks | **Five**: every caller calls `effective_config`, then `validate_component`, with the same path, environment and descriptor |

**What is duplicated**

| Check | Finding |
| --- | --- |
| The loop in `check_environment` that resolves every `@@$NAME@@` | A pure duplicate. `with_recipes` has resolved the same lines, with the same messages, earlier in the same function. Every test run passed without it. |
| `check_templates` in `validate_component_config` | No recipe to check. Recipes are added later (`effective_config`), and a file that holds them is refused. On the way it lists the credential directories, so one that cannot be read is refused before the user-manager query. Without it, `effective_documents` refuses it after that query and the temporary registration staging, still before anything is written. Every test run passed without it. The same call in `effective_documents` is needed: two tests failed. |
| The list of container checks in `environment.apply` and `check_environment` | The rules are shared, but the list is written twice and can drift apart. |
| "Only Identity may name another component's secret" | Two rules: `catalog.api_secret_mapping` and `environment.check_container`. With an environment both apply, and the operator gets one message from `check-environment` and another from `install`. Without one, `check_container` only repeats what the build refused. |
| `SECRET_FILES has no <id>` in `with_recipes`, and `templates.validate` | Overlap with a purpose: the first names the operator's file and line, the second only the generated Secret. |
| A dependency missing from `components:` | In `tools/runtime.py` and in `catalog.environment_descriptor`. Needed: separate packages, and only the release knows that the installed Identity makes a component its API. |

**What must be repeated**

- B before C and E: without it, a mistake in the last component's lines is found
  after the first ones are installed.
- D in `init-config` and again in `install`: the operator can edit `config.yaml` and the
  environment file in between, and exported values can differ.
- The environment in E, once more at the component's turn: Identity's installation
  can make a component an API.
- Component files in `validate_component_config`, `effective_documents`, before dev's first
  write and in `materialize`: they can disappear while the host is queried. No test run failed
  without either of the first two, so the reason is the review guide's contract, not a test.
- Selected Secret keys before generation and in `materialize`: generation changes them.

**Where the early check and the installation disagree**

Found by running both on the same input:

1. A variable used in a `MOUNTS` file and not exported passes `check-environment`. It is
   refused at the component's turn, when earlier components may be installed.
   [COMPONENTS](docs/COMPONENTS.md#environment-variables-name) promises the early check only for
   `ENVIRONMENT` lines. Settings with `@@$NAME@@` are not checked early either.
2. An unknown setting, `@@NO_SUCH@@`, in an override passes `check-environment` too. Some
   settings are known only from the operator's or the gateway's configuration.
3. A secret that only the operator's `config.yaml` declares is refused by
   `check-environment`, but `install` accepts it. The refusal is early and changes nothing.
4. An override without variables for a container whose name comes from a setting
   (`worker: {}` for `@@SIDE_NAME@@`) is refused by `check-environment`, but is valid and
   `install` accepts it. This is an error. D2 corrects it.
5. An exported variable whose value is unsafe in its line, such as one with `;`, passes
   `check-environment`. `install` refuses it.
6. An unknown key of a declared secret passes `check-environment`. `install` refuses it.
7. A variable also set in a manifest's `env` passes `check-environment` when any container
   name of the component comes from a setting. `install` refuses it.

The review found 4 to 7. Apart from 4 they are accepted: the early check
knows less than the installation, which still refuses them before it changes its component.

**Proposals**

| Proposal | What gets simpler | Cost or risk | Recommendation |
| --- | --- | --- | --- |
| D1. Remove the repeated variable loop and the empty `check_templates` call. Correct the docstring of `environment.check_container`, which names a function that does not exist, `bundle.check_declarations`. | Two checks a developer must otherwise explain | An unreadable credential directory is refused slightly later, as described above | **Approved** |
| D2. Rules for a line alone go in `with_recipes`, `check_client_settings` included. Rules against containers go in one function that `apply` and `check_environment` both call. | A new rule has one place, also when it needs its own function. `check_environment` becomes a list of steps. | Which of two mistakes is named first can change. In a component whose container names come from settings, an override without variables is left to `install`, which knows the names. That corrects difference 4 and refuses an unknown container later. No component here has such names. | **Approved** |
| D3. `validate_component` takes the configuration, its path, the descriptor and the environment, makes the effective configuration itself and returns both results. | Five callers make one call instead of two. The environment can no longer differ between the two calls, which a docstring now asks for. | Changes signatures that tests and two acceptance helpers use | **Approved**, separately |
| D4. Keep only `api_secret_mapping` as the rule for another component's secret | One rule, one message | `install` without an environment no longer checks the release's own lines again after the build. The two rules differ: one knows the components' roles, the other checks the form of the line. | **Keep both** |
| D5. Check variables in `MOUNTS` files early too | Not simpler: closes difference 1 | A few lines. Running all of `mounts.with_recipes` early would refuse valid releases, since settings such as `PUBLIC_ORIGIN` are not known there. Every listed component is checked, also one that is installed and would be left alone. A variable missing only there would block an upgrade of another component. | **Postponed**; moved to [113](#113-optional-simplifications-from-the-quality-review) |
| D6. One validator for every step, with flags for what is known | Nothing | Hides which information is missing, and why a check waits | **Reject** |

D1 to D3 are implemented, in one commit each. The tables above describe the code before
them. They need no new file, setting, state or class, and change `deployment/` only, not
the tools package. New tests cover an override without variables (an unknown container, a
valid one with a name from a setting, and an unknown one that `install` refuses) and a
generated Secret with the name of a `SECRET_FILES` ID, and that `check-environment` knows
the settings of a present `client.yaml`. An existing test covers a missing one.

The review of the implementation found that a release with its own `CLIENT_ID` or
`CLIENT_BASE_PATH` setting and no `client.yaml` passed `check-environment`, which it did not
before D2. `render.check_no_client_settings` now refuses such a setting there as well, as it
does for the configuration. `check_containers` returns the lines it checked, so `apply` uses
exactly those. This slice [passed three lab runs](acceptance/RESULTS.md#one-run-on-1923fb8).

#### After this item

- Run all six scenarios of the `d794f6c` batch before a release: `--recovery`,
  `--upgrade-from` and `--renamed-product` have not run with slice 4.
- Change the removal again only for a concrete finding.
- The last review recommended no further general cleanup: the expected gain is small.

`removal_check.py` was reviewed after B1, and every check stays. Those for a left
environment record, route, client or API cannot normally fail after a completed
removal, but they are four lines in a clear list and notice an incomplete one.
`unit_properties` and `component_pods` moved there, as it is their only user.

Not investigated further: `deploy.uninstall`
(150 lines) both decides and changes. Row A's list of globals
predates today's [layout.select](deployment/layout.py#L291-L317); recheck callers
before proposing a migration.

### Earlier work

Requested 2026-10-29. Two changes landed on 2026-11-14. The executor in
row C became `deploy.apply_component_install` with the same arguments and
order. A new test now retries an interrupted API owner rewrite in a fresh
Python process using the same unpacked bundle and home directory
(`test_api_registrations.py` and `tests/helpers/retry_driver.py`).
The rename passed `normal-5c64fd1`, `whoami-5c64fd1` and the full matrix on
`443b571`. The fresh-process retry has product tests only.
[Item 93](#93-simplify-configuration-loading-manifest-processing-and-single-component-install)
subsequently simplified configuration, manifests and single-component install.
The October analysis below is historical context, not a list of requirements. Where it
differs, [the assessment above](#assessment-and-changes) applies. In particular,
no volume list and no second deletion record are stored since B1: an uninstall asks Podman.

### Audience, outcome and preserved strengths

A moderately experienced Python developer must be able to understand,
debug, change and test the solution without relying on an advanced AI agent.
Assume familiarity with Podman, Kubernetes-like manifests and the project's
configuration model. For the first change, check whether the developer can
trace a partial client registration, find the rule that governs a retry,
change it in one place and identify the test that verifies the result.

Retain ordinary functions, standard-library dependencies, the catalog/render/
registrations/lifecycle/CLI/status module boundaries, declarative dict lookups,
named install stages, shared validation, and host-independent lifecycle fixtures.
This is incremental code and testability work, not a rewrite, a new deployment
engine, a framework, or documentation as a substitute for clearer code. A large
developer guide and an organised trial with a new developer are deferred.

### Checked revision and coordination

The initial analysis inspected `120d4eb` and the in-flight 73–74 work at
`5bb5e26`. Before delivery, fetched and integrated latest `main`,
`870e85225557da63062dc06801a9fccb161899fe`, and rechecked the affected code
and updated review-guide contracts on 2026-10-29. This is the primary checked revision below. It includes
both `731b97f` (the product owner's review base) and its review fixes in
`5bb5e26`; the earlier `120d4eb` main did not. These are static observations,
not new test results. Reconfirm the base and ongoing work before each slice.

- [73](#73-parse-command-lines-with-argparse-subcommands) and
  [74](#74-one-operator-message-convention-and-python-logging) are now integrated
  on the checked main: argparse, `deployment/arguments.py`,
  `deployment/output.py`, `--verbose` command diagnostics, agreed terminal
  streams and a separate journal audit logger already exist. The earlier
  no-verbose observation applied only to `120d4eb` and is superseded. The
  original observation about command-focused verbose output remains relevant:
  `deploy.run` emits DEBUG command lines, while lifecycle decisions still lack
  comparable phase context. Do not commission parsing, logging handlers,
  operator/audit conventions or the review fixes in 73–74 again. Reuse their
  integrated interfaces; this item adds only justified lifecycle diagnostics.
- [69](#69-paper-first-installation-for-closed-networks),
  [66](#66-install-sets-several-signed-bundles-through-one-entry-point) and
  [RPM plan](docs/RPM-DELIVERY-PLAN.md) own new command boundaries, release
  selection, operation locking, RPM layout/authentication and replacement of
  `scripts/release.py`. Do not refactor that retiring publication tool here,
  redesign its replacement, or create a competing runtime entry point/context.
  Agree ownership before changing a shared lifecycle/path interface; defer
  larger path changes where the selected RPM work is actively changing it.
- Existing `install_checks`, `install_preconditions`, write/restart helpers,
  `uninstall_plan`, atomic owner-YAML publication, pending records and shared
  validation are already present. Do not propose creating these from scratch,
  re-extracting the package, or making all work pure before secret generation.

### Current observations, maintenance assessment and candidate actions

The evidence below is at the checked main revision. Line numbers identify
starting points, not stable interfaces. Maintenance assessments are review
judgments; proposed actions require justification and tests before coding.

| Area | Observed code/dependency | Maintenance assessment | Candidate action, not an implemented fix |
| --- | --- | --- | --- |
| A. Production dependencies | `layout.select` (`deployment/layout.py:308`) assigns `common.STATE`, `FILES_DIR`, `QUADLET_DIR`, `QUADLET_TARGET`, `QUADLET_YAML` and updates the process's XDG environment. `service_user` establishes this; `catalog.component_paths`, pending functions and lifecycle functions then read it implicitly. `DeployFixture.setUp` patches a dictionary of paths and `layout.select`; the fresh-process retry driver patches another subset. | A caller must know earlier initialisation and the selected product. Debugging crosses both the operation and its environment setup; test patching shows concrete coupling. This is not evidence that repeated commands currently fail. | Later, choose a coherent production-path boundary and pass a small explicit path value from the command boundary to its consumers. Assess `ROOT`/release identity and child-process environment separately. Keep stable constants, regex rules and account identity as constants unless a real variable dependency requires otherwise. |
| B. Boundary data | `install_checks` returns a four-position tuple `(descriptor, known, config, config_path)`; `known` overlays the incoming descriptor on installed descriptors. Dev's `check_dev_components` maps component to `(effective config, effective documents)` for every catalog component; production install passes one component's effective config and documents directly, and `materialize_component_manifests` returns its `(YAML text, import volumes)` (backlog 93.3). `registration_stage` returns `(imports, updates, removals)`. `imports` is both volume-to-path-list and, for APIs, an ordered `[staged API directory, persistent API directory]`; after `api_updates`, update bytes include private registered values. | Shape, validation state, source/installed/effective meaning and privacy must be reconstructed from producers and consumers. Positional API inputs hide why two directories are required. Rendered YAML contains Secret data and is sensitive despite base64 encoding. | Name these distinctions at the producer/consumer boundaries; consider small Python 3.6-compatible named results for dev's checked components, staged registration results and materialized manifests where that reduces unpacking ambiguity. Keep dicts for natural lookup and YAML; do not wrap every document in a parallel model. Backlog 93.2 made `materialize` return documents; 93.3 removed production install's single-component `checked` and `rendered` mappings (the component's effective config and documents are passed directly, and its YAML text, serialized before `podman load`, is returned with its import volumes); this row keeps the rest. |
| C. Effect names | `install_component_plan` (`deployment/deploy.py:984`) materializes/generates secrets, loads images, persists pending/metadata/registrations, writes units/imports, restarts services, writes the marker and clears pending. `materialize_component_manifests` explicitly permits secret generation; `registration_stage` writes temporary files. | "plan" suggests calculation, although the function executes. Staging and materialization are also not pure checks. Existing docstrings help, but names should not require reading the entire body to discover critical effects. | Rename the executor to describe execution (for example `apply_component_install`, subject to review), update callers, and make short contracts distinguish read/check, calculation, generation/temporary staging, persistent publication, host commands, health and acknowledgement/completion. Do not invent a plan object merely to justify its old name. |
| D. Interleaved responsibilities | `registration_stage` (`deployment/registrations.py:31`) retains non-selected registrations, validates incoming role declarations, records removals, stages route/client bytes, defers API values and builds aggregate indexes/imports. `uninstall` (`deployment/deploy.py:1201`) resumes a durable record, stops/removes resources, rebuilds/restarts owners, optionally deletes data and finalizes. `uninstall_plan` already validates a first attempt and captures volumes/owners before YAML deletion. | Changing one role or failure boundary requires tracking several independent branches and the durability order. Length alone is not the problem. | First consider three cohesive staging steps: retain existing registrations, stage selected declarations/removals, build/check derived indexes/import inputs. Keep role-specific cases explicit. Separately consider owner-refresh and optional data-removal extraction in uninstall, leaving its stop/persist/delete/rebuild/acknowledge/finalize order visible at the top level. Accept an extraction only if it reduces simultaneous concepts rather than adding forwarding calls. |
| E. Diagnosis | On main `deploy.run` (`deployment/deploy.py:516`) emits command lines at DEBUG; `install_needed`, pending-owner selection and render-skip decisions have no comparable phase trace. CLI catches expected subprocess/OS/deploy/YAML errors; it does not catch all programming exceptions. The integrated 74 implementation already separates terminal diagnostics from journal action/result audit. | A failed host command is easier to identify than the preceding decision that selected it or skipped rendering. This is a diagnostic limitation, not proof of wrong decisions. | Through the existing logger, add only useful DEBUG boundaries: operation/component, render/skip reason, resumed pending operation/version, remaining owner IDs, and phase reached. Preserve useful existing causes and narrow expected-error handling; do not wrap all exceptions in "install failed". |

For A, a later slice must first list the exact changing globals and consumers
it replaces. Establish checked paths/process settings at the command boundary;
use explicit inputs for the selected core functions, and configure child
command environment explicitly where needed. A small immutable path record may
help, but must not contain logger/catalog/secrets/services or the whole app.
Do not retain two mutable sources of truth: migrate a bounded call chain and
its fixtures together, with one authoritative selection. Keep an adapter only
at an explicit boundary with no independent mutable copy. Preserve source dev,
bundle install and standalone contexts; test independent roots and repeated
operations in the same process where this dependency is changed. Global-path
work is not a prerequisite for the smaller staging/naming improvements.

For B, describe whether each field holds public metadata, effective config,
paths, documents or finished bytes, and whether it can contain sensitive data.
Use names such as installed descriptors versus effective descriptors rather
than indiscriminately renaming every local variable. Choose a plain record or
simple class only where named fields help; type hints should explain rather
than create a complex type system. Never log a record/config/document with
`repr`, formatting, `vars` or automatic object dumps; consider suppressing a
sensitive record's automatic representation. No new serialized schema, bundle
metadata, registration format or pending format follows from an internal type.

For E, use allowlisted scalar context (operation, component, owner IDs,
version, phase, finite reason), not config, paths read from arbitrary secrets,
connection strings, exception-object dumps or whole plans. Keep operator text,
DEBUG diagnostics, machine-readable output and journal action/result audit
separate. Add no log line without a concrete debugging question it answers;
logging every helper is not the task. Context added to expected failures must
identify operation/phase/component while preserving the underlying cause.
Coordinate any visible message/stream changes with 74 and its consumers.

### Extension placement analysis (F)

No new feature is requested by these examples. Record the actual affected
implementation/caller/test sites in each slice; a lower line count is not a
success measure and a numeric edit budget is not a universal requirement.

| Representative change | Current authoritative home and consumers | Proposed boundary to protect |
| --- | --- | --- |
| A new manifest declaration rule | `render.effective_documents` and its checks, through `deploy.validate_component`; called in prepare/install (followed by `database_preflight`) and by `validation.validate_catalog` and `validate_bundle`. `test_secret_keys.test_missing_key_is_found_by_every_path_before_writes` is an existing cross-path example. A bundle/installed-state rule instead belongs in `install_checks`; it need not run in a source-only context. | One rule implementation in the appropriate shared check plus focused fixtures for relevant contexts; do not copy it into each CLI mode or `validation.py`. Keep validation-only source checks and later workload-volume inspection explicitly distinct. |
| A new install decision | `install_checks` / `install_needed` decide against the descriptor, installed markers, config and pending version; `install_components` selects `checked`, then the executor consumes it. `validation.validate_bundle` also calls `install_checks` / `install_preconditions`. | A named decision result with an explicit reason and render eligibility, if justified; the executor acts on it and diagnostics describe it. Declaration-only decisions remain shared with validate; decisions requiring generated bytes or host queries stay at their necessary later boundary. No duplicate decision in CLI, validation and execution. |
| Change how a registration updates its owner | `registration_stage` / `api_updates` create inputs; `apply_registration_updates` persists owner work before mutations; `write_changed_owner_imports` and uninstall's owner loop publish imports and `replace_owner_secrets`; `restart_component_services` / uninstall restart and acknowledge. | Consider one cohesive owner-publication helper reused at those two publication sites, while each caller retains visible restart/health/acknowledgement ordering. Keep API Secret and route/client-volume differences explicit. Do not introduce a plugin/role registry or merge whole install/uninstall paths behind boolean flags. |

Concrete current fan-out: `install_checks` has two direct consumers,
`install_components` and `validation.validate_bundle`; changing its result
requires reviewing both, rather than patching only the executor. Registration
staging has six call sites across `deploy.py` and `validation.py` (dev prepare,
install, uninstall planning, uninstall owner refresh, catalog validate, bundle
validate). An owner-publication change has two orchestration sites (install's
`write_changed_owner_imports` and uninstall's owner loop), already sharing
`replace_owner_secrets`. These are review surfaces, not a demand to edit every
caller. A new shared declaration predicate normally needs one implementation
plus tests for its consumers, not six copies. Record actual changes per slice.

The first row does not claim all rules fit one universal validator. Preserve
necessary dev/source, installed-bundle and standalone differences visibly,
without forcing them through one function with accumulating mode flags.

### Staged delivery and dependencies

Follow [the current assessment](#assessment-and-changes).
The executor rename is complete. Keep diagnostics and changes to global paths
separate from staging. Pursue them only if a concrete maintenance task still
justifies the change.

Each slice must explain what dependencies/branches a maintainer no longer has
to reconstruct, what complexity deliberately remains, and why the changed
call graph is simpler. Reject extraction that only shortens a file or adds
one-line forwarding layers. Keep functional fixes in separate patches/items
where practical; record newly discovered defects separately with reproductions.
Do not quietly alter retry/validation semantics as part of this structural task.

### Preserved contracts

Follow [the complete review guide](docs/REVIEW_GUIDE.md), especially sections
1–6. Preserve Python 3.6, standard/offline dependencies, CLI forms, exit codes
and agreed message/data streams (including status JSON). Preserve declaration
checks before relevant writes and workload commands: validate reads no
credential contents, generates no secrets and runs no workload commands; its
existing temporary staging is not permission for persistent writes.

Keep private modes, credential retention, secret-safe diagnostics, installed
metadata and all registration/pending on-disk formats unchanged. Preserve the
actual install sequence: declaration checks and environment checks -> temporary
staging/checks -> materialization (which may generate retained credentials) ->
image load/verification -> pending record -> installed metadata -> changed-owner
work durably recorded -> registration publication/removal -> unit/import and
owner-YAML publication -> component/owner restart and health -> acknowledgement
-> completed marker -> clear pending. Do not move generation earlier or imply
rollback of already performed writes. The temporary stage may check API indexes
before secret bytes exist; API value validation happens after generation and
before pending/live registration publication.

Keep a fresh process able to resume every partial attempt, including after
registration deletion or loss of installed YAML. Ordinary uninstall retains
config/credentials/data; `--delete-data` removes only the selected component's
volumes, as Podman lists them by its name, and state. Preserve unaffected component data/config/services,
owner restart eligibility/order and pending conflict/version guards. Path
clarification must not weaken user-manager/XDG agreement, symlink/ownership
checks, SELinux/fapolicyd boundaries, isolated bundles or source-dev separation.

### Current success and interrupted-operation traces

For a component bundle, `cli.main` parses/configures logging and audit, then
`cli.run` dispatches `deploy.install` to
`install_components`: `service_user`/`layout.select` establish paths;
`install_checks` decides render eligibility; environment checks and temporary
`registration_stage` precede checked manifests and `apply_component_install`.
That executor materializes, verifies images, calls `begin_install`, publishes
metadata and registration work, writes units/owner imports, restarts/checks
services, writes the marker and clears pending. The API owns its source secret;
registrations own derived per-component records; the owner's installed YAML
holds the rendered Secret; the pending record owns unfinished owner work.

For failure during owner YAML replacement, `write_install_record` keeps the old
file when replacement fails; registration changes and pending owners can
already exist. A later process must reconstruct the same operation from
installed metadata and `pending-operation.json`, rebuild the owner's Secret,
restart/check it and acknowledge only after success, then mark completion.
`install_checks` also guards a non-rendering retry against a different pending
version. This is a static trace of the intended existing code and test
assertions (at `491b08e`, before the API retry below ran in a fresh process).
In uninstall, the pending record keeps the owners and the data choice after YAML removal;
it must remain their source for a retry. Volumes are not recorded: Podman lists them.

### Existing coverage, specific gaps and verification plan

This inventory is **inspection**, not a claim that tests ran for this entry.
Read test bodies and fixtures before adding cases; do not replace behavior
assertions with checks for proposed internal names or function counts.

| Boundary | Existing coverage inspected | Remaining work for an affected slice |
| --- | --- | --- |
| Validation before effects / rendered bytes | `test_validation_order.py` checks prepare/install/standalone ordering, registration refusal before workload commands, archive checks before generation, and exact bytes installed from the single materialization. `test_validate.py`, `test_secret_keys.py`, `test_manifest_structure.py` and `test_api_registrations.py` cover shared declaration/credential-read refusals. | Reuse these guards. Add only a demonstrated missing path, with a malformed synthetic input and before/after files/host-call assertions, not a second string copy of the implementation. |
| Pending, registration/import writes, restart/health and completion | `test_retry.py` uses `helpers/retry_lifecycle.py` / `retry_driver.py`: each attempt starts `sys.executable -B`, checks distinct PIDs and retains actual files/archives. It covers partial client writes, owner import failure, restart/active/health failure, metadata/marker replacement interruption, completion cleanup, pending conflicts and owner acknowledgement ordering. `test_install_failures.py` protects image-failure state and old markers after service failure; `test_health_wait.py` covers the wait itself. | Do not commission an entirely new retry framework. Inventory explicit injection at pending-record replacement/fsync and acknowledgement persistence before claiming all durability boundaries are covered; the inspected record-failure matrix targets installed metadata/markers, not every `save_pending` boundary. Add focused fresh-process cases only where absent and touched. |
| Registration removal / uninstall | `test_registration_removal.py` checks exact removals/restarts, a component omitted from source not being removed, and interruption after deletion with a fresh-process continuation. `test_retry.py` covers uninstall after YAML removal, owner/import failure, partial `--delete-data`, mounted ConfigMap deletion, removed marker/data, conflicting flags and volume-inspection errors. | Preserve separate retention/deletion cases and actual sibling snapshots; extend only for extracted behavior not already protected. |
| API owner YAML update | Observation at `491b08e`: the retry of `test_api_registrations.py::test_interrupted_owner_rewrite_keeps_the_old_yaml_and_retry_finishes` ran in the same interpreter (`self.quiet(deploy.install)`), despite its "fresh process" comment. | **Closed at `0edba06`**: the test retries in a new interpreter through `retry_driver.py`, running the unpacked bundle's own code against the same home, and checks the old YAML and its mode, pending owners, a different PID, restart order, the owner Secret and completion; its diagnostics never show the value. No product retry bug was found. |
| Paths / global initialisation | `DeployFixture` patches paths/layout/environment; retry transport patches a separate path subset. `test_layout.py` covers production selection, XDG agreement, refusing unsafe bootstrap/root state, and source-dev ignoring production layout; bootstrap interruption has fresh-process coverage. | If paths become explicit, retain those guards and add independent-root/repeated-operation isolation without recreating conflicting global and explicit states. Avoid tests tied to a particular context class name. |

For implementation, run the repository's existing product groups
(`python3 -B tests/run.py all`, plus `platform --isolate` for a generic lifecycle
slice), and applicable established static/Python 3.6 checks from the test/CI
instructions. Separately run
`python3 -B -m unittest discover -s acceptance -p 'test_*.py'` for harness wiring.
Test assertions must check observable outputs,
private-file access/modes, durable bytes and host effects, not the new helper
names. Add safe sentinel coverage for any new diagnostic's handlers/streams;
`test_cli_output.py` already covers parser forms, verbose command visibility,
terminal stream routing, secret-safe lifecycle audit and unreachable journal
sockets (including a fresh interpreter); extend it for new decision context
only where coverage is missing, rather than rebuilding 73–74 infrastructure. Test unexpected programming exceptions
remain diagnosable instead of being converted into generic success/failure text.

Select real Podman/systemd verification according to the actual slice: normal
and renamed lifecycle for changed staging/owner publication; include declaration
removal and unchanged siblings, and a minimal external-image worker fixture for
generic assumptions. For install/uninstall/paths, exercise restart, reboot,
upgrade/skip, retention and `--delete-data` on configured disposable lab VMs,
plus a controlled relevant failure and retry in a fresh process. For API-owner
or API path changes, include focused `--whoami` with registration/introspection
and rotation/removal, and the owner-publication/restart interruption missed by
ordinary happy-path smoke. If diagnostics change, check the agreed terminal
streams/status JSON and relevant journal audit on a real host without exposing
values. Never reset unrelated environments. Record exact tested revisions,
commands, results and gaps separately for product/unit, harness and real
runtime. Historical green lab runs cannot verify a future refactor.

### Understandability acceptance gate

Green tests and shorter files are insufficient. The final review of each slice
must answer the review guide's six questions and trace one success and one
interrupted operation/retry, naming state ownership and functions. Show that:

- The command entry and principal operation sequence are easy to find.
- Names and placement reveal important effects; temporary staging/generation,
  persistent publication and host commands are distinguishable from checks.
- Central inputs/results reveal shape, validation stage, origin and sensitivity
  without a long producer/consumer hunt; named results serve actual readers.
- Required paths/process settings and any remaining initialisation order are
  visible; no competing implicit/explicit source can drift.
- A new declaration rule has one identifiable authoritative home and can be
  exercised across relevant flows without copying the rule.
- Safe diagnostic context identifies the relevant component/phase/reason while
  preserving useful failure causes and existing machine-readable interfaces.
- The retry can be explained from files left by the first process, including
  owner work and completion; unrelated components remain untouched.
- The new call graph reduces hidden relationships rather than multiplying
  helpers. Document intentional complexity (three roles, source versus bundle,
  generation-dependent checks, existing durable protocol) and why it remains.

Record this as a code-review assessment, not empirical proof of human
comprehension. The larger developer guide/new-developer trial are deferred.
No operator commands/prerequisites are changed by this planning entry, so the
section 7 AI operator walkthrough and human trial are not performed here. If
implementation changes such procedures, apply section 7 then; green code tests
are not a human/operator usability result.

## 64. Support new rootless installations outside the login home

Status: implemented with local regressions on `claude/friendly-mendel-8u3bqs`
(2026-10-23), built on the unmerged item 54 branch; merged to `main`; full OL9
matrix CLEAN PASS on `5b8ab69`; manual ssh run without sudo worked 2026-10-23
with extensive help and found the missing persistent-journal prerequisite (now
in the guide). Not ready for the operator: the guide is not verified literally
and host preparation is too hard (items 65–67); small `/home` still untested. Requested 2026-10-23.

Delivered: `deployment/layout.py` (bootstrap file `~/.<product>/<product>.env`
with required `INSTALL_ROOT=/var/lib/<product>`, read as data; root/ancestor and
account-directory checks; refusal of product Quadlets in the login home);
`common.STATE` separate from the identity `common.HOME`; `prepare-host.sh --user`
for an existing account with a `user@<uid>` drop-in setting
`XDG_CONFIG_HOME=/var/lib/<product>/config` and `XDG_DATA_HOME=/var/lib/<product>/storage`;
user manager agreement check before lifecycle commands; `release.py` anchor moved
to `/var/lib/<product>`; the harness runs as `<product>-ops` with a read-only
home and checks unit sources, graphroot and home inventory after reboot; the
Norwegian [operator guide](docs/PRODUCTION-INSTALL.md) ships in every component
bundle. Open: the manual checks listed in the verification report; item 54 must be reviewed/merged first or together.
The operator needs to test an offline production installation immediately after
implementation. Scope is **new installations only**: no migration of an old
home-based installation, images, volumes or users. Ordinary upgrades, retries,
restarts and retention within the new layout remain required.

Deliver the implementation and a short, precise production installation guide.
The [operator-flow draft](docs/PRODUCTION-INSTALL.md) records the agreed target;
it is explicitly not a runnable recipe for the current bundles. Replace its
planned status with actual tested commands when implemented.

### Operator requirements and scope

- Run rootless as an existing non-root login account. Its real name, UID/GID and
  home can vary and need not match the product. `produser` and product `sms` are
  examples only. Keep the account's registered home, shell and login working;
  do not require `nologin`, rename the account, move its home or spoof `HOME`.
- The home has almost no free space. For product `sms`, the sole intended
  persistent product file there is `~/.sms/sms.env`, containing installation
  settings. All other product-persistent files belong under `/var/lib/sms`:
  releases, component config and credentials, rendered YAML, installed metadata,
  pending operations, route/client registrations, import archives, Podman
  configuration, images, volumes and product caches. Generalise from the catalog
  product name; do not hardcode `sms`, `produser` or `/home/<user>` in core code.
- System-owned `/etc` configuration, system journal and transient
  `/run/user/<uid>` are deliberate exceptions, not hidden relocations into the
  login home. Keep per-UID runtime semantics. Document archive staging and image
  import temporary-space requirements; no home-sized archive copies or caches.
- Administrator/sudo may prepare the host and protected release/trust boundary.
  Starting/stopping services, inspecting health/logs and ordinary product
  operations after publication must work as the selected account without sudo.
  Do not promise completely unprivileged publication of new executable releases:
  protected release installation and fapolicyd enrollment remain administrator
  operations unless an explicit safe delegation is implemented separately.
- Preserve dev behavior: `build/dev`, existing dev override precedence,
  `dev/dev.sh up/down`, image helpers and bundle creation must not start reading
  production `sms.env` or silently switch to production Podman storage. No need
  for application or manifest edits just to relocate host storage.

### Detailed instructions for the implementation agent

1. Read [AGENTS.md](AGENTS.md), [the review guide](docs/REVIEW_GUIDE.md),
   [architecture](ARCHITECTURE.md), [component contracts](docs/COMPONENTS.md),
   [tests](tests/README.md) and [acceptance](acceptance/README.md), plus items 46,
   54, 56, 57 and 60. Inspect current main and any ongoing item 54 work before
   selecting helpers/layout; the task text does not prove those fixes are merged.
   Trace `common.HOME`, `FILES_DIR`, `QUADLET_DIR`, `catalog.component_paths`,
   metadata, registrations and pending-state paths through init-config, validate,
   install, retry, upgrade and uninstall. Trace all shell/acceptance paths too.
2. Introduce one explicit production path model separating actual user home,
   release inputs, installation/state root, Podman storage/config and runtime.
   Keep common.HOME's identity meaning if retained; do not globally substitute
   `/var/lib/...` for the user's home. Derive consumer paths consistently instead
   of scattering new environment lookups or fallback chains. Use small functions
   and existing lifecycle boundaries, not a plugin or configuration framework.
3. Define a minimal, documented bootstrap format at
   `~/.<product>/<product>.env` (the sms example is `~/.sms/sms.env`). Find the
   actual user/home through account identity, and the product through the release
   descriptor. Specify supported fields, precedence, quoting, missing-file and
   unknown-key behavior, and how existing application settings in this file are
   treated. Read data, not shell code: no `eval`, shell `source`, substitutions
   or execution. Bootstrap fields select paths; they do not implicitly replace
   authoritative component config or forward secrets to all containers. Keep
   secret values out of diagnostics and redact invalid input. Require private
   ownership/modes and safely handle symlinks. Do not ship this file in bundles.
4. Use `/var/lib/<product>` as the target layout's root-owned anchor. A proposed
   layout is protected `releases/`, user-private `state/`, Podman `storage/` and
   `config/`; map all other durable outputs explicitly. The service user may
   manage its designated data directories but must not rename/replace the root
   anchor or protected release entries. Validate ancestors and ACL/mode exposure.
   Coordinate with item 54: reuse its verifier/publisher and update its layout
   assumptions if needed; keep final trusted release bytes and ancestors
   protected before and after verification. Never fix this with recursive chown
   of the whole installation tree or a root-owned directory inside a replaceable
   user-owned parent. Root must not source or blindly follow paths in sms.env;
   privileged destinations must come from explicit validated administrator input
   or protected configuration. Validate agreement with user bootstrap settings.
5. Adapt host preparation to an explicitly selected existing login account.
   Preserve its home, shell, contents and existing non-overlapping subordinate
   ID ranges; verify required mappings instead of overwriting them. Preserve
   item 46's non-root filesystem operations and race/symlink protections while
   preparing the new data locations. Support rootless linger, correct SELinux
   labels/equivalences and scoped fapolicyd trust. Do not disable enforcement,
   broaden executable trust to data, globally chown mapped volume contents or
   recursively relabel already populated container storage.
6. Configure Podman and the user systemd manager so CLI deployment, image load,
   kube/Quadlet services, interactive diagnostics and unattended reboot use the
   same storage and config. Work out Quadlet discovery before generation: merely
   adding `EnvironmentFile=` to a generated service or exporting variables in an
   interactive shell cannot establish the generator's environment. Verify the
   supported Podman/systemd versions and choose a small persistent integration.
   Preserve `/run/user/<uid>`; no fake HOME or persistent runtime directory.
   Avoid global shell exports that redirect dev or unrelated user workloads.
   Provide an explicit supported way to run production `podman` diagnostics if
   they require scoped configuration. Retain the one-product-per-account
   contract; general multi-product account support is not part of this item.
7. New-layout creation must refuse conflicting existing state or a changed root
   instead of silently creating a second installation, switching storage or
   migrating data. Cover restart and fresh-process retry on the same new layout.
   Keep credentials and DB volumes on ordinary uninstall; scoped delete-data
   must never remove the user home, shared anchor, protected releases, another
   product or unrelated containers. Preserve side-effect-free validate: no
   Podman/systemd commands, writes or reads of credential contents. Loading
   public bootstrap path settings is distinct from reading Secret source bytes.
8. Update bundles and host/deploy helpers as needed so a release operates offline
   without source checkout, sibling source directories or apps. Source dev and
   bundle building ignore installed production bootstrap settings. Preserve
   component_file resolution against the selected read-only release; ordinary
   path sources resolve against the new persistent component-config directory.
   Never copy local sms.env, credentials or production state into a bundle.
   Coordinate CLI spelling with item 60 instead of introducing another alias.

### Tests and real acceptance requirements

- Use synthetic products and a runtime user whose name differs from the product,
  with an actual home outside the install root and ordinary login shell. Include
  a renamed-product case. Test root derivation, malformed/missing bootstrap,
  permission/symlink failures, retained config, Secret templates, component files,
  installed metadata, registration updates, retry and scoped uninstall. Do not
  write tests that merely repeat the implementation's derived path strings.
- Test that command-like env values cannot execute, invalid inputs fail before
  side effects, root helpers cannot be redirected through user-controlled
  bootstrap/ancestors, and private content is absent from logs and artifacts.
- Add a real OL9 scenario with Enforcing SELinux and active fapolicyd, separate
  administrator and runtime identities, an effectively unwritable or tightly
  constrained login home after bootstrap, and sufficient space under /var/lib.
  Check actual Podman graphroot/volume paths and home file inventory. Distinguish
  unrelated OS/login files from product writes; no large files or product
  config/Quadlets may silently appear in the old home layout.
- Exercise protected bundle publication, first install in dependency order,
  actual init-container Secret/migration-probe delivery, HTTPS health, component
  upgrade retaining data, failed operation/retry, stop/start, logout and reboot
  without interactive login. Confirm that generated Quadlets are discovered and
  services use the intended storage after reboot, not only during install.
  Runtime operations must not rely on cached sudo credentials.
- Use real separate-UID checks for release write/replace denial, and verify that
  no unexpected SELinux AVC/fapolicyd denial is needed to make the normal flow
  work. Keep bounded waits and cleanup confined to disposable test resources.
- Run the appropriate platform/demo suites, platform --isolate, acceptance-harness
  tests and required static checks. Include a dev regression with a production
  env file present and an isolated bundle export; neither may inherit production
  paths/settings. Record commit and exact commands, separating unit, harness and
  real runtime evidence. If OL9 execution is unavailable, mark it pending and do
  not label the new deployment model ready for the operator.

### Required short production installation guide

Finish [docs/PRODUCTION-INSTALL.md](docs/PRODUCTION-INSTALL.md) as a short
Norwegian operator guide with concrete copy/paste commands, linked prominently
from README and included or explicitly delivered with the offline release.
Keep deep design/verification details in linked documents, not in the operator
flow. Use one coherent example with product sms and a different, replaceable
runtime username; never assume all component versions are equal. It must show:

1. Prerequisites, actual-user/root paths, required disk space and transfer of the
   right archives/checksums/signatures. Explicit signed-policy versus approved
   unsigned test flow; never run privileged code from an unverified archive.
2. Administrator host preparation for the existing account, bounded ownership
   and labels, port 8443, UID mapping/linger and protected release publication
   plus exact fapolicyd trust verification. State which steps repeat per release.
3. The exact minimal sms.env content and its permissions; no manual HOME change
   or terminal-only environment required. Show actual config/credential paths.
4. Rootless platform init-config, config edits, TLS provisioning, validate and
   install; then STS and dependencies with signing-PFX, DB credentials and the
   production migration/seed selection. Do not copy the entire dev credentials
   directory or ship dev overrides. Respect component-specific secret names.
5. Rootless status/log/Podman commands, local and external HTTPS checks, restart,
   logout/reboot verification and a few safe diagnostics for wrong paths/storage,
   permissions, missing credentials or fapolicyd trust. Show the execution user
   and success condition for each step; fail clearly instead of continuing.

Run the guide's commands as an acceptance scenario on a fresh host. Keep
README, architecture, review contracts, current helper usage and this backlog
status consistent with the final implementation. Complete the understandability
review by tracing one successful install and one failure/retry, explaining path
ownership, bootstrap loading and systemd startup. No automatic legacy migration,
application refactoring or unrelated backlog cleanup belongs in this task.

## 65. One-command host preparation and a short operator guide

**Superseded by item 69 (2026-11-07):** WP6 removed the `release.py` setup
flow, its manual and its tests (last in `fd3a311`); `scripts/prepare-host.sh`,
the host part, is kept and run by `<product>-admin`. The text below is the
history of this item.

Status: implemented on `feature/65-host-setup` with local regression coverage
(2026-10-24). The first real OL9 run at `8559a2a` stopped in preflight: sudo
reported explicit denial with exit 0, which setup incorrectly rejected. The
follow-up fix has regression coverage. All nine scenarios in lab series
`host65-20261024-144821-*` passed at `2d36d71`; unassisted human
verification remains outstanding under item 68. Review follow-up fixes literal manual
fail-stop behavior, interruption-safe bootstrap publication and bounded host
phase/error diagnostics, with regression coverage and a revised AI operator
assessment.
Implementation, evidence and lab commands: `acceptance/HOST-SETUP.md` (removed in item 69 WP6; in git history at `fd3a311`). Read the
[implementation plan](docs/HOST-SETUP-PLAN.md) before starting: it fixes the CLI,
bootstrap trust, journal policy, scope against 66/67, failure/retry behavior and
test gates. The focused `--host-setup` scenario uses the manual blocks and real
runtime SSH without sudo. `deploy.sh init-layout` replaces manual bootstrap-file
creation. The complete reboot/upgrade SSH path remains item 67. Found in the manual backlog 64 run
([report](acceptance/RESULTS.md)).
The operator's verdict: "Host preparation must be simpler. I did not
understand what was happening." (translated from Norwegian) Installation worked only with step-by-step help.

Today the administrator reconstructs the order from the guide, README and the
PFX guide: fapolicyd cache, persistent journal, transfer area, checksums,
independent key/tool hashes, protected copy of the release tool,
`provision-key`, `prepare` per release, `prepare-host.sh`, later `retire`.

Deliver one administrator entry point (`setup` in the existing independently
authenticated `scripts/release.py`, calling the protected `prepare-host.sh`;
no second release helper) that takes product, existing
runtime account, HTTPS port, the trusted public key with its independent SHA256,
the transfer directory, explicit release selections and a selected host-script
release, and then:

- checks every prerequisite first and names the exact fix (OL9, SELinux
  Enforcing, fapolicyd and `subj_cache_size`, firewalld, packages, account
  exists and has no sudo, space under `/var/lib` and `/var/tmp`);
- establishes the persistent journal for supported `auto`/`persistent` plus
  `SplitMode=uid` policy, without extra groups; refuses explicit incompatible
  policy rather than overwriting it. Document the host-wide change;
- uses the separately installed/authenticated release tool and pins the key
  once; consolidate and test the initial tool bootstrap procedure;
- runs the existing `prepare` for the selected bundles and the existing host
  preparation once. Publication follows explicit selection order; dependency
  ordering for runtime installation belongs to item 66;
- is safe to rerun after interruption and says which step completed;
- ends with a short report and the exact next command for the runtime account.

Keep the trust boundaries: authenticate before any privileged execution of
archive code, keep the runtime account without sudo, no wildcard or shell
expansion inside root-only directories, no hidden network access.

Rewrite `docs/PRODUCTION-INSTALL.md` around it: each step names machine,
account, one command and the expected output; one example product that matches
the demo (or a clear substitution table); PEM and PFX credential paths shown
separately; HTTPS checks against endpoints the component answers. Move design
detail to linked documents; keep every required action, including tool bootstrap
and the selected credential path, in the one manual.

Apply the [mandatory operator review](docs/REVIEW_GUIDE.md#7-mandatory-operator-and-procedure-understanding-review).
For 65, the AI walkthrough must cover transfer/tool authentication, prerequisite
failure and remedy, initial setup, identical rerun and interrupted setup retry,
then handoff to real SSH login as the non-sudo runtime account. Each step states
machine, user, access, copyable command and expected result. Count commands,
manual edits and account switches; simplify the tool if these make setup hard.
Errors must give a safe diagnosis, corrective action and exact continuation.

The acceptance path must execute the manual's bootstrap and `setup` command,
including first run, repeat and interruption/retry, with a checked mapping to
manual steps. No controller-provided helper execution, direct `prepare-host.sh`
call, journal setup or product/bootstrap-file creation may substitute for those
operator steps. Runtime steps use real SSH without sudo; coordinate this shared
path with 67, and mark its absence as a verification gap until implemented.
Preserve the existing hostile-input/security probes as additional tests.

Record a separate fresh-host trial by a person with limited Linux experience,
without oral help: time, errors, stops and explanations needed. Human verification
is outstanding; the assisted 2026-10-23 run does not qualify. The current
[AI assessment](acceptance/OPERATOR-REVIEW.md) has findings; repeat it on the final
manual. Automated success alone does not make 65 customer-ready.

## 68. Human operator trial on a fresh VM

Status: outstanding verification (2026-10-24). Required before declaring the
operator flow customer-ready; does not block merging the implementation of 65.
Coordinate with items 65–67 and repeat affected tasks when their manual changes.

A person with limited Linux experience must follow the English
[production manual](docs/PRODUCTION-INSTALL.md) on a fresh disposable VM
with Oracle Linux 9 and networking already set up as in
[116](#116-prepare-a-physical-server-for-offline-installation). Start with
the site's package availability recorded. Include preparation for the
product. Supply the delivery, worksheet and manual. The observer records
events without coaching or silently repairing state. The participant works without AI assistance, oral help or knowledge of the
internal architecture.

Use a printed manual without copy/paste (backlog 69), with a console-only variant and one person holding both accounts. In item 69's phase 1 (unsigned RPMs) the trial has no key or fingerprint steps; repeat the affected tasks when phase 2 adds signing. Cover transfer and trusted tool bootstrap, prerequisite diagnosis/remedy, first
setup, repeated setup and continuation after an interruption, then real SSH login
as the runtime user without sudo, configuration/credential delivery, installation,
status and safe journal access. Include install sets and reboot/upgrade/retire
when items 66–67 provide those procedures. Record unsupported tasks as pending.

Record code/manual revision, VM starting state, relevant participant experience,
elapsed and active time, machine waits, commands, edits, account switches, errors,
stopping points and every requested explanation. Do not record sensitive values.
If assistance is needed, mark the task assisted, fix the manual or workflow and
repeat the affected task without help. Assess whether the tool needs simplifying
rather than merely adding more instructions.

Store the result in [the operator assessment](acceptance/OPERATOR-REVIEW.md),
following the [mandatory review criteria](docs/REVIEW_GUIDE.md#7-mandatory-operator-and-procedure-understanding-review).
Keep AI walkthrough, automated acceptance and human outcomes separate. The
assisted 2026-10-23 trial and green automated lab runs do not satisfy this item.
Completion requires an unassisted pass for each claimed task, with remaining
scope and usability findings explicitly recorded.

### Trial procedure on the lab VMs (item 69 phase 1)

Verified by an AI agent on `c5bab2f` (2026-11-08,
[result](acceptance/OPERATOR-REVIEW.md)); placeholders come from
`~/.config/podman-offline-acceptance/lab.env`. Build the delivery and print the
manual from one commit.

Steps 1 to 3 follow today's build. The delivery can also be copied to the server
instead of an ISO, as in the [AI trial of 2026-12-28](acceptance/OPERATOR-REVIEW.md);
the ISO files and the CD swap then fall away.

1. **Delivery on DEV.** Roll DEV back to `clean-dev`. On the laptop:
   `git bundle create /tmp/trial.bundle HEAD` and copy it to DEV. On DEV:
   `git clone trial.bundle trial && cd trial && ./dev/build-images.sh &&
   ./dev/pull-images.sh`, then
   `sudo dnf -y install rpm-build xorriso &&
   ./build-bundle.sh platform help --build 1`, which writes the RPMs to deliver to
   `dist/delivery/`.
2. **First medium.** The demo CA stays outside the medium; only the
   component folder goes in:
   `bash dev/generate-certificates.sh --root ~/pki platform <PROD_HOST> &&
   mkdir -m 700 ~/medium1 && cp -r ~/pki/platform ~/medium1/ &&
   cp dist/delivery/*.rpm ~/medium1/ &&
   xorriso -as mkisofs -R -J -o ~/delivery1.iso ~/medium1`.
   Check that `find ~/medium1 -type f` lists only the RPMs and
   `platform/credentials/...`. Keep `~/pki/PKI/private/ca.crt` (public) for
   the browser or `curl --cacert` check.
3. **Upgrade medium** (help one patch version newer, no credentials), after step 2:
   `podman tag localhost/demo-help:<version> localhost/demo-help:<newer> &&
   ./build-bundle.sh help --build 1 --version help=<newer>`; the RPMs in
   `dist/delivery/` go into `~/medium2` and `~/delivery2.iso` the same way.
4. **Proxmox.** Upload both ISOs to the `local` storage in the web UI; the
   observer attaches and swaps the CD (*Hardware → CD/DVD Drive*): the lab
   token cannot.
5. **PROD baseline.** Roll PROD back to `clean-agent`. As the administrator:
   `sudo useradd -m -s /bin/bash produser && sudo passwd produser` (the
   declared prerequisite). Leave `subj_cache_size` as found
   (`sudo grep subj_cache_size /etc/fapolicyd/fapolicyd.conf`), so the
   preflight stop and its fix are part of the trial. Snapshot `trial-start`
   to repeat a task after a manual fix.
6. **Worksheet** for the participant: `produser` and its password,
   `server1.example.org` → `<PROD_HOST>`, `192.0.2.10` → `<PROD_IP>`, port
   `8443`, `/dev/sdb1` → `/dev/sr0`, `/mnt`; the administrator account; the
   Proxmox console only.
7. **Tasks**, with `delivery1.iso` attached: mount (step 1); tools (2);
   first `myproduct-admin` with the cache stop and its fix (3); an unchanged
   repeat (3); credentials and `umount` (4); log in as `produser` (5);
   `myproduct`, interrupted with Ctrl+C during installation and continued
   (6); status. Then the observer swaps to `delivery2.iso`: the upgrade
   (steps 1, 3, `umount`, 5, 6), retirement (3 again), "Asking for help",
   and optionally a reboot and `myproduct` (item 67). Record a setting
   change, the tools repair and credentials with `scp` as pending.

## 69. Paper-first installation for closed networks

Status: requirement and investigation (2026-10-25), lab questions answered and
an RPM prototype run the same day (see below); **direction chosen by the
product owner on 2026-10-25: signed RPM delivery with one command per role**
(see "Chosen direction"); **phased on 2026-10-26: unsigned RPMs first, signing
deferred, not dropped** (see "Phasing decision"); high priority. It
applies to items 65 (implemented for pasted commands), 66 (planned) and 68
(human trial), and must be settled before 66's operator-facing commands are
fixed.

Status 2026-10-27: the WP0 investigation matrix passed (all 24 case/profile
runs at `3222efb`, 2026-10-25,
[report](acceptance/RESULTS.md)). Nothing is implemented.
Status 2026-11-01: **go for WP1**, and the open phase 1 decisions are taken;
see "Decisions (product owner, 2026-11-01)" below. WP1 (release RPM build,
`./build-rpms.sh`) is implemented with local tests using real `rpmbuild`.
WP2 (the tools RPM with `sudo <product>-admin <directory>` and
`--credentials`, `tools/admin.py`; `incoming/` in `prepare-host.sh`) is
implemented with local tests on real RPM files and a fake host. WP1 and WP2
passed on OL9 in `c69c-admin-rpm-14491ae` (2026-11-02, CLEAN PASS, with the
full matrix on the same commit; [results](acceptance/RESULTS.md)).
WP3 (the runtime command `<product>`, `tools/runtime.py`, and `deploy.sh
init-config <component> --set KEY=VALUE` for the answers) is implemented and
passed on OL9 in `n69-admin-rpm-f5b217b` (2026-11-03, CLEAN PASS, with the full matrix).
Status 2026-11-07: WP4 (retirement, decision 3) is implemented with local
tests (`AdminRetirementTests`, the real erase guard from the built package)
and added to `--admin-rpm` (`08-help-*`, `09-admin-upgrade`,
`09-runtime-upgrade`, `09-admin-retire`, checked by `RetirementCheckTests`);
passed on OL9 in `m69-admin-rpm-30704b3` (2026-11-07, CLEAN PASS, with the
normal scenario on the same commit; [results](acceptance/RESULTS.md)). Each `sudo <product>-admin <directory>` ends by removing
the releases older than the component's completed version without a pending
record for it, read from the newest release's `deploy.sh status --json` as
the runtime account; the newest release of a component is never removed. One
`dnf remove` per package, allowed by the single-use authorization; a repeat
completes an interrupted removal. No `retire-check` command, operation lock or
separate retirement command (decision 3).
Status 2026-11-07: WP5 done. [docs/PRODUCTION-INSTALL.md](docs/PRODUCTION-INSTALL.md)
is the RPM manual for paper (one example, short typed commands, expected
output, a stops table and the tools repair); `test_manual` keeps its commands,
prompts and cited sections in step with `tools/`. The AI walkthrough
([OPERATOR-REVIEW.md](acceptance/OPERATOR-REVIEW.md)) counts 10 commands and
282 typed characters for a first installation with both roles; it fixed seven
findings and lists five open ones. The `release.py` procedure moved
unchanged to `docs/RELEASE-PY-INSTALL.md` as input for `--host-setup` only
(both removed in WP6 part 2).
`--admin-rpm` passed on OL9 on the WP5 commit (`m69-admin-rpm-b5b86d9`).
Human trial: outstanding (item 68). Next: WP6.
**Decision (product owner, 2026-11-07):** changing a setting after
installation stays the documented `config.yaml` edit followed by
`<product> <component>`; no setting command is built now. It is a known gap
(walkthrough open finding 3), to be revisited when the item 68 trial or a
customer shows the need. WP6 starts now, before the item 68 trial.
Status 2026-11-07, WP6 part 1: the lab scenario `--rpm-manual` (and
`--strict-fapolicyd` for P2) runs the manual's command blocks literally
(`acceptance/manual_run.py`: step IDs mapped in `STEPS`, example values
replaced, prompts typed in a pseudo-terminal, the runtime user through a real
SSH login), with the stops of the manual (missing account, missing
credentials, a different credential), an interruption continued in a fresh
login, upgrade, retirement and the tools repair; local checks in
`acceptance/test_manual_run.py`. It replaces `--admin-rpm`; CLEAN PASS on OL9
on P1 and P2 (`rpm-manual-3bff57b`, `rpm-manual-p2-3bff57b`, 2026-11-07;
[results](acceptance/RESULTS.md)), after two runs that found a harness
defect and a silent case in `<product>` (fixed).
Scope finding: every fixed-matrix scenario still publishes its PROD releases
with `release.py` (`prepare_release`, `wait_trust`, `retire` in
`acceptance/remote.sh`), so removing the `release.py` flow means moving the
matrix's root publication to the RPMs first.
**Decision (product owner, 2026-11-07): option A**, the matrix installs its
releases as RPMs through `<product>-admin`.
Status 2026-11-07, WP6 part 2: every matrix scenario now has DEV build the
release RPM of each transferred bundle (`release-rpm`) and installs it on PROD
with `sudo <product>-admin <directory> --user <account> --port <port>`, which
also prepares the host and retires older releases; the sibling checks accept
RPM trust (since af22327: every `deployment/` file of each sibling's installed
version, with the delivered RPM's size and digest). Removed, all last in
`fd3a311`: `scripts/release.py`, its tests and lab probes
(`release_safety_test.py`), `--host-setup` with `acceptance/host_setup.py`,
`acceptance/HOST-SETUP.md` and `docs/RELEASE-PY-INSTALL.md`, the lab bundle
signing key, the WP0 runner (`acceptance/rpm_wp0/`, its tests and results) and
`rpm-prototype/`; phase 2 builds its signature probes on the RPM flow, and the
WP0 results stay in the git history. The P2 policy script is
`acceptance/fapolicyd-strict.sh`. The review-guide contracts (release
authentication, host preparation, layout, messages) and items 65-67 are
rewritten. Local tests pass; the matrix has no lab run on this change yet.
Status 2026-11-08, review follow-up (code review of `b435bec`): the erase
authorization names the live administrator process and is consumed by the
guard; a release tree without its package stops every later run; the status
JSON is checked for product, duplicates, the pending record and exit status;
the account's commands run with a time limit and an output cap; the manual
scenario's driver answers only the current prompt; the status, tools-version,
journal, reinstall and sibling-trust checks require the scenario's exact
expectations; `rpm-release-protection` (the runtime account cannot change a
release tree) replaces the removed release-safety probe in every scenario;
the manual names the scp folder and the unmount on an upgrade. Local tests
only; tools/VERSION 0.3.3.
Status 2026-11-08, second review follow-up (of `6f09dd1`): `run_bounded`
kills and reaps the account's command also when its group is already gone
or the read is interrupted; the driver kills what is left of the command's
process group after its shell exits; the journal check accepts the tools'
bare "failed"; the pending record needs unique owners other than its
component, and deeply nested JSON is an unreadable state;
`rpm-release-protection` runs its attempts in Python as the account after
checking the UID and the target, counts only a refusal, also tries to rename
`releases/` and the product root, and runs in whoami too; `rpm --dump` is
read with paths that may contain spaces. Local tests only; tools/VERSION
0.3.4.
**Decision (product owner, 2026-11-08):** release and tools RPMs use zstd
level 3 for their payload (`rpms.py`). The af22327 lab runs spent most of
their time in `release-rpm` on OL9's default level 19 (about 220-330 s per
release with images, RPMs of 18-171 MB); level 3 builds many times faster
for somewhat larger files.
**Decision (product owner, 2026-11-08):** the scenario-independent DEV source
checks (`03-host-path-safety`, `03-unit`, `03-database-runtime`, `03-dev-up`,
`03-dev-e2e`, `03-dev-down`) run only in the normal scenario; app2, identity,
help, platform-help and status-retry build only the images, the smoke-test
venv and the registry fixture (`Run.dev_actions`). On `f1576a9` these checks
took about 300-400 s in each of six runs. Renamed, whoami and the RPM manual
keep their own DEV flows; DEV is still reset and the bundle built in every run.
Lab 2026-11-08 on `af22327` (the first review follow-up): the whole fixed
matrix and `--status-retry` CLEAN PASS with every release installed as an RPM
by `<product>-admin`; both `--rpm-manual` runs stopped only at the last step,
the journal check (terminal bold codes from `journalctl`, a harness defect,
fixed). Lab 2026-11-08 on `f1576a9` (second review follow-up, zstd level 3,
the journal fix): all ten runs CLEAN PASS, the fixed matrix, `--status-retry`
and both `--rpm-manual` runs (P1 and P2) included. Lab 2026-11-08 on
`c168dac` (DEV source checks only in normal, `2384eee`): all ten CLEAN PASS
again; step 03 of the ten runs fell from at least 2985 s to 1383 s. Lab
2026-11-09 on `ee5e270` (the operator-message fixes of `40b37c4`): all ten
CLEAN PASS, no firewalld `ALREADY_ENABLED` warning. Review finding F7 (the image check compares the
installed YAML with the running container, both product output): kept as a
documented limit by the product owner on 2026-11-08; help and identity keep
their independent version checks and the resolver its unit tests.

Many customers install in a closed server lab, often from a **printed manual**,
sometimes with **only a console** (bundles on DVD or USB, no SSH), and the
administrator and the runtime user are often **the same person** using two
accounts. Whatever the scenario, installation must be easy. The current manual
assumes copy and paste: a ~60-line Python block for the tool bootstrap, a long
multi-line `setup` command, a variable "values block" and 64-character digests.
None of this can be typed reliably from paper.

### Scenarios to support

| Dimension | Variants |
| --- | --- |
| Bundle delivery | one DVD per bundle, possibly at different times; many bundles on a USB stick; a lab network share; `scp` from a laptop |
| Server access | console only; SSH from a laptop in the closed network |
| Manual | printed; PDF on another machine without copy/paste; copy/paste (not the default assumption) |
| Tool provisioning | organisation has an internal package repository; it does not; only supplier media |
| Security baseline | SELinux Enforcing and fapolicyd as today; possibly stricter local rules |
| Task | first installation; adding a component later; updating one app; a new server |
| People | separate administrator and runtime user; one person with both accounts |
| Credentials | files from the supplier; the organisation's PKI; PEM or PFX |

### Requirements for the manual and the tools

1. Every command can be typed from paper without error: short, few options, no
   pipes, line continuations, quoting or long paths in the ordinary flow.
2. Tools ask for missing values with a suggested default (runtime account, port,
   public address, which found bundles to publish) and accept the same values
   as options for automation and tests.
3. Sensible defaults: product from the bundles, bundles from the current or
   mounted directory, port 8443.
4. The operator compares, never types, digests and key fingerprints: tools print
   them in groups of four characters and ask for confirmation.
5. The same flow for every delivery medium: mount or copy, then one command.
6. One command per role, repeated after a stop or interruption until it reports
   success.
7. Errors in one or two lines: what is wrong and what to do now; no tracebacks,
   no reference to another document for ordinary remedies.
8. Account switches that work at a console: log out and log in as the runtime
   user (a real login session). `su -` and `sudo -iu` do not start the user's
   systemd session and must not appear in the manual.
9. A measurable limit on commands and typed characters per task, checked in the
   AI walkthrough and the human trial (item 68).

### Questions to answer in the lab before choosing a design

Recipe and results: [latest results](acceptance/RESULTS.md), run on
2026-10-25 on OL9.8 with the default fapolicyd policy. Findings:

- Untrusted shell scripts run for everyone (rule `allow perm=any all :
  ftype=text/x-shellscript`), and root may run untrusted Python. Only non-root
  opening of untrusted Python is denied. fapolicyd does not protect a delivered
  `setup.sh`; authenticity must come from a signature check.
- RPM-installed files are trusted through `trust = rpmdb` without extra rules.
- `dnf install ./file.rpm` does not check signatures by default
  (`localpkg_gpgcheck = 0`); `rpm -K` prints `digests OK` for an unsigned file,
  so the manual must require the words `signatures OK` or the host must enable
  `localpkg_gpgcheck`.
- `sudo -iu` gives no user session; `machinectl` needs `systemd-container`
  (not installed); `ssh <runtime>@localhost` and a console login both give a
  real session with working `systemctl --user` and user journal.

The questions below are answered there; they are kept for reference.

**Policy variation (product owner, 2026-10-25).** The lab host has the default,
permissive OL9 policy. Customers may have stricter fapolicyd settings, and the
design must not depend on rules that a site can remove, nor ask a site to relax
its policy. Variants to support or refuse clearly:

| Setting | Lab default | Stricter variant | Affects |
| --- | --- | --- | --- |
| Rule 12 (shell scripts allowed for all) | present | removed | any delivered script run from media |
| Rules 1/2 (root may open/run anything) | present | removed | root running untrusted Python/scripts |
| `trust` | `rpmdb,file` | `rpmdb` only | today's release publication, which enrolls releases in the `file` trust database for the runtime user's Python |
| `integrity` | `none` | `sha256` or `ima` | today's release helper accepts `none`, `size` and `sha256` (`scripts/release.py`); runtime verification of the others is outstanding |
| Mount options | default | `noexec` on `/var/tmp` or media | executing from upload/media |

Design principles: build only on `trust = rpmdb` and on no other permissive
rule; detect the actual policy in preflight and name what is missing and who
must act, never change it; document one explicit supported policy range and
refuse anything outside it before changes. Add a lab profile with
`trust = rpmdb`, `integrity = sha256` and rules 1, 2 and 12 removed, and repeat
the recipe there before choosing a design; RPM delivery is the only option
expected to work under every variant.

**RPM prototype (2026-10-25).** At the product owner's request a lab prototype
wraps built bundles as signed, side-by-side-versioned RPMs plus a
`<product>-host-setup` command: [latest results](acceptance/RESULTS.md)
(`rpm-prototype/`). Run once on the lab on 2026-10-25 (network on, default
policy): install, upgrade and `dnf remove` worked with trust from rpmdb only
and no FANOTIFY/AVC denials; the administrator's part was typeable from
paper, the runtime user's part was not (see the results). Strict profile not
tested. No product code changes; no automated regression coverage.

- Does the default OL9 fapolicyd policy deny `bash setup.sh` for an untrusted
  shell script on DVD/USB or in the upload directory? (For Python this was
  observed in the item 54 lab runs; for shell it is not verified.)
- Is a tool installed from an RPM trusted and runnable under the default policy
  and the `integrity = none` baseline, without extra rules?
- How does OL9 verify the signature of a local RPM file (`rpm -K`, `dnf install
  ./file.rpm` with `localpkg_gpgcheck`), and what does the operator see?
- Does `sudo machinectl shell <runtime>@` give the runtime user a real session
  (user manager, `XDG_RUNTIME_DIR`, `journalctl --user`) so one person can
  switch roles without logging out at the console?

### Chosen direction (product owner, 2026-10-25)

Decided after the [RPM prototype run](acceptance/RESULTS.md),
which showed that RPM delivery works with the default fapolicyd policy (trust
from rpmdb only, no denials) and makes the administrator's part typeable from
paper, but leaves the runtime user's part (about 3 700 characters of pasted
shell) unchanged. The product owner also stated that long guided sessions on
the closed lab are not feasible.

- **Delivery:** every release and the administrator tool are signed RPMs.
  The main scenario is a **standalone server on a very restricted network**
  without a package repository. A delivery is a directory of files (RPMs,
  public key) that may arrive on USB, DVD, a network
  share or by `scp`; nothing is executed from it, so `noexec` mounts do not
  matter, and an incomplete copy fails the signature/checksum checks before
  changes. An organisation's internal package repository must keep working
  with the same RPMs but is not a separate feature.
- **Administrator:** on a new server, once, with OS tools only (supplier code
  must not run before the key is checked): compare `gpg --show-keys` with the
  fingerprint on paper, verify the tools package against that key alone, and
  install it.
  Trust stays bound to the product's own key (product owner, 2026-10-25): a
  signature from another imported RPM key never authorizes this product. After that, every installation, upgrade and
  retirement is **one command**, `sudo <product>-admin [delivery directory]`:
  it verifies and installs what is new, prepares the host (asking for the
  account and port the first time), retires old releases only when they are
  not needed (plain `dnf remove` of product packages is refused), and says
  what the runtime user does next.
- **Runtime user:** logs in directly (console or SSH), then **one command**,
  `<product>`: it detects the state, asks only for missing values with
  defaults (public address; the port comes from the administrator), takes
  credentials from a private incoming directory, installs the delivered
  releases in dependency order, runs the health checks and prints status. A
  repeat continues after interruption; an upgrade asks nothing unless a new
  release needs a new setting or credential. No values
  block and no shell blocks in the manual.
- **Preflight stops** before changes for anything the host must already have
  (required OS packages by name, `subj_cache_size`, journald), and
  says who acts.
- **`release.py` flow:** phased out before the first customer installation;
  one supported flow, one manual.
- **Verification:** the acceptance harness runs exactly the paper commands
  (review guide section 7), including the strict fapolicyd profile above,
  first installation, upgrade, retirement and interruption/retry. Manual lab
  sessions are limited to one short paper/human trial (item 68).

### Phasing decision (product owner, 2026-10-26)

For now the bundles are delivered as RPMs **without signatures**: the RPMs are
placed in a fixed location on the server and installed with `dnf`. Signing must
be supported later, possibly in about two years. **Signing and every challenge
that comes with it are deferred, not removed.** Nothing in "Chosen direction",
the plan or the WP0 evidence about signatures is deleted or weakened in text; it
becomes phase 2.

- **Phase 1 (now):** unsigned release and tools RPMs, installed with `dnf` from
  the fixed location; trust in fapolicyd from the RPM database (WP0 probes A,
  B, E: unaffected by signing); host preparation, runtime command, retirement,
  lock and repair as planned where they do not depend on signatures.
- **Phase 2 (deferred, unchanged scope):** product-key-bound signature
  verification, the paper fingerprint and key bootstrap, isolated keyring
  checks, signature predicates in the manual, and the WP0 signature evidence
  (probes C1, C2 and the signature part of D). Rerun those probes when phase 2
  starts; the 2026-10-25 evidence is historical by then.
- **Phase 1 must not make phase 2 harder:** keep package names, file layout and
  versions as planned; keep the build able to sign (`rpm --addsign` stays in the
  pipeline, just not required); keep a clear place in the administrator flow
  where the signature check will go; do not bake "no signature" assumptions into
  code or file formats; anything that turns signature checking off (for example
  `gpgcheck=0` in a repository file) is one explicit, documented setting.
- **Temporary security exception, documented in the review guide:** without
  signatures, whoever can place an RPM in the fixed location and get the
  administrator to install it gets code run as root and trusted by fapolicyd.
  Interim protection: a root-owned location, delivery on trusted media, release
  RPMs with no scriptlets that change the host. The exception ends with phase 2.
- **`release.py`:** stays until phase 1 replaces it; its signed flow is not
  carried into phase 1 and returns as phase 2 design, not as code to keep.
- **Installing RPMs requires root (2026-10-26).** `dnf install`, `dnf upgrade`,
  `dnf remove` and `rpm -i/-e` write the RPM database and system directories and
  refuse to run without superuser privileges; an ordinary account can only
  query (`rpm -q`, `rpm -qi`, `rpm -ql`, `dnf list installed`, `dnf info`).
  Installing, upgrading and removing product RPMs is therefore always an
  **administrator** task with sudo; the runtime user never installs packages and
  keeps no sudo. Workarounds that would let the runtime user install (a sudoers
  rule for `dnf`, polkit/PackageKit `pkcon install-local`) conflict with the
  no-sudo requirement and are not used. The manual's prerequisites must say
  that someone with root access is needed for every delivery; if the person on
  site has no sudo, nothing can be installed. To confirm on a lab host as an
  ordinary user: `dnf install -y /tmp/missing.rpm` must report the superuser
  error, and `sudo -l` must show `not allowed` for the runtime account.
- **Open decisions for phase 1:** (1) the fixed location: a local repository
  (`repodata/` plus a `.repo` file, `dnf install <name>`) or a plain directory
  (`dnf install /path/*.rpm`); (2) whether the administrator installs with
  plain `sudo dnf` or through the administrator command (either way it is the
  administrator, see above). (2) decides whether WP0 probes F (removal guard)
  and H (stop on a release installed outside the administrator command) remain
  phase 1 requirements. Consequences, to inform the decisions (not decided):
  - (1) Local repository: shorter commands from paper (`dnf install <name>`)
    and one explicit, documented signature-check setting in the `.repo` file,
    as the phase rules ask; but the build must produce `repodata/` and the
    administrator must place a `.repo` file once. Plain directory: no
    repository metadata and nothing to place, but longer commands with a path
    and glob, and the signature-check setting goes on each command line
    (`--setopt`) or into `dnf.conf`.
  - (2) Administrator command: one command per role (requirement 6), and the
    retirement guard, selection checks and trust poll stay in one place, so F
    and H remain phase 1 requirements. Plain `sudo dnf`: fewer tools to build
    in phase 1, but the administrator types dnf options and file names, and
    the 2026-10-25 decision "a conservative guard also for plain `dnf remove`"
    must then hold through package scriptlets alone (F); H would not apply.
  - Both choices keep phase 2 possible; neither changes package names, file
    layout or versions.

### Simplification review (2026-11-01, proposals, not decisions)

A review of this item and the plan against `main` (`a1f2256`) and the
simplicity rules in [AGENTS.md](AGENTS.md) found the direction sound but the
plan more complex than the decided needs; it predates backlog 77 and the
phase 1 decision. Nothing below is decided; the plan stays revision 3.3 until
the product owner decides.

Proposals for the first delivery:

1. **Retirement without a cross-account lock.** Remove a release only when it
   is older than the component's completed version and no pending record names
   the component. Downgrades are refused and the completed release is the one
   the Quadlet unit references, so the operation lock, `SCM_RIGHTS` hand-over,
   inherited lock and process-ancestry check are not needed. Lost: removing a
   wrong delivery before anything is installed.
2. **Immutable versions without identity records.** The admin command refuses a
   candidate whose name and version are installed with other file digests, and
   reinstalls an identical package that fails `rpm -V`; the build refuses an
   existing version. Lost: detecting a deliberate root bypass with
   `dnf --replacepkgs`.
3. **Admin command with a plain directory** (the two open decisions together):
   `sudo <product>-admin /mnt` copies to a root-owned directory and installs
   those files; no `repodata/` or `.repo` file. An internal repository keeps
   working because it can hold the same RPMs.
4. **Credentials in a mirrored layout**, `incoming/<component>/credentials/
   <group>/<file>` as in item 66, without a `delivered` declaration or flat
   layout rules; `validate` already names missing files. Keep
   `--credentials /mnt` for console-only use.
5. **fapolicyd by dependencies:** preflight checks fapolicyd active, `rpmdb` in
   `trust`, `rpm-plugin-fapolicyd`, `subj_cache_size`; one bounded run of the
   release's Python as the runtime account replaces the trust poll and
   self-check. Lost: the claim "verified profiles only".
6. **Drop** `interface: 2`, `state/answers.conf` (write config with the answers
   atomically), `--repo` and the identity records.
7. **Configuration change without a new version:** `<product> <component>`
   installs that component again with its current config; "skip completed"
   otherwise leaves a changed config unused.

Kept as necessary: tools RPM and admin command, the `%preun` guard (with a
single-use record naming the package), the `setpriv` boundary, `host.conf` as
the one source of the port, preflight naming who acts, prompts with options
for the harness, the certificate name check, the existing pending-record
retry and `checksums.sha256` (the last removed by backlog 95 decision 3,
with 95.3: RPM's file digests give integrity on the target).

Decisions for the product owner: (a) admin command and plain directory;
(b) retirement rule 1; (c) immutability as in 2; (d) fapolicyd as in 5;
(e) `<product> <component>` for a config change; (f) keep the `dnf remove`
guard (the largest remaining cost) or accept `dnf remove` and let `<product>`
stop clearly on a missing release tree.

### Decisions (product owner, 2026-11-01)

Taken one by one on the simplification review above; they replace the
matching parts of the plan (revision 3.3) until the plan is revised.

1. **Go for WP1** (phase 1, unsigned RPMs).
2. **Admin command with a plain directory:** `sudo <product>-admin /mnt`
   copies the RPMs to a root-owned directory and installs those files; no
   repository metadata or `.repo` file. This settles both open phase 1
   decisions; WP0 probes F and H stay phase 1 requirements.
3. **Retirement:** a release is removed only when it is older than the
   component's completed version and no pending record names the component.
   No cross-account lock. A wrong delivery before the first installation stays
   until a newer version is installed.
4. **Immutable versions without identity records:** the build refuses an
   existing version; the admin command refuses a package with the same name
   and version but other file digests, and reinstalls an identical package
   that fails `rpm -V`. No `identities/` records.
5. **fapolicyd by dependencies:** preflight checks what the product needs
   (fapolicyd active, `rpmdb` trust, `rpm-plugin-fapolicyd`,
   `subj_cache_size`), then one bounded run of the release's code as the
   runtime account; a failure stops and names what is missing. No list of
   exact profiles.
6. **Configuration change without a new version:** `<product> <component>`
   installs that component again with its current config; plain `<product>`
   keeps skipping completed components. No stored config checksum.
7. **Keep refusing plain `dnf remove`, simplified:** a product package's
   `%preun` refuses the erase unless the admin command has just written a
   single-use authorization naming exactly that package.
8. **Credentials in a mirrored layout:** `incoming/<component>/credentials/
   <group>/<file>`, the same layout as `state/`; no `delivered` declaration
   and no flat layout (the component's `validate` already names a missing
   file). Over SSH: `scp -r`; at the console: `sudo <product>-admin
   --credentials /mnt` copies into `incoming/` as the runtime account.
9. **Dropped:** `interface: 2`, `--repo` and `state/answers.conf`. The
   runtime command writes the config atomically with the answers and asks
   again after an interruption before that write.

**Component format (product owner, 2026-11-01):** the RPM and installation
work uses today's component format as it is
([item 77, "Format decision"](#77-make-a-component-intuitive-to-write-env-files-mounts-and-shared-secrets)).
If the work needs information the format does not express, describe a
concrete scenario and why the existing fields are not enough, and get a
product-owner decision before implementing a format extension.

Implementation plan: [RPM-DELIVERY-PLAN.md](docs/RPM-DELIVERY-PLAN.md),
revision 3.3; the WP0 matrix passed at `3222efb` after an earlier attempt that
stopped before any probe ([report](acceptance/RESULTS.md)); not implemented. Product-owner
decisions recorded there: trust bound to the product key, immutable versions,
and a conservative guard also for plain `dnf remove`. Work package 0 is an
investigation with explicit go/no-go criteria.

Open points for the design: how answers are given non-interactively for the
harness; dependency order and version selection when several releases are
installed; the retirement guard; how credentials of the organisation's PKI or
PFX fit the credential-folder prompt; package naming for side-by-side versions
(no automatic `dnf upgrade`); disk space (images are stored uncompressed);
supplier signing key management; console-only and one-person use; whether the
strict profile holds.

### Design options considered before the decision

- Trusted tool delivery: a signed RPM installed once (`rpm --import` with a
  fingerprint compared against paper, `rpm -K`, `dnf install`), so the
  per-delivery command is `sudo <product>-setup`; or a short verified copy into
  a protected path; the current stdin bootstrap stays only for automation.
- An interactive `setup` front end over the existing authenticated `release.py`
  operations, with the same trust boundaries.
- Runtime `install-set` (item 66) with prompts or default locations for settings
  and credentials instead of options.
- Larger and not decided: shipping the bundles themselves as RPMs so `rpm` and
  fapolicyd's RPM trust replace parts of the custom publication; assess image
  size, upgrade and retention before considering it.

Deliverables: lab findings for the questions above, a chosen design recorded in
a plan document, then changes to 65/66 and a printed-manual human trial under
item 68 (console-only and SSH variants, one person with both accounts).

### Command-line parsing and operator logging

Split out on 2026-10-28 into
[item 73](#73-parse-command-lines-with-argparse-subcommands) (argparse
subcommands) and [item 74](#74-one-operator-message-convention-and-python-logging)
(message convention and Python `logging`), so they can be done before the RPM
work. The new `<product>-admin` and `<product>` commands of WP2/WP3 use both
from their first version.
[Item 75](#75-make-python-lifecycle-code-easier-to-follow-diagnose-and-change) is
limited to incremental lifecycle readability/testability; coordinate any shared
path interfaces with this RPM work rather than redesigning either command flow.

## 66. Install sets: several signed bundles through one entry point

**Superseded by item 69 (2026-11-07)**, as the
[plan's table](docs/RPM-DELIVERY-PLAN.md#relationship-to-item-66-authoritative)
says: `<product>-admin` installs the delivered RPMs (the selection) and
`<product>` installs the newest installed release of every component in
dependency order, pending first; the answers file was dropped (decision 9).
The text below is the history of this item.

Status: planned, high priority (2026-10-23), after item 65. Implementation
plan: [INSTALL-SET-PLAN.md](docs/INSTALL-SET-PLAN.md), revised 2026-10-24 with
the product owner: no supplier set manifest (bundles arrive one per DVD or many
per USB stick); `install-set` installs the newest published version of every
published component; publication is the selection; no rollback (needs a
database restore, backlog 3). Where the text below says manifest, the plan
supersedes it. Requested by the
operator after the manual backlog 64 run: put e.g. platform, identity and app1
in one directory and have one `install.sh` install them all.

Shape to investigate: an install set directory with an explicit manifest
(product, components, versions) and the signed bundles with `.asc`/`.sha256`.
Bundles stay separate component releases (each has its own `bundle.yaml`,
`VERSION`, `deploy.sh` and modules), so never unpack them on top of each other.
The administrator part authenticates and publishes every listed bundle (item
65); the runtime account then runs one command that, in declared dependency
order, runs `init-config` where needed, stops for required operator edits or
credentials with a clear message, and runs `validate`/`install` per component.

Contracts: install only what the manifest lists (not every archive that happens
to be present); keep independent component versions; keep existing config and
credentials; offline only; a rerun after interruption continues without
restarting finished components needlessly; the runtime account needs no sudo.
Coordinate with item 60 (CLI name) and the per-component lifecycle; do not add a
second deployment engine. New command-line options follow
[item 73](#73-parse-command-lines-with-argparse-subcommands) (argparse subcommands, no hand-written `sys.argv`
conditions). Tests: dependency order, partial failure and retry,
manifest/bundle mismatch, and a real OL9 run.

Apply the [mandatory operator review](docs/REVIEW_GUIDE.md#7-mandatory-operator-and-procedure-understanding-review)
to the complete multi-bundle task. One manual must show how to supply/select the
install set, run 65's administrator preparation, log in through SSH without sudo,
provide required public config/credentials, and invoke the runtime installation
command. Give exact continuation commands when it stops for input or fails after
one component. Do not make the operator infer dependency order, choose internal
helpers or display sensitive values to diagnose a stop.

The automated scenario must use those same public commands and manual steps for
first installation, unchanged rerun and partial-failure continuation in a fresh
SSH session, asserting retained config/credentials and no unnecessary restart of
completed components. No harness loop over lower-level component commands may
stand in for the documented install-set entry point. Reuse 65/67's preparation
and SSH path, with drift tests for the manual-command mapping.

Document an AI walkthrough and a separate unassisted human trial of the whole
install set, including command/edit counts, elapsed time, errors, stops and
explanations requested. Both assessments of the future install-set procedure
remain outstanding; existing per-component tests/manual runs do not prove them.
The [current operator baseline](acceptance/OPERATOR-REVIEW.md) records the gaps.

## 67. Acceptance scenario with a real ssh login as the runtime account

**Status 2026-11-07:** `--rpm-manual` (item 69 WP6) logs in over real SSH as
the runtime account and runs the manual's `myproduct` through the first
installation, a repeat, an interruption continued in a fresh login, an
upgrade and retirement, on P1 and P2. Still open: logout/reboot with
`journalctl --user` in a fresh login after the reboot.

Status: planned, high priority (2026-10-23). Item 65 now supplies a focused
manual-matched setup/initial-install SSH path; this item must extend it through
logout/reboot/upgrade/retirement and retention assertions. Its real lab execution
and human usability evidence are still pending. The ordinary automated matrix runs runtime
commands through the administrator's `sudo -u`; it passed while a real login
could not read its user journal on a fresh host (manual backlog 64 run).

Add a harness scenario that creates a runtime account without sudo (and asserts
`sudo -l -U` denies it), installs a lab-only ssh key for it, and runs every
runtime step over `ssh <account>@prod` without setting `XDG_*` or other login
environment: bootstrap file, `init-config`, credentials, `validate`/`install`,
`systemctl --user`, `journalctl --user` (must show the service's entries),
HTTPS including the identity discovery endpoint, logout, reboot before login,
a fresh login with the same checks, upgrade with state comparison and `retire`.
Start from a host without `/var/log/journal` so the journal contract chosen in
item 65 is verified. Do not grant `systemd-journal`/`adm` or sudo to make it
pass. Drive the commands from `docs/PRODUCTION-INSTALL.md` or a tested explicit
mapping from its step IDs; fail harness tests when command, account, prerequisites
or order drift. Remove the lab key in cleanup.

Exercise the exact manual bootstrap/preparation command from 65 and the runtime
flow from 66 when available. Cover first execution on a fresh host, successful
repeat, and interrupted preparation/installation followed by a new SSH session
and the documented continuation command. Do not pre-create journals, product
directories, pinned keys, manager drop-ins or the runtime bootstrap file through
private harness logic. VM reset, artifact delivery and the disposable SSH key
are test infrastructure; any supplied OS/account baseline must match the stated
manual prerequisites. Missing prerequisites must exercise documented diagnosis
and remedy, not an invisible harness fix.

Apply the [mandatory operator review](docs/REVIEW_GUIDE.md#7-mandatory-operator-and-procedure-understanding-review)
separately from harness/code review. Record an AI literal walkthrough of the
tested manual and a separate limited-Linux-experience human trial on a fresh
host, without oral help. Record time, errors, stops, command/edit counts and
explanations needed; assisted tasks require a new unassisted trial after fixes.
The human trial is outstanding, and the [current AI baseline](acceptance/OPERATOR-REVIEW.md)
has findings. A green SSH acceptance scenario proves execution of that path,
not that the manual is easy to understand; report these outcomes separately.

## 10. Supplement test coverage before structural changes

Status: implemented at `511099e`; the baseline runs in every lab run (`03-unit`).
The historical 0.2.0 upgrade lab run remains outstanding under item 5; item 8
proceeded with explicit owner authorization. Do not duplicate that upgrade gate.

The delivered baseline covers deployment failures, root entry points and bundle
integrity. Current commands live in [tests/README.md](tests/README.md), and
[latest results](acceptance/RESULTS.md) records current lab evidence. The original
implementation instructions and historical observations remain in Git history.

## 2. PostgreSQL password rotation

Status: planned; separate from the deploy refactor.

- Define an explicit operator-controlled procedure coordinating the database role
  password, persistent secret file and running clients for core/app1/app2.
- Use the existing ownership, file paths, Secret keys and volume mapping in
  [README.md](README.md#postgresql-configuration-and-credentials).
- After an explicit password change, re-render Secret templates and recreate
  client containers; changing a source file or restarting systemd alone is not
  database-role rotation. Preserve the `newer-only` render policy.
- Define failure handling and verification before selecting a mechanism. Verify
  authentication after rotation and retention of database data.
- Keep session keys, demo-user passwords, OIDC keys and certificates outside this
  database-specific procedure. Never rotate implicitly during install or upgrade.

## 3. Database backup and credential recovery procedures

**Planned. Scope expanded by the product owner, 2026-12-31.** Document and
test how to restore a consistent installation after a failed upgrade.
This is the recovery path for the [risk accepted in 119](#119-a-restart-can-combine-an-old-application-with-a-new-import-archive).
Password rotation remains separate.

- Distinguish regular operational backups from a backup taken immediately
  before an upgrade. Explain how to establish a consistent recovery point,
  which writes must stop and what changes a restore will lose.
- Cover databases, other persistent application data, configuration,
  certificates, private keys, passwords, other credentials, installation
  records and registrations. Restore matching data and credentials together,
  including their ownership and private permissions. Record which tools
  and component RPM versions and builds must be available offline.
- Give the operator steps for a missing credential or a mismatched database
  password. Preserve the refusal to generate a replacement password when
  database state exists. Replacing a password file does not change the
  PostgreSQL role password. Never delete or reinitialize volumes as a remedy.
- In an acceptance test on an isolated host, back up a working installation
  with known data, interrupt an upgrade and exercise recovery after data
  has changed. Restore from the backup, verify versions, sign-in, database
  access and retained data, then repeat the upgrade and verify them again.
  Record downtime and any lost changes. Keep credentials and connection
  strings out of logs and acceptance evidence.

## 5. Close documented runtime verification gaps

Status: planned verification work; current evidence remains unchanged.
The retained 0.2.0 upgrade scenario below is implemented as part of item 10;
run the [focused lab scenario](acceptance/RESULTS.md)
and cross-reference its evidence here rather than implementing it again.

- Run a full retained 0.2.0 → 0.2.1 upgrade with the documented manual DB config
  additions, verifying existing credentials, volumes and sibling state.
  Prioritize this before upgrading an important retained installation. Start with
  the old release's real config, initialized database volumes and credentials;
  apply only the documented manual additions, then install the new images and
  verify authentication, CRUD, persistent data and unaffected siblings. Existing
  legacy-password fixtures do not replace this end-to-end upgrade scenario.
- Verify supported Podman versions beyond the currently tested 5.8.2 before
  claiming runtime coverage for them.
- Verify localized PostgreSQL authentication diagnostics, preserving the distinction
  between authentication refusal and DNS/network failures.
- Run host tooling on an actual Python 3.6 interpreter if a suitable environment
  is available; current Python 3.6 compatibility evidence is static.
- Report local/harness checks separately from actual target-machine results.

Source and existing evidence: [latest results](acceptance/RESULTS.md).

## 7. PostgreSQL preflight manifest compatibility

Status: follow up when adding another PostgreSQL image or mount layout.

- Document and test the current assumptions in `database_preflight()`, including
  the `/var/lib/postgresql/data` mount and explicit Secret `items` mapping.
- Before supporting a different layout, ensure the guard identifies its actual
  password source and persistent database volume. Unsupported layouts must fail
  clearly before secret generation or persistent changes.
- Add focused regressions for each newly supported layout. Keep database-state
  checks in the lifecycle layer and avoid a generic PostgreSQL framework.
- Since 0.4.10 a container that mounts `/var/lib/postgresql/data` counts as a
  database container even without any `POSTGRES_PASSWORD*` variable, so
  `PGPASSWORD`, `envFrom` and missing password settings are refused there.

Review source for items 6–7 and the expanded upgrade scenario: static code review
of `improvements-0-2` through `87f4e98`. These are follow-up requirements and
verification gaps, not evidence of completed runtime support.

## 13. Retry-safe install and uninstall

Status: implemented in 0.4.2. Fresh-process failure-injection tests live in
`tests/platform_tests/test_retry.py`; real normal lifecycle evidence is in
[latest results](acceptance/RESULTS.md). Those normal runs do not establish
failure-injected runtime behavior.

Durable pending work survives install/uninstall failures and fresh processes.
A retry completes required registration-owner restarts and acknowledges work
only after success. Ordinary uninstall retains config, credentials and data;
`--delete-data` deletes only selected component resources. A validated uninstall
plan survives removal of the rendered YAML. Conflicting retry operations must
be refused. The authoritative current requirements are in the
[review guide](docs/REVIEW_GUIDE.md#4-review-removal-and-failure-paths).

This was a bounded correctness fix, not a transaction framework. Original
implementation instructions and historical code names remain in Git history.

## 22. One scoped mutation-testing round for the riskiest deployment decisions

Review baseline: [docs/REVIEW_GUIDE.md](docs/REVIEW_GUIDE.md). Apply its section on
assessing evidence, including the tests themselves.

Status: planned, narrowed on 2026-10-17. One bounded round, not a permanent
tool or gate. Do after items 29 and 31.

### Background

The suites pass, but passing tests do not show that they would detect a wrong
decision. The independent review of item 21 found tests that could not fail
(four tests patched a function install never calls) and a retry test that
accepted any owner set. Code and tests were largely written by the same
agent, so they may share blind spots. Mutation testing finds such gaps
systematically: it changes the code in small ways (a `<` becomes `<=`, a
condition is negated, a call is removed) and reports which changes no test
detects.

A full run is not worth it here: about 3000 lines of product code and an
80-second suite give thousands of mutants and hours of run time, many
survivors are uninteresting (message text), and a permanent threshold adds
maintenance for a moderately experienced developer. Mutation results say
nothing about real Podman, systemd or fapolicyd; the lab runs do.

### Scope

Only these decisions, where an undetected change does the most harm:

- `registrations.registration_stage` and `registrations.registration_changes`
  (which registrations are removed, which owners restart)
- the pending record in `registrations.py`: `save_pending`, `load_pending`,
  `check_pending`, `acknowledge_owner`, `apply_registration_updates`
- `deploy.database_preflight` and `deploy.postgres_binding`
- `deploy.uninstall_plan`
- catalog validation in `catalog.load_catalog`, `catalog.role_owners` and
  `catalog.dependency_order`

Exclude everything else, including demo applications, the acceptance harness,
rendering helpers and logging or message text.

### Task

1. Pick one maintained Python mutation tool that can restrict mutation to the
   functions above and run only the tests that cover each mutant (for example
   mutmut or cosmic-ray). Give the reason. Install it only for this round, in
   a virtual environment or with `pipx run`; do not add it to the product or
   to the bundles. Host Python 3.6 compatibility is unchanged.
2. Use the existing product tests as the kill criterion. Stay offline, with no
   Podman, systemd or network calls; keep the existing stubs. Target a run of
   at most about an hour.
3. Classify each survivor: missing test, equivalent mutant (one-line
   justification) or code that can be simplified.
4. Add focused regression tests for the survivors that matter. Assert the
   exact arguments and state transitions, not just the exit status. Do not
   change production behavior only to kill a mutant; simplifying dead or
   redundant code is allowed when the review guide's contracts hold.
5. Document one command in `tests/README.md` that reruns the round before a
   large change to these functions. No automatic gate or threshold.

### Verification and delivery

Run the product tests, acceptance-harness tests, ruff, format, pyright, vermin,
shellcheck and `git diff --check` as usual. Report the tool and version, the
command, mutants killed and surviving per function before and after, the
tests added, the remaining survivors with their classification, and the run
time.

## 24. Optional disaster recovery (DR), adapted from podman_test

Review baseline: [docs/REVIEW_GUIDE.md](docs/REVIEW_GUIDE.md). Apply its relevant
contracts and mandatory understandability review alongside this task message.

Status: planned; large. Requested 2026-10-17. Requires a separate analysis and
an agreed plan before any implementation. Analysis and a proposed agent plan
were prepared on 2026-10-18: [DR implementation plan](docs/DR-IMPLEMENTATION-PLAN.md).
Read that document in full; it adds the code reuse analysis, runtime ownership
design, declaration proposals, failure/retry contracts, delivery gates and
acceptance scenarios. It is not implementation approval or runtime evidence.
Once agreed, its detailed delivery sequence supersedes the outline below.
Builds on items 20 (declarative components) and 21; recheck the current baseline.
Coordinate with items 2 (password rotation), 3 (backup and credential recovery)
and 7 (PostgreSQL layouts). Backup/recovery must remain usable without standby,
even if its implementation is delivered by this optional operations package.

### Source of the existing implementation

`gunstein/podman_test`, branch `feature/platform` (checked 2026-10-17 at
`5171197`), has a working DR design with a clean acceptance record:

- `deploy/dr/app_ops`: `python3 -m app_ops`, one command per DR operation, run
  from a controller over plain SSH (`BatchMode=yes`, pinned host keys,
  `sudo -n`), driven by a small YAML inventory of `primary`/`standby` hosts.
- `deploy/dr/app_dr_host`: building blocks staged on each host: streaming
  replication and its TLS, secret export/import between hosts, standby reseed,
  promoted application deploy and pair checks.
- `deploy/dr/scripts/app_dr.py` (fencing-gated promotion) and `app_backup.py`
  (physical base backup, WAL archive and point-in-time restore into disposable
  containers), plus systemd timers for a scheduled DR check and nightly backup.
- Commands such as `preflight-standby`, `bootstrap-standby`,
  `replication-status`, `failover --confirm-primary-fenced ...
  --confirm-promotion ...`, `deploy-promoted-application`, `configure-backup`
  and `rebuild-standby --confirm-fenced ... --confirm-reseed ...`.
- Boundaries: DR imports the single-host installer, never the reverse
  (`tests/test_dr_boundary.py`); every operation acts on one complete group of
  replicated databases and refuses a partial group; destructive steps need
  explicit confirmations; runbooks in `docs/runbooks/`.

### Differences to resolve in podman_offline

- The reference already derives its replicated group from its declared
  `Platform`/apps model, but has its own naming, database and Identity conventions.
  Here components and databases must follow this product's model (item 20),
  without copying a second `Platform` model. The replicated set must come from declarations,
  for example an optional per-component DR declaration, and be recorded in
  installed metadata so the target knows it without the source checkout.
- Each component is a separate offline bundle with its own version and
  dependency checks; podman_test promotes one product bundle.
- Credentials here are files delivered as kube Secret YAML from component
  config directories, not `podman secret` objects; secret transfer to a
  standby must keep the credential-retention and logging contracts.
- Host constraints: Python 3.6 with PyYAML, no Jinja2, rootless user systemd,
  SELinux, fapolicyd trust per bundle, strictly offline targets.
- Existing safety guards must stay intact: database preflight, retry/pending
  state, scoped uninstall and `--delete-data`.

### DR must be optional

A single-host installation without DR must keep working exactly as today,
with no new requirement, service, timer, port or package. DR is enabled
explicitly, for example as a separate operations bundle and explicit
commands. Component bundles must not depend on DR code, and the deploy
package must never import DR code (add a boundary test). Disabling DR or
never enabling it must not leave active replication resources or orphaned
timers behind. Enablement after ordinary installation must retain existing data
and credentials. Disablement must restore ordinary deployment ownership and
remove owned replication slots/endpoints and DR timers, while retaining backup
history and standby data by default. Retained resources must be inventoried;
purging them requires a separate explicit destructive operation. A separately
enabled backup feature may retain its own archive and timer. Do not silently
delete recovery history to satisfy cleanup; see the plan's disablement contract.

### Phase 1: analysis and plan (deliver before implementing)

1. Read podman_test `feature/platform`: `deploy/dr/`, the installer's
   `backup.py`, `docs/runbooks/`, `docs/manual-recipes/03-DR-TWO-VM.md`,
   `04-BACKUP-PITR.md` and the acceptance record. List what can be reused
   unchanged, what must be adapted and what does not apply.
2. Propose a scope for the first delivery, for example: replication of
   declared PostgreSQL components to one standby, fencing-gated promotion,
   backup/PITR, and standby rebuild, with the rest deferred.
3. Propose the declaration schema, installed metadata, the operations
   package layout, the inventory format and the command list.
4. Describe the failure and retry model of every destructive step, and how
   each of the guide's contracts is preserved.
5. Plan the tests: unit tests with stubbed transport, harness tests, and the
   real two-VM acceptance scenarios with exact commands.
6. Get the user's approval of the plan before phase 2.

### Phase 2: implementation

- Develop on a separate branch, for example `feature/dr`, branched from
  `main` after item 20 has been merged.
- Deliver in reviewable steps that each keep the tests green: declarations
  and metadata, then replication, then promotion and fencing, then
  backup/PITR, then standby rebuild.
- Use a pull request to `main`. Open it as a draft early so the plan, the
  phased commits and the CI results are reviewed in one place; mark it ready
  only when the agreed scope, the tests and the real two-VM acceptance are
  complete. A pull request fits here because the change is large, touches
  safety-critical paths and needs review before it reaches `main`.

### Verification and delivery

Run product tests, acceptance-harness tests, ruff, format, pyright, vermin,
shellcheck and `git diff --check`. Add runnable real two-VM acceptance
scenarios (replication, fenced failover, promoted application access,
backup/PITR restore and standby rebuild) and document them even if no lab is
available; report unexecuted runtime scenarios as outstanding. Never count
podman_test's acceptance results as evidence for this repository.

## 30. Make the acceptance runs much faster

Review baseline: [docs/REVIEW_GUIDE.md](docs/REVIEW_GUIDE.md). Apply its relevant
contracts and mandatory understandability review alongside this task message.

Status: step 1 done in 0.4.10, on the operator's decision (2026-10-17): every
liveness probe now uses initialDelaySeconds 10, periodSeconds 10, timeoutSeconds
5 and failureThreshold 6 (was 90/30/5/3), without a startupProbe. Measured on
`a688c30`: each health wait about 11 s (was 92), the hang test 100 s (was 199),
app1-first 25 min (was 44), identity-only 14 min (was 22), renamed 20 min
(was 32). Step 2 done on `main`: bundles are written with gzip level 6
instead of 9 (measured locally on 3 GB of binaries: 150 s instead of 484 s,
archives 0.6 % larger), and `./build-bundle.sh <component>` builds only the
named bundles; the app1 upgrade and the inventory release without registrations
now build only that bundle. Measured in `speed-app1-first` on `bbce76d`
(CLEAN PASS): `04-bundle` 107 s (was 263), `10-build-upgrade` 32 s (was 269),
`10-identity-build` 43 s (was 94); transfer 52 s (was 47). app1-first now takes
about 17 min (44 min before step 1, 25 min after it). Steps 3–4 are optional;
weigh them against the rule that each clean run builds from source.
Raised by the operator on 2026-10-17: the item 21 matrix (six scenarios) took
several hours, which is far too long.

### Where the time goes

Measured from the step tables of the item 20 runs on `8e62153`:

| Run | Total | Health waits (85–115 s steps) | Bundle builds (~263 s each) | Everything else |
| --- | ---: | ---: | ---: | ---: |
| `decl-app1-first-3` | 44 min | 15 steps, 24 min | 2 builds, 9 min | 11 min, including the 200 s hang test |
| `decl-renamed-4` | 27 min | 9 steps, 14 min | 2 builds, 9 min | 4 min |
| `decl-help-2` | 12 min | 2 steps, 3 min | 1 build, 4 min | 4 min |

1. **Health waits are more than half of every run.** Every container has
   `initialDelaySeconds: 90` and `periodSeconds: 30`, so after any install,
   start, restart, reboot or upgrade, `healthy` cannot pass in less than about
   90 seconds, even when everything is up in five. The hang test (200 s) is
   also derived from these numbers.
2. **Bundle builds take about 4.5 minutes each.** `build-bundle.sh` builds all
   five bundles, and `bundle.py` writes them with `tarfile` `w:gz`, which is
   single-threaded gzip at level 9. The upgrade steps rebuild every bundle to
   change one.
3. **The six scenarios repeat the same work.** Each one resets both VMs and
   rebuilds images, runs the unit suite and builds bundles from the same
   revision.

### Task

Measure first, on the lab VMs, then change in this order. Stop once the full
matrix is comfortably under an hour.

1. **Health timing (product decision, largest gain).** Check on Podman 5.8.2
   what `kube play` does with `startupProbe` and with a shorter
   `initialDelaySeconds`: when the status becomes `healthy`, and how a hung
   container is detected. Then propose one of these to the operator, with
   measured times:
   - a `startupProbe` with a short period and a generous total budget (slow
     first starts such as Identity and PostgreSQL initialization keep their
     time), plus a liveness probe without a long initial delay
   - or a shorter `initialDelaySeconds` and period

   This changes the documented product contract (README "Health checks and
   acceptance", `tests/test_health.py`, the VM checklist and the hang-test
   limit), so it needs the operator's approval before it changes.
2. **Bundle builds.** Time `podman save` against compression separately. Then
   consider a lower gzip level or a faster compressor available on the build
   host, and building only the changed component in the upgrade steps. The
   archive format and checksums must stay the same for the target.
3. **Repeated work across scenarios.** Consider a matrix mode that builds
   images, the unit suite and bundles once per revision and reuses them,
   checked by hash, in each scenario. This conflicts with the current rule
   that every clean run builds from source, so weigh it last and keep single
   scenarios unchanged.
4. Record before and after times per scenario in the acceptance README, and
   keep every check that exists today. Speed must not come from dropping
   evidence.

## 35. Run demo apps with a database role that is not a superuser

Review baseline: [docs/REVIEW_GUIDE.md](docs/REVIEW_GUIDE.md).

Status: planned. Found by the best-practice review at `689156b` (finding 1,
CONFIRMED). Matters if the demo apps or their manifests are used in production.

The official PostgreSQL image creates `POSTGRES_USER` as a superuser, and the
demo backends (app1, app2, Identity) connect with that same user
(`components/*/manifests/40-postgres.yaml`, `60-todo.yaml`). A compromised web
application thus has administrator rights in its database instance.

Separate administration and migration from normal operation: the init/schema
step uses the superuser; the application gets its own role with only the
rights it needs and its own password (a second generated secret). Adapt the
database preflight, which today assumes one password shared by server and
client, and item 7 (PostgreSQL layouts). Document the pattern for products in
docs/COMPONENTS.md. Lab run required (fresh install and upgrade with retained
volumes, which must keep working: existing databases need the role created by
an idempotent init step).

## 36. Harden the demo application containers

Review baseline: [docs/REVIEW_GUIDE.md](docs/REVIEW_GUIDE.md).

Status: planned. Found by the best-practice review at `689156b` (finding 3).

`apps/todo-backend/Containerfile` and `apps/identity/Containerfile` set no
`USER`; the manifests set no `securityContext` and no CPU/memory limits.
Rootless Podman already means container root is not host root, but the apps can
be confined further: a non-root container user, `allowPrivilegeEscalation:
false`, dropped capabilities, `readOnlyRootFilesystem` where the app allows it
(with explicit writable mounts), and realistic resource limits.

Do it together with the secret file modes: signing keys and other mounted
secrets are 0400 for container UID 0 today, so changing the user alone breaks
startup. Use only fields Podman 5.8.2 `kube play` supports (for example
`runAsUser`, `capabilities`, `readOnlyRootFilesystem`; not `runAsNonRoot`,
`fsGroup`, `readinessProbe`, `startupProbe`), and add manifest validation for
fields Podman would silently ignore if that proves necessary. Lab run required.

## 37. Document and protect credential copies at rest

Review baseline: [docs/REVIEW_GUIDE.md](docs/REVIEW_GUIDE.md).

Status: planned. Found by the best-practice review at `689156b` (finding 4,
a deliberate limitation today). Coordinate with items 2, 3 and 24.

Private files are written 0600 from the first byte and existing credentials are
kept, but nothing is encrypted at rest: source credentials, the rendered YAML
(base64 Secrets, not encryption) and Podman's Secret volumes all hold the
values, and removed keys can remain in volumes. `SECRET_TEMPLATES` adds composed
values to the same YAML/Podman stores; there is no separate derived credential
file to back up. Config recipes plus original passwords reconstruct them. An
item 44 PFX is another copy of a signing key at rest; its password does not
protect against anyone who can read both the PFX and the password file. The
organisation's Identity image has the PFX password hardcoded as "password", so
the PFX encryption gives no real protection there; file modes, Secret delivery
and backups protect the key. A production CA key on the target (item 45) is
another copy of key material that needs the same care. Identity stores Data
Protection keys with `PersistKeysToFileSystem` (apps/identity/Program.cs)
without key encryption.

Document every copy of each credential (where, who can read it, how it is
backed up, rotated and removed), and offer an encrypted backup procedure and an
explicit at-rest protection choice for the Identity keys (for example a
certificate) that an organisation can apply offline. No online secret service
is required.

## 39. Show the installed components and versions on the target

Review baseline: [docs/REVIEW_GUIDE.md](docs/REVIEW_GUIDE.md). Apply its relevant
contracts and mandatory understandability review alongside this task message.

Status: implemented with local product and harness checks (2026-10-24), on
`feature/39-component-status`, based on CLI rename commit `88f3110`.
`./deploy.sh status [--json]` reports installed versions and unit states in
recorded dependency order, incomplete installs/upgrades/reinstalls and pending work;
it reads `/var/lib/<product>/state` without config/credential reads or writes.
Review follow-up: the existing pending record now covers the full install attempt,
including same-version reinstalls without owners, until the completion-marker
write succeeds. Fresh-process install/failure/status/retry regression coverage
preserves the previous completed version and the `newer-only` skip policy.
The fix is committed as `bd0cc77`. The coverage follow-up demonstrates the test
failing against `b46d548` and adds an opt-in `--status-retry` acceptance probe,
including actual container consumption after retry. The 2026-10-24 six-scenario
matrix is CLEAN PASS, including the probe in all five applicable scenarios.
[Verification and understandability review](acceptance/RESULTS.md).
Current-change real Podman/systemd verification is recorded with exact revisions,
477 verified step logs and the non-blocking fapolicyd counter observation in that
report. Python 3.6 runtime and the separate 65–67 operator work remain outstanding.
The original request (2026-10-19) and task follow.

### Problem

The target already records everything: `installed/<id>` holds the completed
version, `metadata/<id>.json` the installed descriptor (product, version,
dependencies, roles), and `pending-operation.json` unfinished work. But there is
no command that shows it; an operator has to read private files in the service
home by hand, for example
`sudo -u <user> sh -c 'cd /var/lib/<user>/installed && grep -H . *'`.

### Task

1. Add `./deploy.sh status`, run as the service user from any unpacked bundle of
   the product (the bundle only supplies the code; status reads the installation's
   `state/` directory). Output, one line per installed component in dependency order:
   component, installed version, unit name and `systemctl --user is-active`
   state; then the product name and any pending operation (operation,
   component, owners). Show an unfinished first install (metadata without
   marker) explicitly.
2. Read-only: no writes, no pending record, no Podman calls beyond reading
   unit state; it must work while another component's install is pending and
   when a unit is failed. Refuse a bundle of another product the same way
   install does, or print the installed product and say the bundle differs.
3. Optional `--json` with the same fields for collection by other tools.
4. Exit 0 when everything listed is installed and active, non-zero otherwise,
   so scripts can use it as a check.
5. Tests: several components with different versions, an unfinished install,
   a pending operation, a failed unit, an empty home; the harness runs it on
   PROD after installs and checks the versions it expects. Document it in
   README (operations) and COMPONENTS (installed state).

## 42. Explain client registration and import volumes in the architecture diagrams

Review baseline: [docs/REVIEW_GUIDE.md](docs/REVIEW_GUIDE.md). Apply its relevant
contracts and mandatory understandability review alongside this task message.

Status: planned; requested by the operator on 2026-10-19. Documentation only.

### Problem

The install sequence diagram in ARCHITECTURE.md shows registration staging,
materialization, import archives and owner restarts, but does not explain how
an application's client.yaml becomes files in Identity's /clients mount. It is
also unclear why identity-clients needs no VOLUME_FILES entry in config.defaults.yaml.

### Task

1. Add a focused sequence diagram and supporting text in ARCHITECTURE.md for
   public client registration delivery. Keep the main install diagram readable;
   link it to this detail rather than expanding every internal call there.
2. Trace client.yaml and the public certificate through client_registration(),
   registration_stage() (client.json, client.crt and installed.json),
   component_imports(), materialize()/volume_claims() and write_file_archives().
   Explain the PVC import annotation and Podman's import of the archive when
   Quadlet starts the service, ending with Identity reading /clients at startup.
3. Show that bundles.yaml accepts.clients selects the volume name, using
   identity-clients as an example, not a hardcoded platform requirement. Explain
   how this differs from an ordinary data PVC and operator-declared VOLUME_FILES.
4. Cover an app install/update while Identity is already installed:
   write_changed_owner_imports() rebuilds the owner's archive and
   restart_component_services() restarts the affected owner when registration
   data changes. Distinguish durable host registrations from temporary staging,
   import archives and the container mount; private client keys stay with apps.
5. Check every arrow against current code, validate Mermaid syntax and any
   rendered diagram artifacts using the existing documentation workflow, and
   run git diff --check. Do not change runtime code or configuration contracts.
6. Cover the failure, retry and removal path, as the route/client trace in
   docs/REVIEW_GUIDE.md section 3 requires (declaration -> planned change ->
   pending state -> persistent registration -> import -> owner restart/check ->
   acknowledgement). Show that registration_changes() decides the owners and
   save_pending() records pending-operation.json before registrations and import
   archives are written; what a new process does after a failed Identity restart
   or health check; and that removing client.yaml (backlog 21) rebuilds the
   owner's archive and restarts it.
7. Routes use the same mechanism: accepts.routes (platform-routes) receives
   route.conf from components with routes:. State this in one or two sentences,
   or mark it explicitly out of scope, so clients do not read as a special case.
8. Name the actual durable locations below the service user's home: persistent
   registrations, import archives in FILES_DIR and the pending record. Say which
   of them are rebuilt from registrations and which an operator must keep, so
   item 3 (backup and recovery) can refer to this text.
9. Runtime claims need evidence. deployment/common.py says Podman imports the
   archives "on every start"; cite existing lab evidence for that and for the
   annotation's behaviour on an existing volume, or mark the statement as
   unverified. Do not describe Podman behaviour that no evidence covers.
10. Maintain the new diagram directly as Mermaid in ARCHITECTURE.md, alongside
    the install/build diagrams. Do not add a second generated image copy.

Done when a reader can follow the source declarations to the running Identity
container and explain who builds the files, who imports the volume and why no
config.defaults.yaml entry is needed. This task does not establish new runtime
verification evidence or close the outstanding lab work in other items.

## 44. Generate optional PFX signing credentials in dev and production

Review baseline: [docs/REVIEW_GUIDE.md](docs/REVIEW_GUIDE.md). Apply its relevant
contracts and mandatory understandability review alongside this task message.

Status: implemented (2026-10-19). Matrix `t6-*` on `b3f3cf1` was CLEAN PASS,
but no acceptance step runs the signing/PFX mode; it shows only that the shared
CA path and the demo recipes still work. Verification of the signing mode on a
lab host, of the organisation's external Duende image and of its mount path is
still pending. Do not close this
item until that evidence is recorded. The missing /run/secrets/signing-cert.pfx
reported by the operator motivated the explicit signing mode; the shipped demo
keeps PEM and its existing commands.

`dev/generate-certificates.sh --root DIR --component ID --purpose signing --pfx`
now provisions any valid component ID without demo users or manual directory
moves. The same standalone/stdin invocation supports dev and production roots.
Private password-file validation precedes writes; external PFX/PEM wins over
issuance; exports are verified in private scratch and hard-linked without
clobbering existing files. Only an explicitly declared PFX is delivered through
existing Secrets. No deployment/ code, image, bundle schema or CA renewal is
changed. The helper embeds Python 3.6-compatible code to keep stdin execution
self-contained; existing PEM/CA recipes remain separate for backward compatibility.
See [PFX credentials](docs/PFX-CREDENTIALS.md) for input names, password creation,
Secret/mount examples, failure recovery and the runnable external-image check.

Understandability review: password/path/mode checks -> per-root lock ->
provision (existing PFX, PEM, or issuance) -> verify_pfx -> publish. On an export
failure, temporary files and the lock are removed, existing PEM/password remain,
and retry reuses them. Uncatchable interruptions can leave a stale lock or
partial PEM pair; recovery is explicit, never automatic key replacement.
Deployment still loads a single binary source -> Opaque Secret in 0600 YAML ->
explicit secret.items mapping. Actual UID/HOME/mount and .NET loading remain
organisation-specific runtime checks, not established by local tests.

Local verification (2026-10-19, Python 3.12.14/OpenSSL 3.0.13): final full
product rerun collected 410 tests: 407 passed, 3 GnuPG tests explicitly skipped
only in the invocation after the ordinary run confirmed missing `/tmp` setup
errors. The ordinary run also had two failures in unchanged retry tests; both
passed separately and in the final full rerun (cause not established). After the
last SIGTERM-cleanup change, all 43 certificate/template tests passed, including
16 certificate tests with real OpenSSL. All 195 acceptance-harness tests passed.
Ruff check/format, Pyright (0 errors/warnings), ShellCheck, shell syntax, relative
Markdown links and diff checks pass. Extracted embedded Python was included in
lint/type/static Python 3.6 gates; Python 3.6 was not executed. Real .NET,
Podman/systemd, service-user mount access, SELinux/fapolicyd and OpenSSL 1.1.1
remain unverified for this change; historical lab results are not reused.

### Analysis and recommended scope

Baseline before implementation: dev/generate-certificates.sh issued PEM .crt/.key
pairs, preserves existing complete pairs, refuses partial pairs, and sets umask
077. Its component mode accepts fixed demo names; Identity's branch also creates
demo user passwords. It did not export PKCS#12/PFX. The shipped Identity reads
PEM, so its successful operation does not verify an external PFX-consuming image.
SECRET_FILES can already deliver a PFX as ordinary binary file data; no new
Secret type, renderer, template syntax or deploy lifecycle is needed.

Recommended: add a small, explicit opt-in PFX export to the dev provisioning
helper, reusing retained PEM material. Do not switch the demo to PFX or require
PFX for all Identity servers/apps. This belongs to development credential
provisioning; production continues to accept externally supplied certificates.
Do not add automatic certificate issuance to prepare/install or validation.

Not yet confirmed: the external application's PFX password setting, its required
password policy, UID/file access and exact mount configuration. The reported
file path establishes only that the file is missing; it does not establish that
the resulting certificate or password will be accepted. Resolve these inputs
before implementing the application-specific example. Do not infer them from
the demo's Program.cs or add changes to the external C# image as a prerequisite.

### Task

1. Add an opt-in export step after successful signing PEM issuance/reuse. Use
   OpenSSL's PKCS#12 export and verify compatibility with supported developer
   OpenSSL versions and the consuming .NET runtime. Keep existing invocations,
   PEM paths and certificate identities unchanged when PFX is not requested.
2. Accept an explicit private password-file input; do not put the password in a
   command-line argument, source file or logs. Prefer this bounded file interface
   over an additional interactive/configuration system. Document how the same
   password is supplied through existing Secret delivery to the application's
   actual configuration setting. No silent password generation/change or fallback
   to an empty password; make any supported empty-password mode an explicit,
   separately justified development choice.
3. Support the target component/output path explicitly so my-identity can receive
   signing-cert.pfx directly without generating in identity/ and copying files.
   Keep issuance purpose separate from the chosen component name; do not add a
   hardcoded my-identity branch or rename the demo globally. Choose the smallest
   backward-compatible CLI extension, with validated paths, not a new general
   certificate configuration framework. PFX export must not implicitly create
   demo users for an external application.
4. Preserve existing credentials byte-for-byte on repeated runs. Produce new PFX
   files with mode 0600 under private directories (0700), and prevent publishing
   partially written exports or overwriting an existing output. Verify an
   existing PFX can be opened with the supplied password and corresponds to the
   source certificate/key before reporting success; refuse empty, corrupt,
   mismatched or symlinked outputs safely. Never regenerate signing keys or
   replace an existing PFX/password automatically to repair an error. A missing
   PFX may be regenerated from the retained PEM pair and password; concurrent
   invocations/failure cleanup must preserve existing files.
5. Document a complete example: generation, SECRET_FILES source, explicit
   secret.items key/path, password delivery and a mount that exposes
   /run/secrets/signing-cert.pfx. Check existing /run/secrets mounts so the new
   mount does not hide other credentials. Avoid delivering extra PEM private
   keys or the CA private key when only PFX is needed. Document that PFX passwords
   do not replace host file protection or remove at-rest credential copies.
6. Keep the original dev CA/certificate workflow, offline operation, and host
   Python compatibility intact. No changes to generic deployment modules,
   Duende configuration models, rotation, automatic trust installation or
   production PKI integration belong in this task.

### Operator decisions (2026-10-19)

These decisions replace the dev-only scope and the open password question above.

- **Dev and production.** Production usually issues credentials from the
  organisation's own PKI in the same way as dev; an external certificate must be
  able to override that, though rarely. The same invocation works in both.
  Production keeps using the current script until item 45 makes it a supported
  production tool.
- **Precedence (external files always win).** In the component's
  `credentials/signing/`, the script takes the first case that applies:
  1. `signing-cert.pfx` exists (external or earlier): keep it unchanged; verify
     only that it opens with the password and contains a private key, and, when
     a PEM key/certificate is also present, that they match.
  2. Only a PEM key and certificate exist (external or earlier): export the PFX
     from them.
  3. Nothing exists: issue a key and certificate from the configured CA, then
     export the PFX.
  Overriding means placing files before running the same command; there is no
  separate mode or flag for it.
- **Password.** The organisation's image has the PFX password hardcoded as
  "password" and cannot be changed. The password is read from
  `credentials/signing/pfx-password` (outside git, mode 0600, retained like other
  credentials) in both dev (`build/dev/<component>/`) and production
  (`/var/lib/<product>/<component>/`). It is created once per machine as part of
  credential provisioning. It is not stored in `config/dev.yaml` or any config
  file, and the script has no built-in default password. Missing or invalid
  password files fail clearly.
- **No password delivery to the container.** The application already knows the
  password, so only the PFX is mounted; no `secretKeyRef` or extra Secret file.
- **Delivery.** `SECRET_FILES` in `components/<id>/config.defaults.yaml` points to
  `credentials/signing/...` relative to the component directory, so the same
  entry works in dev and production.
- **Mount path, still to confirm.** The operator believes a subdirectory such as
  `/run/secrets/signing/signing-cert.pfx` is configurable. Confirm whether the
  application's PFX path is also hardcoded. If it is, mount a Secret volume with
  only that key at `/run/secrets`, verify in the lab that nothing else is needed
  there and that host `mounts.conf` entries do not conflict.
- Document that the hardcoded password gives no real protection (item 37).

### Operator findings (2026-10-20)

From the organisation's old docker-compose test file for `identity-server`:

- The only secret is `signing-cert` (host file `./cert/signing-cert-for-test-pfx`)
  with `target: signing-cert.pfx`, so the application reads
  `/run/secrets/signing-cert.pfx`. No other secret has to share `/run/secrets`.
  Whether the path is hardcoded or only a default is still unknown; the compose
  file sets no path in `environment`.
- The secret has `uid: '999'`, `gid: '999'`, `mode: 0400` and the service has no
  `user:`, so the image runs as a non-root container user (expected 999).
- Decision: the requirement is that it works and is secure enough, not a copy
  of compose. Keep the application's non-root user and mount the PFX-only Secret
  at `/run/secrets` with `defaultMode: 0444`. `kube play` has no per-file owner
  or `fsGroup` for Secret volumes, so the earlier `0400` (container root) example
  would be unreadable for UID 999. `0444` is readable only inside this single-app
  container; host protection (service user's private storage) is unchanged, and
  the hardcoded password already makes host file access the real boundary. Do not
  use `runAsUser: 0`. [docs/PFX-CREDENTIALS.md](docs/PFX-CREDENTIALS.md) is updated.
- Lab evidence still required: `id` in the container shows the non-root user,
  `stat` of the mounted file shows its owner/mode, the host `mounts.conf` does not
  conflict, and the application starts, loads the key and issues a real token.
  Readability alone is not proof. Until then the mode choice is unverified.

### Review additions (2026-10-19)

Decisions and facts from the review of this item; they refine the task above.

- **Export command.** Use `openssl pkcs12 -export ... -passout file:<path>
  -keypbe AES-256-CBC -certpbe AES-256-CBC -macalg sha256`. OpenSSL 1.1.1 and
  3.x have different defaults (3DES/RC2 versus AES/PBKDF2); explicit algorithms
  give the same format on every supported developer host. Do not use `-legacy`.
  `file:` keeps the password out of argv and reads only the first line, so the
  password file must hold a single line; refuse anything else. Checked locally
  with OpenSSL 3.0.13: the certificate fingerprint inside the PFX matched the
  PEM, a wrong password gave exit 1 and `umask 077` produced mode 0600.
- **Re-export is not byte-identical.** Exporting the same key and password
  twice gives different bytes (random salt and IV). "Byte-for-byte" retention
  applies to an existing PFX; a regenerated PFX is only equivalent. It changes
  the rendered YAML, so it reaches the container through the normal upgrade
  path; an equal `newer-only` version does not apply it. Document this.
- **Verifying an existing PFX.** Open it with `-passin file:`, compare the
  certificate's SHA-256 fingerprint with the PEM certificate, and compare the
  public key with the PEM key (`openssl pkey -pubout`). Any mismatch, wrong
  password or unreadable file refuses without changing files.
- **Atomic, no-clobber publish.** Write the export to a temporary file in the
  target directory, publish it with `ln` (fails if the target exists) and remove
  the temporary file; a `trap` removes it on failure. Do not use `mv`, which
  overwrites, or rely on `mv -n`, whose behaviour differs between versions.
- **Purpose versus component name.** `generate-certificates.sh` accepts only
  `platform|identity|app1|app2|help`, and the purpose (signing, web, client)
  follows the name. `acceptance/remote.sh` (`demo_credentials`) works around this
  for the renamed product by moving directories. Add the explicit component and
  purpose without changing that workaround in this item; note a possible
  simplification in the backlog. Validate the component name with the deploy ID
  rule (`common.ID`) so it cannot form an unexpected path. `dev/demo-credentials.sh`
  keeps its demo list; the organisation's component calls the script directly.
- **Stdin execution on targets.** The script also runs as the product user via
  `bash -s -- --root DIR ... < generate-certificates.sh` in the lab and on
  targets. Password and PFX paths are relative to `--root` and must not depend
  on the source checkout.
- **No silent skips.** `tests/test_certificates.py` uses `skipUnless(openssl)`.
  Item 43 requires a missing requirement to fail clearly. Treat OpenSSL as a
  required tool for these tests, at least in the lab's `03-unit` step, and do
  not add new tests that skip silently.
- **.NET verification.** Verify with the organisation's image that the app
  loads the PFX with its private key and the supplied password, as the app's
  UID, from a read-only mount, with the container's actual `HOME` (.NET may try
  to write key material; relates to item 36). Record this under pending real
  evidence; it cannot be verified in this repository.

### Tests and completion

Extend tests/test_certificates.py using the existing isolated fixtures and real
OpenSSL where available: opt-in export, default PEM behavior unchanged, target
component/output name independent of identity, PFX certificate/private-key
readability, password-file handling, repeat-run byte retention, permissions,
missing/partial inputs, incorrect password, corrupt/mismatched existing output,
symlink refusal, interrupted export and redacted diagnostics. Add focused
Secret-delivery coverage for binary PFX and the declared file mapping if existing
coverage does not already establish it; do not add application names to generic
platform assertions. Update the relevant dev/PKI instructions and harness tests
only where their invocations change. Coordinate test placement with item 43.

Run the applicable product and harness gates and inspect the end-to-end flow.
Provide a runnable dev verification for the external app (or a clearly scoped
PFX-loading container fixture) checking the exact mount and password consumption;
record actual runtime results separately from certificate/unit tests. The user
must verify their external Identity image, which is not available in this repo.
Done when one documented provisioning invocation places a valid, retained PFX
at the configured component path and the unchanged application can consume it
through existing Secrets, without manual copying or exposed passwords.

## 45. Production PKI from the certificate provisioning tool

Review baseline: [docs/REVIEW_GUIDE.md](docs/REVIEW_GUIDE.md). Apply its relevant
contracts and mandatory understandability review alongside this task message.

Status: planned; requested by the operator on 2026-10-19 and split into 45a,
45b and 45c the same day. Production usually issues certificates from the
organisation's own PKI in the same way as dev, with external certificates as a
rare override (item 44's precedence rules). Each part is a separate task with
its own verification; do them in order.

### Problem

`dev/generate-certificates.sh` is a demo tool: the CA is "Demo Development CA",
certificates last 365 days, the script is not in bundles, and README/ARCHITECTURE
state that organisations bring their own certificates. The lab runs it on PROD
only as demo provisioning (`demo_credentials` in `acceptance/remote.sh`).

### 45a. Configurable production CA (small; after item 44)

Status: done and lab-verified: six-scenario matrix `t6-*` CLEAN PASS on `b3f3cf1` (2026-10-19; Oracle Linux 9.8, rootless Podman 5.8.2, SELinux Enforcing, fapolicyd on PROD). The demo recipes in every
scenario create and reuse the CA through the shared `ensure_ca()` path with
default settings; explicit CA options are covered by product tests only.
Earlier status: implemented on main (2026-10-19).
Prefix options `--ca-subject`, `--ca-days` and `--cert-days` are checked before
writes. All modes share `ensure_ca()` in the stdin-compatible embedded tool;
existing CA/credentials remain authoritative when settings change. Five new
real-OpenSSL regressions cover settings/retention/invalid input and relative roots
across explicit signing and both demo recipes. The 16 existing certificate tests
and all five new tests have passed locally with OpenSSL 3.0.13. Python 3.6 and
OpenSSL 1.1.1 execution, real Duende/Podman/systemd, delivery (45b) and renewal
(45c) remain unverified or separate work; old lab runs are not evidence here.

Review follow-up (2026-10-19): explicit --ca-subject conflicting with a retained
CA is refused before new credentials, including repeated PFX calls and demo
modes. Omitted subject keeps reuse; explicit --ca-days reports that it affects
only new CAs. Partial-pair messages now distinguish backup restoration from
confirmed unused orphans after interrupted first issuance; no automatic deletion.
Independent review's green product/harness runs apply to the reviewed revision;
focused verification of this follow-up is recorded separately below.

Follow-up verification (2026-10-19): all 21 platform/demo certificate tests
passed together with real local OpenSSL after the final fixes. They cover
subject mismatch through stdin and the demo entry point, same-subject reuse,
omitted-subject reuse, CA-days notice, private-file retention and partial-pair
recovery messages. The documented Ruff lint/format commands, explicit DTZ007
check, scoped Pyright (zero errors/warnings), ShellCheck, bash syntax, diff
check and static Python 3.6 compatibility passed. Full product/harness suites
were not rerun for this follow-up; independent review's earlier green runs
are recorded under items 40/43. No lab, .NET, Python 3.6 or OpenSSL 1.1.1 run.

Understandability follow-up: check_retained_ca_subject owns the public DN
comparison and runs in the existing preflight before writes. ensure_ca repeats
the subject check before using a CA; provision/publish keep credential ownership
and no-clobber semantics. Mismatch fails without new credentials; retry with
the retained subject or without the option reuses existing material. The larger
embedded-tool/demo issuance consolidation is explicitly assigned to 45b.

Already true and to be kept: the CA lives in `<root>/PKI/private/`, and `--root`
differs per environment (`build/dev` in dev, `/var/lib/<product>` on targets), so
dev and production already have separate CAs. An existing complete CA is kept
and a partial one is refused. Demo component names select issued certificates
only (item 44), not the CA.

1. Make the CA subject and lifetime configurable. Today `/CN=Demo Development CA`
   and `-days 3650` are duplicated across provisioning modes; consolidate
   CA creation while preserving standalone/stdin execution. Keep the current
   values as the demo default.
2. Make the issued certificate lifetime configurable (currently hardcoded `-days 365`
   across provisioning modes).
3. Validate values before any file is written (subject syntax, positive integer
   days); invalid values fail without creating or changing files.
4. Tests in `tests/platform_tests/test_certificates.py` and
   `tests/demo_tests/test_certificates_demo.py` with real OpenSSL: the configured
   subject and lifetimes are used for a new CA and certificates; an existing CA
   is never modified or recreated when settings change; invalid values write
   nothing; existing invocations without settings behave as before.
5. Document where the CA key lives (mode 0600, `PKI/private/`), that it must be
   backed up and protected (items 3 and 37), and that new settings apply only to
   CAs created afterwards. Replacing an existing CA means reissuing every
   certificate and distributing the new CA; that is a separate operation and
   not part of 45a.

Keep the current stdin delivery; no deploy, bundle or lab-scenario changes.

### 45b. Provision credentials on the target

**Planned, high priority** (product owner, 2026-12-22). A new offline
installation should be able to create its own certificates and audit keys on
the target. An operator who retries an interrupted install or upgrades a
component must keep the installation's identity. Preserve item 106's one
command per role and the option to bring existing credentials.

**Reference case.** The supplier has already delivered
`platform/credentials/web/web.crt` and `web.key` for the public host.
The target needs an Identity signing PFX and the product's audit credentials.
Keep the supplied pair, check the hostname and provision the remaining inputs
locally. Also support a fresh installation with local issuance explicitly
selected. Neither case requires the operator to run development scripts,
transfer the issuer's private key or know the order of the helpers.

**How to start.** Read [the review guide](docs/REVIEW_GUIDE.md), items 44,
45a, 69 and 106, [PFX provisioning](docs/PFX-CREDENTIALS.md) and the
[production manual](docs/PRODUCTION-INSTALL.md). The code map below describes
`9237e3b`. Treat the syntax, module names and defaults below as proposals.
Record decisions alongside each subtask. Start with 45b.1.
Proceed with the independent certificate, packaging and
installation work even if the offline audit contract is still unavailable.
Keep renewal, expiry reporting and deliberate rotation in 45c.

**Decided by the product owner, 2026-12-24**

- 45b is built in two parts. Part 1 is the signing PFX and the audit key;
  part 2 is the locally issued HTTPS certificate, only after an explicit yes.
- Identity owns the audit key. The consumer gets only the SHA-256 of exactly
  the same bytes, as an environment variable in lowercase hexadecimal.
- The supplier delivers the PFX password in
  `<identity>/credentials/signing/pfx-password`; it is not made on the server.

**Part 1: built 2026-12-24.** Lab on `0582238`: normal, `--identity-only` and
`--whoami` CLEAN PASS. `--renamed-product` is NOT CLEAN: its product steps passed,
but fapolicyd denied one healthcheck ([96](#96-fapolicyd-ld_so-denials-from-subject-cache-slot-collisions-above-pid-subj_cache_size),
[results](acceptance/RESULTS.md)). On `8285da8`, the same product code, it and both
`--rpm-manual` profiles were CLEAN PASS. Contracts: the review guide's
rows "Signing PFX in install", "Lost generated files" and "Digest of an Identity
secret"; use: [signing PFX](docs/PFX-CREDENTIALS.md) and
[SHA-256 of an Identity secret](docs/COMPONENTS.md#sha-256-of-an-identity-secret).

- Syntax: `certificate: signing-pfx` beside `path`, and `@@sha256:<id>/<key>@@`
  in `ENVIRONMENT`. No new command, setting or state record. The tools RPM
  (`0.3.25`) only checks that `openssl` is installed.
- An independent review before the lab found gaps, fixed with regression tests:
  a lost key together with a lost installed YAML, other spellings of generated
  names, environment files that broke the digest, `validate` reading secrets,
  linked credential directories, and deliveries checked too late.
- A new signing certificate is self-signed and lasts 10 years: clients get the
  public key over HTTPS, and nothing renews it before 45c. An application that
  needs an issuer must be given a PFX.
- The digest is read from the installed Identity, so no digest file can
  disagree with the key.
- The demo uses both, and the audit check is part of the standard lab runs.
- An existing `config.yaml` keeps its own `SECRET_FILES` entry for an ID it
  already has, so a server that was set up before must be given the new
  declaration by hand. There is no customer installation.

Open: the offline product's own component IDs, paths and PFX password; that its
Identity accepts a self-signed certificate; and whether its two local scripts
do more. The lab does not cover a delivered PFX or PEM pair, the password on the
production medium, or Identity under the strict fapolicyd profile P2. Part 2
also moves the script's CA code into `deployment/` and removes its signing mode
and the lab's renamed-product workaround.

#### 45b.1 Record the inputs and choose the smallest configuration change

The offline copy has two local scripts outside this repository.
`dev/prepare-dev-credentials.sh` takes a host name and uses `build/dev`.
`dev/generate-audit-keys.sh` embeds Python, calls
`deployment.render.generate_secrets` and uses `hashlib.sha256`. Their full
behavior is unverified. Aim to replace both with shared code and component
declarations. Keep the existing offline workflow until parity is verified.
Avoid a general script runner or product-specific hooks in the tools RPM.

Record the following with examples using invented values. A list of paths
and a test vector suffice. No real passwords, keys or private scripts are
needed in this repository.

| Input | Confirm for the offline product | Work that can proceed now |
| --- | --- | --- |
| TLS and trust | Which clients need which public chain files, any client certificates and additional files prepared by the local script | Exercise a supplied pair and a locally issued pair with a renamed gateway and client |
| Identity | Actual component ID, PFX path, mount and how the application obtains its expected password | Use item 44's private password file and a fixture consuming only the PFX |
| Audit | Key owner and consumers, relative paths, exact input bytes including newline handling, digest encoding and output terminator, and whether either component can run alone | Test a renamed producer and consumer with synthetic data under 45b.4 |

Prefer extending existing `SECRET_FILES` entries in `config.defaults.yaml`.
For example, evaluate `certificate: tls` on a web directory,
`certificate: signing-pfx` on the single PFX path, and
`certificate: ca-chain` on a public trust directory. A plain `path` remains
an external input. Never infer permission to issue from a missing file.
Keep ordinary `generate: [password]` behavior. Check combinations with
`generate`, `component_file`, path ownership, duplicate destinations and
existing operator overrides. Reject ambiguity before writes.

**Done when** one non-demo example shows the owner, source, destination
and first consumer of each file in dev and on a target. Record the chosen
syntax and why, including how existing installations retain their settings.
Test invalid declarations and confirm validation has no side effects.

#### 45b.2 Share certificate code and deliver it offline

Extract the embedded Python in `dev/generate-certificates.sh` into a
testable module. Route demo and production issuance through the same
implementation. Keep demo identities, host names and passwords in the demo.
Preserve 45a's subject and lifetime checks. Document how standalone and
stdin delivery are retained or replaced.

Evaluate a shared `deployment/certificates.py` in the component RPMs with
`tools/runtime.py` coordinating the operation. Component releases already
carry `deployment/`. The tools RPM's `rpms.py:TOOLS_FILES` omits
`deployment.render` and its imports. If using the tools RPM for provisioning,
package and test the whole required import set and bump `tools/VERSION`
when its contents change. Choose one implementation and explain how mixed
release versions share the installation CA. Follow item 69's signing plan.

**Done when** the installed RPMs provide all required code, host dependencies
including OpenSSL are checked before use, and a renamed product works offline
without a checkout, extra package installs during provisioning, fapolicyd
exceptions or executing scripts from the delivery directory.

#### 45b.3 Provision TLS, signing PFX and public trust

- Separate dev (`build/dev`) from each target (`/var/lib/<product>/state`).
  Never fall back to dev paths or demo credentials on a target. For local
  issuance use the selected environment's `PKI/private/`, reuse a
  complete CA and refuse a partial one. Document how local issuance is
  selected and how the operator backs up and restores private material.
- Check the effective `PUBLIC_ORIGIN` host, certificate validity and key
  match. Preserve valid external credentials. For external TLS, use its
  actual public chain for clients, even if another CA issues signing keys.
  Never assume the local CA issued an imported certificate.
- Follow item 44's precedence for signing. Verify a supplied PFX, otherwise
  export a complete supplied PEM pair or issue locally when authorized.
  Use item 44's private `credentials/signing/pfx-password` file. Explain how
  to supply the application's expected password without an embedded default,
  a command-line secret or a new application setting.
  Expose only the declared PFX to the signing consumer. Keep the CA private
  key, PEM signing key and provisioning password out of its mount.
- Use private directories (0700) and files (0600), reject unsafe paths and
  never overwrite an existing key. Reject incomplete required pairs, mismatches,
  expired certificates and conflicts with a safe recovery message.

**Done when** real OpenSSL tests cover all three signing paths, wrong or
missing passwords, wrong host, an external chain, isolated roots and repeated
runs with byte-identical retained credentials. Test interruption during
issuance and safe retry or recovery from an incomplete pair.

#### 45b.4 Support the audit key and its SHA-256 digest

The working example assumes Identity owns the original key and Audit needs
only its digest. Confirm that direction in 45b.1 before mapping real files.
The existing [API secret registration](docs/COMPONENTS.md#api-secrets)
delivers identical bytes to both parties and the demo hashes in Identity.
Leave that contract unchanged. Do not give a digest-only consumer the key.

- Evaluate a narrow reference such as `sha256_of: issuer-key/value` to an
  explicitly shared, declared source. Never accept arbitrary filesystem
  reads or relax general cross-component secret restrictions. Reject unknown
  or unauthorized references, cycles and incompatible selections before writes.
- Reuse the owner's secret generation. Prefer deriving the digest during
  rendering if the consumer needs no persistent file. If it needs a file,
  publish it atomically and handle disagreement with retained state explicitly.
  Distinguish a missing derived value from a lost original key.
- Define ordering and behavior for dev, fresh install, consumer-only install,
  upgrades of either side, an omitted owner, interruption and uninstall.
  Preserve the owner key when removing a consumer. Check existing dependency
  and environment rules before introducing another dependency mechanism.

**Done when** tests compare exact bytes against an independent known input
and expected result, including whitespace and encoding, verify the raw key
never reaches the digest-only consumer, and exercise retry and a missing
owner. Keep any fixture encoding local to the test until the offline format
is confirmed. Report actual application compatibility separately.

#### 45b.5 Integrate with the existing commands

- Target the ordinary `dev/dev.sh up` path via `deployment/deploy.py:prepare`.
  Preserve dev overrides, database preflight, and the previous working dev
  state on failed checks. Keep `validate` read-only. It may check declared
  inputs and planned outputs without generating secrets.
- On a target the administrator installs RPMs and stages supplied files as
  today. Run provisioning as the runtime account without sudo, within
  `<product>` or `<product> --environment <name>`. Prefer no new operator
  command. Scope work to selected components and their required inputs.
- Trace `tools/runtime.py:install_component` from `init-config` through
  `move_credentials` and release installation. Use effective settings and
  check supplied files before generating anything for that component.
  Preserve incoming-file conflict checks. Keep provisioning a distinct step
  from validation. Let `render.check_file_sources` and selected-key checks
  recognize planned outputs without masking missing external inputs. Preserve
  the database preflight before generation. A dependent component may need
  the owner's output before its own first render. Do not assume all components
  have a config yet.
- Distinguish a genuinely new credential from a missing key on an established
  installation. Use existing installation and pending state where possible.
  If a key may have been lost, stop and explain how to restore it. A retry
  must reuse completed work and never log secrets.

**Done when** dev and production use the same rules, ordinary installs need
no helper sequence, and tests cover first use, a selected component, target
overrides, a blocked database preflight, missing retained keys, a conflict
with incoming files, restart after interruption and upgrade without rotation.

#### 45b.6 Verify the operator workflow and record evidence

Update the component guide, PFX instructions, production manual and review
contracts together. Show first use, supplied credentials, backup, recovery
and retry. Exercise the manual's actual commands in the offline OL9 lab
with SELinux Enforcing and both fapolicyd profiles. Replace script copying
in the lab with the installed implementation and remove the renamed-product
workaround in `demo_credentials` once covered.

**Done when** fresh and mixed-source installations pass, HTTPS is verified
from a consuming client, the signing consumer can open its PFX, the audit
fixture accepts the matching key and rejects a different one, and a retry,
reboot and upgrade preserve the intended credentials. Check that secrets
stay out of RPMs, logs and unrelated mounts. Report product tests, harness
tests, real lab runs, operator review and offline product verification
separately. Identify any unverified local behavior explicitly before closure.

### 45c. Renewal and expiry (medium; after item 39)

[108.6](#1086-review-lifecycle-and-operator-experience-independently) found that an
expired certificate had no remedy. Since 2026-12-30 the manual has a procedure by hand,
["Replace a certificate"](docs/PRODUCTION-INSTALL.md#replace-a-certificate). What remains
here: renewal of certificates issued on the server, a warning before expiry, and a check
of a new HTTPS certificate before the restart.

1. Renew issued certificates before expiry without silently replacing keys or
   the CA; define when renewal is allowed and how consumers (nginx, Identity,
   app clients) pick up the new certificate through the normal upgrade/restart
   path.
2. Report certificate expiry in `./deploy.sh status` (item 39).
3. Test expiry and renewal with short-lived fixtures, and verify on PROD in the
   lab. Plan it well before the first production certificates expire.

### Out of scope

An online CA, ACME, HSM integration, replacing an existing CA, and rotation of
database passwords (item 2).

Done when (all three parts): production installs can issue, retain, renew and
back up their certificates from a documented per-environment CA with the same
tool, external certificates still override it, and the lab verifies the flow on
PROD.

## 47. Refuse unsafe permissions on retained generated secrets

Review baseline: [docs/REVIEW_GUIDE.md](docs/REVIEW_GUIDE.md). Apply credential
retention and validation-before-side-effects; coordinate with item 37.

Status: planned; low-priority hardening. Found by the same 2026-10-19 scan at
`b3f3cf1`. Separate from encryption at rest and backup implementation.

### Finding and evidence

`deployment/render.py:generate_secrets` accepts an existing declared generated
file when it is regular and nonempty, then skips the private-mode creation path.
An isolated call retained a synthetic password with mode 0644 beneath a 0755
credential directory. New generated files already use 0600 and new credential
directories use 0700; this finding concerns retained/restored material only.

This is not proof of disclosure in the normal production layout: the service
home's 0700 blocks other local users. Exposure depends on the complete ancestor
permissions and becomes relevant when credentials are restored or staged under
more accessible directories. Do not report 0644 alone as demonstrated disclosure.

### Task and verification

1. Define and enforce an explicit permission/ownership policy for existing
   files declared with `generate`. At minimum refuse group/other access to
   retained generated secrets; specify accepted private modes and ownership.
   Assess ancestor access and document which checks apply to dev, standalone
   fixtures and production. Preserve bytes and valid existing credentials.
2. Fail with a safe, actionable message before install side effects; do not
   regenerate or rotate the secret, print its contents, or silently repair
   ownership. Keep declaration-only `validate` free of credential-content reads
   and host commands; document where permission checks occur in the lifecycle.
3. Add focused tests for safe reuse, 0644/group-readable retained files, the
   selected ownership policy and restored credential directories. Confirm
   refusal preserves bytes and performs no Podman/systemd calls. Include the
   existing-file branch after a competing create where relevant.
4. Keep public certificates and ordinary non-generated VOLUME_FILES outside a
   blanket private-secret policy. This item adds no backup engine or encryption
   dependency. Run focused product tests and the relevant existing checks.

## 48. Validate public hosts and proxy-header trust

Review baseline: [docs/REVIEW_GUIDE.md](docs/REVIEW_GUIDE.md). Preserve declarative
components, independent images, shared public settings, offline delivery and
credential-retention contracts; complete the understandability review.

Status: planned; medium severity, high implementation priority after item 46.
Found in the reverse-proxy security assessment of main at `593de60` on
2026-10-19. Static configuration/source evidence; no demonstrated authentication
bypass or end-to-end exploit. Must be addressed before wider production exposure.

### Finding

The sole server in `components/platform/manifests/20-proxy-config.yaml` has
`server_name _`, which does not reject unexpected Host headers. The shipped
Identity and Todo backend routes pass `$http_host` upstream. Identity's route
sets X-Forwarded-Proto and X-Forwarded-For, but does not clear/replace a supplied
X-Forwarded-Host. Nginx normally forwards other request headers unchanged.

`apps/identity/Program.cs` enables XForwardedHost and clears KnownNetworks and
KnownProxies without an allowed-host restriction. A supplied X-Forwarded-Host
can therefore influence the request host used by the demo middleware. IssuerUri
is pinned to PUBLIC_ORIGIN, but that alone is not proof that every generated URL
or redirect is safe. A private shared container network and absence of host
ports on backend pods do not establish that nginx is their only possible caller.
The organisation's external Identity image has not been inspected or tested.

### Task and verification

1. Derive the permitted public authority from the existing PUBLIC_ORIGIN model;
   reject unexpected Host values before proxying. Merely replacing `_` with a
   configured server_name does not reject requests handled by the default server.
   Define handling of ports, supported IP/IPv6 origins and missing/malformed Host
   without hardcoding demo names. Keep the loopback health probe functional with
   an intentional Host policy; do not add an unrestricted backend bypass.
2. Define the minimal forwarded-header contract for each hop. Clear or replace
   client-controlled X-Forwarded-Host, X-Forwarded-Proto, X-Forwarded-For and other
   forwarded metadata actually consumed by supported apps. Audit all shipped
   routes and the custom-route documentation. Preserve legitimate authentication
   headers, cookies and external-app compatibility.
3. Implement header rules in each relevant location or a shared include used
   there: nginx does not inherit server-level proxy_set_header directives when
   a location declares its own. Add a regression for this inheritance trap.
4. Align the demo Identity middleware with that contract: consume only required
   forwarded fields, restrict accepted hosts and avoid unrestricted proxy trust
   justified solely by private networking. Choose a rootless-compatible trust
   mechanism; do not hardcode transient pod IPs. Document external applications'
   responsibilities and the limits of a shared network/origin trust boundary.
5. Add focused config tests and actual nginx/backend lab probes using synthetic
   Host and forwarded-header values. Check legitimate OIDC discovery/login,
   callback and generated URL authorities; unexpected Host rejection; spoofed
   X-Forwarded-Host and client-IP handling; renamed product; and health checks.
   Verify the real app contract without claiming an unseen external image is
   covered. Current five proxy tests exercise rendering/startup, not this boundary.
6. Run relevant product/harness and static checks. Keep current TLS versions,
   read-only mounts, credential privacy and scoped component lifecycle unchanged.

References:
- [nginx request processing](https://nginx.org/en/docs/http/request_processing.html)
- [nginx proxy header handling and inheritance](https://nginx.org/en/docs/http/ngx_http_proxy_module.html#proxy_set_header)
- [ASP.NET Core forwarded headers and allowed hosts](https://learn.microsoft.com/en-us/aspnet/core/host-and-deploy/proxy-load-balancer?view=aspnetcore-8.0)

## 49. Define safe proxy logging for authentication and API requests

Review baseline: [docs/REVIEW_GUIDE.md](docs/REVIEW_GUIDE.md). Coordinate with
credential retention and item 37; this is logging protection, not backup work.

Status: planned; medium severity, after item 48. Identified by the 2026-10-19
reverse-proxy assessment at `593de60`. No actual credential leak was reproduced
in the product's nginx container; verify the deployed image/configuration first.

### Finding

Shipped Identity/auth routes disable access_log, which reduces normal-path
exposure. Other routes inherit the image's access-log configuration and have no
explicit safe log format. Nginx's standard combined access format includes the
request line and Referer. Its HTTP error-log context can include the request
line and upstream URL independently of access_log. An upstream failure during a
callback can therefore expose sensitive query parameters despite access_log off.
This does not establish that reusable tokens/passwords have actually leaked or
that logged authorization codes are redeemable without PKCE/client credentials.

### Task and verification

1. Inspect the actual supported stock nginx image's nginx -T output, access/error
   formats and stdout/stderr/journal routing. Reproduce with synthetic markers
   only: normal callback, upstream unavailable/timeout, malformed request and
   API query/Referer cases. Never put real codes, tokens or passwords in evidence.
2. Define useful access logging that excludes sensitive query/Referer fields by
   default, retaining safe path/status/timing information where appropriate.
   Keep the public proxy generic across arbitrary component routes.
3. Handle error logs separately: changing log_format or access_log does not
   sanitize error_log. Choose a practical policy supported by the pinned nginx
   version and delivery model; do not indiscriminately disable all error logging.
   If residual sensitive error context cannot be removed without losing required
   diagnostics, document it and bound log access, retention and export. Do not
   claim unconditional secret-free logs while that exposure remains.
4. Add actual nginx regression scenarios checking synthetic marker presence or
   absence against the chosen policy, including failure paths and inherited
   location configuration. Confirm safe diagnostics remain available. Run the
   relevant product/harness checks and document unexecuted runtime scenarios.

References:
- [nginx access-log formats](https://nginx.org/en/docs/http/ngx_http_log_module.html#log_format)
- [nginx development guide: HTTP error-log request context](https://nginx.org/en/docs/dev/development_guide.html)

## 50. Define configurable production proxy limits and security headers

Review baseline: [docs/REVIEW_GUIDE.md](docs/REVIEW_GUIDE.md). Preserve independent
external applications and keep product policy declarative. Coordinate container
user/capability/filesystem hardening with item 36 instead of duplicating it here.

Status: planned; lower-priority production hardening, alongside item 36. Found
in the 2026-10-19 assessment at `593de60`; exposure depends on the real bind
address and surrounding controls. The shipped default binds only 127.0.0.1.

### Scope and boundaries

- The shipped proxy has no configured limit_req or limit_conn policy. The demo
  Identity login has no implemented account lockout/throttling. This is not a
  finding about the organisation's external Identity image. Determine which
  controls that application already provides before duplicating them.
- The proxy has no common HSTS, Referrer-Policy or nosniff policy; the Todo
  backend sets nosniff itself, but the static frontends do not. Existing
  application/framework response headers still need runtime inspection.
- Retain the good defaults: TLS 1.2/1.3, 16k request-body limit, no implicit public
  backend ports, read-only route/config/TLS mounts and private TLS-key delivery.
  Absence of custom timeout directives does not mean nginx has no default timeouts.

### Task and verification

1. Define optional production request/connection limits, especially for login
   and token endpoints. Account for legitimate OIDC flows, clients sharing an IP,
   correct client-IP trust from item 48, and load-test/health traffic. Keep
   per-account brute-force defenses and lockout under the application's control;
   rate limiting alone is not an authentication security guarantee. Avoid a
   hardcoded Identity component/path dependency in generic deployment code.
2. Provide a documented compatible response-header baseline: nosniff and an
   appropriate Referrer-Policy; configurable HSTS for production HTTPS after
   trust/deployment validation. Do not force HSTS preload or includeSubDomains
   onto dev hosts or unrelated services. Evaluate CSP/frame protection per app;
   a blanket policy must not silently break OIDC frames, inline scripts or
   supported external applications. Check nginx header inheritance and error
   responses, not just the successful root page.
3. Add focused configuration tests and runnable lab checks for intended 429
   behavior, legitimate login/client traffic, spoof-resistant limiting, headers
   on representative success/error responses and unchanged health checks. Test
   renamed components and document defaults, overrides and ownership of each
   control. Real limits must be chosen from the product's exposure/load needs.
4. No new WAF, online service, custom proxy image or mandatory security framework
   is required. Run relevant product/harness/static checks and report actual
   nginx/.NET verification separately from template assertions.

## 51. Add an optional Grafana and Loki logging demo

Review baseline: [docs/REVIEW_GUIDE.md](docs/REVIEW_GUIDE.md). Preserve declarative
components, independent images, isolated offline bundles, credential retention,
scoped lifecycle and compatibility. Coordinate log privacy with items 37 and 49.

Status: planned; low priority, requested on 2026-10-19. Medium-sized demo
extension, not a prerequisite for core deployment, backup or DR. This task is
planning only; no Grafana/Loki integration or rootless collection is verified.

### First delivery

Add optional self-hosted Grafana OSS and Loki OSS, with a maintained collector
(for example Grafana Alloy), to demonstrate searchable PostgreSQL logs. Start
with errors and slow queries; make full statement logging an explicit diagnostic
choice. Keep ordinary deployment fully usable without the logging components.
Application-wide instrumentation, OIDC login, advanced dashboards, metrics and
traces are separate later scope, not prerequisites for this delivery. Item 52
is the planned metrics follow-up and reuses this Grafana instance.

### Task

1. First prove a minimal collection path from the actual rootless Podman setup:
   determine the log driver, journal/file locations, permissions and restart
   behavior. Compare service-user journal ingestion with a suitably scoped file
   path before choosing the collector configuration. Do not require a rootful
   daemon, expose a writable container-engine socket, or grant access to unrelated
   host/users' logs. Record any required narrowly scoped host preparation.
2. Use existing component/catalog/bundle declarations, stock version-pinned OSS
   images, persistent volumes and config/Secret delivery. Provision Loki as a
   Grafana data source and one useful saved view/dashboard automatically.
   Aim to leave generic deployment Python/Bash unchanged; justify any concrete
   platform gap rather than embedding Grafana/Loki names in deploy code.
3. Define PostgreSQL logging modes declaratively. Default to errors and a
   documented slow-query threshold; provide opt-in full statement logging for
   demo/troubleshooting. Explain that statement logging does not record result
   sets or guarantee an audit trail of every attempted statement. Preserve
   database data/passwords when changing logging settings.
4. Keep SQL text and parameter values out of Loki labels. Use bounded labels
   such as component/database, with SQL in log content or structured metadata.
   Avoid user IDs, request IDs and arbitrary query text as indexed stream labels.
   Document that SQL literals/bind values can disclose personal data or secrets;
   parameter-log suppression does not redact literals written into SQL text.
   Use synthetic data for examples and test evidence. Logging failures must not
   become a prerequisite for the application's database operations.
5. Configure Grafana authentication through existing private credential handling;
   do not enable anonymous public log access or use committed/default passwords.
   Keep Loki ingestion/query endpoints internal unless explicitly secured.
   Integrate the UI with the reverse-proxy contract from item 48; define the
   supported base path or host route and verify it in the browser. OIDC is not
   required in this first delivery.
6. Bound retention/disk use in both local source logs and Loki. Define rotation,
   collector checkpoints, persistence, behavior when Loki is unavailable and
   recovery after restart, plus scoped uninstall/data-retention behavior. Do not
   claim exactly-once/lossless delivery without evidence. Keep database volumes
   and unrelated component state untouched during cleanup.
7. Package all required images, configuration and any required plugins for
   offline installation; prefer built-in functionality without extra plugins.
   Select the OSS editions and record their licences/distribution requirements.
   Ensure operation does not require Grafana Cloud, online plugin downloads or
   update/usage-reporting connectivity. Do not add new host Python dependencies.

### Verification and delivery

Add appropriate product/config tests and runnable real Podman/systemd acceptance
checks: install without logging; enable it; emit synthetic error, slow and opt-in
full-SQL events; find them through Loki/Grafana with correct source labels; check
authentication; restart collector/Loki; verify persistence and bounded retention;
uninstall logging without touching application/database data. Verify the offline
bundle and rootless/SELinux/fapolicyd permissions rather than relying on a Docker
quickstart. Report template/unit, harness and real-runtime evidence separately.
Run relevant existing static checks and complete the understandability review.
Document setup, logging modes, resource requirements, privacy limits and the
optional nature of the demo. Do not introduce a general observability framework.

## 52. Add optional Prometheus metrics after the logging demo

Review baseline: [docs/REVIEW_GUIDE.md](docs/REVIEW_GUIDE.md). Preserve declarative
components, independent external images, offline delivery, scoped lifecycle and
rootless/SELinux/fapolicyd compatibility. Build on item 51's optional Grafana UI.

Status: planned; low priority, requested on 2026-10-19. Schedule immediately
following item 51 in the observability work, without blocking core deployment,
backup or DR. No exporter, application instrumentation or real metric collection
has been verified in this repository.

### Scope

Use Prometheus OSS for numeric time series, Loki for logs and the same Grafana
instance for visualization. Demonstrate CPU/memory per container and aggregated
by pod/component, plus backend HTTP request count/rate, duration and errors.
Provide an explicit extension path for GraphQL-specific operation/error metrics.
No Grafana Cloud or paid product is required; record licences for the selected
stock images and exporter. Distributed tracing and a general observability
framework are out of scope.

### Task

1. Prove a collection path on the supported rootless Podman/cgroup setup using a
   maintained Podman exporter (evaluate containers/prometheus-podman-exporter)
   or another narrow source. Verify actual CPU/memory availability, permissions,
   container identity and restart behavior before selecting the delivery model.
   Prefer collection without a container-engine socket where supported. A
   read-only bind mount of a Podman socket does not make its API read-only;
   assess the privileges of the actual interface. Do not enable a rootful daemon,
   privileged collector or access to other service accounts as a shortcut.
2. Add optional declarative Prometheus/exporter components and persistent storage
   using the existing bundle/config model. Reuse Grafana and provision the data
   source plus a small dashboard. Keep scrape/query endpoints internal or
   explicitly authenticated, bound retention/disk usage and support fully
   offline image/config delivery. Avoid new host Python dependencies or hardcoded
   component lists in generic deployment code; justify any needed host integration.
3. Display container CPU rate and memory bytes with stable pod/component labels.
   Define CPU percentage denominators, memory semantics and aggregation clearly;
   handle multiple containers and the infra container without double-counting.
   Do not sum percentages with incompatible denominators or show missing metrics
   as healthy zeroes. Document which measurements are unavailable on a host.
4. Export HTTP metrics from a representative backend using supported application
   instrumentation (for .NET, evaluate built-in HTTP meters/OpenTelemetry), or
   explicit proxy metrics if appropriate. Show requests per second, cumulative
   count, latency and HTTP error rates. Adding Prometheus alone does not
   instrument apps; document exactly what external images must expose and how
   scraping/authentication is configured. Avoid counting the same hop twice.
5. Distinguish HTTP requests to a GraphQL endpoint from GraphQL operation counts
   and execution errors. HTTP 200 does not imply GraphQL success; batching and
   subscriptions also need explicit counting semantics if supported. For detailed
   GraphQL metrics, document/instrument the actual framework or use a focused
   representative fixture; do not add an unrelated GraphQL API to the Todo demo.
   Bound any operation-name labels; never label metrics with raw queries,
   variables, user/request IDs, tokens or other unbounded/sensitive input.
6. Make instrumentation and collection optional. Missing telemetry must not
   prevent application startup, database operations or ordinary install/uninstall.
   Preserve existing data/credentials and item 51's log behavior. Document counter
   resets and sampling gaps; operational monitoring is not an exact billing or
   security-audit ledger.

### Verification and delivery

Add focused product/config tests and runnable lab checks: metrics-disabled
installation; enable collection; apply controlled CPU/memory load and locate the
correct container/pod series; emit synthetic requests and inspect counts/rates,
latency and error classifications; exercise GraphQL HTTP-200 execution errors
where that integration is implemented; restart apps/exporter/Prometheus and
verify identity, reset handling and persistence; uninstall metrics without
removing app data or breaking logging. Verify rootless permissions and actual
Podman/systemd/SELinux/fapolicyd behavior, not only dashboard JSON. Run relevant
harness/static checks, complete the understandability review and report unit,
harness and real-runtime evidence separately. Document integration steps,
resource cost and the remaining external-app instrumentation requirements.

## 53. Upgrade app1 with an actually changed application image

Review baseline: [docs/REVIEW_GUIDE.md](docs/REVIEW_GUIDE.md). Preserve isolated
offline bundles, independent images, credential retention, database safety and
scoped lifecycle.

Status: planned; requested on 2026-10-19. A focused extension of the existing
acceptance flow. After item 57, the app1 upgrade changes `components/app1/VERSION`
and reference SQL in an isolated checkout (`acceptance/seed_upgrade.py`), then
rebuilds its bundle using unchanged application images. Extend that builder and
its exact changed-file check when implementing this item. Help and Identity have
separate upgrade scenarios with changed content/code and rebuilt images; they
provide an existing pattern to reuse, but do not prove this app1 path.

### Task

1. Extend the existing app1 upgrade in both full acceptance scenarios (app1-first
   and app2-first), rather than adding another complete VM installation. In an
   isolated build checkout, make a small deterministic change to an observable
   app1 backend response, build a new image with a distinct release tag, update
   the relevant manifest image references and bump `components/app1/VERSION`.
   Do not overwrite published image tags or modify the operator's checkout.
2. Build and transfer only the app1 offline bundle and its required verification
   files to the already installed PROD host. Include the new image in the
   archive; do not preload it on PROD or transfer sibling bundles as a shortcut.
   Keep network image pulls disabled. Reuse the established help/Identity build
   helpers where that keeps the flow simple and avoids duplicate shell logic.
3. After installation, assert both the new backend response through the existing
   public route and the running backend's expected image ID. Bundle version and
   health alone are insufficient evidence that the new application is running.
4. Retain existing E2E and persistence assertions: previously created application
   data remains readable, config/credentials/certificates remain unchanged and
   app1 stays functional. Keep route/client declarations unchanged in this
   scenario, so platform, Identity, app2 and help must retain their running
   processes, versions, state, trust entries and shared network identity using
   the existing sibling checks. App1 itself is expected to restart.
5. Add focused harness regression coverage for the changed-image build/transfer
   wiring and assertions. Demonstrate that the checks reject an old backend
   response or wrong running image; avoid assertions that only repeat a new tag
   string. Update acceptance documentation and keep added build time modest.

### Verification and delivery

Run relevant acceptance-harness and static checks, then the real app1-first and
app2-first scenarios on supported rootless Podman/systemd with SELinux and
fapolicyd. Report harness results separately from real-runtime results; until
those lab runs pass, record the scenario as implemented but unverified. This
item covers a compatible application-image upgrade, not database schema
migration, zero-downtime deployment or automatic rollback. Complete the
understandability review of build, transfer, install and observable evidence.

## 54. Keep root release verification and trust off service-writable paths

Review baseline: [docs/REVIEW_GUIDE.md](docs/REVIEW_GUIDE.md). Apply the
signed-bundle, isolation and fapolicyd contracts to the operator's privileged
release steps; coordinate with items 38 and 46.

Status: implementation delivered on branch `feature/protected-releases`, based on
`a37f4e4`; implementation and local regressions delivered, merged to `main` with
item 64; six-scenario OL9 matrix CLEAN PASS on `5b8ab69`. Open: actual Python 3.6
and a non-baseline integrity strategy.
Coordinated with urgent item 64; not marked resolved. Found in the item 46 review on 2026-10-19. Analysis updated on
2026-10-22 against `07f8d56`: three local reproductions confirm gaps in release
verification/trust wiring. That analysis predates this implementation;
current-change real-host verification remains pending.

Implementation: shared `scripts/release.py` authenticates a protected snapshot,
strictly validates/extracts archives and publishes immutable root-owned releases
under `/opt/<product>/releases`, with protected provenance and exact live
size/SHA256 trust checks. README and the harness share this helper; independently
authenticated bootstrap, service-user config editing, scoped retirement after
health/e2e, resumable retirement cleanup and separate-UID lab probes are documented in
[latest results](acceptance/RESULTS.md). No old-layout migration
or global integrity-policy changes are included. Current dev/lab installations
may be discarded; after the first real customer installation, incompatible
changes require an explicit migration preserving customer data and credentials.
Initial local results (2026-10-22): 50 focused and
234 harness tests passed; isolated platform suite ran 403 tests with 399 passes,
three unchanged gpg-agent fixture failures and one unchanged `/proc/self/fd/0`
error. Static checks and understandability review passed; real OL9 matrix remains
required before resolution. The original analysis and task
below remain the review baseline, not claims of current runtime verification.

Review follow-up (2026-10-23): mandatory production signatures and pinned-key-only
publication; SELinux relabel-compatible device/inode/mtime bindings (ctime excluded);
explicit removal of obsolete service-writable release trust on disposable hosts;
cache-tolerant script inventory test; step-scoped sanitized diagnostics and
`publish-release` harness naming. Migration after the first customer is a future requirement,
not a compatibility framework to implement before the first customer installation.
Follow-up checks: 21 focused tests and 237 harness tests passed (also without
`-B`); isolated platform suite ran 410 tests, with 406 passes and the same three
gpg-agent fixture failures plus one `/proc/self/fd/0` error in this environment.
Scoped Ruff plus Bash/Pyright/Vermin checks passed; the full documented Ruff gate
was not green (correction below). See the dated verification report for
regression scope and understandability recheck. Current-change lab verification
remains pending.

Lint correction and probe hardening (2026-10-23): previous Ruff claims used a
limited rule selection/target version, not the documented full commands. Item 54
files now pass those lint/format settings; full lint still reports 12 findings in
three unchanged item 61 Secret test files. Full formatting passes (134 files).
The lab probe now forces tmp_t on one deployment file and verifies restoration;
the negative signature probe requires a typed gpgv rejection, never any generic
ReleaseError. Current-change lab coverage is still pending. The operator reports
410/410 platform and 237/237 harness passes at `7bb05dd`. Current follow-up
checks: 21 release and 239 harness tests passed; Pyright 0 errors/0 warnings and
Vermin Python 3.6 compatibility passed. Real OL9 verification remains pending.

First supplied real run (2026-10-23): `release54-20261023-055311-app1`
at `7bb05dd` passed component installation/health and the then-current release
safety probe, but was NOT CLEAN at `07-registry-offline`: fapolicyd denied the
unprivileged checksum reader access to extracted `scripts/release.py`. The data
fixture now checks the full inventory from compressed tar streams and extracts
only image data. Regression checks modified/unlisted/missing payload refusal
before Podman loading; current lab rerun and full matrix remain required. See
[the dated verification report](acceptance/RESULTS.md) for exact scope.

Coordination (2026-10-23): [item 64](#64-support-new-rootless-installations-outside-the-login-home)
requires an existing login user and product files under a separate root-owned
`/var/lib/<product>` anchor. Reconcile the final release path with that item;
preserve this item's protected publication/trust boundary and shared helper.
Do not assume product name equals user name or that the installation root is
also the registered user home.

### Problem

The README operator recipe unpacks a release as the service user into
`/var/lib/<product>/releases`, then runs privileged steps on that
service-writable tree: `sudo ... sha256sum -c checksums.sha256` and
`sudo fapolicyd-cli --file add "$release/deployment/"`. A compromised service
account can replace files between the checksum and the trust step (check/use
race), so root may trust content that was never verified. A race is not required:
the account can also change the package and its local checksum list before the
operator starts. Signing the original archive does not authenticate an existing,
service-writable extraction of it.

`prepare_release()` in `acceptance/remote.sh` verifies the incoming archive but
skips extraction when the release directory already exists. Root then reads
that directory's own `checksums.sha256` and registers all files in `deployment/`.
`sha256sum -c` does not reject additional files absent from the list. The current
`wait_trust` derives its expected file set from the live directory and checks
paths and record syntax, without comparing size/hash with authenticated content.

With fapolicyd `integrity = none`, the trust decision has no content-integrity
check. Files must therefore remain protected after enrollment as well as before
it. `sudoedit` of `config.yaml` currently targets root in the README despite the
config living in the service-owned data directory; use service-user authority.
These findings establish a broken verification/trust boundary, not proof of
direct root code execution.

### Analysis and local evidence (2026-10-22)

The actual `prepare_release` and `wait_trust` shell functions were exercised
with disposable files outside the checkout. Hashing, file enumeration and the
archive were real. The signature step was simulated by checking a fixed digest
of the original archive; fapolicyd enrollment/database output and sudo identity
changes were simulated. This tests binding to the authenticated input, not
OpenPGP, separate-UID enforcement or the real daemon.

| Reproduction | Observed result |
| --- | --- |
| Replace a package file and rewrite the extracted checksum list before invoking `prepare_release` | Exit 0; the changed file was passed to simulated trust enrollment while the original archive remained unchanged |
| Add `deployment/extra.py`, absent from both the original archive and its checksum list | Exit 0; the extra file was included in simulated trust enrollment |
| Supply a live trust record with the expected path but arbitrary size and a syntactically valid unrelated hash | `wait_trust` returned success |

Nine existing harness tests for trust waiting, release retry, README parity,
upgrade ordering and retention of old trust on failure passed. Those tests do
not cover the three gaps above. No new real Podman/systemd/SELinux/fapolicyd run
was performed for this analysis; item 46's successful lab matrix does not verify
item 54.

Another boundary to include: the harness's `prepare-host` action checks only
the archive checksum before extracting and running its script as root. Unlike
the README recipe, it does not call `gpgv` there. Require signature verification
before the first privileged execution of bundle code, not only later in
`prepare_release`. Review other archive consumers such as `unpack` and the
separate registry fixture according to whether they execute code or import data.

### Chosen direction and scope

Use a final root-owned release tree outside the service home, for example
`/opt/<product>/releases/<product>-<component>-<version>/`. The service user may
read/traverse it but must not modify files, add entries or replace any ancestor.
Config, credentials, installed metadata, import archives, Quadlets and Podman
storage remain service-owned under `/var/lib/<product>` and its runtime directory.

Root ownership of a `releases` directory under the service-owned home is not
enough: the service user can rename that directory entry and replace it because
it controls the parent. Check the entire trusted anchor chain. A protected
verification copy alone is also insufficient if trust or execution still uses
a different, service-writable final copy. Do not recursively chown an existing
service-owned release tree as the repair mechanism.

The existing production code already separates these paths: `common.ROOT`
locates release inputs, `catalog.component_paths` locates persistent output,
and `install_components` stages under `XDG_RUNTIME_DIR`. The wrapper uses
`python3 -B`. This suggests limited deploy-engine changes, but read-only release
operation must be tested for init-config, validate, install, retry, upgrade and
uninstall, including `component_file` inputs and standalone fixtures. Dev
`prepare` deliberately writes source build output and keeps its existing role.

Prefer one small shared release helper used by the operator recipe and the
acceptance harness. It should own staging, verification, publication and trust
ordering explicitly. Keep the existing deploy lifecycle and pending-operation
model; a second generic transaction framework is unnecessary. Existing
dev/lab installations may currently be discarded: no migration, old-layout
aliases or compatibility layer is required before the first real customer installation. Normal repeated operations and data retention still apply.

### Task

1. Trace every root operation on release and data paths in the README recipe,
   `acceptance/remote.sh` and any helper, and classify which paths the service
   user can write or replace.
2. Implement the protected final layout above, with service-readable files and
   no service write permission through modes or ACLs. Validate product/component
   identifiers, version and all ancestor directories before privileged writes.
   Keep private persistent state out of the release and out of fapolicyd trust.
3. Stage the archive in a fresh protected area, then verify that exact snapshot
   against a separately provisioned trusted keyring. Do not verify one pathname
   and later extract a replaceable copy. Verify the signature before unpacking
   or executing archive-provided setup code. Document how the release helper
   itself is initially obtained and authenticated; an unverified helper cannot
   establish its own trust. Preserve item 46's fapolicyd lesson: opening a new
   untrusted Python helper file can fail before enrollment. Keep bootstrap
   execution compatible with the actual OL9 policy and Python 3.6.
4. Validate archive members before extraction: expected single top directory,
   relative confined paths, no duplicate/ambiguous destinations, symbolic or hard
   links, devices, FIFOs or other special files. Reject unsafe names and metadata;
   establish explicit ownership/modes rather than accepting service-writable or
   privileged modes from the tar. Extract into a new empty protected directory,
   never over an existing release. Validate descriptor identity against the
   requested product/component/version and require an exact authenticated file
   inventory, including refusal of unlisted extra files.
5. Publish the complete verified tree at its final path before enrolling that
   path. Publication must not overwrite an existing release or expose a partial
   extraction. Retain protected provenance sufficient to distinguish the exact
   authenticated archive and file set. A repeated call for the same content may
   resume trust setup; the same product/component/version with different content
   must fail. Refuse unexpected existing ownership/content rather than silently
   repairing it. Define behavior for concurrent publication and interrupted
   staging/publication/trust updates; preserve a previously usable release.
6. Trust only the verified `deployment/` inventory. Update `wait_trust` to compare
   expected paths, sizes and hashes with the authenticated inventory, not a
   service-controlled directory listing. Preserve bounded polling, scoped trust
   files, duplicate-add diagnostics and explicit failures. Confirm OL9 handling
   of initial/intermediate/final symlinks and special files; the helper's own
   checks and protected paths must make safety independent of CLI traversal
   behavior.
7. Document the integrity policy explicitly. `size` is not protection against
   deliberate same-size replacement. `sha256` is additional content verification,
   not a substitute for verifying the bytes before enrollment or protecting the
   final release. Decide whether the protected layout supports the existing
   `none` baseline or requires `sha256`; test any stronger setting with startup,
   upgrades and `wait_trust`. Do not silently change global host policy. Warn or
   refuse settings incompatible with the documented design.
8. Use `sudoedit -u "$product_name"` consistently for service-owned config,
   including the README's missing-config-key recovery instructions. Run deploy
   and ordinary data operations as the service user. Keep root release retirement
   scoped to validated protected paths; update old-release deletion, trust removal,
   final host removal and all harness release-path assumptions. Retain old trust
   and release files until install, health and required application checks pass;
   preserve sibling releases, trust and persistent data.
9. Add regressions for the three reproductions, signature failure before host
   setup, archive/link/special-file rejection, protected ancestors and final
   ownership/modes, immutable-version conflicts, exact live trust records and
   interrupted/repeated operations. Verify the production lifecycle against a
   service-readable but nonwritable release. Include renamed products and the
   platform/help-only scenario without assuming app1 is present.
10. Add separate-UID malicious OL9 lab probes: attempt replacement before/after
    verification and after enrollment, addition of unlisted files, ancestor
    replacement and symlink insertion. Require protected writes to fail, no
    unauthenticated trust enrollment and no execution of substituted package
    content through the tested file-based launch path. Do not generalize this to
    a claim that a service user cannot execute arbitrary code at all. Record
    exact package versions, SELinux/fapolicyd settings and outside-target state;
    handle expected negative-probe audit evidence explicitly without broadly
    suppressing unrelated denials. Run the full six-scenario acceptance matrix.

### Sources and remaining host questions

- [Upstream fapolicyd integrity documentation](https://github.com/linux-application-whitelisting/fapolicyd/blob/main/README.md):
  size checking is intended for accidental overwrites; SHA256 compares content
  with the stored digest. Neither authenticates an attacker-controlled initial
  enrollment.
- [fapolicyd release notes](https://github.com/linux-application-whitelisting/fapolicyd/releases):
  version 1.4.5 explicitly mentions reporting skipped symlinks. Do not assume all
  symlinks are followed; test the installed OL9 build and path positions above.
- [GNU tar security guidance](https://www.gnu.org/software/tar/manual/html_section/Security.html):
  use a new empty extraction directory protected from untrusted modification.

Understandability review: the authoritative input should be the authenticated
archive snapshot; the protected published release is its durable representation.
The shared helper decides and performs privileged release/trust work, while deploy
owns service-user configuration and lifecycle state. On success, publish, enroll,
wait and deploy in that order. After failure, discard incomplete private staging
or resume an already verified identical release; never reinterpret a writable
directory as verified just because it exists. Validate this flow in tests and
document the remaining real-host assumptions before declaring completion.

### Done when

No root verification, trust or config-edit step operates on a path the service
user can replace. Authenticated content, the complete published file set and
live trust records agree, and the service user cannot change the final release
or its ancestors. Bootstrap signature verification, failure/retry behavior and
retirement are covered by the shared helper and consistent operator instructions.
Regressions and malicious lab probes pass with SELinux Enforcing and fapolicyd;
normal install, retry, upgrade and uninstall preserve credentials, data and
sibling isolation in the six-scenario matrix. Update the review guide and record
current-change lab evidence before marking this item resolved.

## 55. Add an explicit component-scoped dev reset

Review baseline: [docs/REVIEW_GUIDE.md](docs/REVIEW_GUIDE.md). Preserve database
safety, declarative component names, scoped lifecycle, credential retention and
offline/rootless operation. Coordinate recovery documentation with item 3.

Status: planned; requested on 2026-10-20 after a real dev startup was refused
because `sts-db-data` existed while its database password file was missing.
Manual removal of that disposable volume allowed startup. The reset command
below is proposed functionality, not implemented behavior.

Scope update 2026-10-22: the operator also requests one simple way to delete all
Secrets and volumes of the dev installation. Add the explicit whole-dev mode
below alongside the component mode; no reset command exists yet.

### Why

An existing database volume may contain valuable data. Generating a replacement
password file does not change the database's initialized password. Consequently,
ordinary `dev/dev.sh up` must continue to refuse a missing-password/existing-volume
combination, with recovery guidance; it must never silently delete or reinitialize
the database. For disposable dev installations, provide an explicit alternative
to manually discovering containers, volumes and retained credential copies.

### Proposed command and task

```sh
./dev/dev.sh reset sts --delete-data
```

1. Require a catalog component ID and `--delete-data`; `sts` is an example, not
   a special case. Limit the command to a source checkout's dev installation and
   current rootless user. Do not operate on production state or require `apps/`,
   network access, sudo or new host Python dependencies.
2. Resolve the selected component's actual resources from effective declarations
   and the last rendered dev state. Show what will be stopped/deleted, explicitly
   warn that database data is lost and require confirmation before destruction.
   Refuse unknown components, ambiguous ownership, shared/external volumes and
   unsafe paths before destructive actions. Do not infer ownership solely from
   a component-name prefix or accept arbitrary volume/path deletion arguments.
3. Stop/remove only the selected component's containers/pods, then remove its
   exclusively owned dev data volumes, including the database and relevant
   retained Secret/import copies. Define the cleanup set explicitly so a later
   prepare cannot reuse stale rendered credentials accidentally. Preserve
   operator config, source manifests, external credential files, TLS/signing
   certificates and CA material. Retain valid generated source passwords by
   default; allow the normal generation path when a password is absent and its
   database volume has actually been removed. Never print secret contents.
4. Keep siblings, their data/credentials, shared network and shared owners intact.
   Do not run aggregate `kube down` on `build/install.yaml` as a component reset.
   Report resources still in use or other inspection/deletion failures without
   forced removal of unrelated containers. Make partial cleanup safely repeatable;
   inspection failure is not evidence that a resource is absent.
5. Reset performs cleanup only and explains how to start again with the existing
   `./dev/dev.sh up`. Document that this existing startup command applies the
   whole dev catalog; reset itself must not restart siblings. Keep normal `up`
   and `down` data-retention behavior unchanged.

### Whole-dev reset: all development Secrets and volumes

Also implement:

```sh
./dev/dev.sh reset --all --delete-data
```

This is an explicit fresh start of this checkout's dev installation, including
new passwords. The component mode above keeps its narrower retention contract;
its preservation of generated passwords/certificates is not the contract of
`--all`. Make the distinction clear in help, preview, confirmation and docs.

- Require `--all` and `--delete-data`; reject a component combined with `--all`.
  Show a read-only plan with exact owned pods, volumes, Podman Secrets and local
  credential paths, never their contents. Require explicit confirmation that all
  listed dev database contents and dev credentials will be lost. Cancel/no input
  must leave everything unchanged.
- Stop/remove all pods and containers of this dev product, then remove all their
  exclusively owned declared dev volumes, including database, import and
  Secret-backed copies where present. Remove matching Podman Secret objects too,
  so startup cannot consume a stale retained value. Never use global prune,
  `podman volume rm --all`, `podman secret rm --all` or ownership inferred only
  from a name prefix. Refuse resources still used by unrelated containers.
- Remove local dev Secret source files under `build/dev/`, including generated
  passwords/session keys and local dev TLS/signing/PFX credentials. Include the
  dev-only CA/private material under `build/dev/PKI` when present. Preserve source
  manifests, config defaults, global/component dev overrides, application files
  and unrelated non-secret input files. Do not simply delete the entire `build/`
  directory: it may contain manually supplied component files and other outputs.
- Do not delete or follow Secret sources outside the managed dev tree. Report
  those external inputs as retained and explain that any desired replacement is
  an explicit operator action. Preserve production state, root/source PKI,
  external organisation certificates, original images and the shared network.
  A secret copied into the managed dev tree is disposable in this mode, even if
  originally provided by the operator; list it clearly before confirmation.
- Invalidate/rebuild the affected generated dev config, rendered YAML and import
  artifacts so no secret survives in an old generated output that can be replayed
  accidentally. Keep the last successful resource inventory or a cleanup record
  until cleanup completes; it must support a retry after partial deletion.
  Coordinate with the retained state needed by component reset instead of adding
  separate competing ownership models.
- Resolve ownership from effective declarations and the last rendered dev state,
  covering removed/renamed components where the old inventory identifies them.
  Refuse ambiguous or external ownership before deletion. Reset must not depend
  on reading Secret contents, generating replacement secrets or passing ordinary
  startup's missing-password/existing-volume guard; that is exactly the broken
  state it must help clean up. Validate paths and symlinks without following them
  outside the dev tree.
- Cleanup is safely repeatable: absent owned resources are acceptable, inspection
  errors are not absence, and deletion failure stops success reporting while
  preserving enough inventory to resume. Preflight the full plan before mutation.
- Reset itself does not start apps or generate credentials. Explain the next steps:
  generated `generate:` sources are recreated by normal prepare/up; externally
  supplied Secrets/PFX/password inputs must be reprovisioned first. The shipped
  demo can use `./dev/demo-credentials.sh` before `./dev/dev.sh up`, but generic
  products must not implicitly invoke demo provisioning. Confirm that full reset
  followed by provisioning/start produces a new database with matching new
  client/server passwords and recomposed `SECRET_TEMPLATES` values.

### Verification and delivery

Add focused platform tests with arbitrary component IDs and no `apps/`: explicit
flag/confirmation requirements, invalid/shared resource refusal before deletion,
correct scoped commands, valid retained password preservation, missing-password
recovery, partial-failure retry and unchanged siblings/certificates/config. Add a
runnable real Podman check that reproduces the missing-password guard, resets a
disposable component, starts again and verifies database initialization and
sibling data/process retention across reset. Keep unit/harness and actual runtime
evidence separate. Document the command, irreversible data loss and the backup
recovery alternative; complete the understandability review of resource ownership
and deletion order. For `--all`, add positive and negative coverage for the complete cleanup set,
new generated passwords after reinitialization, dev certificate/CA disposal,
preserved external credentials/non-secret files/config/images/other products,
confirmation/cancellation, stale Secret copies, invalid startup state and partial
cleanup retry. Provide a focused real Podman fresh-start scenario using synthetic
resources and no private organisation image. No new general recovery framework
is required.

## 57. Add portable references to bundled component files

Review baseline: [docs/REVIEW_GUIDE.md](docs/REVIEW_GUIDE.md). Preserve isolated
offline bundles, authoritative production config, scoped file access, credential
retention, read-only validation and Python 3.6 compatibility. High-priority
follow-up to item 56; a separate feature, not an implicit part of its merge rules.

Status: done. Implemented on 2026-10-21; real Podman/systemd/SELinux/fapolicyd
verification passed in lab matrix `t10` at `cda22e7`
([latest results](acceptance/RESULTS.md)). `component_file` resolves public inputs in the selected component/release,
with shared validation/materialization, logical retained config and existing
private-source guards. The app1 demo and isolated SQL upgrade/failure-retry
acceptance checks are implemented. See [verification and understandability
review](acceptance/RESULTS.md) for actual results and lab evidence.
The review notes below describe the baseline and implementation requirements.

Review follow-up (2026-10-21): the demo seed runs each SQL file with
`--single-transaction`, so a failed file rolls back entirely while completed files
stay committed; the real failure/retry probe now requires the failing file's
earlier row to be absent. The `sts` README example uses a relative dev path under
`build/dev/sts/` instead of a machine-specific path in a tracked file, and the docs
recommend an explicit file list or history table for real migrations instead of
executing every imported file.

The operator clarification in item 56 applies: no transition from pre-feature
installations is required. Test upgrades between releases of the new model.

### Problem and intended behavior

An SQL source under `components/<id>/files/` currently needs a dev path such as
`../../../components/<id>/files/permissions/9000_CreateUsers.sql`, resolved from
`build/dev/<id>/`. Production resolves ordinary relative paths from the persistent
component config directory instead; the file lives under an unpacked release.
Operators must hand-edit production release paths, which can become stale after
an upgrade or relocation. The same logical declaration should select the current
component's shipped file in both source dev and an unpacked offline bundle.

### Task

1. Define and document a small explicit source syntax for referencing a path
   under the selected component's `files/`. Choose the exact syntax during
   implementation; examples in the task are conceptual, not supported settings.
   Support non-generated sources in `VOLUME_FILES` and `SECRET_FILES` using a
   shared resolver, with their existing type/size rules. Do not introduce general
   shell/environment expansion, templating of arbitrary paths or app-specific SQL
   logic. Never execute referenced files as part of resolving them.
2. Resolve the reference against `components/<id>/files/` in the active source
   checkout or selected unpacked bundle. Carry that explicit context through
   config, validation and materialization; do not infer it from the caller's cwd,
   require `apps/`, use sibling release directories or depend on original build
   paths. Preserve ordinary relative, absolute and tilde path semantics.
3. Keep logical references in initialized persistent config instead of converting
   them to a versioned release's absolute paths. Later installs with that retained
   config must read files from the selected new bundle, including changed SQL,
   without rewriting operator config. Missing files must fail clearly; never
   fall back silently to an old release or source checkout. A newly published
   default still must not overwrite an existing authoritative config.
4. Reject absolute/traversing component-file references and symlink escapes,
   cross-component access and unsupported file types. Component-file sources are
   immutable inputs, never generation targets: refuse `generate` for this source
   kind before writes. Avoid exposing secret values in errors. Real secret inputs
   should remain external/generated credentials; do not commit or bundle passwords
   just because the file-reference mechanism can deliver a Secret.
5. Keep file delivery through the existing Secret/import-archive/PVC mechanisms,
   including init-container consumers and existing retention/uninstall behavior.
   Do not bind-mount build-machine paths into production containers. Confirm that
   current-release content actually reaches imported volumes after upgrade rather
   than merely asserting archive paths. Document existing stale/unlisted-file
   behavior and dev-seed inclusion explicitly; no automatic prod seeding toggle
   or new SQL runner is part of this task.
6. Document source/default config examples and relocated offline install/upgrade
   commands, including how it combines with item 56. Update relevant contracts,
   diagram text and tests only where affected; no general file-routing framework.

### Review additions (2026-10-21)

Code facts and decisions from the review; they refine the task above.

- **Current code.** `render.resolve_path(value, base_dir)` resolves relative paths
  from `build/dev/<id>/` in dev and the persistent config directory in production;
  the release is `common.ROOT`. It is used by `render.load_file_group`,
  `render.check_file_sources`, `render.secret_keys`,
  `deploy.database_password_path` and `bundle.generated_secret_guard` (which reads
  `entry["path"]` directly). All must use one shared resolver for the new kind.
  `file_group_sources` validates entry shape. VOLUME_FILES archives are written
  under `HOME/files` at install; Podman imports them at every start, overwriting
  matching files and keeping unlisted ones (README).
- **Recommended syntax.** A separate key, not a path prefix, so it cannot be
  mistaken for an ordinary relative path and `path` semantics stay unchanged:

  ```yaml
  VOLUME_FILES:
    app1-seed:
    - component_file: sql/010-reference.sql
  ```

  An entry has exactly one of `path` or `component_file`; `generate` with
  `component_file` is refused before writes. Confirm or justify another choice.
- **Selected release.** The base is `common.ROOT/components/<current component>/files/`:
  the source checkout in dev, the unpacked bundle running `./deploy.sh` in production,
  for validate and install alike. No release path is stored in config. Refuse the
  reference when there is no component context (standalone fixtures), and as a
  database password source or any generated credential.
- **Bundle guard and Secret delivery.** `bundle.generated_secret_guard()` currently
  excludes all declared `SECRET_FILES` sources from bundles, even without
  `generate`. Merely using the new resolver there would therefore reject an
  intentional bundled source. Define `component_file` in `SECRET_FILES` as an
  explicit declaration of shipped, non-secret content delivered through a Secret;
  it does not make the bundle a safe place for credentials. Permit this source
  kind without weakening the guard for ordinary private paths, generated files,
  credential directories or aliases. Test both successful archive inclusion and
  continued refusal when a file is also protected by a private declaration.
- **Recursive source checks.** If a component-file reference selects a directory,
  inspect all descendants, not only its root. `write_file_archives()` currently
  uses `dereference=True`, so an unchecked nested symlink could copy data outside
  the component. Reject symlinks and unsupported special files throughout the
  selected tree before generation or archive writes, using the same checks for
  validate and materialization. Cover a deeply nested escaping link, a symlinked
  ancestor and a special file without reading its contents. Preserve existing
  ordinary `path` semantics; apply the new confinement rules to `component_file`.
- **Dev selection versus bundle contents.** `bundle.py` copies the whole component
  `files/` tree. Consequently `files/sql-dev/900-dev-sample.sql` is included in the
  production bundle, even though production config does not select it for
  delivery or execution. Document and test that distinction; only harmless demo
  content belongs there. Excluding `config.dev.yaml` does not exclude files it
  references under `files/`, and these items add no selective packaging mechanism.
- **Sensitive dev-only seed data stays outside `files/`.** Because every file under
  `files/` ships, dev seed content that must not reach production (test users,
  test passwords, personal or customer-like data) belongs outside the component's
  `files/`, referenced with an ordinary `path` from `config.dev.yaml` (relative
  to `build/dev/<id>/` as today, or a local credential path). For the
  organisation's `sts` migration init container, the shipped migrations use
  `component_file` while such dev seeds use `path`. Document this rule with that
  example in README/docs/COMPONENTS.md, and add a test showing that a dev-only
  `path` source is neither packaged nor needed by production validate/install.
  Secret test passwords still belong in `credentials/`, never in tracked files.
- **Stale files.** Because Podman keeps unlisted files in an imported volume, a file
  removed from a later release still exists there. The demo makes every SQL file
  idempotent; document the limitation for the organisation's own migrations. No
  migration framework.
- **Demo usage (app1).** `components/app1/files/sql/010-reference.sql` creates a
  marker table (for example `demo_seed(name text primary key, value text)`) and
  upserts `reference` with a value identifying the release content;
  `files/sql-dev/900-dev-sample.sql` upserts `dev-sample`. `config.defaults.yaml`
  maps only the reference file to `VOLUME_FILES.app1-seed`; the item 56
  `config.dev.yaml` repeats it and adds the dev file (whole-map replacement). A new
  init container `seed-database`, after `prepare-database`, uses the already
  bundled `localhost/demo-postgres` image (official postgres with `psql`), mounts
  the PVC read-only and the existing database password Secret, and runs an
  explicit sorted list of `*.sql` files with `ON_ERROR_STOP`. The password goes
  from the mounted file into `PGPASSWORD` inside the container and is never
  printed. No new image or app rebuild; todo data, probes and app2 unchanged;
  update demo inventory counts intentionally.
- **SQL failure and retry.** The app1 pod already declares init-container type
  `always`; seeding must tolerate restart and repeated installation. Add a focused
  runnable Podman check that fails a SQL step after an earlier step succeeds,
  verifies startup is not reported as successful, then retries with corrected
  input and verifies no lost Todo data or duplicate seed rows. Add harness
  regressions for false success and report actual runtime execution separately.
  `ON_ERROR_STOP` stops processing but does not roll back earlier committed
  statements: use idempotent demo SQL and explain its transaction boundaries,
  without promising automatic migration rollback or adding a migration engine.
- **Acceptance.** DEV after dev-up: `demo_seed` has `reference` and `dev-sample`
  (query in the app1 postgres container, print only these rows). PROD after
  install: `reference` present, `dev-sample` absent. App1 upgrade in both app1-first
  and app2-first: build the new bundle with a changed reference value in an
  isolated build checkout (as the help/Identity builders do, never the operator's
  checkout). The `upgrade-bundle` step in `acceptance/remote.sh` currently requires
  that only `components/app1/VERSION` changed; require exactly VERSION plus that
  SQL file. After upgrade `reference` has the new value, the existing
  `persistent_state` check proves unchanged config, todo data stays readable and
  sibling checks pass. Coordinate with item 53, which changes the same step. The
  renamed `shop` scenario must carry component files and references and assert
  the same rows. Harness regressions reject the old value after upgrade, a
  `dev-sample` row on PROD and a missing `reference` row.
- **Additional tests.** Refuse absolute, `..`, empty, symlinked file or `files/`
  directory, cross-component, `path` plus `component_file`, `generate`, database
  password use and missing component context; SECRET_FILES use keeps key/size rules
  without printing values; the bundle guard handles entries without `path`; a
  relocated unpacked bundle with the source checkout removed resolves the same
  declaration; init-config keeps the logical reference and a newer bundle with
  changed bytes and unchanged config delivers the new bytes.

### Verification and delivery

Use renamed/minimal components without `apps/` to test identical declarations in
source dev and an unpacked relocated bundle with the original checkout removed.
Exercise config initialization, read-only validation, materialization and a new
bundle version with changed file bytes while persistent config is unchanged.
Cover missing sources, path/symlink escapes, generation refusal, ordinary paths,
Secret redaction and preservation of credentials, config and sibling state.
Add runnable real Podman acceptance coverage that reads an imported SQL/marker
file in an init-container before and after the selected-component upgrade. No
actual organisation SQL, passwords or Duende image is needed for the generic
fixture. Run relevant platform/isolation, harness and static checks; distinguish
these from real lab results. Complete the understandability review of reference
resolution, config persistence and release selection.

## 59. Standardise Quadlet placeholder syntax

Status: implemented with local product/harness regression checks (2026-10-23).
`@@UNIT_NAME@@` / `@@PRODUCT_NAME@@` use the existing single-pass parser with
an internal-only resolver; both templates are checked before host queries,
generation or writes, including standalone and equal-version `newer-only`.
[Verification and understandability review](acceptance/RESULTS.md).
Real Podman/systemd verification passed in the 2026-10-24 six-scenario matrix;
see [run provenance and limits](acceptance/RESULTS.md).
The original analysis and task follow.

### Analysis and decision

The Quadlet templates currently use `{name}` and `{product}`, while the YAML,
ConfigMap and Secret templates use `@@...@@`. The Quadlet spelling is a project
convention implemented by two literal replacements in `deploy.quadlet_text()`;
it is not syntax required by Podman or systemd. There is no technical need for
two placeholder spellings. Literal replacement also leaves misspelled markers
in the output without reporting the template error.

Standardise Quadlet on `@@UNIT_NAME@@` and `@@PRODUCT_NAME@@`. Keep the distinct
sources and rendering rules: these are internally calculated unit/product names,
not user configuration keys. Sharing marker syntax does not mean exposing the
YAML config or Secret resolvers to Quadlet, or changing YAML type preservation.

### Implementation brief for the AI agent

Read [AGENTS.md](AGENTS.md) and [the review guide](docs/REVIEW_GUIDE.md), then trace
both component and standalone flows before editing. Inspect:

- `quadlet/template.kube` and `quadlet/template.network`;
- `deployment/deploy.py`: `quadlet_text()`, `check_shared_network()`,
  `write_component_units_and_imports()` and `install_standalone()`;
- `deployment/common.py`, `deployment/catalog.py` and `deployment/validation.py`
  for template paths, authoritative names and read-only validation;
- `deployment/templates.py` and `deployment/render.py` for existing token parsing
  and the deliberately different config/Secret/YAML rendering contracts;
- the Quadlet fixtures in `tests/helpers/`, plus relevant validation, deployment,
  renamed-product, retry and bundle tests in `tests/platform_tests/`.

Implement the following contract:

1. Change the shipped `.kube` template to use these values, preserving its other
   directives:

   ```ini
   [Unit]
   Description=@@UNIT_NAME@@

   [Kube]
   Yaml=@@UNIT_NAME@@.yaml
   Network=@@PRODUCT_NAME@@.network
   ```

   The `.network` template becomes:

   ```ini
   [Network]
   NetworkName=@@PRODUCT_NAME@@
   ```

2. Resolve only these two names from explicit internal arguments. Product name
   comes from the existing catalog contract (`product:` in the source/compiled
   descriptor); unit name uses the existing component naming contract. Standalone
   fixtures retain `common.STANDALONE_PRODUCT`. Do not derive names from demo
   component IDs, environment variables, arbitrary config values or secrets.
   Do not introduce `UNIT_NAME` / `PRODUCT_NAME` as configurable settings.

3. Render text in one nonrecursive pass, supporting inline and repeated tokens.
   Reject unknown names, malformed `@@...@@` syntax and unresolved markers with
   a useful template-path/token diagnostic. Explicitly reject the obsolete
   `{name}` and `{product}` markers rather than silently accepting a mixed
   template. Preserve unrelated literal braces, shell `${...}` expressions and
   systemd `%` specifiers; do not ban every brace expression. Errors must not dump
   whole templates or configuration/Secret contents. Do not require every allowed
   marker to occur in every template.

4. Use the same pure rendering/validation logic for read-only `deploy validate`
   and install. Check both required templates for the selected operation during
   early preflight, including standalone mode, before image import, generated
   credentials, unit writes or host commands. Trace the existing ordering:
   validating `.kube` only in `write_component_units_and_imports()` is too late.
   Keep validation side-effect free and avoid a second parser with different
   acceptance rules. Respect component isolation and existing lifecycle checks.

5. Preserve generated unit/network names, YAML references, permissions, service
   directives and shared-network comparison/retry behavior. For equivalent valid
   template content, rendering must produce the same bytes as before. Renamed
   products and standalone fixtures must work without special demo assumptions.
   New source templates and the renderer must travel together in offline bundles.

6. Update affected test fixtures, comments, docstrings and current documentation.
   Explain that the marker syntax is shared but the allowed values depend on the
   template context. Historical backlog descriptions may remain historical.
   Existing installations can be discarded: no migration, dual-syntax fallback
   or compatibility aliases are required. Normal retry and retained-data contracts
   still apply to installations made with the new code.

Keep this small. Reuse a suitable existing tokenizer/substitution helper with a
Quadlet-specific resolver if that keeps the code clearer; do not reuse a resolver
that grants arbitrary config or Secret access. Do not add Jinja, another external
dependency, a generic template framework or unrelated deployment refactoring.
Retain Python 3.6 and offline operation. Do not change YAML typed substitution,
ConfigMap inline composition or Secret template policies.

### Verification and acceptance criteria

Add focused regression coverage for:

- Both templates, repeated/inline tokens and exact expected rendered output.
- A renamed product with a distinct component ID: the full unit name is used
  once, while the shared network uses only the product name; also standalone.
- Unknown, malformed and obsolete markers, config/Secret references being refused,
  and unrelated braces/shell expressions/systemd specifiers being preserved.
  Config values must not override the two internally supplied names.
- Identical rejection through read-only validation and install, with assertions
  that invalid templates cause no host commands or installation mutations.
- Repeated install/shared-network comparisons and sibling resource preservation.
- Current templates and renderer in an unpacked relocated offline bundle, using
  a minimal/renamed fixture without `apps/` or access to the original checkout.

Run the relevant platform, isolation and acceptance-harness checks using existing
repository conventions, plus `git diff --check`. Reuse existing bundle/retry tests
where they already prove the contract instead of duplicating the implementation
in tests. If real Podman/systemd verification is performed, report it separately
from unit/harness results; otherwise state that gap explicitly. Historical lab
results are not evidence for this change.

Complete an understandability review: a reader should be able to trace where the
two values originate, which tokens are allowed, when validation runs, what can
have changed when an error occurs, and why retry still works. Delivery is complete
when the templates, shared validation, fixtures and current documentation agree,
the relevant checks pass, and any runtime verification gaps are recorded.

## 60. Rename the CLI wrapper to deploy.sh

Status: implemented with local product and harness regression checks (2026-10-24).
`./deploy.sh` is the sole current wrapper in source, bundles, callers, usage and
current documentation; no old-name alias is shipped. Based on item 59 commit
`6c9a461`, on branch `fix/60-deploy-sh`.
[Verification and understandability review](acceptance/RESULTS.md).
Real Podman/systemd verification passed in the 2026-10-24 six-scenario matrix;
see [run provenance and limits](acceptance/RESULTS.md).
The original rename brief follows.

### Analysis and implementation brief

The current `deploy` is a small Bash wrapper: it changes to its own directory and
executes `python3 -B -m deployment`, forwarding all arguments. Renaming the wrapper
is straightforward; the work is making every caller and delivered bundle agree.
The suffix is a usability/naming decision, not a change of interpreter or CLI
behavior.

Read [AGENTS.md](AGENTS.md) and [the review guide](docs/REVIEW_GUIDE.md). Implement
this as a focused rename:

1. Rename the root executable `deploy` to `deploy.sh`, preserving its executable
   bit, Bash shebang, directory handling, argument forwarding and exit behavior.
   Keep the Python package `deployment` and its modules, including `deploy.py`,
   named as they are. Subcommands and arguments remain the same.
2. Find all executable-path references, including shell/Python callers, bundle
   file lists, checksums, executable permissions, host-preparation/trust handling,
   dev tooling, acceptance scripts, CI and test fixtures. Update active references
   to the new filename. Inspect each match; do not globally replace the word
   `deploy`, Python identifiers or conceptual uses of deployment terminology.
3. Update current README/docs, help and error messages, command examples and
   instructions emitted by scripts. Update active instructions in planned backlog
   items (including item 59) where they refer to the executable. Preserve historical
   verification reports and pinned historical fixtures as historical evidence.
4. New bundles must include executable `deploy.sh`, with checksum/trust handling
   matching the new path. Verify that an unpacked, relocated offline bundle works
   without its source checkout. Keep Python 3.6 and the existing offline dependency
   contract; no new runtime dependencies or installation steps are needed.
5. Existing installations can be discarded. Make `deploy.sh` the sole current
   entry point; no `deploy` alias, compatibility wrapper or migration is required.
   Preserve ordinary install, retry and retained-data behavior in new installations.

### Verification and completion

Adapt existing wrapper, bundle and acceptance-harness tests. Cover invocation from
another working directory, argument forwarding and exit status, executable mode,
help/validation and a relocated bundle using the new path. Exercise relevant
existing lifecycle tests through the renamed wrapper instead of adding duplicate
business-logic tests. Include a minimal/renamed product fixture without `apps/`
where appropriate, so verification is not limited to the demo checkout.

Search for remaining old executable references and explain intentional historical
matches. Run relevant platform/isolation and harness checks, documentation/link
checks and `git diff --check`. Report exact results and any real Podman/systemd
verification gap separately. Complete the understandability check by tracing the
public command through the wrapper to Python in both source and bundle, including
an error exit. Done means the source, release contents, callers, help, tests and
current documentation all agree on `./deploy.sh`.

## 62. Reject misplaced container fields in manifest validation

Status: implemented with local product regression coverage (2026-10-22).
Shared `render.pod_specs` rejects nineteen container-only fields directly under
Pod `spec`; validate, prepare, install and bundle building use the guard with
source-file context, including equal-version `newer-only` repeat installs after
review follow-up. Exact scope, checks and limitations:
[latest results](acceptance/RESULTS.md).
This closes the confirmed structural validation gap, distinct from item 61's
completed runtime verification. The original finding and task follow.

### Finding and reproduction

The operator placed `env` beside `initContainers` under a Pod's `spec`, instead
of inside the selected init-container object:

```yaml
spec:
  initContainers:
  - name: migration
    image: localhost/probe:1
    imagePullPolicy: Never
  containers:
  - name: main
    image: localhost/probe:1
    imagePullPolicy: Never
  env:                         # Wrong: belongs to a container, not Pod spec.
  - name: APP_CONNECTIONSTRING
    valueFrom:
      secretKeyRef:
        name: worker-settings
        key: connection
```

This is syntactically valid YAML, but `spec.env` is not a valid Pod field.
The operator observed empty/missing init environment variables. After correcting
the indentation, inspect showed the expected environment; the remaining migration
failure is separate and is not diagnosed by this finding.

A read-only synthetic reproduction at `7063f57` confirmed that
`render.effective_documents()` accepts the wrong structure above with a declared
`worker-settings` Secret template. `check_pod_specs()` checks selected supported
properties, but does not reject this misplaced field. Recursive reference scanning
can still count its Secret reference as used; a successful reference check is not
proof that the field belongs to a container or will be consumed by Podman.

### Implementation brief for the AI agent

Read [AGENTS.md](AGENTS.md), [the review guide](docs/REVIEW_GUIDE.md) and item 61.
Trace `render.effective_documents()`, `check_pod_specs()`, `pod_specs()`,
`containers()` and `references()` in `deployment/render.py`, then
`deploy.validate_component()` and its callers in `deployment/validation.py` and
`deployment/deploy.py`. Inspect bundle manifest validation too.

- Add structural validation that rejects misplaced container fields. At minimum,
  reject `env`, `envFrom`, `command`, `args`, `image`, `imagePullPolicy` and
  `volumeMounts` directly under Pod `spec`, with regression coverage for the
  operator's `spec.env` case. Assess other common misplaced fields and document
  the exact enforced scope; do not call a small guard complete schema validation.
- Put the check in the shared declaration-validation path used by validate,
  prepare and install, before credential generation, output writes or host
  commands. Reuse the same check for bundle building where applicable; do not
  add a validate-only rule or a late install-only check.
- Report the source manifest and field path, and explain the correct location.
  For example: `pod.yaml: spec.env is not allowed here; place env under
  spec.containers[] or spec.initContainers[]`. Do not print field values,
  passwords, connection strings or whole YAML documents. Carry source context
  explicitly where needed instead of relying on a generic filename in errors.
- Reject the error rather than silently moving fields into a container: a Pod
  may have several ordinary/init containers, so the intended recipient is unknown.
  Preserve valid `env` on each individual container and support both ordinary YAML
  sequence indentation styles. The problem is object structure, not an exact
  number of spaces or where the sequence dash is aligned.
- Keep Python 3.6, offline operation and supported Podman annotations/fields.
  Choose a small maintainable structural guard unless broader schema validation
  has a clear justified scope. Do not require a Kubernetes cluster, network schema
  downloads or a new mandatory external CLI. Do not apply a recursive keyword ban:
  ConfigMap `data`, Secret key maps and annotation values may legitimately contain
  words such as `env`, `image` or `command`.
- Review existing schema/shape checks before extending them. Avoid duplicate
  allowlists or independent validation engines. A broader strict field allowlist
  must be tied to documented supported structures and must not accidentally reject
  otherwise supported manifests. Do not expand supported resource kinds or add
  unrelated lifecycle/Secret behavior while addressing this gap.

### Regression coverage and completion

Use synthetic renamed/minimal components without `apps/`. Prove that misplaced
`spec.env` is rejected even when its Secret and key exist and the reference would
otherwise pass. Cover the other guarded fields, correct placement in ordinary and
init containers, multiple Secret-based env entries in the same init container,
and valid arbitrary keys in ConfigMaps/Secrets/annotations.

Exercise the public validate command and prepare/install paths, including an
unpacked relocated component bundle with retained production config. Assert that
refusal preserves config, credentials, existing rendered output and sibling state,
reads no credential contents during validate, and causes no Podman/systemd call.
Adapt relevant existing tests rather than building another harness. Cover bundle
build refusal before image operations if the shared check applies there.

Run relevant product tests, `python3 -B tests/run.py platform --isolate`, acceptance
harness tests if changed, and appropriate static checks plus `git diff --check`.
Report environment-blocked checks and real runtime verification separately.
Complete an understandability review of source context -> structural check ->
semantic checks -> materialization, including the error path before side effects.
Update current validation documentation and this item's status with the actual
scope and evidence. Success means this concrete YAML mistake fails clearly at
validation; it does not establish the cause of the remaining private Grate failure.

## 63. Parameterise image versions with build-time variables

Status: **implemented and lab-verified** on branch
`claude/backlog-63-image-variables`: the full matrix plus status-retry and
host-setup are CLEAN PASS on `d111718` (`c63b-*`,
[results](acceptance/RESULTS.md)). The resolver is `render.load_manifest`: it takes the
component and the product root from the manifest's place
(`<root>/components/<id>/manifests/`), so a release builder that points
`bundle.ROOT` at another checkout resolves that checkout's files. The
collision with a setting is checked against the manifest's own component;
`validate` reads every catalog component. The lab's `healthy` step checks
that every app container runs the image its installed YAML names, and the
help and identity upgrades check the image tagged with the new `VERSION`.
[Contract](docs/COMPONENTS.md#image-versions-configimagesyaml).

### Need and decisions

The developer changes the Artifactory address and shared image versions in one
place, and manifests say explicitly where they are used:

```yaml
# config/images.yaml
REGISTRY: artifactory.example.test/docker
POSTGRES_VER: '17.11'
NGINX_VER: '1.28-alpine'
```

```yaml
image: '@@REGISTRY@@/postgres:@@POSTGRES_VER@@'
```

Decisions already taken (operator 2026-10-22, product owner 2026-10-27):
one shared variables file `config/images.yaml`; placeholders only in container
image references, resolved at bundle build and in dev; a built-in
`@@COMPONENT_VERSION@@` for images that follow their component's release;
production receives fixed literal references; a variable may hold the
registry host and path, not only a tag; variables are optional per image and
plain literal references keep working; the spelling is `@@NAME@@`.

Decided in this revision (product owner, 2026-11-03):

- **No equal-version image guard.** Today every install renders again, only a
  downgrade is refused (`deploy.check_not_downgrade`), and the protected
  publication refuses a different archive for an existing release version
  ("immutable release version conflict", `scripts/release.py`, regression test
  in `tests/platform_tests/test_release.py`). The RPM plan (item 69, decision
  4) keeps one content per version as well. The risk the old plan addressed
  (an equal-version install silently keeping the old image) no longer exists.
  Therefore: no image list in the compiled descriptor or installed metadata,
  no handling of metadata without it, and the rule is documented instead: a
  release with other images that is delivered again gets a new component
  `VERSION`.
- **Bundle manifests are written from the resolved documents** with the
  existing YAML tools (`yaml.safe_dump_all`, `sort_keys=False`); comments in the
  bundle copy are not preserved. No operator reads them, and one write path is
  simpler than text substitution. Source manifests stay untouched; other field
  values and existing placeholders are kept semantically.
- **No unused-variable warning.** An unknown variable is an error; a defined
  but unused one is harmless.
- **Build-side registry use is out of scope**: Containerfile `FROM` lines and
  NuGet/npm/pip sources (the earlier open question) are a separate decision.

### Contract

- `config/images.yaml` is the only new file. Optional: absent means no
  variables, which is fine when no manifest uses one. A flat mapping of
  public, nonempty strings; names match `^[A-Z][A-Z0-9_]*$`; duplicate keys
  are refused (the existing duplicate-key loader behind `render.load_yaml`). A value YAML reads as
  another type (`17.11` is a number) is refused with "quote it". Never shipped
  in a bundle, never merged into component, dev or production config.
- `@@COMPONENT_VERSION@@` is built in and reserved: the owning component's
  `components/<id>/VERSION`, so the resolver needs the component explicitly.
- Placeholders are allowed only in the `image` field of `containers` and
  `initContainers`, anywhere in the string and several times
  (`@@REGISTRY@@/library/nginx:@@NGINX_VER@@`; quote a value that starts with
  `@`). No expressions, defaults, nesting, recursion or environment overrides;
  no automatic registry prefix. Literal and templated references may be mixed
  in one Pod.
- Several registries are ordinary variables (product owner, 2026-11-06): an
  image can come from either of two or more Artifactory instances, and each
  reference names its own. Changing one address changes only the images that
  use that variable:

  ```yaml
  # config/images.yaml
  ARTIFACTORY_1: artifactory1.example.test/docker
  ARTIFACTORY_2: artifactory2.example.test:8443/docker-remote
  ```

  ```yaml
  image: '@@ARTIFACTORY_1@@/postgres:@@POSTGRES_VER@@'
  image: '@@ARTIFACTORY_2@@/team/backend:1.4.0'
  ```
- An `image` placeholder is looked up only in `config/images.yaml` and
  `COMPONENT_VERSION`; never in `config/dev.yaml`, component settings or the
  production `config.yaml`.
- Placeholders elsewhere keep today's meaning and checks (settings, secrets,
  ConfigMap text, ENVIRONMENT, MOUNTS); nothing legal today is newly refused.
  Two added refusals keep the sources apart: an image variable name used as
  `@@NAME@@` outside an `image` field of a source manifest, and a name that is
  both an image variable and a top-level key of a catalog component's
  `config.defaults.yaml` or a reserved or derived name (the reserved
  configuration names in `docs/COMPONENTS.md`, `PUBLIC_HOSTNAME`,
  `CLIENT_ID`, `CLIENT_BASE_PATH`, `COMPONENT_VERSION`). Only catalog components are checked.
- The resolved reference is validated: no `@@` left, no whitespace, no URL
  scheme (`https://` gets "give only host and path"), registry host with an
  optional port. Errors name the manifest file, Pod, container and variable
  and the next step; they never print config or secret values.

### Implementation

1. One small resolver next to `render.load_yaml_all`: it takes the parsed
   documents, the variables and the component, resolves the `image` fields of
   `render.pod_specs`/`render.containers`, applies the checks above and
   returns new documents. The variables are read once from
   `<root>/config/images.yaml` (absent: none).
2. Every reader of component manifests resolves before anything else
   interprets them: `bundle.manifest_images` (and so `dev/pull-images.sh` and
   `dev/build-images.sh`), `bundle.build_release`, and
   `render.effective_documents` before `render.replace` (and so source
   `validate`, `validation.validate_catalog`, `deploy.validate_component`, dev
   `prepare` and `dev/dev.sh up`). A release has no variables file and no
   placeholders left, so the same call is a no-op there; a leftover placeholder
   fails, and `render.find_images` keeps refusing `@@` in a release.
3. `bundle.build_release` writes each release manifest from the resolved
   documents (instead of `copytree`) before checksums, and computes
   `images.txt` from those same documents, so the image list and the shipped
   manifests cannot differ. `config/images.yaml` is not copied.
4. Install, upgrade, health and the RPM tools need no change: they read
   release manifests with literal images.
5. Demo adoption (all forms exercised): help and identity
   `@@COMPONENT_VERSION@@`; todo backend and frontend shared variables (app1
   and app2 use the same images at different component versions); PostgreSQL
   `POSTGRES_VER` in identity, app1 and app2; two registry variables with
   different values: platform nginx
   `@@REGISTRY@@/library/nginx:@@NGINX_VER@@` (demo `REGISTRY: docker.io`) and
   the locally built todo images `@@LOCAL_REGISTRY@@/demo-todo-backend:...`
   (demo `LOCAL_REGISTRY: localhost`); app3's whoami images stay literal. Check that `dev/build-images.sh`'s
   `localhost/demo-postgres` mapping and its builds work on resolved names.
6. Harness: the help and identity upgrade builders in `acceptance/remote.sh`
   (`HELP_BUILD`) set only `VERSION` (plus content and markers) and build the
   image tagged with it; remove their manifest tag editing.
   `acceptance/seed_upgrade.py` bumps app1's `VERSION` and its image stays
   unchanged. `acceptance/renamed_product.py` carries `config/images.yaml`
   (Git-tracked) and works with the renamed component IDs.
7. Documentation: an "Image versions" section in `docs/COMPONENTS.md`; README
   (change an image: edit `config/images.yaml`, `dev/pull-images.sh`,
   `dev/dev.sh up`; a redelivered release needs a new `VERSION`); a review
   guide contract row "Image references" (build time only, literal in the
   release, publication refuses a changed archive for a version).

### Tests

Product/unit tests (generic fixtures; expected images written out, never
computed with the resolver):

- several variables in one reference, including a registry with port and
  repository path; one version variable used by several components; regular
  and init containers; `COMPONENT_VERSION` from the right component;
- two registry variables in one product: changing one changes exactly the
  images that use it, not those of the other registry or literal ones;
- literal references alone and mixed with templated ones;
- missing file (with and without placeholders), unknown name, duplicate key,
  non-string value, invalid resolved reference (scheme, whitespace, leftover
  `@@`);
- no fallback: a name defined only in `config/dev.yaml`, component defaults or
  production config is refused in an `image` field;
- existing placeholders outside `image` still work; an image variable outside
  an `image` field and a colliding name are refused as specified;
- `manifest_images` (pull and demo build), dev output, the bundle's manifests
  and `images.txt` agree; source manifests unchanged byte for byte;
- an isolated bundle validates and installs after the source checkout and
  `config/images.yaml` are removed;
- existing re-render on equal version, downgrade refusal and publication
  conflict tests still pass unchanged.

Harness tests: the upgrade builders no longer edit manifests; identity and
help images carry the new `VERSION`; the seed upgrade keeps the todo image;
the renamed product includes the variables file.

Real lab: the current matrix (`--whoami`, normal, `--first-app app2`,
`--identity-only`, `--help-only`, `--platform-help-only`,
`--renamed-product`) plus `--status-retry` and `--host-setup`, with a check
that the expected image runs (`podman inspect` of the running container)
after install and after the help and identity upgrades. Text in YAML is not
runtime evidence. Report product, harness and real Podman/systemd results
separately.

### Done when

- Changing a value in `config/images.yaml` (or a `VERSION` for
  `COMPONENT_VERSION` images) changes the pulled, bundled, installed and
  running image with no manifest edit; changing one registry variable
  changes every image that uses it, and no image of another registry and no
  literal one.
- The developer with prebuilt images edits `config/images.yaml`, runs
  `dev/pull-images.sh` and `dev/dev.sh up`; certificate provisioning stays
  the existing separate step.
- Releases contain only literal references; production config never contains
  image values.

Out of scope: new commands, override files, migration, automatic version
bumps, a templating framework, registry login and credentials, building the
organisation's images, Containerfile `FROM`, package sources.
