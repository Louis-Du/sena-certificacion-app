from __future__ import annotations

import json
# Se importa hashlib para generar identificadores automáticos únicos para aprendices sin identificación proporcionada. Esto asegura que cada aprendiz pueda ser identificado de manera consistente incluso si no se proporciona un número de identificación explícito.
import hashlib
# Se importa re para comparar nombres de programa ignorando el espaciado.
import re
# Se importa date para persistir la fecha administrativa del expediente.
from datetime import date
# Se importa unicodedata para normalizar cadenas de texto, eliminando acentos y caracteres especiales, lo que facilita la comparación y búsqueda de datos.
from unicodedata import normalize
# Se importa Any del módulo typing para indicar que una variable puede ser de cualquier tipo, lo que es útil para funciones que devuelven datos heterogéneos.
from typing import Any

from sqlalchemy import func, inspect, or_, select
from sqlalchemy.orm import Session

from app.models import Act, ActLearner, ImportedRecord, Learner, Requirement
from app.services.parsers import (
    normalize_learner_name,
    normalize_motivo_fragments,
    normalize_program_name,
    normalize_text,
    parse_date_value,
)
from app.services.requirements import (
    REQUIREMENT_TYPES,
    editor_requirements,
    list_requirement_history,
)

POR_CERTIFICAR_STATUS = "Por Certificar"


def parse_sources(value: str | None) -> list[str]:
    """Devuelve la lista de fuentes guardada en ``data_sources`` (JSON).

    Un valor vacío, nulo o ilegible se trata como "sin origen registrado": no se
    inventa de qué archivo salió un aprendiz antiguo.
    """
    if not value:
        return []
    try:
        data = json.loads(value)
    except (TypeError, ValueError):
        return []
    if isinstance(data, list):
        return [str(item) for item in data if str(item).strip()]
    return []


def serialize_sources(sources: list[str]) -> str:
    return json.dumps(sources, ensure_ascii=False)


def set_learner_sources(
    session: Session, sources_by_identification: dict[str, list[str]]
) -> None:
    """Agrega fuentes de origen a los aprendices indicados sin borrar las previas.

    La procedencia se acumula: si un aprendiz ya venía de ACTAS 2026 · PENDIENTES
    y luego aparece en DF14A, conserva ambas etiquetas.
    """
    if not sources_by_identification:
        return
    # Los aprendices pueden haberse creado en esta misma transaccion (autoflush
    # desactivado en algunos entornos): se fuerza el flush para poder consultarlos.
    session.flush()
    learners = session.scalars(
        select(Learner).where(
            Learner.identification.in_(list(sources_by_identification))
        )
    ).all()
    for learner in learners:
        merged = parse_sources(learner.data_sources)
        for label in sources_by_identification[learner.identification]:
            if label and label not in merged:
                merged.append(label)
        if merged:
            learner.data_sources = serialize_sources(merged)


