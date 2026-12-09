from __future__ import annotations

import logging

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError

from transcodage.domain.common.exceptions import DuplicateUserError
from transcodage.domain.users import User
from transcodage.infrastructure.persistence.database import DatabaseManager, UserRecord, ensure_utc

logger = logging.getLogger(__name__)


class SQLAlchemyUserRepository:
    """Dépôt persistant des utilisateurs basé sur SQLAlchemy (PK BIGINT + uuid UNIQUE)."""

    def __init__(self, db: DatabaseManager) -> None:
        """Initialise le dépôt utilisateur avec le gestionnaire SQLAlchemy."""
        self._db = db

    def create_user(self, user: User) -> User:
        """Enregistre un nouvel utilisateur avec email et username uniques."""
        normalized_email = user.email.strip().lower()
        normalized_username = user.username.strip().lower()
        record = UserRecord(
            uuid=user.user_id,
            email=normalized_email,
            username=normalized_username,
            password_hash=user.password_hash,
            is_active=user.is_active,
            created_at=ensure_utc(user.created_at),
        )
        try:
            with self._db.session_scope() as session:
                session.add(record)
                session.flush()
                created = self._to_domain(record)
        except IntegrityError as exc:
            raise DuplicateUserError(
                "An account with this email or username already exists."
            ) from exc

        logger.info("Created user account user_id=%s username=%s", created.user_id, created.username)
        return created

    def get_by_email(self, email: str) -> User | None:
        """Recherche un utilisateur par adresse e-mail (insensible à la casse)."""
        normalized = email.strip().lower()
        with self._db.session_scope() as session:
            record = session.scalar(select(UserRecord).where(UserRecord.email == normalized))
            return self._to_domain(record) if record is not None else None

    def get_by_username(self, username: str) -> User | None:
        """Recherche un utilisateur par nom d'utilisateur (insensible à la casse)."""
        normalized = username.strip().lower()
        with self._db.session_scope() as session:
            record = session.scalar(select(UserRecord).where(UserRecord.username == normalized))
            return self._to_domain(record) if record is not None else None

    def get_by_id(self, user_id: str) -> User | None:
        """Recherche un utilisateur par son `uuid` externe."""
        with self._db.session_scope() as session:
            record = session.scalar(select(UserRecord).where(UserRecord.uuid == user_id))
            return self._to_domain(record) if record is not None else None

    @staticmethod
    def _to_domain(record: UserRecord) -> User:
        """Convertit une ligne ORM en entité domaine `User`."""
        return User(
            user_id=record.uuid,
            email=record.email,
            username=record.username,
            password_hash=record.password_hash,
            is_active=bool(record.is_active),
            created_at=ensure_utc(record.created_at),
        )
