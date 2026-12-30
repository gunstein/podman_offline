# Production installation

For administrators and installers with limited Linux experience. Every
ordinary task is here, in the order you do it, and the commands are short
enough to type from a printed copy. Design explanations are in the
[README](../README.md).

## Who does what

| Role | Account | Does |
| --- | --- | --- |
| Administrator | your own account, with `sudo` | installs the tools once, then every delivery, credentials included |
| Runtime user | the product's login account, **without** `sudo` | runs the product's one command, `myproduct` |

One person may hold both accounts. Switch between them by logging in (step 5),
never with `su` or `sudo -u`. Messages may also name the **system**,
**security** or **account administrator**: your organisation's people for the
operating system, for SELinux and fapolicyd, and for login accounts. Often
that is the administrator.

## The example used in this manual

Replace these example values with your own wherever they appear. Nothing else
in the commands changes, except where a step says so.

| Example | Meaning |
| --- | --- |
| `myproduct` | the product name the supplier gave you |
| `produser` | the runtime user's login account |
| `server1.example.org` | the name users type in the browser; the web certificate is for this name |
| `192.0.2.10` | the server's IP address |
| `8443` | the HTTPS port |
| `/dev/sdb1` | the delivery medium (USB stick or DVD); step 1 shows how to find it |
| `/mnt` | where a delivery on a medium is; for a copied delivery see step 1 |

## The short version

An installation or an upgrade when nothing unusual happens. The first time, read
the steps themselves too. On a new server, first do what "Before you begin" says.

| Step | Where, who | Type | Right when |
| --- | --- | --- | --- |
| 1 | server, administrator | `mkdir -m 700 "$HOME/delivery"` | it prints nothing |
| 1 | laptop | `scp -r from-supplier admin@server1.example.org:delivery/` | every file reaches `100%`, no error |
| 1 | server, administrator | `cd "$HOME/delivery/from-supplier"`, then `ls` | the RPM files are listed |
| 2, **new server only** | same place | `sudo dnf --disablerepo='*' install ./myproduct-tools.rpm` | `Complete!` |
| 3 | same place | `sudo myproduct-admin .` | `PASS: myproduct-admin completed` |
| 5 and 7 | server, runtime user | `myproduct` | `PASS: myproduct completed` |
| 7 | server, administrator | the deletion at the end of step 7 | the copy is gone |

- **From a medium:** in step 1 mount it instead, in steps 2 and 3 use the lines with
  `/mnt`, and unmount it in step 4. There is no copy to delete.
- **With an environment file:** step 6, and in step 7
  `myproduct --environment prod1` instead of `myproduct`.
- **If it asks something:** step 2, 3 or 7 shows the question and the answer.
- **If step 3 prints a `WARNING:` about the HTTPS port or disk space:** check it before
  step 7, also when the last line is `PASS`. See "If a command stops".
- **If the last line is another one:** stop, and read "If a command stops".

## Before you begin

On a new server, do "Prepare a new server" below first: step 2 cannot install the
tools before some of the OS packages are there. After that the administrator's
preflight (step 3) checks the server and the runtime user, and names what is missing
and who fixes it. A check that needs a missing package waits until it is installed;
repeat step 3 then.

- **Server:** Oracle Linux 9 with SELinux `Enforcing`, and `firewalld` and
  `fapolicyd` running.
- **OS packages**, installed as "Prepare a new server" below shows:
  `python3`, `python3-pyyaml`, `podman`, `fapolicyd`, `rpm-plugin-fapolicyd`,
  `firewalld`, `policycoreutils`, `policycoreutils-python-utils`,
  `libselinux-utils`, `shadow-utils`, `shadow-utils-subid`, `acl`,
  `util-linux`, `openssl` and `sudo`. Nothing is downloaded during installation.
- **fapolicyd setting:** `subj_cache_size = 16381` or more. A new server normally
  has `4099`; "Prepare a new server" below shows how to change it. This is
  the size of fapolicyd's cache of running processes; if it is too small,
  fapolicyd can deny Podman when a service starts. It changes no rule. fapolicyd 1.4.5 can still do so at this size.
  Version 2.0.1 has added protection; it may be used but is not required.
- **DNS:** the file `/etc/resolv.conf`. It is there when a DNS server is set in the
  server's network settings. Without it no component can start. A site without a DNS
  server uses an empty file.
- **Runtime user:** an ordinary login account (UID 1000 or higher, but not
  61184 to 65535, a login
  shell), with no `sudo` rights and not a member of `wheel`, `adm` or
  `systemd-journal`. Create it with your organisation's normal procedure; its
  user knows how to log in (password or SSH key).
- **Someone with `sudo`** for every delivery. The runtime user never installs
  packages.
- **The delivery** from the supplier, on a medium or copied to the server.
  A delivery with RPM files holds:
  - exactly one `myproduct-tools.rpm` (the commands), the newest the supplier
    has,
  - one `myproduct-<component>-<version>-<build>-<version>-<build>.noarch.rpm`
    per component that this server needs (not necessarily every component of
    the product); `<build>` is the supplier's build number of that version, and
    in a prerelease version the second `-` is written `~`, for example
    `myproduct-app1-1.3.0-rc.2-7-1.3.0~rc.2-7.noarch.rpm`,
  - if the supplier made one for this server, an **environment file**, for
    example `prod1.yaml`: which components this server runs and a few of
    their settings for this server (step 6),
  - the credentials (certificates, keys, passwords), in folders named
    `<component>/credentials/...`, for example
    `platform/credentials/web/web.crt` and `platform/credentials/web/web.key`.
    The supplier tells you which files each component needs; you do not
    rename or move them.
    Some keys are not delivered: step 7 makes them on this server the first
    time and keeps them from then on.

  The delivery holds the files and folders themselves, no links, and nothing
  from an earlier delivery.

  A delivery of **credentials only** holds only those credential folders. It
  is for components whose RPM files step 3 has already installed on this
  server, also when the runtime user's step 7 then stopped because
  credentials are missing; it installs and repairs nothing.

**Security in phase 1:** the RPMs are not signed yet. Whoever can change a
delivery can run code on the server as administrator. Accept only a delivery
that stayed in trusted hands all the way from the supplier, the copy on the
server included. If your organisation requires signed packages on this server
(`localpkg_gpgcheck=1` in `/etc/dnf/dnf.conf`), step 2 stops, but step 3 would
install these unsigned packages anyway: do not begin until the security
administrator has accepted that exception for the whole installation. Do not
change the server's settings.

### Worksheet

Get these values before you start, and write them on the printed page:

| Value | Ask | Write here |
| --- | --- | --- |
| Your administrator account on the server | system administrator | |
| Where OS packages come from: an internal repository, or installation media | system administrator | |
| Runtime user's account, and how its user logs in | account administrator | |
| The server's IP address | network administrator | |
| DNS server, or "none" | network administrator | |
| Public name and HTTPS port; users' computers must find the name | network administrator | |
| Certificate and key for the public name are in the delivery | supplier | |
| `subj_cache_size` and the unsigned packages are accepted | security administrator | |

### Prepare a new server

**Server, administrator.** Do these in order. If your organisation has already
installed the packages, begin with number 2. Type each command as one line, also where
the paper breaks it.

**1. Install the packages.** On a minimal installation of Oracle Linux 9.8 the five
packages in the commands were enough, together with those dnf adds by itself. Use one
of these two ways.

**With your organisation's package repository**, if the system administrator says that
the server is set up to use one and that it checks signatures:

```sh
sudo dnf install python3-pyyaml podman fapolicyd rpm-plugin-fapolicyd policycoreutils-python-utils
```

