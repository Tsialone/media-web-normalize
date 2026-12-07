"""Contrats et exceptions transverses du domaine."""

from transcodage.domain.common.exceptions import (
    AuthenticationError,
    AuthorizationError,
    CommandTimeoutError,
    CorruptedMediaError,
    DuplicateUserError,
    InvalidMediaError,
    JobNotFoundError,
    JobStateConflictError,
    MediaSplitError,
    ResourceLimitError,
    TranscodeError,
)
from transcodage.domain.common.storage_port import StorageBackend

__all__ = [
    "AuthenticationError",
    "AuthorizationError",
    "CommandTimeoutError",
    "CorruptedMediaError",
    "DuplicateUserError",
    "InvalidMediaError",
    "JobNotFoundError",
    "JobStateConflictError",
    "MediaSplitError",
    "ResourceLimitError",
    "StorageBackend",
    "TranscodeError",
]
