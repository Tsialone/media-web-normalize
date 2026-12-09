from __future__ import annotations

import logging
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from alembic import command
from alembic.config import Config as AlembicConfig
from sqlalchemy import (
    BigInteger,
    Boolean,
    DateTime,
    Float,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
    create_engine,
    event,
)
from sqlalchemy.engine import Engine
from sqlalchemy.orm import DeclarativeBase, Mapped, Session, mapped_column, sessionmaker

logger = logging.getLogger(__name__)

# BIGINT sous PostgreSQL/MySQL, INTEGER sous SQLite pour conserver l'AUTOINCREMENT natif
_PK_INT = BigInteger().with_variant(Integer, "sqlite")
_FK_INT = BigInteger().with_variant(Integer, "sqlite")


def utcnow() -> datetime:
    """Retourne l'horodatage UTC courant."""
    return datetime.now(UTC)


def ensure_utc(value: datetime) -> datetime:
    """Normalise un horodatage ORM (éventuellement naïf sous SQLite) en UTC."""
    if value.tzinfo is None:
        return value.replace(tzinfo=UTC)
    return value.astimezone(UTC)


def ensure_utc_optional(value: datetime | None) -> datetime | None:
    """Normalise un horodatage optionnel en UTC."""
    return ensure_utc(value) if value is not None else None


class Base(DeclarativeBase):
    """Base déclarative SQLAlchemy pour les modèles persistants."""


class UserRecord(Base):
    """Table ORM des comptes utilisateurs."""

    __tablename__ = "users"

    user_id: Mapped[int] = mapped_column(_PK_INT, primary_key=True, autoincrement=True)
    uuid: Mapped[str] = mapped_column(String(36), nullable=False, unique=True, index=True)
    email: Mapped[str] = mapped_column(String(255), nullable=False, unique=True, index=True)
    username: Mapped[str] = mapped_column(String(64), nullable=False, unique=True, index=True)
    password_hash: Mapped[str] = mapped_column(String(255), nullable=False)
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow)


class StatusRecord(Base):
    """Table ORM de référence des statuts possibles par entité (`files`, `jobs`)."""

    __tablename__ = "statuses"
    __table_args__ = (
        UniqueConstraint("entity_name", "code", name="uq_statuses_entity_code"),
        Index("ix_statuses_entity_code", "entity_name", "code"),
    )

    status_id: Mapped[int] = mapped_column(_PK_INT, primary_key=True, autoincrement=True)
    uuid: Mapped[str] = mapped_column(String(36), nullable=False, unique=True, index=True)
    entity_name: Mapped[str] = mapped_column(String(64), nullable=False)
    code: Mapped[str] = mapped_column(String(32), nullable=False)
    label: Mapped[str] = mapped_column(String(128), nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow)


class FileTypeRecord(Base):
    """Table de référence des types métier de fichiers (`video`, `audio`, `subtitle`, `image`, `other`)."""

    __tablename__ = "file_types"

    file_type_id: Mapped[int] = mapped_column(_PK_INT, primary_key=True, autoincrement=True)
    uuid: Mapped[str] = mapped_column(String(36), nullable=False, unique=True, index=True)
    code: Mapped[str] = mapped_column(String(32), nullable=False, unique=True, index=True)
    label: Mapped[str] = mapped_column(String(128), nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow)


class StoredFileRecord(Base):
    """Table ORM des fichiers uploadés et générés."""

    __tablename__ = "files"
    __table_args__ = (
        Index("ix_files_user_created", "user_id", "created_at"),
        Index("ix_files_user_type", "user_id", "file_type_id"),
        Index("ix_files_status_id", "status_id"),
        Index("ix_files_expires_at", "expires_at"),
    )

    file_id: Mapped[int] = mapped_column(_PK_INT, primary_key=True, autoincrement=True)
    uuid: Mapped[str] = mapped_column(String(36), nullable=False, unique=True, index=True)
    user_id: Mapped[int] = mapped_column(
        _FK_INT,
        ForeignKey("users.user_id", ondelete="CASCADE"),
        nullable=False,
    )
    file_type_id: Mapped[int] = mapped_column(
        _FK_INT,
        ForeignKey("file_types.file_type_id", ondelete="RESTRICT"),
        nullable=False,
    )
    status_id: Mapped[int] = mapped_column(
        _FK_INT,
        ForeignKey("statuses.status_id", ondelete="RESTRICT"),
        nullable=False,
    )
    original_filename: Mapped[str] = mapped_column(String(255), nullable=False)
    mime_type: Mapped[str] = mapped_column(String(128), nullable=False)
    storage_path: Mapped[str] = mapped_column(Text, nullable=False)
    size_bytes: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    source_file_id: Mapped[int | None] = mapped_column(
        _FK_INT,
        ForeignKey("files.file_id", ondelete="SET NULL"),
        nullable=True,
    )
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow)
    expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class FileStatusHistoryRecord(Base):
    """Table ORM d'historique des transitions de statut pour `files`."""

    __tablename__ = "file_statuses"
    __table_args__ = (
        Index("ix_file_statuses_file_changed", "file_id", "changed_at"),
        Index("ix_file_statuses_status_id", "status_id"),
    )

    file_status_id: Mapped[int] = mapped_column(_PK_INT, primary_key=True, autoincrement=True)
    uuid: Mapped[str] = mapped_column(String(36), nullable=False, unique=True, index=True)
    file_id: Mapped[int] = mapped_column(
        _FK_INT,
        ForeignKey("files.file_id", ondelete="CASCADE"),
        nullable=False,
    )
    status_id: Mapped[int] = mapped_column(
        _FK_INT,
        ForeignKey("statuses.status_id", ondelete="RESTRICT"),
        nullable=False,
    )
    changed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow)


