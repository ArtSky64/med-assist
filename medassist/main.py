import asyncio
import logging
from collections.abc import Callable, Mapping
from concurrent.futures import ThreadPoolExecutor
from contextlib import asynccontextmanager
from datetime import date, datetime
from typing import Annotated, Literal
from uuid import UUID, uuid4

from fastapi import Depends, FastAPI, File, Form, HTTPException, UploadFile
from fastapi.concurrency import run_in_threadpool
from fastapi.middleware.cors import CORSMiddleware
from starlette.datastructures import Headers
from starlette.responses import JSONResponse
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from medassist.api_errors import install_error_contract
from medassist.auth import create_authenticate, require_jwt_secret
from medassist.config import Settings, get_settings, make_session_factory
from medassist.documents_router import create_documents_router
from medassist.identity_repository import PostgresIdentityRepository
from medassist.identity_router import create_identity_router
from medassist.integration import DocumentRepository, FileStorage, MinioStorage
from medassist.parser import ALIASES, MAX_BYTES, InvalidPDF, extract_pages, parse_pages
from medassist.postgres_repository import PostgresDocumentRepository
from medassist.qwen import QwenQuestionRefiner
from medassist.schemas import ParseResult, Template, UploadResult
from medassist.search import CatalogSearch, create_search_router
from medassist.security import AuditAction, AuditLog, AuditOutcome, RateLimiter

logger = logging.getLogger(__name__)
PARSE_TIMEOUT = 15.0
UPLOAD_PATH = "/documents/upload"
MAX_UPLOAD_BODY = MAX_BYTES + 64 * 1024


def upload_error(status: int, code: str, message: str) -> HTTPException:
    return HTTPException(status, {"code": code, "message": message})


class UploadBodyLimit:
    def __init__(self, app: ASGIApp):
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        path = scope.get("path", "").removeprefix(scope.get("root_path", "")).rstrip("/")
        if (
            scope["type"] != "http" or scope["method"] != "POST"
            or path != UPLOAD_PATH
        ):
            await self.app(scope, receive, send)
            return
        error = upload_error(413, "PARSE_FILE_TOO_LARGE", "Размер загрузки превышает лимит")
        declared = Headers(scope=scope).get("content-length", "").lstrip("0")
        maximum = str(MAX_UPLOAD_BODY)
        if declared.isascii() and declared.isdecimal() and (
            (len(declared), declared) > (len(maximum), maximum)
        ):
            await JSONResponse({"detail": error.detail}, status_code=413)(scope, receive, send)
            return

        received = 0

        async def limited_receive() -> Message:
            nonlocal received
            message = await receive()
            if message["type"] == "http.request":
                received += len(message.get("body", b""))
                if received > MAX_UPLOAD_BODY:
                    raise error
            return message

        await self.app(scope, limited_receive, send)


def current_owner() -> str:
    raise HTTPException(503, "JWT-аутентификация ещё не подключена")


