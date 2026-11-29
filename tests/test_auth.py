from types import SimpleNamespace
from uuid import uuid4

import pytest
from fastapi import HTTPException
from fastapi.security import HTTPAuthorizationCredentials

from medassist.auth import (
    AuthConfigurationError,
    create_access_token,
    create_authenticate,
    decode_access_token,
    hash_password,
    require_jwt_secret,
    verify_password,
)
from medassist.config import Settings

SECRET = "test-only-secret-at-least-32-bytes-long"


def make_settings(**overrides) -> Settings:
    return Settings(_env_file=None, jwt_secret=SECRET, **overrides)


def credentials(token: str) -> HTTPAuthorizationCredentials:
    return HTTPAuthorizationCredentials(scheme="Bearer", credentials=token)


def test_access_token_roundtrip():
    settings = make_settings()
    user_id = uuid4()
    token = create_access_token(user_id=user_id, settings=settings)
    assert decode_access_token(token, settings=settings) == str(user_id)


def test_expired_and_tampered_tokens_are_rejected():
    settings = make_settings()
    token = create_access_token(user_id=uuid4(), settings=settings, now=1000)
    with pytest.raises(HTTPException) as expired:
        decode_access_token(token, settings=settings, now=1000 + 30 * 60 + 1)
    assert expired.value.status_code == 401
    with pytest.raises(HTTPException) as tampered:
        decode_access_token(token[:-1] + ("A" if token[-1] != "A" else "B"), settings=settings)
    assert tampered.value.status_code == 401


def test_short_secret_is_rejected_at_startup_and_at_request():
    settings = Settings(_env_file=None, jwt_secret="short")
    with pytest.raises(AuthConfigurationError):
        require_jwt_secret(settings)
    with pytest.raises(HTTPException) as error:
        create_access_token(user_id=uuid4(), settings=settings)
    assert error.value.status_code == 503
    with pytest.raises(AuthConfigurationError):
        require_jwt_secret(Settings(_env_file=None, jwt_secret="REPLACE_WITH_SECRET_VALUE"))


def test_password_hashing():
    hashed = hash_password("correct-horse")
    assert verify_password("correct-horse", hashed)
    assert not verify_password("wrong-horse", hashed)
    assert not verify_password("anything", None)


def test_authenticate_checks_token_and_active_user():
    settings = make_settings()
    user_id = uuid4()
    token = create_access_token(user_id=user_id, settings=settings)
    repository = SimpleNamespace(
        get_user_by_id=lambda _: {"is_active": True},
    )
    authenticate = create_authenticate(repository, settings)
    assert authenticate(credentials(token)) == str(user_id)
    with pytest.raises(HTTPException) as missing:
        authenticate(None)
    assert missing.value.status_code == 401

    inactive = SimpleNamespace(get_user_by_id=lambda _: {"is_active": False})
    with pytest.raises(HTTPException) as disabled:
        create_authenticate(inactive, settings)(credentials(token))
    assert disabled.value.status_code == 401
