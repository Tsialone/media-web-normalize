from __future__ import annotations

from dataclasses import dataclass, field, replace
import os
from pathlib import Path
import tempfile


_VALID_LOG_LEVELS = frozenset({"DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"})
_VALID_HEALTH_MODES = frozenset({"sample", "full"})
_VALID_DEVICES = frozenset({"cpu", "gpu", "auto"})
_VALID_COOKIE_SAMESITE = frozenset({"lax", "strict", "none"})
_VALID_GPU_ENCODERS = frozenset({
    "auto",
    "h264_nvenc",
    "h264_qsv",
    "h264_amf",
    "h264_videotoolbox",
})


@dataclass(frozen=True)
class WebCompatibilityCriteria:
    """Matrice des critères et seuils de compatibilité Web pour un MP4 universel."""

    # Conteneur & métadonnées
    allowed_container_formats: tuple[str, ...] = ("mp4",)
    required_extension: str = ".mp4"
    require_faststart: bool = True
    reject_sensitive_metadata: bool = True
    reject_extra_streams: bool = True

    # Flux vidéo
    allowed_video_codecs: tuple[str, ...] = ("h264",)
    required_pix_fmt: str = "yuv420p"
    max_bit_depth: int = 8
    allow_alpha: bool = False
    allow_hdr: bool = False
    max_width: int = 1920
    max_height: int = 1080
    max_fps: float = 30.0
    require_cfr: bool = True
    require_zero_rotation: bool = True
    require_square_sar: bool = True
    require_even_dimensions: bool = True
    max_video_bitrate_kbps: int = 4500
    preferred_color_primaries: str = "bt709"
    preferred_color_range: str = "tv"

    # Flux audio & sous-titres
    allowed_audio_codecs: tuple[str, ...] = ("aac",)
    allowed_sample_rates: tuple[int, ...] = (44100, 48000)
    max_channels: int = 2
    allow_muted: bool = True
    require_single_audio_track: bool = True
    allow_embedded_subtitles: bool = False

    def __post_init__(self) -> None:
        if self.max_bit_depth < 8:
            raise ValueError("max_bit_depth must be >= 8")
        if self.max_width <= 0 or self.max_height <= 0:
            raise ValueError("max_width and max_height must be strictly positive")
        if self.max_fps <= 0:
            raise ValueError("max_fps must be strictly positive")
        if self.max_channels <= 0:
            raise ValueError("max_channels must be strictly positive")


