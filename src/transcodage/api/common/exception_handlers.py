from __future__ import annotations

import logging

from fastapi import FastAPI, Request, status
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException as StarletteHTTPException

from transcodage.api.common.responses import HttpResponse
from transcodage.domain.common import (
    AuthenticationError,
    AuthorizationError,
    DuplicateUserError,
    FileStateConflictError,
    InvalidMediaError,
    JobNotFoundError,
    JobStateConflictError,
    ResourceLimitError,
    StatusNotFoundError,
    StoredFileNotFoundError,
    TranscodeError,
)

logger = logging.getLogger(__name__)

_DOMAIN_STATUS_MAP: tuple[tuple[type[TranscodeError], int], ...] = (
    (AuthenticationError, status.HTTP_401_UNAUTHORIZED),
    (AuthorizationError, status.HTTP_403_FORBIDDEN),
    (JobNotFoundError, status.HTTP_404_NOT_FOUND),
    (StoredFileNotFoundError, status.HTTP_404_NOT_FOUND),
    (StatusNotFoundError, status.HTTP_404_NOT_FOUND),
    (DuplicateUserError, status.HTTP_409_CONFLICT),
    (JobStateConflictError, status.HTTP_409_CONFLICT),
    (FileStateConflictError, status.HTTP_409_CONFLICT),
    (ResourceLimitError, status.HTTP_413_CONTENT_TOO_LARGE),
    (InvalidMediaError, status.HTTP_400_BAD_REQUEST),
)


def _resolve_status_code(exc: TranscodeError) -> int:
    for exc_type, code in _DOMAIN_STATUS_MAP:
        if isinstance(exc, exc_type):
            return code
    return status.HTTP_400_BAD_REQUEST


def _error_json_response(
    code: int,
    error: str,
    *,
    message: str | None = None,
    headers: dict[str, str] | None = None,
) -> JSONResponse:
    """Fabrique unique garantissant le format HttpResponse sur toutes les erreurs HTTP."""
    payload = HttpResponse.fail(error=error, message=message, code=code).model_dump(mode="json")
    return JSONResponse(status_code=code, content=payload, headers=headers)


def _format_validation_error(exc: RequestValidationError) -> str:
    parts: list[str] = []
    for err in exc.errors():
        loc = ".".join(str(item) for item in err.get("loc", ()) if item != "body")
        msg = str(err.get("msg", "Invalid value"))
        parts.append(f"{loc}: {msg}" if loc else msg)
    return "; ".join(parts) or "Validation error"


def register_exception_handlers(app: FastAPI) -> None:
    """Traduit centralement les exceptions en réponses HttpResponse cohérentes."""

    @app.exception_handler(TranscodeError)
    async def handle_domain_error(_: Request, exc: TranscodeError) -> JSONResponse:
        code = _resolve_status_code(exc)
        headers = (
            {"WWW-Authenticate": "Bearer"}
            if code == status.HTTP_401_UNAUTHORIZED
            else None
        )
        return _error_json_response(code, str(exc), headers=headers)

    @app.exception_handler(RequestValidationError)
    async def handle_validation_error(_: Request, exc: RequestValidationError) -> JSONResponse:
        return _error_json_response(
            422,
            _format_validation_error(exc),
            message="Validation error",
        )

    @app.exception_handler(StarletteHTTPException)
    async def handle_http_exception(_: Request, exc: StarletteHTTPException) -> JSONResponse:
        headers = dict(exc.headers) if exc.headers else None
        return _error_json_response(exc.status_code, str(exc.detail), headers=headers)

    @app.exception_handler(Exception)
    async def handle_unexpected_error(_: Request, exc: Exception) -> JSONResponse:
        logger.exception("Unhandled API exception: %s", exc)
        return _error_json_response(
            status.HTTP_500_INTERNAL_SERVER_ERROR,
            "Internal server error",
        )
