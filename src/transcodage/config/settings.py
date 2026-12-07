from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
import tempfile


_VALID_LOG_LEVELS = frozenset({"DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"})


@dataclass(frozen=True)
class PipelineConfig:
    """Configuration typée du pipeline d'inspection et de découpage."""

    segment_minutes: int = 5
    max_file_size_mb: int = 10048
    max_duration_seconds: int = 7200
    probe_timeout_seconds: int = 30
    split_timeout_seconds: int = 300
    health_timeout_seconds: int = 120
    default_source_dir: Path = Path("storage/inputs")
    default_segments_dir: Path = Path("storage/segments")
    default_logs_dir: Path = Path("storage/logs")
    log_level: str = "INFO"
    log_to_file: bool = True
    log_to_console: bool = True
    log_max_bytes: int = 5 * 1024 * 1024
    log_backup_count: int = 3
    temp_root_dir: Path = Path(tempfile.gettempdir()) / "transcodage"
    ffmpeg_binary: str = "ffmpeg"
    ffprobe_binary: str = "ffprobe"

    def __post_init__(self) -> None:
        if self.segment_minutes <= 0:
            raise ValueError("segment_minutes must be strictly positive")
        if self.max_file_size_mb <= 0:
            raise ValueError("max_file_size_mb must be strictly positive")
        if self.max_duration_seconds <= 0:
            raise ValueError("max_duration_seconds must be strictly positive")
        normalized_level = self.log_level.upper()
        if normalized_level not in _VALID_LOG_LEVELS:
            raise ValueError(f"Unsupported log_level: {self.log_level!r}")
        if self.log_max_bytes <= 0:
            raise ValueError("log_max_bytes must be strictly positive")
        if self.log_backup_count < 0:
            raise ValueError("log_backup_count must be non-negative")

    @property
    def segment_seconds(self) -> int:
        """Retourne la durée d'un segment en secondes."""
        return self.segment_minutes * 60

    @property
    def max_file_size_bytes(self) -> int:
        """Retourne la taille maximale autorisée en octets."""
        return self.max_file_size_mb * 1024 * 1024
