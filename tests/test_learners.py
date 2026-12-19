from collections.abc import Generator
from datetime import date

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.database import Base, get_db
from app.main import app
from app.models import ImportHistory, ImportedRecord, Learner
from app.services.learners import _prepare_learner_row
from tests.conftest import csv_bytes


@pytest.fixture
def client(tmp_path) -> Generator[TestClient, None, None]:
    engine = create_engine(
        f"sqlite:///{tmp_path / 'learners.db'}",
        connect_args={"check_same_thread": False},
    )
    Base.metadata.create_all(bind=engine)
    session_factory = sessionmaker(bind=engine, autoflush=False, autocommit=False)

    def override_get_db():
        with session_factory() as session:
            yield session

    app.dependency_overrides[get_db] = override_get_db
    with TestClient(app, base_url="https://testserver") as test_client:
        test_client.session_factory = session_factory
        setup = test_client.post(
            "/api/auth/setup",
            json={"username": "admin", "password": "AdminPrueba123!"},
        )
        assert setup.status_code == 201, setup.text
        yield test_client
    app.dependency_overrides.clear()
    engine.dispose()


def seed_learners(client: TestClient, count: int = 26) -> None:
    with client.session_factory() as session:
        session.add_all(
            [
                Learner(
                    identification=str(1000 + index),
                    name=f"Aprendiz {index:02d}",
                    program="Programa Logistico" if index % 2 else "Programa Software",
                    group_code=str(3000 + index),
                    certification_status="Por certificar",
                )
                for index in range(count)
            ]
        )
        session.commit()


def test_prepare_learner_row_supports_real_df14a_columns():
    row = _prepare_learner_row(
        {
            "DOCUMENTO": "TI_1028865527",
            "NOMBRES": "SANTIAGO JIMENEZ ANGEL",
            "FICHA": 3466192,
            "PROGRAMA": "DESARROLLO PUBLICITARIO",
            "ESTADO_ASPIRANTE": 8,
        }
    )

    assert row == {
        "identification": "1028865527",
        "name": "SANTIAGO JIMENEZ ANGEL",
        "program": "DESARROLLO PUBLICITARIO",
        "group_code": "3466192",
        "training_type": None,
        "certification_status": "8",
        # Seguimiento de certificacion (ACTAS 2026): el DF14A no trae estos
        # campos, por eso quedan en None y no se inventan.
        "non_certification_reason": None,
        "certification_month": None,
        "instructor": None,
        "act_number": None,
        "email": None,
        "phone": None,
        "administrative_receipt_date": None,
        "termination_date": None,
        "evaluation_date": None,
        "tracking_notes": None,
    }


def test_learners_api_paginates_results(client: TestClient):
    seed_learners(client)

    response = client.get("/api/learners?page=2&page_size=5")

    assert response.status_code == 200
    body = response.json()
    assert body["total"] == 26
    assert body["page"] == 2
    assert body["pages"] == 6
    assert len(body["items"]) == 5


def test_learners_api_searches_name_program_and_group(client: TestClient):
    seed_learners(client)

    expected_totals = {"Aprendiz 03": 1, "Software": 13, "3003": 1}
    for search, expected_total in expected_totals.items():
        response = client.get("/api/learners", params={"search": search})
        assert response.status_code == 200
        assert response.json()["total"] == expected_total


def test_learners_api_rejects_invalid_pagination(client: TestClient):
    assert client.get("/api/learners?page=0").status_code == 422
    assert client.get("/api/learners?page_size=101").status_code == 422


def test_learners_api_returns_empty_search_result(client: TestClient):
    seed_learners(client)

    response = client.get("/api/learners", params={"search": "No existe"})

    assert response.status_code == 200
    assert response.json()["items"] == []
    assert response.json()["total"] == 0
    assert response.json()["pages"] == 0


def test_learners_api_migrates_existing_imported_records_when_table_is_empty(client: TestClient):
    with client.session_factory() as session:
        history = ImportHistory(
            file_name="legacy.csv",
            information_type="DF14A",
            records_count=1,
            status="completed",
        )
        session.add(history)
        session.flush()
        session.add(
            ImportedRecord(
                import_id=history.id,
                information_type="df14a",
                record_key="legacy-row",
                row_number=2,
                payload='{"DOCUMENTO": "CC_12345", "NOMBRES": "Aprendiz legado", "FICHA": 4567}',
            )
        )
        session.commit()

    response = client.get("/api/learners")

    assert response.status_code == 200
    assert response.json()["total"] == 1
    assert response.json()["items"][0]["identification"] == "12345"