def list_learners(
    session: Session,
    search: str = "",
    status: str = "",
    page: int = 1,
    page_size: int = 25,
    missing_requirement: str | list[str] = "",
    reason: str | list[str] = "",
    act_number: str = "",
) -> dict[str, Any]:
    learner_count = session.scalar(select(func.count()).select_from(Learner)) or 0
    if learner_count == 0:
        sync_learners_from_imports(session)
        session.commit()
    filters = []
    if search.strip():
        term = f"%{search.strip()}%"
        filters.append(
            or_(
                Learner.name.ilike(term),
                Learner.identification.ilike(term),
                Learner.group_code.ilike(term),
                Learner.program.ilike(term),
                Learner.certification_status.ilike(term),
                Learner.act_number.ilike(term),
            )
        )
    if status.strip():
        if status.strip().lower() == "sin estado":
            filters.append(
                or_(
                    Learner.certification_status.is_(None),
                    func.trim(Learner.certification_status) == "",
                )
            )
        else:
            filters.append(Learner.certification_status.ilike(status.strip()))
    missing_values = (
        [missing_requirement]
        if isinstance(missing_requirement, str)
        else list(missing_requirement)
    )
    missing_values = [
        value.strip().lower() for value in missing_values if value and value.strip()
    ]
    if missing_values:
        # Muestra aprendices con al menos uno de los requisitos seleccionados en
        # estado Pendiente. Se usa una subconsulta para no recorrer fila por fila.
        filters.append(
            Learner.id.in_(
                select(Requirement.learner_id).where(
                    func.lower(Requirement.requirement_type).in_(missing_values),
                    func.lower(Requirement.status) == "pendiente",
                )
            )
        )
    # Drill-down desde Indicadores: causa normalizada -> motivos tal como se
    # guardaron en ``non_certification_reason``. Se compara sin tildes ni
    # mayusculas y por contenido, porque un aprendiz puede tener varias causas
    # en la misma celda (por ejemplo "APE, No anexa T&T").
    reason_values = [reason] if isinstance(reason, str) else list(reason)
    reason_values = [
        normalize_text(value) for value in reason_values if value and value.strip()
    ]
    if reason_values:
        canonical_reasons = {
            cause
            for value in reason_values
            for cause in normalize_motivo_fragments(value)
        }
        coincidencias = [
            learner_id
            for learner_id, motivo in session.execute(
                select(Learner.id, Learner.non_certification_reason)
            ).all()
            if canonical_reasons.intersection(normalize_motivo_fragments(motivo))
        ]
        filters.append(Learner.id.in_(coincidencias))

    # Drill-down desde Indicadores: acta del consolidado -> aprendices con ese
    # numero de acta. Se toleran ceros a la izquierda y el prefijo "ACTA ".
    act_value = (act_number or "").strip()
    if act_value:
        normalized_act = act_value.upper()
        if normalized_act.startswith("ACTA "):
            normalized_act = normalized_act[5:].strip()
        digits = normalized_act.lstrip("0") or normalized_act
        filters.append(
            or_(
                func.upper(func.trim(Learner.act_number)) == normalized_act,
                func.ltrim(func.upper(func.trim(Learner.act_number)), "0") == digits,
            )
        )

    query = select(Learner).order_by(Learner.name.asc(), Learner.id.asc())
    count_query = select(func.count()).select_from(Learner)
    if filters:
        query = query.where(*filters)
        count_query = count_query.where(*filters)
    total = session.scalar(count_query) or 0
    por_certificar_total = session.scalar(
        select(func.count())
        .select_from(Learner)
        .where(func.lower(Learner.certification_status) == POR_CERTIFICAR_STATUS.lower())
    ) or 0
    # Conteos globales por estado (independientes de pagina y filtros) para los
    # chips del listado. No se normalizan los valores: se muestran los mismos
    # strings que guarda la BD y que usa el selector de estado.
    status_counts: list[dict[str, Any]] = []
    sin_estado = 0
    for status_value, count in session.execute(
        select(Learner.certification_status, func.count(Learner.id)).group_by(
            Learner.certification_status
        )
    ).all():
        if status_value is None or not str(status_value).strip():
            sin_estado += count
        else:
            status_counts.append({"status": str(status_value), "count": count})
    if sin_estado:
        status_counts.append({"status": "Sin estado", "count": sin_estado})
    status_counts.sort(key=lambda item: (item["status"].lower(), item["status"]))
    learners = session.scalars(
        query.offset((page - 1) * page_size).limit(page_size)
    ).all()
    summaries = _requirements_summary(session, [learner.id for learner in learners])
    return {
        "items": [
            learner_result(learner, _summary(learner.id, summaries))
            for learner in learners
        ],
        "statuses": [
            value
            for value in session.scalars(
                select(Learner.certification_status)
                .where(Learner.certification_status.is_not(None))
                .distinct()
                .order_by(Learner.certification_status.asc())
            ).all()
            if value
        ],
        "requirement_types": REQUIREMENT_TYPES,
        "status_counts": status_counts,
        "total": total,
        "page": page,
        "page_size": page_size,
        "pages": (total + page_size - 1) // page_size,
        "por_certificar_total": por_certificar_total,
    }


