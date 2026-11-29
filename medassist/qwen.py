import asyncio
import json
import logging
from collections.abc import Callable
from pathlib import Path
from time import monotonic
from uuid import UUID

import httpx

from medassist.config import Settings
from medassist.question_service import QuestionRefiner, filter_question
from medassist.schemas import DoctorQuestionContext
from medassist.security import AuditAction, AuditLog, AuditOutcome

logger = logging.getLogger(__name__)
QWEN_TIMEOUT_SECONDS = 10.0
_PROMPT_PATH = Path(__file__).resolve().parents[1] / "app" / "ai" / "prompts" / "doctor_question.txt"


class QwenQuestionRefiner:
    def __init__(self, settings: Settings):
        self._settings = settings

    def for_conspect(
        self, *, owner_id: str, audit: AuditLog | None,
        on_failure: Callable[[AuditAction], None] | None = None,
    ) -> QuestionRefiner:
        deadline = monotonic() + QWEN_TIMEOUT_SECONDS

        def refine(context: DoctorQuestionContext, document_id: UUID | None) -> str | None:
            def record(action: AuditAction, outcome: AuditOutcome) -> None:
                if on_failure:
                    on_failure(action)
                if audit:
                    try:
                        audit.record(action, outcome, owner_id, document_id)
                    except Exception:
                        logger.error("Qwen audit sink unavailable")

            remaining = deadline - monotonic()
            if remaining <= 0:
                record("qwen_unavailable", "timeout")
                return None
            key = self._settings.qwen_api_key.get_secret_value()
            if not self._settings.qwen_url or not self._settings.qwen_model or not key:
                record("qwen_unavailable", "failed")
                return None
            try:
                content = asyncio.run(self._request(context, key, remaining))
            except (TimeoutError, httpx.TimeoutException):
                record("qwen_unavailable", "timeout")
                return None
            except (httpx.HTTPError, OSError, UnicodeError):
                record("qwen_unavailable", "failed")
                return None
            question = filter_question(content)
            if question is None:
                record("qwen_output_rejected", "failed")
            return question

        return refine

    async def _request(self, context: DoctorQuestionContext, key: str, timeout: float) -> object:
        prompt = _PROMPT_PATH.read_text(encoding="utf-8").strip()
        payload = {
            **context.model_dump(mode="json", exclude={"rule"}),
            "rule_explanation": context.rule.explanation,
        }
        messages = [
            {"role": "system", "content": prompt},
            {"role": "user", "content": json.dumps(payload, ensure_ascii=False)},
        ]
        async with asyncio.timeout(timeout):
            async with httpx.AsyncClient(timeout=timeout) as client:
                response = await client.post(
                    str(self._settings.qwen_url),
                    headers={"Authorization": f"Bearer {key}"},
                    json={
                        "model": self._settings.qwen_model,
                        "messages": messages,
                        "max_tokens": 160,
                    },
                )
                response.raise_for_status()
                try:
                    choice = response.json()["choices"][0]
                    if choice.get("finish_reason") not in (None, "stop"):
                        return None
                    return choice["message"]["content"]
                except (ValueError, KeyError, IndexError, TypeError, AttributeError):
                    return None