If dnf asks whether to import a key, answer `y` only when the system administrator
has confirmed it. Go on with "What dnf asks" below.

**Without a repository**, use the full Oracle Linux 9 installation image. Its name ends
in `-dvd.iso`; the smaller one ending in `-boot.iso` is not enough. Use the same release
as the server has, which `cat /etc/oracle-release` shows. Mount it at `/media`, since
`/mnt` is for the delivery. Type only the line for what you have:

**The image as a file on the server**, with the file's own path:

```sh
sudo mount -o loop,ro /home/admin/OL9-dvd.iso /media
```

**A USB stick, a DVD, or the image connected in the server's remote console** (the
system administrator knows how to connect it there). Type `lsblk -f` and find the
line with `iso9660` and a label that begins with `OL-9`. The first word is its name.
A USB stick has two such lines; take the one ending in `1`. For a USB stick called
`sda1`:

```sh
sudo mount -o ro /dev/sda1 /media
```

For a DVD or a remote console, often called `sr0`:

```sh
sudo mount -o ro /dev/sr0 /media
```

Type `ls /media`. **Expected:** `AppStream` and `BaseOS` are in the list. Then install:

```sh
sudo rpm --import /etc/pki/rpm-gpg/RPM-GPG-KEY-oracle
sudo dnf --setopt=gpgcheck=1 --repofrompath=os1,/media/BaseOS --repofrompath=os2,/media/AppStream --repo=os1,os2 install python3-pyyaml podman fapolicyd rpm-plugin-fapolicyd policycoreutils-python-utils
```

The first line gives the server Oracle's key, which came with the installed system. The
second checks the signatures with it and uses only the image, for this command only.
Do not copy `media.repo` from the image to the server; it turns the check off.

**What dnf asks:** it lists the packages, with others they need, and asks
`Is this ok [y/N]:`. Answer `y` if they are all under `Installing`. Answer `N` if any
is under `Upgrading:`, `Downgrading:` or `Removing:`, or if a line begins with
`replacing`: that changes programs the server
already uses. The system administrator decides whether that is right; an image of
another release than the server's is a common cause. **Expected:** `Complete!`. Then
unmount the image, if you used one: `sudo umount /media`.

**2. Set up fapolicyd.** If the security administrator has rules of their own for it,
they come first. Then set the size of its cache, `subj_cache_size = 16381` or more
(see "Change a line with vi"):

```sh
sudo vi /etc/fapolicyd/fapolicyd.conf
```

Start it, now and at every start of the server:

```sh
sudo systemctl enable fapolicyd
sudo systemctl restart fapolicyd
```

**3. Check DNS.** Type `cat /etc/resolv.conf`. If it says `No such file or directory`,
do what the line about `/etc/resolv.conf` under "If a command stops" says.

**4. Have the runtime user created**, as described above.

## 1. Go to the delivery

**Server, administrator.** Use the form that fits how the delivery came.
Only the place differs. **Choose one place; in steps 2 and 3 type only the line
for that place, not both.**

**Copied to the server:** each delivery has a new directory of its own that only
the administrator can open, since it can hold private keys.

1. Log in to the server with your own account: at the console, or from a laptop with
   `ssh admin@server1.example.org`. A line there about `post-quantum key exchange`
   is about `ssh` itself, not this product. Make the directory:
   `mkdir -m 700 "$HOME/delivery"`. If that says `File exists`, use another name
   without spaces, for example `delivery2`, here and in all the lines below; never
   copy into an earlier delivery's directory.
2. Type `exit` to leave the server, or open a second window on the laptop. On the
   laptop, go to the place that holds the supplier's folder. If the folder
   is called `from-supplier`, and with your own account instead of `admin`, type
   `scp -r from-supplier admin@server1.example.org:delivery/`. If it prints an
   error or is interrupted, the copy is not complete: do not install from it.
   Start again from 1 with another name, and delete the incomplete copy the way
   the end of step 7 shows.
3. Log in to the server again as in 1, and go into the copied folder with
   `cd "$HOME/delivery/from-supplier"` and list the files with `ls`: the RPM files
   must be there. Stay in that directory until step 3 of this manual is done.

**On a medium** (USB stick or DVD): insert it, then list the disks:

<!-- operator: find-medium -->
```sh
lsblk
```

**Expected:** a list of disks. The medium is the one you just inserted, for
example `sdb1` (USB, size of the stick) or `sr0` (DVD). Mount it read-only:

<!-- operator: mount -->
```sh
sudo mount -o ro /dev/sdb1 /mnt
ls /mnt
```

If `mount` says the medium is already mounted, continue when `ls /mnt` shows
the delivery.

**Expected, for both:** `myproduct-tools.rpm`, the other RPM files and any
component folders with credentials; a delivery of credentials only shows just
the component folders, for example `platform`.

## 2. Install the tools (new server only)

**Server, administrator**, only on a server where the tools are not installed
yet. **Never run this line where the tools are installed:** it can replace
newer tools with older ones. Later deliveries update the tools
by themselves in step 3. The one exception is "Repair the tools", which sends
you here only after `rpm -q` showed an older version than the delivered file.
If you are
not sure, go on with step 3: on a new server its command stops with
`command not found`, and you come back here.

In the directory of a copied delivery:

<!-- operator: tools-copy -->
```sh
sudo dnf --disablerepo='*' install ./myproduct-tools.rpm
```

From a medium:

<!-- operator: tools -->
```sh
sudo dnf --disablerepo='*' install /mnt/myproduct-tools.rpm
```

Type the star between the two quotes: it switches off every package
repository, so nothing is downloaded; dnf prints `Downloading Packages:` also
for the file you gave it. dnf shows what it will do and asks
`Is this ok [y/N]:`. Answer `y` only if `myproduct-tools` is the only package
listed, and it is listed under

- `Installing:` on a new server, or
- `Upgrading:` when "Repair the tools" sent you here because the installed tools
  are older.

In every other case answer `N`. If you have not been through "Repair the tools"
yet, go there; if you have, stop and ask for help.
**Expected:** `Complete!`. Wait for it before you type the next command.

## 3. Install the delivery (every delivery)

**Server, administrator.** In the directory of a copied delivery (the dot
means "this directory"):

<!-- operator: admin-copy -->
```sh
sudo myproduct-admin .
```

From a medium:

<!-- operator: admin -->
```sh
sudo myproduct-admin /mnt
```

On a new server, sudo may print `sudo: myproduct-admin: command not found`.
Then install the tools once (step 2) and repeat this command.

Leave the delivery where it is, unchanged, until the command ends
with `PASS` or `ERROR:`; it can read the delivery again while it runs. It
checks the delivered files first, then asks its questions, then runs
preflight, and only then installs or prepares anything.

Until the server is prepared it asks two questions, also when an earlier run
stopped; later it asks nothing, because it reads the answers from the host (the
port from `/etc/myproduct/host.conf`):

```text
Runtime account (an existing login account without sudo): produser
HTTPS port [8443]:
```

Press Enter to accept a value in brackets. If it asks for the port again on
an installed host, `host.conf` is gone: enter the original HTTPS port used
when this host was first prepared, and accept 8443 only if that was the
original port. If the port is unknown, ask for help before continuing. Run
only one administrator command
at a time for this product. Installing large releases can take
several minutes. **Expected:** lines starting with
`[OK]`, among them `[OK] preflight`, `[OK] installed myproduct-...` for each
new component and `[OK] produser can run ...`. When the delivery contains
credentials, it copies them for the runtime user: one
`[OK] incoming/...` line per file (a repeat says `is already there`), then
`[OK] credentials are in /var/lib/myproduct/incoming for produser`. Their
contents are never shown. Finally:

