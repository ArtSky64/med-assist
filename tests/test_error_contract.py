import logging
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient

from medassist.auth import create_access_token, create_authenticate
from medassist.config import Settings
from medassist.main import create_app
from tests.doubles import MemoryDocuments, MemoryStorage
from tests.test_identity_api import MemoryIdentity


@pytest.fixture
def environment():
    settings = Settings(_env_file=None, jwt_secret="synthetic-secret-32-bytes-or-longer",
                        login_limit=1)
    identity = MemoryIdentity()
    repo = MemoryDocuments()
    app = create_app(
        settings=settings, identity_repository=identity,
        repository=repo, storage=MemoryStorage(),
        authenticate=create_authenticate(identity, settings),
    )
    with TestClient(app) as client:
        yield app, client, repo, settings


def test_authentication_codes_and_bearer_header(environment):
    _, client, _, settings = environment
    for token, code in [
        (None, "AUTH_REQUIRED"), ("wrong", "TOKEN_INVALID"),
        (create_access_token(user_id=uuid4(), settings=settings, now=0), "TOKEN_EXPIRED"),
    ]:
        headers = {"Authorization": f"Bearer {token}"} if token else {}
        response = client.get("/documents", headers=headers)
        assert response.status_code == 401
        assert response.json()["detail"]["code"] == code
        assert response.headers["www-authenticate"] == "Bearer"
        assert response.headers["x-request-id"]


def test_validation_does_not_include_input_or_custom_exception(environment):
    _, client, _, _ = environment
    secret = "do-not-repeat-this-input"
    response = client.post("/auth/register", json={
        "email": secret, "password": "short", "consent": True,
    })
    assert response.status_code == 422
    detail = response.json()["detail"]
    assert detail["code"] == "VALIDATION_ERROR"
    assert {field["field"] for field in detail["fields"]} >= {"email", "password"}
    assert secret not in response.text and "short" not in response.text
    assert "input" not in response.text


def test_login_rate_limit_and_credentials(environment):
    _, client, _, settings = environment
    body = {"email": "synthetic@example.com", "password": "synthetic-password"}
    first = client.post("/auth/login", json=body)
    assert first.status_code == 401
    assert first.json()["detail"]["code"] == "INVALID_CREDENTIALS"
    assert first.headers["www-authenticate"] == "Bearer"
    second = client.post("/auth/login", json=body)
    assert second.status_code == 429
    assert second.json()["detail"]["code"] == "RATE_LIMIT_EXCEEDED"
    assert second.headers["retry-after"] == str(settings.rate_window_seconds)


def test_document_404_has_identical_body_for_foreign_and_missing_document():
    repo = MemoryDocuments()
    foreign_id = uuid4()
    repo.docs[foreign_id] = {"owner_id": "someone-else", "status": "parsed"}
    app = create_app(authenticate=lambda: "owner", repository=repo, storage=MemoryStorage())
    with TestClient(app) as client:
        foreign = client.get(f"/documents/{foreign_id}")
        missing = client.get(f"/documents/{uuid4()}")
        assert foreign.status_code == missing.status_code == 404
        assert foreign.json() == missing.json() == {"detail": {
            "code": "DOCUMENT_NOT_FOUND", "message": "Документ не найден.",
        }}


def test_request_ids_errors_logs_and_cors(environment, caplog):
    _, client, _, _ = environment
    with caplog.at_level(logging.INFO, logger="medassist.api_errors"):
        response = client.get("/unknown?token=secret", headers={"X-Request-ID": "demo-123"})
    assert response.status_code == 404
    assert response.headers["x-request-id"] == "demo-123"
    assert "request_id=demo-123" in caplog.text
    assert "secret" not in caplog.text
    unsafe = client.get("/unknown", headers={"X-Request-ID": "unsafe id"})
    assert unsafe.headers["x-request-id"] != "unsafe id"
    success = client.get("/healthz", headers={"Origin": "http://localhost:5173"})
    assert success.status_code == 200 and success.headers["x-request-id"]
    assert "X-Request-ID" in success.headers["access-control-expose-headers"]


def test_unhandled_error_is_safe(environment, caplog):
    _, client, repo, _ = environment
    # A real existing route reaches this unexpected failure after authentication.
    app = create_app(authenticate=lambda: "owner", repository=repo, storage=MemoryStorage())

    def broken(**kwargs):
        raise RuntimeError("SQL password=synthetic-secret medical-value=123")

    repo.list_documents = broken
    with caplog.at_level(logging.INFO, logger="medassist.api_errors"):
        with TestClient(app) as local:
            response = local.get("/documents", headers={
                "X-Request-ID": "failure-123", "Origin": "http://localhost:5173",
            })
    assert response.status_code == 500
    assert response.json()["detail"]["code"] == "INTERNAL_ERROR"
    assert response.headers["x-request-id"] == "failure-123"
    assert "synthetic-secret" not in response.text + caplog.text
    assert "failure-123" in caplog.text
    assert response.headers["access-control-allow-origin"] == "http://localhost:5173"


def test_openapi_documents_actual_error_shapes(environment):
    _, client, _, _ = environment
    paths = client.get("/openapi.json").json()["paths"]
    for path, method, statuses in [
        ("/documents/{document_id}", "get", ["401", "404", "422", "500"]),
        ("/auth/login", "post", ["401", "422", "429"]),
        ("/documents/upload", "post", ["401", "413", "415", "422", "504"]),
    ]:
        for status in statuses:
            response = paths[path][method]["responses"][status]
            schema = response["content"]["application/json"]["schema"]
            detail = schema["properties"]["detail"]
            assert {"code", "message", "fields"} <= detail["properties"].keys()
            assert "X-Request-ID" in response["headers"]


def test_early_upload_rejection_keeps_contract_and_request_id(environment, monkeypatch):
    _, client, _, _ = environment
    monkeypatch.setattr("medassist.main.MAX_UPLOAD_BODY", 10)
    response = client.post("/documents/upload", content=b"x" * 11,
                           headers={"X-Request-ID": "large-123"})
    assert response.status_code == 413
    assert response.json()["detail"]["code"] == "PARSE_FILE_TOO_LARGE"
    assert response.headers["x-request-id"] == "large-123"
