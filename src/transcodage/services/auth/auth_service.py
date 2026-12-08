from __future__ import annotations

import logging

from transcodage.domain.auth import PasswordHasherPort, TokenServicePort
from transcodage.domain.common.exceptions import AuthenticationError
from transcodage.domain.users import User, UserRepository

logger = logging.getLogger(__name__)


class AuthService:
    """Cas d'usage d'authentification et de gestion de compte (100% Python pur)."""

    def __init__(
        self,
        users: UserRepository,
        hasher: PasswordHasherPort,
        tokens: TokenServicePort,
        *,
        token_expire_minutes: int,
    ) -> None:
        self._users = users
        self._hasher = hasher
        self._tokens = tokens
        self._token_expire_minutes = token_expire_minutes

    def register(self, *, email: str, username: str, password: str) -> User:
        """Inscrit un nouvel utilisateur actif après hachage sécurisé du mot de passe."""
        password_hash = self._hasher.hash_password(password)
        user = User.create(
            email=email,
            username=username,
            password_hash=password_hash,
        )
        return self._users.create_user(user)

    def authenticate(self, *, email: str, password: str) -> tuple[User, str, int]:
        """Vérifie les identifiants et émet un jeton d'accès + TTL en secondes."""
        user = self._users.get_by_email(email)
        if user is None or not self._hasher.verify_password(password, user.password_hash):
            raise AuthenticationError("Invalid email or password")
        user.ensure_active()
        token = self._tokens.create_access_token(user_id=user.user_id, email=user.email)
        logger.debug("Issued access token for user_id=%s", user.user_id)
        return user, token, self._token_expire_minutes * 60

    def verify_token(self, token: str) -> User:
        """Valide un jeton d'accès et retourne l'utilisateur actif correspondant."""
        claims = self._tokens.decode_access_token(token)
        user = self._users.get_by_id(str(claims["sub"]))
        if user is None:
            raise AuthenticationError("Invalid or inactive user account")
        user.ensure_active()
        return user
