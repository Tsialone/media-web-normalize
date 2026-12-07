from __future__ import annotations

from fastapi import Depends, Request
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer

from transcodage.api.common.container import AppContainer
from transcodage.domain.common import AuthenticationError
from transcodage.domain.users import User
from transcodage.services.auth import AuthService
from transcodage.services.jobs import JobService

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


def get_current_user(
    credentials: HTTPAuthorizationCredentials | None = Depends(_BEARER_SCHEME),
    auth_service: AuthService = Depends(get_auth_service),
) -> User:
    """Extrait le jeton Bearer et résout l'utilisateur actif via `AuthService`."""
    if credentials is None or credentials.scheme.lower() != "bearer":
        raise AuthenticationError("Missing Bearer authentication token")
    return auth_service.verify_token(credentials.credentials)