class FileSpecificationsRecord(Base):
    """Table ORM des spécifications et matrice Web mises en cache pour chaque fichier."""

    __tablename__ = "file_specifications"
    __table_args__ = (
        Index("ix_file_specifications_user_id", "user_id"),
        Index("ix_file_specifications_action", "recommended_action"),
    )

    file_id: Mapped[int] = mapped_column(
        _FK_INT,
        ForeignKey("files.file_id", ondelete="CASCADE"),
        primary_key=True,
    )
    user_id: Mapped[int] = mapped_column(
        _FK_INT,
        ForeignKey("users.user_id", ondelete="CASCADE"),
        nullable=False,
    )
    is_healthy: Mapped[bool] = mapped_column(Boolean, nullable=False)
    has_video_stream: Mapped[bool] = mapped_column(Boolean, nullable=False)
    web_score_percent: Mapped[float | None] = mapped_column(Float, nullable=True)
    compatibility_level: Mapped[str | None] = mapped_column(String(32), nullable=True)
    recommended_action: Mapped[str] = mapped_column(String(32), nullable=False)
    preferred_audio_lang: Mapped[str | None] = mapped_column(String(16), nullable=True)
    health_check_mode: Mapped[str] = mapped_column(String(16), nullable=False, default="sample")
    payload_json: Mapped[str] = mapped_column(Text, nullable=False)
    computed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow)


class JobTypeRecord(Base):
    """Table ORM de référence des types de jobs asynchrones (`transcode`, `rclone_upload`...)."""

    __tablename__ = "job_types"

    job_type_id: Mapped[int] = mapped_column(_PK_INT, primary_key=True, autoincrement=True)
    uuid: Mapped[str] = mapped_column(String(36), nullable=False, unique=True, index=True)
    code: Mapped[str] = mapped_column(String(32), nullable=False, unique=True, index=True)
    label: Mapped[str] = mapped_column(String(64), nullable=False)
    description: Mapped[str | None] = mapped_column(Text, nullable=True)
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow)


class JobRecord(Base):
    """Table ORM mère du cycle de vie générique de tout job asynchrone."""

    __tablename__ = "jobs"
    __table_args__ = (
        Index("ix_jobs_status_created", "status_id", "created_at"),
        Index("ix_jobs_user_created", "user_id", "created_at"),
        Index("ix_jobs_source_file_id", "source_file_id"),
        Index("ix_jobs_job_type_id", "job_type_id"),
    )

    job_id: Mapped[int] = mapped_column(_PK_INT, primary_key=True, autoincrement=True)
    uuid: Mapped[str] = mapped_column(String(36), nullable=False, unique=True, index=True)
    user_id: Mapped[int] = mapped_column(
        _FK_INT,
        ForeignKey("users.user_id", ondelete="CASCADE"),
        nullable=False,
    )
    job_type_id: Mapped[int] = mapped_column(
        _FK_INT,
        ForeignKey("job_types.job_type_id", ondelete="RESTRICT"),
        nullable=False,
    )
    status_id: Mapped[int] = mapped_column(
        _FK_INT,
        ForeignKey("statuses.status_id", ondelete="RESTRICT"),
        nullable=False,
    )
    source_file_id: Mapped[int | None] = mapped_column(
        _FK_INT,
        ForeignKey("files.file_id", ondelete="SET NULL"),
        nullable=True,
    )
    output_file_id: Mapped[int | None] = mapped_column(
        _FK_INT,
        ForeignKey("files.file_id", ondelete="SET NULL"),
        nullable=True,
    )
    progress_percent: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)
    progress_label: Mapped[str | None] = mapped_column(String(128), nullable=True)
    error_message: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow)
    expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class JobStatusHistoryRecord(Base):
    """Table ORM d'historique des transitions de statut pour `jobs`."""

    __tablename__ = "job_statuses"
    __table_args__ = (
        Index("ix_job_statuses_job_changed", "job_id", "changed_at"),
        Index("ix_job_statuses_status_id", "status_id"),
    )

    job_status_id: Mapped[int] = mapped_column(_PK_INT, primary_key=True, autoincrement=True)
    uuid: Mapped[str] = mapped_column(String(36), nullable=False, unique=True, index=True)
    job_id: Mapped[int] = mapped_column(
        _FK_INT,
        ForeignKey("jobs.job_id", ondelete="CASCADE"),
        nullable=False,
    )
    status_id: Mapped[int] = mapped_column(
        _FK_INT,
        ForeignKey("statuses.status_id", ondelete="RESTRICT"),
        nullable=False,
    )
    changed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow)


