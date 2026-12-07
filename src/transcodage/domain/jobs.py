from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from enum import Enum
from pathlib import Path


class JobStatus(str, Enum):
    """Cycle de vie d'un job asynchrone de normalisation."""

    PENDING = "pending"
    RUNNING = "running"
    COMPLETED = "completed"
    FAILED = "failed"
    REJECTED = "rejected"


@dataclass(frozen=True)
class TranscodeJob:
    """Représente un job persistant de normalisation vidéo appartenant à un User."""

    job_id: str
    user_id: str
    source_filename: str
    input_path: Path
    output_path: Path | None
    status: JobStatus
    progress_percent: float = 0.0
    progress_label: str | None = None
    action: str | None = None
    preferred_audio_lang: str | None = None
    processing_device: str = "cpu"
    ffmpeg_preset: str = "veryfast"
    video_crf: int = 23
    segment_minutes: int = 5
    parts_spec: str | None = None
    error_message: str | None = None
    input_size_bytes: int = 0
    output_size_bytes: int | None = None
    web_score_percent: float | None = None
    created_at: datetime | None = None
    updated_at: datetime | None = None
    expires_at: datetime | None = None
