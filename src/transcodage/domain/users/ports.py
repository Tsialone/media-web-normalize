from __future__ import annotations

from typing import Protocol

from transcodage.domain.users.entities import User


class UserRepository(Protocol):
    """Port de persistance du domaine Utilisateurs."""

    def create_user(self, user: User) -> User:
        """Enregistre un nouvel utilisateur et rejette les doublons."""
        ...

    def get_by_email(self, email: str) -> User | None:
        """Recherche un utilisateur par e-mail."""
        ...

    def get_by_username(self, username: str) -> User | None:
        """Recherche un utilisateur par nom d'utilisateur."""
        ...

    def get_by_id(self, user_id: str) -> User | None:
        """Recherche un utilisateur par identifiant."""
        ...
