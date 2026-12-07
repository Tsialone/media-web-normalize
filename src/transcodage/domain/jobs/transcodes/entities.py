from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from enum import Enum
from pathlib import Path

from transcodage.domain.common.exceptions import (
    AuthorizationError,
    JobNotFoundError,
    JobStateConflictError,
)
from transcodage.domain.jobs.transcodes.value_objects import JobParameters
from transcodage.domain.users.entities import User


class JobStatus(str, Enum):
    """Cycle de vie d'un job asynchrone de normalisation."""

    UPLOADING = "uploading"
    PENDING = "pending"
    RUNNING = "running"
    COMPLETED = "completed"
    FAILED = "failed"
    REJECTED = "rejected"


@dataclass(frozen=True)
class TranscodeJob:
    """Agrégat métier représentant un job de normalisation vidéo appartenant à un User."""

    job_id: str
    user_id: str
    source_filename: str
    input_path: Path
    output_path: Path | None
    status: JobStatus
    source_file_id: str | None = None
    output_file_id: str | None = None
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

    @classmethod
    def _build_initial(
        cls,
        *,
        job_id: str,
        user: User,
        source_filename: str,
        input_path: Path,
        input_size_bytes: int,
        parameters: JobParameters,
        status: JobStatus,
        progress_label: str,
        source_file_id: str | None = None,
    ) -> TranscodeJob:
        user.ensure_active()
        return cls(
            job_id=job_id,
            user_id=user.user_id,
            source_filename=Path(source_filename).name or "upload.bin",
            input_path=input_path,
            output_path=None,
            status=status,
            source_file_id=source_file_id,
            progress_percent=0.0,
            progress_label=progress_label,
            preferred_audio_lang=parameters.preferred_audio_lang,
            processing_device=parameters.processing_device,
            ffmpeg_preset=parameters.ffmpeg_preset,
            video_crf=parameters.video_crf,
            segment_minutes=parameters.segment_minutes,
            parts_spec=parameters.parts_spec,
            input_size_bytes=input_size_bytes,
        )

    @classmethod
    def create_pending(
        cls,
        *,
        job_id: str,
        user: User,
        source_filename: str,
        input_path: Path,
        input_size_bytes: int,
        parameters: JobParameters,
        source_file_id: str | None = None,
    ) -> TranscodeJob:
        """Crée un nouveau job en attente à partir des invariants métier."""
        return cls._build_initial(
            job_id=job_id,
            user=user,
            source_filename=source_filename,
            input_path=input_path,
            input_size_bytes=input_size_bytes,
            parameters=parameters,
            status=JobStatus.PENDING,
            progress_label="En attente",
            source_file_id=source_file_id,
        )

    @classmethod
    def create_uploading(
        cls,
        *,
        job_id: str,
        user: User,
        source_filename: str,
        input_path: Path,
        parameters: JobParameters,
    ) -> TranscodeJob:
        """Crée un job initialisé en phase d'upload par morceaux."""
        return cls._build_initial(
            job_id=job_id,
            user=user,
            source_filename=source_filename,
            input_path=input_path,
            input_size_bytes=0,
            parameters=parameters,
            status=JobStatus.UPLOADING,
            progress_label="Upload en cours",
        )

    def assert_owned_by(self, user: User) -> None:
        """Garantit que seul le propriétaire du job peut y accéder."""
        if self.user_id != user.user_id:
            raise AuthorizationError("Access denied")

    def ensure_uploadable(self) -> None:
        """Vérifie que le job attend toujours des morceaux binaires."""
        if self.status != JobStatus.UPLOADING:
            raise JobStateConflictError(
                f"Job '{self.job_id}' is not accepting upload chunks (status={self.status.value})"
            )

    def ensure_downloadable(self) -> tuple[Path, str]:
        """Vérifie que le MP4 final est prêt et disponible au téléchargement."""
        if self.status in {JobStatus.UPLOADING, JobStatus.PENDING, JobStatus.RUNNING}:
            raise JobStateConflictError("Job is not finished yet")
        if self.status != JobStatus.COMPLETED:
            raise JobStateConflictError(
                f"No output available for job status '{self.status.value}'"
            )
        if self.output_path is None or not self.output_path.is_file():
            raise JobNotFoundError("Normalized output file no longer exists")
        download_name = f"{Path(self.source_filename).stem or 'video'}.mp4"
        return self.output_path, download_name

    def ensure_deletable(self) -> None:
        """Empêche la suppression d'un job activement traité par le worker."""
        if self.status == JobStatus.RUNNING:
            raise JobStateConflictError("Cannot delete a job while it is running")
