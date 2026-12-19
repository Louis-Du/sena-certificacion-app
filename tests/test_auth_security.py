"""Casos borde de autenticación, cookies y utilidades de sesión."""

from __future__ import annotations

from datetime import timedelta

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from starlette.requests import Request

from app.database import get_db
from app.main import app
from app.models import AdminSession, AdminUser
from app.services import auth as auth_service

ADMIN = {"username": "admin", "password": "ClaveSegura123!"}


@pytest.fixture
def anon_client(session_factory):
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


def _request(scheme: str = "http", headers: dict[str, str] | None = None) -> Request:
    raw_headers = [
        (key.lower().encode("latin-1"), value.encode("latin-1"))
        for key, value in (headers or {}).items()
    ]
    scope = {
        "type": "http",
        "method": "GET",
        "path": "/",
        "scheme": scheme,
        "headers": raw_headers,
        "server": ("testserver", 80),
        "query_string": b"",
    }
    return Request(scope)


def test_should_use_secure_cookie_from_scheme_and_forwarded_proto(monkeypatch):
    monkeypatch.delenv("SENA_COOKIE_SECURE", raising=False)

    assert auth_service.should_use_secure_cookie(_request("https")) is True
    assert auth_service.should_use_secure_cookie(_request("http")) is False
    assert (
        auth_service.should_use_secure_cookie(
            _request("http", {"x-forwarded-proto": "https, http"})
        )
        is True
    )
    assert (
        auth_service.should_use_secure_cookie(
            _request("https", {"x-forwarded-proto": "http"})
        )
        is True
    )


def test_should_use_secure_cookie_env_override(monkeypatch):
    request = _request("https")
    for value in ("0", "false", "No", "off"):
        monkeypatch.setenv("SENA_COOKIE_SECURE", value)
        assert auth_service.should_use_secure_cookie(request) is False
    for value in ("1", "true", "yes", "on"):
        monkeypatch.setenv("SENA_COOKIE_SECURE", value)
        assert auth_service.should_use_secure_cookie(_request("http")) is True


def test_validate_new_credentials_boundaries():
    assert auth_service.validate_new_credentials(" abc ", "12345678") == (
        "abc",
        "12345678",
    )
    with pytest.raises(Exception) as short_user:
        auth_service.validate_new_credentials("ab", "12345678")
    assert getattr(short_user.value, "status_code", None) == 422

    long_user = "a" * (auth_service.MAX_USERNAME_LENGTH + 1)
    with pytest.raises(Exception):
        auth_service.validate_new_credentials(long_user, "12345678")

    with pytest.raises(Exception) as short_password:
        auth_service.validate_new_credentials("admin", "1234567")
    assert getattr(short_password.value, "status_code", None) == 422

    long_password = "x" * (auth_service.MAX_PASSWORD_LENGTH + 1)
    with pytest.raises(Exception):
        auth_service.validate_new_credentials("admin", long_password)


def test_login_requires_both_fields_and_rejects_unknown_user(anon_client):
    anon_client.post("/api/auth/setup", json=ADMIN)
    anon_client.post("/api/auth/logout")

    assert anon_client.post(
        "/api/auth/login", json={"username": "", "password": "x"}
    ).status_code == 422
    assert anon_client.post(
        "/api/auth/login", json={"username": "admin", "password": ""}
    ).status_code == 422

    unknown = anon_client.post(
        "/api/auth/login", json={"username": "no-existe", "password": "x"}
    )
    assert unknown.status_code == 401
    assert unknown.json()["detail"] == "Usuario o contraseña incorrectos."


def test_auth_me_requires_session(anon_client):
    response = anon_client.get("/api/auth/me")
    assert response.status_code == 401


def test_inactive_admin_cannot_login_or_keep_session(anon_client):
    anon_client.post("/api/auth/setup", json=ADMIN)
    with anon_client.session_factory() as session:
        user = session.scalar(select(AdminUser))
        user.is_active = False
        session.commit()

    # La sesión existente deja de ser válida inmediatamente.
    assert anon_client.get("/api/learners").status_code == 401

    anon_client.post("/api/auth/logout")
    login = anon_client.post("/api/auth/login", json=ADMIN)
    assert login.status_code == 401

    with anon_client.session_factory() as session:
        assert session.scalar(select(AdminSession)) is None


def test_expired_session_record_is_deleted_on_access(anon_client):
    anon_client.post("/api/auth/setup", json=ADMIN)
    with anon_client.session_factory() as session:
        stored = session.scalar(select(AdminSession))
        stored.expires_at = auth_service._utcnow() - timedelta(minutes=5)
        session.commit()

    assert anon_client.get("/api/learners").status_code == 401
    with anon_client.session_factory() as session:
        assert session.scalar(select(AdminSession)) is None


def test_logout_without_cookie_is_safe(anon_client):
    response = anon_client.post("/api/auth/logout")
    assert response.status_code == 200
    assert response.json() == {"authenticated": False}


def test_internal_token_is_not_created_on_read_only_lookup(
    monkeypatch, tmp_path
):
    monkeypatch.setenv("SENA_DATA_DIR", str(tmp_path))

    assert auth_service.get_internal_token(create=False) == ""
    assert not auth_service.internal_token_path().exists()

    created = auth_service.get_internal_token()
    assert created
    assert auth_service.internal_token_path().read_text(encoding="utf-8") == created
    assert auth_service.get_internal_token(create=False) == created
    assert auth_service.internal_headers() == {
        auth_service.INTERNAL_TOKEN_HEADER: created
    }


def test_public_paths_include_static_and_docs():
    assert auth_service.is_public_path("/static/app.js")
    assert auth_service.is_public_path("/docs")
    assert auth_service.is_public_path("/openapi.json")
    assert not auth_service.is_public_path("/api/learners")
    assert not auth_service.is_public_path("/api/acts")


def test_desktop_show_endpoint_uses_registered_handler(client):
    from app import desktop

    try:
        desktop.unregister_handlers()
        assert client.post("/api/desktop/show").json() == {"shown": False}

        desktop.register_handlers(show=lambda: True)
        assert client.post("/api/desktop/show").json() == {"shown": True}
    finally:
        desktop.unregister_handlers()


def test_authenticate_admin_updates_last_login(anon_client):
    anon_client.post("/api/auth/setup", json=ADMIN)
    with anon_client.session_factory() as session:
        user = session.scalar(select(AdminUser))
        first = user.last_login_at
        session.expunge_all()

    anon_client.post("/api/auth/logout")
    assert anon_client.post("/api/auth/login", json=ADMIN).status_code == 200
    with anon_client.session_factory() as session:
        user = session.scalar(select(AdminUser))
        assert user.last_login_at is not None
        if first is not None:
            assert user.last_login_at >= first
