"""Certificado TLS local y servidor HTTPS real."""

from __future__ import annotations

import json
import os
import socket
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

import pytest
from cryptography import x509

from app.services.tls import ensure_local_certificate, local_ssl_context

ROOT = Path(__file__).resolve().parents[1]


def _free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


def test_certificate_is_self_signed_with_localhost_and_loopback_san(tmp_path):
    cert_path, key_path = ensure_local_certificate(tmp_path / "tls")

    assert cert_path.is_file()
    assert key_path.is_file()
    cert = x509.load_pem_x509_certificate(cert_path.read_bytes())
    san = cert.extensions.get_extension_for_class(x509.SubjectAlternativeName).value
    assert "localhost" in san.get_values_for_type(x509.DNSName)
    assert "127.0.0.1" in [str(ip) for ip in san.get_values_for_type(x509.IPAddress)]
    assert cert.issuer == cert.subject

    context = local_ssl_context(cert_path)
    assert context.verify_mode.name == "CERT_REQUIRED"
    assert context.check_hostname is True


def test_existing_valid_certificate_is_reused_without_regenerating(tmp_path):
    cert_path, key_path = ensure_local_certificate(tmp_path / "tls")
    first_cert = cert_path.read_bytes()
    first_key = key_path.read_bytes()

    cert_again, key_again = ensure_local_certificate(tmp_path / "tls")

    assert cert_again == cert_path
    assert key_again == key_path
    assert cert_again.read_bytes() == first_cert
    assert key_again.read_bytes() == first_key


def test_corrupt_certificate_is_regenerated(tmp_path):
    directory = tmp_path / "tls"
    ensure_local_certificate(directory)
    (directory / "localhost.crt").write_text("no es un certificado", encoding="utf-8")

    cert_path, _ = ensure_local_certificate(directory)

    cert = x509.load_pem_x509_certificate(cert_path.read_bytes())
    assert cert.subject.rfc4514_string()


def _start_https_server(tmp_path: Path) -> tuple[subprocess.Popen, str, Path]:
    port = _free_port()
    cert_path, key_path = ensure_local_certificate(tmp_path / "tls")
    env = {
        **os.environ,
        "DATABASE_URL": f"sqlite:///{(tmp_path / 'tls.db').as_posix()}",
        "SENA_DATA_DIR": str(tmp_path / "data"),
        "SENA_TLS_DIR": str(tmp_path / "tls"),
    }
    process = subprocess.Popen(
        [
            sys.executable,
            "-m",
            "uvicorn",
            "app.main:app",
            "--host",
            "127.0.0.1",
            "--port",
            str(port),
            "--ssl-certfile",
            str(cert_path),
            "--ssl-keyfile",
            str(key_path),
            "--log-level",
            "warning",
        ],
        cwd=ROOT,
        env=env,
    )
    return process, f"https://127.0.0.1:{port}", cert_path


def test_uvicorn_serves_https_and_rejects_untrusted_certificate(tmp_path):
    process, url, cert_path = _start_https_server(tmp_path)
    try:
        deadline = time.monotonic() + 30
        payload = None
        while time.monotonic() < deadline:
            if process.poll() is not None:
                raise AssertionError("El servidor HTTPS terminó antes de iniciar.")
            try:
                with urllib.request.urlopen(
                    f"{url}/api/version", timeout=2, context=local_ssl_context(cert_path)
                ) as response:
                    assert response.status == 200
                    payload = json.loads(response.read())
                break
            except (urllib.error.URLError, ConnectionError, OSError):
                time.sleep(0.1)
        assert payload is not None and "version" in payload

        # Sin confiar en el certificado local, la verificación TLS debe fallar:
        # confirma que el servidor realmente exige TLS y no entrega HTTP en claro.
        with pytest.raises(urllib.error.URLError):
            urllib.request.urlopen(f"{url}/api/version", timeout=3)
    finally:
        process.terminate()
        try:
            process.wait(timeout=10)
        except subprocess.TimeoutExpired:  # pragma: no cover
            process.kill()


def test_desktop_launcher_smoke_test_runs_over_https(tmp_path):
    env = {
        **os.environ,
        "DATABASE_URL": f"sqlite:///{(tmp_path / 'demo.db').as_posix()}",
        "SENA_DATA_DIR": str(tmp_path / "data"),
        "PORT": "0",
    }
    result = subprocess.run(
        [sys.executable, "demo.py", "--smoke-test"],
        cwd=ROOT,
        env=env,
        capture_output=True,
        text=True,
        timeout=90,
    )
    output = result.stdout + result.stderr
    assert result.returncode == 0, output
    assert "SMOKE_OK" in output
    assert "https://127.0.0.1:" in output
    assert (tmp_path / "data" / "tls" / "localhost.crt").is_file()