def learners_with_pending(session: Session) -> list[dict[str, Any]]:
    """Aprendices con al menos un requisito en Pendiente.

    Reutiliza el mismo formato del listado (origen, motivo y resumen de
    requisitos) para que la tabla se pinte igual desde cualquier vista y sin una
    consulta por fila.
    """
    learner_ids = session.scalars(
        select(Requirement.learner_id)
        .where(func.lower(Requirement.status) == "pendiente")
        .distinct()
    ).all()
    if not learner_ids:
        return []
    learners = session.scalars(
        select(Learner).where(Learner.id.in_(learner_ids)).order_by(Learner.name.asc())
    ).all()
    summaries = _requirements_summary(session, [learner.id for learner in learners])
    return [learner_result(learner, _summary(learner.id, summaries)) for learner in learners]


def learner_result(
    learner: Learner, summary: dict[str, Any] | None = None
) -> dict[str, Any]:
    summary = summary or {"pending": [], "fulfilled_count": 0, "na_count": 0}
    requirements = summary.get("requirements", [])
    public_summary = {
        key: value for key, value in summary.items() if key != "requirements"
    }
    pending_count = len(summary.get("pending", []))
    # Total real de requisitos registrados. Permite distinguir "sin matriz
    # cargada" (0) de "matriz completa sin pendientes" (> 0 y pending 0).
    requirements_total = int(summary.get("total", 0) or 0)
    return {
        "id": learner.id,
        "identification": learner.identification,
        "name": learner.name,
        "program": learner.program,
        "group_code": learner.group_code,
        "training_type": learner.training_type,
        "certification_status": learner.certification_status,
        # Motivo de no certificacion (PENDIENTES) y datos de seguimiento. El
        # motivo es el "porque" resumido, distinto de los requisitos y del estado.
        "non_certification_reason": learner.non_certification_reason,
        "certification_month": learner.certification_month,
        "instructor": learner.instructor,
        "act_number": learner.act_number,
        "email": learner.email,
        "phone": learner.phone,
        # Fecha de recibido del expediente en administracion educativa. Es un
        # dato de seguimiento; no se expone como requisito ni como historial.
        "administrative_receipt_date": (
            learner.administrative_receipt_date.isoformat()
            if learner.administrative_receipt_date
            else None
        ),
        # Fechas de negocio del expediente (ACTAS 2026). Se exponen también en
        # ``dates`` para conservar el contrato existente del detalle.
        "termination_date": (
            learner.termination_date.isoformat()
            if learner.termination_date
            else None
        ),
        "evaluation_date": (
            learner.evaluation_date.isoformat()
            if learner.evaluation_date
            else None
        ),
        # Procedencia: archivo(s)/hoja(s) que alimentaron al aprendiz.
        "data_sources": parse_sources(learner.data_sources),
        # Conteo real de requisitos en Pendiente (0 si no tiene ninguno).
        "pending_count": pending_count,
        # Total de requisitos registrados (pendientes + cumplidos + no aplica).
        "requirements_total": requirements_total,
        "requirements": requirements,
        "requirements_summary": public_summary,
    }


def _empty_summary() -> dict[str, Any]:
    return {
        "pending": [],
        "requirements": [],
        "fulfilled_count": 0,
        "na_count": 0,
        "info_count": 0,
        "total": 0,
    }


def _summary(learner_id: int, summaries: dict[int, dict[str, Any]]) -> dict[str, Any]:
    return summaries.get(learner_id) or _empty_summary()


