from datetime import datetime, timedelta, timezone
from threading import Event
from uuid import UUID, uuid4

import pymupdf
import pytest
from fastapi import Header, HTTPException
from fastapi.testclient import TestClient

from medassist import main
from medassist.config import Settings
from medassist.deficiency_rules import REFERENCE_RULES
from medassist.integration import expire_stale_processing
from medassist.parser import MAX_BYTES
from medassist.security import AuditLog
from scripts.generate_fixtures import CASES, render
from tests.doubles import MemoryDocuments, MemoryStorage

pytestmark = pytest.mark.integration


def authenticate(authorization: str | None = Header(None)) -> str:
    if authorization != "Bearer synthetic-test":
        raise HTTPException(401)
    return "owner"


@pytest.fixture
def dependencies():
    return MemoryDocuments(), MemoryStorage(), []


@pytest.fixture
def client(dependencies):
    repo, storage, events = dependencies
    app = main.create_app(
        settings=Settings(_env_file=None), repository=repo, storage=storage,
        authenticate=authenticate, audit=AuditLog(events.append),
    )
    with TestClient(app, headers={"Authorization": "Bearer synthetic-test"}) as client:
        yield client


def upload(client, pdf=None, mime="application/pdf", **data):
    if pdf is None:
        pdf = render(CASES[0])
    return client.post("/documents/upload", files={"file": ("fixture.pdf", pdf, mime)}, data=data)


def test_conspect_compares_confirmed_result_using_selected_reference(client):
    case = next(case for case in CASES if case.name == "S11_sex_references")
    response = upload(client, pdf=render(case))
    assert response.status_code == 201
    document_id = response.json()["document_id"]
    document_path = f"/documents/{document_id}"
    params = {"document_ids": document_id}

    results = client.get(f"{document_path}/results")
    assert results.status_code == 200
    hgb = next(row for row in results.json() if row["indicator_code"] == "HGB")
    assert hgb["ref_min"] is None and hgb["ref_max"] is None
    assert client.post(f"{document_path}/confirm").status_code == 200
    insights = client.get("/insights/me")
    assert insights.status_code == 200
    insight = next(row for row in insights.json() if row["id"] == hgb["id"])
    assert insight["status"] == "unknown" and insight["rule"] is None
    questions = client.get("/conspect/questions", params=params)
    assert questions.status_code == 200
    assert all("HGB" not in question["reason"] for question in questions.json())

    updated = client.put(
        f"/lab-results/{hgb['id']}",
        json={"value": "125", "ref_sex": "M", "ref_min": "130", "ref_max": "170"},
    )
    assert updated.status_code == 200
    assert updated.json()["is_confirmed_by_user"] is False
    questions = client.get("/conspect/questions", params=params)
    assert questions.status_code == 200
    assert all("HGB" not in question["reason"] for question in questions.json())

    assert client.post(f"{document_path}/confirm").status_code == 200
    insights = client.get("/insights/me")
    assert insights.status_code == 200
    insight = next(row for row in insights.json() if row["id"] == hgb["id"])
    assert insight["status"] == "below"
    assert insight["rule"]["id"] == str(REFERENCE_RULES["HGB"]["id"])
    questions = client.get("/conspect/questions", params=params)
    assert questions.status_code == 200
    assert any("HGB" in question["reason"] for question in questions.json())
    pdf = client.get("/conspect/pdf", params=params)
    assert pdf.status_code == 200
    with pymupdf.open(stream=pdf.content, filetype="pdf") as document:
        rendered = "\n".join(page.get_text() for page in document)
    assert "130 – 170" in rendered
    assert "Ниже нормы" in rendered


def test_conspect_pdf_uses_edited_bounds(client):
    uploaded = upload(client)
    assert uploaded.status_code == 201
    document_id = uploaded.json()["document_id"]
    document_path = f"/documents/{document_id}"
    results = client.get(f"{document_path}/results")
    assert results.status_code == 200
    hgb = next(row for row in results.json() if row["indicator_code"] == "HGB")
    updated = client.put(
        f"/lab-results/{hgb['id']}", json={"ref_min": None, "ref_max": "100"},
    )
    assert updated.status_code == 200
    assert client.post(f"{document_path}/confirm").status_code == 200
    response = client.get("/conspect/pdf", params={"document_ids": document_id})
    assert response.status_code == 200
    with pymupdf.open(stream=response.content, filetype="pdf") as document:
        rendered = " ".join(" ".join(page.get_text().split()) for page in document)
    assert "<= 100" in rendered
    assert "Выше нормы" in rendered


