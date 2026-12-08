from __future__ import annotations

from datetime import datetime
from typing import Any, Protocol


class PasswordHasherPort(Protocol):
    """Port de hachage et vérification sécurisée des mots de passe."""

    def hash_password(self, password: str) -> str:
        """Calcule l'empreinte sécurisée d'un mot de passe."""
        ...

    def verify_password(self, password: str, stored_hash: str) -> bool:
        """Vérifie un mot de passe face à son empreinte stockée."""
        ...


class TokenServicePort(Protocol):
    """Port d'émission et de validation des jetons d'accès."""

    def create_access_token(
        self,
        *,
        user_id: str,
        email: str,
        now: datetime | None = None,
    ) -> str:
        """Émet un jeton d'accès signé."""
        ...

    def decode_access_token(
        self,
        token: str,
        *,
        now: datetime | None = None,
    ) -> dict[str, Any]:
        """Décode et valide un jeton d'accès."""
        ...
