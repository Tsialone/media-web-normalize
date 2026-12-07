"""API REST FastAPI découpée par domaine métier."""

from transcodage.api.app import create_app
from transcodage.api.auth import (
    AuthController,
    LoginRequest,
    RegisterRequest,
    TokenResponse,
    UserResponse,
)
from transcodage.api.common import AppContainer, WorkerFactory, build_container
from transcodage.api.jobs import (
    JobCreateResponse,
    JobListResponse,
    JobsController,
    JobStatusResponse,
)
from transcodage.api.system import HealthCheckResponse, SystemController

__all__ = [
    "AppContainer",
    "AuthController",
    "HealthCheckResponse",
    "JobCreateResponse",
    "JobListResponse",
    "JobStatusResponse",
    "JobsController",
    "LoginRequest",
    "RegisterRequest",
    "SystemController",
    "TokenResponse",
    "UserResponse",
    "WorkerFactory",
    "build_container",
    "create_app",
]
