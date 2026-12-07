from __future__ import annotations

from fastapi import Depends, Request
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer

from transcodage.api.common.container import AppContainer
from transcodage.domain.common import AuthenticationError
from transcodage.domain.users import User
from transcodage.services.auth import AuthService
from transcodage.services.jobs import JobService
from transcodage.services.media import MediaInspectionService

_BEARER_SCHEME = HTTPBearer(auto_error=False)


def get_container(request: Request) -> AppContainer:
    """Récupère le conteneur applicatif depuis l'état de l'instance FastAPI."""
    return request.app.state.container


def get_auth_service(container: AppContainer = Depends(get_container)) -> AuthService:
    """Fournit le service métier d'authentification."""
    return container.auth_service


def get_job_service(container: AppContainer = Depends(get_container)) -> JobService:
    """Fournit le service métier des jobs de transcodage."""
    return container.job_service


def get_inspection_service(
    container: AppContainer = Depends(get_container),
) -> MediaInspectionService:
    """Fournit le service métier d'inspection média (santé, matrice Web, décision)."""
    return container.inspection_service


def get_current_user(
    request: Request,
    credentials: HTTPAuthorizationCredentials | None = Depends(_BEARER_SCHEME),
    container: AppContainer = Depends(get_container),
    auth_service: AuthService = Depends(get_auth_service),
) -> User:
    """Extrait le JWT depuis `Authorization: Bearer` ou le cookie HttpOnly."""
    if credentials is not None:
        if credentials.scheme.lower() != "bearer":
            raise AuthenticationError("Unsupported authentication scheme")
        token = credentials.credentials
    else:
        token = request.cookies.get(container.config.auth_cookie_name)

    if not token:
        raise AuthenticationError("Missing authentication credentials")
    return auth_service.verify_token(token)
