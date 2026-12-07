"""Modèles et entités du domaine vidéo."""

from transcodage.domain.exceptions import (
    AuthenticationError,
    AuthorizationError,
    CommandTimeoutError,
    CorruptedMediaError,
    DuplicateUserError,
    InvalidMediaError,
    JobNotFoundError,
    MediaSplitError,
    ResourceLimitError,
    TranscodeError,
)
from transcodage.domain.jobs import JobStatus, TranscodeJob
from transcodage.domain.models import (
    AudioStreamInfo,
    ContainerInfo,
    HealthReport,
    MediaProfile,
    PartSelection,
    SubtitleCategory,
    SubtitleStreamInfo,
    VideoStreamInfo,
)
from transcodage.domain.users import User
from transcodage.domain.video import BaseVideo, SourceVideo, VideoSegment

__all__ = [
    "AudioStreamInfo",
<<<<<<< Updated upstream
=======
    "AudioTransform",
    "AuthenticationError",
    "AuthorizationError",
>>>>>>> Stashed changes
    "BaseVideo",
    "CommandTimeoutError",
    "ContainerInfo",
    "CorruptedMediaError",
    "DuplicateUserError",
    "HealthReport",
    "InvalidMediaError",
    "JobNotFoundError",
    "JobStatus",
    "MediaProfile",
    "MediaSplitError",
    "PartSelection",
    "ResourceLimitError",
    "SourceVideo",
    "SubtitleCategory",
    "SubtitleStreamInfo",
    "TranscodeError",
    "TranscodeJob",
    "User",
    "VideoSegment",
    "VideoStreamInfo",
]