```text
[OK] next: log in as produser (at the console, or ssh produser@<server>) and run myproduct
PASS: myproduct-admin completed
```

If you see a `WARNING:` about the HTTPS port or disk space, check it before step 7,
also when the command ends with `PASS`. It comes twice, the last time just above
`PASS`; "If a command stops" says what to do, and when nothing needs to be done.

Lines beginning with `HOST-PHASE:` name the part of the server it is preparing,
and come on every run; `running` and `success` between them are the firewall's
answers. The first time it can also print
`[OK] persistent journal enabled for the whole host`: the server then keeps the
system log of all its programs across reboots, not only this product's.

If it prints `Preflight stopped before any component or server setting was
changed:`, only the tools themselves can be newer than before.
Each line below it names what is missing and who fixes it; when that is done,
run the same command again.

The command also removes old releases that the runtime user no longer uses,
and says so (`[OK] removed ...`). An older release that is still in use is
listed as `kept`; that is normal.

A delivery of **credentials only** (the supplier sends new ones, no RPM
files) uses the same command. It copies the credentials and changes nothing
else, so it prints the `[OK] incoming/...` lines, the `credentials are in`
line and `PASS: myproduct-admin completed`, with no `next` line. If it
prints `PASS` without the `credentials are in` line, the server's tools are
older than this manual: install a delivery with RPM files first (it brings
the newer tools), then repeat this command.

The runtime user's next installation of a component takes its delivered
credentials (step 7). Let this command finish before that: do not deliver
credentials and run step 7 at the same time. For a component that is already
installed, the command of step 7 is
`myproduct <component>` (with an environment file:
`myproduct --environment prod1 <component>`).

## 4. Remove the medium

**Server, administrator.** From a medium:

<!-- operator: umount -->
```sh
sudo umount /mnt
```

**A copied delivery** has nothing to unmount. Keep it for now: you delete it at the
end of step 7.

**Alternative for credentials without a medium:** the runtime user copies the credential
folders from a laptop, one `scp -r` per component folder, run in the laptop
folder that holds the delivered component folders, for example:

<!-- operator: credentials-scp -->
```sh
scp -r platform produser@server1.example.org:/var/lib/myproduct/incoming/
```

Let every `scp` finish before step 7, also here.

## 5. Log in as the runtime user

Log out of the administrator account (`exit`), then log in as `produser`:

- **at the console:** at the login prompt;
- **from a laptop:** `ssh produser@server1.example.org`.

Do not use `su` or `sudo` to become the runtime user.

## 6. Place the environment file

Only when your delivery has an environment file (for example `prod1.yaml`);
otherwise go on with step 7.

**Laptop, runtime user**, in the laptop folder that holds the file:

<!-- operator: environment-scp -->
```sh
scp prod1.yaml produser@server1.example.org:/var/lib/myproduct/state/
```

The file is then `/var/lib/myproduct/state/prod1.yaml`, owned by `produser`.
The folder `/var/lib/myproduct/state` can be opened only by `produser`, so
no one else can read the file, whatever its own permissions. At the
console without a laptop, create the same file there as the runtime user
with an editor, for example `vi /var/lib/myproduct/state/prod1.yaml`, and
type what the supplier gave you. The file is yours: installing a delivery,
upgrades and the removal of old releases never change or remove it. To
change a setting in it later, edit it and run step 7 again.

## 7. Install the components

**Server, runtime user.** Without an environment file:

<!-- operator: runtime -->
```sh
myproduct
```

With the environment file of step 6:

<!-- operator: runtime-environment -->
```sh
myproduct --environment prod1
```

Use this form every time from now on, also after an upgrade and for one
component (`myproduct --environment prod1 <component>`). Plain `myproduct`
stops, and installs nothing, before it would install a component without
the settings the file gave it; it names the command to use. It can only do
so once a component's first installation with the file has finished: if
that first installation is interrupted, repeat it with the same
`myproduct --environment prod1` command, never without the option. It installs only the
components the file lists, with its settings; any other component is left as
it is. Before it changes anything it checks that every listed component and
what it needs is installed as a release package; if not, it names what is
missing and changes nothing: the administrator installs the missing packages
(step 3), then run the same command again.

If the supplier's settings or environment file use a value of your shell,
written `@@$NAME@@` (for example `@@$LOG_HOST@@`), export each such variable
in the runtime user's shell first, every time, for example
`export LOG_HOST=logs.example.org`. A variable that is not set stops the
command and names it. One that the environment file's settings for a
container use is found before anything changes; one used only in a
component's own settings is found when that component is installed, so the
components before it may already be installed. Either way, export it and
run the same command again: what is installed stays, and the command
continues.

The first time it asks two questions:

```text
Public address (https://<host name>:<port>) [https://server1.example.org:8443]:
IP address the server listens on [192.0.2.10]:
```

The public address is what users type in the browser; it must match the web
certificate. The suggestion is the server's own name, which can be another one.
Press Enter only if a suggestion is right; otherwise type the right value.
**Expected:** the installation of each component, with many lines such as
`Getting image source signatures` and `Copying blob ...`, tables of containers and
lines that name `./deploy.sh`, then
`[OK] <component> <version> build <build> installed`, then a status table in which
every component is `active` and `installed`, `Pending: none`, and finally
`PASS: myproduct completed`. Only that last line means that the command has
succeeded; `PASS: ./deploy.sh ...` is one part of it. The first
installation takes a few minutes. If a line just above `PASS` begins with
`WARNING:`, delivered credentials are still waiting: run the command it names.

Open `https://server1.example.org:8443/` in a browser on a computer that
trusts your organisation's certificates to check it from the user's side.

### Delete a copied delivery

**Server, administrator.** Only for a delivery copied to the server, when the
runtime user's command has ended with `PASS: myproduct completed`. To remove old
releases right after an upgrade, do that first (step 8). The copy can hold private
keys, so delete it, unless your organisation keeps deliveries. Use the name you
gave the directory in step 1:

1. Type `cd` alone, to go to your home directory.
2. Type `ls delivery`. It must show the supplier's folder and nothing else.
3. Type `rm -r --interactive=once delivery`. It asks
   `rm: remove 1 argument recursively?`. Answer `y` to delete the directory and
   everything in it; this cannot be undone. If it asks something else, or you are
   in doubt, answer `n`: nothing is deleted. After your `y` it can ask about single
   files (`remove write-protected ...`); answer `y` to those in `delivery/`.

## 8. Everyday tasks

