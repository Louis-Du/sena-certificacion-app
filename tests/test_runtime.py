"""Rutas de la aplicación en modo desarrollo y empaquetado (PyInstaller)."""

from __future__ import annotations

import sys
from pathlib import Path

from app import runtime


def test_is_frozen_detects_pyinstaller_flag(monkeypatch):
    monkeypatch.delattr(sys, "frozen", raising=False)
    assert runtime.is_frozen() is False

    monkeypatch.setattr(sys, "frozen", True, raising=False)
    assert runtime.is_frozen() is True


def test_project_root_is_repo_root_in_development(monkeypatch):
    monkeypatch.delattr(sys, "frozen", raising=False)
    root = runtime.project_root()
    assert (root / "app").is_dir()
    assert runtime.project_root() == Path(runtime.__file__).resolve().parent.parent


def test_project_root_uses_executable_directory_when_frozen(monkeypatch, tmp_path):
    fake_exe = tmp_path / "SenaCertificacion" / "SenaCertificacion.exe"
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.setattr(sys, "executable", str(fake_exe))

    assert runtime.project_root() == fake_exe.resolve().parent


def test_resource_root_prefers_pyinstaller_bundle(monkeypatch, tmp_path):
    monkeypatch.setattr(sys, "_MEIPASS", str(tmp_path / "bundle"), raising=False)
    assert runtime.resource_root() == tmp_path / "bundle"

    monkeypatch.delattr(sys, "_MEIPASS", raising=False)
    assert runtime.resource_root() == Path(runtime.__file__).resolve().parent.parent


def test_data_dir_respects_env_override_and_creates_directory(monkeypatch, tmp_path):
    target = tmp_path / "datos" / "anidado"
    assert not target.exists()
    monkeypatch.setenv("SENA_DATA_DIR", str(target))

    resolved = runtime.data_dir()

    assert resolved == target.resolve()
    assert resolved.is_dir()


def test_data_dir_expands_user_and_uses_project_data_by_default(
    monkeypatch, tmp_path
):
    monkeypatch.delenv("SENA_DATA_DIR", raising=False)
    monkeypatch.delattr(sys, "frozen", raising=False)
    monkeypatch.setenv("USERPROFILE", str(tmp_path))
    monkeypatch.setenv("HOME", str(tmp_path))

    resolved = runtime.data_dir()

    assert resolved == Path(runtime.project_root()).resolve() / "data"
    assert resolved.is_dir()

    monkeypatch.setenv("SENA_DATA_DIR", "~/sena-datos")
    expanded = runtime.data_dir()
    assert expanded == (tmp_path / "sena-datos").resolve()
    assert expanded.is_dir()


def test_default_database_url_points_to_sqlite_file_in_data_dir(
    monkeypatch, tmp_path
):
    monkeypatch.setenv("SENA_DATA_DIR", str(tmp_path / "datos"))

    url = runtime.default_database_url()

    expected = (tmp_path / "datos" / "sena_certificacion.db").resolve().as_posix()
    assert url == f"sqlite:///{expected}"
