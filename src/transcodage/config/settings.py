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
<<<<<<< Updated upstream
=======
    default_output_dir: Path = Path("storage/outputs")
    default_api_inputs_dir: Path = Path("storage/api_inputs")
>>>>>>> Stashed changes
    default_logs_dir: Path = Path("storage/logs")
    database_url: str = "sqlite:///storage/transcodage.db"
    jwt_secret_key: str = "dev-insecure-change-me-in-prod"
    jwt_expire_minutes: int = 1440
    job_retention_hours: int = 24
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
<<<<<<< Updated upstream
=======
        if self.health_check_mode.lower() not in _VALID_HEALTH_MODES:
            raise ValueError(f"Unsupported health_check_mode: {self.health_check_mode!r}")
        if self.health_sample_threshold_seconds <= 0:
            raise ValueError("health_sample_threshold_seconds must be strictly positive")
        if self.processing_device.lower() not in _VALID_DEVICES:
            raise ValueError(f"Unsupported processing_device: {self.processing_device!r}")
        if self.gpu_encoder.lower() not in _VALID_GPU_ENCODERS:
            raise ValueError(f"Unsupported gpu_encoder: {self.gpu_encoder!r}")
        if not 0 <= self.video_crf <= 51:
            raise ValueError("video_crf must be between 0 and 51")
        if self.video_maxrate_kbps <= 0 or self.video_bufsize_kbps <= 0:
            raise ValueError("video_maxrate_kbps and video_bufsize_kbps must be positive")
        if self.ffmpeg_threads <= 0:
            raise ValueError("ffmpeg_threads must be strictly positive")
        if not self.database_url.strip():
            raise ValueError("database_url cannot be empty")
        if not self.jwt_secret_key.strip():
            raise ValueError("jwt_secret_key cannot be empty")
        if self.jwt_expire_minutes <= 0:
            raise ValueError("jwt_expire_minutes must be strictly positive")
        if self.job_retention_hours <= 0:
            raise ValueError("job_retention_hours must be strictly positive")
>>>>>>> Stashed changes

    @property
    def segment_seconds(self) -> int:
        """Retourne la durée d'un segment en secondes."""
        return self.segment_minutes * 60

    @property
    def max_file_size_bytes(self) -> int:
        """Retourne la taille maximale autorisée en octets."""
        return self.max_file_size_mb * 1024 * 1024