| Task | Who | What to do |
| --- | --- | --- |
| Check the status | runtime user | `myproduct` (with an environment file: `myproduct --environment prod1`). When nothing is new it installs nothing, restarts nothing and shows the status table. |
| After a reboot | nobody | The services start by themselves. Check with `myproduct` as the runtime user (with an environment file: `myproduct --environment prod1`); if they were down, that login normally starts them again. |
| New delivery with RPM files (upgrade) | administrator, then runtime user | Steps 1, 3 and 4. Then steps 5 and 7, with the deletion of a copied delivery at the end. Settings, credentials, data and the environment file are kept, and nothing is asked again. If the delivery also holds credentials, look for a `WARNING:` just above `PASS:` and do what it says. If it holds a new certificate, step 7 stops with `ERROR:` or ends with that `WARNING:`: go to "Replace a certificate" below, which also finishes the upgrade. |
| New credentials for an installed component | administrator, then runtime user | Steps 1, 3 and 4. Then step 5, and `myproduct <component>` for each component the credentials belong to. With an environment file, write `myproduct --environment prod1 <component>` instead. Then delete a copied delivery (end of step 7). If it is interrupted, repeat the same command. A credential already in use is never replaced by other contents: the command stops and names the file. If it is a new certificate, see "Replace a certificate" below. |
| Remove a component, also one a delivery no longer contains | runtime user | Step 9. |
| Remove old releases | administrator | Nothing extra: step 3 removes them once the runtime user has installed the newer version. To do it right after an upgrade, repeat step 3 with the same new delivery, so do not delete its copy before that. Do not repeat it if you went back to an old certificate: it would deliver the rejected one again. The next delivery then removes the old releases. If that delivery also holds credentials, the runtime user then runs the step 7 command once more: it removes the extra copies of credentials that match the installed ones. With an environment file, it does this only for the components in the file. |
| Change an exported value (`@@$NAME@@`) | runtime user | Export the new value, then run the step 7 command. With an environment file, a component whose overrides use it is installed again; for a value used in a `config.yaml`, add the component (`myproduct --environment prod1 <component>`). |
| Change a setting | runtime user | Edit `/var/lib/myproduct/state/<component>/config.yaml` (for example with `vi`; see "Change a line with vi"), then `myproduct <component>`. After changing the gateway's public address, run `myproduct <component>` for every component, the gateway first. With an environment file, write `myproduct --environment prod1 <component>` each time. The HTTPS port cannot be changed after installation. |
| A credential in `/var/lib/myproduct/state/` was changed by hand | runtime user | `myproduct <component>` (with an environment file: `myproduct --environment prod1 <component>`). Until then the component can still use the old contents, also when `myproduct` says that delivered files match. |

### Replace a certificate

A certificate works only until its end date, and **nothing warns you before that**.
Write the date down, and ask the supplier for a new certificate in good time. **Server,
runtime user**, for the HTTPS certificate:

<!-- operator: certificate-date -->
```sh
openssl x509 -noout -enddate -in /var/lib/myproduct/state/platform/credentials/web/web.crt
```

**Expected:** one line, for example `notAfter=Mar  1 12:00:00 2028 GMT`.

Only these certificates can be replaced this way, also when this server made the signing
certificate itself:

| Certificate | Component | Files, below `credentials/` |
| --- | --- | --- |
| HTTPS, for the browser | `platform` | `web/web.crt`, `web/web.key` |
| Signing of logins | `identity` | `signing/signing-cert.pfx`, `signing/pfx-password` |
| `app1`'s own | `app1` | `todo/todo-client.crt`, `todo/todo-client.key` |
| Another application's own | the one the supplier names | the certificate and key the supplier names |

**Never do this with any other file.** With another database password, for example, the
component can no longer open its database.

The supplier delivers the new files under the same names, alone or together with new RPM
files: the certificate together with its key, or the `.pfx` file together with its password.
One of them alone is right only if the supplier says that the other is unchanged. For the
signing of logins it must be a `.pfx` file. Replace one component's certificate at a time.

These steps show `platform`; for another component, write its name instead. **With an
environment file,** write `myproduct --environment prod1 platform` each time.

1. **Administrator:** steps 1, 3 and 4. If you came here because step 7 stopped, they are
   already done: go on to point 2.
2. **Runtime user:** log in (step 5) and run `myproduct platform`. It stops with `ERROR:`
   and names the files that `differ from the files in` use. Nothing is changed yet. Write
   the names down. If one of them is not in the table above, or only one of the two is
   named and the supplier has not said that the other is unchanged, stop and ask.
3. **Runtime user:** move the files it named to a new directory, `old`. Use the lines for
   the component; for another application, the supplier gives you the lines. **If it named
   only one of the two files, leave the other one out of the `mv` line.** If `mkdir` says
   `File exists`, nothing was moved: `old` holds the files of an earlier replacement.
   Delete nothing, and ask for help.

For `platform`:

<!-- operator: certificate-move-platform -->
```sh
cd /var/lib/myproduct/state/platform &&
mkdir -m 700 old &&
mv credentials/web/web.crt credentials/web/web.key old/
```

For `identity`:

<!-- operator: certificate-move-identity -->
```sh
cd /var/lib/myproduct/state/identity &&
mkdir -m 700 old &&
mv credentials/signing/signing-cert.pfx credentials/signing/pfx-password old/
```

For `app1`:

<!-- operator: certificate-move-app1 -->
```sh
cd /var/lib/myproduct/state/app1 &&
mkdir -m 700 old &&
mv credentials/todo/todo-client.crt credentials/todo/todo-client.key old/
```

4. **Runtime user:** run `myproduct platform` again. **Expected:** `PASS: myproduct
   completed`. The product runs on the old files until this command restarts it. If the
   command is interrupted or the disk is full, do not go back: correct the cause and run
   the same command again.
5. Open a private browser window, so that no earlier login is used, and log in to an
   application (for `app1`, that one). After a new signing certificate users may have to
   log in again.
6. **Runtime user:** when that works, and not before, delete the old files. They hold a
   private key:

<!-- operator: certificate-delete -->
```sh
rm -r /var/lib/myproduct/state/platform/old
```

7. **Finish the delivery. Runtime user:** run the command for the whole product, `myproduct`
   without a component name (with an environment file: `myproduct --environment prod1`).
   It upgrades what is still old, and shows whether another certificate waits:
   - `PASS: myproduct completed` without a `WARNING:` just above it: you are finished.
     Delete a copied delivery (end of "7. Install the components").
   - `ERROR:` or `WARNING:` that names the delivered files of another component: that
     component still uses its old certificate. Start again at point 2 for it, and come
     back here.

**If the new files do not work,** go back to the old ones, as the **runtime user**.
For `platform`:

<!-- operator: certificate-back-platform -->
```sh
cd /var/lib/myproduct/state/platform &&
{ mv old/* credentials/web/; rmdir old; }
```

For `identity`:

<!-- operator: certificate-back-identity -->
```sh
cd /var/lib/myproduct/state/identity &&
{ mv old/* credentials/signing/; rmdir old; }
```

For `app1`:

<!-- operator: certificate-back-app1 -->
```sh
cd /var/lib/myproduct/state/app1 &&
{ mv old/* credentials/todo/; rmdir old; }
```

If you were interrupted, type the lines again. `cannot stat 'old/*'` then only means that
the old files are already back.

Then run `myproduct platform` (or the other component) again, and tell the supplier. After
its `PASS:`, go to point 7: it finishes the rest of the delivery. Do not repeat step 3 with
this delivery, since it would bring the rejected files back. If the command
names delivered files that `differ from the files in` use, they are left of the new
delivery: remove those files, as the message says, and run it again. An expired signing
certificate cannot be used again: `identity` then stops until the right file is delivered.

## 9. Remove a component

A delivery never removes a component: it keeps running until you remove it.
Its address in the browser and its sign-in registration then stop working. If
other components need it, the command names them and stops nothing; remove
those first. Removing the component that receives the browser traffic
(`platform`) makes the whole product unreachable. Removing another component, or
installing it again, normally restarts `platform` too: users of the other
components then lose the connection for a moment.

**Choose before you start** what happens to its data:

- **Keep the data** (normal): settings, credentials and databases stay for a
  later installation. Use the command below.
- **Delete the data:** first back up the component's databases and
  `/var/lib/myproduct/state/<component>`, which also holds its keys and
  certificates. Then add `--delete-data` at the end of the command below. This
  cannot be undone. A database on another server is not deleted.

These commands need tools `0.3.24` or newer. **Administrator:** check with
`rpm -q myproduct-tools`; compare number by number, so `0.3.37` is newer. If they
are older, ask the supplier for the newer `myproduct-tools.rpm` alone as a delivery
of its own, and run step 3 with it; the running components are not changed. A later
delivery must not contain older tools than those.

