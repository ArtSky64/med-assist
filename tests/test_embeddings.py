from math import isclose

import httpx
import pytest

from medassist.config import Settings
from medassist.embeddings import embed_text


@pytest.mark.parametrize("scale", [1e-30, 1e30])
def test_embeddings_have_finite_unit_norm(monkeypatch, scale):
    settings = Settings(
        _env_file=None,
        embeddings_url="https://embeddings.example.test",
        embeddings_model="synthetic-model",
    )
    response = httpx.Response(
        200,
        request=httpx.Request("POST", str(settings.embeddings_url)),
        json={"data": [{"embedding": [scale] * 1024}]},
    )
    monkeypatch.setattr(httpx, "post", lambda *args, **kwargs: response)
    result = embed_text("Synthetic query", settings)
    assert result is not None
    assert isclose(sum(value**2 for value in result), 1.0)
