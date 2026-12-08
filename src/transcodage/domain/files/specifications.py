from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Any

from transcodage.domain.media import (
    AudioStreamInfo,
    AudioTransform,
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
    VideoTransform,
)


@dataclass(frozen=True)
class FileSpecifications:
    """Spécifications techniques et décision Web persistées pour un fichier vidéo."""

    file_id: str
    user_id: str
    health: HealthReport
    profile: MediaProfile | None
    compatibility: CompatibilityMatrixReport | None
    plan: NormalizationPlan
    preferred_audio_lang: str | None = None
    health_check_mode: str = "sample"
    computed_at: datetime | None = None
    updated_at: datetime | None = None

    @property
    def is_healthy(self) -> bool:
        return self.health.is_healthy

    @property
    def has_video_stream(self) -> bool:
        return self.health.has_video_stream

    @property
    def web_score_percent(self) -> float | None:
        return self.compatibility.score_percent if self.compatibility is not None else None

    @property
    def compatibility_level(self) -> CompatibilityLevel | None:
        return (
            self.compatibility.compatibility_level
            if self.compatibility is not None
            else None
        )

    def matches_request(
        self,
        *,
        preferred_audio_lang: str | None = None,
        full_health_check: bool = False,
    ) -> bool:
        """Indique si le cache stocké satisfait exactement les critères demandés."""
        if full_health_check and self.health_check_mode != "full":
            return False
        if preferred_audio_lang is not None:
            normalized = preferred_audio_lang.strip().lower() or None
            if normalized != self.preferred_audio_lang:
                return False
        return True

    def to_payload_dict(self) -> dict[str, Any]:
        """Sérialise sans perte santé, profil, matrice Web et plan de normalisation."""
        return {
            "health": {
                "is_healthy": self.health.is_healthy,
                "has_video_stream": self.health.has_video_stream,
                "decode_errors_count": self.health.decode_errors_count,
                "errors": list(self.health.errors),
                "warnings": list(self.health.warnings),
            },
            "profile": _serialize_profile(self.profile) if self.profile is not None else None,
            "compatibility_matrix": (
                _serialize_matrix(self.compatibility)
                if self.compatibility is not None
                else None
            ),
            "normalization_plan": {
                "action": self.plan.action.value,
                "reasons": list(self.plan.reasons),
                "selected_video_index": self.plan.selected_video_index,
                "selected_audio_index": self.plan.selected_audio_index,
                "selected_audio_language": self.plan.selected_audio_language,
                "video_transforms": [item.value for item in self.plan.video_transforms],
                "audio_transforms": [item.value for item in self.plan.audio_transforms],
                "strip_metadata": self.plan.strip_metadata,
                "drop_extra_streams": self.plan.drop_extra_streams,
                "drop_subtitles": self.plan.drop_subtitles,
                "apply_faststart": self.plan.apply_faststart,
            },
        }

    @classmethod
    def from_payload_dict(
        cls,
        *,
        file_id: str,
        user_id: str,
        payload: dict[str, Any],
        preferred_audio_lang: str | None,
        health_check_mode: str,
        computed_at: datetime | None,
        updated_at: datetime | None,
    ) -> FileSpecifications:
        """Reconstruit les objets métier typés depuis le JSON persisté en base."""
        raw_health = payload["health"]
        health = HealthReport(
            is_healthy=bool(raw_health["is_healthy"]),
            has_video_stream=bool(raw_health["has_video_stream"]),
            decode_errors_count=int(raw_health.get("decode_errors_count", 0)),
            errors=tuple(str(item) for item in raw_health.get("errors", ())),
            warnings=tuple(str(item) for item in raw_health.get("warnings", ())),
        )
        raw_profile = payload.get("profile")
        profile = _deserialize_profile(raw_profile) if raw_profile is not None else None

        raw_matrix = payload.get("compatibility_matrix")
        matrix = _deserialize_matrix(raw_matrix) if raw_matrix is not None else None

        raw_plan = payload["normalization_plan"]
        plan = NormalizationPlan(
            action=NormalizationAction(raw_plan["action"]),
            reasons=tuple(str(item) for item in raw_plan.get("reasons", ())),
            selected_video_index=raw_plan.get("selected_video_index"),
            selected_audio_index=raw_plan.get("selected_audio_index"),
            selected_audio_language=raw_plan.get("selected_audio_language"),
            video_transforms=tuple(
                VideoTransform(item) for item in raw_plan.get("video_transforms", ())
            ),
            audio_transforms=tuple(
                AudioTransform(item) for item in raw_plan.get("audio_transforms", ())
            ),
            strip_metadata=bool(raw_plan.get("strip_metadata", False)),
            drop_extra_streams=bool(raw_plan.get("drop_extra_streams", False)),
            drop_subtitles=bool(raw_plan.get("drop_subtitles", False)),
            apply_faststart=bool(raw_plan.get("apply_faststart", False)),
        )
        return cls(
            file_id=file_id,
            user_id=user_id,
            health=health,
            profile=profile,
            compatibility=matrix,
            plan=plan,
            preferred_audio_lang=preferred_audio_lang,
            health_check_mode=health_check_mode,
            computed_at=computed_at,
            updated_at=updated_at,
        )