The administrator and the runtime user must not run commands for this product
at the same time. Use only the commands in this manual: a release's own
`deploy.sh` does not know about an unfinished uninstall.

**Server, runtime user**, replacing `<component>`:

<!-- operator: uninstall -->
```sh
myproduct --uninstall <component>
```

**Expected:** `[OK] Uninstalled <component>; shared network retained; data
preserved` (or `data deleted`), and `PASS: myproduct completed` at the end.
Later runs of `myproduct` leave the component out (`[OK] <component> was
uninstalled`). After an interruption, run the same command again, with
`--delete-data` if you gave it.

**To install it again**, run `myproduct <component>`. This also restores its
registration for sign-in. After removing several components, install them again one
at a time: `platform` first, then `identity`, then the others. If you kept the data
and now want it deleted, install the component again first, then remove it with
`--delete-data`.

**With an environment file**, after the removal:

- Other components are left: copy `/var/lib/myproduct/state/prod1.yaml` to a
  safe place first, outside that directory. Then delete:
  - the component's line under `components:`,
  - its part under `overrides:`,
  - its API lines, if it has any. They stand in the part of `identity`: where a
    line such as `ApiResources__0__ApiSecrets__0__Value:
    '@@secret:<component>-...@@'` names the component, delete every line that
    begins with the same `ApiResources__0__`,
  - every line that now has nothing left under it, for example `app:`, then
    `ENVIRONMENT:`, then `identity:`, then `overrides:`.

  Then run `myproduct --environment prod1`.
- No other component is left in the file: change nothing, and do not use
  `--environment` until you install one again. `components:` can never be empty.

**To install it again with an environment file**, first put back what you deleted
from it, both the line and the overrides, then run
`myproduct --environment prod1 <component>`. Put back only the component you install
next: its line and its overrides from the copy. Its API lines in the part of
`identity` belong to it, not to `identity`:
leave them out when you put back `identity`, and put them back with the component
they name.

If `myproduct` stops with `uninstall <component> first`, remove that component
this way first, then run the same `myproduct` command again.

### If a component never starts

While the installation of one component is unfinished, no other component can be
installed or removed. First repeat the step 7 command. If the component still does
not start, send the error to the supplier. A corrected delivery is normally installed
with steps 3 to 7, and nothing needs to be removed.

Give the installation up only when the supplier asks for it, for example because the
correction needs a newer `platform`: remove the component with
`myproduct --uninstall <component>`, as above. This also removes the version that ran
before, if there was one, but its data is kept. The other components can then be
installed and upgraded. When the correction is delivered, install the component again
("To install it again"). It must be the version that did not start, or a newer one:
that version may already have changed the data.

This needs tools `0.3.50` or newer and a release of the component that supports it.
If the command still asks you to finish the installation, contact the supplier.

**Expected**, besides the lines above: `[OK] The unfinished installation of <component>
<version> build <build> is given up`.

### Remove the packages as well

After the uninstall above the component's release packages stay on the server.
That is normal, and nothing more is needed. Remove them only when the supplier
asks for it, or when a delivery stops with `is installed with other content`
and the supplier confirms that this server must take the new files. **Server,
administrator**, after the runtime user's uninstall, replacing `<component>`:

<!-- operator: remove -->
```sh
sudo myproduct-admin --remove <component>
```

**Expected:** a line `[OK] to remove, all of <component> and nothing else: ...`,
one `[OK] removed myproduct-<component>-...` for each package, and `PASS:
myproduct-admin completed`. The tools, the other components, the HTTPS port and
data kept by the uninstall are not changed. After an interruption, run the same
command again. If another component's package needs this one, the command names
it and removes nothing: uninstall and remove that component first.

Every other component needs `platform`, so replacing its packages means
uninstalling and removing all of them. Before you start, ask the supplier for one
delivery with the replacement **and** every component you will remove. Do not use
the earlier delivery again: it holds the old `platform`, which step 3 would
install once the packages are removed, and refuses when the replacement is there.

To install the component again, run step 3 with the delivery, then the runtime
user installs it as described above ("To install it again"). It must be the
same version and build as the one uninstalled, or a newer one.

### Go back to an older version

An older version cannot use the data of a newer one, so this deletes all the
component's data. Do it only when the supplier asks for it.

1. **Runtime user:** back up as described under "Choose before you start", then
   uninstall the component with `--delete-data`. If it is already uninstalled
   and its data was kept, install it again first.
2. **Administrator:** remove its packages with the `--remove` command above, then
   run step 3 with the older delivery. It must hold the component's credentials
   again, if it had any, since they were deleted too, and no older tools.
3. **Runtime user:** install it again as described above ("To install it again").
   **Expected:** `[OK] <component> <version> build <build> can be installed: the
   data of the uninstalled version is deleted`, then the usual lines of step 7.

A database on another server is not deleted by this: have it backed up and
emptied by its administrator before point 3, because nothing checks it.

## If a command stops

After an interruption (power loss, a closed session, Ctrl+C) or after fixing
the cause, run **the same command again**; finished work is kept and not done
twice. **The one exception is the tools line in step 2:** if it was
interrupted, or you are not sure whether it finished, do not repeat it.
Follow "Repair the tools" below, which first checks what is installed.

The message starts with `ERROR:` and says what to do. The common ones:

