from __future__ import annotations

from datetime import datetime

from pydantic import BaseModel, ConfigDict, Field

from transcodage.domain.jobs import JobStatus, TranscodeJob


class ChunkedUploadInitRequest(BaseModel):
    """Paramètres d'initialisation d'un upload asynchrone par morceaux."""

    model_config = ConfigDict(str_strip_whitespace=True)

    filename: str = Field(min_length=1, max_length=255)
    lang: str | None = Field(default=None, max_length=16)
    device: str = Field(default="cpu", max_length=16)
    preset: str = Field(default="veryfast", max_length=32)
    crf: int = Field(default=23, ge=0, le=51)
    minutes: int = Field(default=5, ge=1)
    parts: str | None = Field(default=None, max_length=64)


class ChunkUploadResponse(BaseModel):
    """État après réception d'un morceau binaire ou d'un flux streamé."""

    job_id: str
    status: JobStatus
    received_bytes: int
    progress_label: str | None = None


class JobCreateResponse(BaseModel):
    """Réponse retournée dès la mise en file (202 Accepted) d'un job vidéo."""

    job_id: str
    status: JobStatus
    source_filename: str
    input_size_bytes: int
    created_at: datetime | None = None

    @classmethod
    def from_domain(cls, job: TranscodeJob) -> JobCreateResponse:
        return cls(
            job_id=job.job_id,
            status=job.status,
            source_filename=job.source_filename,
            input_size_bytes=job.input_size_bytes,
            created_at=job.created_at,
        )


class JobStatusResponse(BaseModel):
    """État détaillé et progression temps réel d'un job de normalisation."""

    job_id: str
    user_id: str
    source_filename: str
    status: JobStatus
    progress_percent: float
    progress_label: str | None = None
    action: str | None = None
    preferred_audio_lang: str | None = None
    processing_device: str
    ffmpeg_preset: str
    video_crf: int
    segment_minutes: int
    parts_spec: str | None = None
    error_message: str | None = None
    input_size_bytes: int
    output_size_bytes: int | None = None
    web_score_percent: float | None = None
    created_at: datetime | None = None
    updated_at: datetime | None = None
    expires_at: datetime | None = None
    download_url: str | None = None

    @classmethod
    def from_domain(cls, job: TranscodeJob) -> JobStatusResponse:
        download_url = (
            f"/jobs/transcodes/{job.job_id}/download"
            if job.status == JobStatus.COMPLETED and job.output_path is not None
            else None
        )
        return cls(
            job_id=job.job_id,
            user_id=job.user_id,
            source_filename=job.source_filename,
            status=job.status,
            progress_percent=job.progress_percent,
            progress_label=job.progress_label,
            action=job.action,
            preferred_audio_lang=job.preferred_audio_lang,
            processing_device=job.processing_device,
            ffmpeg_preset=job.ffmpeg_preset,
            video_crf=job.video_crf,
            segment_minutes=job.segment_minutes,
            parts_spec=job.parts_spec,
            error_message=job.error_message,
            input_size_bytes=job.input_size_bytes,
            output_size_bytes=job.output_size_bytes,
            web_score_percent=job.web_score_percent,
            created_at=job.created_at,
            updated_at=job.updated_at,
            expires_at=job.expires_at,
            download_url=download_url,
        )


class JobListResponse(BaseModel):
    """Liste des jobs appartenant à l'utilisateur authentifié."""

    jobs: list[JobStatusResponse]
    total: int