def _serialize_profile(profile: MediaProfile) -> dict[str, Any]:
    return {
        "container": {
            "format_name": profile.container.format_name,
            "duration_seconds": profile.container.duration_seconds,
            "size_bytes": profile.container.size_bytes,
            "bit_rate": profile.container.bit_rate,
            "has_faststart": profile.container.has_faststart,
            "has_attached_pic": profile.container.has_attached_pic,
            "extra_stream_types": list(profile.container.extra_stream_types),
            "has_sensitive_metadata": profile.container.has_sensitive_metadata,
        },
        "video": {
            "index": profile.video.index,
            "codec_name": profile.video.codec_name,
            "width": profile.video.width,
            "height": profile.video.height,
            "fps": profile.video.fps,
            "is_vfr": profile.video.is_vfr,
            "pix_fmt": profile.video.pix_fmt,
            "bit_depth": profile.video.bit_depth,
            "has_alpha": profile.video.has_alpha,
            "rotation": profile.video.rotation,
            "sample_aspect_ratio": profile.video.sample_aspect_ratio,
            "display_aspect_ratio": profile.video.display_aspect_ratio,
            "profile": profile.video.profile,
            "level": profile.video.level,
            "bit_rate": profile.video.bit_rate,
            "color_space": profile.video.color_space,
            "color_transfer": profile.video.color_transfer,
            "color_primaries": profile.video.color_primaries,
            "color_range": profile.video.color_range,
            "is_hdr": profile.video.is_hdr,
        },
        "audio_streams": [
            {
                "index": stream.index,
                "codec_name": stream.codec_name,
                "sample_rate": stream.sample_rate,
                "channels": stream.channels,
                "channel_layout": stream.channel_layout,
                "bit_rate": stream.bit_rate,
                "language": stream.language,
                "is_default": stream.is_default,
                "is_forced": stream.is_forced,
                "is_commentary": stream.is_commentary,
            }
            for stream in profile.audio_streams
        ],
        "subtitle_streams": [
            {
                "index": stream.index,
                "codec_name": stream.codec_name,
                "category": stream.category.value,
                "language": stream.language,
                "is_default": stream.is_default,
                "is_forced": stream.is_forced,
            }
            for stream in profile.subtitle_streams
        ],
    }


def _deserialize_profile(raw: dict[str, Any]) -> MediaProfile:
    raw_c = raw["container"]
    raw_v = raw["video"]
    return MediaProfile(
        container=ContainerInfo(
            format_name=str(raw_c["format_name"]),
            duration_seconds=float(raw_c["duration_seconds"]),
            size_bytes=int(raw_c["size_bytes"]),
            bit_rate=raw_c.get("bit_rate"),
            has_faststart=raw_c.get("has_faststart"),
            has_attached_pic=bool(raw_c.get("has_attached_pic", False)),
            extra_stream_types=tuple(str(x) for x in raw_c.get("extra_stream_types", ())),
            has_sensitive_metadata=bool(raw_c.get("has_sensitive_metadata", False)),
        ),
        video=VideoStreamInfo(
            index=int(raw_v["index"]),
            codec_name=str(raw_v["codec_name"]),
            width=int(raw_v["width"]),
            height=int(raw_v["height"]),
            fps=float(raw_v["fps"]),
            is_vfr=bool(raw_v["is_vfr"]),
            pix_fmt=raw_v.get("pix_fmt"),
            bit_depth=int(raw_v.get("bit_depth", 8)),
            has_alpha=bool(raw_v.get("has_alpha", False)),
            rotation=int(raw_v.get("rotation", 0)),
            sample_aspect_ratio=raw_v.get("sample_aspect_ratio"),
            display_aspect_ratio=raw_v.get("display_aspect_ratio"),
            profile=raw_v.get("profile"),
            level=raw_v.get("level"),
            bit_rate=raw_v.get("bit_rate"),
            color_space=raw_v.get("color_space"),
            color_transfer=raw_v.get("color_transfer"),
            color_primaries=raw_v.get("color_primaries"),
            color_range=raw_v.get("color_range"),
            is_hdr=bool(raw_v.get("is_hdr", False)),
        ),
        audio_streams=tuple(
            AudioStreamInfo(
                index=int(item["index"]),
                codec_name=str(item["codec_name"]),
                sample_rate=item.get("sample_rate"),
                channels=item.get("channels"),
                channel_layout=item.get("channel_layout"),
                bit_rate=item.get("bit_rate"),
                language=item.get("language"),
                is_default=bool(item.get("is_default", False)),
                is_forced=bool(item.get("is_forced", False)),
                is_commentary=bool(item.get("is_commentary", False)),
            )
            for item in raw.get("audio_streams", ())
        ),
        subtitle_streams=tuple(
            SubtitleStreamInfo(
                index=int(item["index"]),
                codec_name=str(item["codec_name"]),
                category=SubtitleCategory(item.get("category", SubtitleCategory.UNKNOWN.value)),
                language=item.get("language"),
                is_default=bool(item.get("is_default", False)),
                is_forced=bool(item.get("is_forced", False)),
            )
            for item in raw.get("subtitle_streams", ())
        ),
    )


def _serialize_matrix(matrix: CompatibilityMatrixReport) -> dict[str, Any]:
    return {
        "checks": [
            {
                "key": check.key,
                "label": check.label,
                "category": check.category,
                "status": check.status.value,
                "severity": check.severity.value,
                "actual_value": check.actual_value,
                "expected_value": check.expected_value,
                "reason": check.reason,
            }
            for check in matrix.checks
        ]
    }


def _deserialize_matrix(raw: dict[str, Any]) -> CompatibilityMatrixReport:
    return CompatibilityMatrixReport(
        checks=tuple(
            RequirementCheck(
                key=str(item["key"]),
                label=str(item["label"]),
                category=str(item["category"]),
                status=RequirementStatus(item["status"]),
                severity=RequirementSeverity(item["severity"]),
                actual_value=str(item["actual_value"]),
                expected_value=str(item["expected_value"]),
                reason=str(item.get("reason", "")),
            )
            for item in raw.get("checks", ())
        )
    )