| Message (beginning) | Who | What to do, then repeat the same command |
| --- | --- | --- |
| `Interrupted; run the same command again to continue` (after Ctrl+C) | you | Run the same command again. The line can come twice. |
| `... No space left on device`, `... disk is full` or `... more space needed on the ... filesystem`, also in a line above `ERROR:` | administrator | The disk is full. What was finished is kept. `df -h /var/lib/myproduct /var/tmp` shows the two file systems the product writes most to, and which one is full. Free space there, but delete nothing in `/var/lib/myproduct`, and use no `podman` command to delete: the product's data and databases are there. If that file system holds nothing else, ask the one who manages the server's storage to make it larger. |
| `sudo: myproduct-admin: command not found` (step 3) | administrator | On a new server: step 2, then repeat step 3. If it still says so, or the tools were installed before: "Repair the tools" below. |
| dnf: `nothing provides ...` (step 2) | administrator | Install the named OS package as "Prepare a new server" under "Before you begin" shows. The tools were not installed, so step 2 can be repeated. |
| dnf cannot open or find `myproduct-tools.rpm` (step 2) | administrator, supplier | Nothing was installed. You are probably in another directory, or the medium is not mounted: go back to step 1 and look for the file with `ls`. If the delivery has RPM files but not this one, it is incomplete; ask the supplier. A delivery of credentials only never has it. |
| dnf: `Package myproduct-tools.rpm is not signed` (step 2) | security administrator | Nothing was installed. This server requires signed packages, and these are not signed yet. Stop unless the security administrator has accepted the exception under "Before you begin"; then see "Unsigned packages where signing is required" below. |
| dnf: any other message about keys or signatures, also `GPG check FAILED` without the line above (step 2) | security administrator | Nothing was installed. Stop and ask the security administrator. The exception for unsigned packages does not cover this. |
| `Preflight stopped before any component or server setting was changed:` | the person named in each line | Fix each line. |
| `- Account produser does not exist` | account administrator | Create the account. |
| `- produser has UID ...`, `- produser has the primary group GID 0 ...`, `- produser cannot log in ...`, `- produser is in the privileged group(s) ...` or `- produser may use sudo ...` | account administrator | The runtime user must be an ordinary account, as "Before you begin" says. If you typed the wrong name, repeat step 3 with the right one. Otherwise correct the account; membership of `wheel` often gives both of the last two lines. |
| `- ... is missing; install ...` | system administrator | Install the packages as "Prepare a new server" under "Before you begin" shows. If the command there does not have a package the message names, add its name at the end of the command. |
| `- Checks that need a missing package were skipped ...` | administrator | Fix the lines above it and repeat step 3. It then does the skipped checks and can name something new. |
| `- firewalld is inactive ...` | system administrator | `sudo systemctl enable --now firewalld` |
| `- fapolicyd is inactive ...` | system administrator | `sudo systemctl enable --now fapolicyd` |
| `- Set subj_cache_size = 16381 ...` | security administrator | `sudo vi /etc/fapolicyd/fapolicyd.conf`, set the line `subj_cache_size = 16381` (see "Change a line with vi" below), then `sudo systemctl restart fapolicyd`. |
| `- /etc/resolv.conf is missing or not a file ...` | system administrator | Type `ls -l /etc/resolv.conf`. If it says `No such file or directory`, the server has no DNS server set: set the site's in the network settings. If the site has none, an empty file is enough: `sudo touch /etc/resolv.conf`, then `sudo chmod 644 /etc/resolv.conf`. If something is there, a directory or a link to a file that is gone, find out what made it before you change it. |
| `- /etc/resolv.conf cannot be read by ...` | system administrator | `sudo chmod 644 /etc/resolv.conf` |
| `- HTTPS port 8443 is used by another program ...` | system administrator | `sudo ss -ltnp 'sport = :8443'` shows the program. Do not stop it on your own: ask the one responsible for it to stop it or move it to another port. On a new server you can instead repeat step 3 and answer with another port; the port in the public address must then be the same. |
| `WARNING: another program uses port 8443 on ...` (step 3) | system administrator | Step 3 continues. If the message names an address the product does not use, nothing needs to be done. If it names the address step 7 will use, or every IPv6 address, ask the one responsible for the program before step 7 whether it must be moved to another port. The product's own port can no longer be changed. |
| `WARNING: the disk with ... has ... GiB free ...` (step 3) | system administrator | Step 3 continues. The size needed is an estimate. Make room before step 7, as the row about a full disk above says; otherwise step 7 can stop with a full disk. A repeated step 3 does not show the warning again, but step 7 does while the room is still needed. |
| `WARNING: the disk with ... has ... GiB free ...` or `WARNING: the free disk space could not be estimated ...` (step 7) | runtime user, then system administrator | The command continues, and it may well succeed: the size needed is an estimate. If it stops because the disk is full, finished work is kept: ask the system administrator to make room, as the row about a full disk above says, then run the same command again. If `echo $TMPDIR` prints a directory, Podman uses that one instead of `/var/tmp`; check it with `df -h` too. |
| `WARNING: the free disk space could not be estimated ...` (step 3) | system administrator | Step 3 continues. Check the free space with `df -h /var/lib/myproduct /var/tmp` before step 7. |
| `... is older than the installed ...` | supplier | Deliver the installed version and build, or a newer one. |
| `... are both ..., with different content ...` (step 3) | supplier, then administrator | Nothing was installed. The delivery itself holds two different packages under one version and build. The server is not the cause: do not remove anything from it. The supplier makes a corrected delivery; then repeat step 3 with it. |
| `... is installed with other content ...` | supplier | Deliver a new build; one build always has one content. Only if the supplier confirms that this server must take the new files: "Remove the packages as well" in step 9, then repeat step 3. |
| `produser cannot run ...; fapolicyd must trust ...` | security administrator | Check that `rpm-plugin-fapolicyd` is installed and fapolicyd trusts the RPM database. |
| `Host preparation stopped` | administrator | The lines above it say what failed. |
| `... has settings this command does not write ...` (step 3) | administrator | The file was kept. Read it on the server, for example `sudo cat` with the path the message names. If nothing else needs it, move it to another directory, for example `/root`. Do not send its contents to anyone: they can be private. |
| `/etc/myproduct/host.conf must be a regular file ...`, `... has no HTTPS_PORT line`, `... must have an HTTPS_PORT from 1024 to 65535`, `... is not valid UTF-8` or `/etc/myproduct must be a directory owned by root ...` | administrator | Nothing was changed. Check `/etc/myproduct` and `host.conf`: the file normally holds the HTTPS port step 3 wrote, for example `HTTPS_PORT=8443`. Ask for help (see below) before changing anything. Once it is corrected, repeat step 3, then the runtime user repeats the command that stopped. |
| `/etc/myproduct/host.conf is missing. The administrator must run sudo myproduct-admin ... with the original HTTPS port` (step 7) | administrator, then runtime user | Nothing was changed. The administrator makes a delivery with RPM files available again (step 1 if needed; a credentials-only delivery does not recreate the file) and repeats step 3. Enter the original HTTPS port used during host preparation; accept 8443 only if that was the original port. If the port is unknown, ask for help before continuing. The runtime user then repeats the command that stopped. |
| `... already exist with other content; nothing was copied` (step 3) | credential provider | Nothing was copied or retired. Confirm which file is right. The file in `incoming/` has not been used yet: if the delivered file is right, the runtime user removes the old one, for example `rm /var/lib/myproduct/incoming/platform/credentials/web/web.key`, and the repeat continues. |
| `...: names ending in .partial are reserved for unfinished copies; nothing was copied ...` (step 3) | credential provider | The delivery holds a file or directory whose name ends in `.partial`, usually an unfinished copy made while the delivery was prepared. Remove it, or give the file its right name, and check that the delivery is complete. The administrator then runs the same command again. |
| `... is an unfinished copy ...` (step 7) | administrator, then runtime user | The administrator's step 3 was interrupted. Follow the message: first step 3 again, then step 7. |
| `/mnt holds no myproduct RPM file and no <component>/credentials/ directory` or `/mnt is not a directory` (step 3; for a copied delivery it begins with `.`) | administrator, supplier | Check that you are in the delivery's directory, or that the medium is mounted (step 1). If it is, the delivery is not in the layout under "Before you begin"; ask the supplier. |
| `/mnt/... is not a readable RPM package` (step 3) | supplier | Nothing was changed. The file is damaged; ask the supplier for a new copy of the delivery. |
| `/mnt/... is a link; deliver the files and folders themselves` (step 3) | supplier | Nothing was changed. A delivery holds its files and folders themselves; ask the supplier for a delivery without links. |
| `... /credentials: no myproduct release of ... is installed` (step 3) | supplier | The credentials are for a component this server has no release of; check the folder name, or deliver the release with them. |
| `This host is not prepared for myproduct`, or `... ask the administrator to run sudo myproduct-admin ...` (step 7) | administrator | Step 3 first, with a delivery that holds RPM files; the one this server was last installed from will do. A delivery of only credentials prepares nothing. If step 3 stops as well, follow its message. |
| `... must be a root-owned directory ...` (steps 3 and 7) | system administrator | Someone has changed the owner or the access rights of a directory the product is in. No command here repairs that. Find out why, and ask the supplier before changing it back. |
| `myproduct runs as produser on this host`, or `Run myproduct as the runtime account, not as root` | you | Log in as the runtime user (step 5). |
| `... differ from the files in /var/lib/myproduct/state/...` (step 7) | credential provider | A newly delivered credential differs from the one in use. Nothing was copied for that component, and it was not installed; components the command finished before it are kept. If the one in use is right, the runtime user removes the delivered copy in `/var/lib/myproduct/incoming/...`. If the delivered one is a new certificate that is meant to replace it, see "Replace a certificate" in step 8. For anything else, stop and ask the supplier. |
| `... changed during the move and may differ from the files in ...; both were kept ...` (step 7) | runtime user | Another program or person wrote the same credential at the same time. Neither file was overwritten or removed, and the component was not installed. Files and components the command finished before it are kept. Make sure nobody else is working with the files, then run the same command again. If the files differ, it says so (the row above). |
| `New files arrived during the move and were kept in ...` (step 7) | runtime user | Files were delivered while the command ran. None is lost. Wait until the delivery (step 3) has finished, then run the same command again. |
| `... is a link or not a directory and was left as it is ...` or `... is a link or special file and was left as it is ...` (step 7) | runtime user | Credentials are kept only in ordinary directories and files under `/var/lib/myproduct/incoming/` and `/var/lib/myproduct/state/`. The component was not installed. A delivered file is still in `incoming/`, or already in place in `state/`; none is lost. Move the real directory or file to the path in the message, in place of the link, then run the same command again. If you do not know who made the link, ask for help. |
| `Missing ..., which the installed ... uses; restore it from backup ...` (step 7) | runtime user | Nothing was changed. A key this server made earlier is gone. Put the file back from the backup of `/var/lib/myproduct/state/`, with the same name, and repeat the command. Without a backup, stop and ask the supplier: a new key would break what is in use. |
| `... database password file ...` (step 7) | runtime user | Nothing was changed. Put the file the message names back from the backup of `/var/lib/myproduct/state/`, with the same name, and repeat the command. Without a backup, stop and ask the supplier: the database can only be opened with that password. |
| `Missing .../pfx-password ...`, `... cannot be opened with .../pfx-password ...` or `... the certificate has expired ...` (step 7) | supplier | No key was made or replaced. Keep the files that are there and ask the supplier for a delivery with the right file. If the message names a file in `/var/lib/myproduct/state/`, the new one replaces it as "Replace a certificate" in step 8 says. |
| `Missing .../credentials/...`, with none of the texts in the two rows above (step 7) | administrator | The named credential was not delivered. Repeat step 3 with the delivery that holds it. If you do not have it, ask the supplier. |
| `... uses key ... of Secret ..., which provides only ...` (step 7) | supplier, then administrator | The component was not installed. Send the supplier the message: either a file is missing in the component's delivered credentials, or the release itself is wrong. The administrator installs the corrected delivery with step 3. |
| `Other accounts may read ...; run chmod 600 ...` (step 7) | runtime user | Nothing was changed. Run the command it names, then repeat the command. |
| `... unsafe substituted text ...` (step 7) | supplier | Nothing was made. A delivered password has a character that cannot be used (`;`, quotes, `@@`, or a space at an end). Ask for another password. |
| `The host refused to run openssl ...` (step 7) | security administrator | Nothing was changed. SELinux or fapolicyd stopped `openssl`; see "Asking for help". |
| `Failed at step EXEC spawning /usr/bin/podman: Operation not permitted` (in the journal, after a service did not start) | security administrator | fapolicyd or SELinux stopped Podman. Save the denial from the audit log before fapolicyd or the server is restarted. Do not change the security rules. Check `subj_cache_size` as above. If it happens again, ask the supplier. |
| `... does not receive this secret unchanged ...` (step 7) | supplier | The component was not installed. The environment file changes a variable that Identity shares with it; ask for a corrected file. |
| `Existing shared network differs from the bundle ...` (step 7) | runtime user | The file was kept. Do not delete it: every component uses it. If it is empty or ends in the middle of a line, an older version of this product was interrupted; ask for help (see below) also then, and say so. |
| `status reports an incomplete or inactive component` (step 7) | runtime user | Run the same command again a minute later (with `--environment prod1` if you used it); a service may still be starting. If it stays, ask for help (see below). |
| `deploy.sh ... stopped; fix what it names` (step 7) | runtime user | The `ERROR:` line above it names the cause. Repeat the same command (with `--environment prod1` if you used it); it resumes the unfinished component first. If the component does not start however often you repeat it, see "If a component never starts" in step 9. |
| `Missing /var/lib/myproduct/state/prod1.yaml` (step 7) | runtime user | Step 6. |
| `environment variable <NAME> is not set` (step 7) | runtime user | Export it in this shell (`export <NAME>=...`, the value the supplier names), then run the same command again. |
| `<component> was installed with --environment prod1 ...; no component was installed` (step 7) | runtime user | Run the command it names, `myproduct --environment prod1`, with the component after it when it names one (`myproduct --environment prod1 <component>`). |
| `<component> is installed, but .../state/environment/<component>.json is missing ...; no component was installed` (step 7) | runtime user | The saved record of what an environment gave the component is lost, for example after an incomplete restore. If you install with an environment, run the command it names with your environment's name, `myproduct --environment prod1 <component>`; that writes the record again. If you do not, restore the file from the same backup as the rest of `state/`, or ask for help. Do not create the file yourself. |
| `no release package of ...` or `... needs ... installed: ...`, then `Nothing was changed` (step 7) | administrator | Install the delivery with the missing or matching release packages (step 3). |
| `... requires ..., which is not installed; the administrator delivers ...` (step 7) | supplier, administrator | Nothing was changed. The delivery lacks a component another one needs. Get it from the supplier and install it with step 3. |
| `Install the separate ... bundle before installing ...` (step 7) | runtime user | The component was not installed. It needs the first one the message names: run `myproduct <component>` with that name, or `myproduct --environment prod1 <component>` if you install with an environment file. |
| `... requires ...; add ... to components:` (step 7) | supplier, runtime user | The environment file lacks a component another one needs; add the named line under `components:`. |
| `... is not in components:` or `... cannot be overridden` or `... must have exactly one container named ...` (step 7) | supplier | The environment file does not fit the delivered releases; nothing was changed. Ask the supplier for a corrected file. |
| `... was uninstalled but is in components:` or `... were uninstalled but are in components:` (step 7) | runtime user | Either leave the component out: delete what the environment file holds for it, as "With an environment file" in step 9 says. Or install it again with the command the message names. If the message names several, save a copy of the file and delete what it holds for all of them but the first. Install that one, then put back and install the next, in the order the message gives; step 9 ("To install it again") says what to put back with each. |
| `... version does not satisfy dependency for ...` (step 7) | runtime user | The component was not installed. It needs a newer version of the first one the message names. Run `myproduct` without a component name (`myproduct --environment prod1` if you use an environment file); it installs everything in the right order. If it gives the same message, the delivery lacks that newer version: ask the supplier, then repeat step 3. |
| `WARNING: giving up the unfinished installation of ...` (step 9) | runtime user | For information: a version that ran before is removed too. See "If a component never starts" in step 9. |
| `The uninstall of ... is unfinished` | runtime user | Run the same command of step 9 again, with `--delete-data` if you gave it. |
| `The install of ... is unfinished; finish it first` (steps 7, 8 and 9) | runtime user | Nothing was changed. Run `myproduct` without a component name (with `--environment prod1` if you used it), then the command that stopped. If that component never starts, see "If a component never starts" in step 9. |
| `... is still required by: ...` (step 9) | runtime user | Nothing was stopped. Remove the named components first, then repeat the command. |
| `... was already uninstalled and its data kept` (step 9) | runtime user | Nothing was deleted. To delete the data, install the component again ("To install it again" in step 9), then remove it with `--delete-data`. |
| `The remaining ... packages are kept: ...` (step 9) | runtime user, then administrator | The text after it says what the runtime user must do first, for example `myproduct --uninstall <component>`. If an operation is unfinished, repeat exactly the command that was interrupted, with the same `--environment` or `--delete-data`. Then the administrator repeats the command. |
| `The state of ... could not be checked as produser` (step 9) | administrator | The message says whether packages remain. Run the `systemctl status` command it names, then the same `--remove` command again; it is safe also when no package is left. If it stays, ask for help (see below). |
| `... is not installed, so there is nothing to uninstall` (step 9) | runtime user | No component was uninstalled. If only its packages must go, install it first (step 7; with an environment file, use `--environment`), then uninstall it. |
| `No myproduct release of ... is installed` (step 9) | runtime user, administrator | Check the name. If its package was removed before the uninstall was finished, the administrator installs the package again (step 3), then repeat the command. |
| `... is required by ..., whose packages are still installed` (step 9) | runtime user, then administrator | Nothing was removed. Uninstall and remove the named components first. |
| `... is older than ..., which was uninstalled here, and its data is still here` (step 7) | supplier | No component was installed. Deliver the named version and build, or a newer one. If the older version is what you want, see "Go back to an older version" in step 9. |
| `... no listed component owns ...` (step 7) | runtime user | Nothing was changed. The environment file still has a line for a component that is not under `components:`. If you removed that component, delete the line it names and the others that begin with the same `ApiResources__<number>__` (step 9). Otherwise ask the supplier for a corrected file. |
| `... is still running (...)`, `... pods of it are left (...)` or `Cannot check whether pods of ... are left` (step 9) | runtime user | Run the same command again. If it stays, ask for help (see below). |
| `Deleting the data of ... is unfinished` | runtime user | Run the command it names; it deletes all the component's data, and nothing else can be done before it is finished. If you moved or restored its data, or used another command than those in this manual, ask for help first. |
| `The uninstall of ... was started with ...` or `... without --delete-data` (step 9) | runtime user | Nothing was changed. Repeat the uninstall as it was started. |
| `The data of ... and ... cannot be told apart` (step 3 or 7) | supplier | No component was installed. An earlier component on this server has a name that overlaps with a new one. Send the message to the supplier, who gives the new component another name. |
| `The components produser uninstalled could not be read ...` (step 3) | administrator | No release was installed. Ask for help (see below); do not delete the files it names. |
| `No ... release package of ... is installed, but ...` (step 9) | administrator | The packages are gone, but the runtime user's part is not as expected. If the runtime user has begun to install the component again, install its package with step 3; then the runtime user repeats the last command. Otherwise ask for help (see below). |
| `... these volumes remain: ...` (step 9) | runtime user | The component is removed, but not all its data. Run the same command again; if it stays, ask for help (see below). |
| `WARNING: ... holds delivered files that the next install of ... uses` (step 9) | runtime user | Leave them if they belong to the next installation; otherwise remove them, for example `rm -r /var/lib/myproduct/incoming/<component>`. |
| `WARNING: older releases kept ...` | administrator | Normal before the runtime user's first `myproduct`; a later step 3 removes them. If it repeats afterwards, ask for help with the reason it names; the releases are kept. |
| `WARNING: ... holds delivered files that <component> does not use yet` | runtime user | A file there is new, differs from the one in `/var/lib/myproduct/state/`, or belongs to a component that was uninstalled. Run the command it names, `myproduct <component>` (with an environment file, `myproduct --environment prod1 <component>`). |
| `WARNING: the delivered files in ... could not be checked: ...` | runtime user | The components keep running, and the files that could not be checked were left there. Do what the text after the colon says. If it only gives a reason, such as `Permission denied`, ask the administrator to check who owns that directory and its files: it must be the runtime user. Then run the same command again. |
| `... is left after removing ...` or `... has no installed release package` | administrator, supplier | Files that no package owns remain in a release folder; every later step 3 stops here until it is resolved. Ask the supplier before deleting anything. |

