from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from datetime import datetime, timezone
import logging
from pathlib import Path
from typing import Any

from alembic import command
from alembic.config import Config as AlembicConfig
from sqlalchemy import Boolean, DateTime, Float, ForeignKey, Index, Integer, String, Text, create_engine, event
from sqlalchemy.engine import Engine
from sqlalchemy.orm import DeclarativeBase, Mapped, Session, mapped_column, sessionmaker

logger = logging.getLogger(__name__)


def utcnow() -> datetime:
    """Retourne l'horodatage UTC courant."""
    return datetime.now(timezone.utc)


def ensure_utc(value: datetime) -> datetime:
    """Normalise un horodatage ORM (éventuellement naïf sous SQLite) en UTC."""
    if value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc)


def ensure_utc_optional(value: datetime | None) -> datetime | None:
    """Normalise un horodatage ORM optionnel en UTC."""
    return ensure_utc(value) if value is not None else None


class Base(DeclarativeBase):
    """Base ORM SQLAlchemy partagée pour le schéma et Alembic."""


class UserRecord(Base):
    """Table ORM des comptes utilisateurs."""

    __tablename__ = "users"

    user_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    email: Mapped[str] = mapped_column(String(255), nullable=False, unique=True, index=True)
    username: Mapped[str] = mapped_column(String(64), nullable=False, unique=True, index=True)
    password_hash: Mapped[str] = mapped_column(String(255), nullable=False)
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow)


class StoredFileRecord(Base):
    """Table ORM des fichiers uploadés et générés."""

    __tablename__ = "files"
    __table_args__ = (
        Index("ix_files_user_created", "user_id", "created_at"),
        Index("ix_files_user_type", "user_id", "file_type"),
        Index("ix_files_expires_at", "expires_at"),
    )

    file_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    user_id: Mapped[str] = mapped_column(
        String(64),
        ForeignKey("users.user_id", ondelete="CASCADE"),
        nullable=False,
    )
    original_filename: Mapped[str] = mapped_column(String(255), nullable=False)
    file_type: Mapped[str] = mapped_column(String(32), nullable=False)
    role: Mapped[str] = mapped_column(String(32), nullable=False)
    mime_type: Mapped[str] = mapped_column(String(128), nullable=False)
    storage_path: Mapped[str] = mapped_column(Text, nullable=False)
    size_bytes: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    status: Mapped[str] = mapped_column(String(32), nullable=False)
    source_file_id: Mapped[str | None] = mapped_column(
        String(64),
        ForeignKey("files.file_id", ondelete="SET NULL"),
        nullable=True,
    )
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow)
    expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class FileSpecificationsRecord(Base):
    """Table ORM des spécifications et matrice Web mises en cache pour chaque fichier."""

    __tablename__ = "file_specifications"
    __table_args__ = (
        Index("ix_file_specifications_user_id", "user_id"),
        Index("ix_file_specifications_action", "recommended_action"),
    )

    file_id: Mapped[str] = mapped_column(
        String(64),
        ForeignKey("files.file_id", ondelete="CASCADE"),
        primary_key=True,
    )
    user_id: Mapped[str] = mapped_column(
        String(64),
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


class TranscodeJobRecord(Base):
    """Table ORM de la file persistante des jobs de normalisation."""

    __tablename__ = "jobs"
    __table_args__ = (
        Index("ix_jobs_status_created", "status", "created_at"),
        Index("ix_jobs_user_created", "user_id", "created_at"),
        Index("ix_jobs_source_file_id", "source_file_id"),
    )

    job_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    user_id: Mapped[str] = mapped_column(
        String(64),
        ForeignKey("users.user_id", ondelete="CASCADE"),
        nullable=False,
    )
    source_file_id: Mapped[str | None] = mapped_column(
        String(64),
        ForeignKey("files.file_id", ondelete="SET NULL"),
        nullable=True,
    )
    output_file_id: Mapped[str | None] = mapped_column(
        String(64),
        ForeignKey("files.file_id", ondelete="SET NULL"),
        nullable=True,
    )
    source_filename: Mapped[str] = mapped_column(String(255), nullable=False)
    input_path: Mapped[str] = mapped_column(Text, nullable=False)
    output_path: Mapped[str | None] = mapped_column(Text, nullable=True)
    status: Mapped[str] = mapped_column(String(32), nullable=False)
    progress_percent: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)
    progress_label: Mapped[str | None] = mapped_column(String(128), nullable=True)
    action: Mapped[str | None] = mapped_column(String(64), nullable=True)
    preferred_audio_lang: Mapped[str | None] = mapped_column(String(16), nullable=True)
    processing_device: Mapped[str] = mapped_column(String(16), nullable=False, default="cpu")
    ffmpeg_preset: Mapped[str] = mapped_column(String(32), nullable=False, default="veryfast")
    video_crf: Mapped[int] = mapped_column(Integer, nullable=False, default=23)
    segment_minutes: Mapped[int] = mapped_column(Integer, nullable=False, default=5)
    parts_spec: Mapped[str | None] = mapped_column(String(64), nullable=True)
    error_message: Mapped[str | None] = mapped_column(Text, nullable=True)
    input_size_bytes: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    output_size_bytes: Mapped[int | None] = mapped_column(Integer, nullable=True)
    web_score_percent: Mapped[float | None] = mapped_column(Float, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow)
    expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