def test_learner_search_matches_name_document_program_group_and_status(client: TestClient):
    with client.session_factory() as session:
        session.add_all(
            [
                Learner(
                    identification="2001",
                    name="Ana Nombre",
                    program="Programa Redes",
                    group_code="FICHA-01",
                    certification_status="Por certificar",
                ),
                Learner(
                    identification="2002",
                    name="Bruno",
                    program="Programa Software",
                    group_code="FICHA-02",
                    certification_status="Certificado",
                ),
            ]
        )
        session.commit()

    for term in ("Ana Nombre", "2001", "Programa Redes", "FICHA-01", "Por certificar"):
        response = client.get("/api/learners", params={"search": term})
        assert response.status_code == 200
        assert [item["identification"] for item in response.json()["items"]] == ["2001"]

    response = client.get("/api/learners", params={"status": "Certificado"})
    assert response.status_code == 200
    assert [item["identification"] for item in response.json()["items"]] == ["2002"]


def test_por_certificar_filter_counts_registered_status_without_changing_requirements(
    client: TestClient,
):
    with client.session_factory() as session:
        session.add_all(
            [
                Learner(
                    identification="3001",
                    name="Carla Por Certificar",
                    certification_status="Por certificar",
                ),
                Learner(
                    identification="3002",
                    name="Diego Certificado",
                    certification_status="Certificado",
                ),
            ]
        )
        session.commit()

    learner_id = client.get("/api/learners", params={"search": "Carla"}).json()["items"][0]["id"]
    client.post(
        f"/api/learners/{learner_id}/requirements",
        json={"requirement_type": "documentation", "status": "Cumplido"},
    )
    before = client.get(f"/api/learners/{learner_id}/requirements").json()["items"]

    all_learners = client.get("/api/learners")
    filtered = client.get("/api/learners", params={"status": "Por Certificar"})

    assert all_learners.json()["por_certificar_total"] == 1
    assert filtered.json()["total"] == 1
    assert [item["identification"] for item in filtered.json()["items"]] == ["3001"]
    assert client.get("/api/learners", params={"status": "Certificado"}).json()["total"] == 1
    assert client.get(f"/api/learners/{learner_id}/requirements").json()["items"] == before


def test_status_counts_are_global_and_include_sin_estado(client: TestClient):
    with client.session_factory() as session:
        session.add_all(
            [
                Learner(identification="4001", name="Uno", certification_status="CERTIFICADOS"),
                Learner(identification="4002", name="Dos", certification_status="PENDIENTE"),
                Learner(identification="4003", name="Tres", certification_status="Por Certificar"),
                Learner(identification="4004", name="Cuatro", certification_status=None),
            ]
        )
        session.commit()

    # El filtro reduce la pagina, pero los conteos siguen siendo globales.
    filtered = client.get("/api/learners", params={"status": "PENDIENTE"}).json()

    assert filtered["total"] == 1
    counts = {item["status"]: item["count"] for item in filtered["status_counts"]}
    assert counts == {
        "CERTIFICADOS": 1,
        "PENDIENTE": 1,
        "Por Certificar": 1,
        "Sin estado": 1,
    }

    sin_estado = client.get("/api/learners", params={"status": "Sin estado"}).json()
    assert sin_estado["total"] == 1
    assert [item["identification"] for item in sin_estado["items"]] == ["4004"]


def test_requirements_can_be_created_updated_and_retrieved(client: TestClient):
    seed_learners(client, count=1)
    learner_id = client.get("/api/learners").json()["items"][0]["id"]

    created = client.post(
        f"/api/learners/{learner_id}/requirements",
        json={
            "requirement_type": "documentation",
            "status": "Pendiente",
            "observations": "Falta documento de identidad.",
        },
    )
    assert created.status_code == 201
    requirement_id = created.json()["id"]

    updated = client.patch(
        f"/api/learners/{learner_id}/requirements/{requirement_id}",
        json={
            "requirement_type": "documentation",
            "status": "Cumplido",
            "observations": "Validado el 07/10/2026.",
        },
    )
    assert updated.status_code == 200
    assert updated.json()["status"] == "Cumplido"

    listed = client.get(f"/api/learners/{learner_id}/requirements")
    assert listed.status_code == 200
    assert listed.json()["items"][0]["observations"] == "Validado el 07/10/2026."

    detail = client.get(f"/api/learners/{learner_id}")
    assert detail.status_code == 200
    # El detalle solo lista los requisitos registrados; se busca por tipo en
    # lugar de asumir una plantilla de cinco posiciones.
    requirements = {item["requirement_type"]: item for item in detail.json()["requirements"]}
    assert requirements["documentation"]["status"] == "Cumplido"


