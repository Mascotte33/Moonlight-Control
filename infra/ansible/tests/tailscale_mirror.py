import datetime
import functools
import hashlib
import re
import shutil
import time
import urllib.request
from pathlib import Path

from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509.oid import ExtendedKeyUsageOID, NameOID

HOSTNAME = "pkgs.tailscale.com"
SUITE = "stable/ubuntu"
PACKAGES = ("tailscale", "tailscale-archive-keyring")
CACHE = Path.home() / ".cache" / "mlc-tailscale-mirror"


def download(url: str, dest: Path, tries: int = 10, wait: float = 6) -> bytes:
    for attempt in range(tries):
        try:
            with urllib.request.urlopen(url, timeout=30) as response:  # noqa: S310 - fixed https URL
                data = response.read()
        except OSError:
            if attempt == tries - 1:
                raise
            time.sleep(wait)
            continue
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_bytes(data)
        return data
    raise AssertionError("unreachable")


def char_order(c: str) -> int:
    if c == "~":
        return -1
    if c.isalpha():
        return ord(c)
    return ord(c) + 256


def debian_cmp(a: str, b: str) -> int:
    pa = re.findall(r"(\D*)(\d*)", a)
    pb = re.findall(r"(\D*)(\d*)", b)
    width = max(len(pa), len(pb))
    pa += [("", "")] * (width - len(pa))
    pb += [("", "")] * (width - len(pb))
    for (sa, na), (sb, nb) in zip(pa, pb, strict=True):
        ka = [char_order(c) for c in sa] + [0]
        kb = [char_order(c) for c in sb] + [0]
        if ka != kb:
            return -1 if ka < kb else 1
        if int(na or 0) != int(nb or 0):
            return -1 if int(na or 0) < int(nb or 0) else 1
    return 0


def newest(index: str, name: str) -> tuple[str, str]:
    found = []
    for stanza in index.split("\n\n"):
        fields = dict(re.findall(r"^([\w-]+): (.*)$", stanza, re.M))
        if fields.get("Package") == name:
            found.append((fields["Version"], fields["Filename"], fields["SHA256"]))
    if not found:
        raise LookupError(f"{name} is not in the Tailscale index")
    by_version = functools.cmp_to_key(lambda x, y: debian_cmp(x[0], y[0]))
    _, filename, sha256 = max(found, key=by_version)
    return filename, sha256


def cached_package(filename: str, sha256: str) -> Path:
    path = CACHE / Path(filename).name
    if path.exists() and hashlib.sha256(path.read_bytes()).hexdigest() == sha256:
        return path
    data = download(f"https://{HOSTNAME}/{SUITE}/{filename}", path)
    if hashlib.sha256(data).hexdigest() != sha256:
        path.unlink()
        raise ValueError(f"{filename} does not match the sha256 in the signed index")
    return path


def fill(root: Path, codename: str) -> None:
    base = root / SUITE
    upstream = f"https://{HOSTNAME}/{SUITE}"
    download(f"{upstream}/{codename}.noarmor.gpg", base / f"{codename}.noarmor.gpg")
    download(f"{upstream}/dists/{codename}/InRelease", base / "dists" / codename / "InRelease")
    index = ""
    for arch in ("amd64", "all"):
        for name in ("Packages", "Packages.gz"):
            path = f"dists/{codename}/main/binary-{arch}/{name}"
            data = download(f"{upstream}/{path}", base / path)
            if name == "Packages":
                index += data.decode() + "\n\n"
    for package in PACKAGES:
        filename, sha256 = newest(index, package)
        (base / filename).parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(cached_package(filename, sha256), base / filename)


def certificates(dest: Path) -> None:
    now = datetime.datetime.now(datetime.UTC)
    ca_key = ec.generate_private_key(ec.SECP256R1())
    ca_name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "mlc tailscale lab CA")])
    ca = (
        x509.CertificateBuilder()
        .subject_name(ca_name)
        .issuer_name(ca_name)
        .public_key(ca_key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - datetime.timedelta(days=1))
        .not_valid_after(now + datetime.timedelta(days=2))
        .add_extension(x509.BasicConstraints(ca=True, path_length=0), critical=True)
        .add_extension(
            x509.KeyUsage(
                digital_signature=True,
                content_commitment=False,
                key_encipherment=False,
                data_encipherment=False,
                key_agreement=False,
                key_cert_sign=True,
                crl_sign=True,
                encipher_only=False,
                decipher_only=False,
            ),
            critical=True,
        )
        .add_extension(x509.SubjectKeyIdentifier.from_public_key(ca_key.public_key()), False)
        .sign(ca_key, hashes.SHA256())
    )
    key = ec.generate_private_key(ec.SECP256R1())
    server = (
        x509.CertificateBuilder()
        .subject_name(x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, HOSTNAME)]))
        .issuer_name(ca_name)
        .public_key(key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - datetime.timedelta(days=1))
        .not_valid_after(now + datetime.timedelta(days=2))
        .add_extension(x509.SubjectAlternativeName([x509.DNSName(HOSTNAME)]), critical=False)
        .add_extension(x509.BasicConstraints(ca=False, path_length=None), critical=True)
        .add_extension(x509.ExtendedKeyUsage([ExtendedKeyUsageOID.SERVER_AUTH]), critical=False)
        .add_extension(
            x509.AuthorityKeyIdentifier.from_issuer_public_key(ca_key.public_key()), False
        )
        .sign(ca_key, hashes.SHA256())
    )
    dest.mkdir(parents=True, exist_ok=True)
    (dest / "ca.crt").write_bytes(ca.public_bytes(serialization.Encoding.PEM))
    (dest / "server.crt").write_bytes(server.public_bytes(serialization.Encoding.PEM))
    (dest / "server.key").write_bytes(
        key.private_bytes(
            serialization.Encoding.PEM,
            serialization.PrivateFormat.PKCS8,
            serialization.NoEncryption(),
        )
    )
