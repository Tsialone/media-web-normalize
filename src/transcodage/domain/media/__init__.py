"""Domaine métier de l'analyse, compatibilité et normalisation vidéo."""

from transcodage.domain.media.compatibility import (
    CompatibilityLevel,
    CompatibilityMatrixReport,
    RequirementCheck,
    RequirementSeverity,
    RequirementStatus,
    WebCompatibilityEvaluator,
)
from transcodage.domain.media.decision import (
    AudioTransform,
    NormalizationAction,
    NormalizationPlan,
    NormalizationPlanner,
    NormalizationResult,
    VideoTransform,
)
from transcodage.domain.media.models import (
    AudioStreamInfo,
    ContainerInfo,
    HealthReport,
    MediaProfile,
    PartSelection,
    SubtitleCategory,
    SubtitleStreamInfo,
    VideoStreamInfo,
)
from transcodage.domain.media.video import BaseVideo, SourceVideo, VideoSegment

__all__ = [
    "AudioStreamInfo",
    "AudioTransform",
    "BaseVideo",
    "CompatibilityLevel",
    "CompatibilityMatrixReport",
    "ContainerInfo",
    "HealthReport",
    "MediaProfile",
    "NormalizationAction",
    "NormalizationPlan",
    "NormalizationPlanner",
    "NormalizationResult",
    "PartSelection",
    "RequirementCheck",
    "RequirementSeverity",
    "RequirementStatus",
    "SourceVideo",
    "SubtitleCategory",
    "SubtitleStreamInfo",
    "VideoSegment",
    "VideoStreamInfo",
    "VideoTransform",
    "WebCompatibilityEvaluator",
]
