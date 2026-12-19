"""Arranque HTTPS para contenedores o ejecución en servidor.

Genera (o reutiliza) el certificado local en ``data/tls`` y levanta uvicorn con
TLS. Para un dominio público se recomienda un proxy inverso (Caddy/Nginx) que
termine TLS con un certificado confiable; este arranque sirve para uso local o
red interna.
"""

from __future__ import annotations

import os

import uvicorn

from app.services.tls import ensure_local_certificate


def main() -> None:
    host = os.getenv("HOST", "0.0.0.0")
    port = int(os.getenv("PORT", "8000"))
    cert_path, key_path = ensure_local_certificate()
    uvicorn.run(
        "app.main:app",
        host=host,
        port=port,
        ssl_certfile=str(cert_path),
        ssl_keyfile=str(key_path),
        log_level=os.getenv("LOG_LEVEL", "info"),
    )


if __name__ == "__main__":
    main()
