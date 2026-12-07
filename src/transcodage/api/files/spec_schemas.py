from __future__ import annotations

from datetime import datetime

from pydantic import BaseModel

from transcodage.domain.files import FileRole, FileType
from transcodage.domain.media import (
    AudioStreamInfo,
    CompatibilityLevel,
    CompatibilityMatrixReport,
    ContainerInfo,
    HealthReport,
    MediaProfile,
    NormalizationAction,
    NormalizationPlan,
    RequirementCheck,
    RequirementSeverity,
    RequirementStatus,
    SubtitleCategory,
    SubtitleStreamInfo,
    VideoStreamInfo,
)
from transcodage.services.files import FileSpecificationsResult


class HealthReportResponse(BaseModel):
    """Résultat du contrôle santé FFmpeg (`check_health`)."""

    is_healthy: bool
    has_video_stream: bool
    decode_errors_count: int
    errors: list[str]
    warnings: list[str]

    @classmethod
    def from_domain(cls, report: HealthReport) -> HealthReportResponse:
        return cls(
            is_healthy=report.is_healthy,
            has_video_stream=report.has_video_stream,
            decode_errors_count=report.decode_errors_count,
            errors=list(report.errors),
            warnings=list(report.warnings),
        )


class ContainerInfoResponse(BaseModel):
    """Caractéristiques du conteneur média."""

    format_name: str
    duration_seconds: float
    size_bytes: int
    bit_rate: int | None = None
    has_faststart: bool | None = None
    has_attached_pic: bool
    extra_stream_types: list[str]
    has_sensitive_metadata: bool

    @classmethod
    def from_domain(cls, container: ContainerInfo) -> ContainerInfoResponse:
        return cls(
            format_name=container.format_name,
            duration_seconds=container.duration_seconds,
            size_bytes=container.size_bytes,
            bit_rate=container.bit_rate,
            has_faststart=container.has_faststart,
            has_attached_pic=container.has_attached_pic,
            extra_stream_types=list(container.extra_stream_types),
            has_sensitive_metadata=container.has_sensitive_metadata,
        )


class VideoStreamResponse(BaseModel):
    """Caractéristiques du flux vidéo principal."""

    index: int
    codec_name: str
    width: int
    height: int
    fps: float
    is_vfr: bool
    pix_fmt: str | None = None
    bit_depth: int
    has_alpha: bool
    rotation: int
    sample_aspect_ratio: str | None = None
    display_aspect_ratio: str | None = None
    profile: str | None = None
    level: int | None = None
    bit_rate: int | None = None
    color_space: str | None = None
    color_transfer: str | None = None
    color_primaries: str | None = None
    color_range: str | None = None
    is_hdr: bool
    is_portrait: bool

    @classmethod
    def from_domain(cls, video: VideoStreamInfo) -> VideoStreamResponse:
        return cls(
            index=video.index,
            codec_name=video.codec_name,
            width=video.width,
            height=video.height,
            fps=video.fps,
            is_vfr=video.is_vfr,
            pix_fmt=video.pix_fmt,
            bit_depth=video.bit_depth,
            has_alpha=video.has_alpha,
            rotation=video.rotation,
            sample_aspect_ratio=video.sample_aspect_ratio,
            display_aspect_ratio=video.display_aspect_ratio,
            profile=video.profile,
            level=video.level,
            bit_rate=video.bit_rate,
            color_space=video.color_space,
            color_transfer=video.color_transfer,
            color_primaries=video.color_primaries,
            color_range=video.color_range,
            is_hdr=video.is_hdr,
            is_portrait=video.is_portrait,
        )


class AudioStreamResponse(BaseModel):
    """Caractéristiques d'une piste audio."""

    index: int
    codec_name: str
    sample_rate: int | None = None
    channels: int | None = None
    channel_layout: str | None = None
    bit_rate: int | None = None
    language: str | None = None
    is_default: bool
    is_forced: bool
    is_commentary: bool

    @classmethod
    def from_domain(cls, stream: AudioStreamInfo) -> AudioStreamResponse:
        return cls(
            index=stream.index,
            codec_name=stream.codec_name,
            sample_rate=stream.sample_rate,
            channels=stream.channels,
            channel_layout=stream.channel_layout,
            bit_rate=stream.bit_rate,
            language=stream.language,
            is_default=stream.is_default,
            is_forced=stream.is_forced,
            is_commentary=stream.is_commentary,
        )