def test_learner_detail_without_requirements_lists_no_empty_template(client: TestClient):
    seed_learners(client, count=1)
    learner_id = client.get("/api/learners").json()["items"][0]["id"]

    detail = client.get(f"/api/learners/{learner_id}")

    assert detail.status_code == 200
    # Antes se devolvia una plantilla de cinco tipos vacios; ahora el detalle
    # solo muestra requisitos realmente registrados (aqui ninguno).
    assert detail.json()["requirements"] == []
    assert client.get("/api/learners/with-pending-requirements").json()["items"] == []


def test_pending_requirements_only_include_registered_pending_status(client: TestClient):
    seed_learners(client, count=3)
    learners = client.get("/api/learners").json()["items"]
    client.post(
        f"/api/learners/{learners[0]['id']}/requirements",
        json={"requirement_type": "documentation", "status": "Pendiente"},
    )
    client.post(
        f"/api/learners/{learners[1]['id']}/requirements",
        json={"requirement_type": "documentation", "status": "Cumplido"},
    )
    client.post(
        f"/api/learners/{learners[2]['id']}/requirements",
        json={"requirement_type": "documentation", "status": "No aplica"},
    )

    response = client.get("/api/learners/with-pending-requirements")

    assert response.status_code == 200
    assert [item["id"] for item in response.json()["items"]] == [learners[0]["id"]]
    assert response.json()["items"][0]["pending_count"] == 1


def test_requirements_validate_learner_type_status_and_duplicates(client: TestClient):
    seed_learners(client, count=1)
    learner_id = client.get("/api/learners").json()["items"][0]["id"]

    assert client.post(
        f"/api/learners/{learner_id}/requirements",
        json={"requirement_type": "unknown", "status": "Pendiente"},
    ).status_code == 400
    assert client.post(
        f"/api/learners/{learner_id}/requirements",
        json={"requirement_type": "documentation", "status": "Otro"},
    ).status_code == 400
    assert client.post(
        f"/api/learners/{learner_id}/requirements",
        json={"requirement_type": "documentation", "status": "Pendiente"},
    ).status_code == 201
    assert client.post(
        f"/api/learners/{learner_id}/requirements",
        json={"requirement_type": "documentation", "status": "Cumplido"},
    ).status_code == 400
    assert client.get("/api/learners/9999/requirements").status_code == 404
    assert client.patch(
        f"/api/learners/9999/requirements/1",
        json={"requirement_type": "documentation", "status": "Cumplido"},
    ).status_code == 404


def test_learner_detail_returns_404_for_unknown_id(client: TestClient):
    assert client.get("/api/learners/9999").status_code == 404


def test_learner_detail_includes_associated_acts_and_empty_history(client: TestClient):
    seed_learners(client, count=1)
    learner_id = client.get("/api/learners").json()["items"][0]["id"]
    act_id = client.post(
        "/api/acts",
        json={"number": "ACT-DET-01", "act_date": "2026-10-09", "act_type": "Certificacion"},
    ).json()["id"]
    client.post(
        f"/api/acts/{act_id}/learners",
        json={"learner_id": learner_id, "observations": "Incluido en el acta"},
    )

    detail = client.get(f"/api/learners/{learner_id}")

    assert detail.status_code == 200
    body = detail.json()
    assert set(body) >= {"basic_info", "requirements", "acts", "history", "dates"}
    assert len(body["acts"]) == 1
    assert body["acts"][0]["number"] == "ACT-DET-01"
    assert body["acts"][0]["observations"] == "Incluido en el acta"
    assert body["history"] == []

    client.delete(f"/api/acts/{act_id}/learners/{learner_id}")
    after = client.get(f"/api/learners/{learner_id}").json()
    assert after["acts"] == []


def test_learner_detail_returns_multiple_associated_acts(client: TestClient):
    seed_learners(client, count=1)
    learner_id = client.get("/api/learners").json()["items"][0]["id"]
    for number in ("ACT-MULTI-01", "ACT-MULTI-02"):
        act_id = client.post(
            "/api/acts",
            json={"number": number, "act_date": "2026-10-09", "act_type": "Certificacion"},
        ).json()["id"]
        client.post(
            f"/api/acts/{act_id}/learners",
            json={"learner_id": learner_id, "observations": f"Nota {number}"},
        )

    body = client.get(f"/api/learners/{learner_id}").json()

    assert {act["number"] for act in body["acts"]} == {"ACT-MULTI-01", "ACT-MULTI-02"}
    assert {act["observations"] for act in body["acts"]} == {"Nota ACT-MULTI-01", "Nota ACT-MULTI-02"}


