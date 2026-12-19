"""E2E del flujo de Informe de Gestión: estrategias y anexos en la UI."""

from __future__ import annotations

import base64
from pathlib import Path

from docx import Document

CORRECTOS = Path(__file__).resolve().parents[2] / "archivos_prueba" / "correctos"

PNG_1X1 = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8z8BQDwAEhQGAhKmMIQAAAABJRU5ErkJggg=="
)


def _importar_actas(page, app_url: str) -> None:
    page.goto(app_url)
    page.click('.category-option[data-type="actas_completo"]')
    page.set_input_files("#file-input", str(CORRECTOS / "ACTAS_2026_correcto.xlsx"))
    page.click("#validate-button")
    page.wait_for_selector("#confirmation-panel:not([hidden])")
    missing_complementaria = page.locator("#accept-missing-complementaria")
    if missing_complementaria.is_visible():
        missing_complementaria.check()
    conflicts = page.locator("#coherence-conflicts")
    if conflicts.is_visible():
        page.click("#open-conflict-resolution")
        page.click("#conflict-tab-requirement")
        page.click("#requirement-batch-suggest")
        page.click("#conflict-continue")
    page.click("#modal-confirm-button")
    conflict_confirm = page.locator("#conflict-confirm-modal")
    if conflict_confirm.is_visible():
        page.click("#conflict-confirm-accept")
    page.wait_for_selector("#import-success-banner:not([hidden])")


def _abrir_informe_gestion(page, app_url: str) -> None:
    page.goto(app_url)
    page.click('a[data-view="informe-gestion"]')
    page.wait_for_selector("#informe-gestion-view:not([hidden])")
    page.wait_for_function(
        "() => document.getElementById('informe-estrategias-status').textContent"
        ".trim().length > 0 && !document.getElementById('informe-estrategias-status')"
        ".textContent.includes('Cargando')"
    )


def test_guardar_estrategia_en_ui_persiste_y_recarga(page, app_url):
    _abrir_informe_gestion(page, app_url)

    page.click('[data-accordion-section="3.1.1"] [data-accordion-toggle]')
    panel = page.locator("#informe-accordion-panel-3-1-1")
    assert panel.is_visible()

    editor = page.locator("#estrategia-3-1-1")
    editor.fill("Estrategia E2E de Educación Superior.")
    page.wait_for_function(
        "() => document.getElementById('informe-estrategias-badge')"
        ".textContent.trim() === 'SIN GUARDAR'"
    )

    page.click("#informe-estrategias-save")
    page.wait_for_function(
        "() => document.getElementById('informe-estrategias-status')"
        ".textContent.includes('guardadas')"
    )
    assert (
        page.locator("#informe-estrategias-badge").text_content().strip()
        == "GUARDADO"
    )

    guardado = page.request.get(
        f"{app_url}/api/informes/estrategias",
        params={"anio": 2026, "trimestre": "T3"},
    ).json()
    assert guardado["existe"] is True
    assert "Estrategia E2E de Educación Superior." in guardado["secciones"]["3.1.1"]

    # Al recargar la página el editor recupera el texto persistido.
    _abrir_informe_gestion(page, app_url)
    page.wait_for_function(
        "() => document.getElementById('estrategia-3-1-1')"
        ".textContent.includes('Estrategia E2E de Educación Superior.')"
    )
    page.click('[data-accordion-section="3.1.1"] [data-accordion-toggle]')
    assert "Estrategia E2E" in page.locator("#estrategia-3-1-1").inner_text()


