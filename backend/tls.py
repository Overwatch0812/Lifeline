"""
HTTPS for the gateway link (phone -> laptop), so nothing crosses the Wi-Fi in plain text.

The laptop makes its own certificate once (no internet, no certificate authority needed):
    backend/keys/gateway_tls_key.pem   SECRET private key (backend/keys/ is never committed)
    backend/keys/gateway_tls_cert.pem  the certificate (public)
The app is built with the certificate's SHA-256 fingerprint (app/build.gradle.kts) and accepts ONLY
this certificate: a look-alike laptop on the same Wi-Fi cannot read or answer the gateway's traffic.
A new certificate (deleted key folder) means rebuilding the app, like the warning key.
"""
from __future__ import annotations

import datetime
import hashlib
import ipaddress
import os
from pathlib import Path

from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509.oid import NameOID

KEY_DIR = Path(os.environ.get("LIFELINE_KEY_DIR") or Path(__file__).parent / "keys")
KEY_FILE = KEY_DIR / "gateway_tls_key.pem"
CERT_FILE = KEY_DIR / "gateway_tls_cert.pem"


def ensure() -> tuple[Path, Path]:
    """The certificate and key files, created on the first call."""
    if KEY_FILE.exists() and CERT_FILE.exists():
        return CERT_FILE, KEY_FILE
    KEY_DIR.mkdir(parents=True, exist_ok=True)
    key = ec.generate_private_key(ec.SECP256R1())
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "LifeLine command post")])
    now = datetime.datetime.now(datetime.timezone.utc)
    cert = (x509.CertificateBuilder()
            .subject_name(name).issuer_name(name)
            .public_key(key.public_key())
            .serial_number(x509.random_serial_number())
            .not_valid_before(now - datetime.timedelta(days=1))
            .not_valid_after(now + datetime.timedelta(days=3650))
            .add_extension(x509.SubjectAlternativeName([
                x509.DNSName("localhost"), x509.IPAddress(ipaddress.ip_address("127.0.0.1"))]), critical=False)
            .add_extension(x509.BasicConstraints(ca=False, path_length=None), critical=True)
            .sign(key, hashes.SHA256()))
    KEY_FILE.write_bytes(key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                                           serialization.NoEncryption()))
    try:
        os.chmod(KEY_FILE, 0o600)
    except OSError:
        pass
    CERT_FILE.write_bytes(cert.public_bytes(serialization.Encoding.PEM))
    return CERT_FILE, KEY_FILE


def fingerprint() -> str:
    """SHA-256 of the certificate (DER), hex: what the app pins."""
    cert = x509.load_pem_x509_certificate(CERT_FILE.read_bytes())
    return hashlib.sha256(cert.public_bytes(serialization.Encoding.DER)).hexdigest()
