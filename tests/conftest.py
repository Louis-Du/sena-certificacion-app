import os
from collections.abc import Generator
from io import BytesIO
from pathlib import Path

import pandas as pd
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

# Must run before any `app` import so tests never open data/sena_certificacion.db.
os.environ["DATABASE_URL"] = "sqlite:///:memory:"

E2E_DIR = Path(__file__).resolve().parent / "e2e"


def pytest_collection_modifyitems(items: list[pytest.Item]) -> None:
    """Marca como `e2e` las pruebas de tests/e2e.

    Sin esta marca, `pytest -m e2e` no selecciona ninguna prueba y la suite
    E2E parece vacia.
    """
    for item in items:
        if E2E_DIR in Path(str(item.path)).resolve().parents:
            item.add_marker(pytest.mark.e2e)


TEST_ADMIN_CREDENTIALS = {"username": "admin", "password": "AdminPrueba123!"}


@pytest.fixture(autouse=True)
def isolate_staged_imports() -> Generator[None, None, None]:
    from app.services.auth import reset_login_throttle
    from app.services.imports import _staged_imports

    _staged_imports.clear()
    reset_login_throttle()
    yield
    _staged_imports.clear()
    reset_login_throttle()


@pytest.fixture
def session_factory(tmp_path):
    from app.database import Base

    engine = create_engine(
        f"sqlite:///{tmp_path / 'isolated.db'}",
        connect_args={"check_same_thread": False},
    )
    Base.metadata.create_all(bind=engine)
    factory = sessionmaker(bind=engine, autoflush=False, autocommit=False)
    yield factory
    engine.dispose()


@pytest.fixture
def db_session(session_factory):
    with session_factory() as session:
        yield session


@pytest.fixture
def client(session_factory) -> Generator[TestClient, None, None]:
    from app.database import get_db
    from app.main import app

    def override_get_db():
        with session_factory() as session:
            yield session

    app.dependency_overrides[get_db] = override_get_db
    # HTTPS en TestClient: la cookie de sesión es Secure y solo se reenvía por https.
    with TestClient(app, base_url="https://testserver") as test_client:
        test_client.session_factory = session_factory
        setup = test_client.post("/api/auth/setup", json=TEST_ADMIN_CREDENTIALS)
        assert setup.status_code == 201, setup.text
        yield test_client
    app.dependency_overrides.clear()


def csv_bytes(text: str) -> bytes:
    return text.encode("utf-8")


def xlsx_bytes(rows: list[dict]) -> bytes:
    buffer = BytesIO()
    pd.DataFrame(rows).to_excel(buffer, index=False)
    return buffer.getvalue()


def pdf_bytes(text: str = "Acta de certificacion") -> bytes:
    import fitz

    document = fitz.open()
    page = document.new_page()
    page.insert_text((72, 72), text)
    content = document.tobytes()
    document.close()
    return content


def docx_bytes(text: str = "Acta de certificacion") -> bytes:
    from docx import Document

    document = Document()
    document.add_paragraph(text)
    buffer = BytesIO()
    document.save(buffer)
    return buffer.getvalue()
