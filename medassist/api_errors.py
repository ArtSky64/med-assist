import logging
import re
from time import perf_counter
from uuid import uuid4

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from pydantic import BaseModel
from starlette.exceptions import HTTPException
from starlette.middleware.cors import CORSMiddleware
from starlette.responses import JSONResponse

logger = logging.getLogger(__name__)
logger.setLevel(logging.INFO)
if not logger.handlers:
    handler = logging.StreamHandler()
    handler.setFormatter(logging.Formatter("%(levelname)s %(message)s"))
    logger.addHandler(handler)
_SAFE_ID = re.compile(r"[A-Za-z0-9_-]{1,64}")


class FieldError(BaseModel):
    field: str
    message: str


class ErrorDetail(BaseModel):
    code: str
    message: str
    fields: list[FieldError] | None = None


class ErrorResponse(BaseModel):
    detail: ErrorDetail


DEFAULTS = {
    400: ("BAD_REQUEST", "Некорректный запрос."),
    401: ("AUTH_REQUIRED", "Требуется вход в систему."),
    403: ("ACCESS_DENIED", "Доступ запрещён."),
    404: ("NOT_FOUND", "Объект не найден."),
    405: ("METHOD_NOT_ALLOWED", "Метод не поддерживается."),
    409: ("CONFLICT", "Конфликт данных."),
    413: ("PARSE_FILE_TOO_LARGE", "Размер загрузки превышает лимит."),
    415: ("PARSE_UNSUPPORTED_MIME", "Неподдерживаемый формат файла."),
    422: ("VALIDATION_ERROR", "Проверьте заполнение полей."),
    429: ("RATE_LIMIT_EXCEEDED", "Слишком много запросов. Повторите позже."),
    500: ("INTERNAL_ERROR", "Не удалось выполнить запрос."),
    503: ("SERVICE_UNAVAILABLE", "Сервис временно недоступен."),
    504: ("PARSE_TIMEOUT", "Превышено время обработки PDF."),
}


class RequestContext:
    def __init__(self, app, cors_origins):
        self.app = app
        self.cors_origins = cors_origins

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        supplied = dict(scope.get("headers", [])).get(b"x-request-id", b"").decode("latin-1")
        identifier = supplied if _SAFE_ID.fullmatch(supplied) else uuid4().hex
        start = perf_counter()
        status = 500
        started = False

        async def response_send(message):
            nonlocal status, started
            if message["type"] == "http.response.start":
                started = True
                status = message["status"]
                headers = [(k, v) for k, v in message.get("headers", [])
                           if k.lower() != b"x-request-id"]
                headers.append((b"x-request-id", identifier.encode("ascii")))
                message = {**message, "headers": headers}
            await send(message)

        try:
            await self.app(scope, receive, response_send)
        except Exception:
            # Exception text and traceback can contain SQL parameters or request values.
            logger.error("Unhandled API failure request_id=%s", identifier)
            if started:
                raise
            code, message = DEFAULTS[500]
            response = JSONResponse(
                {"detail": {"code": code, "message": message}}, status_code=500,
            )
            await CORSMiddleware(
                response, allow_origins=self.cors_origins, allow_credentials=True,
                expose_headers=["X-Request-ID"],
            )(scope, receive, response_send)
        finally:
            route = scope.get("route")
            logger.info(
                "API request request_id=%s method=%s route=%s status=%s duration_ms=%.1f",
                identifier, scope["method"], getattr(route, "path", "<unmatched>"),
                status, (perf_counter() - start) * 1000,
            )


def install_error_contract(app: FastAPI, rate_window: int, cors_origins: list[str]) -> None:
    @app.exception_handler(HTTPException)
    async def http_error(request: Request, exc: HTTPException):
        code, message = DEFAULTS.get(exc.status_code, DEFAULTS[400])
        if isinstance(exc.detail, dict) and isinstance(exc.detail.get("code"), str):
            code = exc.detail["code"]
            message = exc.detail.get("message", message)
        elif exc.status_code < 500 and isinstance(exc.detail, str):
            message = exc.detail
        if exc.status_code == 404 and request.url.path.startswith("/documents/"):
            code, message = "DOCUMENT_NOT_FOUND", "Документ не найден."
        headers = dict(exc.headers or {})
        if exc.status_code == 401:
            headers.setdefault("WWW-Authenticate", "Bearer")
        if exc.status_code == 429:
            headers.setdefault("Retry-After", str(rate_window))
        return JSONResponse(
            {"detail": {"code": code, "message": message}},
            status_code=exc.status_code, headers=headers,
        )

    @app.exception_handler(RequestValidationError)
    async def validation_error(request: Request, exc: RequestValidationError):
        fields = []
        for error in exc.errors():
            location = [str(part) for part in error["loc"] if part not in (
                "body", "query", "path", "header", "cookie",
            )]
            fields.append({
                "field": ".".join(location),
                "message": "Обязательное поле." if error["type"] == "missing"
                else "Проверьте значение поля.",
            })
        return JSONResponse({"detail": {
            "code": "VALIDATION_ERROR", "message": "Проверьте заполнение полей.",
            "fields": fields,
        }}, status_code=422)

    original_openapi = app.openapi

    def openapi():
        schema = original_openapi()
        definitions = ErrorResponse.model_json_schema()["$defs"]
        field_schema = FieldError.model_json_schema()
        detail_schema = definitions["ErrorDetail"]
        detail_schema["properties"]["fields"] = {
            "anyOf": [{"type": "array", "items": field_schema}, {"type": "null"}],
            "default": None,
        }
        error_schema = {
            "type": "object", "required": ["detail"],
            "properties": {"detail": detail_schema},
        }
        for path, operations in schema["paths"].items():
            for method, operation in operations.items():
                if method not in {"get", "post", "put", "patch", "delete", "options", "head"}:
                    continue
                statuses = {422, 500, 503}
                if path != "/auth/register":
                    statuses.add(401)
                if "{" in path or path in {
                    "/me/profile", "/me", "/conspect/questions", "/conspect/pdf",
                }:
                    statuses.add(404)
                if (path, method) in {
                    ("/auth/register", "post"),
                    ("/documents/{document_id}/results", "post"),
                    ("/documents/upload", "post"),
                }:
                    statuses.add(409)
                if path in {"/auth/login", "/search", "/documents/upload"}:
                    statuses.add(429)
                responses = operation["responses"]
                statuses.update(int(key) for key in responses
                                if str(key).isdigit() and int(key) >= 400)
                for status in statuses:
                    headers = {
                        "X-Request-ID": {"schema": {"type": "string"},
                                         "description": "Идентификатор запроса"},
                    }
                    if status == 401:
                        headers["WWW-Authenticate"] = {"schema": {"type": "string"}}
                    if status == 429:
                        headers["Retry-After"] = {"schema": {"type": "string"}}
                    responses[str(status)] = {
                        "description": DEFAULTS.get(status, DEFAULTS[400])[1],
                        "content": {"application/json": {"schema": error_schema}},
                        "headers": headers,
                    }
        return schema

    app.openapi = openapi
    app.add_middleware(RequestContext, cors_origins=cors_origins)
