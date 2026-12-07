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
    "AudioTransform",
    "AuthenticationError",
    "AuthorizationError",
    "BaseVideo",
    "CommandTimeoutError",
    "CompatibilityLevel",
    "CompatibilityMatrixReport",
    "ContainerInfo",
    "CorruptedMediaError",
    "DuplicateUserError",
    "HealthReport",
    "InvalidMediaError",
    "JobNotFoundError",
    "JobStatus",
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
    "TranscodeJob",
    "User",
    "VideoSegment",
    "VideoStreamInfo",
    "VideoTransform",
    "WebCompatibilityEvaluator",
]