def _configure_sqlite_connection(dbapi_connection: Any, connection_record: Any) -> None:
    del connection_record
    cursor = dbapi_connection.cursor()
    cursor.execute("PRAGMA journal_mode=WAL;")
    cursor.execute("PRAGMA foreign_keys=ON;")
    cursor.execute("PRAGMA synchronous=NORMAL;")
    cursor.close()


class DatabaseManager:
    """Gère le moteur SQLAlchemy, les sessions et l'exécution des migrations Alembic."""

    def __init__(
        self,
        database_url: str,
        alembic_ini_path: Path | None = None,
    ) -> None:
        self._database_url = database_url
        self._alembic_ini_path = (
            Path(alembic_ini_path)
            if alembic_ini_path is not None
            else self._discover_alembic_ini()
        )
        self._ensure_sqlite_parent_dir()
        self._engine = self._create_engine()
        self._session_factory = sessionmaker(
            bind=self._engine,
            expire_on_commit=False,
            autoflush=False,
        )

    @staticmethod
    def _discover_alembic_ini() -> Path:
        for parent in Path(__file__).resolve().parents:
            candidate = parent / "alembic.ini"
            if candidate.is_file():
                return candidate
        return Path(__file__).resolve().parents[4] / "alembic.ini"

    @property
    def engine(self) -> Engine:
        return self._engine

    @property
    def database_url(self) -> str:
        return self._database_url

    def _ensure_sqlite_parent_dir(self) -> None:
        if self._database_url.startswith("sqlite:///"):
            raw_path = self._database_url.removeprefix("sqlite:///")
            if raw_path and raw_path != ":memory:":
                Path(raw_path).parent.mkdir(parents=True, exist_ok=True)

    def _create_engine(self) -> Engine:
        connect_args: dict[str, Any] = {}
        if self._database_url.startswith("sqlite"):
            connect_args["check_same_thread"] = False
            connect_args["timeout"] = 30.0

        engine = create_engine(
            self._database_url,
            connect_args=connect_args,
            future=True,
        )
        if self._database_url.startswith("sqlite"):
            event.listen(engine, "connect", _configure_sqlite_connection)
        return engine

    def run_migrations(self, target_revision: str = "head") -> None:
        """Applique les migrations Alembic jusqu'à la révision demandée."""
        if not self._alembic_ini_path.is_file():
            raise FileNotFoundError(f"Alembic config not found: {self._alembic_ini_path}")

        alembic_cfg = AlembicConfig(str(self._alembic_ini_path))
        alembic_cfg.set_main_option(
            "script_location",
            str(self._alembic_ini_path.parent / "migrations"),
        )
        alembic_cfg.set_main_option("sqlalchemy.url", self._database_url)
        logger.info("Running Alembic migrations (target=%s)", target_revision)
        command.upgrade(alembic_cfg, target_revision)

    @contextmanager
    def session_scope(self) -> Iterator[Session]:
        """Fournit une session transactionnelle commit/rollback automatique."""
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
        """Ferme le pool de connexions SQLAlchemy (utile à l'arrêt et en tests)."""
        self._engine.dispose()
