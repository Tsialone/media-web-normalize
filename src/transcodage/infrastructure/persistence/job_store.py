from __future__ import annotations

import logging
import threading
from datetime import datetime
from uuid import uuid4

from sqlalchemy import delete, func, select, update
from sqlalchemy.orm import aliased

from transcodage.domain.common.exceptions import JobNotFoundError
from transcodage.domain.jobs import JobStatus, JobTypeCode, TranscodeJob
from transcodage.infrastructure.persistence.database import (
    DatabaseManager,
    JobRecord,
    JobStatusHistoryRecord,
    JobTypeRecord,
    StatusRecord,
    StoredFileRecord,
    TranscodeJobRecord,
    UserRecord,
    ensure_utc,
    ensure_utc_optional,
    utcnow,
)

logger = logging.getLogger(__name__)

_DEFAULT_JOB_TYPES: dict[str, str] = {
    JobTypeCode.TRANSCODE.value: "Transcodage vidéo",
    JobTypeCode.RCLONE_UPLOAD.value: "Upload rclone",
}

_DEFAULT_JOB_STATUSES: tuple[tuple[str, str], ...] = (
    (JobStatus.PENDING.value, "En attente"),
    (JobStatus.RUNNING.value, "En cours"),
    (JobStatus.COMPLETED.value, "Terminé"),
    (JobStatus.REJECTED.value, "Rejeté"),
    (JobStatus.FAILED.value, "Échec"),
)

_SOURCE_FILE = aliased(StoredFileRecord)
_OUTPUT_FILE = aliased(StoredFileRecord)


