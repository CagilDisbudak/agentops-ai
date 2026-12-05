"""Application error hierarchy and centralized RFC 9457 (problem+json) exception handling."""

from __future__ import annotations

from typing import Any

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException as StarletteHTTPException

from agentops.common.context import get_correlation_id
from agentops.common.logging import get_logger

PROBLEM_JSON = "application/problem+json"
logger = get_logger(__name__)


class AppError(Exception):
    """Base class for expected, client-visible errors."""

    status_code: int = 500
    code: str = "internal_error"
    title: str = "Internal Server Error"

    def __init__(
        self,
        detail: str | None = None,
        *,
        extra: dict[str, Any] | None = None,
        headers: dict[str, str] | None = None,
    ) -> None:
        self.detail = detail or self.title
        self.extra = extra or {}
        self.headers = headers or {}
        super().__init__(self.detail)


class BadRequestError(AppError):
    status_code, code, title = 400, "bad_request", "Bad Request"


class AuthenticationError(AppError):
    status_code, code, title = 401, "unauthorized", "Unauthorized"

    def __init__(self, detail: str | None = None, **kwargs: Any) -> None:
        super().__init__(detail, **kwargs)
        self.headers.setdefault("WWW-Authenticate", "Bearer")


class PermissionDeniedError(AppError):
    status_code, code, title = 403, "forbidden", "Forbidden"


class NotFoundError(AppError):
    status_code, code, title = 404, "not_found", "Not Found"


class ConflictError(AppError):
    status_code, code, title = 409, "conflict", "Conflict"


class DomainValidationError(AppError):
    status_code, code, title = 422, "validation_error", "Validation Error"


class RateLimitExceededError(AppError):
    status_code, code, title = 429, "rate_limited", "Too Many Requests"

    def __init__(self, retry_after: int, detail: str | None = None) -> None:
        super().__init__(
            detail or "Rate limit exceeded",
            extra={"retry_after": retry_after},
            headers={"Retry-After": str(max(1, retry_after))},
        )


class UpstreamError(AppError):
    status_code, code, title = 502, "bad_gateway", "Bad Gateway"


class DependencyUnavailableError(AppError):
    status_code, code, title = 503, "dependency_unavailable", "Service Unavailable"


class UpstreamTimeoutError(AppError):
    status_code, code, title = 504, "gateway_timeout", "Gateway Timeout"


def problem_response(
    *,
    status: int,
    title: str,
    detail: str,
    code: str,
    extra: dict[str, Any] | None = None,
    headers: dict[str, str] | None = None,
) -> JSONResponse:
    body: dict[str, Any] = {
        "type": "about:blank",
        "title": title,
        "status": status,
        "detail": detail,
        "code": code,
        "correlation_id": get_correlation_id(),
    }
    if extra:
        body.update(extra)
    return JSONResponse(body, status_code=status, media_type=PROBLEM_JSON, headers=headers)


async def _app_error_handler(_: Request, exc: Exception) -> JSONResponse:
    assert isinstance(exc, AppError)
    if exc.status_code >= 500:
        logger.error("request_failed", error_code=exc.code, detail=exc.detail)
    return problem_response(
        status=exc.status_code,
        title=exc.title,
        detail=exc.detail,
        code=exc.code,
        extra=exc.extra,
        headers=exc.headers,
    )


async def _validation_error_handler(_: Request, exc: Exception) -> JSONResponse:
    assert isinstance(exc, RequestValidationError)
    errors = [
        {"loc": list(err.get("loc", ())), "msg": err.get("msg", ""), "type": err.get("type", "")}
        for err in exc.errors()
    ]
    return problem_response(
        status=422,
        title="Validation Error",
        detail="Request validation failed",
        code="validation_error",
        extra={"errors": errors},
    )


async def _http_exception_handler(_: Request, exc: Exception) -> JSONResponse:
    assert isinstance(exc, StarletteHTTPException)
    title = {404: "Not Found", 405: "Method Not Allowed"}.get(exc.status_code, "HTTP Error")
    return problem_response(
        status=exc.status_code,
        title=title,
        detail=str(exc.detail),
        code=title.lower().replace(" ", "_"),
        headers=dict(exc.headers) if exc.headers else None,
    )


async def _unhandled_error_handler(_: Request, exc: Exception) -> JSONResponse:
    logger.exception("unhandled_exception", error_type=type(exc).__name__)
    return problem_response(
        status=500,
        title="Internal Server Error",
        detail="An unexpected error occurred",
        code="internal_error",
    )


def install_exception_handlers(app: FastAPI) -> None:
    app.add_exception_handler(AppError, _app_error_handler)
    app.add_exception_handler(RequestValidationError, _validation_error_handler)
    app.add_exception_handler(StarletteHTTPException, _http_exception_handler)
    app.add_exception_handler(Exception, _unhandled_error_handler)
