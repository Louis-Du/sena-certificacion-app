"""Autenticación del administrador y protección de la API.

- Contraseñas con Argon2id (``argon2-cffi``), nunca en texto plano.
- Sesiones opacas de 256 bits: en la base solo se guarda su SHA-256 y la
  cookie viaja con ``HttpOnly`` + ``Secure`` (cuando el servidor es HTTPS) +
  ``SameSite=Lax``.
- Un token interno local (archivo en ``data/``) permite que la bandeja del
  sistema y el lanzador de escritorio llamen a la API sin sesión de navegador.
"""

from __future__ import annotations

import hashlib
import os
import secrets
import threading
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError, VerifyMismatchError
from fastapi import Depends, HTTPException, Request, status
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.database import get_db
from app.models import AdminSession, AdminUser
from app.runtime import data_dir

SESSION_COOKIE = "sena_session"
INTERNAL_TOKEN_HEADER = "X-SENA-Internal-Token"
INTERNAL_TOKEN_FILE = "internal_api_token.txt"
SESSION_TTL_HOURS = float(os.getenv("SENA_SESSION_HOURS", "12"))
MIN_PASSWORD_LENGTH = 8
MAX_PASSWORD_LENGTH = 256
MIN_USERNAME_LENGTH = 3
MAX_USERNAME_LENGTH = 50

MAX_FAILED_ATTEMPTS = 5
LOCKOUT_SECONDS = 300

_password_hasher = PasswordHasher()
_DUMMY_PASSWORD_HASH = _password_hasher.hash("sena-dummy-password-not-real")

# Rutas accesibles sin sesión: login, estado, portada (sirve login.html o la
# aplicación según la cookie), versión pública y estáticos.
PUBLIC_API_PATHS = frozenset(
    {
        "/",
        "/api/version",
        "/api/auth/status",
        "/api/auth/login",
        "/api/auth/setup",
        "/api/auth/logout",
        "/api/auth/me",
        "/openapi.json",
        "/docs",
        "/redoc",
    }
)

_failed_attempts: dict[str, list[float]] = {}
_attempts_lock = threading.Lock()


def _utcnow() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)


# ---------------------------------------------------------------------------
# Contraseñas
# ---------------------------------------------------------------------------
def hash_password(password: str) -> str:
    return _password_hasher.hash(password)


def verify_password(password: str, password_hash: str) -> bool:
    try:
        return _password_hasher.verify(password_hash, password)
    except (VerifyMismatchError, VerificationError, InvalidHashError):
        return False


def validate_new_credentials(username: str, password: str) -> tuple[str, str]:
    username = (username or "").strip()
    if not MIN_USERNAME_LENGTH <= len(username) <= MAX_USERNAME_LENGTH:
        raise HTTPException(
            status_code=422,
            detail=(
                f"El usuario debe tener entre {MIN_USERNAME_LENGTH} y "
                f"{MAX_USERNAME_LENGTH} caracteres."
            ),
        )
    if not all(char.isalnum() or char in "._-@" for char in username):
        raise HTTPException(
            status_code=422,
            detail="El usuario solo admite letras, números y . _ - @.",
        )
    if not isinstance(password, str) or not (
        MIN_PASSWORD_LENGTH <= len(password) <= MAX_PASSWORD_LENGTH
    ):
        raise HTTPException(
            status_code=422,
            detail=(
                f"La contraseña debe tener al menos {MIN_PASSWORD_LENGTH} caracteres."
            ),
        )
    return username, password


# ---------------------------------------------------------------------------
# Usuarios y sesiones
# ---------------------------------------------------------------------------
def has_any_admin(session: Session) -> bool:
    total = session.scalar(select(func.count()).select_from(AdminUser)) or 0
    return total > 0


def get_admin_by_username(session: Session, username: str) -> AdminUser | None:
    normalized = (username or "").strip().lower()
    if not normalized:
        return None
    return session.scalar(
        select(AdminUser).where(func.lower(AdminUser.username) == normalized)
    )


