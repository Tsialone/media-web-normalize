from __future__ import annotations

from dataclasses import dataclass
from enum import Enum
import logging
from pathlib import Path

from transcodage.config.settings import WebCompatibilityCriteria
from transcodage.domain.media.compatibility import (
    CompatibilityMatrixReport,
    RequirementCheck,
    WebCompatibilityEvaluator,
)
from transcodage.domain.media.models import HealthReport, MediaProfile

logger = logging.getLogger(__name__)

_VIDEO_TRANSCODE_FAIL_KEYS = frozenset({
    "video.codec",
    "video.pix_fmt",
    "video.bit_depth",
    "video.alpha",
    "video.hdr",
    "video.resolution",
    "video.even_dimensions",
    "video.rotation",
    "video.sar",
    "video.fps",
    "video.cfr",
})
_AUDIO_TRANSCODE_FAIL_KEYS = frozenset({
    "audio.codec",
    "audio.sample_rate",
    "audio.channels",
})
_REMUX_KEYS = frozenset({
    "container.format",
    "container.faststart",
    "container.metadata",
    "container.extra_streams",
    "audio.single_track",
    "subtitles.embedded",
})


class NormalizationAction(str, Enum):
    """Décision globale prise pour normaliser un média vers MP4 Web."""

    REJECT = "reject"
    COPY_AS_IS = "copy_as_is"
    REMUX = "remux"
    TRANSCODE_AUDIO = "transcode_audio"
    TRANSCODE_VIDEO = "transcode_video"
    TRANSCODE_FULL = "transcode_full"


class VideoTransform(str, Enum):
    """Transformations vidéo activées lors d'un ré-encodage."""

    AUTOROTATE = "autorotate"
    HDR_TONEMAP_TO_SDR = "hdr_tonemap_to_sdr"
    ALPHA_COMPOSITE = "alpha_composite"
    DOWNSCALE_1080P = "downscale_1080p"
    EVEN_DIMENSIONS = "even_dimensions"
    SQUARE_SAR = "square_sar"
    CFR_CAP_30FPS = "cfr_cap_30fps"
    BITRATE_CAP = "bitrate_cap"
    YUV420P_BT709 = "yuv420p_bt709"


class AudioTransform(str, Enum):
    """Transformations audio activées lors du traitement."""

    MUTE_AN = "mute_an"
    COPY_STREAM = "copy_stream"
    AAC_ENCODE = "aac_encode"
    DOWNMIX_STEREO = "downmix_stereo"
    RESAMPLE_48K = "resample_48k"


@dataclass(frozen=True)
class NormalizationPlan:
    """Plan de normalisation déterministe déduit de la santé et de la matrice Web."""

    action: NormalizationAction
    reasons: tuple[str, ...]
    selected_video_index: int | None = None
    selected_audio_index: int | None = None
    selected_audio_language: str | None = None
    video_transforms: tuple[VideoTransform, ...] = ()
    audio_transforms: tuple[AudioTransform, ...] = ()
    strip_metadata: bool = False
    drop_extra_streams: bool = False
    drop_subtitles: bool = False
    apply_faststart: bool = False

    @property
    def requires_video_encode(self) -> bool:
        return self.action in {
            NormalizationAction.TRANSCODE_VIDEO,
            NormalizationAction.TRANSCODE_FULL,
        }

    @property
    def requires_audio_encode(self) -> bool:
        return self.action in {
            NormalizationAction.TRANSCODE_AUDIO,
            NormalizationAction.TRANSCODE_FULL,
        }

    @property
    def requires_processing(self) -> bool:
        return self.action not in {
            NormalizationAction.COPY_AS_IS,
            NormalizationAction.REJECT,
        }


@dataclass(frozen=True)
class NormalizationResult:
    """Résultat complet d'un traitement de normalisation vers MP4 Web."""

    source_path: Path
    output_path: Path
    action: NormalizationAction
    plan: NormalizationPlan
    input_size_bytes: int
    output_size_bytes: int
    output_health: HealthReport
    output_compatibility: CompatibilityMatrixReport
    elapsed_seconds: float

    @property
    def compression_ratio_percent(self) -> float:
        """Pourcentage de réduction de taille (positif = fichier plus léger)."""
        if self.input_size_bytes <= 0:
            return 0.0
        return round((1.0 - (self.output_size_bytes / self.input_size_bytes)) * 100.0, 1)


