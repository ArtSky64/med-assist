import logging
from collections.abc import Callable
from datetime import datetime, timezone
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response, status
from sqlalchemy.exc import SQLAlchemyError

from medassist.auth import (
    create_access_token,
    get_jwt_secret,
    hash_password,
    verify_password,
)
from medassist.config import Settings
from medassist.identity_repository import DuplicateEmailError
from medassist.schemas import (
    EventType,
    MedicalEventCreate,
    MedicalEventListResponse,
    MedicalEventResponse,
    MedicalEventUpdate,
    TokenResponse,
    UserLoginRequest,
    UserProfileResponse,
    UserProfileUpdate,
    UserRegisterRequest,
    UserResponse,
)
from medassist.security import AuditLog, RateLimiter

logger = logging.getLogger(__name__)


def create_identity_router(
    *,
    repository,
    get_owner: Callable,
    settings: Settings,
    audit: AuditLog | None,
) -> APIRouter:
    router = APIRouter()
    login_limiter = RateLimiter(settings.login_limit, settings.rate_window_seconds)

    def require_repository():
        if repository is None:
            raise HTTPException(503, "Хранилище данных недоступно")
        return repository

    def database_call(function, *args, **kwargs):
        try:
            return function(*args, **kwargs)
        except SQLAlchemyError as exc:
            logger.error("Identity database operation failed")
            raise HTTPException(503, "Хранилище данных недоступно") from exc

    def record_login(outcome: str, actor_id: str | None) -> None:
        if audit is None:
            return
        try:
            audit.record(action="login", outcome=outcome, actor_id=actor_id)
        except Exception:
            logger.error("Failed to write login audit event")

    @router.post("/auth/register", response_model=UserResponse, status_code=status.HTTP_201_CREATED)
    def register(payload: UserRegisterRequest):
        get_jwt_secret(settings)
        repo = require_repository()
        if not payload.consent:
            raise HTTPException(422, "Необходимо согласие на обработку данных")
        try:
            user = database_call(
                repo.create_user,
                email=str(payload.email).lower(),
                password_hash=hash_password(payload.password),
                consent_given_at=datetime.now(timezone.utc),
            )
        except DuplicateEmailError as exc:
            raise HTTPException(409, {
                "code": "EMAIL_ALREADY_EXISTS", "message": "Пользователь с таким email уже существует",
            }) from exc
        return user

    @router.post("/auth/login", response_model=TokenResponse)
    def login(payload: UserLoginRequest, request: Request):
        get_jwt_secret(settings)
        repo = require_repository()
        client_host = request.client.host if request.client is not None else "unknown"
        if not login_limiter.allow(client_host):
            record_login("failed", None)
            raise HTTPException(429, "Превышен лимит попыток входа")

        email = str(payload.email).lower()
        user = database_call(repo.get_user_by_email, email)
        password_valid = verify_password(
            payload.password,
            user.get("password_hash") if user is not None else None,
        )
        if user is None or not user.get("is_active") or not password_valid:
            record_login("failed", None)
            raise HTTPException(401, {
                "code": "INVALID_CREDENTIALS", "message": "Неверный email или пароль",
            })

        user_id = str(user["id"])
        token = create_access_token(user_id=UUID(user_id), settings=settings)
        record_login("success", user_id)
        return TokenResponse(
            access_token=token,
            expires_in=settings.access_token_minutes * 60,
        )

    @router.get("/me", response_model=UserResponse)
    def get_me(owner_id: Annotated[str, Depends(get_owner)]):
        repo = require_repository()
        user = database_call(repo.get_user_by_id, owner_id)
        if user is None or not user.get("is_active"):
            raise HTTPException(401, "Учётная запись недоступна")
        return user

    @router.get("/me/profile", response_model=UserProfileResponse)
    def get_profile(owner_id: Annotated[str, Depends(get_owner)]):
        repo = require_repository()
        profile = database_call(repo.get_profile, owner_id=owner_id)
        if profile is None:
            raise HTTPException(404, "Профиль не найден")
        return profile

    @router.put("/me/profile", response_model=UserProfileResponse)
    def update_profile(
        payload: UserProfileUpdate,
        owner_id: Annotated[str, Depends(get_owner)],
    ):
        repo = require_repository()
        profile = database_call(
            repo.update_profile,
            owner_id=owner_id,
            updates=payload.model_dump(exclude_unset=True),
        )
        if profile is None:
            raise HTTPException(404, "Профиль не найден")
        return profile

    @router.get("/medical-events", response_model=MedicalEventListResponse)
    def list_medical_events(
        owner_id: Annotated[str, Depends(get_owner)],
        limit: int = Query(default=50, ge=1, le=100),
        offset: int = Query(default=0, ge=0),
        event_type: EventType | None = Query(default=None),
    ):
        repo = require_repository()
        items, total = database_call(
            repo.list_medical_events,
            owner_id=owner_id,
            limit=limit,
            offset=offset,
            event_type=event_type,
        )
        return {"items": items, "total": total, "limit": limit, "offset": offset}

    @router.post(
        "/medical-events", response_model=MedicalEventResponse,
        status_code=status.HTTP_201_CREATED,
    )
    def create_medical_event(
        payload: MedicalEventCreate,
        owner_id: Annotated[str, Depends(get_owner)],
    ):
        repo = require_repository()
        event = database_call(
            repo.create_medical_event,
            owner_id=owner_id,
            values=payload.model_dump(),
        )
        if event is None:
            raise HTTPException(404, "Пользователь не найден")
        return event

    @router.put("/medical-events/{event_id}", response_model=MedicalEventResponse)
    def update_medical_event(
        event_id: UUID,
        payload: MedicalEventUpdate,
        owner_id: Annotated[str, Depends(get_owner)],
    ):
        repo = require_repository()
        updates = payload.model_dump(exclude_unset=True)
        required_fields = {"event_type", "title", "event_date", "is_significant"}
        if any(key in updates and updates[key] is None for key in required_fields):
            raise HTTPException(422, "Обязательные поля события не могут быть null")
        event = database_call(
            repo.update_medical_event,
            owner_id=owner_id,
            event_id=event_id,
            updates=updates,
        )
        if event is None:
            raise HTTPException(404, "Событие не найдено или недоступно")
        return event

    @router.delete("/medical-events/{event_id}", status_code=status.HTTP_204_NO_CONTENT)
    def delete_medical_event(
        event_id: UUID,
        owner_id: Annotated[str, Depends(get_owner)],
    ) -> Response:
        repo = require_repository()
        deleted = database_call(
            repo.delete_medical_event,
            owner_id=owner_id,
            event_id=event_id,
        )
        if not deleted:
            raise HTTPException(404, "Событие не найдено или недоступно")
        return Response(status_code=status.HTTP_204_NO_CONTENT)

    return router
