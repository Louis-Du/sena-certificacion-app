"""Pruebas de la consolidación del dataset de informe y del DOCX de gestión."""

from __future__ import annotations

import json
from io import BytesIO

from app.models import ImportedRecord, ImportHistory
from app.services.indicadores import compute_indicadores_2026, compute_certificados_por_mes
from app.services.informes import consolidate_report_dataset


def _seed(session, information_type, records, *, source_type=None, status="completed", file_name="prueba.xlsx"):
    history = ImportHistory(
        file_name=file_name,
        information_type=information_type,
        source_type=source_type,
        status=status,
        records_count=len(records),
    )
    session.add(history)
    session.flush()
    for index, record in enumerate(records, start=2):
        session.add(
            ImportedRecord(
                import_id=history.id,
                information_type=information_type,
                record_key=f"{information_type}-{index}",
                row_number=index,
                payload=json.dumps(record),
            )
        )
    session.commit()
    return history.id


def _certificado(document, nivel, mes="JUNIO", estado="CERTIFICADOS", acta="36"):
    return {
        "nivel": nivel,
        "numero de documento": document,
        "nombre": f"Persona {document}",
        "ficha": "100",
        "acta": acta,
        "estado": estado,
        "mes de certificacion": mes,
    }


def _pendiente(document, nivel, motivo=None):
    return {
        "nivel": nivel,
        "numero de documento": document,
        "nombre": f"Persona {document}",
        "ficha": "100",
        "estado": "PENDIENTE",
        "motivo de no certificacion": motivo,
    }


def _meta(superior=None, tecnica=None, articulacion=None, complementaria=None):
    valores = {
        "superior": superior,
        "tecnica": tecnica,
        "articulacion": articulacion,
        "complementaria": complementaria,
    }
    return {k: v for k, v in valores.items() if isinstance(v, int)}


def test_sin_importaciones_advertencia_y_sin_cifras_inventadas(session_factory):
    with session_factory() as session:
        data = consolidate_report_dataset(session)

    assert data["source"] == "consolidado_lote_vigente"
    assert data["import_id"] is None
    assert data["file_name"] is None
    assert any("Sin consolidado vigente" in a for a in data["advertencias"])
    assert data["resumen_ejecutivo"]["total_meta"] is None
    assert data["resumen_ejecutivo"]["efectividad_global"] is None
    assert data["resumen_ejecutivo"]["pendientes_personas"] is None
    assert data["resumen_ejecutivo"]["certificados_personas"] == 0
    assert data["certificados_por_mes"] is not None
    assert data["causas_no_certificacion"]["motivos"] == []


def test_kpis_alineados_con_compute_indicadores(session_factory):
    with session_factory() as session:
        _seed(session, "certificados", [_certificado("1", "TECNÓLOGO", "JUNIO")])
        _seed(session, "pendientes", [_pendiente("2", "TÉCNICO", "APE")])
        _seed(session, "meta", [_meta(superior=100, tecnica=200, articulacion=50, complementaria=1000)])
        _seed(session, "complementaria", [{"canal": "presencial", "fecha": "2026-02-26", "cantidad": 10}])

        indicadores = compute_indicadores_2026(session)
        dataset = consolidate_report_dataset(session)

    assert dataset["resumen_ejecutivo"]["certificados_personas"] == indicadores["certificados_personas"]
    assert dataset["resumen_ejecutivo"]["pendientes_personas"] == indicadores["pendientes_personas"]
    assert dataset["resumen_ejecutivo"]["certificados_complementaria"] == indicadores["certificados_complementaria"]
    assert dataset["resumen_ejecutivo"]["avance_global"] == indicadores["avance_global"]
    assert dataset["resumen_ejecutivo"]["efectividad_global"] == indicadores["efectividad_global"]
    assert dataset["resumen_ejecutivo"]["total_meta"] == indicadores["total_meta"]
    assert dataset["desglose_por_categoria"] == indicadores["metricas"]
    dataset_monthly = dataset["certificados_por_mes"]
    indicator_monthly = indicadores["certificados_por_mes"]
    assert [item.get("certificados") for item in dataset_monthly["meses"]] == [
        item.get("certificados") for item in indicator_monthly["meses"]
    ]
    assert dataset_monthly.get("total") == indicator_monthly.get("total")
    assert dataset_monthly.get("resumen", {}).get("total") == dataset_monthly.get("total")
    assert [
        item.get("motivo") for item in dataset["causas_no_certificacion"]["motivos"]
    ] == [item.get("motivo") for item in indicadores["motivos"]]
    assert dataset["actas"]["total"] == indicadores.get("actas_periodo_total", dataset["actas"]["total"])


def test_certificados_por_mes_presente_y_coherente(session_factory):
    with session_factory() as session:
        _seed(session, "certificados", [_certificado("1", "TECNÓLOGO", "JUNIO")])
        dataset = consolidate_report_dataset(session)
        cpm = compute_certificados_por_mes(session)

    assert "meses" in dataset["certificados_por_mes"]
    assert [item.get("certificados") for item in dataset["certificados_por_mes"]["meses"]] == [
        item.get("certificados") for item in cpm["meses"]
    ]
    assert dataset["certificados_por_mes"].get("total") == cpm.get("total")
    assert dataset["certificados_por_mes"]["total"] >= 0


