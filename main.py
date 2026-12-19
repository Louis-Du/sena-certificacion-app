import os
import socket
import uvicorn

if __name__ == "__main__":
    from app.runtime import data_dir
    from app.services.tls import ensure_local_certificate

    port = int(os.environ.get("PORT", 3000))
    host = os.environ.get("HOST", "127.0.0.1")
    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    sock.bind((host, port))
    sock.listen(128)

    cert_dir = data_dir() / "tls"
    cert_path, key_path = ensure_local_certificate(cert_dir)
    config = uvicorn.Config(
        "app.main:app",
        host=None,
        port=None,
        log_level="info",
        ssl_certfile=str(cert_path),
        ssl_keyfile=str(key_path),
    )
    server = uvicorn.Server(config)
    server.run(sockets=[sock])
