from __future__ import annotations

from datetime import datetime

from pydantic import BaseModel, ConfigDict, Field, field_validator

from transcodage.domain.users import User


class RegisterRequest(BaseModel):
    """Données d'inscription d'un nouvel utilisateur."""

    model_config = ConfigDict(str_strip_whitespace=True)

    email: str = Field(min_length=5, max_length=255)
    username: str = Field(min_length=3, max_length=64)
    password: str = Field(min_length=6, max_length=128)

    @field_validator("email")
    @classmethod
    def _validate_email(cls, value: str) -> str:
        if "@" not in value or "." not in value.split("@", maxsplit=1)[-1]:
            raise ValueError("Invalid email address")
        return value.lower()

    @field_validator("username")
    @classmethod
    def _validate_username(cls, value: str) -> str:
        if not value.replace("_", "").replace("-", "").isalnum():
            raise ValueError("Username must contain only letters, digits, '-' or '_'")
        return value.lower()


class LoginRequest(BaseModel):
    """Identifiants de connexion pour obtenir un jeton JWT."""

    model_config = ConfigDict(str_strip_whitespace=True)

    email: str = Field(min_length=5, max_length=255)
    password: str = Field(min_length=1, max_length=128)

    @field_validator("email")
    @classmethod
    def _normalize_email(cls, value: str) -> str:
        return value.lower()


class UserResponse(BaseModel):
    """Représentation publique d'un compte utilisateur."""

    user_id: str
    email: str
    username: str
    is_active: bool
    created_at: datetime

    @classmethod
    def from_domain(cls, user: User) -> UserResponse:
        return cls(
            user_id=user.user_id,
            email=user.email,
            username=user.username,
            is_active=user.is_active,
            created_at=user.created_at,
        )


class TokenResponse(BaseModel):
    """Réponse JWT Bearer émise après authentification."""

    access_token: str
    token_type: str = "bearer"
    expires_in_seconds: int
    user: UserResponse


class LogoutResponse(BaseModel):
    """Confirmation de déconnexion côté navigateur."""

    logged_out: bool = True
