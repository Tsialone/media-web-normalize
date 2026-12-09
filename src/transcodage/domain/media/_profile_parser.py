from __future__ import annotations

import math
from pathlib import Path
import struct
from typing import Any

from transcodage.domain.media.models import (
    AudioStreamInfo,
    ContainerInfo,
    MediaProfile,
    SubtitleCategory,
    SubtitleStreamInfo,
    VideoStreamInfo,
)

_MP4_FAMILY_FORMATS = frozenset({"mp4", "mov", "m4a", "3gp", "3g2", "mj2"})
_SENSITIVE_TAG_SUBSTRINGS = (
    "location",
    "gps",
    "iso6709",
    "com.apple.quicktime.make",
    "com.apple.quicktime.model",
    "com.apple.quicktime.location",
    "camera",
    "serial",
    "device",
)
_ALPHA_PIX_FMTS = frozenset({
    "rgba",
    "bgra",
    "argb",
    "abgr",
    "pal8",
    "ya8",
    "ya16le",
    "ya16be",
    "gbrap",
})
_HDR_TRANSFERS = frozenset({"smpte2084", "arib-std-b67", "smpte428"})
_TEXT_SUBTITLE_CODECS = frozenset({
    "subrip",
    "srt",
    "ass",
    "ssa",
    "webvtt",
    "mov_text",
    "text",
    "eia_608",
    "eia_708",
    "ttml",
    "hdmv_text_subtitle",
    "jacosub",
    "microdvd",
    "mpl2",
    "realtext",
    "sami",
    "stl",
    "subviewer",
    "vplayer",
})
_BITMAP_SUBTITLE_CODECS = frozenset({
    "hdmv_pgs_subtitle",
    "pgssub",
    "dvd_subtitle",
    "dvdsub",
    "dvb_subtitle",
    "dvbsub",
    "xsub",
})


