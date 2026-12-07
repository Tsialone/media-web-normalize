"""Modèles et entités du domaine vidéo."""

from transcodage.domain.exceptions import (
    CommandTimeoutError,
    CorruptedMediaError,
    InvalidMediaError,
    MediaSplitError,
    ResourceLimitError,
    TranscodeError,
)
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
from transcodage.domain.video import BaseVideo, SourceVideo, VideoSegment

__all__ = [
    "AudioStreamInfo",
    "BaseVideo",
    "CommandTimeoutError",
    "ContainerInfo",
    "CorruptedMediaError",
    "HealthReport",
    "InvalidMediaError",
    "MediaProfile",
    "MediaSplitError",
    "PartSelection",
    "ResourceLimitError",
    "SourceVideo",
    "SubtitleCategory",
    "SubtitleStreamInfo",
    "TranscodeError",
    "VideoSegment",
    "VideoStreamInfo",
]