def _requirements_summary(
    session: Session, learner_ids: list[int]
) -> dict[int, dict[str, Any]]:
    """Resumen de requisitos por aprendiz en una sola consulta.

    ``pending`` lleva las etiquetas legibles de los requisitos en estado
    Pendiente; ``fulfilled_count`` y ``na_count`` cuentan Cumplido y No aplica.
    Evita una consulta por fila al renderizar el listado.
    """
    if not learner_ids:
        return {}
    rows = session.execute(
        select(
            Requirement.id,
            Requirement.learner_id,
            Requirement.requirement_type,
            Requirement.status,
        ).where(
            Requirement.learner_id.in_(learner_ids),
            Requirement.requirement_type.in_(REQUIREMENT_TYPES),
        )
    ).all()
    summaries: dict[int, dict[str, Any]] = {}
    for requirement_id, learner_id, requirement_type, status_value in rows:
        bucket = summaries.setdefault(learner_id, _empty_summary())
        normalized_status = str(status_value or "").strip()
        bucket["requirements"].append(
            {
                "requirement_type": requirement_type,
                "id": requirement_id,
                "label": REQUIREMENT_TYPES.get(
                    requirement_type or "", requirement_type
                ),
                "status": normalized_status,
            }
        )
        bucket["total"] += 1
        normalized = normalized_status.lower()
        if normalized == "pendiente":
            bucket["pending"].append(
                REQUIREMENT_TYPES.get(requirement_type or "", requirement_type)
            )
        elif normalized == "cumplido":
            bucket["fulfilled_count"] += 1
        elif normalized == "no aplica":
            bucket["na_count"] += 1
        elif normalized == "sin información":
            bucket["info_count"] += 1
    return summaries


def get_learner_detail(session: Session, learner_id: int) -> dict[str, Any] | None:
    learner = session.get(Learner, learner_id)
    if learner is None:
        return None
    requirements = editor_requirements(session, learner_id)
    summary = _requirements_summary(session, [learner_id]).get(learner_id) or _empty_summary()
    return {
        "basic_info": learner_result(learner, summary),
        "requirements": requirements or [],
        "requirement_history": list_requirement_history(session, learner_id) or [],
        "acts": learner_acts(session, learner_id),
        # Pendiente de definición funcional: ImportHistory/ImportedRecord no tienen
        # relación con Learner, así que no se atribuyen importaciones al aprendiz.
        "history": [],
        "dates": {
            "start_date": learner.start_date.isoformat() if learner.start_date else None,
            "termination_date": learner.termination_date.isoformat()
            if learner.termination_date
            else None,
            "evaluation_date": learner.evaluation_date.isoformat()
            if learner.evaluation_date
            else None,
        },
    }


def learner_acts(session: Session, learner_id: int) -> list[dict[str, Any]]:
    """Actas con las que el aprendiz está realmente asociado (tabla act_learners)."""
    rows = session.execute(
        select(Act, ActLearner.observations)
        .join(ActLearner, ActLearner.act_id == Act.id)
        .where(ActLearner.learner_id == learner_id)
        .order_by(Act.act_date.desc(), Act.id.desc())
    ).all()
    return [
        {
            "id": act.id,
            "number": act.number,
            "act_date": act.act_date.isoformat() if act.act_date else None,
            "act_type": act.act_type,
            "review_status": act.review_status,
            "observations": observations,
        }
        for act, observations in rows
    ]


def sync_learners_from_imports(session: Session) -> int:
    records = session.scalars(
        select(ImportedRecord)
        .where(ImportedRecord.information_type == "df14a")
        .order_by(ImportedRecord.id.asc())
    ).all()
    payloads = [json.loads(record.payload) for record in records]
    updated = upsert_learners_from_records(session, payloads)
    if updated:
        # Al rehidratar la tabla de aprendices desde el historial, se conserva la
        # procedencia real: esos registros vienen de DF14A.
        sources: dict[str, list[str]] = {}
        for record in payloads:
            prepared = _prepare_learner_row(record)
            if prepared is None:
                continue
            labels = sources.setdefault(prepared["identification"], [])
            if "DF14A" not in labels:
                labels.append("DF14A")
        set_learner_sources(session, sources)
    return updated


