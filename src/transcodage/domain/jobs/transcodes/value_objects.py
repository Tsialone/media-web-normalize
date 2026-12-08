from __future__ import annotations

from dataclasses import dataclass

from transcodage.domain.common.exceptions import InvalidMediaError
from transcodage.domain.media.models import PartSelection

_ALLOWED_DEVICES = frozenset({"cpu", "gpu", "auto"})


@dataclass(frozen=True)
class JobParameters:
    """Value Object validant les options métier d'un job de normalisation."""

    preferred_audio_lang: str | None = None
    processing_device: str = "cpu"
    ffmpeg_preset: str = "veryfast"
    video_crf: int = 23
    segment_minutes: int = 5
    parts_spec: str | None = None

    def __post_init__(self) -> None:
        normalized_device = self.processing_device.strip().lower()
        if normalized_device not in _ALLOWED_DEVICES:
            raise InvalidMediaError(
                f"Unsupported device '{self.processing_device}' (expected cpu, gpu, or auto)"
            )
        if not 0 <= self.video_crf <= 51:
            raise InvalidMediaError("video_crf must be between 0 and 51")
        if self.segment_minutes <= 0:
            raise InvalidMediaError("segment_minutes must be strictly positive")

        normalized_lang = (
            self.preferred_audio_lang.strip().lower()
            if self.preferred_audio_lang and self.preferred_audio_lang.strip()
            else None
        )
        normalized_preset = self.ffmpeg_preset.strip() or "veryfast"
        normalized_parts = self.parts_spec.strip() if self.parts_spec and self.parts_spec.strip() else None
        if normalized_parts is not None:
            try:
                PartSelection.parse(normalized_parts)
            except ValueError as exc:
                raise InvalidMediaError(str(exc)) from exc

        object.__setattr__(self, "preferred_audio_lang", normalized_lang)
        object.__setattr__(self, "processing_device", normalized_device)
        object.__setattr__(self, "ffmpeg_preset", normalized_preset)
        object.__setattr__(self, "parts_spec", normalized_parts)