class SubtitleStreamResponse(BaseModel):
    """Caractéristiques d'une piste de sous-titres."""

    index: int
    codec_name: str
    category: SubtitleCategory
    language: str | None = None
    is_default: bool
    is_forced: bool

    @classmethod
    def from_domain(cls, stream: SubtitleStreamInfo) -> SubtitleStreamResponse:
        return cls(
            index=stream.index,
            codec_name=stream.codec_name,
            category=stream.category,
            language=stream.language,
            is_default=stream.is_default,
            is_forced=stream.is_forced,
        )


class MediaProfileResponse(BaseModel):
    """Profil technique extrait par `ffprobe`."""

    container: ContainerInfoResponse
    video: VideoStreamResponse
    audio_streams: list[AudioStreamResponse]
    subtitle_streams: list[SubtitleStreamResponse]
    is_muted: bool

    @classmethod
    def from_domain(cls, profile: MediaProfile) -> MediaProfileResponse:
        return cls(
            container=ContainerInfoResponse.from_domain(profile.container),
            video=VideoStreamResponse.from_domain(profile.video),
            audio_streams=[AudioStreamResponse.from_domain(s) for s in profile.audio_streams],
            subtitle_streams=[
                SubtitleStreamResponse.from_domain(s) for s in profile.subtitle_streams
            ],
            is_muted=profile.is_muted,
        )


class RequirementCheckResponse(BaseModel):
    """Résultat unitaire d'une case de la matrice de compatibilité Web."""

    key: str
    label: str
    category: str
    status: RequirementStatus
    severity: RequirementSeverity
    actual_value: str
    expected_value: str
    reason: str

    @classmethod
    def from_domain(cls, check: RequirementCheck) -> RequirementCheckResponse:
        return cls(
            key=check.key,
            label=check.label,
            category=check.category,
            status=check.status,
            severity=check.severity,
            actual_value=check.actual_value,
            expected_value=check.expected_value,
            reason=check.reason,
        )


class CompatibilityMatrixResponse(BaseModel):
    """Bilan complet de la matrice de compatibilité Web."""

    compatibility_level: CompatibilityLevel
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
            compatibility_level=matrix.compatibility_level,
            score_percent=matrix.score_percent,
            required_passed=matrix.required_passed,
            total_count=matrix.total_count,
            passed_count=matrix.passed_count,
            warn_count=matrix.warn_count,
            failed_count=matrix.failed_count,
            checks=[RequirementCheckResponse.from_domain(c) for c in matrix.checks],
        )


class NormalizationPlanResponse(BaseModel):
    """Décision déterministe et transformations prévues pour normaliser la vidéo."""

    action: NormalizationAction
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
            action=plan.action,
            reasons=list(plan.reasons),
            selected_video_index=plan.selected_video_index,
            selected_audio_index=plan.selected_audio_index,
            selected_audio_language=plan.selected_audio_language,
            video_transforms=[item.value for item in plan.video_transforms],
            audio_transforms=[item.value for item in plan.audio_transforms],
            strip_metadata=plan.strip_metadata,
            drop_extra_streams=plan.drop_extra_streams,
            drop_subtitles=plan.drop_subtitles,
            apply_faststart=plan.apply_faststart,
        )


class FileSpecificationsResponse(BaseModel):
    """Spécifications complètes d'un fichier vidéo (santé, profil, matrice Web, décision)."""

    file_id: str
    filename: str
    type: FileType
    role: FileRole
    cached: bool
    preferred_audio_lang: str | None = None
    health_check_mode: str
    computed_at: datetime | None = None
    updated_at: datetime | None = None
    health: HealthReportResponse
    profile: MediaProfileResponse | None = None
    compatibility_matrix: CompatibilityMatrixResponse | None = None
    normalization_plan: NormalizationPlanResponse

    @classmethod
    def from_result(cls, result: FileSpecificationsResult) -> FileSpecificationsResponse:
        specs = result.specifications
        return cls(
            file_id=specs.file_id,
            filename=result.file.original_filename,
            type=result.file.file_type,
            role=result.file.role,
            cached=result.cached,
            preferred_audio_lang=specs.preferred_audio_lang,
            health_check_mode=specs.health_check_mode,
            computed_at=specs.computed_at,
            updated_at=specs.updated_at,
            health=HealthReportResponse.from_domain(specs.health),
            profile=(
                MediaProfileResponse.from_domain(specs.profile)
                if specs.profile is not None
                else None
            ),
            compatibility_matrix=(
                CompatibilityMatrixResponse.from_domain(specs.compatibility)
                if specs.compatibility is not None
                else None
            ),
            normalization_plan=NormalizationPlanResponse.from_domain(specs.plan),
        )