class SQLAlchemyJobRepository:
    """Dépôt persistant thread-safe sur `job_types` / `jobs` / `transcode_jobs` / `job_statuses`."""

    def __init__(self, db: DatabaseManager) -> None:
        self._db = db
        self._lock = threading.Lock()

    @staticmethod
    def _resolve_job_type(session, code: str) -> JobTypeRecord:
        record = session.scalar(select(JobTypeRecord).where(JobTypeRecord.code == code))
        if record is not None:
            return record
        default_label = _DEFAULT_JOB_TYPES.get(
            code,
            code.replace("_", " ").title(),
        )
        record = JobTypeRecord(
            uuid=uuid4().hex,
            code=code,
            label=default_label,
            is_active=True,
            created_at=utcnow(),
        )
        session.add(record)
        session.flush()
        return record

    @staticmethod
    def _ensure_status(session, status: JobStatus) -> StatusRecord:
        existing = session.scalar(
            select(StatusRecord)
            .where(StatusRecord.entity_name == "jobs")
            .where(StatusRecord.code == status.value)
        )
        if existing is not None:
            return existing
        now = utcnow()
        for code, label in _DEFAULT_JOB_STATUSES:
            found = session.scalar(
                select(StatusRecord)
                .where(StatusRecord.entity_name == "jobs")
                .where(StatusRecord.code == code)
            )
            if found is None:
                session.add(
                    StatusRecord(
                        uuid=uuid4().hex,
                        entity_name="jobs",
                        code=code,
                        label=label,
                        created_at=now,
                    )
                )
        session.flush()
        created = session.scalar(
            select(StatusRecord)
            .where(StatusRecord.entity_name == "jobs")
            .where(StatusRecord.code == status.value)
        )
        assert created is not None
        return created

    @staticmethod
    def _append_status_history(session, db_job_id: int, db_status_id: int, changed_at: datetime) -> None:
        session.add(
            JobStatusHistoryRecord(
                uuid=uuid4().hex,
                job_id=db_job_id,
                status_id=db_status_id,
                changed_at=changed_at,
            )
        )

    @staticmethod
    def _resolve_file_pk(session, file_uuid: str | None) -> int | None:
        if file_uuid is None:
            return None
        return session.scalar(
            select(StoredFileRecord.file_id).where(StoredFileRecord.uuid == file_uuid)
        )

    def enqueue(self, job: TranscodeJob) -> TranscodeJob:
        """Insère un job normalisé (`jobs` + `transcode_jobs` + `job_statuses`) et retourne l'agrégat."""
        now = utcnow()
        created_at = ensure_utc(job.created_at) if job.created_at is not None else now
        updated_at = ensure_utc(job.updated_at) if job.updated_at is not None else created_at
        with self._lock, self._db.session_scope() as session:
            user_rec = session.scalar(select(UserRecord).where(UserRecord.uuid == job.user_id))
            assert user_rec is not None
            job_type = self._resolve_job_type(session, job.job_type_code)
            status_rec = self._ensure_status(session, job.status)
            db_source_file_id = self._resolve_file_pk(session, job.source_file_id)
            db_output_file_id = self._resolve_file_pk(session, job.output_file_id)

            job_rec = JobRecord(
                uuid=job.job_id,
                user_id=user_rec.user_id,
                job_type_id=job_type.job_type_id,
                status_id=status_rec.status_id,
                source_file_id=db_source_file_id,
                output_file_id=db_output_file_id,
                progress_percent=max(0.0, min(100.0, float(job.progress_percent))),
                progress_label=job.progress_label,
                error_message=job.error_message,
                created_at=created_at,
                updated_at=updated_at,
                expires_at=ensure_utc_optional(job.expires_at),
            )
            session.add(job_rec)
            session.flush()
            transcode_rec = TranscodeJobRecord(
                job_id=job_rec.job_id,
                preferred_audio_lang=job.preferred_audio_lang,
                processing_device=job.processing_device,
                ffmpeg_preset=job.ffmpeg_preset,
                video_crf=job.video_crf,
                action=job.action,
                web_score_percent=job.web_score_percent,
            )
            session.add(transcode_rec)
            self._append_status_history(session, job_rec.job_id, status_rec.status_id, created_at)
            session.flush()
            return self._to_domain(
                job_rec,
                transcode_rec,
                user_rec.uuid,
                job_type.uuid,
                job_type.code,
                status_rec.code,
                job.source_file_id,
                job.output_file_id,
            )

    def claim_next_pending(self) -> TranscodeJob | None:
        """Réclame atomiquement le plus ancien job `PENDING` en le passant à `RUNNING`."""
        with self._lock, self._db.session_scope() as session:
            pending_status = self._ensure_status(session, JobStatus.PENDING)
            running_status = self._ensure_status(session, JobStatus.RUNNING)
            candidate_pk = session.scalar(
                select(JobRecord.job_id)
                .where(JobRecord.status_id == pending_status.status_id)
                .order_by(JobRecord.created_at.asc(), JobRecord.job_id.asc())
                .limit(1)
            )
            if candidate_pk is None:
                return None

            now = utcnow()
            result = session.execute(
                update(JobRecord)
                .where(
                    JobRecord.job_id == candidate_pk,
                    JobRecord.status_id == pending_status.status_id,
                )
                .values(
                    status_id=running_status.status_id,
                    progress_label="Démarrage du traitement",
                    updated_at=now,
                )
            )
            if result.rowcount != 1:
                return None

            self._append_status_history(session, candidate_pk, running_status.status_id, now)
            session.flush()
            return self._load_aggregate_by_pk(session, candidate_pk)

    def update_progress(
        self,
        job_id: str,
        progress_percent: float,
        progress_label: str | None = None,
    ) -> TranscodeJob:
        """Met à jour la progression d'un job existant."""
        clamped = max(0.0, min(100.0, float(progress_percent)))
        with self._lock, self._db.session_scope() as session:
            job_rec = self._require_job_record(session, job_id)
            job_rec.progress_percent = clamped
            if progress_label is not None:
                job_rec.progress_label = progress_label
            job_rec.updated_at = utcnow()
            session.flush()
            return self._load_aggregate_by_pk(session, job_rec.job_id)

    def mark_completed(
        self,
        job_id: str,
        *,
        output_file_id: str | None = None,
        action: str | None = None,
        web_score_percent: float | None = None,
        expires_at: datetime | None = None,
    ) -> TranscodeJob:
        """Marque un job comme terminé avec succès et trace la transition."""
        with self._lock, self._db.session_scope() as session:
            job_rec = self._require_job_record(session, job_id)
            completed_status = self._ensure_status(session, JobStatus.COMPLETED)
            db_output_file_id = self._resolve_file_pk(session, output_file_id)
            now = utcnow()
            job_rec.status_id = completed_status.status_id
            job_rec.output_file_id = db_output_file_id
            job_rec.progress_percent = 100.0
            job_rec.progress_label = "Terminé"
            job_rec.error_message = None
            job_rec.updated_at = now
            job_rec.expires_at = ensure_utc_optional(expires_at)

            transcode_rec = session.get(TranscodeJobRecord, job_rec.job_id)
            if transcode_rec is not None:
                transcode_rec.action = action
                transcode_rec.web_score_percent = web_score_percent
            self._append_status_history(session, job_rec.job_id, completed_status.status_id, now)
            session.flush()
            return self._load_aggregate_by_pk(session, job_rec.job_id)

    def mark_failed(
        self,
        job_id: str,
        *,
        status: JobStatus,
        error_message: str,
        expires_at: datetime | None = None,
    ) -> TranscodeJob:
        """Marque un job comme échoué ou rejeté et trace la transition."""
        if status not in {JobStatus.FAILED, JobStatus.REJECTED}:
            raise ValueError(f"Unsupported failure status: {status}")
        with self._lock, self._db.session_scope() as session:
            job_rec = self._require_job_record(session, job_id)
            target_status = self._ensure_status(session, status)
            now = utcnow()
            job_rec.status_id = target_status.status_id
            job_rec.error_message = error_message
            job_rec.progress_label = "Rejeté" if status == JobStatus.REJECTED else "Échec"
            job_rec.updated_at = now
            if expires_at is not None:
                job_rec.expires_at = ensure_utc(expires_at)
            self._append_status_history(session, job_rec.job_id, target_status.status_id, now)
            session.flush()
            return self._load_aggregate_by_pk(session, job_rec.job_id)

    def get(self, job_id: str) -> TranscodeJob | None:
        """Retourne un job par son `uuid` externe ou `None`."""
        with self._db.session_scope() as session:
            row = session.execute(self._base_select().where(JobRecord.uuid == job_id)).first()
            return self._to_domain(*row) if row is not None else None

    def list_by_user(self, user_id: str, *, limit: int = 50) -> list[TranscodeJob]:
        """Liste les jobs d'un utilisateur du plus récent au plus ancien."""
        if limit <= 0:
            raise ValueError("limit must be positive")
        with self._db.session_scope() as session:
            rows = session.execute(
                self._base_select()
                .where(UserRecord.uuid == user_id)
                .order_by(JobRecord.created_at.desc(), JobRecord.job_id.desc())
                .limit(limit)
            ).all()
            return [self._to_domain(*row) for row in rows]

    def count_by_status(self) -> dict[JobStatus, int]:
        """Retourne le nombre de jobs par statut."""
        counts: dict[JobStatus, int] = {status: 0 for status in JobStatus}
        with self._db.session_scope() as session:
            rows = session.execute(
                select(StatusRecord.code, func.count(JobRecord.job_id))
                .join(StatusRecord, JobRecord.status_id == StatusRecord.status_id)
                .group_by(StatusRecord.code)
            ).all()
            for raw_status, total in rows:
                if raw_status in {s.value for s in JobStatus}:
                    counts[JobStatus(raw_status)] = int(total)
        return counts

    def has_active_jobs_for_file(self, file_id: str) -> bool:
        """Indique si un fichier source est référencé par un job actif (`pending`/`running`)."""
        with self._db.session_scope() as session:
            count = session.scalar(
                select(func.count(JobRecord.job_id))
                .join(StatusRecord, JobRecord.status_id == StatusRecord.status_id)
                .join(_SOURCE_FILE, JobRecord.source_file_id == _SOURCE_FILE.file_id)
                .where(_SOURCE_FILE.uuid == file_id)
                .where(StatusRecord.code.in_((JobStatus.PENDING.value, JobStatus.RUNNING.value)))
            )
            return bool(count and count > 0)

    def recover_interrupted_jobs(self) -> int:
        """Remet en `PENDING` les jobs restés `RUNNING` après un arrêt brutal."""
        with self._lock, self._db.session_scope() as session:
            running_status = self._ensure_status(session, JobStatus.RUNNING)
            pending_status = self._ensure_status(session, JobStatus.PENDING)
            running_pks = session.scalars(
                select(JobRecord.job_id).where(JobRecord.status_id == running_status.status_id)
            ).all()
            if not running_pks:
                return 0
            now = utcnow()
            result = session.execute(
                update(JobRecord)
                .where(JobRecord.job_id.in_(running_pks))
                .values(
                    status_id=pending_status.status_id,
                    progress_percent=0.0,
                    progress_label="Reprise après redémarrage",
                    updated_at=now,
                )
            )
            for jpk in running_pks:
                self._append_status_history(session, jpk, pending_status.status_id, now)
            count = int(result.rowcount or 0)
        if count:
            logger.warning("Recovered %d interrupted RUNNING job(s) back to PENDING", count)
        return count

    def list_expired_jobs(self, *, now: datetime | None = None) -> list[TranscodeJob]:
        """Retourne les jobs dont la date d'expiration `expires_at` est dépassée."""
        cutoff = ensure_utc(now) if now is not None else utcnow()
        with self._db.session_scope() as session:
            rows = session.execute(
                self._base_select()
                .where(JobRecord.expires_at.is_not(None))
                .where(JobRecord.expires_at <= cutoff)
                .order_by(JobRecord.expires_at.asc())
            ).all()
            return [self._to_domain(*row) for row in rows]

    def delete_job(self, job_id: str) -> bool:
        """Supprime un job (`transcode_jobs` et `job_statuses` en cascade)."""
        with self._lock, self._db.session_scope() as session:
            db_job_id = session.scalar(select(JobRecord.job_id).where(JobRecord.uuid == job_id))
            if db_job_id is None:
                return False
            session.execute(delete(JobStatusHistoryRecord).where(JobStatusHistoryRecord.job_id == db_job_id))
            session.execute(delete(TranscodeJobRecord).where(TranscodeJobRecord.job_id == db_job_id))
            result = session.execute(delete(JobRecord).where(JobRecord.job_id == db_job_id))
            return bool(result.rowcount)

    @staticmethod
    def _base_select():
        return (
            select(
                JobRecord,
                TranscodeJobRecord,
                UserRecord.uuid,
                JobTypeRecord.uuid,
                JobTypeRecord.code,
                StatusRecord.code,
                _SOURCE_FILE.uuid,
                _OUTPUT_FILE.uuid,
            )
            .join(UserRecord, JobRecord.user_id == UserRecord.user_id)
            .join(JobTypeRecord, JobRecord.job_type_id == JobTypeRecord.job_type_id)
            .join(StatusRecord, JobRecord.status_id == StatusRecord.status_id)
            .outerjoin(TranscodeJobRecord, JobRecord.job_id == TranscodeJobRecord.job_id)
            .outerjoin(_SOURCE_FILE, JobRecord.source_file_id == _SOURCE_FILE.file_id)
            .outerjoin(_OUTPUT_FILE, JobRecord.output_file_id == _OUTPUT_FILE.file_id)
        )

    @staticmethod
    def _require_job_record(session, job_uuid: str) -> JobRecord:
        record = session.scalar(select(JobRecord).where(JobRecord.uuid == job_uuid))
        if record is None:
            raise JobNotFoundError(f"Unknown job '{job_uuid}'")
        return record

    def _load_aggregate_by_pk(self, session, db_job_id: int) -> TranscodeJob:
        row = session.execute(
            self._base_select().where(JobRecord.job_id == db_job_id)
        ).first()
        if row is None:
            raise JobNotFoundError(f"Unknown job pk '{db_job_id}'")
        return self._to_domain(*row)

    @staticmethod
    def _to_domain(
        job_rec: JobRecord,
        transcode_rec: TranscodeJobRecord | None,
        user_uuid: str,
        job_type_uuid: str,
        job_type_code: str,
        status_code: str,
        source_file_uuid: str | None,
        output_file_uuid: str | None,
    ) -> TranscodeJob:
        """Convertit les lignes ORM normalisées en agrégat domaine `TranscodeJob`."""
        return TranscodeJob(
            job_id=job_rec.uuid,
            user_id=user_uuid,
            job_type_id=job_type_uuid,
            job_type_code=job_type_code,
            status=JobStatus(status_code),
            source_file_id=source_file_uuid,
            output_file_id=output_file_uuid,
            progress_percent=float(job_rec.progress_percent),
            progress_label=job_rec.progress_label,
            error_message=job_rec.error_message,
            preferred_audio_lang=(
                transcode_rec.preferred_audio_lang if transcode_rec is not None else None
            ),
            processing_device=(
                transcode_rec.processing_device if transcode_rec is not None else "auto"
            ),
            ffmpeg_preset=(
                transcode_rec.ffmpeg_preset if transcode_rec is not None else "faster"
            ),
            video_crf=transcode_rec.video_crf if transcode_rec is not None else 20,
            action=transcode_rec.action if transcode_rec is not None else None,
            web_score_percent=(
                transcode_rec.web_score_percent if transcode_rec is not None else None
            ),
            created_at=ensure_utc(job_rec.created_at),
            updated_at=ensure_utc(job_rec.updated_at),
            expires_at=ensure_utc_optional(job_rec.expires_at),
        )
