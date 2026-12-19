"""Cobertura de rutas internas y de error del servicio de actualizaciones."""

from __future__ import annotations

import hashlib
import io
import webbrowser

import pytest

from app.services import updates


@pytest.fixture(autouse=True)
def reset_cache():
    updates.reset_cache()
    yield
    updates.reset_cache()


def _manifest(version: str = "0.4.0") -> dict:
    return {
        "version": version,
        "notes": "- feat: desde manifiesto",
        "setup_url": (
            "https://github.com/Louis-Du/sena-certificacion-app/releases/download/"
            f"v{version}/SENACertificacion-Setup-{version}.exe"
        ),
        "sha256": "a" * 64,
        "published_at": "2026-11-17T12:00:00Z",
    }


def _api_release(version: str = "0.4.0") -> dict:
    return {
        "tag_name": f"v{version}",
        "body": "## Cambios\n- fix: desde API",
        "published_at": "2026-11-17T12:00:00Z",
        "html_url": f"https://github.com/Louis-Du/sena-certificacion-app/releases/tag/v{version}",
        "assets": [
            {
                "name": "SENACertificacion-Setup-0.4.0.exe",
                "browser_download_url": (
                    "https://github.com/Louis-Du/sena-certificacion-app/releases/"
                    f"download/v{version}/SENACertificacion-Setup-{version}.exe"
                ),
            },
            {
                "name": "version.json",
                "browser_download_url": (
                    "https://github.com/Louis-Du/sena-certificacion-app/releases/"
                    f"download/v{version}/version.json"
                ),
            },
        ],
    }


def test_repository_and_urls_honor_environment(monkeypatch):
    monkeypatch.delenv("SENA_UPDATE_REPOSITORY", raising=False)
    monkeypatch.delenv("SENA_UPDATE_MANIFEST_URL", raising=False)
    assert updates.repository() == updates.DEFAULT_REPOSITORY
    assert updates.manifest_url().endswith("/releases/latest/download/version.json")
    assert updates.api_url().startswith("https://api.github.com/repos/")

    monkeypatch.setenv("SENA_UPDATE_REPOSITORY", "  org/repo  ")
    monkeypatch.setenv("SENA_UPDATE_MANIFEST_URL", " https://example.test/version.json ")
    assert updates.repository() == "org/repo"
    assert updates.manifest_url() == "https://example.test/version.json"
    assert updates.api_url() == "https://api.github.com/repos/org/repo/releases/latest"

    monkeypatch.setenv("SENA_UPDATE_REPOSITORY", "   ")
    monkeypatch.setenv("SENA_UPDATE_MANIFEST_URL", "  ")
    assert updates.repository() == updates.DEFAULT_REPOSITORY
    assert "Louis-Du/sena-certificacion-app" in updates.manifest_url()


def test_normalize_release_requires_version_and_notes_items_limit():
    with pytest.raises(updates.UpdateError):
        updates._normalize_release(
            version="  ",
            notes="",
            setup_url="",
            sha256="",
            published_at="",
            release_url="",
            source="test",
        )

    release = updates._normalize_release(
        version="v1.2.3",
        notes="  - uno  \n\n- dos\n- tres\n",
        setup_url=" https://github.com/a/b.exe ",
        sha256=" ABC ",
        published_at=" 2026-01-01 ",
        release_url="https://github.com/a/b",
        source="test",
    )
    assert release["version"] == "1.2.3"
    assert release["notes_items"] == ["uno", "dos", "tres"]
    assert release["setup_url"] == "https://github.com/a/b.exe"
    assert release["sha256"] == "abc"
    assert updates.notes_items("", limit=5) == []
    assert len(updates.notes_items("- a\n- b\n- c", limit=2)) == 2