### Change a line with vi

`vi` shows the file, but does not take text until you ask it to. With
`subj_cache_size` as the example:

1. Type `/subj_cache_size` and press Enter. The cursor goes to the first match. A
   line that begins with `#` is only a comment; type `n` for the next match.
2. Type `cc`. The line is emptied. Type the new line, `subj_cache_size = 16381`.
   If no line matched, type `G` and then `o` instead, for a new line at the end.
   In a file whose name ends in `.yaml`, the spaces at the start of a line are part
   of its meaning: note how many there are before `cc`, and make sure the new line
   begins with just as many.
3. Press Esc, type `:wq` and press Enter. The file is saved, and you are back at
   the command line.

If something went wrong, press Esc, type `:q!` and press Enter: nothing is saved,
and you can start again.

### Repair the tools

Only when `sudo myproduct-admin` itself does not start (for example
`command not found`, or a Python error instead of `ERROR:`), or when step 2
was interrupted or listed something unexpected. First go to the delivery
(step 1). The commands below are for a medium; for a copied delivery write
`./myproduct-tools.rpm` instead of `/mnt/myproduct-tools.rpm`. What is
installed:

<!-- operator: tools-version -->
```sh
rpm -q myproduct-tools
```

What was delivered:

<!-- operator: tools-file-version -->
```sh
rpm -qp /mnt/myproduct-tools.rpm
```