def create_initial_admin(session: Session, username: str, password: str) -> AdminUser:
    if has_any_admin(session):
        raise HTTPException(
            status_code=409,
            detail="El administrador ya fue configurado. Inicia sesión.",
        )
    username, password = validate_new_credentials(username, password)
    if get_admin_by_username(session, username) is not None:
        raise HTTPException(status_code=409, detail="Ese usuario ya existe.")
    user = AdminUser(
        username=username,
        password_hash=hash_password(password),
        role="admin",
        is_active=True,
    )
    session.add(user)
    try:
        session.commit()
    except IntegrityError:
        session.rollback()
        raise HTTPException(
            status_code=409, detail="El administrador ya fue configurado."
        ) from None
    session.refresh(user)
    return user


def authenticate_admin(session: Session, username: str, password: str) -> AdminUser | None:
    user = get_admin_by_username(session, username)
    if user is None or not user.is_active:
        # Verificación señuelo para reducir diferencias de tiempo.
        verify_password(password, _DUMMY_PASSWORD_HASH)
        return None
    if not verify_password(password, user.password_hash):
        return None
    user.last_login_at = _utcnow()
    session.commit()
    session.refresh(user)
    return user


def _hash_token(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def purge_expired_sessions(session: Session) -> None:
    session.query(AdminSession).filter(AdminSession.expires_at <= _utcnow()).delete(
        synchronize_session=False
    )
    session.commit()


def create_session(session: Session, user: AdminUser) -> str:
    """Crea una sesión y devuelve el token en claro que va en la cookie."""
    now = _utcnow()
    session.query(AdminSession).filter(AdminSession.expires_at <= now).delete(
        synchronize_session=False
    )
    raw_token = secrets.token_urlsafe(32)
    session.add(
        AdminSession(
            token_hash=_hash_token(raw_token),
            user_id=user.id,
            created_at=now,
            expires_at=now + timedelta(hours=SESSION_TTL_HOURS),
        )
    )
    session.commit()
    return raw_token


def resolve_session(session: Session, raw_token: str | None) -> AdminUser | None:
    if not raw_token:
        return None
    record = session.scalar(
        select(AdminSession).where(AdminSession.token_hash == _hash_token(raw_token))
    )
    if record is None:
        return None
    expires_at = record.expires_at
    if expires_at.tzinfo is not None:
        expires_at = expires_at.replace(tzinfo=None)
    if expires_at <= _utcnow():
        session.delete(record)
        session.commit()
        return None
    user = session.get(AdminUser, record.user_id)
    if user is None or not user.is_active:
        return None
    return user


def revoke_session(session: Session, raw_token: str | None) -> None:
    if not raw_token:
        return
    record = session.scalar(
        select(AdminSession).where(AdminSession.token_hash == _hash_token(raw_token))
    )
    if record is not None:
        session.delete(record)
        session.commit()


def current_admin_or_none(request: Request, session: Session) -> AdminUser | None:
    return resolve_session(session, request.cookies.get(SESSION_COOKIE))


def should_use_secure_cookie(request: Request) -> bool:
    """``Secure`` siempre que la petición llegue por HTTPS (directa o por proxy)."""
    override = os.getenv("SENA_COOKIE_SECURE")
    if override is not None:
        return override.strip().lower() not in {"0", "false", "no", "off"}
    forwarded_proto = (
        request.headers.get("x-forwarded-proto", "").split(",")[0].strip().lower()
    )
    return request.url.scheme == "https" or forwarded_proto == "https"


def set_session_cookie(response, request: Request, token: str) -> None:
    response.set_cookie(
        SESSION_COOKIE,
        token,
        max_age=int(SESSION_TTL_HOURS * 3600),
        httponly=True,
        secure=should_use_secure_cookie(request),
        samesite="lax",
        path="/",
    )


def clear_session_cookie(response, request: Request) -> None:
    response.delete_cookie(
        SESSION_COOKIE,
        path="/",
        httponly=True,
        secure=should_use_secure_cookie(request),
        samesite="lax",
    )


# ---------------------------------------------------------------------------
# Límite de intentos fallidos de inicio de sesión (en memoria)
# ---------------------------------------------------------------------------
def throttle_key(request: Request, username: str) -> str:
    host = request.client.host if request.client else "local"
    return f"{host}:{(username or '').strip().lower()}"


def _prune_attempts(key: str, now: float) -> list[float]:
    attempts = [
        stamp
        for stamp in _failed_attempts.get(key, [])
        if now - stamp < LOCKOUT_SECONDS
    ]
    if attempts:
        _failed_attempts[key] = attempts
    else:
        _failed_attempts.pop(key, None)
    return attempts


def ensure_login_not_throttled(key: str) -> None:
    now = time.monotonic()
    with _attempts_lock:
        attempts = _prune_attempts(key, now)
        if len(attempts) >= MAX_FAILED_ATTEMPTS:
            retry_after = max(1, int(LOCKOUT_SECONDS - (now - attempts[0])))
            raise HTTPException(
                status_code=429,
                detail=(
                    "Demasiados intentos fallidos. "
                    f"Intenta de nuevo en {retry_after} segundos."
                ),
                headers={"Retry-After": str(retry_after)},
            )


def register_failed_attempt(key: str) -> None:
    now = time.monotonic()
    with _attempts_lock:
        attempts = _prune_attempts(key, now)
        attempts.append(now)
        _failed_attempts[key] = attempts


def clear_failed_attempts(key: str) -> None:
    with _attempts_lock:
        _failed_attempts.pop(key, None)


def reset_login_throttle() -> None:
    with _attempts_lock:
        _failed_attempts.clear()


# ---------------------------------------------------------------------------
# Token interno para procesos locales (bandeja del sistema / segunda instancia)
# ---------------------------------------------------------------------------
def internal_token_path() -> Path:
    return data_dir() / INTERNAL_TOKEN_FILE


def get_internal_token(create: bool = True) -> str:
    path = internal_token_path()
    try:
        token = path.read_text(encoding="utf-8").strip()
        if token:
            return token
    except OSError:
        pass
    if not create:
        return ""
    token = secrets.token_urlsafe(32)
    try:
        path.write_text(token, encoding="utf-8")
        try:
            os.chmod(path, 0o600)
        except OSError:
            pass
    except OSError:
        return ""
    return token


def internal_headers() -> dict[str, str]:
    token = get_internal_token()
    return {INTERNAL_TOKEN_HEADER: token} if token else {}


def _has_valid_internal_token(request: Request) -> bool:
    provided = request.headers.get(INTERNAL_TOKEN_HEADER)
    if not provided:
        return False
    expected = get_internal_token(create=False)
    return bool(expected) and secrets.compare_digest(provided, expected)


# ---------------------------------------------------------------------------
# Dependencia global de FastAPI
# ---------------------------------------------------------------------------
def is_public_path(path: str) -> bool:
    return (
        path in PUBLIC_API_PATHS
        or path.startswith("/static/")
        or path.startswith("/docs")
    )


def require_admin_session(
    request: Request, session: Session = Depends(get_db)
) -> AdminUser | None:
    """Protege toda la API salvo las rutas públicas de autenticación."""
    if is_public_path(request.url.path):
        return None
    if _has_valid_internal_token(request):
        return None
    user = resolve_session(session, request.cookies.get(SESSION_COOKIE))
    if user is None:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Sesión de administrador requerida.",
            headers={"WWW-Authenticate": "Session"},
        )
    request.state.admin_user = user
    return user


def auth_status_payload(request: Request, session: Session) -> dict[str, Any]:
    user = current_admin_or_none(request, session)
    return {
        "authenticated": user is not None,
        "username": user.username if user else None,
        "role": user.role if user else None,
        "needs_setup": not has_any_admin(session),
        "session_hours": SESSION_TTL_HOURS,
    }
