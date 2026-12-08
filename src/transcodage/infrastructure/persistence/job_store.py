from __future__ import annotations

from datetime import datetime
import logging
from pathlib import Path
import threading

from sqlalchemy import delete, func, select, update

from transcodage.domain.common.exceptions import JobNotFoundError, JobStateConflictError
from transcodage.domain.jobs import JobStatus, TranscodeJob
from transcodage.infrastructure.persistence.database import (
    DatabaseManager,
    TranscodeJobRecord,
    ensure_utc,
    ensure_utc_optional,
    utcnow,
)

logger = logging.getLogger(__name__)


class SQLAlchemyJobRepository:
    """Dépôt persistant thread-safe de la file de jobs de transcodage."""

    def __init__(self, db: DatabaseManager) -> None:
        """Initialise le dépôt de jobs avec verrouillage interne pour SQLite."""
        self._db = db
        self._lock = threading.Lock()

    def enqueue(self, job: TranscodeJob) -> TranscodeJob:
        """Insère un nouveau job en base et retourne son état persisté."""
        now = utcnow()
        created_at = ensure_utc(job.created_at) if job.created_at is not None else now
        updated_at = ensure_utc(job.updated_at) if job.updated_at is not None else created_at
        record = TranscodeJobRecord(
            job_id=job.job_id,
            user_id=job.user_id,
            source_file_id=job.source_file_id,
            output_file_id=job.output_file_id,
            source_filename=job.source_filename,
            input_path=str(job.input_path),
            output_path=str(job.output_path) if job.output_path is not None else None,
            status=job.status.value,
            progress_percent=max(0.0, min(100.0, float(job.progress_percent))),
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
            created_at=created_at,
            updated_at=updated_at,
            expires_at=ensure_utc_optional(job.expires_at),
        )
        with self._lock, self._db.session_scope() as session:
            session.add(record)
            session.flush()
            return self._to_domain(record)

    def update_upload_bytes(
        self,
        job_id: str,
        input_size_bytes: int,
        progress_label: str = "Upload en cours",
    ) -> TranscodeJob:
        """Met à jour la taille reçue pendant un upload par morceaux."""
        with self._lock, self._db.session_scope() as session:
            record = self._require_record(session, job_id)
            if record.status != JobStatus.UPLOADING.value:
                raise JobStateConflictError(
                    f"Job '{job_id}' is not uploading (status={record.status})"
                )
            record.input_size_bytes = int(input_size_bytes)
            record.progress_label = progress_label
            record.updated_at = utcnow()
            session.flush()
            return self._to_domain(record)

    def mark_upload_committed(self, job_id: str, *, input_size_bytes: int) -> TranscodeJob:
        """Passe un job `UPLOADING` à `PENDING` dès que tous les morceaux sont reçus."""
        with self._lock, self._db.session_scope() as session:
            record = self._require_record(session, job_id)
            if record.status != JobStatus.UPLOADING.value:
                raise JobStateConflictError(
                    f"Job '{job_id}' cannot be committed from status '{record.status}'"
                )
            record.status = JobStatus.PENDING.value
            record.input_size_bytes = int(input_size_bytes)
            record.progress_percent = 0.0
            record.progress_label = "En attente"
            record.updated_at = utcnow()
            session.flush()
            return self._to_domain(record)

    def claim_next_pending(self) -> TranscodeJob | None:
        """Réclame atomiquement le plus ancien job `PENDING` en le passant à `RUNNING`."""
        with self._lock, self._db.session_scope() as session:
            candidate_id = session.scalar(
                select(TranscodeJobRecord.job_id)
                .where(TranscodeJobRecord.status == JobStatus.PENDING.value)
                .order_by(TranscodeJobRecord.created_at.asc(), TranscodeJobRecord.job_id.asc())
                .limit(1)
            )
            if candidate_id is None:
                return None

            now = utcnow()
            result = session.execute(
                update(TranscodeJobRecord)
                .where(
                    TranscodeJobRecord.job_id == candidate_id,
                    TranscodeJobRecord.status == JobStatus.PENDING.value,
                )
                .values(
                    status=JobStatus.RUNNING.value,
                    progress_label="Démarrage du traitement",
                    updated_at=now,
                )
            )
            if result.rowcount != 1:
                return None

            record = session.get(TranscodeJobRecord, candidate_id)
            return self._to_domain(record) if record is not None else None

    def update_progress(
        self,
        job_id: str,
        progress_percent: float,
        progress_label: str | None = None,
    ) -> TranscodeJob:
        """Met à jour la progression d'un job existant."""
        clamped = max(0.0, min(100.0, float(progress_percent)))
        with self._lock, self._db.session_scope() as session:
            record = self._require_record(session, job_id)
            record.progress_percent = clamped
            if progress_label is not None:
                record.progress_label = progress_label
            record.updated_at = utcnow()
            session.flush()
            return self._to_domain(record)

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
        """Marque un job comme terminé avec succès et enregistre les métadonnées finales."""
        with self._lock, self._db.session_scope() as session:
            record = self._require_record(session, job_id)
            record.status = JobStatus.COMPLETED.value
            record.output_path = str(output_path)
            record.output_file_id = output_file_id
            record.action = action
            record.output_size_bytes = output_size_bytes
            record.web_score_percent = web_score_percent
            record.progress_percent = 100.0
            record.progress_label = "Terminé"
            record.error_message = None
            record.updated_at = utcnow()
            record.expires_at = ensure_utc_optional(expires_at)
            session.flush()
            return self._to_domain(record)

    def mark_failed(
        self,
        job_id: str,
        *,
        status: JobStatus,
        error_message: str,
        expires_at: datetime | None = None,
    ) -> TranscodeJob:
        """Marque un job comme échoué ou rejeté."""
        if status not in {JobStatus.FAILED, JobStatus.REJECTED}:
            raise ValueError(f"Unsupported failure status: {status}")
        with self._lock, self._db.session_scope() as session:
            record = self._require_record(session, job_id)
            record.status = status.value
            record.error_message = error_message
            record.progress_label = "Rejeté" if status == JobStatus.REJECTED else "Échec"
            record.updated_at = utcnow()
            if expires_at is not None:
                record.expires_at = ensure_utc(expires_at)
            session.flush()
            return self._to_domain(record)

    def get(self, job_id: str) -> TranscodeJob | None:
        """Retourne un job par son identifiant ou `None`."""
        with self._db.session_scope() as session:
            record = session.get(TranscodeJobRecord, job_id)
            return self._to_domain(record) if record is not None else None

    def list_by_user(self, user_id: str, *, limit: int = 50) -> list[TranscodeJob]:
        """Liste les jobs d'un utilisateur du plus récent au plus ancien."""
        if limit <= 0:
            raise ValueError("limit must be positive")
        with self._db.session_scope() as session:
            records = session.scalars(
                select(TranscodeJobRecord)
                .where(TranscodeJobRecord.user_id == user_id)
                .order_by(TranscodeJobRecord.created_at.desc(), TranscodeJobRecord.job_id.desc())
                .limit(limit)
            ).all()
            return [self._to_domain(record) for record in records]

    def count_by_status(self) -> dict[JobStatus, int]:
        """Retourne le nombre de jobs par statut."""
        counts: dict[JobStatus, int] = {status: 0 for status in JobStatus}
        with self._db.session_scope() as session:
            rows = session.execute(
                select(TranscodeJobRecord.status, func.count(TranscodeJobRecord.job_id))
                .group_by(TranscodeJobRecord.status)
            ).all()
            for raw_status, total in rows:
                counts[JobStatus(raw_status)] = int(total)
        return counts

    def has_active_jobs_for_file(self, file_id: str) -> bool:
        """Indique si un fichier source est référencé par un job actif (`pending`/`running`)."""
        with self._db.session_scope() as session:
            count = session.scalar(
                select(func.count(TranscodeJobRecord.job_id))
                .where(TranscodeJobRecord.source_file_id == file_id)
                .where(
                    TranscodeJobRecord.status.in_(
                        (JobStatus.UPLOADING.value, JobStatus.PENDING.value, JobStatus.RUNNING.value)
                    )
                )
            )
            return bool(count and count > 0)

    def recover_interrupted_jobs(self) -> int:
        """Remet en `PENDING` les jobs restés `RUNNING` après un arrêt brutal."""
        with self._lock, self._db.session_scope() as session:
            result = session.execute(
                update(TranscodeJobRecord)
                .where(TranscodeJobRecord.status == JobStatus.RUNNING.value)
                .values(
                    status=JobStatus.PENDING.value,
                    progress_percent=0.0,
                    progress_label="Reprise après redémarrage",
                    updated_at=utcnow(),
                )
            )
            count = int(result.rowcount or 0)
        if count:
            logger.warning("Recovered %d interrupted RUNNING job(s) back to PENDING", count)
        return count

    def list_expired_jobs(self, *, now: datetime | None = None) -> list[TranscodeJob]:
        """Retourne les jobs dont la date d'expiration `expires_at` est dépassée."""
        cutoff = ensure_utc(now) if now is not None else utcnow()
        with self._db.session_scope() as session:
            records = session.scalars(
                select(TranscodeJobRecord)
                .where(TranscodeJobRecord.expires_at.is_not(None))
                .where(TranscodeJobRecord.expires_at <= cutoff)
                .order_by(TranscodeJobRecord.expires_at.asc())
            ).all()
            return [self._to_domain(record) for record in records]

    def delete_job(self, job_id: str) -> bool:
        """Supprime un job de la base et indique si une ligne a été retirée."""
        with self._lock, self._db.session_scope() as session:
            result = session.execute(
                delete(TranscodeJobRecord).where(TranscodeJobRecord.job_id == job_id)
            )
            return bool(result.rowcount)

    @staticmethod
    def _require_record(session, job_id: str) -> TranscodeJobRecord:
        record = session.get(TranscodeJobRecord, job_id)
        if record is None:
            raise JobNotFoundError(f"Unknown job '{job_id}'")
        return record

    @staticmethod
    def _to_domain(record: TranscodeJobRecord) -> TranscodeJob:
        """Convertit une ligne ORM en entité domaine `TranscodeJob`."""
        return TranscodeJob(
            job_id=record.job_id,
            user_id=record.user_id,
            source_file_id=record.source_file_id,
            output_file_id=record.output_file_id,
            source_filename=record.source_filename,
            input_path=Path(record.input_path),
            output_path=Path(record.output_path) if record.output_path is not None else None,
            status=JobStatus(record.status),
            progress_percent=float(record.progress_percent),
            progress_label=record.progress_label,
            action=record.action,
            preferred_audio_lang=record.preferred_audio_lang,
            processing_device=record.processing_device,
            ffmpeg_preset=record.ffmpeg_preset,
            video_crf=int(record.video_crf),
            segment_minutes=int(record.segment_minutes),
            parts_spec=record.parts_spec,
            error_message=record.error_message,
            input_size_bytes=int(record.input_size_bytes),
            output_size_bytes=int(record.output_size_bytes)
            if record.output_size_bytes is not None
            else None,
            web_score_percent=float(record.web_score_percent)
            if record.web_score_percent is not None
            else None,
            created_at=ensure_utc(record.created_at),
            updated_at=ensure_utc(record.updated_at),
            expires_at=ensure_utc_optional(record.expires_at),
        )
