from uuid import uuid4

import httpx
import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient
from sqlalchemy.exc import OperationalError, ProgrammingError

from medassist.config import Settings
from medassist.main import create_app
from medassist.search import CatalogSearch

pytestmark = pytest.mark.integration
AI_CONSENT = {"X-External-AI-Consent": "true"}


@pytest.fixture
def settings():
    return Settings(_env_file=None, embeddings_url=None, embeddings_model="")


@pytest.fixture
def search(settings):
    return CatalogSearch(lambda: None, settings)


@pytest.fixture
def client(settings, search):
    with TestClient(create_app(
        settings=settings, authenticate=lambda: "synthetic-owner", catalog_search=search,
    )) as client:
        yield client


@pytest.mark.parametrize("query", ["Гемоглобин", "Hb", "HGB"])
def test_text_search_returns_paginated_catalog_cards(client, search, monkeypatch, query):
    card = {
        "id": uuid4(), "kind": "indicator", "indicator_code": "HGB",
        "name": "Гемоглобин", "unit": "г/л", "explanation": None,
    }

    def fetch(statement, params):
        assert "ILIKE" in str(statement)
        assert "unnest(i.synonyms)" in str(statement)
        assert "<=>" not in str(statement)
        assert params == {"query": query, "pattern": f"%{query}%", "limit": 1, "offset": 1}
        return [{"total": 2, "has_vectors": False, **card}]

    monkeypatch.setattr(search, "_fetch", fetch)
    response = client.get("/search", params={"q": f" {query} ", "limit": 1, "offset": 1})
    assert response.status_code == 200
    assert response.json() == {
        "items": [{**card, "id": str(card["id"])}],
        "total": 2, "limit": 1, "offset": 1, "used_fallback": True,
    }


def test_semantic_search_sends_query_vector(client, search, settings, monkeypatch):
    settings.embeddings_url = "https://embeddings.example.test/v1/embeddings"
    settings.embeddings_model = "synthetic-model"
    vector = [0.0] * 1023 + [1.0]

    def post(url, *, json, headers, timeout):
        assert json == {"model": "synthetic-model", "input": "перенос кислорода", "dimensions": 1024}
        return httpx.Response(
            200, request=httpx.Request("POST", url), json={"data": [{"embedding": vector}]},
        )

    def fetch(statement, params):
        assert "<=>" in str(statement)
        assert params["embedding"] == str(vector)
        return [{"total": 2, "has_vectors": True, "id": None}]

    monkeypatch.setattr(httpx, "post", post)
    monkeypatch.setattr(search, "_fetch", fetch)
    response = client.get("/search", params={"q": "перенос кислорода", "offset": 10}, headers=AI_CONSENT)
    assert response.status_code == 200
    assert response.json() == {
        "items": [], "total": 2, "limit": 20, "offset": 10, "used_fallback": False,
    }


def test_embedding_timeout_falls_back_to_literal_search(client, search, settings, monkeypatch):
    settings.embeddings_url = "https://embeddings.example.test/v1/embeddings"
    settings.embeddings_model = "synthetic-model"

    def post(*args, **kwargs):
        raise httpx.ReadTimeout("test timeout")

    def fetch(statement, params):
        assert "<=>" not in str(statement)
        assert params["pattern"] == "%unknown!%!_!!%"
        return [{"id": None, "has_vectors": False, "total": 0}]

    monkeypatch.setattr(httpx, "post", post)
    monkeypatch.setattr(search, "_fetch", fetch)
    response = client.get("/search", params={"q": "unknown%_!"}, headers=AI_CONSENT)
    assert response.status_code == 200
    assert response.json()["items"] == []
    assert response.json()["used_fallback"] is True


def test_missing_vector_columns_keep_text_search_available(client, search, monkeypatch):
    monkeypatch.setattr("medassist.search.embed_text", lambda *args: [1.0] * 1024)
    attempted = []

    def fetch(statement, params):
        vector = "<=>" in str(statement)
        attempted.append(vector)
        if vector:
            error = RuntimeError("test missing column")
            error.sqlstate = "42703"
            raise ProgrammingError(None, None, error)
        return [{"id": None, "has_vectors": False, "total": 0}]

    monkeypatch.setattr(search, "_fetch", fetch)
    response = client.get("/search", params={"q": "Hb"}, headers=AI_CONSENT)
    assert response.status_code == 200
    assert response.json()["used_fallback"] is True
    assert attempted == [True, False]


def test_search_validation_rate_limit_and_database_failure(settings, search, monkeypatch):
    settings.search_limit = 1

    def unavailable(*args):
        raise OperationalError(None, None, RuntimeError("synthetic internal detail"))

    def authenticate():
        return "synthetic-owner"

    monkeypatch.setattr(search, "_fetch", unavailable)
    with TestClient(create_app(
        settings=settings, authenticate=authenticate, catalog_search=search,
    )) as client:
        assert client.get("/search", params={"q": "  "}).status_code == 422
        assert client.get("/search", params={"q": "Hb", "limit": 0}).status_code == 422
        response = client.get("/search", params={"q": "Hb"})
        assert response.status_code == 503
        assert response.json() == {"detail": {
            "code": "SERVICE_UNAVAILABLE", "message": "Сервис временно недоступен.",
        }}
        assert client.get("/search", params={"q": "Hb"}).status_code == 429


def test_search_requires_authentication(settings, search):
    def unauthorized():
        raise HTTPException(401)

    with TestClient(create_app(
        settings=settings, authenticate=unauthorized, catalog_search=search,
    )) as client:
        assert client.get("/search", params={"q": "Hb"}).status_code == 401
