"""Contrats et exceptions transverses du domaine."""

from transcodage.domain.common.exceptions import (
    AuthenticationError,
    AuthorizationError,
    CommandTimeoutError,
    CorruptedMediaError,
    DuplicateUserError,
    FileStateConflictError,
    InvalidMediaError,
    JobNotFoundError,
    JobStateConflictError,
    MediaSplitError,
    ResourceLimitError,
    StoredFileNotFoundError,
    TranscodeError,
)
from transcodage.domain.common.pagination import PaginatedResult
from transcodage.domain.common.storage_port import StorageBackend

__all__ = [
    "AuthenticationError",
    "AuthorizationError",
    "CommandTimeoutError",
    "CorruptedMediaError",
    "DuplicateUserError",
    "FileStateConflictError",
    "InvalidMediaError",
    "JobNotFoundError",
    "JobStateConflictError",
    "MediaSplitError",
    "PaginatedResult",
    "ResourceLimitError",
    "StorageBackend",
    "StoredFileNotFoundError",
    "TranscodeError",
]
