"""Adaptateurs de persistance SQLAlchemy et migrations Alembic."""

from transcodage.infrastructure.persistence.database import (
    Base,
    DatabaseManager,
    FileSpecificationsRecord,
    FileStatusHistoryRecord,
    FileTypeRecord,
    JobRecord,
    JobStatusHistoryRecord,
    JobTypeRecord,
    StatusRecord,
    StoredFileRecord,
    TranscodeJobRecord,
    UserRecord,
    ensure_utc,
    ensure_utc_optional,
    utcnow,
)
from transcodage.infrastructure.persistence.file_filters import FileFilter
from transcodage.infrastructure.persistence.file_specs_store import (
    SQLAlchemyFileSpecificationsRepository,
)
from transcodage.infrastructure.persistence.file_store import SQLAlchemyFileRepository
from transcodage.infrastructure.persistence.job_store import SQLAlchemyJobRepository
from transcodage.infrastructure.persistence.status_filters import StatusFilter
from transcodage.infrastructure.persistence.status_store import (
    SQLAlchemyStatusRepository,
    StatusEntry,
)
from transcodage.infrastructure.persistence.user_store import SQLAlchemyUserRepository

__all__ = [
    "Base",
    "DatabaseManager",
    "FileFilter",
    "FileSpecificationsRecord",
    "FileStatusHistoryRecord",
    "FileTypeRecord",
    "JobRecord",
    "JobStatusHistoryRecord",
    "JobTypeRecord",
    "SQLAlchemyFileRepository",
    "SQLAlchemyFileSpecificationsRepository",
    "SQLAlchemyJobRepository",
    "SQLAlchemyStatusRepository",
    "SQLAlchemyUserRepository",
    "StatusEntry",
    "StatusFilter",
    "StatusRecord",
    "StoredFileRecord",
    "TranscodeJobRecord",
    "UserRecord",
    "ensure_utc",
    "ensure_utc_optional",
    "utcnow",
]
