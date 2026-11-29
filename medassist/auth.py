from __future__ import annotations

import base64
import binascii
import hashlib
import hmac
import json
import logging
import secrets
import time
from collections.abc import Callable
from typing import Annotated
from uuid import UUID

from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError
from fastapi import Depends, HTTPException
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy.exc import SQLAlchemyError

from medassist.config import Settings

logger = logging.getLogger(__name__)


class AuthConfigurationError(RuntimeError):
    """Raised when mandatory authentication settings are missing or invalid."""


_password_hasher = PasswordHasher()
_dummy_password_hash = _password_hasher.hash(secrets.token_urlsafe(32))
_bearer = HTTPBearer(auto_error=False)


def _b64url(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def _b64url_decode(value: str) -> bytes:
    alphabet = "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789-_"
    if not value or any(char not in alphabet for char in value):
        raise ValueError("Invalid base64url")
    return base64.urlsafe_b64decode(value + "=" * (-len(value) % 4))


def require_jwt_secret(settings: Settings) -> str:
    secret = settings.jwt_secret.get_secret_value()
    if secret.startswith("REPLACE_WITH"):
        raise AuthConfigurationError("JWT_SECRET должен быть заменён случайным значением")
    if len(secret.encode("utf-8")) < 32:
        raise AuthConfigurationError("JWT_SECRET должен содержать не менее 32 байт")
    return secret


def get_jwt_secret(settings: Settings) -> str:
    try:
        return require_jwt_secret(settings)
    except AuthConfigurationError as exc:
        raise HTTPException(503, str(exc)) from exc


def hash_password(password: str) -> str:
    return _password_hasher.hash(password)


def verify_password(password: str, stored_hash: str | None) -> bool:
    errors = (VerificationError, InvalidHashError, ValueError)
    if stored_hash is None:
        try:
            _password_hasher.verify(_dummy_password_hash, password)
        except errors:
            pass
        return False
    try:
        return _password_hasher.verify(stored_hash, password)
    except errors:
        return False


def create_access_token(*, user_id: UUID, settings: Settings, now: int | None = None) -> str:
    secret = get_jwt_secret(settings).encode("utf-8")
    issued_at = int(time.time()) if now is None else now
    payload = {
        "iss": "medassist",
        "sub": str(user_id),
        "iat": issued_at,
        "exp": issued_at + settings.access_token_minutes * 60,
    }
    header = {"alg": "HS256", "typ": "JWT"}
    header_part = _b64url(json.dumps(header, separators=(",", ":")).encode("utf-8"))
    payload_part = _b64url(json.dumps(payload, separators=(",", ":")).encode("utf-8"))
    signing_input = f"{header_part}.{payload_part}".encode("ascii")
    signature = hmac.new(secret, signing_input, hashlib.sha256).digest()
    return f"{header_part}.{payload_part}.{_b64url(signature)}"


def decode_access_token(token: str, *, settings: Settings, now: int | None = None) -> str:
    secret = get_jwt_secret(settings).encode("utf-8")
    try:
        header_part, payload_part, signature_part = token.split(".")
        signing_input = f"{header_part}.{payload_part}".encode("ascii")
        expected = hmac.new(secret, signing_input, hashlib.sha256).digest()
        supplied = _b64url_decode(signature_part)
        if not hmac.compare_digest(expected, supplied):
            raise ValueError("Bad signature")
        header = json.loads(_b64url_decode(header_part))
        payload = json.loads(_b64url_decode(payload_part))
        if (
            not isinstance(header, dict)
            or header.get("alg") != "HS256"
            or header.get("typ") != "JWT"
        ):
            raise ValueError("Unsupported token algorithm")
        if not isinstance(payload, dict) or payload.get("iss") != "medassist":
            raise ValueError("Invalid token payload")
        subject = payload.get("sub")
        expiry = payload.get("exp")
        issued_at = payload.get("iat")
        if not isinstance(subject, str) or isinstance(expiry, bool) or not isinstance(expiry, int):
            raise ValueError("Missing token subject or expiry")
        if isinstance(issued_at, bool) or not isinstance(issued_at, int):
            raise ValueError("Missing token issue time")
        current_time = int(time.time()) if now is None else now
        if expiry <= current_time:
            raise HTTPException(
                401, {"code": "TOKEN_EXPIRED", "message": "Срок действия токена истёк."},
                headers={"WWW-Authenticate": "Bearer"},
            )
        if issued_at > current_time + 60:
            raise ValueError("Future token")
        return str(UUID(subject))
    except (ValueError, TypeError, UnicodeError, binascii.Error, json.JSONDecodeError) as exc:
        raise HTTPException(
            401,
            {"code": "TOKEN_INVALID", "message": "Недействительный токен."},
            headers={"WWW-Authenticate": "Bearer"},
        ) from exc


def create_authenticate(repository, settings: Settings) -> Callable:
    def authenticate(
        credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(_bearer)],
    ) -> str:
        get_jwt_secret(settings)
        if credentials is None or credentials.scheme.lower() != "bearer":
            raise HTTPException(
                401, "Требуется Bearer-токен", headers={"WWW-Authenticate": "Bearer"}
            )
        owner_id = decode_access_token(credentials.credentials, settings=settings)
        try:
            user = repository.get_user_by_id(owner_id)
        except SQLAlchemyError as exc:
            logger.error("Database unavailable while checking an access token")
            raise HTTPException(503, "Хранилище данных недоступно") from exc
        if user is None or not user.get("is_active"):
            raise HTTPException(
                401, "Учётная запись недоступна", headers={"WWW-Authenticate": "Bearer"}
            )
        return owner_id

    return authenticate