@dataclass(frozen=True)
class PipelineConfig:
    """Configuration typée du pipeline d'inspection et de normalisation."""

    segment_minutes: int = 5
    max_file_size_mb: int = 10048
    max_duration_seconds: int = 7200
    probe_timeout_seconds: int = 30
    split_timeout_seconds: int = 300
    health_timeout_seconds: int = 120
    health_check_mode: str = "sample"
    health_sample_threshold_seconds: float = 30.0
    transcode_timeout_seconds: int = 7200
    default_source_dir: Path = Path("storage/inputs")
    default_segments_dir: Path = Path("storage/segments")
    default_output_dir: Path = Path("storage/outputs")
    default_api_inputs_dir: Path = Path("storage/api_inputs")
    default_files_dir: Path = Path("storage/files")
    default_logs_dir: Path = Path("storage/logs")
    database_url: str = "sqlite:///storage/transcodage.db"
    jwt_secret_key: str = "dev-insecure-change-me-in-prod"
    jwt_expire_minutes: int = 1440
    auth_cookie_name: str = "transcodage_access_token"
    auth_cookie_secure: bool = False
    auth_cookie_samesite: str = "lax"
    cors_allowed_origins: tuple[str, ...] = (
        "http://localhost:5173",
        "http://127.0.0.1:5173",
        "http://localhost:3000",
        "http://127.0.0.1:3000",
    )
    job_retention_hours: int = 24
    file_retention_hours: int = 24
    log_level: str = "INFO"
    log_to_file: bool = True
    log_to_console: bool = True
    log_max_bytes: int = 5 * 1024 * 1024
    log_backup_count: int = 3
    temp_root_dir: Path = Path(tempfile.gettempdir()) / "transcodage"
    ffmpeg_binary: str = "ffmpeg"
    ffprobe_binary: str = "ffprobe"

    # Paramètres d'encodage sous ressources limitées (1-2 vCPU, 1-2 Go RAM)
    processing_device: str = "cpu"
    gpu_encoder: str = "auto"
    ffmpeg_preset: str = "veryfast"
    video_crf: int = 23
    video_maxrate_kbps: int = 4000
    video_bufsize_kbps: int = 8000
    audio_bitrate: str = "128k"
    ffmpeg_threads: int = 2
    preferred_audio_lang: str | None = None

    web_criteria: WebCompatibilityCriteria = field(default_factory=WebCompatibilityCriteria)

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
        if not self.auth_cookie_name.strip():
            raise ValueError("auth_cookie_name cannot be empty")
        if self.auth_cookie_samesite.lower() not in _VALID_COOKIE_SAMESITE:
            raise ValueError(
                f"Unsupported auth_cookie_samesite: {self.auth_cookie_samesite!r}"
            )
        if "*" in self.cors_allowed_origins:
            raise ValueError("Wildcard '*' cannot be used in cors_allowed_origins with credentials")
        if self.job_retention_hours <= 0:
            raise ValueError("job_retention_hours must be strictly positive")
        if self.file_retention_hours <= 0:
            raise ValueError("file_retention_hours must be strictly positive")

    @classmethod
    def from_env(cls, **overrides: object) -> PipelineConfig:
        """Construit une configuration depuis les variables d'environnement TRANSCODAGE_*."""
        defaults = cls()
        storage_root = os.getenv("TRANSCODAGE_STORAGE_DIR")
        kwargs: dict[str, object] = {}

        if storage_root:
            root = Path(storage_root)
            kwargs.update(
                default_source_dir=root / "inputs",
                default_segments_dir=root / "segments",
                default_output_dir=root / "outputs",
                default_api_inputs_dir=root / "api_inputs",
                default_files_dir=root / "files",
                default_logs_dir=root / "logs",
            )

        str_env_map = {
            "TRANSCODAGE_DATABASE_URL": "database_url",
            "TRANSCODAGE_JWT_SECRET_KEY": "jwt_secret_key",
            "TRANSCODAGE_AUTH_COOKIE_NAME": "auth_cookie_name",
            "TRANSCODAGE_AUTH_COOKIE_SAMESITE": "auth_cookie_samesite",
            "TRANSCODAGE_PROCESSING_DEVICE": "processing_device",
            "TRANSCODAGE_FFMPEG_PRESET": "ffmpeg_preset",
            "TRANSCODAGE_LOG_LEVEL": "log_level",
            "TRANSCODAGE_PREFERRED_AUDIO_LANG": "preferred_audio_lang",
        }
        for env_name, attr_name in str_env_map.items():
            raw_val = os.getenv(env_name)
            if raw_val is not None and raw_val.strip():
                kwargs[attr_name] = raw_val.strip()

        raw_secure = os.getenv("TRANSCODAGE_AUTH_COOKIE_SECURE")
        if raw_secure is not None and raw_secure.strip():
            kwargs["auth_cookie_secure"] = raw_secure.strip().lower() in {"1", "true", "yes", "on"}

        raw_origins = os.getenv("TRANSCODAGE_CORS_ORIGINS")
        if raw_origins is not None:
            kwargs["cors_allowed_origins"] = tuple(
                origin.strip().rstrip("/")
                for origin in raw_origins.split(",")
                if origin.strip()
            )

        path_env_map = {
            "TRANSCODAGE_OUTPUT_DIR": "default_output_dir",
            "TRANSCODAGE_API_INPUTS_DIR": "default_api_inputs_dir",
            "TRANSCODAGE_FILES_DIR": "default_files_dir",
            "TRANSCODAGE_LOGS_DIR": "default_logs_dir",
        }
        for env_name, attr_name in path_env_map.items():
            raw_val = os.getenv(env_name)
            if raw_val is not None and raw_val.strip():
                kwargs[attr_name] = Path(raw_val.strip())

        int_env_map = {
            "TRANSCODAGE_JWT_EXPIRE_MINUTES": "jwt_expire_minutes",
            "TRANSCODAGE_JOB_RETENTION_HOURS": "job_retention_hours",
            "TRANSCODAGE_FILE_RETENTION_HOURS": "file_retention_hours",
            "TRANSCODAGE_MAX_FILE_SIZE_MB": "max_file_size_mb",
            "TRANSCODAGE_MAX_DURATION_SECONDS": "max_duration_seconds",
            "TRANSCODAGE_TRANSCODE_TIMEOUT_SECONDS": "transcode_timeout_seconds",
            "TRANSCODAGE_FFMPEG_THREADS": "ffmpeg_threads",
        }
        for env_name, attr_name in int_env_map.items():
            raw_val = os.getenv(env_name)
            if raw_val is not None and raw_val.strip():
                kwargs[attr_name] = int(raw_val.strip())

        kwargs.update({k: v for k, v in overrides.items() if v is not None})
        return replace(defaults, **kwargs)

    @property
    def segment_seconds(self) -> int:
        """Retourne la durée d'un segment en secondes."""
        return self.segment_minutes * 60

    @property
    def max_file_size_bytes(self) -> int:
        """Retourne la taille maximale autorisée en octets."""
        return self.max_file_size_mb * 1024 * 1024
