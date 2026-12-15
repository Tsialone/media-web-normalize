"""Contrats et exceptions transverses du domaine."""

from transcodage.domain.common.exceptions import (
    CommandTimeoutError,
    CorruptedMediaError,
    InvalidMediaError,
    MediaSplitError,
    ResourceLimitError,
    TranscodeError,
)

__all__ = [
    "CommandTimeoutError",
    "CorruptedMediaError",
    "InvalidMediaError",
    "MediaSplitError",
    "ResourceLimitError",
    "TranscodeError",
]