def create_app(
    *,
    settings: Settings | None = None,
    authenticate: Callable | None = None,
    repository: DocumentRepository | None = None,
    identity_repository: PostgresIdentityRepository | None = None,
    storage: FileStorage | None = None,
    audit: AuditLog | None = None,
    aliases: Mapping[str, str] = ALIASES,
    catalog_search: CatalogSearch | None = None,
    get_validity_rule: Callable[[str], Mapping | None] | None = None,
) -> FastAPI:
    settings = settings or get_settings()
    if repository is not None and storage is None:
        storage = MinioStorage(settings)
    if get_validity_rule is None and hasattr(repository, "get_validity_rule"):
        get_validity_rule = repository.get_validity_rule
    effective_authenticate = authenticate
    if effective_authenticate is None and identity_repository is not None:
        effective_authenticate = create_authenticate(identity_repository, settings)
    effective_authenticate = effective_authenticate or current_owner
    limiter = RateLimiter(settings.upload_limit, settings.rate_window_seconds)

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        # All MuPDF access by this service stays on the same worker.
        with ThreadPoolExecutor(max_workers=1, thread_name_prefix="medassist-pdf") as executor:
            app.state.pdf_executor = executor
            yield

    app = FastAPI(title="MedAssist", lifespan=lifespan)
    app.add_middleware(UploadBodyLimit)
    app.add_middleware(
        CORSMiddleware, allow_origins=settings.cors_origins, allow_credentials=True,
        allow_methods=["GET", "POST", "PUT", "DELETE", "OPTIONS"],
        allow_headers=["Authorization", "Content-Type", "X-External-AI-Consent", "X-Request-ID"],
        expose_headers=["X-Qwen-Status", "X-Request-ID"],
    )

    docs_router = create_documents_router(
        get_owner=effective_authenticate,
        get_repository=lambda: repository,
        get_storage=lambda: storage,
        get_audit=lambda: audit,
        qwen=QwenQuestionRefiner(settings) if settings.qwen_enabled else None,
        get_validity_rule=get_validity_rule,
    )
    app.include_router(docs_router)
    app.include_router(create_identity_router(
        repository=identity_repository,
        get_owner=effective_authenticate,
        settings=settings,
        audit=audit,
    ))
    app.include_router(create_search_router(
        get_owner=effective_authenticate,
        catalog_search=catalog_search or CatalogSearch(make_session_factory(settings), settings),
        settings=settings,
    ))

    @app.get("/healthz", include_in_schema=False)
    def healthz() -> dict[str, str]:
        return {"status": "ok"}

    @app.get("/readyz", include_in_schema=False)
    def readyz() -> dict[str, str]:
        problems: list[str] = []
        if repository is None or identity_repository is None or storage is None:
            problems.append("dependencies_not_configured")
        else:
            try:
                identity_repository.ping()
            except Exception:
                logger.error("Readiness database check failed")
                problems.append("database")
            try:
                storage.ping()
            except Exception:
                logger.error("Readiness storage check failed")
                problems.append("storage")
        if problems:
            raise HTTPException(503, {"status": "not_ready", "problems": problems})
        return {"status": "ready"}

    @app.post(
        UPLOAD_PATH, response_model=UploadResult, status_code=201,
        responses={
            401: {"description": "Требуется аутентификация"},
            409: {"description": "Владелец или документ больше недоступен"},
            413: {"description": "Файл превышает 10 МиБ"},
            415: {"description": "Требуется PDF"},
            422: {"description": "Некорректный PDF или метаданные"},
            429: {"description": "Превышен лимит запросов"},
            503: {"description": "Не подключена или недоступна интеграция"},
            504: {"description": "Истекло время обработки PDF"},
        },
    )
    async def upload(
        owner_id: Annotated[str, Depends(effective_authenticate)],
        file: Annotated[UploadFile, File()],
        template: Annotated[Template | None, Form()] = None,
        measured_at: Annotated[date | datetime | None, Form()] = None,
    ) -> UploadResult:
        if not owner_id or repository is None or storage is None:
            raise HTTPException(503, "Хранилище документов или аутентификация недоступны")
        if not limiter.allow(owner_id):
            raise HTTPException(429, "Превышен лимит загрузок")
        if file.content_type != "application/pdf":
            raise upload_error(415, "PARSE_UNSUPPORTED_MIME", "Ожидается application/pdf")
        data = await file.read(MAX_BYTES + 1)
        if len(data) > MAX_BYTES:
            raise upload_error(413, "PARSE_FILE_TOO_LARGE", "Размер PDF превышает 10 МиБ")
        if b"%PDF" not in data[:1024]:
            raise upload_error(415, "PARSE_INVALID_SIGNATURE", "Отсутствует сигнатура PDF")
        if isinstance(measured_at, datetime) and measured_at.utcoffset() is None:
            raise HTTPException(422, "measured_at должен содержать часовой пояс")

        loop = asyncio.get_running_loop()

        async def pdf_job(function, *args, timeout: float):
            if timeout <= 0:
                raise TimeoutError
            return await asyncio.wait_for(
                loop.run_in_executor(app.state.pdf_executor, function, *args),
                timeout,
            )

        async def record(
            outcome: AuditOutcome, document_id: UUID | None = None,
            action: AuditAction = "document_uploaded",
        ):
            if audit is not None:
                try:
                    await run_in_threadpool(audit.record, action, outcome, owner_id, document_id)
                except Exception:
                    logger.error("Upload audit sink unavailable")

        start = loop.time()
        try:
            pages = await pdf_job(extract_pages, data, timeout=PARSE_TIMEOUT)
        except InvalidPDF as exc:
            await record("failed")
            raise upload_error(422, exc.code, str(exc)) from exc
        except TimeoutError:
            # S26 retains the original and a failed document even on extraction timeout.
            pages = None
        parse_budget = PARSE_TIMEOUT - (loop.time() - start)

        document_id = uuid4()
        key = f"documents/{document_id}.pdf"
        try:
            await run_in_threadpool(storage.put, key, data)
        except Exception as exc:
            await record("failed")
            raise HTTPException(503, "Не удалось сохранить PDF") from exc

        try:
            created = await run_in_threadpool(
                repository.create_processing, document_id=document_id, owner_id=owner_id,
                object_key=key, template=template, measured_at=measured_at,
                file_name=file.filename or "document.pdf", file_size_bytes=len(data),
            )
        except Exception as exc:
            # Commit outcome can be unknown. Preserve the object for reconciliation.
            await record("failed")
            raise HTTPException(503, "Не удалось создать документ") from exc
        if not created:
            try:
                await run_in_threadpool(storage.remove, key)
            except Exception:
                logger.error("Could not remove an unassociated PDF")
            await record("failed")
            raise HTTPException(409, "Владелец больше недоступен")

        async def finish(
            result: ParseResult | None, error_code: str | None = None,
        ) -> bool | Literal["deleted"]:
            try:
                return await run_in_threadpool(
                    repository.finish, document_id=document_id, owner_id=owner_id,
                    result=result, error_code=error_code,
                )
            except Exception as exc:
                await record("failed", document_id)
                raise HTTPException(503, "Не удалось обновить документ") from exc

        try:
            if pages is None:
                raise TimeoutError
            result = await pdf_job(
                parse_pages, pages, template, measured_at, aliases, timeout=parse_budget,
            )
        except TimeoutError as exc:
            try:
                await finish(None, "PARSE_TIMEOUT")
            except HTTPException:
                logger.error("Could not mark timed-out document as failed")
            await record("timeout", document_id, "parse_timeout")
            raise upload_error(504, "PARSE_TIMEOUT", "Истекло время парсинга PDF") from exc
        except Exception as exc:
            await finish(None, "PARSE_FAILED")
            await record("failed", document_id)
            raise HTTPException(503, "Не удалось обработать PDF") from exc
        finished = await finish(result)
        if finished is not True:
            action = "parse_result_discarded_after_delete" if finished == "deleted" else (
                "document_uploaded"
            )
            await record("failed", document_id, action)
            raise HTTPException(409, "Документ больше недоступен для обработки")
        await record("success" if result.status == "parsed" else "failed", document_id)
        return UploadResult(document_id=document_id, parsing=result)

    install_error_contract(app, settings.rate_window_seconds, settings.cors_origins)
    return app


def create_default_app(
    *,
    settings: Settings | None = None,
    authenticate: Callable | None = None,
    aliases: Mapping[str, str] = ALIASES,
) -> FastAPI:
    """Production-style wiring: PostgreSQL documents, MinIO files and DB audit."""
    settings = settings or get_settings()
    require_jwt_secret(settings)
    session_factory = make_session_factory(settings)
    repository = PostgresDocumentRepository(session_factory)
    identity_repository = PostgresIdentityRepository(session_factory)
    effective_authenticate = authenticate or create_authenticate(identity_repository, settings)
    return create_app(
        settings=settings,
        authenticate=effective_authenticate,
        repository=repository,
        identity_repository=identity_repository,
        storage=MinioStorage(settings),
        audit=AuditLog(repository.record_audit_event),
        aliases=aliases,
        catalog_search=CatalogSearch(session_factory, settings),
    )


app = create_default_app()