def test_crear_editar_y_eliminar_anexo_en_ui(page, app_url, tmp_path):
    _abrir_informe_gestion(page, app_url)
    page.click("#informe-tab-anexos")
    page.wait_for_selector("#informe-panel-anexos:not([hidden])")
    assert page.locator("#informe-anexos-empty").is_visible()

    imagen = tmp_path / "evidencia_e2e.png"
    imagen.write_bytes(PNG_1X1)
    page.fill("#informe-anexo-titulo", "Anexo E2E de evidencia")
    page.fill("#informe-anexo-descripcion", "Descripción inicial del anexo.")
    page.set_input_files("#informe-anexo-file", str(imagen))
    page.wait_for_selector("#informe-anexo-file-name:not([hidden])")
    page.click("#informe-anexo-submit")

    page.wait_for_selector("#informe-anexos-list .informe-anexo-card")
    assert page.locator("#informe-anexos-badge").text_content().strip() == "1 ANEXO"
    tarjeta = page.locator("#informe-anexos-list .informe-anexo-card").first
    texto = tarjeta.text_content()
    assert "ANEXO 1" in texto
    assert "Anexo E2E de evidencia" in texto

    # Vista previa de la imagen cargada.
    tarjeta.locator('[data-anexo-action="preview"]').click()
    assert tarjeta.locator(".informe-anexo-preview").is_visible()
    assert tarjeta.locator(".informe-anexo-preview img").count() == 1

    # Edición del título y descripción desde el modal.
    tarjeta.locator('[data-anexo-action="edit"]').click()
    page.wait_for_selector("#informe-anexo-modal.is-open")
    page.fill("#informe-anexo-edit-titulo", "Anexo E2E editado")
    page.fill("#informe-anexo-edit-descripcion", "Descripción editada del anexo.")
    page.click("#informe-anexo-edit-save")
    page.wait_for_function(
        "() => document.querySelector('#informe-anexos-list .informe-anexo-card h4')"
        "?.textContent === 'Anexo E2E editado'"
    )
    assert not page.locator("#informe-anexo-modal").evaluate(
        "el => el.classList.contains('is-open')"
    )

    anexos = page.request.get(
        f"{app_url}/api/informes/anexos",
        params={"anio": 2026, "trimestre": "T3"},
    ).json()["items"]
    assert len(anexos) == 1
    assert anexos[0]["titulo"] == "Anexo E2E editado"
    assert "Descripción editada" in anexos[0]["descripcion"]

    # Eliminación confirmada: vuelve el estado vacío.
    page.once("dialog", lambda dialog: dialog.accept())
    page.locator(
        '#informe-anexos-list .informe-anexo-card [data-anexo-action="delete"]'
    ).click()
    page.wait_for_selector("#informe-anexos-empty:not([hidden])")
    assert page.locator("#informe-anexos-badge").text_content().strip() == "0 ANEXOS"
    assert page.locator("#informe-anexos-list .informe-anexo-card").count() == 0


def test_generar_docx_desde_ui_usa_estrategias_guardadas(page, app_url, tmp_path):
    # El informe consolidado requiere datos importados.
    _importar_actas(page, app_url)
    # Se guarda por API (sin visitar la pestaña) para probar que la exportación
    # lee de la BD y no del estado en pantalla.
    saved = page.request.put(
        f"{app_url}/api/informes/estrategias",
        data={
            "anio": 2026,
            "trimestre": "T3",
            "secciones": {"3.1.1": "Estrategia servida desde la BD para E2E."},
        },
    )
    assert saved.ok, saved.text()

    _abrir_informe_gestion(page, app_url)
    page.click("#informe-tab-exportar")
    page.wait_for_selector("#informe-panel-exportar:not([hidden])")
    resumen = page.locator("#informe-export-summary").text_content()
    assert "3.1.1" in resumen

    # Intercepta la descarga sin depender del diálogo nativo del navegador.
    page.evaluate(
        """() => {
            window.__docxCapturado = null;
            window.showSaveFilePicker = async () => ({ createWritable: async () => ({
                write: async (blob) => { window.__docxCapturado = blob; },
                close: async () => {},
            }) });
        }"""
    )
    page.click("#informe-export-generate")
    page.wait_for_function(
        "() => document.getElementById('informe-export-status')"
        ".textContent.includes('generado y descargado')"
    )
    data_url = page.evaluate(
        """async () => {
            const blob = window.__docxCapturado;
            return await new Promise((resolve, reject) => {
                const reader = new FileReader();
                reader.onload = () => resolve(reader.result);
                reader.onerror = () => reject(reader.error);
                reader.readAsDataURL(blob);
            });
        }"""
    )
    content = base64.b64decode(data_url.split(",", 1)[1])
    texto = "\n".join(
        paragraph.text for paragraph in Document(__import__("io").BytesIO(content)).paragraphs
    )
    assert "Estrategia servida desde la BD para E2E." in texto
