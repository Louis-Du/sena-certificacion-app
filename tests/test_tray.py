"""Icono de bandeja del sistema: carga de icono y callbacks del menú."""

from __future__ import annotations

import sys
import threading
from types import SimpleNamespace

import pytest

from app import tray


def test_load_icon_uses_fallback_when_no_icon_file_exists(monkeypatch, tmp_path):
    monkeypatch.setattr(tray, "resource_root", lambda: tmp_path)

    icon = tray._load_icon()

    assert icon.size == (64, 64)
    assert icon.mode == "RGB"


def test_load_icon_prefers_root_icon_and_falls_back_on_corrupt(monkeypatch, tmp_path):
    from PIL import Image

    root_icon = tmp_path / "SENACertificacion.ico"
    Image.new("RGB", (32, 32), color=(255, 0, 0)).save(root_icon, format="ICO")
    monkeypatch.setattr(tray, "resource_root", lambda: tmp_path)

    loaded = tray._load_icon()
    assert loaded.size == (32, 32)

    # Si el icono de la raíz está corrupto, se intenta el de assets/.
    root_icon.write_bytes(b"no es un icono")
    assets = tmp_path / "assets"
    assets.mkdir()
    Image.new("RGB", (16, 16), color=(0, 0, 255)).save(
        assets / "SENACertificacion.ico", format="ICO"
    )
    recovered = tray._load_icon()
    assert recovered.size == (16, 16)

    (assets / "SENACertificacion.ico").write_bytes(b"corrupto")
    fallback = tray._load_icon()
    assert fallback.size == (64, 64)


def test_start_tray_thread_is_daemon_and_forwards_arguments(monkeypatch):
    started = threading.Event()
    received: list[tuple[int, object]] = []

    def fake_run_tray(port, on_exit):
        received.append((port, on_exit))
        started.set()

    monkeypatch.setattr(tray, "run_tray", fake_run_tray)
    exit_callback = lambda: None  # noqa: E731
    thread = tray.start_tray_thread(8443, exit_callback)

    assert isinstance(thread, threading.Thread)
    assert thread.daemon is True
    assert started.wait(timeout=5)
    thread.join(timeout=5)
    assert not thread.is_alive()
    assert received == [(8443, exit_callback)]


class _FakeIcon:
    def __init__(self, name, icon, title, menu):
        self.name = name
        self.icon = icon
        self.title = title
        self.menu = menu
        self.running = False
        self.stopped = False

    def run(self):
        self.running = True

    def stop(self):
        self.stopped = True


def _install_fake_pystray(monkeypatch):
    captured: dict[str, object] = {}

    class FakeMenuItem:
        def __init__(self, text, action, default=False):
            self.text = text
            self.action = action
            self.default = default

    class FakeMenu(list):
        SEPARATOR = object()

        def __init__(self, *items):
            super().__init__(items)

    def icon_factory(*args, **kwargs):
        instance = _FakeIcon(*args, **kwargs)
        captured["icon"] = instance
        return instance

    fake = SimpleNamespace(
        Icon=icon_factory,
        Menu=FakeMenu,
        MenuItem=FakeMenuItem,
    )
    monkeypatch.setitem(sys.modules, "pystray", fake)

    def fake_local_https_url(port):
        return f"https://127.0.0.1:{port}"

    monkeypatch.setattr("app.services.tls.local_https_url", fake_local_https_url)
    monkeypatch.setattr("app.services.tls.local_ssl_context", lambda: None)
    return captured


def test_run_tray_builds_menu_and_open_app_uses_desktop_controller(
    monkeypatch, tmp_path
):
    monkeypatch.setenv("SENA_DATA_DIR", str(tmp_path / "datos"))
    monkeypatch.setattr(tray, "resource_root", lambda: tmp_path)
    captured = _install_fake_pystray(monkeypatch)
    monkeypatch.setattr("app.desktop.request_show", lambda: True)
    browser_calls: list[str] = []
    monkeypatch.setattr(tray.webbrowser, "open", browser_calls.append)

    tray.run_tray(9443, lambda: None)

    icon = captured["icon"]
    assert icon.running is True
    assert icon.name == "SENACertificacion"
    assert icon.title == "SENA Certificacion"
    labels = [item.text for item in icon.menu if item is not icon.menu.SEPARATOR]
    assert labels == [
        "Abrir",
        "Sincronizar ahora",
        "Buscar actualizaciones",
        "Salir",
    ]
    open_item = next(item for item in icon.menu if getattr(item, "text", "") == "Abrir")
    assert open_item.default is True

    open_item.action(icon, open_item)
    assert browser_calls == []

    # Si no hay ventana nativa, "Abrir" recurre al navegador.
    monkeypatch.setattr("app.desktop.request_show", lambda: False)
    open_item.action(icon, open_item)
    assert browser_calls == ["https://127.0.0.1:9443"]


def test_run_tray_exit_callback_and_icon_stop(monkeypatch, tmp_path):
    monkeypatch.setenv("SENA_DATA_DIR", str(tmp_path / "datos"))
    monkeypatch.setattr(tray, "resource_root", lambda: tmp_path)
    captured = _install_fake_pystray(monkeypatch)
    exits: list[str] = []

    tray.run_tray(9443, lambda: exits.append("salir"))
    icon = captured["icon"]
    exit_item = next(item for item in icon.menu if getattr(item, "text", "") == "Salir")
    exit_item.action(icon, exit_item)

    assert icon.stopped is True
    assert exits == ["salir"]


def test_run_tray_swallows_action_network_errors(monkeypatch, tmp_path):
    monkeypatch.setenv("SENA_DATA_DIR", str(tmp_path / "datos"))
    monkeypatch.setattr(tray, "resource_root", lambda: tmp_path)
    captured = _install_fake_pystray(monkeypatch)
    monkeypatch.setattr("app.services.auth.internal_headers", lambda: {"X": "1"})

    def explode(*_args, **_kwargs):
        raise OSError("sin red")

    monkeypatch.setattr("urllib.request.urlopen", explode)
    shown: list[str] = []
    evaluated: list[str] = []
    monkeypatch.setattr(
        "app.desktop.request_show", lambda: shown.append("show") or True
    )
    monkeypatch.setattr(
        "app.desktop.request_eval", lambda script: evaluated.append(script) or True
    )

    tray.run_tray(9443, lambda: None)
    icon = captured["icon"]
    sync_item = next(
        item for item in icon.menu if getattr(item, "text", "") == "Sincronizar ahora"
    )
    update_item = next(
        item
        for item in icon.menu
        if getattr(item, "text", "") == "Buscar actualizaciones"
    )

    sync_item.action(icon, sync_item)
    update_item.action(icon, update_item)

    assert shown == ["show"]
    assert evaluated == ["window.SenaUpdates && window.SenaUpdates.open();"]


def test_run_tray_logs_icon_failures(monkeypatch, tmp_path):
    monkeypatch.setenv("SENA_DATA_DIR", str(tmp_path / "datos"))
    monkeypatch.setattr(tray, "resource_root", lambda: tmp_path)
    captured = _install_fake_pystray(monkeypatch)

    def broken_run(self):
        raise RuntimeError("bandeja no disponible")

    monkeypatch.setattr(_FakeIcon, "run", broken_run)

    tray.run_tray(9443, lambda: None)

    log = (tmp_path / "datos" / "sena_certificacion.log").read_text(encoding="utf-8")
    assert "[tray] bandeja no disponible" in log
