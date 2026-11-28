import asyncio
import json
from decimal import Decimal
from uuid import uuid4

import httpx
import pymupdf
import pytest
from fastapi.testclient import TestClient

from medassist import qwen
from medassist.config import Settings
from medassist.deficiency_rules import REFERENCE_RULES
from medassist.main import create_app
from medassist.security import AuditLog
from tests.doubles import MemoryDocuments, MemoryStorage

_QUESTION = "Как обсудить этот показатель с врачом на приёме?"


@pytest.mark.parametrize("content", [
    None, "", "Пояснение без вопроса.", "Первый вопрос? Второй вопрос?",
    "Стоит ли начать лечение?", "Это следует назначить?", "У меня анеМИя?", "Что мне пить?",
    "<b>Что это значит</b>?", "Что\nэто значит?", "Что\u200b это значит?",
    "А" * 200 + "?",
])
def test_qwen_post_filter_rejects_invalid_content(content):
    assert qwen.filter_question(content) is None


def test_qwen_post_filter_accepts_neutral_question():
    assert qwen.filter_question(_QUESTION) == _QUESTION


@pytest.mark.integration
@pytest.mark.parametrize(("mode", "source", "action", "outcome"), [
    ("disabled", "template", None, None),
    ("no_consent", "template", None, None),
    ("success", "qwen", None, None),
    ("forbidden", "template", "qwen_output_rejected", "failed"),
    ("long", "template", "qwen_output_rejected", "failed"),
    ("invalid_response", "template", "qwen_output_rejected", "failed"),
    ("truncated_response", "template", "qwen_output_rejected", "failed"),
    ("unavailable", "template", "qwen_unavailable", "failed"),
    ("timeout", "template", "qwen_unavailable", "timeout"),
    ("missing_key", "template", "qwen_unavailable", "failed"),
])
def test_conspect_qwen_and_template_fallback(monkeypatch, mode, source, action, outcome):
    repo = MemoryDocuments()
    document_id = uuid4()
    repo.create_processing(
        document_id=document_id, owner_id="owner", object_key="synthetic-file",
        file_name="synthetic-file.pdf", file_size_bytes=1, template="basic", measured_at=None,
    )
    repo.add_manual_result(
        document_id=document_id, owner_id="owner",
        result_data={
            "indicator_code": "HGB", "value": Decimal("5"), "unit": "г/л",
            "ref_min": Decimal("10"), "ref_text": "internal raw reference",
        },
    )
    repo.confirm_document_results(document_id=document_id, owner_id="owner")
    events = []
    calls = []

    async def provider(request):
        body = json.loads(request.content)
        calls.append(body)
        assert request.headers["Authorization"] == "Bearer synthetic-key"
        assert body["messages"][0]["role"] == "system"
        assert json.loads(body["messages"][1]["content"]) == {
            "indicator_code": "HGB", "value": "5", "unit": "г/л", "ref_min": "10",
            "ref_max": None, "rule_explanation": REFERENCE_RULES["HGB"]["explanation"],
        }
        if mode == "unavailable":
            return httpx.Response(503)
        if mode == "timeout":
            await asyncio.sleep(2)
            pytest.fail("Qwen exceeded the shared deadline")
        if mode == "invalid_response":
            return httpx.Response(200, json={"choices": []})
        if mode == "truncated_response":
            return httpx.Response(200, json={"choices": [
                {"finish_reason": "length", "message": {"content": _QUESTION}},
            ]})
        text = {
            "success": _QUESTION, "forbidden": "Стоит ли начать лечение?", "long": "А" * 200 + "?",
        }[mode]
        return httpx.Response(200, json={"choices": [{"message": {"content": text}}]})

    real_async_client = httpx.AsyncClient
    monkeypatch.setattr(qwen.httpx, "AsyncClient", lambda **kwargs: real_async_client(
        transport=httpx.MockTransport(provider), **kwargs,
    ))
    if mode == "timeout":
        monkeypatch.setattr(qwen, "QWEN_TIMEOUT_SECONDS", 0.1)
    settings = Settings(
        _env_file=None,
        qwen_enabled=mode != "disabled",
        qwen_url="https://qwen.example.test/v1/chat/completions",
        qwen_model="synthetic-model",
        qwen_api_key="" if mode == "missing_key" else "synthetic-key",
    )
    app = create_app(
        settings=settings, authenticate=lambda: "owner", repository=repo,
        storage=MemoryStorage(), audit=AuditLog(events.append),
    )
    with TestClient(app) as client:
        params = {"document_ids": str(document_id)}
        headers = {} if mode == "no_consent" else {"X-External-AI-Consent": "true"}
        expected_status = {
            "no_consent": "consent_required", "disabled": "disabled", "success": "used",
            "forbidden": "rejected", "long": "rejected", "invalid_response": "rejected",
            "truncated_response": "rejected", "unavailable": "unavailable",
            "timeout": "unavailable", "missing_key": "unavailable",
        }[mode]
        response = client.get("/conspect/questions", params=params, headers=headers)
        assert response.status_code == 200
        assert response.headers["X-Qwen-Status"] == expected_status
        question, = response.json()
        assert question["generated_by"] == source
        expected = _QUESTION if source == "qwen" else REFERENCE_RULES["HGB"]["doctor_question"]
        assert question["question_text"] == expected

        pdf = client.get("/conspect/pdf", params=params, headers=headers)
        assert pdf.status_code == 200
        assert pdf.headers["X-Qwen-Status"] == expected_status
        with pymupdf.open(stream=pdf.content, filetype="pdf") as document:
            rendered = " ".join(" ".join(page.get_text().split()) for page in document)
        assert expected in rendered

    assert len(calls) == (0 if mode in {"disabled", "no_consent", "missing_key"} else 2)
    assert [(event.action, event.outcome, event.document_id) for event in events] == (
        [(action, outcome, document_id)] * 2 if action else []
    )