def upsert_learners_from_records(
    session: Session,
    records: list[dict[str, Any]],
    skip_status_for: set[str] | None = None,
) -> int:
    """Crea o actualiza aprendices a partir de registros importables.

    ``skip_status_for`` contiene identificaciones cuyo estado no debe elegirse
    automaticamente (por ejemplo, un conflicto CERTIFICADOS/PENDIENTES). Para
    esos aprendices se conserva el estado existente y, si son nuevos, queda sin
    definir. El resto de campos se actualiza con la primera fila disponible.
    """
    skip_status = {
        _clean_identification(value)
        for value in (skip_status_for or set())
        if value is not None and str(value).strip()
    }
    prepared_rows = []
    for record in records:
        prepared = _prepare_learner_row(record)
        if prepared is not None:
            prepared_rows.append(prepared)
    if not prepared_rows:
        return 0

    # Deduplicamos por identificacion para evitar fallos si el mismo aprendiz
    # aparece en varias hojas (ej: certificados y pendientes) o en el mismo archivo.
    seen = {}
    deduplicated_rows = []
    for row in prepared_rows:
        ident = row["identification"]
        if ident not in seen:
            seen[ident] = len(deduplicated_rows)
            deduplicated_rows.append(row)
        else:
            # Politica #34: si el mismo aprendiz aparece en varias hojas
            # (CERTIFICADOS despues de PENDIENTES), el ultimo registro gana el
            # estado final. Se reemplaza la fila previa en su posicion.
            deduplicated_rows[seen[ident]] = row

    identifications = [row["identification"] for row in deduplicated_rows]
    existing = session.scalars(
        select(Learner).where(Learner.identification.in_(identifications))
    ).all()
    existing_by_identification = {learner.identification: learner for learner in existing}

    # Heurística #53: sanar programas y nombres fragmentados usando otros registros ya limpios en la BD
    unique_programs = {row["program"] for row in deduplicated_rows if row.get("program")}
    if unique_programs:
        program_clean_map = {}
        for prog in unique_programs:
            slug = re.sub(r"\s+", "", prog)
            if len(slug) < 5:
                continue
            # Buscamos en la BD un programa con el mismo slug pero menos fragmentos (espacios)
            cleaner = session.execute(
                select(Learner.program)
                .where(func.replace(Learner.program, " ", "") == slug)
                .order_by(func.length(Learner.program).asc())
                .limit(1)
            ).scalar()
            if cleaner and len(cleaner.split()) < len(prog.split()):
                program_clean_map[prog] = cleaner

        if program_clean_map:
            for row in deduplicated_rows:
                if row.get("program") in program_clean_map:
                    row["program"] = program_clean_map[row["program"]]

    unique_names = {
        row["name"]
        for row in deduplicated_rows
        if row.get("name") and row["name"] != "Aprendiz sin nombre"
    }
    if unique_names:
        name_clean_map = {}
        for nm in unique_names:
            slug = re.sub(r"\s+", "", nm)
            if len(slug) < 5:
                continue
            cleaner = session.execute(
                select(Learner.name)
                .where(func.replace(Learner.name, " ", "") == slug)
                .order_by(func.length(Learner.name).asc())
                .limit(1)
            ).scalar()
            if cleaner and len(cleaner.split()) < len(nm.split()):
                name_clean_map[nm] = cleaner

        if name_clean_map:
            for row in deduplicated_rows:
                if row.get("name") in name_clean_map:
                    row["name"] = name_clean_map[row["name"]]

    updated = 0
    for row in deduplicated_rows:
        if row["identification"] in skip_status:
            row["certification_status"] = None
        learner = existing_by_identification.get(row["identification"])
        if learner is None:
            session.add(Learner(**row))
            updated += 1
            continue
        changed = False
        for field, value in row.items():
            if value is None:
                continue
            if field == "name" and value == "Aprendiz sin nombre" and learner.name and learner.name != "Aprendiz sin nombre":
                continue
            if field in ("program", "name") and _text_is_weaker(getattr(learner, field), value):
                continue
            if getattr(learner, field) != value:
                setattr(learner, field, value)
                changed = True
        if changed:
            updated += 1
    session.flush()
    return updated