def test_upload_commits_rows_for_authenticated_owner_and_creates_new_id(client, dependencies):
    repo, storage, events = dependencies
    pdf = render(CASES[0])
    first = upload(client, pdf, user_id="other", measured_at="2026-01-01T12:00:00Z")
    second = upload(client, pdf)
    assert first.status_code == second.status_code == 201
    body = first.json()
    assert set(body) == {"document_id", "parsing"}
    doc_id = UUID(body["document_id"])
    assert body["document_id"] != second.json()["document_id"]
    doc = repo.docs[doc_id]
    assert doc["owner_id"] == "owner"
    assert doc["status"] == "parsed"
    assert doc["file_name"] == "fixture.pdf"
    assert doc["file_size_bytes"] == len(pdf)
    assert storage.objects[doc["object_key"]] == pdf
    assert len(repo.results) == 10
    assert body["parsing"]["results"][0]["measured_at"] == "2026-01-01T12:00:00Z"
    assert [(event.actor_id, event.outcome) for event in events] == [
        ("owner", "success"), ("owner", "success"),
    ]


def test_unrecognized_pdf_is_persisted_as_failed(client, dependencies):
    response = upload(client, render(CASES[17]))
    assert response.status_code == 201
    assert response.json()["parsing"]["status"] == "failed"
    assert response.json()["parsing"]["parse_error_code"] == "PARSE_NO_INDICATORS"
    repo, _, events = dependencies
    assert next(iter(repo.docs.values()))["status"] == "failed"
    assert not repo.results
    assert events[0].outcome == "failed"


@pytest.mark.parametrize(("data", "mime", "status", "code"), [
    (b"html", "text/html", 415, "PARSE_UNSUPPORTED_MIME"),
    (b"html", "application/pdf", 415, "PARSE_INVALID_SIGNATURE"),
    (b"%PDF-1.7 broken", "application/pdf", 422, "PARSE_INVALID_PDF"),
    (b"%PDF" + b"0" * MAX_BYTES, "application/pdf", 413, "PARSE_FILE_TOO_LARGE"),
])
def test_reject_invalid_file(client, dependencies, data, mime, status, code):
    response = upload(client, data, mime)
    assert response.status_code == status
    assert response.json()["detail"]["code"] == code
    repo, storage, _ = dependencies
    assert not storage.objects and not repo.docs


@pytest.mark.parametrize("with_length", [True, False])
def test_multipart_body_limit_runs_before_auth(monkeypatch, with_length):
    monkeypatch.setattr(main, "MAX_UPLOAD_BODY", 256)

    def unexpected_auth():
        raise AssertionError("Oversized body reached authentication")

    headers = {"Content-Type": "multipart/form-data; boundary=fixture"}
    body = (
        b'--fixture\r\nContent-Disposition: form-data; name="file"; filename="f.pdf"\r\n'
        b'Content-Type: application/pdf\r\n\r\n%PDF' + b"0" * 256 + b"\r\n--fixture--\r\n"
    )
    content = body if with_length else iter((body[:128], body[128:]))
    with TestClient(main.create_app(authenticate=unexpected_auth)) as client:
        response = client.post("/documents/upload", headers=headers, content=content)
    assert response.status_code == 413
    assert response.json()["detail"]["code"] == "PARSE_FILE_TOO_LARGE"


@pytest.mark.parametrize(("variant", "code"), [
    ("image", "PARSE_NO_TEXT_LAYER"),
    ("too_many_pages", "PARSE_TOO_MANY_PAGES"),
    ("encrypted", "PARSE_ENCRYPTED"),
    ("owner_password", "PARSE_ENCRYPTED"),
])
def test_pdf_validation(client, variant, code):
    with pymupdf.open() as pdf:
        for _ in range(6 if variant == "too_many_pages" else 1):
            page = pdf.new_page()
            if variant == "image":
                with pymupdf.open(stream=render(CASES[0])) as source:
                    page.insert_image(page.rect, pixmap=source[0].get_pixmap())
            else:
                page.insert_text((40, 40), "synthetic")
        options = {}
        if variant in {"encrypted", "owner_password"}:
            options = {
                "encryption": pymupdf.PDF_ENCRYPT_AES_256, "owner_pw": "synthetic-owner",
                "user_pw": "synthetic-reader" if variant == "encrypted" else "",
            }
        data = pdf.tobytes(**options)
    response = upload(client, data)
    assert response.status_code == 422
    assert response.json()["detail"]["code"] == code


def test_auth_required_and_default_app_is_closed(client):
    client.headers.clear()
    assert upload(client).status_code == 401
    with TestClient(main.create_app()) as closed:
        assert upload(closed).status_code == 503


