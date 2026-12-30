"""The token-signing PFX: check a delivered one, or make one with OpenSSL.

A SECRET_FILES source with `certificate: signing-pfx` names one PFX file. Its
directory also holds PASSWORD_FILE, the password the application opens the PFX
with, which is always delivered. provision() then uses the first of:

1. the PFX itself: checked and kept byte for byte;
2. a delivered PEM pair with the same name (.crt and .key): exported;
3. nothing: a new key with a self-signed certificate. The certificate only
   carries the public key to the clients, through the application's own HTTPS
   address, so no CA is involved.

Only the PFX is written, in one step, so an interrupted run leaves either no
PFX or a complete one. Passwords and keys never reach the command line or a
message: OpenSSL reads the password from its file, and its output is not shown.
"""

import os
import subprocess
import tempfile
from pathlib import Path

from . import common

SIGNING_PFX = "signing-pfx"
PASSWORD_FILE = "pfx-password"
# Nothing renews the certificate, so it must outlive the installation's
# ordinary life: an expired one stops the install.
DAYS = 3650
# A complete configuration, so the host's openssl.cnf adds no extensions.
REQUEST = """[req]
prompt = no
distinguished_name = name
x509_extensions = extensions
[name]
CN = {name}
[extensions]
basicConstraints = critical,CA:FALSE
keyUsage = critical,digitalSignature
"""


def openssl(*arguments, **options):
    """OpenSSL's output, or None when it refuses; its messages are not shown."""
    try:
        result = subprocess.run(  # noqa: UP022 - Python 3.6
            ["openssl"] + [str(argument) for argument in arguments],
            input=options.get("data", b""),
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            check=False,
        )
    except FileNotFoundError:
        raise common.DeployError(
            "Missing the openssl command, which checks and makes the signing PFX; "
            "the administrator installs the OS package openssl"
        ) from None
    except OSError as error:
        raise common.DeployError(
            f"The host refused to run openssl ({error.strerror}); the security "
            "administrator checks SELinux and fapolicyd"
        ) from None
    return result.stdout if result.returncode == 0 else None


def check_inputs(pfx):
    """The delivered files are there and private; reads no contents.

    Returns whether a PEM pair must be exported (no PFX, but a pair).
    """
    password = pfx.parent / PASSWORD_FILE
    key = pfx.with_suffix(".key")
    for path in (password, pfx, key, pfx.with_suffix(".crt")):
        if path.is_symlink():
            raise common.DeployError(f"{path} is a link; put the file itself there")
    for path in (password, pfx, key):
        if path.exists() and path.stat().st_mode & 0o077:
            raise common.DeployError(
                f"Other accounts may read {path}; run chmod 600 {path}"
            )
    if not password.is_file():
        raise common.DeployError(
            f"Missing {password}; deliver the password the application opens "
            f"{pfx.name} with, on one line"
        )
    if pfx.exists():
        if not pfx.is_file():
            raise common.DeployError(f"{pfx} is not a regular file")
        return False
    pair = [pfx.with_suffix(suffix) for suffix in (".crt", ".key")]
    missing = [path for path in pair if not path.is_file()]
    if len(missing) == 1:
        raise common.DeployError(
            f"Missing {missing[0]}; deliver both {pair[0].name} and {pair[1].name}, "
            f"or neither to have {pfx.name} made here"
        )
    return not missing


def check_password(path):
    """One nonempty line, as OpenSSL reads it; the value is never shown."""
    data = path.read_bytes()
    value = data[:-1] if data.endswith(b"\n") else data
    if not value or len(value) > 1023 or any(c in value for c in b"\n\r\0"):
        raise common.DeployError(
            f"{path} must hold the password as one line, without Windows line endings"
        )


def check_certificate(pem, key, where):
    """The certificate in pem belongs to the private key and has not expired."""
    public = openssl("x509", "-noout", "-pubkey", data=pem)
    if public is None or public != openssl(
        "pkey", "-passin", "pass:", "-pubout", data=key
    ):
        raise common.DeployError(
            f"{where}: the certificate and the private key are missing, damaged or "
            "do not belong together"
        )
    if openssl("x509", "-noout", "-checkend", "0", data=pem) is None:
        raise common.DeployError(
            f"{where}: the certificate has expired; deliver a new one, and see "
            '"Replace a certificate" in the manual'
        )


def check_pfx(pfx, password, where):
    content = openssl(
        "pkcs12", "-in", pfx, "-passin", f"file:{password}", "-clcerts", "-nodes"
    )
    if content is None:
        raise common.DeployError(
            f"{where} cannot be opened with {password}; the password is not the "
            "right one, or the file is damaged or in an old format OpenSSL refuses"
        )
    check_certificate(content, content, where)


def check(pfx):
    """Everything delivered for pfx is usable; writes nothing. As check_inputs."""
    export = check_inputs(pfx)
    password = pfx.parent / PASSWORD_FILE
    check_password(password)
    if pfx.exists():
        check_pfx(pfx, password, str(pfx))
    elif export:
        certificate, key = pfx.with_suffix(".crt"), pfx.with_suffix(".key")
        check_certificate(certificate.read_bytes(), key.read_bytes(), str(certificate))
    return export


def provision(pfx, name):
    """Leave a checked PFX at pfx; name becomes the certificate's name."""
    export = check(pfx)
    if pfx.exists():
        return
    password = pfx.parent / PASSWORD_FILE
    certificate, key = pfx.with_suffix(".crt"), pfx.with_suffix(".key")
    key_password, data = "pass:", b""  # A delivered PEM key has none.
    # On the PFX's own file system (0700), so publishing is one link().
    with tempfile.TemporaryDirectory(prefix=".pfx-", dir=str(pfx.parent)) as directory:
        work = Path(directory)
        if not export:
            certificate, key = work / "new.crt", work / "new.key"
            # Encrypted like the PFX: a killed run can leave this file behind.
            # OpenSSL reads one file given twice as two lines, hence stdin.
            key_password, data = "stdin", password.read_bytes()
            request = work / "request.cnf"
            request.write_text(REQUEST.format(name=name), encoding="ascii")
            # fmt: off
            made = openssl(
                "genpkey", "-algorithm", "RSA", "-pkeyopt", "rsa_keygen_bits:2048",
                "-aes-256-cbc", "-pass", f"file:{password}", "-out", key,
            )
            if made is not None:
                made = openssl(
                    "req", "-x509", "-new", "-sha256", "-days", DAYS,
                    "-config", request, "-key", key, "-passin", key_password,
                    "-out", certificate, data=data,
                )
            # fmt: on
            if made is None:
                raise common.DeployError(f"OpenSSL could not make a key for {pfx}")
        new = work / "new.pfx"
        # Explicit algorithms: the defaults differ between OpenSSL versions.
        # fmt: off
        exported = openssl(
            "pkcs12", "-export", "-in", certificate, "-inkey", key,
            "-passin", key_password, "-passout", f"file:{password}", "-out", new,
            "-keypbe", "AES-256-CBC", "-certpbe", "AES-256-CBC", "-macalg", "sha256",
            data=data,
        )
        # fmt: on
        if exported is None:
            raise common.DeployError(f"OpenSSL could not make {pfx}")
        check_pfx(new, password, f"The new {pfx.name}")
        new.chmod(0o600)
        common.synchronize(new)
        try:
            os.link(str(new), str(pfx))
        except FileExistsError:
            raise common.DeployError(
                f"{pfx} appeared while a new one was made; it is kept. Run the "
                "command again"
            ) from None
        common.synchronize(pfx.parent)