def test_learner_detail_exposes_dates_and_empty_acts_for_learner_without_associations(client: TestClient):
    with client.session_factory() as session:
        session.add(
            Learner(
                identification="9100",
                name="Fecha Aprendiz",
                program="Programa",
                group_code="1",
                start_date=date(2026, 1, 15),
                termination_date=date(2026, 12, 20),
            )
        )
        session.commit()
    learner_id = client.get("/api/learners").json()["items"][0]["id"]

    body = client.get(f"/api/learners/{learner_id}").json()

    assert body["acts"] == []
    assert body["dates"] == {
        "start_date": "2026-01-15",
        "termination_date": "2026-12-20",
        "evaluation_date": None,
    }


def test_learner_detail_history_is_always_empty_even_with_imports(client: TestClient):
    content = csv_bytes("identificacion,nombre,FICHA\n1001,Ana,3001\n")
    response = client.post(
        "/api/files/validate",
        data={"information_type": "df14a"},
        files={"file": ("df14a.csv", content, "text/csv")},
    )
    validation_id = response.json()["validation_id"]
    client.post(f"/api/imports/{validation_id}/confirm", json={"accept_missing_complementaria": True})
    learner_id = client.get("/api/learners").json()["items"][0]["id"]

    body = client.get(f"/api/learners/{learner_id}").json()

    assert body["history"] == []


def test_requirement_patch_rejects_requirement_from_another_learner(client: TestClient):
    seed_learners(client, count=2)
    learners = client.get("/api/learners").json()["items"]
    created = client.post(
        f"/api/learners/{learners[0]['id']}/requirements",
        json={"requirement_type": "documentation", "status": "Pendiente"},
    )
    requirement_id = created.json()["id"]

    response = client.patch(
        f"/api/learners/{learners[1]['id']}/requirements/{requirement_id}",
        json={"requirement_type": "documentation", "status": "Cumplido"},
    )

    assert response.status_code == 404


def test_list_learners_exposes_sources_and_requirements_summary(client: TestClient):
    """El listado trae origen y resumen de requisitos sin abrir el detalle."""
    seed_learners(client, count=1)
    learner_id = client.get("/api/learners").json()["items"][0]["id"]
    client.post(
        f"/api/learners/{learner_id}/requirements",
        json={"requirement_type": "carnet", "status": "Pendiente"},
    )
    client.post(
        f"/api/learners/{learner_id}/requirements",
        json={"requirement_type": "biblioteca", "status": "Cumplido"},
    )

    item = client.get("/api/learners").json()["items"][0]

    # Un aprendiz sin importacion no inventa origen.
    assert item["data_sources"] == []
    assert item["pending_count"] == 1
    assert item["requirements_total"] == 2
    assert item["requirements_summary"] == {
        "pending": ["Destrucción de carnet"],
        "fulfilled_count": 1,
        "na_count": 0,
        "info_count": 0,
        "total": 2,
    }


def test_list_learners_distinguishes_no_requirements_from_zero_pending(
    client: TestClient,
):
    """Sin matriz (total 0) no es lo mismo que matriz completa (total > 0)."""
    seed_learners(client, count=2)
    learners = client.get("/api/learners").json()["items"]
    learner_with_requirements = learners[0]
    learner_without_requirements = learners[1]
    client.post(
        f"/api/learners/{learner_with_requirements['id']}/requirements",
        json={"requirement_type": "biblioteca", "status": "Cumplido"},
    )

    items = client.get("/api/learners").json()["items"]
    by_id = {item["id"]: item for item in items}

    complete = by_id[learner_with_requirements["id"]]
    assert complete["pending_count"] == 0
    assert complete["requirements_total"] == 1

    empty = by_id[learner_without_requirements["id"]]
    assert empty["pending_count"] == 0
    assert empty["requirements_total"] == 0


def test_list_learners_filters_by_missing_requirement(client: TestClient):
    """``missing_requirement`` deja solo quien tiene ese tipo en Pendiente."""
    seed_learners(client, count=3)
    learners = client.get("/api/learners").json()["items"]
    client.post(
        f"/api/learners/{learners[0]['id']}/requirements",
        json={"requirement_type": "carnet", "status": "Pendiente"},
    )
    client.post(
        f"/api/learners/{learners[1]['id']}/requirements",
        json={"requirement_type": "carnet", "status": "Cumplido"},
    )
    client.post(
        f"/api/learners/{learners[2]['id']}/requirements",
        json={"requirement_type": "saber_tyt", "status": "Pendiente"},
    )

    response = client.get("/api/learners", params={"missing_requirement": "carnet"})

    assert response.status_code == 200
    body = response.json()
    assert [item["id"] for item in body["items"]] == [learners[0]["id"]]
    # El listado expone el mapa de tipos para poblar el filtro en el frontend.
    assert body["requirement_types"]["carnet"] == "Destrucción de carnet"

    vacio = client.get(
        "/api/learners", params={"missing_requirement": "certificado_empresa"}
    )
    assert vacio.json()["items"] == []


