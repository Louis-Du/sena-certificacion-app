# Importamos el módulo os para interactuar con el sistema operativo, como obtener variables de entorno y manipular rutas de archivos.
import os
# Importamos la clase Path del módulo pathlib para trabajar con rutas de archivos y directorios de manera más conveniente.
from pathlib import Path

# Importamos varias clases y funciones de SQLAlchemy para manejar la base de datos, como crear motores de conexión, inspeccionar esquemas, ejecutar consultas y manejar sesiones.
from sqlalchemy import Engine, create_engine, inspect, text
from sqlalchemy.orm import DeclarativeBase, Session, sessionmaker


from app.runtime import default_database_url

DATABASE_URL = os.getenv("DATABASE_URL") or default_database_url()

connect_args = (
    {"check_same_thread": False, "timeout": 30}
    if DATABASE_URL.startswith("sqlite")
    else {}
)
engine = create_engine(DATABASE_URL, connect_args=connect_args)
SessionLocal = sessionmaker(bind=engine, autoflush=False, autocommit=False)


class Base(DeclarativeBase):
    pass


def get_db():
    with SessionLocal() as session:
        yield session


def init_db(bind: Engine | None = None) -> None:
    from app import models

    target = bind or engine
    Base.metadata.create_all(bind=target)
    _upgrade_sqlite_schema(target)


def _table_columns(inspector, table_name: str) -> set[str]:
    return {column["name"] for column in inspector.get_columns(table_name)}


def _migrate_informe_gestion_anexos(connection, inspector, columns: set[str]) -> None:
    """Pasa el esquema antiguo (1 anexo = 1 archivo) a anexos multi-imagen.

    SQLite no permite quitar columnas ni cambiar su nulabilidad de forma
    sencilla, así que se reconstruye la tabla padre sin ``codigo`` ni los campos
    del archivo único. Antes de eliminarla se guarda una copia temporal y, una
    vez creada la tabla nueva, cada archivo heredado se inserta en la tabla hija.
    """
    if not columns or "ruta_archivo" not in columns:
        return
    child_table = "informe_gestion_anexo_archivos"
    if not inspector.has_table(child_table):
        from app.models import InformeGestionAnexoArchivo

        InformeGestionAnexoArchivo.__table__.create(
            bind=connection, checkfirst=True
        )

    connection.execute(
        text("DROP TABLE IF EXISTS _informe_gestion_anexos_legacy")
    )
    connection.execute(
        text(
            "CREATE TABLE _informe_gestion_anexos_legacy AS "
            "SELECT id, anio, trimestre, titulo, descripcion, orden, "
            "created_at, updated_at, nombre_archivo, content_type, "
            "ruta_archivo, tamano "
            "FROM informe_gestion_anexos"
        )
    )
    connection.execute(
        text("DROP TABLE IF EXISTS informe_gestion_anexos_migracion")
    )
    connection.execute(
        text(
            "CREATE TABLE informe_gestion_anexos_migracion ("
            "id INTEGER NOT NULL, "
            "anio INTEGER NOT NULL, "
            "trimestre VARCHAR(2) NOT NULL, "
            "titulo VARCHAR(255) NOT NULL, "
            "descripcion TEXT, "
            "orden INTEGER NOT NULL, "
            "created_at DATETIME, "
            "updated_at DATETIME, "
            "PRIMARY KEY (id)"
            ")"
        )
    )
    connection.execute(
        text(
            "INSERT INTO informe_gestion_anexos_migracion "
            "(id, anio, trimestre, titulo, descripcion, orden, "
            "created_at, updated_at) "
            "SELECT id, anio, trimestre, titulo, descripcion, "
            "COALESCE(orden, 0), created_at, updated_at "
            "FROM _informe_gestion_anexos_legacy"
        )
    )
    connection.execute(text("DROP TABLE informe_gestion_anexos"))
    connection.execute(
        text(
            "ALTER TABLE informe_gestion_anexos_migracion "
            "RENAME TO informe_gestion_anexos"
        )
    )
    connection.execute(
        text(
            "CREATE INDEX IF NOT EXISTS ix_informe_gestion_anexos_periodo "
            "ON informe_gestion_anexos (anio, trimestre, orden)"
        )
    )
    connection.execute(
        text(
            "INSERT INTO informe_gestion_anexo_archivos "
            "(anexo_id, nombre_archivo, content_type, ruta_archivo, tamano, "
            "orden, created_at, updated_at) "
            "SELECT legado.id, COALESCE(legado.nombre_archivo, 'imagen'), "
            "COALESCE(legado.content_type, 'application/octet-stream'), "
            "legado.ruta_archivo, COALESCE(legado.tamano, 0), 0, "
            "COALESCE(legado.created_at, CURRENT_TIMESTAMP), "
            "COALESCE(legado.updated_at, CURRENT_TIMESTAMP) "
            "FROM _informe_gestion_anexos_legacy AS legado "
            "WHERE legado.ruta_archivo IS NOT NULL "
            "AND TRIM(legado.ruta_archivo) <> '' "
            "AND NOT EXISTS ("
            "SELECT 1 FROM informe_gestion_anexo_archivos AS existente "
            "WHERE existente.anexo_id = legado.id "
            "AND existente.ruta_archivo = legado.ruta_archivo"
            ")"
        )
    )
    connection.execute(
        text("DROP TABLE _informe_gestion_anexos_legacy")
    )

