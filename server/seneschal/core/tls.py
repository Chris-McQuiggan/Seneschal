"""The core's TLS certificate (ADR-012, ADR-023).

Unless the administrator configures a certificate, the core makes a self-signed ECDSA P-256
certificate on first start, for its host name, `localhost` and the addresses it finds, and keeps
it in `tls/` in the data directory. Clients pin it; the panel shows its fingerprint.
"""

from __future__ import annotations

import ipaddress
import logging
import os
import socket
import ssl
from collections.abc import Iterable
from dataclasses import dataclass
from pathlib import Path

from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509.oid import NameOID
from whenever import Instant, TimeDelta

log = logging.getLogger(__name__)

VALID_DAYS = 3650
CERT_NAME = "certificate.pem"
KEY_NAME = "key.pem"


@dataclass(frozen=True)
class Certificate:
    cert_path: Path
    key_path: Path
    fingerprint: str  # SHA-256 of the DER certificate, colon-separated hex
    self_signed: bool  # made by Seneschal, not configured by the administrator
    new: bool = False  # made at this start


def fingerprint(cert_pem: bytes) -> str:
    cert = x509.load_pem_x509_certificate(cert_pem)
    return cert.fingerprint(hashes.SHA256()).hex(":").upper()


def local_names() -> tuple[list[str], list[str]]:
    """This host's name and addresses, for the certificate's subject alternative names."""
    names = {"localhost"}
    host = socket.gethostname()
    if host:
        names.add(host)
    addresses = {"127.0.0.1", "::1"}
    try:
        for info in socket.getaddrinfo(host, None):
            addresses.add(str(info[4][0]).split("%")[0])
    except OSError:
        pass
    return sorted(names), sorted(addresses)


def generate(directory: Path, names: Iterable[str], addresses: Iterable[str]) -> Certificate:
    """Make a self-signed certificate and its key in `directory`."""
    key = ec.generate_private_key(ec.SECP256R1())
    names = list(dict.fromkeys(names))
    common = names[0] if names else "seneschal"
    subject = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, common)])
    alternatives: list[x509.GeneralName] = [x509.DNSName(n) for n in names]
    for address in addresses:
        try:
            alternatives.append(x509.IPAddress(ipaddress.ip_address(address)))
        except ValueError:
            continue
    now = Instant.now()
    cert = (
        x509.CertificateBuilder()
        .subject_name(subject)
        .issuer_name(subject)
        .public_key(key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before((now - TimeDelta(minutes=5)).to_stdlib())
        .not_valid_after((now + TimeDelta(hours=24 * VALID_DAYS)).to_stdlib())
        .add_extension(x509.SubjectAlternativeName(alternatives), critical=False)
        .add_extension(x509.BasicConstraints(ca=False, path_length=None), critical=True)
        .add_extension(
            x509.ExtendedKeyUsage([x509.oid.ExtendedKeyUsageOID.SERVER_AUTH]), critical=False
        )
        .sign(key, hashes.SHA256())
    )
    directory.mkdir(parents=True, exist_ok=True)
    key_path = directory / KEY_NAME
    cert_path = directory / CERT_NAME
    key_pem = key.private_bytes(
        serialization.Encoding.PEM,
        serialization.PrivateFormat.PKCS8,
        serialization.NoEncryption(),
    )
    fd = os.open(key_path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "wb") as f:
        f.write(key_pem)
    cert_pem = cert.public_bytes(serialization.Encoding.PEM)
    cert_path.write_bytes(cert_pem)
    return Certificate(cert_path, key_path, fingerprint(cert_pem), self_signed=True, new=True)


def ensure(
    directory: Path,
    configured: tuple[Path, Path] | None = None,
    names: Iterable[str] = (),
) -> Certificate:
    """The configured certificate, the one made before, or a new one."""
    if configured is not None:
        cert_path, key_path = configured
        return Certificate(cert_path, key_path, fingerprint(cert_path.read_bytes()), False)
    cert_path, key_path = directory / CERT_NAME, directory / KEY_NAME
    if cert_path.exists() and key_path.exists():
        return Certificate(cert_path, key_path, fingerprint(cert_path.read_bytes()), True)
    found_names, addresses = local_names()
    cert = generate(directory, [*names, *found_names], addresses)
    log.info("made a self-signed TLS certificate, fingerprint %s", cert.fingerprint)
    return cert


def server_context(cert: Certificate) -> ssl.SSLContext:
    context = ssl.create_default_context(ssl.Purpose.CLIENT_AUTH)
    context.minimum_version = ssl.TLSVersion.TLSv1_2
    context.load_cert_chain(cert.cert_path, cert.key_path)
    return context
