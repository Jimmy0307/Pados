# SPDX-License-Identifier: AGPL-3.0-only
"""Encrypted transport between this computer and a compute node.

A node makes one self-signed certificate. The person carries its SHA-256 fingerprint to the controller inside the join
code, and from then on exactly that certificate is trusted for that node: no public CA, no host name, no trust on first
use. The key exchange and the certificate check are OpenSSL's; this module only says which certificate is accepted.

Plain HTTP is used for this computer only. The refusal is in the factory every production client is built with, so an
older registration with ``http://192.168...`` is refused before the credential is sent.
"""
from __future__ import annotations

import datetime as dt
import hashlib
import ipaddress
import os
import socket
import ssl
from collections.abc import Iterable
from dataclasses import dataclass
from pathlib import Path

import httpx
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509.oid import ExtendedKeyUsageOID, NameOID

from pados.compute_node.bounded_http import BoundedTransport
from pados.compute_node.config import is_loopback_host
from pados.identity import fs_security

CERTIFICATE_NAME = "node-tls-certificate.pem"
PRIVATE_KEY_NAME = "node-tls-private-key.pem"
CERTIFICATE_DAYS = 1825
MAX_CERTIFICATE_CHARS = 8_192


class TransportRefused(PermissionError):
    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


@dataclass(frozen=True)
class NodeTls:
    certificate: Path
    private_key: Path
    fingerprint: str


def certificate_fingerprint(pem: str) -> str:
    """SHA-256 of the certificate itself (DER), as browsers and ``openssl x509 -fingerprint`` show it."""
    try:
        certificate = x509.load_pem_x509_certificate(pem.encode("ascii"))
    except (ValueError, UnicodeEncodeError):
        raise TransportRefused("NODE_CERTIFICATE_INVALID") from None
    return certificate.fingerprint(hashes.SHA256()).hex()


def _names(hosts: Iterable[str]) -> list[x509.GeneralName]:
    names: list[x509.GeneralName] = []
    for host in dict.fromkeys(hosts):
        try:
            names.append(x509.IPAddress(ipaddress.ip_address(host)))
        except ValueError:
            names.append(x509.DNSName(host))
    return names


def create_certificate(directory: Path, *, hosts: Iterable[str], now: dt.datetime | None = None) -> NodeTls:
    """A new key and self-signed certificate in ``directory``; existing files are never replaced."""
    started = now or dt.datetime.now(dt.UTC)
    key = ec.generate_private_key(ec.SECP256R1())
    subject = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "PADOS compute node")])
    identifier = x509.SubjectKeyIdentifier.from_public_key(key.public_key())
    certificate = (
        x509.CertificateBuilder().subject_name(subject).issuer_name(subject).public_key(key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(started - dt.timedelta(minutes=5))
        .not_valid_after(started + dt.timedelta(days=CERTIFICATE_DAYS))
        .add_extension(x509.SubjectAlternativeName(_names(hosts)), critical=False)
        .add_extension(x509.BasicConstraints(ca=False, path_length=None), critical=True)
        .add_extension(x509.ExtendedKeyUsage([ExtendedKeyUsageOID.SERVER_AUTH]), critical=False)
        .add_extension(identifier, critical=False)
        .add_extension(x509.AuthorityKeyIdentifier.from_issuer_subject_key_identifier(identifier), critical=False)
        .sign(key, hashes.SHA256()))
    pem = certificate.public_bytes(serialization.Encoding.PEM)
    private = key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                                serialization.NoEncryption())
    files = NodeTls(directory / CERTIFICATE_NAME, directory / PRIVATE_KEY_NAME, certificate_fingerprint(pem.decode()))
    for path, content in ((files.private_key, private), (files.certificate, pem)):
        with os.fdopen(fs_security.create_private_file(path), "wb") as stream:
            stream.write(content)
    return files


def fetch_certificate(host: str, port: int, *, expected_fingerprint: str, timeout: float = 5.0) -> str:
    """The certificate the node presents, only if it is the one the join code names. Nothing is sent to it."""
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    context.minimum_version = ssl.TLSVersion.TLSv1_2
    context.check_hostname = False
    context.verify_mode = ssl.CERT_NONE  # compared with the expected fingerprint below, before anything is trusted
    try:
        with socket.create_connection((host, port), timeout=timeout) as raw, context.wrap_socket(raw) as secure:
            der = secure.getpeercert(binary_form=True) or b""
    except (OSError, ssl.SSLError):
        raise TransportRefused("NODE_NOT_REACHABLE") from None
    if hashlib.sha256(der).hexdigest() != expected_fingerprint.lower():
        raise TransportRefused("NODE_CERTIFICATE_MISMATCH")
    return ssl.DER_cert_to_PEM_cert(der)


def pinned_context(certificate_pem: str) -> ssl.SSLContext:
    """Trusts exactly this certificate. The host name is not checked: the certificate is the identity."""
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    context.minimum_version = ssl.TLSVersion.TLSv1_2
    context.check_hostname = False
    context.verify_mode = ssl.CERT_REQUIRED
    context.load_verify_locations(cadata=certificate_pem)
    return context


def transport_refusal(endpoint: str) -> str | None:
    url = httpx.URL(endpoint)
    return None if url.scheme == "https" or is_loopback_host(url.host) else "NODE_TRANSPORT_NOT_ENCRYPTED"


def node_http(endpoint: str, certificate_pem: str | None = None) -> httpx.Client:
    """The production client. Proxy settings of the environment are ignored: the credential goes to the node only."""
    refused = transport_refusal(endpoint)
    if refused is not None:
        raise TransportRefused(refused)
    verify: ssl.SSLContext | bool = pinned_context(certificate_pem) if certificate_pem else True
    return httpx.Client(base_url=endpoint, transport=BoundedTransport(httpx.HTTPTransport(verify=verify, trust_env=False)),
                        trust_env=False, follow_redirects=False)
