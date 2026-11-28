import re
from datetime import date, timedelta
from pathlib import Path
from uuid import uuid4

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from medassist.documents_router import create_documents_router
from medassist.validity import calculate_validity


@pytest.mark.parametrize(
    ("today", "expected_status"),
    [
        (date(2026, 4, 5), "valid"),
        (date(2026, 4, 6), "expiring"),
        (date(2026, 4, 9), "expiring"),
        (date(2026, 4, 10), "expiring"),
        (date(2026, 4, 11), "expired"),
    ],
)
def test_computed_expiry_and_warning_window(today, expected_status):
    status, expires_at = calculate_validity(
        date_issued=date(2026, 4, 1),
        validity_days=9,
        warning_days=4,
        today=today,
    )

    assert status == expected_status
    assert expires_at == date(2026, 4, 10)


def test_explicit_expiry_takes_precedence_over_computed_expiry():
    status, expires_at = calculate_validity(
        date_issued=date(2026, 4, 1),
        expires_at=date(2026, 5, 1),
        validity_days=9,
        warning_days=4,
        today=date(2026, 4, 20),
    )

    assert status == "valid"
    assert expires_at == date(2026, 5, 1)


def test_explicit_past_expiry_takes_precedence_over_future_computed_expiry():
    status, expires_at = calculate_validity(
        date_issued=date(2026, 4, 1),
        expires_at=date(2026, 4, 5),
        validity_days=90,
        today=date(2026, 4, 6),
    )

    assert status == "expired"
    assert expires_at == date(2026, 4, 5)


@pytest.mark.parametrize(
    "kwargs",
    [
        {},
        {"date_issued": date(2026, 4, 1)},
        {"date_issued": date(2026, 4, 1), "validity_days": 0},
        {"date_issued": date(2026, 4, 1), "validity_days": 14, "expires_at_required": True},
    ],
)
def test_missing_rule_or_required_dates_never_invent_expiry(kwargs):
    status, expires_at = calculate_validity(today=date(2026, 4, 1), **kwargs)

    assert status == "unknown"
    assert expires_at is None


@pytest.mark.parametrize(
    ("validity_days", "warning_days"),
    [(-1, 0), (None, -1)],
)
def test_negative_rule_values_are_rejected(validity_days, warning_days):
    with pytest.raises(ValueError):
        calculate_validity(validity_days=validity_days, warning_days=warning_days)


def test_documents_endpoint_uses_configured_rule_and_shared_calculation():
    today = date.today()
    document = {
        "id": uuid4(),
        "document_type": "oak",
        "file_name": "lab.pdf",
        "file_size_bytes": 123,
        "mime_type": "application/pdf",
        "parse_status": "parsed",
        "date_issued": today - timedelta(days=8),
        "expires_at": None,
        "created_at": today,
        "updated_at": today,
    }

    class Repository:
        def list_documents(self, *, owner_id, limit, offset):
            return [document], 1

        def finish(self, **kwargs):
            return True

        def get_document(self, *, document_id, owner_id):
            return document if document_id == document["id"] else None

    app = FastAPI()
    app.include_router(
        create_documents_router(
            get_owner=lambda: "test-owner",
            get_repository=lambda: Repository(),
            get_storage=lambda: None,
            get_audit=lambda: None,
            get_validity_rule=lambda document_type: {
                "validity_days": 10,
                "warning_days": 3,
                "expires_at_required": False,
            },
        )
    )

    with TestClient(app) as client:
        list_response = client.get("/documents")
        detail_response = client.get(f"/documents/{document['id']}")

    assert list_response.status_code == detail_response.status_code == 200
    list_item = list_response.json()["items"][0]
    detail_item = detail_response.json()
    for item in (list_item, detail_item):
        assert item["validity_status"] == "expiring"
        assert item["expires_at"] == (today + timedelta(days=2)).isoformat()


def test_t6_seed_contains_the_complete_unique_minimum_and_is_rerunnable():
    project_root = Path(__file__).parents[1]
    seed_path = project_root / "infrastructure" / "database-local" / "database" / "02_seed.sql"
    schema_path = project_root / "infrastructure" / "database-local" / "database" / "01_schema.sql"
    sql = seed_path.read_text(encoding="utf-8")
    schema = schema_path.read_text(encoding="utf-8")

    template_insert = re.search(
        r"INSERT INTO public\.lab_templates.*?VALUES(.*?)ON CONFLICT \(code\)",
        sql,
        re.DOTALL,
    )
    assert template_insert is not None
    template_codes = re.findall(r"\('([^']+)'\s*,", template_insert.group(1))
    assert template_codes == ["basic", "extended"]

    indicator_seed = re.search(
        r"WITH seed\s*\(.*?\)\s*AS\s*\(\s*VALUES(.*?)\n\)\s*INSERT INTO public\.indicator_dict",
        sql,
        re.DOTALL,
    )
    assert indicator_seed is not None
    indicator_codes = re.findall(r"^\s*\('([A-Z][A-Z0-9_]*)'", indicator_seed.group(1), re.MULTILINE)
    assert len(indicator_codes) == 28
    assert len(set(indicator_codes)) == 28
    assert {"HGB", "RBC", "HCT", "PLT", "WBC", "MCV", "MCH", "MCHC", "RDW"} <= set(indicator_codes)

    assert re.search(r"VALUES\s*\(\s*'oak',\s*NULL,\s*false,\s*0,", sql)
    assert "срок действия не утверждён" in sql.casefold()
    assert "ON CONFLICT (code) DO UPDATE" in sql
    assert "ON CONFLICT (indicator_code) DO UPDATE" in sql
    assert "ON CONFLICT (document_type) DO UPDATE" in sql
    assert "Временное правило прототипа из проектного задания; срок требует согласования командой." in sql
    assert "SET validity_days = NULL" in sql
    assert "Fail the database initialization if the minimum catalog is incomplete" in sql
    assert "UNIQUE (code)" in schema
    assert "UNIQUE (indicator_code)" in schema
    assert "UNIQUE (document_type)" in schema