# Esta función privada `_upgrade_sqlite_schema` se encarga de actualizar el esquema de la base de datos SQLite si es necesario. 
# Verifica si la base de datos es SQLite y luego inspecciona las columnas existentes en las tablas `import_history` y `requirements`. 
# Si faltan ciertas columnas, ejecuta las sentencias SQL correspondientes para agregarlas. Esto asegura que la base de datos esté actualizada con las columnas necesarias para 
# el correcto funcionamiento de la aplicación.
def _upgrade_sqlite_schema(bind: Engine | None = None) -> None:
    target = bind or engine
    if target.dialect.name != "sqlite":
        return

    inspector = inspect(target)
    import_history_columns = _table_columns(inspector, "import_history")
    requirement_columns = _table_columns(inspector, "requirements")
    # `learners` puede no existir en esquemas muy antiguos; en ese caso se omite su
    # migracion (create_all ya la habra creado con las columnas al dia).
    learner_columns = _table_columns(inspector, "learners") if inspector.has_table("learners") else set()
    imported_columns = (
        _table_columns(inspector, "imported_records")
        if inspector.has_table("imported_records")
        else set()
    )
    sheet_sync_columns = (
        _table_columns(inspector, "sheet_sync_config")
        if inspector.has_table("sheet_sync_config")
        else set()
    )
    requirement_history_columns = (
        _table_columns(inspector, "requirement_status_history")
        if inspector.has_table("requirement_status_history")
        else set()
    )
    anexos_columns = (
        _table_columns(inspector, "informe_gestion_anexos")
        if inspector.has_table("informe_gestion_anexos")
        else set()
    )
    migrations = {
        "error_count": (
            "error_count",
            "ALTER TABLE import_history ADD COLUMN error_count INTEGER NOT NULL DEFAULT 0",
            import_history_columns,
        ),
        "user_name": (
            "user_name",
            "ALTER TABLE import_history ADD COLUMN user_name VARCHAR(150)",
            import_history_columns,
        ),
        # Tipo interno de la carga. Permite identificar el lote vigente de
        # ACTAS 2026 sin depender de la etiqueta visible del historial.
        "source_type": (
            "source_type",
            "ALTER TABLE import_history ADD COLUMN source_type VARCHAR(50)",
            import_history_columns,
        ),
        "requirement_type": (
            "requirement_type",
            "ALTER TABLE requirements ADD COLUMN requirement_type VARCHAR(100)",
            requirement_columns,
        ),
        # Seguimiento de certificacion del aprendiz (motivo y datos de contacto/acta).
        "non_certification_reason": (
            "non_certification_reason",
            "ALTER TABLE learners ADD COLUMN non_certification_reason TEXT",
            learner_columns,
        ),
        "certification_month": (
            "certification_month",
            "ALTER TABLE learners ADD COLUMN certification_month VARCHAR(50)",
            learner_columns,
        ),
        "instructor": (
            "instructor",
            "ALTER TABLE learners ADD COLUMN instructor VARCHAR(200)",
            learner_columns,
        ),
        "act_number": (
            "act_number",
            "ALTER TABLE learners ADD COLUMN act_number VARCHAR(100)",
            learner_columns,
        ),
        "email": (
            "email",
            "ALTER TABLE learners ADD COLUMN email VARCHAR(200)",
            learner_columns,
        ),
        "phone": (
            "phone",
            "ALTER TABLE learners ADD COLUMN phone VARCHAR(50)",
            learner_columns,
        ),
        # Fecha de recibido del expediente en administracion educativa (dato de
        # seguimiento, no requisito de la matriz).
        "administrative_receipt_date": (
            "administrative_receipt_date",
            "ALTER TABLE learners ADD COLUMN administrative_receipt_date DATE",
            learner_columns,
        ),
        # Procedencia de los datos del aprendiz (lista JSON de fuentes).
        "data_sources": (
            "data_sources",
            "ALTER TABLE learners ADD COLUMN data_sources TEXT",
            learner_columns,
        ),
        # Resolucion manual de un conflicto CERTIFICADOS/PENDIENTES. Sin esta
        # columna, las bases existentes no podrian distinguir una resolucion
        # explicita de un estado asignado automaticamente por la importacion.
        "conflict_resolution": (
            "conflict_resolution",
            "ALTER TABLE learners ADD COLUMN conflict_resolution VARCHAR(30)",
            learner_columns,
        ),
        # Ultima decision manual de desempate. Permite reaplicarla en silencio
        # si el documento vuelve a la interseccion, sin bloquear el estado
        # vigente cuando la hoja ya lo dejo en una sola lista.
        "last_conflict_resolution": (
            "last_conflict_resolution",
            "ALTER TABLE learners ADD COLUMN last_conflict_resolution VARCHAR(30)",
            learner_columns,
        ),
        # Fechas del aprendiz que ya existian en el modelo pero no estaban en la
        # migracion. En bases antiguas su ausencia hacia que todo quedara "Sin
        # fecha"; se agregan de forma compatible hacia adelante.
        "termination_date": (
            "termination_date",
            "ALTER TABLE learners ADD COLUMN termination_date DATE",
            learner_columns,
        ),
        # Fecha de evaluación de la etapa productiva (ACTAS 2026). Dato de
        # seguimiento del expediente, no un requisito de la matriz.
        "evaluation_date": (
            "evaluation_date",
            "ALTER TABLE learners ADD COLUMN evaluation_date DATE",
            learner_columns,
        ),
        "start_date": (
            "start_date",
            "ALTER TABLE learners ADD COLUMN start_date DATE",
            learner_columns,
        ),
        # Estado recuperable del lote detenido por conflictos
        # CERTIFICADOS/PENDIENTES detectados por la sincronizacion automatica.
        "pending_validation_id": (
            "pending_validation_id",
            "ALTER TABLE sheet_sync_config ADD COLUMN pending_validation_id VARCHAR(64)",
            sheet_sync_columns,
        ),
        "pending_conflict_count": (
            "pending_conflict_count",
            "ALTER TABLE sheet_sync_config ADD COLUMN pending_conflict_count INTEGER NOT NULL DEFAULT 0",
            sheet_sync_columns,
        ),
        "pending_conflict_fingerprint": (
            "pending_conflict_fingerprint",
            "ALTER TABLE sheet_sync_config ADD COLUMN pending_conflict_fingerprint VARCHAR(64)",
            sheet_sync_columns,
        ),
        "pending_hash": (
            "pending_hash",
            "ALTER TABLE sheet_sync_config ADD COLUMN pending_hash VARCHAR(64)",
            sheet_sync_columns,
        ),
        "pending_file_name": (
            "pending_file_name",
            "ALTER TABLE sheet_sync_config ADD COLUMN pending_file_name VARCHAR(255)",
            sheet_sync_columns,
        ),
        "pending_content": (
            "pending_content",
            "ALTER TABLE sheet_sync_config ADD COLUMN pending_content BLOB",
            sheet_sync_columns,
        ),
        "pending_conflicts_json": (
            "pending_conflicts_json",
            "ALTER TABLE sheet_sync_config ADD COLUMN pending_conflicts_json TEXT",
            sheet_sync_columns,
        ),
        "pending_preview_json": (
            "pending_preview_json",
            "ALTER TABLE sheet_sync_config ADD COLUMN pending_preview_json TEXT",
            sheet_sync_columns,
        ),
        "notified_at": (
            "notified_at",
            "ALTER TABLE sheet_sync_config ADD COLUMN notified_at DATETIME",
            sheet_sync_columns,
        ),
        # Auditoria de una decision de conflicto columna/motivo. ``source`` ya
        # identifica el evento de historial; ``decision_source`` distingue si
        # lo decidio el usuario, una accion por lote o una regla automatica.
        "decision_source": (
            "decision_source",
            "ALTER TABLE requirement_status_history ADD COLUMN decision_source VARCHAR(20)",
            requirement_history_columns,
        ),
        # Huella del contraste original. Una reimportacion reutiliza la decision
        # solo mientras la columna, el motivo y el nivel no cambien.
        "conflict_fingerprint": (
            "conflict_fingerprint",
            "ALTER TABLE requirement_status_history ADD COLUMN conflict_fingerprint VARCHAR(40)",
            requirement_history_columns,
        ),
        # Fecha de negocio del requisito (recibido según ACTAS 2026). Se separa
        # de ``recorded_at`` para no confundir la fecha de importación con la
        # fecha real de recibido del paz y salvo.
        "received_date": (
            "received_date",
            "ALTER TABLE requirement_status_history ADD COLUMN received_date DATE",
            requirement_history_columns,
        ),
    }
    with target.begin() as connection:
        for column, (_, statement, existing_columns) in migrations.items():
            if existing_columns and column not in existing_columns:
                connection.execute(text(statement))
        # Bases anteriores guardaban la fecha de recibido dentro de
        # ``recorded_at`` con una nota estable. Se recupera como fecha de negocio
        # sin tocar la marca de importación. Solo aplica si la tabla ya existía
        # (esquemas muy antiguos pueden no tener historial de requisitos).
        if {"recorded_at", "note"} <= requirement_history_columns:
            connection.execute(
                text(
                    "UPDATE requirement_status_history SET received_date = DATE(recorded_at) "
                    "WHERE received_date IS NULL "
                    "AND note = 'Fecha de recibido según consolidado'"
                )
            )
        _migrate_informe_gestion_anexos(connection, inspector, anexos_columns)
        # Backfill para bases creadas antes de ``source_type``: el historial
        # guardaba la etiqueta visible del tipo ACTAS completo.
        connection.execute(
            text(
                "UPDATE import_history SET source_type = 'actas_completo' "
                "WHERE source_type IS NULL AND information_type = :label"
            ),
            {"label": "Excel institucional (ACTAS 2026)"},
        )