def test_get_json_uses_user_agent_and_rejects_non_object(monkeypatch):
    captured = {}

    class Response(io.BytesIO):
        def __enter__(self):
            return self

        def __exit__(self, *args):
            self.close()
            return False

    def fake_urlopen(request, timeout):
        captured["url"] = request.full_url
        captured["headers"] = dict(request.header_items())
        captured["timeout"] = timeout
        return Response(b'{"ok": true}')

    monkeypatch.setattr(updates.urllib.request, "urlopen", fake_urlopen)
    assert updates._get_json("https://example.test/data", timeout=3) == {"ok": True}
    assert captured["url"] == "https://example.test/data"
    assert captured["timeout"] == 3
    assert captured["headers"]["User-agent"] == updates.USER_AGENT

    monkeypatch.setattr(
        updates.urllib.request,
        "urlopen",
        lambda *a, **k: Response(b"[1, 2, 3]"),
    )
    with pytest.raises(updates.UpdateError):
        updates._get_json("https://example.test/list")


def test_fetch_latest_prefers_manifest(monkeypatch):
    requested = []

    def fake_get_json(url, timeout=updates.REQUEST_TIMEOUT_SECONDS):
        requested.append(url)
        return _manifest("0.4.0")

    monkeypatch.setattr(updates, "_get_json", fake_get_json)

    latest = updates._fetch_latest()

    assert latest["version"] == "0.4.0"
    assert latest["source"] == "version.json"
    assert latest["release_url"].endswith("/releases/tag/v0.4.0")
    assert requested == [updates.manifest_url()]


def test_fetch_latest_falls_back_to_github_api(monkeypatch):
    def fake_get_json(url, timeout=updates.REQUEST_TIMEOUT_SECONDS):
        if url == updates.manifest_url():
            raise updates.UpdateError("sin manifiesto")
        if url == updates.api_url():
            return _api_release("0.4.0")
        assert url.endswith("/version.json")
        return {"sha256": "f" * 64, "notes": "- feat: adjunto"}

    monkeypatch.setattr(updates, "_get_json", fake_get_json)

    latest = updates._fetch_latest()

    assert latest["version"] == "0.4.0"
    assert latest["source"] == "github-api"
    assert latest["sha256"] == "f" * 64
    assert latest["notes_items"] == ["feat: adjunto"]
    assert latest["setup_url"].endswith("SENACertificacion-Setup-0.4.0.exe")


def test_fetch_latest_api_uses_body_when_manifest_asset_fails(monkeypatch):
    def fake_get_json(url, timeout=updates.REQUEST_TIMEOUT_SECONDS):
        if url == updates.manifest_url():
            return {"version": "0.4.0", "setup_url": ""}
        if url == updates.api_url():
            release = _api_release("0.4.0")
            release["assets"] = [release["assets"][0]]
            return release
        raise AssertionError(url)

    monkeypatch.setattr(updates, "_get_json", fake_get_json)

    latest = updates._fetch_latest()

    assert latest["source"] == "github-api"
    assert latest["sha256"] == ""
    assert latest["notes_items"] == ["Cambios", "fix: desde API"]


def test_fetch_latest_reports_both_errors(monkeypatch):
    def fake_get_json(url, timeout=updates.REQUEST_TIMEOUT_SECONDS):
        if url == updates.manifest_url():
            return {"version": "", "setup_url": ""}
        raise OSError("api caida")

    monkeypatch.setattr(updates, "_get_json", fake_get_json)

    with pytest.raises(updates.UpdateError) as error:
        updates._fetch_latest()
    message = str(error.value)
    assert "version.json no contiene version/setup_url" in message
    assert "GitHub API: api caida" in message


