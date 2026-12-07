from __future__ import annotations

from pydantic import BaseModel, ConfigDict

from transcodage.domain.media import (
    AudioStreamInfo,
    CompatibilityMatrixReport,
    ContainerInfo,
    HealthReport,
    MediaProfile,
    NormalizationPlan,
    RequirementCheck,
    SubtitleStreamInfo,
    VideoStreamInfo,
)
from transcodage.services.media import MediaInspectionOutcome


class HealthReportResponse(BaseModel):
    """Résultat du contrôle santé FFmpeg/FFprobe."""

    model_config = ConfigDict(from_attributes=True)

    is_healthy: bool
    has_video_stream: bool
    decode_errors_count: int = 0
    errors: list[str] = []
    warnings: list[str] = []

    @classmethod
    def from_domain(cls, report: HealthReport) -> HealthReportResponse:
        return cls.model_validate(report)


class ContainerInfoResponse(BaseModel):
    """Métadonnées du conteneur média."""

    model_config = ConfigDict(from_attributes=True)

    format_name: str
    duration_seconds: float
    size_bytes: int
    bit_rate: int | None = None
    has_faststart: bool | None = None
    has_attached_pic: bool = False
    extra_stream_types: list[str] = []
    has_sensitive_metadata: bool = False


class VideoStreamResponse(BaseModel):
    """Caractéristiques extraites du flux vidéo principal."""

    model_config = ConfigDict(from_attributes=True)

    index: int
    codec_name: str
    width: int
    height: int
    fps: float
    is_vfr: bool
    is_portrait: bool
    pix_fmt: str | None = None
    bit_depth: int = 8
    has_alpha: bool = False
    rotation: int = 0
    sample_aspect_ratio: str | None = None
    display_aspect_ratio: str | None = None
    profile: str | None = None
    level: int | None = None
    bit_rate: int | None = None
    color_space: str | None = None
    color_transfer: str | None = None
    color_primaries: str | None = None
    color_range: str | None = None
    is_hdr: bool = False


class AudioStreamResponse(BaseModel):
    """Caractéristiques d'une piste audio."""

    model_config = ConfigDict(from_attributes=True)

    index: int
    codec_name: str
    sample_rate: int | None = None
    channels: int | None = None
    channel_layout: str | None = None
    bit_rate: int | None = None
    language: str | None = None
    is_default: bool = False
    is_forced: bool = False
    is_commentary: bool = False


class SubtitleStreamResponse(BaseModel):
    """Caractéristiques d'une piste de sous-titres."""

    model_config = ConfigDict(from_attributes=True)

    index: int
    codec_name: str
    category: str
    language: str | None = None
    is_default: bool = False
    is_forced: bool = False


class MediaProfileResponse(BaseModel):
    """Fiche technique complète extraite d'une vidéo saine."""

    container: ContainerInfoResponse
    video: VideoStreamResponse
    audio_streams: list[AudioStreamResponse]
    subtitle_streams: list[SubtitleStreamResponse]
    is_muted: bool

    @classmethod
    def from_domain(cls, profile: MediaProfile) -> MediaProfileResponse:
        return cls(
            container=ContainerInfoResponse.model_validate(profile.container),
            video=VideoStreamResponse.model_validate(profile.video),
            audio_streams=[
                AudioStreamResponse.model_validate(stream) for stream in profile.audio_streams
            ],
            subtitle_streams=[
                SubtitleStreamResponse(
                    index=sub.index,
                    codec_name=sub.codec_name,
                    category=sub.category.value,
                    language=sub.language,
                    is_default=sub.is_default,
                    is_forced=sub.is_forced,
                )
                for sub in profile.subtitle_streams
            ],
            is_muted=profile.is_muted,
        )


class RequirementCheckResponse(BaseModel):
    """Case évaluée dans la matrice de compatibilité Web."""

    key: str
    label: str
    category: str
    status: str
    severity: str
    actual_value: str
    expected_value: str
    reason: str = ""

    @classmethod
    def from_domain(cls, check: RequirementCheck) -> RequirementCheckResponse:
        return cls(
            key=check.key,
            label=check.label,
            category=check.category,
            status=check.status.value,
            severity=check.severity.value,
            actual_value=check.actual_value,
            expected_value=check.expected_value,
            reason=check.reason,
        )


class CompatibilityMatrixResponse(BaseModel):
    """Matrice complète de compatibilité Web (score + cases PASS/WARN/FAIL)."""

    level: str
    score_percent: float
    required_passed: bool
    total_count: int
    passed_count: int
    warn_count: int
    failed_count: int
    checks: list[RequirementCheckResponse]

    @classmethod
    def from_domain(cls, matrix: CompatibilityMatrixReport) -> CompatibilityMatrixResponse:
        return cls(
            level=matrix.compatibility_level.value,
            score_percent=matrix.score_percent,
            required_passed=matrix.required_passed,
            total_count=matrix.total_count,
            passed_count=matrix.passed_count,
            warn_count=matrix.warn_count,
            failed_count=matrix.failed_count,
            checks=[RequirementCheckResponse.from_domain(c) for c in matrix.checks],
        )


class NormalizationPlanResponse(BaseModel):
    """Plan de normalisation recommandé par le moteur de décision."""

    action: str
    reasons: list[str]
    selected_video_index: int | None = None
    selected_audio_index: int | None = None
    selected_audio_language: str | None = None
    video_transforms: list[str]
    audio_transforms: list[str]
    strip_metadata: bool
    drop_extra_streams: bool
    drop_subtitles: bool
    apply_faststart: bool

    @classmethod
    def from_domain(cls, plan: NormalizationPlan) -> NormalizationPlanResponse:
        return cls(
            action=plan.action.value,
            reasons=list(plan.reasons),
            selected_video_index=plan.selected_video_index,
            selected_audio_index=plan.selected_audio_index,
            selected_audio_language=plan.selected_audio_language,
            video_transforms=[t.value for t in plan.video_transforms],
            audio_transforms=[t.value for t in plan.audio_transforms],
            strip_metadata=plan.strip_metadata,
            drop_extra_streams=plan.drop_extra_streams,
            drop_subtitles=plan.drop_subtitles,
            apply_faststart=plan.apply_faststart,
        )


class MediaInspectionResponse(BaseModel):
    """Réponse complète : santé, profil technique, matrice Web et décision."""

    source_filename: str
    target_kind: str
    health: HealthReportResponse
    profile: MediaProfileResponse | None = None
    compatibility_matrix: CompatibilityMatrixResponse | None = None
    normalization_plan: NormalizationPlanResponse

    @classmethod
    def from_outcome(cls, outcome: MediaInspectionOutcome) -> MediaInspectionResponse:
        return cls(
            source_filename=outcome.source_filename,
            target_kind=outcome.target_kind,
            health=HealthReportResponse.from_domain(outcome.health),
            profile=(
                MediaProfileResponse.from_domain(outcome.profile)
                if outcome.profile is not None
                else None
            ),
            compatibility_matrix=(
                CompatibilityMatrixResponse.from_domain(outcome.compatibility)
                if outcome.compatibility is not None
                else None
            ),
            normalization_plan=NormalizationPlanResponse.from_domain(outcome.plan),
        )
