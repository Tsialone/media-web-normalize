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
from transcodage.api.jobs import (
    ChunkedUploadInitRequest,
    ChunkUploadResponse,
    JobCreateResponse,
    JobListResponse,
    JobsController,
    JobStatusResponse,
)
from transcodage.api.media import (
    CompatibilityMatrixResponse,
    HealthReportResponse,
    MediaInspectionResponse,
    MediaInspectionsController,
    MediaProfileResponse,
    NormalizationPlanResponse,
)
from transcodage.api.system import HealthCheckResponse, SystemController

__all__ = [
    "AppContainer",
    "AuthController",
    "ChunkUploadResponse",
    "ChunkedUploadInitRequest",
    "CompatibilityMatrixResponse",
    "HealthCheckResponse",
    "HealthReportResponse",
    "JobCreateResponse",
    "JobListResponse",
    "JobStatusResponse",
    "JobsController",
    "LoginRequest",
    "LogoutResponse",
    "MediaInspectionResponse",
    "MediaInspectionsController",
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