def test_rate_limit(dependencies):
    repo, storage, _ = dependencies
    app = main.create_app(
        settings=Settings(_env_file=None, upload_limit=1), repository=repo, storage=storage,
        authenticate=authenticate,
    )
    with TestClient(app, headers={"Authorization": "Bearer synthetic-test"}) as client:
        assert upload(client).status_code == 201
        assert upload(client).status_code == 429
    assert len(repo.docs) == 1


def test_storage_failure_does_not_create_document(client, dependencies, monkeypatch):
    def unavailable(*args):
        raise OSError("private storage credentials must not leak")

    repo, storage, events = dependencies
    monkeypatch.setattr(storage, "put", unavailable)
    response = upload(client)
    assert response.status_code == 503
    assert "credentials" not in response.text
    assert not repo.docs
    assert events[0].outcome == "failed"


@pytest.mark.parametrize("stage", ["extract_pages", "parse_pages"])
def test_timeout_cannot_persist_late_result(dependencies, monkeypatch, stage):
    repo, storage, events = dependencies
    release = Event()
    started = Event()
    done = Event()
    run_stage = getattr(main, stage)

    def late_parse(*args):
        started.set()
        release.wait(5)
        result = run_stage(*args)
        done.set()
        return result

    monkeypatch.setattr(main, stage, late_parse)
    monkeypatch.setattr(main, "PARSE_TIMEOUT", 0.3)
    app = main.create_app(
        settings=Settings(_env_file=None), repository=repo, storage=storage,
        authenticate=authenticate, audit=AuditLog(events.append),
    )
    pdf = render(CASES[0])
    with TestClient(app, headers={"Authorization": "Bearer synthetic-test"}) as client:
        try:
            response = upload(client, pdf)
            assert response.status_code == 504
            assert response.json()["detail"]["code"] == "PARSE_TIMEOUT"
            assert started.is_set()
        finally:
            release.set()
        assert done.wait(5)
    assert repo.finishes == [None]
    assert next(iter(repo.docs.values()))["status"] == "failed"
    assert next(iter(repo.docs.values()))["parse_error_code"] == "PARSE_TIMEOUT"
    assert repo.results == {}
    assert events[0].outcome == "timeout"
    assert events[0].action == "parse_timeout"


def test_owner_removed_during_parsing_cannot_be_restored(client, dependencies, monkeypatch):
    repo, _, events = dependencies
    parse_pages = main.parse_pages

    def remove_owner_then_parse(*args):
        repo.owners.remove("owner")
        repo.docs.clear()
        return parse_pages(*args)

    monkeypatch.setattr(main, "parse_pages", remove_owner_then_parse)
    assert upload(client).status_code == 409
    assert repo.results == repo.docs == {}
    assert events[-1].action == "parse_result_discarded_after_delete"


def test_owner_removed_before_processing_removes_unassociated_file(client, dependencies):
    repo, storage, _ = dependencies
    repo.owners.clear()
    assert upload(client).status_code == 409
    assert not storage.objects and not repo.docs


def test_stale_processing_is_guarded_by_owner_age_and_current_status(dependencies):
    repo, _, _ = dependencies
    now = datetime.now(timezone.utc)
    document_id = uuid4()
    assert repo.create_processing(
        document_id=document_id, owner_id="owner", object_key="synthetic.pdf",
        template="basic", measured_at=None, file_name="synthetic.pdf", file_size_bytes=100,
    )
    doc = repo.docs[document_id]
    doc["created_at"] = now - timedelta(hours=1)
    assert not expire_stale_processing(repo, document_id=document_id, owner_id="owner", now=now)
    doc["created_at"] -= timedelta(seconds=1)
    repo.owners.add("other")
    assert not expire_stale_processing(repo, document_id=document_id, owner_id="other", now=now)
    assert expire_stale_processing(repo, document_id=document_id, owner_id="owner", now=now)
    assert doc["status"] == "failed"
    assert doc["parse_error_code"] == "PARSE_STALE"
    assert not expire_stale_processing(repo, document_id=document_id, owner_id="owner", now=now)


def test_upload_accepts_measured_date(client):
    response = upload(client, measured_at="2026-10-01")
    assert response.status_code == 201
    assert response.json()["parsing"]["results"][0]["measured_at"] == "2026-10-01"


@pytest.mark.parametrize("operation", ["create_processing", "finish"])
def test_repository_failure_is_not_reported_as_success(client, dependencies, monkeypatch, operation):
    repo, _, _ = dependencies

    def unavailable(**kwargs):
        raise OSError("private database details")

    monkeypatch.setattr(repo, operation, unavailable)
    response = upload(client)
    assert response.status_code == 503
    assert "private database details" not in response.text
