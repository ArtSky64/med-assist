from decimal import Decimal
from uuid import uuid4

import pytest
from fastapi import Header, HTTPException
from fastapi.testclient import TestClient

from medassist.config import Settings
from medassist.main import create_app
from tests.doubles import MemoryDocuments, MemoryStorage

pytestmark = pytest.mark.integration


def authenticate(authorization: str | None = Header(None)) -> str:
    owner = {"Bearer synthetic-a": "owner", "Bearer synthetic-b": "other"}.get(authorization)
    if owner is None:
        raise HTTPException(401)
    return owner


def add_document(repo, owner):
    document_id = uuid4()
    assert repo.create_processing(
        document_id=document_id, owner_id=owner, object_key=f"{document_id}.pdf",
        template="basic", measured_at=None, file_name="synthetic.pdf", file_size_bytes=1,
    )
    return document_id


def add_result(repo, document_id, owner, code, *, unit="test-unit"):
    return repo.add_manual_result(
        document_id=document_id, owner_id=owner,
        result_data={
            "indicator_code": code, "value": Decimal("5"), "unit": unit,
            "ref_min": Decimal("10"), "ref_max": Decimal("20"),
        },
    )


@pytest.fixture
def repo():
    repository = MemoryDocuments()
    repository.owners.add("other")
    return repository


@pytest.fixture
def client(repo):
    with TestClient(create_app(
        settings=Settings(_env_file=None), authenticate=authenticate,
        repository=repo, storage=MemoryStorage(),
    )) as client:
        yield client


def test_insights_return_only_own_confirmed_results_and_matching_rules(client, repo):
    own = add_document(repo, "owner")
    foreign = add_document(repo, "other")
    matched = add_result(repo, own, "owner", "manual_matching")
    unmatched = add_result(repo, own, "owner", "manual_other_unit", unit="other-unit")
    add_result(repo, foreign, "other", "manual_matching")
    repo.confirm_document_results(document_id=own, owner_id="owner")
    repo.confirm_document_results(document_id=foreign, owner_id="other")
    add_result(repo, own, "owner", "manual_unconfirmed")

    rule = {
        "id": uuid4(), "indicator_code": "manual_matching", "unit": "test-unit",
        "condition_operator": "between", "threshold_value": Decimal("5"),
        "threshold_max": Decimal("7"), "attention_level": "attention",
        "explanation": "Синтетический пример для проверки.",
        "doctor_question": "Вопрос из тестового справочника",
    }
    repo.deficiency_rules.extend([
        {**rule, "id": uuid4(), "is_active": False},
        rule,
        {**rule, "id": uuid4(), "indicator_code": "manual_other_unit"},
    ])

    response = client.get("/insights/me", headers={"Authorization": "Bearer synthetic-a"})
    assert response.status_code == 200
    rows = {row["id"]: row for row in response.json()}
    assert rows.keys() == {str(matched["id"]), str(unmatched["id"])}
    insight = rows[str(matched["id"])]
    assert insight["document_id"] == str(own)
    assert insight["value"] == "5"
    assert insight["ref_min"] == "10"
    assert insight["ref_max"] == "20"
    assert insight["status"] == "below"
    assert insight["rule"] == {
        "id": str(rule["id"]), "attention_level": "attention", "explanation": rule["explanation"],
    }
    assert rows[str(unmatched["id"])]["rule"] is None


def test_insights_empty_and_unauthenticated(client):
    assert client.get("/insights/me").status_code == 401
    response = client.get("/insights/me", headers={"Authorization": "Bearer synthetic-a"})
    assert response.status_code == 200
    assert response.json() == []


def test_insights_repository_errors_do_not_disclose_details(client, repo, monkeypatch):
    def unavailable(*, owner_id):
        raise RuntimeError("synthetic internal detail")

    monkeypatch.setattr(repo, "list_confirmed_results", unavailable)
    response = client.get("/insights/me", headers={"Authorization": "Bearer synthetic-a"})
    assert response.status_code == 503
    assert response.json() == {"detail": "Не удалось получить отклонения"}
