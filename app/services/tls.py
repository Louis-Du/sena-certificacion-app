"""Certificado TLS local para servir la aplicación por HTTPS en 127.0.0.1.

La aplicación de escritorio (``demo.py``) y el lanzador de desarrollo
(``main.py``) generan un certificado autofirmado propio en ``data/tls`` y lo
pasan a ``uvicorn`` mediante ``ssl_certfile``/``ssl_keyfile``. Así todas las
peticiones (inicio de sesión del administrador, validación y confirmación de
formularios, descargas) viajan cifradas con TLS.

El certificado incluye ``localhost`` y ``127.0.0.1`` en Subject Alternative
Name y se marca como su propia ancla de confianza (``CA:TRUE``) para que los
clientes locales puedan confiar en él con ``ssl.create_default_context(cafile=...)``
sin desactivar la verificación.
"""

from __future__ import annotations

import ipaddress
import os
import ssl
from datetime import datetime, timedelta, timezone
from pathlib import Path

from app.runtime import data_dir

CERT_FILE_NAME = "localhost.crt"
KEY_FILE_NAME = "localhost.key"
CERT_VALIDITY_DAYS = 825


def certificates_dir() -> Path:
    """Directorio donde se guardan el certificado y la clave privada locales."""
    override = os.getenv("SENA_TLS_DIR")
    if override:
        path = Path(override).expanduser().resolve()
    else:
        path = data_dir() / "tls"
    path.mkdir(parents=True, exist_ok=True)
    return path


def _certificate_is_usable(cert_path: Path, key_path: Path) -> bool:
    try:
        from cryptography import x509
        from cryptography.hazmat.primitives import serialization

        cert = x509.load_pem_x509_certificate(cert_path.read_bytes())
        key = serialization.load_pem_private_key(key_path.read_bytes(), password=None)

        cert_public = cert.public_key().public_bytes(
            serialization.Encoding.PEM,
            serialization.PublicFormat.SubjectPublicKeyInfo,
        )
        key_public = key.public_key().public_bytes(
            serialization.Encoding.PEM,
            serialization.PublicFormat.SubjectPublicKeyInfo,
        )
        if cert_public != key_public:
            return False

        expires = getattr(cert, "not_valid_after_utc", None)
        if expires is None:  # cryptography < 42
            expires = cert.not_valid_after.replace(tzinfo=timezone.utc)
        if expires <= datetime.now(timezone.utc) + timedelta(days=1):
            return False

        san = cert.extensions.get_extension_for_class(
            x509.SubjectAlternativeName
        ).value
        dns_names = set(san.get_values_for_type(x509.DNSName))
        ip_addresses = {str(ip) for ip in san.get_values_for_type(x509.IPAddress)}
        return "localhost" in dns_names and "127.0.0.1" in ip_addresses
    except Exception:
        return False


def ensure_local_certificate(
    cert_dir: Path | None = None, *, force: bool = False
) -> tuple[Path, Path]:
    """Devuelve ``(cert_path, key_path)``; los crea si faltan o no son válidos."""
    directory = Path(cert_dir) if cert_dir is not None else certificates_dir()
    directory.mkdir(parents=True, exist_ok=True)
    cert_path = directory / CERT_FILE_NAME
    key_path = directory / KEY_FILE_NAME

    if (
        not force
        and cert_path.is_file()
        and key_path.is_file()
        and _certificate_is_usable(cert_path, key_path)
    ):
        return cert_path, key_path

    from cryptography import x509
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import rsa
    from cryptography.x509.oid import ExtendedKeyUsageOID, NameOID

    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    subject = issuer = x509.Name(
        [
            x509.NameAttribute(NameOID.COMMON_NAME, "localhost"),
            x509.NameAttribute(NameOID.ORGANIZATION_NAME, "SENA Certificacion (local)"),
        ]
    )
    now = datetime.now(timezone.utc)
    cert = (
        x509.CertificateBuilder()
        .subject_name(subject)
        .issuer_name(issuer)
        .public_key(key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - timedelta(minutes=5))
        .not_valid_after(now + timedelta(days=CERT_VALIDITY_DAYS))
        .add_extension(
            x509.SubjectAlternativeName(
                [
                    x509.DNSName("localhost"),
                    x509.IPAddress(ipaddress.ip_address("127.0.0.1")),
                ]
            ),
            critical=False,
        )
        .add_extension(
            x509.BasicConstraints(ca=True, path_length=None), critical=True
        )
        .add_extension(
            x509.KeyUsage(
                digital_signature=True,
                content_commitment=False,
                key_encipherment=True,
                data_encipherment=False,
                key_agreement=False,
                key_cert_sign=True,
                crl_sign=False,
                encipher_only=False,
                decipher_only=False,
            ),
            critical=True,
        )
        .add_extension(
            x509.ExtendedKeyUsage([ExtendedKeyUsageOID.SERVER_AUTH]),
            critical=False,
        )
        .sign(key, hashes.SHA256())
    )

    key_path.write_bytes(
        key.private_bytes(
            serialization.Encoding.PEM,
            serialization.PrivateFormat.TraditionalOpenSSL,
            serialization.NoEncryption(),
        )
    )
    cert_path.write_bytes(cert.public_bytes(serialization.Encoding.PEM))
    try:
        os.chmod(key_path, 0o600)
    except OSError:
        pass
    return cert_path, key_path


def local_ssl_context(cert_path: Path | None = None) -> ssl.SSLContext:
    """Contexto TLS que confía únicamente en el certificado local de la app."""
    if cert_path is None:
        cert_path, _ = ensure_local_certificate()
    return ssl.create_default_context(cafile=str(cert_path))


def local_https_url(port: int, host: str = "127.0.0.1") -> str:
    return f"https://{host}:{port}"