def test_list_learners_filters_by_multiple_missing_requirements(client: TestClient):
    """Varios ``missing_requirement`` se combinan con OR en estado Pendiente."""
    seed_learners(client, count=3)
    learners = client.get("/api/learners").json()["items"]
    client.post(
        f"/api/learners/{learners[0]['id']}/requirements",
        json={"requirement_type": "carnet", "status": "Pendiente"},
    )
    client.post(
        f"/api/learners/{learners[1]['id']}/requirements",
        json={"requirement_type": "saber_tyt", "status": "Pendiente"},
    )
    client.post(
        f"/api/learners/{learners[2]['id']}/requirements",
        json={"requirement_type": "carnet", "status": "Cumplido"},
    )

    response = client.get(
        "/api/learners",
        params=[
            ("missing_requirement", "carnet"),
            ("missing_requirement", "saber_tyt"),
        ],
    )

    assert response.status_code == 200
    assert [item["id"] for item in response.json()["items"]] == [
        learners[0]["id"],
        learners[1]["id"],
    ]


def test_list_learners_filters_by_non_certification_reason(client: TestClient):
    """El drill-down por causa compara motivos sin tildes ni mayusculas.

    La hoja PENDIENTES puede guardar varias causas en una sola celda
    ("APE, No anexa T&T"); se filtra por contenido para no perder esos casos.
    """
    with client.session_factory() as session:
        session.add_all(
            [
                Learner(
                    identification="9001",
                    name="UNO",
                    certification_status="PENDIENTE",
                    non_certification_reason="APE, No anexa T&T",
                ),
                Learner(
                    identification="9002",
                    name="DOS",
                    certification_status="PENDIENTE",
                    non_certification_reason="Documento Vencido",
                ),
                Learner(
                    identification="9003",
                    name="TRES",
                    certification_status="CERTIFICADOS",
                    non_certification_reason=None,
                ),
            ]
        )
        session.commit()

    una = client.get("/api/learners", params={"reason": "no anexa t&t"})
    assert una.status_code == 200
    assert [item["identification"] for item in una.json()["items"]] == ["9001"]

    # Varias causas se combinan con OR.
    varias = client.get(
        "/api/learners",
        params=[("reason", "ape"), ("reason", "documento vencido")],
    )
    assert sorted(item["identification"] for item in varias.json()["items"]) == [
        "9001",
        "9002",
    ]

    # Sin tildes ni mayusculas: "Vencido" con otra capitalizacion encuentra igual.
    normalizada = client.get(
        "/api/learners", params={"reason": "DOCUMENTO VENCIDO"}
    )
    assert [item["identification"] for item in normalizada.json()["items"]] == ["9002"]

    vacia = client.get("/api/learners", params={"reason": "causa inexistente"})
    assert vacia.json()["items"] == []


def test_list_learners_filters_by_act_number_tolerantly(client: TestClient):
    """El drill-down por acta tolera ceros a la izquierda y busca en ``search``."""
    with client.session_factory() as session:
        session.add_all(
            [
                Learner(
                    identification="9101",
                    name="ACTA UNO",
                    certification_status="CERTIFICADOS",
                    act_number="362025",
                ),
                Learner(
                    identification="9102",
                    name="ACTA DOS",
                    certification_status="PENDIENTE",
                    act_number="041",
                ),
                Learner(
                    identification="9103",
                    name="SIN ACTA",
                    certification_status="PENDIENTE",
                    act_number=None,
                ),
            ]
        )
        session.commit()

    exacta = client.get("/api/learners", params={"act_number": "362025"})
    assert [item["identification"] for item in exacta.json()["items"]] == ["9101"]

    # "41" encuentra el acta "041" y "ACTA 41" tambien.
    con_ceros = client.get("/api/learners", params={"act_number": "41"})
    assert [item["identification"] for item in con_ceros.json()["items"]] == ["9102"]
    con_prefijo = client.get("/api/learners", params={"act_number": "ACTA 41"})
    assert [item["identification"] for item in con_prefijo.json()["items"]] == ["9102"]

    # La busqueda libre tambien incluye el numero de acta.
    por_busqueda = client.get("/api/learners", params={"search": "362025"})
    assert [item["identification"] for item in por_busqueda.json()["items"]] == [
        "9101"
    ]
