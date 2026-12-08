from __future__ import annotations

from datetime import datetime
from pathlib import Path
from typing import Protocol

from transcodage.domain.jobs.transcodes.entities import JobStatus, TranscodeJob


class JobReadStore(Protocol):
    """Port de lecture des jobs (ségrégué selon ISP)."""

    def get(self, job_id: str) -> TranscodeJob | None:
        ...

    def list_by_user(self, user_id: str, *, limit: int = 50) -> list[TranscodeJob]:
        ...

    def count_by_status(self) -> dict[JobStatus, int]:
        ...

    def has_active_jobs_for_file(self, file_id: str) -> bool:
        ...


class JobWriteStore(Protocol):
    """Port d'écriture applicative des jobs."""

    def enqueue(self, job: TranscodeJob) -> TranscodeJob:
        ...

    def update_upload_bytes(
        self,
        job_id: str,
        input_size_bytes: int,
        progress_label: str = "Upload en cours",
    ) -> TranscodeJob:
        ...

    def mark_upload_committed(self, job_id: str, *, input_size_bytes: int) -> TranscodeJob:
        ...

    def delete_job(self, job_id: str) -> bool:
        ...


class WorkerJobStore(Protocol):
    """Port dédié exclusivement aux transitions du worker séquentiel."""

    def claim_next_pending(self) -> TranscodeJob | None:
        ...

    def update_progress(
        self,
        job_id: str,
        progress_percent: float,
        progress_label: str | None = None,
    ) -> TranscodeJob:
        ...

    def mark_completed(
        self,
        job_id: str,
        *,
        output_path: Path,
        output_file_id: str | None = None,
        action: str | None,
        output_size_bytes: int,
        web_score_percent: float | None,
        expires_at: datetime | None,
    ) -> TranscodeJob:
        ...

    def mark_failed(
        self,
        job_id: str,
        *,
        status: JobStatus,
        error_message: str,
        expires_at: datetime | None = None,
    ) -> TranscodeJob:
        ...

    def recover_interrupted_jobs(self) -> int:
        ...

    def list_expired_jobs(self, *, now: datetime | None = None) -> list[TranscodeJob]:
        ...

    def delete_job(self, job_id: str) -> bool:
        ...


class JobQueueNotifier(Protocol):
    """Port de signalisation pour réveiller le worker à l'ajout d'un job."""

    def notify(self) -> None:
        ...
