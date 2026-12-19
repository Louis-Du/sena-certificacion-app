"""Exportación DOCX del informe de gestión.

El dataset consolidado proviene de ``report_data.consolidate_report_dataset``
(fuente única del módulo de indicadores). La exportación DOCX se conserva para
la sección Informe de gestión; la sección Indicadores no ofrece exportación.
"""

from __future__ import annotations

from datetime import date

from sqlalchemy.orm import Session

from app.services.report_data import consolidate_report_dataset


def export_report_docx(
    session: Session,
    *,
    report_type: str = "consolidado",
    year: int | None = None,
    anio: int | None = None,
    quarter: int | None = None,
    cutoff: date | None = None,
    trimestre: str | None = None,
    modo: str | None = None,
) -> bytes:
    if report_type not in {"consolidado", "general"}:
        raise ValueError(
            "El informe de gestión Word está disponible para el informe consolidado."
        )
    # ``anio`` es el alias explícito de ``year`` usado por la sección de
    # Informe de gestión. ``quarter`` se conserva por compatibilidad con
    # clientes anteriores; ``trimestre`` (T1..T4) es el parámetro nuevo.
    if year is None:
        year = anio
    # Sin año/trimestre se usa T3 acumulado, que mantiene el corte Ene-Sep
    # histórico.
    trimestre_efectivo = trimestre
    if trimestre_efectivo is None and quarter is not None:
        trimestre_efectivo = f"T{quarter}"
    dataset = consolidate_report_dataset(
        session,
        year=year,
        trimestre=trimestre_efectivo,
        modo=modo,
    )
    if not dataset.get("datos_suficientes"):
        raise ValueError("No hay datos para exportar.")
    from app.services.informe_gestion_anexos import anexos_para_docx
    from app.services.informe_gestion_estrategias import (
        estrategias_para_docx,
        normalizar_anio,
        normalizar_trimestre,
    )
    from app.services.report_word import generate_report_docx

    # Las estrategias se leen siempre de la BD para el periodo seleccionado.
    # No dependen de la sesión/UI que haya abierto la pestaña Estrategias: el
    # mismo (año, trimestre) del dataset es la clave de persistencia.
    periodo_anio = normalizar_anio(year if year is not None else dataset.get("year"))
    periodo_trimestre = normalizar_trimestre(
        dataset.get("trimestre_codigo") or trimestre_efectivo
    )
    estrategias = estrategias_para_docx(
        session,
        anio=periodo_anio,
        trimestre=periodo_trimestre,
    )
    # Los anexos siguen la misma clave (año, trimestre). No son obligatorios:
    # sin registros el DOCX conserva el listado institucional de la plantilla.
    anexos = anexos_para_docx(
        session,
        anio=periodo_anio,
        trimestre=periodo_trimestre,
    )

    return generate_report_docx(
        dataset,
        year=year,
        cutoff=cutoff,
        estrategias=estrategias,
        anexos=anexos,
    )


__all__ = ["consolidate_report_dataset", "export_report_docx"]
