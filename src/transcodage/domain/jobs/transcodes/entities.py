from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from enum import Enum

from transcodage.domain.common.exceptions import (
    AuthorizationError,
    JobStateConflictError,
)
from transcodage.domain.jobs.transcodes.value_objects import JobParameters
from transcodage.domain.users.entities import User


class JobStatus(str, Enum):
    """Cycle de vie d'un job asynchrone (généralisé à tout `job_type`)."""

    PENDING = "pending"
    RUNNING = "running"
    COMPLETED = "completed"
    FAILED = "failed"
    REJECTED = "rejected"


class JobTypeCode(str, Enum):
    """Codes normalisés des types de jobs persistés dans `job_types`."""

    TRANSCODE = "transcode"
    RCLONE_UPLOAD = "rclone_upload"


@dataclass(frozen=True)
class TranscodeJob:
    """Agrégat métier combinant `jobs` (cycle de vie) et `transcode_jobs` (1-à-1)."""

    job_id: str
    user_id: str
    status: JobStatus
    job_type_id: str = "jt_transcode"
    job_type_code: str = JobTypeCode.TRANSCODE.value
    source_file_id: str | None = None
    output_file_id: str | None = None
    progress_percent: float = 0.0
    progress_label: str | None = None
    error_message: str | None = None
    preferred_audio_lang: str | None = None
    processing_device: str = "cpu"
    ffmpeg_preset: str = "veryfast"
    video_crf: int = 23
    action: str | None = None
    web_score_percent: float | None = None
    created_at: datetime | None = None
    updated_at: datetime | None = None
    expires_at: datetime | None = None

    @classmethod
    def create_pending(
        cls,
        *,
        job_id: str,
        user: User,
        source_file_id: str,
        parameters: JobParameters,
        job_type_id: str = "jt_transcode",
        job_type_code: str = JobTypeCode.TRANSCODE.value,
    ) -> TranscodeJob:
        """Crée un nouveau job de transcodage en attente à partir d'un `file_id`."""
        user.ensure_active()
        return cls(
            job_id=job_id,
            user_id=user.user_id,
            job_type_id=job_type_id,
            job_type_code=job_type_code,
            status=JobStatus.PENDING,
            source_file_id=source_file_id,
            progress_percent=0.0,
            progress_label="En attente",
            preferred_audio_lang=parameters.preferred_audio_lang,
            processing_device=parameters.processing_device,
            ffmpeg_preset=parameters.ffmpeg_preset,
            video_crf=parameters.video_crf,
        )

    def assert_owned_by(self, user: User) -> None:
        """Garantit que seul le propriétaire du job peut y accéder."""
        if self.user_id != user.user_id:
            raise AuthorizationError("Access denied")

    def ensure_deletable(self) -> None:
        """Empêche la suppression d'un job activement traité par le worker."""
        if self.status == JobStatus.RUNNING:
            raise JobStateConflictError("Cannot delete a job while it is running")
