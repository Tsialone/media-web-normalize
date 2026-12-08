from __future__ import annotations

from collections.abc import Callable
from dataclasses import replace
from datetime import datetime, timedelta
import logging
import threading
import time
from uuid import uuid4

from transcodage.config.settings import PipelineConfig
from transcodage.domain.common import (
    CorruptedMediaError,
    InvalidMediaError,
    ResourceLimitError,
    StorageBackend,
)
from transcodage.domain.files import FileWriteStore, StoredFile
from transcodage.domain.jobs import JobStatus, TranscodeJob, WorkerJobStore
from transcodage.domain.media.models import PartSelection
from transcodage.infrastructure.media.runner import CommandRunner, SubprocessMediaRunner
from transcodage.infrastructure.persistence.database import utcnow
from transcodage.pipeline.normalization import NormalizationPipeline

logger = logging.getLogger(__name__)


class TranscodeWorker:
    """Worker séquentiel (1 job à la fois) consommant la file persistante SQLite."""

    def __init__(
        self,
        config: PipelineConfig,
        job_store: WorkerJobStore,
        storage: StorageBackend,
        runner: CommandRunner | None = None,
        *,
        file_store: FileWriteStore | None = None,
        poll_interval_seconds: float = 0.5,
        cleanup_interval_seconds: float = 300.0,
        pipeline_factory: Callable[[PipelineConfig, CommandRunner], NormalizationPipeline]
        | None = None,
    ) -> None:
        if poll_interval_seconds <= 0:
            raise ValueError("poll_interval_seconds must be strictly positive")
        if cleanup_interval_seconds <= 0:
            raise ValueError("cleanup_interval_seconds must be strictly positive")

        self._config = config
        self._job_store = job_store
        self._file_store = file_store
        self._storage = storage
        self._runner = runner or SubprocessMediaRunner()
        self._poll_interval_seconds = float(poll_interval_seconds)
        self._cleanup_interval_seconds = float(cleanup_interval_seconds)
        self._pipeline_factory = pipeline_factory or NormalizationPipeline

        self._stop_event = threading.Event()
        self._wake_event = threading.Event()
        self._lifecycle_lock = threading.Lock()
        self._thread: threading.Thread | None = None

    @property
    def is_running(self) -> bool:
        """Indique si le thread du worker est actif."""
        return self._thread is not None and self._thread.is_alive()

    def start(self) -> None:
        """Récupère les jobs interrompus et démarre le thread unique du worker."""
        with self._lifecycle_lock:
            if self.is_running:
                return
            recovered = self._job_store.recover_interrupted_jobs()
            if recovered:
                logger.info("Worker startup recovered %d interrupted job(s)", recovered)
            self._stop_event.clear()
            self._wake_event.clear()
            self._thread = threading.Thread(
                target=self._run_loop,
                name="transcodage-worker",
                daemon=True,
            )
            self._thread.start()
            logger.info("TranscodeWorker started (concurrency=1)")

    def stop(self, timeout_seconds: float = 10.0) -> None:
        """Demande l'arrêt propre du worker et attend la fin du job courant."""
        with self._lifecycle_lock:
            thread = self._thread
            if thread is None:
                return
            self._stop_event.set()
            self._wake_event.set()

        thread.join(timeout=timeout_seconds)
        with self._lifecycle_lock:
            if not thread.is_alive():
                self._thread = None
                logger.info("TranscodeWorker stopped cleanly")
            else:
                logger.warning("TranscodeWorker did not exit within %.1fs timeout", timeout_seconds)

    def notify(self) -> None:
        """Réveille immédiatement le worker lorsqu'un nouveau job est enfilé."""
        self._wake_event.set()

    def purge_expired_jobs(self, *, now: datetime | None = None) -> int:
        """Supprime les entrées SQLite des jobs expirés (et fichiers non gérés par `files`)."""
        expired_jobs = self._job_store.list_expired_jobs(now=now)
        purged = 0
        for job in expired_jobs:
            try:
                output_to_delete = job.output_path if job.output_file_id is None else None
                if job.source_file_id is None or output_to_delete is not None:
                    self._storage.delete_job_files(job.job_id, output_path=output_to_delete)
                if self._job_store.delete_job(job.job_id):
                    purged += 1
            except Exception:
                logger.exception("Failed to purge expired job_id=%s", job.job_id)
        if purged:
            logger.info("Purged %d expired transcoding job(s)", purged)
        return purged

    def purge_expired_files(self, *, now: datetime | None = None) -> int:
        """Supprime les fichiers (`files`) dont le TTL a expiré, hors jobs actifs."""
        if self._file_store is None:
            return 0
        has_active_fn = getattr(self._job_store, "has_active_jobs_for_file", None)
        expired_files = self._file_store.list_expired_files(now=now)
        purged = 0
        for stored_file in expired_files:
            if callable(has_active_fn) and has_active_fn(stored_file.file_id):
                continue
            try:
                self._storage.delete_stored_file(
                    stored_file.file_id,
                    storage_path=stored_file.storage_path,
                )
                if self._file_store.delete_file(stored_file.file_id):
                    purged += 1
            except Exception:
                logger.exception("Failed to purge expired file_id=%s", stored_file.file_id)
        if purged:
            logger.info("Purged %d expired stored file(s)", purged)
        return purged

    def process_once(self) -> bool:
        """Réclame et traite au plus un job `PENDING`. Retourne False si la file est vide."""
        job = self._job_store.claim_next_pending()
        if job is None:
            return False

        logger.info(
            "Worker claimed job_id=%s user_id=%s source='%s'",
            job.job_id,
            job.user_id,
            job.source_filename,
        )
        expires_at = utcnow() + timedelta(hours=self._config.job_retention_hours)
        try:
            job_config = self._build_job_config(job)
            output_target = self._storage.output_path_for(job.job_id, job.source_filename)
            parts = PartSelection.parse(job.parts_spec) if job.parts_spec else None
            pipeline = self._pipeline_factory(job_config, self._runner)
            progress_cb = self._make_progress_callback(job.job_id)

            result = pipeline.normalize(
                input_path=job.input_path,
                output_path=output_target,
                parts=parts,
                job_id=job.job_id,
                cleanup=True,
                on_progress=progress_cb,
            )

            output_file_id: str | None = None
            if self._file_store is not None:
                file_expires_at = utcnow() + timedelta(hours=self._config.file_retention_hours)
                output_file = StoredFile.create_output(
                    file_id=uuid4().hex,
                    user_id=job.user_id,
                    original_filename=job.source_filename,
                    storage_path=result.output_path,
                    size_bytes=result.output_size_bytes,
                    source_file_id=job.source_file_id,
                    expires_at=file_expires_at,
                )
                output_file_id = self._file_store.create(output_file).file_id

            self._job_store.mark_completed(
                job.job_id,
                output_path=result.output_path,
                output_file_id=output_file_id,
                action=result.action.value,
                output_size_bytes=result.output_size_bytes,
                web_score_percent=result.output_compatibility.score_percent,
                expires_at=expires_at,
            )
            logger.info(
                "Worker completed job_id=%s action=%s output_size=%d score=%.1f%%",
                job.job_id,
                result.action.value,
                result.output_size_bytes,
                result.output_compatibility.score_percent,
            )
        except (CorruptedMediaError, InvalidMediaError, ResourceLimitError) as exc:
            logger.warning("Worker rejected job_id=%s: %s", job.job_id, exc)
            self._job_store.mark_failed(
                job.job_id,
                status=JobStatus.REJECTED,
                error_message=str(exc),
                expires_at=expires_at,
            )
        except Exception as exc:
            logger.exception("Worker failed job_id=%s: %s", job.job_id, exc)
            self._job_store.mark_failed(
                job.job_id,
                status=JobStatus.FAILED,
                error_message=str(exc),
                expires_at=expires_at,
            )
        finally:
            # Conserve les fichiers sources du domaine `files` (gérés par TTL) ;
            # supprime uniquement les entrées transitoires héritées sans `source_file_id`.
            if job.source_file_id is None:
                self._storage.delete_input_dir(job.job_id)

        return True

    def _build_job_config(self, job: TranscodeJob) -> PipelineConfig:
        """Construit une configuration dédiée aux options du job."""
        return replace(
            self._config,
            preferred_audio_lang=job.preferred_audio_lang,
            processing_device=job.processing_device,
            ffmpeg_preset=job.ffmpeg_preset,
            video_crf=job.video_crf,
            segment_minutes=job.segment_minutes,
        )

    def _make_progress_callback(self, job_id: str) -> Callable[[float, str], None]:
        """Retourne un callback throttlé mettant à jour la progression en base."""
        last_percent = -1.0
        last_at = 0.0

        def _on_progress(percent: float, label: str) -> None:
            nonlocal last_percent, last_at
            now = time.monotonic()
            bounded = max(0.0, min(99.0, float(percent)))
            if last_percent >= 0.0:
                if (bounded - last_percent) < 2.0 and (now - last_at) < 1.5:
                    return
            last_percent = bounded
            last_at = now
            try:
                self._job_store.update_progress(job_id, bounded, label)
            except Exception:
                logger.debug("Progress DB update skipped for job_id=%s", job_id, exc_info=True)

        return _on_progress

    def _run_loop(self) -> None:
        last_cleanup_at = 0.0
        while not self._stop_event.is_set():
            now = time.monotonic()
            if (now - last_cleanup_at) >= self._cleanup_interval_seconds or last_cleanup_at == 0.0:
                self.purge_expired_jobs()
                self.purge_expired_files()
                last_cleanup_at = now

            try:
                processed = self.process_once()
            except Exception:
                logger.exception("Unexpected error in TranscodeWorker loop")
                processed = False

            if processed:
                continue

            self._wake_event.wait(timeout=self._poll_interval_seconds)
            self._wake_event.clear()