class MediaProfileParser:
    """Construit un MediaProfile structuré à partir des données JSON de ffprobe."""

    def __init__(self, file_path: Path) -> None:
        self._file_path = Path(file_path)

    def parse(
        self,
        probe_data: dict[str, Any],
        primary_video_stream: dict[str, Any],
        duration_seconds: float,
        fallback_size_bytes: int,
    ) -> MediaProfile:
        """Transforme le JSON brut ffprobe en MediaProfile typé."""
        format_info = probe_data.get("format") or {}
        streams = probe_data.get("streams") or []

        container = self._parse_container(
            format_info=format_info,
            streams=streams,
            duration_seconds=duration_seconds,
            fallback_size_bytes=fallback_size_bytes,
        )
        video = self._parse_video_stream(primary_video_stream)
        audio_streams = tuple(
            self._parse_audio_stream(stream)
            for stream in streams
            if stream.get("codec_type") == "audio" and stream.get("index") is not None
        )
        subtitle_streams = tuple(
            self._parse_subtitle_stream(stream)
            for stream in streams
            if stream.get("codec_type") == "subtitle" and stream.get("index") is not None
        )

        return MediaProfile(
            container=container,
            video=video,
            audio_streams=audio_streams,
            subtitle_streams=subtitle_streams,
        )

    def _parse_container(
        self,
        format_info: dict[str, Any],
        streams: list[dict[str, Any]],
        duration_seconds: float,
        fallback_size_bytes: int,
    ) -> ContainerInfo:
        format_name = str(format_info.get("format_name") or "")
        size_bytes = self._parse_int(format_info.get("size")) or fallback_size_bytes
        bit_rate = self._parse_int(format_info.get("bit_rate"))

        has_attached_pic = False
        extra_types: set[str] = set()
        for stream in streams:
            codec_type = str(stream.get("codec_type") or "").lower()
            disposition = stream.get("disposition") or {}
            if disposition.get("attached_pic") == 1:
                has_attached_pic = True
                extra_types.add("attached_pic")
                continue
            if codec_type and codec_type not in {"video", "audio", "subtitle"}:
                extra_types.add(codec_type)

        has_faststart: bool | None = None
        format_tokens = {tok.strip().lower() for tok in format_name.split(",") if tok.strip()}
        if format_tokens & _MP4_FAMILY_FORMATS:
            has_faststart = self._detect_mp4_faststart()

        has_sensitive = self._has_sensitive_tags(format_info, streams)

        return ContainerInfo(
            format_name=format_name,
            duration_seconds=duration_seconds,
            size_bytes=size_bytes,
            bit_rate=bit_rate,
            has_faststart=has_faststart,
            has_attached_pic=has_attached_pic,
            extra_stream_types=tuple(sorted(extra_types)),
            has_sensitive_metadata=has_sensitive,
        )

    def _detect_mp4_faststart(self) -> bool | None:
        """Scanne les en-têtes d'atomes MP4 de haut niveau pour vérifier si moov précède mdat."""
        if not self._file_path.is_file():
            return None
        try:
            with self._file_path.open("rb") as handle:
                for _ in range(128):
                    header = handle.read(8)
                    if len(header) < 8:
                        return None
                    box_size, box_type = struct.unpack(">I4s", header)
                    header_len = 8
                    if box_size == 1:
                        ext = handle.read(8)
                        if len(ext) < 8:
                            return None
                        box_size = struct.unpack(">Q", ext)[0]
                        header_len = 16

                    if box_type == b"moov":
                        return True
                    if box_type == b"mdat":
                        return False
                    if box_size == 0 or box_size < header_len:
                        return None

                    handle.seek(box_size - header_len, 1)
        except OSError:
            return None
        return None

    @staticmethod
    def _has_sensitive_tags(format_info: dict[str, Any], streams: list[dict[str, Any]]) -> bool:
        tag_sources: list[dict[str, Any]] = []
        if isinstance(format_info.get("tags"), dict):
            tag_sources.append(format_info["tags"])
        for stream in streams:
            if isinstance(stream.get("tags"), dict):
                tag_sources.append(stream["tags"])

        for tags in tag_sources:
            for key in tags:
                lowered = str(key).lower()
                if any(marker in lowered for marker in _SENSITIVE_TAG_SUBSTRINGS):
                    return True
        return False

    def _parse_video_stream(self, stream: dict[str, Any]) -> VideoStreamInfo:
        r_fps = self._parse_frame_rate(stream.get("r_frame_rate"))
        avg_fps = self._parse_frame_rate(stream.get("avg_frame_rate"))
        fps = avg_fps if avg_fps > 0 else r_fps
        is_vfr = self._detect_vfr(r_fps, avg_fps)

        pix_fmt = self._clean_str(stream.get("pix_fmt"))
        bit_depth = self._infer_bit_depth(stream, pix_fmt)
        has_alpha = self._detect_alpha(pix_fmt)
        rotation = self._extract_rotation(stream)

        color_space = self._clean_unknown(stream.get("color_space"))
        color_transfer = self._clean_unknown(stream.get("color_transfer"))
        color_primaries = self._clean_unknown(stream.get("color_primaries"))
        color_range = self._clean_unknown(stream.get("color_range"))
        is_hdr = self._detect_hdr(stream, color_transfer, color_primaries)

        return VideoStreamInfo(
            index=int(stream["index"]),
            codec_name=str(stream.get("codec_name") or "unknown").lower(),
            width=int(stream.get("width") or 0),
            height=int(stream.get("height") or 0),
            fps=fps,
            is_vfr=is_vfr,
            pix_fmt=pix_fmt,
            bit_depth=bit_depth,
            has_alpha=has_alpha,
            rotation=rotation,
            sample_aspect_ratio=self._clean_aspect_ratio(stream.get("sample_aspect_ratio")),
            display_aspect_ratio=self._clean_aspect_ratio(stream.get("display_aspect_ratio")),
            profile=self._clean_str(stream.get("profile")),
            level=self._parse_int(stream.get("level")),
            bit_rate=self._parse_int(stream.get("bit_rate")),
            color_space=color_space,
            color_transfer=color_transfer,
            color_primaries=color_primaries,
            color_range=color_range,
            is_hdr=is_hdr,
        )

    def _parse_audio_stream(self, stream: dict[str, Any]) -> AudioStreamInfo:
        disposition = stream.get("disposition") or {}
        tags = stream.get("tags") or {}
        title = str(tags.get("title") or "").lower()

        return AudioStreamInfo(
            index=int(stream["index"]),
            codec_name=str(stream.get("codec_name") or "unknown").lower(),
            sample_rate=self._parse_int(stream.get("sample_rate")),
            channels=self._parse_int(stream.get("channels")),
            channel_layout=self._clean_str(stream.get("channel_layout")),
            bit_rate=self._parse_int(stream.get("bit_rate")),
            language=self._extract_language(tags),
            is_default=disposition.get("default") == 1,
            is_forced=disposition.get("forced") == 1,
            is_commentary=disposition.get("comment") == 1 or "comment" in title,
        )

    def _parse_subtitle_stream(self, stream: dict[str, Any]) -> SubtitleStreamInfo:
        codec_name = str(stream.get("codec_name") or "unknown").lower()
        disposition = stream.get("disposition") or {}
        tags = stream.get("tags") or {}

        if codec_name in _TEXT_SUBTITLE_CODECS:
            category = SubtitleCategory.TEXT
        elif codec_name in _BITMAP_SUBTITLE_CODECS:
            category = SubtitleCategory.BITMAP
        else:
            category = SubtitleCategory.UNKNOWN

        return SubtitleStreamInfo(
            index=int(stream["index"]),
            codec_name=codec_name,
            category=category,
            language=self._extract_language(tags),
            is_default=disposition.get("default") == 1,
            is_forced=disposition.get("forced") == 1,
        )

    @staticmethod
    def _parse_int(value: Any) -> int | None:
        if value is None:
            return None
        try:
            return int(value)
        except (TypeError, ValueError):
            return None

    @staticmethod
    def _clean_str(value: Any) -> str | None:
        if value is None:
            return None
        text = str(value).strip()
        return text if text else None

    @classmethod
    def _clean_unknown(cls, value: Any) -> str | None:
        text = cls._clean_str(value)
        if text is None or text.lower() in {"unknown", "unspecified", "n/a"}:
            return None
        return text.lower()

    @classmethod
    def _clean_aspect_ratio(cls, value: Any) -> str | None:
        text = cls._clean_str(value)
        if text is None or text in {"0:1", "0:0", "N/A"}:
            return None
        return text

    @staticmethod
    def _extract_language(tags: dict[str, Any]) -> str | None:
        for key in ("language", "LANGUAGE"):
            raw = tags.get(key)
            if raw is not None:
                cleaned = str(raw).strip().lower()
                if cleaned:
                    return cleaned
        return None

    @staticmethod
    def _parse_frame_rate(raw: Any) -> float:
        if not raw or not isinstance(raw, str):
            return 0.0
        if "/" in raw:
            num_str, den_str = raw.split("/", maxsplit=1)
            try:
                num = float(num_str)
                den = float(den_str)
            except ValueError:
                return 0.0
            if den <= 0 or not math.isfinite(num) or not math.isfinite(den):
                return 0.0
            rate = num / den
            return rate if rate > 0 and math.isfinite(rate) else 0.0
        try:
            rate = float(raw)
        except ValueError:
            return 0.0
        return rate if rate > 0 and math.isfinite(rate) else 0.0

    @staticmethod
    def _detect_vfr(r_fps: float, avg_fps: float) -> bool:
        if r_fps <= 0 or avg_fps <= 0:
            return False
        # ffprobe rapporte parfois r_frame_rate = 2 * avg_frame_rate sur H.264 (horloge field/VUI)
        if abs((r_fps / avg_fps) - 2.0) <= 0.02:
            return False
        relative_diff = abs(r_fps - avg_fps) / max(r_fps, avg_fps)
        return relative_diff > 0.02

    @classmethod
    def _infer_bit_depth(cls, stream: dict[str, Any], pix_fmt: str | None) -> int:
        raw_bits = cls._parse_int(stream.get("bits_per_raw_sample"))
        if raw_bits is not None and raw_bits >= 8:
            return raw_bits
        if pix_fmt:
            lowered = pix_fmt.lower()
            for depth in (16, 12, 10):
                if f"p{depth}" in lowered or f"{depth}le" in lowered or f"{depth}be" in lowered:
                    return depth
        return 8

    @staticmethod
    def _detect_alpha(pix_fmt: str | None) -> bool:
        if not pix_fmt:
            return False
        lowered = pix_fmt.lower()
        if lowered in _ALPHA_PIX_FMTS:
            return True
        return lowered.startswith(("yuva", "rgba", "bgra", "argb", "abgr", "gbrap"))

    @staticmethod
    def _extract_rotation(stream: dict[str, Any]) -> int:
        tags = stream.get("tags") or {}
        for key in ("rotate", "ROTATE"):
            if key in tags:
                try:
                    return int(round(float(tags[key]))) % 360
                except (TypeError, ValueError):
                    pass

        for side_data in stream.get("side_data_list") or []:
            if "rotation" in side_data:
                try:
                    return int(round(float(side_data["rotation"]))) % 360
                except (TypeError, ValueError):
                    pass
        return 0

    @staticmethod
    def _detect_hdr(
        stream: dict[str, Any],
        color_transfer: str | None,
        color_primaries: str | None,
    ) -> bool:
        if color_transfer in _HDR_TRANSFERS:
            return True
        if color_primaries == "bt2020":
            return True
        for side_data in stream.get("side_data_list") or []:
            side_type = str(side_data.get("side_data_type") or "").lower()
            if any(
                marker in side_type
                for marker in ("dovi", "dolby vision", "mastering display", "content light level")
            ):
                return True
        return False
