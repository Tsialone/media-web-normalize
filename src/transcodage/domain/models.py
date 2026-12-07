from __future__ import annotations

from dataclasses import dataclass
from enum import Enum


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
