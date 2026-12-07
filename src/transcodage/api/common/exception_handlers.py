from __future__ import annotations

from fastapi import FastAPI, Request, status
from fastapi.responses import JSONResponse

from transcodage.domain.common import (
    AuthenticationError,
    AuthorizationError,
    DuplicateUserError,
    FileStateConflictError,
    InvalidMediaError,
    JobNotFoundError,
    JobStateConflictError,
    ResourceLimitError,
    StoredFileNotFoundError,
    TranscodeError,
)

_DOMAIN_STATUS_MAP: tuple[tuple[type[TranscodeError], int], ...] = (
    (AuthenticationError, status.HTTP_401_UNAUTHORIZED),
    (AuthorizationError, status.HTTP_403_FORBIDDEN),
    (JobNotFoundError, status.HTTP_404_NOT_FOUND),
    (StoredFileNotFoundError, status.HTTP_404_NOT_FOUND),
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


def register_exception_handlers(app: FastAPI) -> None:
    """Traduit centralement les exceptions du domaine en réponses HTTP cohérentes."""

    @app.exception_handler(TranscodeError)
    async def handle_domain_error(_: Request, exc: TranscodeError) -> JSONResponse:
        code = _resolve_status_code(exc)
        headers = (
            {"WWW-Authenticate": "Bearer"}
            if code == status.HTTP_401_UNAUTHORIZED
            else None
        )
        return JSONResponse(status_code=code, content={"detail": str(exc)}, headers=headers)
