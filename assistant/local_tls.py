from __future__ import annotations

import argparse
import ipaddress
import json
import os
import secrets
from datetime import datetime, timedelta, timezone
from pathlib import Path

from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from cryptography.hazmat.primitives.serialization import pkcs12
from cryptography.x509.oid import ExtendedKeyUsageOID, NameOID


def write_private(path: Path, data: bytes) -> None:
    path.write_bytes(data)
    try:
        os.chmod(path, 0o600)
    except OSError:
        pass


def issue_certificate(
    ca_key: rsa.RSAPrivateKey,
    ca_certificate: x509.Certificate,
    common_name: str,
) -> tuple[rsa.RSAPrivateKey, x509.Certificate]:
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    now = datetime.now(timezone.utc)
    subject = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, common_name)])
    certificate = (
        x509.CertificateBuilder()
        .subject_name(subject)
        .issuer_name(ca_certificate.subject)
        .public_key(key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - timedelta(minutes=1))
        .not_valid_after(now + timedelta(days=30))
        .add_extension(
            x509.SubjectAlternativeName(
                [x509.IPAddress(ipaddress.ip_address("127.0.0.1")),
                 x509.DNSName("localhost")]
            ),
            critical=False,
        )
        .add_extension(x509.SubjectKeyIdentifier.from_public_key(key.public_key()),
                       critical=False)
        .add_extension(
            x509.AuthorityKeyIdentifier.from_issuer_public_key(ca_key.public_key()),
            critical=False,
        )
        .add_extension(x509.BasicConstraints(ca=False, path_length=None), critical=True)
        .add_extension(
            x509.ExtendedKeyUsage([ExtendedKeyUsageOID.SERVER_AUTH]), critical=False
        )
        .sign(ca_key, hashes.SHA256())
    )
    return key, certificate


def generate(output: Path, replace: bool = False) -> None:
    output.mkdir(parents=True, exist_ok=True)
    secret_path = output / "secrets.json"
    if secret_path.exists() and not replace:
        raise SystemExit("T1 TLS materials already exist. Stop services before rotation.")

    ca_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    now = datetime.now(timezone.utc)
    ca_name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "ApprovaPlat T1 local CA")])
    ca_certificate = (
        x509.CertificateBuilder()
        .subject_name(ca_name)
        .issuer_name(ca_name)
        .public_key(ca_key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - timedelta(minutes=1))
        .not_valid_after(now + timedelta(days=30))
        .add_extension(x509.BasicConstraints(ca=True, path_length=0), critical=True)
        .add_extension(x509.SubjectKeyIdentifier.from_public_key(ca_key.public_key()),
                       critical=False)
        .add_extension(x509.KeyUsage(
            digital_signature=True, content_commitment=False, key_encipherment=False,
            data_encipherment=False, key_agreement=False, key_cert_sign=True,
            crl_sign=True, encipher_only=False, decipher_only=False,
        ), critical=True)
        .sign(ca_key, hashes.SHA256())
    )
    java_key, java_certificate = issue_certificate(ca_key, ca_certificate, "approvaplat-java")
    assistant_key, assistant_certificate = issue_certificate(
        ca_key, ca_certificate, "approvaplat-assistant"
    )

    ca_pem = ca_certificate.public_bytes(serialization.Encoding.PEM)
    write_private(output / "ca.pem", ca_pem)
    write_private(output / "java-cert.pem", java_certificate.public_bytes(serialization.Encoding.PEM))
    write_private(output / "assistant-cert.pem", assistant_certificate.public_bytes(serialization.Encoding.PEM))
    write_private(output / "assistant-key.pem", assistant_key.private_bytes(
        serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
        serialization.NoEncryption(),
    ))

    password = secrets.token_urlsafe(32)
    java_store = pkcs12.serialize_key_and_certificates(
        b"approvaplat-private", java_key, java_certificate, [ca_certificate],
        serialization.BestAvailableEncryption(password.encode()),
    )
    write_private(output / "java.p12", java_store)

    values = {
        "keystorePassword": password,
        "javaServiceKey": secrets.token_urlsafe(48),
        "deliveryServiceKey": secrets.token_urlsafe(48),
    }
    write_private(secret_path, json.dumps(values).encode("utf-8"))


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("output", type=Path)
    parser.add_argument("--replace", action="store_true")
    arguments = parser.parse_args()
    generate(arguments.output, arguments.replace)
