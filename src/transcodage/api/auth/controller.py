from __future__ import annotations

from fastapi import APIRouter, Depends, Response, status

from transcodage.api.auth.schemas import (
    LoginRequest,
    LogoutResponse,
    RegisterRequest,
    TokenResponse,
    UserResponse,
)
from transcodage.api.common import AppContainer, get_auth_service, get_container, get_current_user
from transcodage.domain.users import User
from transcodage.services.auth import AuthService


class AuthController:
    """Adaptateur HTTP mince pour les routes `/auth/*`."""

    def __init__(self) -> None:
        self.router = APIRouter(prefix="/auth", tags=["auth"])
        self.router.add_api_route(
            "/register",
            self.register,
            methods=["POST"],
            response_model=UserResponse,
            status_code=status.HTTP_201_CREATED,
        )
        self.router.add_api_route(
            "/login",
            self.login,
            methods=["POST"],
            response_model=TokenResponse,
        )
        self.router.add_api_route(
            "/logout",
            self.logout,
            methods=["POST"],
            response_model=LogoutResponse,
        )
        self.router.add_api_route(
            "/me",
            self.read_current_user,
            methods=["GET"],
            response_model=UserResponse,
        )

    def register(
        self,
        payload: RegisterRequest,
        auth_service: AuthService = Depends(get_auth_service),
    ) -> UserResponse:
        """Inscrit un nouvel utilisateur via `AuthService`."""
        created = auth_service.register(
            email=payload.email,
            username=payload.username,
            password=payload.password,
        )
        return UserResponse.from_domain(created)

    def login(
        self,
        payload: LoginRequest,
        response: Response,
        container: AppContainer = Depends(get_container),
        auth_service: AuthService = Depends(get_auth_service),
    ) -> TokenResponse:
        """Authentifie l'utilisateur, pose le cookie HttpOnly et retourne le JWT."""
        user, token, expires_in = auth_service.authenticate(
            email=payload.email,
            password=payload.password,
        )
        response.set_cookie(
            key=container.config.auth_cookie_name,
            value=token,
            max_age=expires_in,
            httponly=True,
            secure=container.config.auth_cookie_secure,
            samesite=container.config.auth_cookie_samesite.lower(),
            path="/",
        )
        return TokenResponse(
            access_token=token,
            expires_in_seconds=expires_in,
            user=UserResponse.from_domain(user),
        )

    def logout(
        self,
        response: Response,
        container: AppContainer = Depends(get_container),
    ) -> LogoutResponse:
        """Supprime le cookie de session HttpOnly."""
        response.delete_cookie(
            key=container.config.auth_cookie_name,
            path="/",
            httponly=True,
            secure=container.config.auth_cookie_secure,
            samesite=container.config.auth_cookie_samesite.lower(),
        )
        return LogoutResponse(logged_out=True)

    def read_current_user(
        self,
        current_user: User = Depends(get_current_user),
    ) -> UserResponse:
        """Retourne le profil de l'utilisateur courant."""
        return UserResponse.from_domain(current_user)