class TranscodeJobRecord(Base):
    """Table ORM fille des paramètres et résultats spécifiques aux jobs de transcodage."""

    __tablename__ = "transcode_jobs"

    job_id: Mapped[int] = mapped_column(
        _FK_INT,
        ForeignKey("jobs.job_id", ondelete="CASCADE"),
        primary_key=True,
    )
    preferred_audio_lang: Mapped[str | None] = mapped_column(String(16), nullable=True)
    processing_device: Mapped[str] = mapped_column(String(16), nullable=False, default="auto")
    ffmpeg_preset: Mapped[str] = mapped_column(String(32), nullable=False, default="faster")
    video_crf: Mapped[int] = mapped_column(Integer, nullable=False, default=20)
    action: Mapped[str | None] = mapped_column(String(32), nullable=True)
    web_score_percent: Mapped[float | None] = mapped_column(Float, nullable=True)


class DatabaseManager:
    """Gestionnaire de connexions, sessions et migrations Alembic (SQLite / PostgreSQL)."""

    def __init__(self, database_url: str) -> None:
        self.database_url = database_url
        self._is_sqlite = database_url.startswith("sqlite")
        if self._is_sqlite and ":memory:" not in database_url:
            db_path = database_url.replace("sqlite:///", "", 1)
            if db_path:
                Path(db_path).parent.mkdir(parents=True, exist_ok=True)

        connect_args: dict[str, Any] = {"check_same_thread": False} if self._is_sqlite else {}
        self.engine: Engine = create_engine(
            database_url,
            future=True,
            pool_pre_ping=True,
            connect_args=connect_args,
        )
        if self._is_sqlite:
            event.listen(self.engine, "connect", self._configure_sqlite)

        self._session_factory = sessionmaker(
            bind=self.engine,
            autoflush=False,
            expire_on_commit=False,
            class_=Session,
        )

    @staticmethod
    def _configure_sqlite(dbapi_connection: Any, _: Any) -> None:
        cursor = dbapi_connection.cursor()
        cursor.execute("PRAGMA foreign_keys=ON")
        cursor.execute("PRAGMA journal_mode=WAL")
        cursor.close()

    def run_migrations(self, target_revision: str = "head") -> None:
        """Applique les migrations Alembic jusqu'à la révision demandée."""
        alembic_cfg = self._build_alembic_config()
        command.upgrade(alembic_cfg, target_revision)

    def create_schema(self) -> None:
        """Crée directement le schéma ORM (utile pour tests rapides en mémoire)."""
        Base.metadata.create_all(self.engine)

    @contextmanager
    def session_scope(self) -> Iterator[Session]:
        """Ouvre une transaction SQLAlchemy avec commit/rollback automatique."""
        session = self._session_factory()
        try:
            yield session
            session.commit()
        except Exception:
            session.rollback()
            raise
        finally:
            session.close()

    def dispose(self) -> None:
        """Ferme proprement le pool de connexions SQLAlchemy."""
        self.engine.dispose()

    def _build_alembic_config(self) -> AlembicConfig:
        project_root = Path(__file__).resolve().parents[4]
        ini_path = project_root / "alembic.ini"
        cfg = AlembicConfig(str(ini_path)) if ini_path.is_file() else AlembicConfig()
        cfg.set_main_option("script_location", str(project_root / "migrations"))
        cfg.set_main_option("sqlalchemy.url", self.database_url)
        return cfg
