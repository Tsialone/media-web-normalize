from __future__ import annotations

from dataclasses import dataclass
from enum import Enum
import re


class SubtitleCategory(str, Enum):
    """Catégorie technique d'une piste de sous-titres."""

    TEXT = "text"
    BITMAP = "bitmap"
    UNKNOWN = "unknown"


@dataclass(frozen=True)
class HealthReport:
    """Résultat de la vérification d'intégrité et de décodabilité d'une vidéo."""

    is_healthy: bool
    has_video_stream: bool
    decode_errors_count: int = 0
    errors: tuple[str, ...] = ()
    warnings: tuple[str, ...] = ()


@dataclass(frozen=True)
class ContainerInfo:
    """Caractéristiques extraites du conteneur média."""

    format_name: str
    duration_seconds: float
    size_bytes: int
    bit_rate: int | None = None
    has_faststart: bool | None = None
    has_attached_pic: bool = False
    extra_stream_types: tuple[str, ...] = ()
    has_sensitive_metadata: bool = False


@dataclass(frozen=True)
class VideoStreamInfo:
    """Caractéristiques extraites du flux vidéo principal."""

    index: int
    codec_name: str
    width: int
    height: int
    fps: float
    is_vfr: bool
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

    @property
    def is_portrait(self) -> bool:
        """Indique si la vidéo s'affiche en portrait après prise en compte de la rotation."""
        normalized_rotation = abs(self.rotation) % 360
        if normalized_rotation in (90, 270):
            return self.width > self.height
        return self.height > self.width


@dataclass(frozen=True)
class AudioStreamInfo:
    """Caractéristiques extraites d'une piste audio."""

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


@dataclass(frozen=True)
class SubtitleStreamInfo:
    """Caractéristiques extraites d'une piste de sous-titres."""

    index: int
    codec_name: str
    category: SubtitleCategory = SubtitleCategory.UNKNOWN
    language: str | None = None
    is_default: bool = False
    is_forced: bool = False


@dataclass(frozen=True)
class MediaProfile:
    """Fiche technique complète extraite pour la décision de normalisation."""

    container: ContainerInfo
    video: VideoStreamInfo
    audio_streams: tuple[AudioStreamInfo, ...] = ()
    subtitle_streams: tuple[SubtitleStreamInfo, ...] = ()

    @property
    def is_muted(self) -> bool:
        """Retourne True si la vidéo ne contient aucune piste audio."""
        return len(self.audio_streams) == 0


_PART_TOKEN_RANGE_RE = re.compile(r"^(\d*):(\d*)$")


@dataclass(frozen=True)
class PartSelection:
    """Sélection de parties (1-indexées) à conserver lors d'un découpage."""

    raw_spec: str
    ranges: tuple[tuple[int, int | None], ...]

    @classmethod
    def parse(cls, spec: str) -> PartSelection:
        """Parse une syntaxe du type '[1:2]', '1:2', '2:', ':3', '2' ou '1,3'."""
        cleaned = spec.strip()
        if cleaned.startswith("[") and cleaned.endswith("]"):
            cleaned = cleaned[1:-1].strip()
        if not cleaned:
            raise ValueError("Part selection cannot be empty")

        parsed_ranges: list[tuple[int, int | None]] = []
        for token in (part.strip() for part in cleaned.split(",")):
            if not token:
                raise ValueError(f"Invalid empty token in part selection: '{spec}'")

            range_match = _PART_TOKEN_RANGE_RE.match(token)
            if range_match:
                start_raw, end_raw = range_match.groups()
                if not start_raw and not end_raw:
                    raise ValueError(f"Invalid range ':' in part selection: '{spec}'")
                start = int(start_raw) if start_raw else 1
                end = int(end_raw) if end_raw else None
                if start < 1 or (end is not None and end < 1):
                    raise ValueError(f"Part numbers must start at 1: '{spec}'")
                if end is not None and end < start:
                    raise ValueError(f"Invalid descending range '{token}' in '{spec}'")
                parsed_ranges.append((start, end))
                continue

            if token.isdigit():
                part_num = int(token)
                if part_num < 1:
                    raise ValueError(f"Part numbers must start at 1: '{spec}'")
                parsed_ranges.append((part_num, part_num))
                continue

            raise ValueError(f"Invalid part selection token '{token}' in '{spec}'")

        return cls(raw_spec=spec, ranges=tuple(parsed_ranges))

    def select_indices(self, total_parts: int) -> list[int]:
        """Retourne les index 0-basés triés correspondant aux parties sélectionnées."""
        if total_parts <= 0:
            return []

        selected: set[int] = set()
        for start, end in self.ranges:
            effective_end = total_parts if end is None else min(end, total_parts)
            for part_num in range(start, effective_end + 1):
                if 1 <= part_num <= total_parts:
                    selected.add(part_num - 1)
        return sorted(selected)
