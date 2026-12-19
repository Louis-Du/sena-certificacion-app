"""Autenticación de administrador: sesión segura, bloqueo de API y hash Argon2."""

from __future__ import annotations

from datetime import timedelta

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from app.database import get_db
from app.main import app
from app.models import AdminSession, AdminUser
from app.services import auth as auth_service

ADMIN = {"username": "admin", "password": "ClaveSegura123!"}


@pytest.fixture
def anon_client(session_factory):
    """Cliente HTTPS sin sesión: permite probar el flujo real de acceso."""

    def override_get_db():
        with session_factory() as session:
            yield session

    app.dependency_overrides[get_db] = override_get_db
    try:
        with TestClient(app, base_url="https://testserver") as test_client:
            test_client.session_factory = session_factory
            yield test_client
    finally:
        app.dependency_overrides.clear()


def _setup_admin(client: TestClient) -> None:
    response = client.post("/api/auth/setup", json=ADMIN)
    assert response.status_code == 201, response.text


def test_root_serves_login_without_session_and_api_is_blocked(anon_client):
    root = anon_client.get("/")
    assert root.status_code == 200
    assert 'id="auth-form"' in root.text
    assert '/static/login.js' in root.text
    assert "app-sidebar" not in root.text

    # Estáticos públicos necesarios para dibujar el acceso.
    assert anon_client.get("/static/login.js").status_code == 200
    assert anon_client.get("/static/login.css").status_code == 200
    assert anon_client.get("/api/version").status_code == 200

    # Toda la API de negocio exige sesión de administrador.
    for method, path in (
        ("get", "/api/learners"),
        ("get", "/api/imports/history"),
        ("get", "/api/sheets/sync"),
        ("get", "/api/indicadores"),
        ("get", "/api/updates/check"),
        ("post", "/api/desktop/show"),
    ):
        response = getattr(anon_client, method)(path)
        assert response.status_code == 401, (method, path, response.status_code)


def test_status_starts_with_needs_setup(anon_client):
    payload = anon_client.get("/api/auth/status").json()

    assert payload["authenticated"] is False
    assert payload["needs_setup"] is True
    assert payload["username"] is None


def test_setup_creates_argon2_admin_and_secure_session_cookie(anon_client):
    response = anon_client.post("/api/auth/setup", json=ADMIN)

    assert response.status_code == 201, response.text
    assert response.json()["username"] == "admin"
    cookie_header = response.headers["set-cookie"].lower()
    assert "sena_session=" in cookie_header
    assert "httponly" in cookie_header
    assert "secure" in cookie_header
    assert "samesite=lax" in cookie_header

    with anon_client.session_factory() as session:
        user = session.scalar(select(AdminUser))
        assert user is not None
        assert user.username == "admin"
        assert user.password_hash != ADMIN["password"]
        assert user.password_hash.startswith("$argon2")
        stored_session = session.scalar(select(AdminSession))
        assert stored_session is not None
        # En la base solo vive el hash SHA-256 del token, no el token de la cookie.
        cookie_value = anon_client.cookies.get("sena_session")
        assert cookie_value
        assert stored_session.token_hash != cookie_value
        assert len(stored_session.token_hash) == 64

    assert anon_client.get("/api/auth/me").json()["username"] == "admin"
    assert anon_client.get("/api/learners").status_code == 200
    root = anon_client.get("/")
    assert "app-sidebar" in root.text


def test_setup_cannot_run_twice_and_validates_credentials(anon_client):
    weak = anon_client.post("/api/auth/setup", json={"username": "admin", "password": "corta"})
    assert weak.status_code == 422

    bad_user = anon_client.post(
        "/api/auth/setup", json={"username": "a d!", "password": ADMIN["password"]}
    )
    assert bad_user.status_code == 422

    _setup_admin(anon_client)
    second = anon_client.post(
        "/api/auth/setup", json={"username": "otro", "password": "OtraClave123!"}
    )
    assert second.status_code == 409
    assert anon_client.get("/api/auth/status").json()["needs_setup"] is False


def test_logout_revokes_session_and_old_cookie_is_rejected(anon_client):
    _setup_admin(anon_client)
    old_cookie = anon_client.cookies.get("sena_session")

    logout = anon_client.post("/api/auth/logout")
    assert logout.status_code == 200
    assert anon_client.get("/api/learners").status_code == 401

    # Aunque un atacante conserve la cookie anterior, el token quedó revocado.
    replay = anon_client.get(
        "/api/learners", headers={"Cookie": f"sena_session={old_cookie}"}
    )
    assert replay.status_code == 401

    # La portada vuelve a mostrar el acceso de administrador.
    assert 'id="auth-form"' in anon_client.get("/").text


def test_login_rejects_wrong_password_and_accepts_correct_one(anon_client):
    _setup_admin(anon_client)
    anon_client.post("/api/auth/logout")

    wrong = anon_client.post(
        "/api/auth/login", json={"username": "admin", "password": "NoEsLaClave"}
    )
    assert wrong.status_code == 401
    assert wrong.json()["detail"] == "Usuario o contraseña incorrectos."
    assert anon_client.get("/api/learners").status_code == 401

    right = anon_client.post("/api/auth/login", json=ADMIN)
    assert right.status_code == 200
    assert right.json()["authenticated"] is True
    assert anon_client.get("/api/learners").status_code == 200


def test_login_is_throttled_after_repeated_failures(anon_client):
    _setup_admin(anon_client)
    anon_client.post("/api/auth/logout")

    for _ in range(auth_service.MAX_FAILED_ATTEMPTS):
        failed = anon_client.post(
            "/api/auth/login", json={"username": "admin", "password": "mala-clave"}
        )
        assert failed.status_code == 401

    blocked = anon_client.post("/api/auth/login", json=ADMIN)
    assert blocked.status_code == 429
    assert "Retry-After" in blocked.headers

    auth_service.reset_login_throttle()
    assert anon_client.post("/api/auth/login", json=ADMIN).status_code == 200


def test_expired_session_is_rejected(anon_client):
    _setup_admin(anon_client)

    with anon_client.session_factory() as session:
        stored = session.scalar(select(AdminSession))
        stored.expires_at = auth_service._utcnow() - timedelta(minutes=1)
        session.commit()

    assert anon_client.get("/api/learners").status_code == 401
    assert anon_client.get("/api/auth/status").json()["authenticated"] is False


def test_internal_token_allows_local_process_without_browser_session(
    anon_client, tmp_path, monkeypatch
):
    monkeypatch.setenv("SENA_DATA_DIR", str(tmp_path))
    token = auth_service.get_internal_token()
    assert token

    headers = {auth_service.INTERNAL_TOKEN_HEADER: token}
    assert anon_client.get("/api/learners", headers=headers).status_code == 200

    bad = {auth_service.INTERNAL_TOKEN_HEADER: "token-invalido"}
    assert anon_client.get("/api/learners", headers=bad).status_code == 401
