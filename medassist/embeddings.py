import json
from math import hypot, isfinite

import httpx

from medassist.config import Settings

EMBEDDING_DIMENSIONS = 1024


def embedding_profile(settings: Settings) -> str | None:
    if not settings.embeddings_url or not settings.embeddings_model:
        return None
    return json.dumps([str(settings.embeddings_url), settings.embeddings_model, "l2-v1"])


def embed_text(text: str, settings: Settings) -> list[float] | None:
    if not settings.embeddings_url or not settings.embeddings_model:
        return None

    key = settings.embeddings_api_key.get_secret_value()
    try:
        response = httpx.post(
            str(settings.embeddings_url),
            json={
                "model": settings.embeddings_model,
                "input": text,
                "dimensions": EMBEDDING_DIMENSIONS,
            },
            headers={"Authorization": f"Bearer {key}"} if key else {},
            timeout=settings.embeddings_timeout_seconds,
        )
        response.raise_for_status()
        vector = response.json()["data"][0]["embedding"]
        if not isinstance(vector, list) or len(vector) != EMBEDDING_DIMENSIONS:
            return None
        if not all(
            type(value) in (int, float) and isfinite(value) and abs(value) <= 3.402823466e38
            for value in vector
        ):
            return None
        norm = hypot(*vector)
        if not norm:
            return None
        # Cosine similarity is invariant to scale. Unit vectors keep float32 norms finite.
        return [value / norm for value in vector]
    except (httpx.HTTPError, ValueError, KeyError, IndexError, TypeError, OverflowError):
        return None