Both print a name with the version in it. If both print
`myproduct-tools-1.4.0-1.noarch`, for example, they are the same version;
`myproduct-tools-1.10.0-1.noarch` is newer than that, since 10 is more than 4.

| What is installed | Then |
| --- | --- |
| `package myproduct-tools is not installed` | step 2 |
| the same line as for the delivered file | the command below |
| an older version than the delivered file | step 2: this checked case is the exception to its warning (answer `y` when dnf lists only `myproduct-tools`, under `Upgrading:`) |
| two lines, or a newer version than the delivered file | stop; ask the supplier |
| anything else, or either command prints an error or another name than `myproduct-tools` | stop; ask for help |

Step 2 does not repair tools of the same version (dnf reports `Nothing to
do`); the command below does. Its `--setopt=localpkg_gpgcheck=0` lets dnf take
the unsigned file also where signing is required. **On such a server, stop unless
the security administrator has accepted unsigned packages for the whole
installation, step 3 included** (see "Before you begin").

<!-- operator: tools-reinstall -->
```sh
sudo dnf --disablerepo='*' --setopt=localpkg_gpgcheck=0 reinstall /mnt/myproduct-tools.rpm
```

Answer `y` if `myproduct-tools` is the only package listed, under
`Reinstalling:`. Then repeat step 3.

### Unsigned packages where signing is required

Only when dnf in step 2 printed `Package myproduct-tools.rpm is not signed`,
**and** the security administrator has accepted unsigned packages for the whole
installation, step 3 included. Do not change the server's settings. Use this line instead of the one in step 2, on a new server or
where the table above sends you to step 2, and answer as step 2 says:

<!-- operator: tools-exception -->
```sh
sudo dnf --disablerepo='*' --setopt=localpkg_gpgcheck=0 install /mnt/myproduct-tools.rpm
```

If the package is still refused, stop and ask the security administrator. Do
not try other options.

## Asking for help

Send the step number, the command and the `[OK]`, `WARNING:` and `ERROR:`
lines it printed. Below
`Preflight stopped before any component or server setting was changed:`, send also
the lines that begin with `-`: they hold the reason. This product's own lines
name files and settings, not passwords or keys, but read every line before you send
it: leave out anything private, and lines from other programs that you do not understand. If a
message says that something is not shown, do not add it. The administrator
can add the product's start and result lines:

<!-- operator: help-journal -->
```sh
sudo journalctl -t myproduct -n 30 --no-pager
```

Each line names a command, or a part of one such as `prepare-host` or `install`, and
then `started`, `completed`, `failed` or `interrupted`, sometimes with more after it;
send only such lines. If the command is not among them, write a larger number than
`30`. Every line names your server, and some name accounts, directories or the
environment: replace those names first. If you are in doubt, leave the journal out.

Do not send `config.yaml`, credential files, the output of `podman inspect`,
the contents of a file a message names, or a complete journal.