def test_download_installer_validation_and_cached_file(monkeypatch, tmp_path):
    monkeypatch.setenv("SENA_DATA_DIR", str(tmp_path))
    base = _manifest("0.4.0")
    info = {
        "update_available": True,
        "setup_url": base["setup_url"],
        "sha256": hashlib.sha256(b"instalador").hexdigest(),
    }

    with pytest.raises(updates.UpdateError):
        updates.download_installer({"update_available": False, "setup_url": ""})
    with pytest.raises(updates.UpdateError):
        updates.download_installer(
            {"update_available": True, "setup_url": "https://github.com/x/archivo.zip"}
        )
    with pytest.raises(updates.UpdateError):
        updates.download_installer(
            {"update_available": True, "setup_url": "http://example.com/setup.exe"}
        )

    target = tmp_path / "updates" / "SENACertificacion-Setup-0.4.0.exe"
    target.parent.mkdir(parents=True)
    target.write_bytes(b"instalador")

    def should_not_download(*args, **kwargs):
        raise AssertionError("no debía descargar un archivo ya verificado")

    monkeypatch.setattr(updates.urllib.request, "urlopen", should_not_download)
    assert updates.download_installer(info) == target

    # Un archivo previo con hash incorrecto se descarta y se vuelve a descargar.
    target.write_bytes(b"corrupto")

    class Response(io.BytesIO):
        def __enter__(self):
            return self

        def __exit__(self, *args):
            self.close()
            return False

    monkeypatch.setattr(
        updates.urllib.request,
        "urlopen",
        lambda *args, **kwargs: Response(b"instalador"),
    )
    assert updates.download_installer(info).read_bytes() == b"instalador"


def test_download_installer_wraps_network_errors(monkeypatch, tmp_path):
    monkeypatch.setenv("SENA_DATA_DIR", str(tmp_path))
    info = {
        "update_available": True,
        "setup_url": _manifest("0.4.0")["setup_url"],
        "sha256": "",
    }

    def fail(*args, **kwargs):
        raise OSError("sin red")

    monkeypatch.setattr(updates.urllib.request, "urlopen", fail)

    with pytest.raises(updates.UpdateError) as error:
        updates.download_installer(info)
    assert "sin red" in str(error.value)
    partial = tmp_path / "updates" / "SENACertificacion-Setup-0.4.0.exe.part"
    assert not partial.exists()


def test_apply_update_branches(monkeypatch, tmp_path):
    monkeypatch.setattr(
        updates,
        "check_for_update",
        lambda force=False: {"error": "sin conexión"},
    )
    with pytest.raises(updates.UpdateError):
        updates.apply_update()

    monkeypatch.setattr(
        updates,
        "check_for_update",
        lambda force=False: {
            "error": None,
            "update_available": False,
            "latest_version": "0.3.0",
        },
    )
    assert updates.apply_update()["reason"] == "up-to-date"

    update_info = {
        "error": None,
        "update_available": True,
        "can_self_update": True,
        "latest_version": "0.4.0",
    }
    monkeypatch.setattr(
        updates, "check_for_update", lambda force=False: dict(update_info)
    )
    installer = tmp_path / "setup.exe"
    installer.write_bytes(b"x")
    monkeypatch.setattr(updates, "download_installer", lambda info: installer)
    calls = []

    def fake_popen(args, **kwargs):
        calls.append((args, kwargs))

    monkeypatch.setattr(updates.subprocess, "Popen", fake_popen)
    result = updates.apply_update()
    assert result["launched"] is True
    assert result["reason"] == "started"
    assert result["path"] == str(installer)
    assert calls[0][0] == [str(installer), "/CLOSEAPPLICATIONS", "/NORESTART"]

    def fail_popen(*args, **kwargs):
        raise OSError("permiso denegado")

    monkeypatch.setattr(updates.subprocess, "Popen", fail_popen)
    with pytest.raises(updates.UpdateError):
        updates.apply_update()


def test_launch_url_validates_scheme_and_handles_errors(monkeypatch):
    assert updates.launch_url("ftp://example.com/archivo") is False
    assert updates.launch_url("") is False

    opened = []
    monkeypatch.setattr(
        webbrowser, "open", lambda url: opened.append(url) or True
    )
    assert updates.launch_url("https://example.com/releases") is True
    assert opened == ["https://example.com/releases"]

    def fail(url):
        raise RuntimeError("sin navegador")

    monkeypatch.setattr(webbrowser, "open", fail)
    assert updates.launch_url("https://example.com") is False
