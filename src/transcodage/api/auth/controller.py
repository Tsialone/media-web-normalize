from __future__ import annotations

from fastapi import APIRouter, Depends, status

from transcodage.api.auth.schemas import (
    LoginRequest,
    RegisterRequest,
    TokenResponse,
    UserResponse,
)
from transcodage.api.common import get_auth_service, get_current_user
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
        auth_service: AuthService = Depends(get_auth_service),
    ) -> TokenResponse:
        """Authentifie l'utilisateur et retourne son jeton JWT."""
        user, token, expires_in = auth_service.authenticate(
            email=payload.email,
            password=payload.password,
        )
        return TokenResponse(
            access_token=token,
            expires_in_seconds=expires_in,
            user=UserResponse.from_domain(user),
        )

    def read_current_user(
        self,
        current_user: User = Depends(get_current_user),
    ) -> UserResponse:
        """Retourne le profil de l'utilisateur courant."""
        return UserResponse.from_domain(current_user)
