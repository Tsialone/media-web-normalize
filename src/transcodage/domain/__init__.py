"""Modèles et entités du domaine vidéo."""

from transcodage.domain.compatibility import (
    CompatibilityLevel,
    CompatibilityMatrixReport,
    RequirementCheck,
    RequirementSeverity,
    RequirementStatus,
    WebCompatibilityEvaluator,
)
from transcodage.domain.decision import (
    AudioTransform,
    NormalizationAction,
    NormalizationPlan,
    NormalizationPlanner,
    NormalizationResult,
    VideoTransform,
)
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
    "AudioTransform",
    "BaseVideo",
    "CommandTimeoutError",
    "CompatibilityLevel",
    "CompatibilityMatrixReport",
    "ContainerInfo",
    "CorruptedMediaError",
    "HealthReport",
    "InvalidMediaError",
    "MediaProfile",
    "MediaSplitError",
    "NormalizationAction",
    "NormalizationPlan",
    "NormalizationPlanner",
    "NormalizationResult",
    "PartSelection",
    "RequirementCheck",
    "RequirementSeverity",
    "RequirementStatus",
    "ResourceLimitError",
    "SourceVideo",
    "SubtitleCategory",
    "SubtitleStreamInfo",
    "TranscodeError",
    "VideoSegment",
    "VideoStreamInfo",
    "VideoTransform",
    "WebCompatibilityEvaluator",
]
