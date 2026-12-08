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
from transcodage.api.common import AppContainer, WorkerFactory, build_container
from transcodage.api.files import (
    CompatibilityMatrixResponse,
    FileChunkUploadResponse,
    FileListResponse,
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
    "FileListResponse",
    "FileResponse",
    "FileSpecificationsResponse",
    "FileUploadInitRequest",
    "FilesController",
    "HealthCheckResponse",
    "HealthReportResponse",
    "LoginRequest",
    "LogoutResponse",
    "MediaProfileResponse",
    "NormalizationPlanResponse",
    "RegisterRequest",
    "SystemController",
    "TokenResponse",
    "UserResponse",
    "WorkerFactory",
    "build_container",
    "create_app",
]
