from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
from uuid import uuid4

from transcodage.domain.common.exceptions import AuthenticationError


@dataclass(frozen=True)
class User:
    """Entité utilisateur propriétaire des jobs de transcodage."""

    user_id: str
    email: str
    username: str
    password_hash: str
    is_active: bool
    created_at: datetime

    @classmethod
    def create(
        cls,
        *,
        email: str,
        username: str,
        password_hash: str,
        is_active: bool = True,
        created_at: datetime | None = None,
    ) -> User:
        """Fabrique un nouvel utilisateur avec identifiant généré et champs normalisés."""
        return cls(
            user_id=uuid4().hex,
            email=email.strip().lower(),
            username=username.strip().lower(),
            password_hash=password_hash,
            is_active=is_active,
            created_at=created_at or datetime.now(timezone.utc),
        )

    def ensure_active(self) -> None:
        """Vérifie que le compte utilisateur est actif avant toute opération."""
        if not self.is_active:
            raise AuthenticationError("User account is disabled")