def test_segundo_lote_usa_lote_vigente(session_factory):
    with session_factory() as session:
        _seed(
            session,
            "certificados",
            [_certificado("1", "TECNÓLOGO", "JUNIO")],
            source_type="actas_completo",
            file_name="lote1.xlsx",
        )
        _seed(session, "meta", [_meta(superior=100)], source_type="actas_completo")

        id2 = _seed(
            session,
            "certificados",
            [_certificado("2", "TÉCNICO", "JULIO"), _certificado("3", "TÉCNICO", "JULIO")],
            source_type="actas_completo",
            file_name="lote2.xlsx",
        )

        dataset = consolidate_report_dataset(session)

    assert dataset["import_id"] == id2
    assert dataset["file_name"] == "lote2.xlsx"
    assert dataset["resumen_ejecutivo"]["certificados_personas"] == 2


def test_efectividad_no_mezcla_complementaria(session_factory):
    with session_factory() as session:
        _seed(session, "certificados", [_certificado("1", "TECNÓLOGO", "JUNIO")])
        _seed(session, "pendientes", [_pendiente("2", "TÉCNICO", "APE")])
        _seed(session, "complementaria", [{"canal": "presencial", "fecha": "2026-02-26", "cantidad": 500}])
        _seed(session, "meta", [_meta(superior=100, tecnica=200, articulacion=50, complementaria=1000)])

        dataset = consolidate_report_dataset(session)

    assert dataset["resumen_ejecutivo"]["efectividad_global"] is not None
    # efectividad solo personas: 1 / (1+1) = 50.0
    assert dataset["resumen_ejecutivo"]["efectividad_global"] == 50.0
    assert dataset["resumen_ejecutivo"]["certificados_complementaria"] == 500


def test_endpoint_consolidado(client):
    from tests.test_informes_consolidado import _seed as seed_helper
    with client.session_factory() as session:
        seed_helper(session, "certificados", [_certificado("1", "TECNÓLOGO", "JUNIO")])
        seed_helper(session, "meta", [_meta(superior=100)])

    response = client.get("/api/informes/consolidado")
    assert response.status_code == 200
    data = response.json()
    assert data["source"] == "consolidado_lote_vigente"
    assert "resumen_ejecutivo" in data
    assert "desglose_por_categoria" in data
    assert "certificados_por_mes" in data
    assert "causas_no_certificacion" in data
    assert "actas" in data
    assert "advertencias" in data

    resumen = client.get("/api/informes/consolidado/resumen")
    assert resumen.status_code == 200
    assert "resumen_ejecutivo" in resumen.json()


def test_endpoint_sin_lote_seguro(client):
    response = client.get("/api/informes/consolidado")
    assert response.status_code == 200
    data = response.json()
    assert any("Sin consolidado vigente" in a for a in data["advertencias"]) or data["advertencias"]
    assert data["resumen_ejecutivo"]["total_meta"] is None


def test_export_docx_usa_datos_cargados_y_conserva_estructura_institucional(client):
    from docx import Document

    with client.session_factory() as session:
        _seed(
            session,
            "certificados",
            [
                _certificado("1", "TECNÓLOGO"),
                _certificado("2", "TÉCNICO"),
                _certificado("3", "MEDIA TÉCNICA"),
            ],
        )
        _seed(
            session,
            "meta",
            [_meta(superior=10, tecnica=20, articulacion=30, complementaria=100)],
        )
        _seed(
            session,
            "complementaria",
            [
                {"canal": "presencial", "fecha": "2026-02-01", "cantidad": 7},
                {"canal": "virtual", "fecha": "2026-03-01", "cantidad": 3},
            ],
        )

    response = client.get("/api/informes/word")
    assert response.status_code == 200
    assert response.headers["content-type"].startswith(
        "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
    )
    document = Document(BytesIO(response.content))
    indicators = document.tables[1]
    assert [cell.text for cell in indicators.rows[1].cells[1:]] == ["10", "1", "9", "10"]
    assert [cell.text for cell in indicators.rows[2].cells[1:]] == ["20", "1", "19", "5"]
    assert [cell.text for cell in indicators.rows[3].cells[1:]] == ["30", "1", "29", "3,3"]
    assert [cell.text for cell in indicators.rows[10].cells[1:]] == ["100", "10", "90", "10"]
    assert [cell.text for cell in indicators.rows[11].cells[1:]] == ["100", "10", "90", "10"]
    text = "\n".join(paragraph.text for paragraph in document.paragraphs)
    assert "Pendiente de registro por la dependencia." in text
    assert "ANEXO 1." in text
    assert "943 aprendices" not in text
    assert "566 aprendices" not in text
    assert [paragraph.text for paragraph in document.paragraphs].count("ANEXOS") == 1
    assert "Tomás Alberto Venegas Moreno" in text
    # La firma cierra el documento; no queda una página en blanco al final.
    assert document.paragraphs[-1].text == "Coordinador de Administración Educativa"


def test_export_docx_marca_complementaria_no_cargada_como_no_disponible(client):
    from docx import Document

    with client.session_factory() as session:
        _seed(session, "certificados", [_certificado("1", "TECNÓLOGO")])
        _seed(session, "meta", [_meta(superior=10, tecnica=20, articulacion=30, complementaria=100)])

    response = client.get("/api/informes/word")
    assert response.status_code == 200
    document = Document(BytesIO(response.content))
    indicators = document.tables[1]
    assert [cell.text for cell in indicators.rows[10].cells[1:]] == [
        "100",
        "No disponible",
        "No disponible",
        "No disponible",
    ]
    assert [cell.text for cell in indicators.rows[12].cells[1:]] == [
        "160",
        "No disponible",
        "No disponible",
        "No disponible",
    ]


def test_export_docx_sin_datos_no_genera_cifras_historicas(client):
    response = client.get("/api/informes/word")
    assert response.status_code == 400
    assert response.json()["detail"] == "No hay datos para exportar."
