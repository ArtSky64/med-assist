import pytest
from fastapi.testclient import TestClient

from medassist import main
from medassist.auth import AuthConfigurationError
from medassist.config import Settings

FRONTEND_PATHS = {
    "/auth/register",
    "/auth/login",
    "/me",
    "/me/profile",
    "/medical-events",
    "/medical-events/{event_id}",
    "/documents",
    "/documents/upload",
    "/documents/{document_id}",
    "/documents/{document_id}/results",
    "/lab-results/{result_id}",
    "/documents/{document_id}/confirm",
    "/insights/me",
    "/insights/me/history/{indicator_code}",
    "/search",
    "/conspect/questions",
    "/conspect/pdf",
}


def test_default_app_publishes_the_frontend_contract():
    schema = main.app.openapi()
    assert FRONTEND_PATHS <= set(schema["paths"])
    assert "HTTPBearer" in schema["components"]["securitySchemes"]


def test_default_app_requires_a_jwt_secret():
    with pytest.raises(AuthConfigurationError):
        main.create_default_app(settings=Settings(_env_file=None, jwt_secret=""))


def test_bare_app_is_explicitly_not_ready():
    app = main.create_app(settings=Settings(_env_file=None))
    with TestClient(app) as client:
        assert client.get("/healthz").status_code == 200
        assert client.get("/readyz").status_code == 503