def _text_is_weaker(existing: str | None, incoming: str | None) -> bool:
    """Indica si ``incoming`` es una version mas fragmentada del texto.

    Un acta PDF puede partir el nombre en varias lineas ("OPERACION ES COMERCIAL
    ES") mientras que el consolidado trae la forma limpia ("OPERACIONES
    COMERCIALES"). Cuando al quitar los espacios ambas formas coinciden, se
    conserva la que tiene menos fragmentos; tambien se conserva la existente si
    el valor entrante es solo una parte de ella. Asi una fuente menos limpia no
    degrada un programa o nombre ya guardado.
    """
    if not existing or not incoming:
        return False
    existing_slug = re.sub(r"[\s.,]+", "", existing)
    incoming_slug = re.sub(r"[\s.,]+", "", incoming)
    if not incoming_slug:
        return True
    if existing_slug == incoming_slug:
        return len(incoming.split()) > len(existing.split())
    return incoming_slug in existing_slug


_program_is_weaker = _text_is_weaker


def _prepare_learner_row(record: dict[str, Any]) -> dict[str, Any] | None:
    normalized = {_normalize_key(str(key)): value for key, value in record.items()}
    name = _first_value(normalized, "nombres", "nombre completo", "nombre", "aprendiz")
    apellidos = _first_value(normalized, "apellidos")
    if name and apellidos:
        full_name = f"{name} {apellidos}".strip()
    else:
        full_name = name or apellidos
    
    full_name = normalize_learner_name(full_name)
    identification = _first_value(
        normalized,
        "numero de documento",
        "numero documento",
        "documento",
        "nis",
        "n de identificacion",
        "no de identificacion",
        "numero de identificacion",
        "identificacion",
        "cedula",
    )
    program = normalize_program_name(
        _first_value(normalized, "programa", "programa de formacion", "programa formacion")
    )
    group_code = _first_value(normalized, "ficha", "codigo ficha", "grupo")
    training_type = _first_value(
        normalized,
        "nivel",
        "modalidad",
        "tipo formacion",
        "tipo de formacion",
    )
    certification_status = _first_value(
        normalized,
        "estado aspirante",
        "estado certificacion",
        "estado de certificacion",
        "estado",
    )
    email = _first_value(normalized, "correo", "correo electronico")
    act_number = _first_value(normalized, "acta", "numero de acta")
    # Motivo de no certificacion (hoja PENDIENTES) y datos de seguimiento. Se
    # guardan tal como vienen en el archivo: no se inventa ni se resume el motivo.
    non_certification_reason = _first_value(
        normalized, "motivo de no certificacion", "motivo"
    )
    certification_month = _first_value(normalized, "mes de certificacion")
    instructor = _first_value(normalized, "instructor de seguimiento", "instructor")
    phone = _first_value(normalized, "telefono", "celular")
    administrative_receipt_date = _parse_administrative_receipt_date(normalized)
    # Fechas de seguimiento del expediente. Si la columna no existe o la celda
    # está vacía quedan en None; nunca se rellenan con la fecha de importación.
    termination_date = _parse_optional_date(
        normalized,
        "fecha terminacion de ficha",
        "fecha de terminacion de ficha",
    )
    evaluation_date = _parse_optional_date(
        normalized,
        "fecha de evaluacion",
        "fecha evaluacion",
    )
    notes_parts = [p for p in (email, f"Acta: {act_number}" if act_number else None) if p]
    tracking_notes = "; ".join(notes_parts) if notes_parts else _first_value(
        normalized, "observaciones", "novedades", "seguimiento"
    )

    if not full_name and not identification:
        return None

    return {
        "identification": _clean_identification(identification) if identification else _auto_identification(record),
        "name": full_name or "Aprendiz sin nombre",
        "program": program,
        "group_code": group_code,
        "training_type": training_type,
        "certification_status": certification_status,
        "non_certification_reason": non_certification_reason,
        "certification_month": certification_month,
        "instructor": instructor,
        "act_number": act_number,
        "email": email,
        "phone": phone,
        "administrative_receipt_date": administrative_receipt_date,
        "termination_date": termination_date,
        "evaluation_date": evaluation_date,
        "tracking_notes": tracking_notes,
    }


