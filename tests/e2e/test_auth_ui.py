"""E2E de acceso de administrador: primer uso, cierre de sesión y error de clave."""

import pytest

pytestmark = pytest.mark.sin_login

ADMIN = {"username": "admin", "password": "AdminPrueba123!"}


def test_first_run_setup_then_logout_and_login(page, app_url):
    page.goto(app_url)
    page.wait_for_selector("#auth-form")
    assert "Crear cuenta de administrador" in page.locator("#auth-title").text_content()
    assert page.locator("#auth-confirm-field").is_visible()
    assert "https" in page.evaluate("window.location.protocol")

    # Contraseñas distintas: error en línea, sin salir del formulario.
    page.fill("#auth-username", "admin")
    page.fill("#auth-password", ADMIN["password"])
    page.fill("#auth-confirm", "OtraClaveDistinta1!")
    page.click("#auth-submit")
    page.wait_for_selector("#auth-error:not([hidden])")
    assert "no coinciden" in page.locator("#auth-error").text_content()

    # Crear administrador e ingresar a la aplicación.
    page.fill("#auth-confirm", ADMIN["password"])
    page.click("#auth-submit")
    page.wait_for_selector("#app-sidebar")
    page.wait_for_function(
        "document.getElementById('admin-username')?.textContent === 'admin'"
    )

    # Cerrar sesión vuelve a la pantalla de acceso.
    page.click("#admin-logout")
    page.wait_for_selector("#auth-form")
    page.wait_for_function(
        "document.getElementById('auth-title')?.textContent.includes('Acceso de administrador')"
    )

    # Contraseña incorrecta.
    page.fill("#auth-username", "admin")
    page.fill("#auth-password", "ClaveIncorrecta1!")
    page.click("#auth-submit")
    page.wait_for_selector("#auth-error:not([hidden])")
    assert "incorrectos" in page.locator("#auth-error").text_content()

    # Contraseña correcta: entra de nuevo.
    page.fill("#auth-password", ADMIN["password"])
    page.click("#auth-submit")
    page.wait_for_selector("#app-sidebar")
    assert page.evaluate("window.location.protocol") == "https:"
