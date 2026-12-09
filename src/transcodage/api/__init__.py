"""API REST FastAPI découpée par domaine métier."""

from transcodage.api.app import create_app
from transcodage.api.auth import (
    AuthController,
    LoginRequest,
    LogoutResponse,
    RegisterRequest,
    TokenResponse,
    UserResponse,
)
from transcodage.api.common import (
    AppContainer,
    HttpResponse,
    PaginationMeta,
    WorkerFactory,
    build_container,
)
from transcodage.api.files import (
    CompatibilityMatrixResponse,
    FileChunkUploadResponse,
    FileResponse,
    FilesController,
    FileSpecificationsResponse,
    FileUploadInitRequest,
    HealthReportResponse,
    MediaProfileResponse,
    NormalizationPlanResponse,
)
from transcodage.api.system import HealthCheckResponse, SystemController

__all__ = [
    "AppContainer",
    "AuthController",
    "CompatibilityMatrixResponse",
    "FileChunkUploadResponse",
    "FileResponse",
    "FileSpecificationsResponse",
    "FileUploadInitRequest",
    "FilesController",
    "HealthCheckResponse",
    "HealthReportResponse",
    "HttpResponse",
    "LoginRequest",
    "LogoutResponse",
    "MediaProfileResponse",
    "NormalizationPlanResponse",
    "PaginationMeta",
    "RegisterRequest",
    "SystemController",
    "TokenResponse",
    "UserResponse",
    "WorkerFactory",
    "build_container",
    "create_app",
]