def _parse_administrative_receipt_date(normalized: dict[str, Any]) -> date | None:
    """Lee la fecha administrativa del expediente sin tratarla como requisito."""
    raw = _first_value(
        normalized,
        "fecha_recibido_admon_educativa",
        "fecha de recibido en admon educativa",
        "fecha de recibido admon educativa",
        "fecha de recibido en administracion educativa",
    )
    if not raw:
        return None
    iso_date = parse_date_value(raw)
    if not iso_date:
        return None
    try:
        return date.fromisoformat(iso_date)
    except ValueError:
        return None


def _parse_optional_date(normalized: dict[str, Any], *candidates: str) -> date | None:
    """Fecha ISO de una columna opcional, o ``None`` si no viene o es inválida."""
    raw = _first_value(normalized, *candidates)
    if not raw:
        return None
    iso_date = parse_date_value(raw)
    if not iso_date:
        return None
    try:
        return date.fromisoformat(iso_date)
    except ValueError:
        return None


def _first_value(normalized: dict[str, Any], *candidates: str) -> str | None:
    for candidate in candidates:
        value = normalized.get(_normalize_key(candidate))
        if value is None:
            continue
        text_value = str(value).strip()
        if text_value and text_value.lower() not in {"nan", "nat", "none"}:
            return text_value
    return None


def _normalize_key(value: str) -> str:
    normalized = normalize("NFKD", value).encode("ascii", "ignore").decode("ascii")
    return " ".join(normalized.lower().replace("_", " ").replace("-", " ").split())


def _auto_identification(record: dict[str, Any]) -> str:
    fingerprint = json.dumps(record, ensure_ascii=True, sort_keys=True, default=str)
    return f"AUTO-{hashlib.sha1(fingerprint.encode('utf-8')).hexdigest()[:12]}"


def _clean_identification(value: str) -> str:
    cleaned = str(value).strip()
    if "_" in cleaned:
        prefix, suffix = cleaned.split("_", 1)
        if suffix.isdigit():
            return suffix
    return cleaned


def renormalize_persisted_learners(session: Session) -> int:
    """Re-aplica la normalización y saneamiento a nombres y programas ya guardados."""
    try:
        bind = session.get_bind()
        if not inspect(bind).has_table("learners"):
            return 0
        learners = session.scalars(select(Learner)).all()
    except Exception:
        return 0
    updated = 0
    for learner in learners:
        changed = False
        if learner.name:
            healed_name = normalize_learner_name(learner.name)
            if healed_name and healed_name != learner.name:
                learner.name = healed_name
                changed = True
        if learner.program:
            healed_prog = normalize_program_name(learner.program)
            if healed_prog and healed_prog != learner.program:
                learner.program = healed_prog
                changed = True
        if changed:
            updated += 1
    if updated > 0:
        session.flush()
    return updated


if __name__ == "__main__":
    from app.database import SessionLocal

    with SessionLocal() as s:
        count = renormalize_persisted_learners(s)
        s.commit()
        print(f"Aprendices renormalizados: {count}")
