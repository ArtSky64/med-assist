import os
from datetime import date
from decimal import Decimal
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, text
from sqlalchemy.orm import sessionmaker

from medassist.config import Settings
from medassist.main import create_app
from medassist.postgres_repository import PostgresDocumentRepository
from medassist.schemas import LabResult, ParseResult
from medassist.search import CatalogSearch

DSN = os.getenv("MEDASSIST_TEST_DSN")
pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(not DSN, reason="Set MEDASSIST_TEST_DSN to a migrated PostgreSQL database"),
]


@pytest.fixture
def repository():
    sessions = sessionmaker(create_engine(DSN, pool_pre_ping=True), expire_on_commit=False)
    return PostgresDocumentRepository(sessions), sessions


def test_full_document_cycle_is_owner_scoped(repository):
    repo, sessions = repository
    owner = uuid4()
    document_id = uuid4()
    object_key = f"documents/{document_id}.pdf"

    with sessions() as session, session.begin():
        session.execute(
            text(
                "INSERT INTO users (id, email, password_hash, consent_given_at) "
                "VALUES (:id, :email, 'hash', now())"
            ),
            {"id": owner, "email": f"{owner}@example.test"},
        )
        audit_id = session.scalar(
            text(
                "INSERT INTO audit_log (user_id, action, ip_address, created_at) "
                "VALUES (:id, 'login', '127.0.0.1', now()) RETURNING id"
            ),
            {"id": owner},
        )

    try:
        assert repo.get_validity_rule("oak") is not None
        assert repo.create_processing(
            document_id=document_id, owner_id=str(owner), object_key=object_key,
            file_name="lab.pdf", file_size_bytes=10, template="basic",
            measured_at=date(2026, 4, 1),
        ) is True

        parsed = ParseResult(
            status="parsed", template="basic", parse_confidence="high",
            results=[
                LabResult(
                    indicator_code="HGB", raw_value="120", value=Decimal("120"), unit="г/л",
                    ref_min=Decimal("110"), ref_max=Decimal("140"), ref_sex="female",
                    measured_at=date(2026, 4, 1), parse_confidence="high", needs_review=True,
                )
            ],
            warnings=[],
        )
        assert repo.finish(
            document_id=document_id, owner_id=str(owner), result=parsed,
        ) is True

        documents, total = repo.list_documents(owner_id=str(owner))
        assert total == 1
        assert documents[0]["file_key"] == object_key
        assert repo.get_document(document_id=document_id, owner_id=str(uuid4())) is None

        results = repo.get_document_results(document_id=document_id, owner_id=str(owner))
        assert results is not None and len(results) == 1
        result_id = results[0]["id"]

        updated = repo.update_lab_result(
            result_id=result_id, owner_id=str(owner), updates={"value": Decimal("118")},
        )
        assert updated is not None and updated["value"] == Decimal("118")
        assert repo.update_lab_result(
            result_id=result_id, owner_id=str(uuid4()), updates={"value": Decimal("1")},
        ) is None

        assert repo.confirm_document_results(
            document_id=document_id, owner_id=str(owner),
        ) == 1
        assert repo.get_document_results(
            document_id=document_id, owner_id=str(owner),
        )[0]["is_confirmed_by_user"] is True

        manual = repo.add_manual_result(
            document_id=document_id, owner_id=str(owner),
            result_data={"indicator_code": "FERRITIN", "value": Decimal("15")},
        )
        assert manual is not None and manual["source"] == "manual"
        assert repo.add_manual_result(
            document_id=document_id, owner_id=str(owner),
            result_data={"indicator_code": "FERRITIN", "value": Decimal("16")},
        ) == "duplicate"

        event_id = uuid4()
        with sessions() as session, session.begin():
            session.execute(
                text(
                    "INSERT INTO medical_events "
                    "(id, user_id, event_type, title, event_date, is_significant) "
                    "VALUES (:id, :user_id, 'surgery', 'Аппендэктомия', :event_date, true)"
                ),
                {"id": event_id, "user_id": owner, "event_date": date(2026, 3, 1)},
            )

        query = [("document_ids", str(document_id))]
        settings = Settings(_env_file=None, embeddings_url=None, qwen_enabled=False)
        with TestClient(create_app(
            authenticate=lambda: str(owner), repository=repo, settings=settings,
            catalog_search=CatalogSearch(sessions, settings),
        )) as client:
            search = client.get("/search", params={"q": "Hb"})
            assert search.status_code == 200, search.text
            assert search.json()["used_fallback"] is True
            assert search.json()["items"][0]["indicator_code"] == "HGB"
            history = client.get("/insights/me/history/HGB", params={"unit": "г/л"})
            assert history.status_code == 200, history.text
            assert history.json()["total"] == 1
            assert history.json()["items"][0]["indicator_name"] == "Гемоглобин"
            explanation = client.get(f"/documents/{document_id}/results/{result_id}/explanation")
            assert explanation.status_code == 200, explanation.text
            assert explanation.json()["context_status"] == "available"
            questions_response = client.get("/conspect/questions", params=query)
            assert questions_response.status_code == 200, questions_response.text
            questions = questions_response.json()
            assert any(
                q["generated_by"] == "template" and "операцию" in q["question_text"]
                for q in questions
            )
            pdf_response = client.get("/conspect/pdf", params=query)
            assert pdf_response.status_code == 200, pdf_response.text
            assert pdf_response.content.startswith(b"%PDF")

        assert repo.delete_document(document_id=document_id, owner_id=str(owner)) == object_key
        assert repo.get_document(document_id=document_id, owner_id=str(owner)) is None

        assert repo.delete_account(owner_id=str(owner)) is not None
        with sessions() as session:
            audit_row = dict(
                session.execute(
                    text(
                        "SELECT user_id, ip_address, user_agent FROM audit_log WHERE id = :id"
                    ),
                    {"id": audit_id},
                ).mappings().one()
            )
        assert audit_row["user_id"] is None
        assert audit_row["ip_address"] is None
        assert audit_row["user_agent"] is None
    finally:
        repo.delete_account(owner_id=str(owner))