class NormalizationPlanner:
    """Calcule le plan optimal (remux vs transcodage ciblé) sous ressources limitées."""

    def __init__(
        self,
        criteria: WebCompatibilityCriteria,
        preferred_audio_lang: str | None = None,
    ) -> None:
        self._criteria = criteria
        self._preferred_audio_lang = (
            preferred_audio_lang.strip().lower() if preferred_audio_lang else None
        )

    @staticmethod
    def _format_check_reason(check: RequirementCheck) -> str:
        return (
            f"[{check.status.value.upper()}] {check.label}: "
            f"{check.actual_value} (attendu: {check.expected_value})"
        )

    def plan(
        self,
        health: HealthReport,
        profile: MediaProfile | None,
        matrix: CompatibilityMatrixReport | None,
    ) -> NormalizationPlan:
        """Élabore un NormalizationPlan traçable à partir des analyses du Sprint 1 et 2-1."""
        if not health.is_healthy or profile is None or matrix is None:
            reasons = health.errors if health.errors else ("Média non sain ou profil manquant",)
            plan = NormalizationPlan(
                action=NormalizationAction.REJECT,
                reasons=reasons,
            )
            logger.warning("Decision=REJECT: reasons=%s", list(plan.reasons))
            return plan

        fail_keys = {c.key for c in matrix.failed_checks}
        warn_keys = {c.key for c in matrix.warning_checks}

        selected_audio = WebCompatibilityEvaluator.select_audio_stream(
            profile.audio_streams,
            self._preferred_audio_lang,
        )
        if selected_audio is None and "audio.presence" in fail_keys:
            reasons = tuple(self._format_check_reason(c) for c in matrix.failed_checks)
            plan = NormalizationPlan(action=NormalizationAction.REJECT, reasons=reasons)
            logger.warning("Decision=REJECT (audio required): reasons=%s", list(plan.reasons))
            return plan

        needs_video_encode = (
            bool(fail_keys & _VIDEO_TRANSCODE_FAIL_KEYS)
            or ("video.bitrate" in warn_keys)
            or (profile.video.color_range == "pc")
        )
        needs_audio_encode = bool(fail_keys & _AUDIO_TRANSCODE_FAIL_KEYS)
        needs_remux = bool((fail_keys | warn_keys) & _REMUX_KEYS)

        if needs_video_encode and needs_audio_encode:
            action = NormalizationAction.TRANSCODE_FULL
        elif needs_video_encode:
            action = NormalizationAction.TRANSCODE_VIDEO
        elif needs_audio_encode:
            action = NormalizationAction.TRANSCODE_AUDIO
        elif needs_remux:
            action = NormalizationAction.REMUX
        else:
            action = NormalizationAction.COPY_AS_IS

        video_transforms = (
            self._build_video_transforms(fail_keys, warn_keys, profile)
            if needs_video_encode
            else ()
        )
        audio_transforms = self._build_audio_transforms(
            selected_audio=selected_audio,
            needs_audio_encode=needs_audio_encode,
        )

        non_passing = [*matrix.failed_checks, *matrix.warning_checks]
        reasons = (
            tuple(self._format_check_reason(c) for c in non_passing)
            if action != NormalizationAction.COPY_AS_IS
            else ("100% conforme aux critères de compatibilité Web",)
        )

        is_modifying = action != NormalizationAction.COPY_AS_IS
        plan = NormalizationPlan(
            action=action,
            reasons=reasons,
            selected_video_index=profile.video.index,
            selected_audio_index=selected_audio.index if selected_audio is not None else None,
            selected_audio_language=selected_audio.language if selected_audio is not None else None,
            video_transforms=video_transforms,
            audio_transforms=audio_transforms,
            strip_metadata=is_modifying and self._criteria.reject_sensitive_metadata,
            drop_extra_streams=is_modifying and len(profile.container.extra_stream_types) > 0,
            drop_subtitles=is_modifying
            and (not self._criteria.allow_embedded_subtitles)
            and len(profile.subtitle_streams) > 0,
            apply_faststart=is_modifying and self._criteria.require_faststart,
        )
        logger.info(
            "Decision=%s video_transforms=%s audio_transforms=%s audio_idx=%s",
            plan.action.value,
            [t.value for t in plan.video_transforms],
            [t.value for t in plan.audio_transforms],
            plan.selected_audio_index,
        )
        return plan

    @staticmethod
    def _build_video_transforms(
        fail_keys: set[str],
        warn_keys: set[str],
        profile: MediaProfile,
    ) -> tuple[VideoTransform, ...]:
        transforms: list[VideoTransform] = []
        if "video.rotation" in fail_keys:
            transforms.append(VideoTransform.AUTOROTATE)
        if "video.hdr" in fail_keys:
            transforms.append(VideoTransform.HDR_TONEMAP_TO_SDR)
        if "video.alpha" in fail_keys:
            transforms.append(VideoTransform.ALPHA_COMPOSITE)
        if "video.resolution" in fail_keys:
            transforms.append(VideoTransform.DOWNSCALE_1080P)
        if "video.even_dimensions" in fail_keys:
            transforms.append(VideoTransform.EVEN_DIMENSIONS)
        if "video.sar" in fail_keys:
            transforms.append(VideoTransform.SQUARE_SAR)
        if "video.fps" in fail_keys or "video.cfr" in fail_keys:
            transforms.append(VideoTransform.CFR_CAP_30FPS)
        if "video.bitrate" in warn_keys:
            transforms.append(VideoTransform.BITRATE_CAP)
        if profile.video.color_range == "pc" or transforms or fail_keys & _VIDEO_TRANSCODE_FAIL_KEYS:
            transforms.append(VideoTransform.YUV420P_BT709)
        return tuple(transforms)

    def _build_audio_transforms(
        self,
        *,
        selected_audio,
        needs_audio_encode: bool,
    ) -> tuple[AudioTransform, ...]:
        if selected_audio is None:
            return (AudioTransform.MUTE_AN,)
        if not needs_audio_encode:
            return (AudioTransform.COPY_STREAM,)

        transforms = [AudioTransform.AAC_ENCODE]
        if selected_audio.channels is None or selected_audio.channels > self._criteria.max_channels:
            transforms.append(AudioTransform.DOWNMIX_STEREO)
        if (
            selected_audio.sample_rate is None
            or selected_audio.sample_rate not in self._criteria.allowed_sample_rates
        ):
            transforms.append(AudioTransform.RESAMPLE_48K)
        return tuple(transforms)
