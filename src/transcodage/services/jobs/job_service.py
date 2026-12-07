from __future__ import annotations

import logging
from pathlib import Path
from typing import BinaryIO
from uuid import uuid4

from transcodage.domain.common import JobNotFoundError, StorageBackend
from transcodage.domain.jobs import (
    JobParameters,
    JobQueueNotifier,
    JobReadStore,
    JobStatus,
    JobWriteStore,
    TranscodeJob,
)
from transcodage.domain.users import User

logger = logging.getLogger(__name__)


class JobService:
    """Cas d'usage métier de soumission, consultation et suppression des jobs vidéo."""

    def __init__(
        self,
        read_store: JobReadStore,
        write_store: JobWriteStore,
        storage: StorageBackend,
        notifier: JobQueueNotifier,
    ) -> None:
        self._read_store = read_store
        self._write_store = write_store
        self._storage = storage
        self._notifier = notifier

    def submit_upload(
        self,
        user: User,
        *,
        filename: str,
        stream: BinaryIO,
        parameters: JobParameters,
    ) -> TranscodeJob:
        """Valide les paramètres, sauvegarde le flux uploadé et enfile le job."""
        user.ensure_active()
        job_id = uuid4().hex
        input_path, size_bytes = self._storage.save_upload(job_id, filename, stream)
        try:
            job = TranscodeJob.create_pending(
                job_id=job_id,
                user=user,
                source_filename=filename,
                input_path=input_path,
                input_size_bytes=size_bytes,
                parameters=parameters,
            )
            created = self._write_store.enqueue(job)
        except Exception:
            self._storage.delete_input_dir(job_id)
            raise

        self._notifier.notify()
        logger.info("Submitted transcoding job_id=%s for user_id=%s", created.job_id, user.user_id)
        return created

    def list_user_jobs(self, user: User, *, limit: int = 50) -> list[TranscodeJob]:
        """Liste les jobs appartenant uniquement à l'utilisateur courant."""
        user.ensure_active()
        return self._read_store.list_by_user(user.user_id, limit=limit)

    def get_owned_job(self, user: User, job_id: str) -> TranscodeJob:
        """Retourne un job après vérification stricte d'existence et de propriété."""
        job = self._read_store.get(job_id)
        if job is None:
            raise JobNotFoundError(f"Job '{job_id}' not found")
        job.assert_owned_by(user)
        return job

    def get_download_target(self, user: User, job_id: str) -> tuple[Path, str]:
        """Retourne le chemin disque et le nom de téléchargement d'un job terminé."""
        job = self.get_owned_job(user, job_id)
        return job.ensure_downloadable()

    def delete_owned_job(self, user: User, job_id: str) -> None:
        """Supprime un job non actif et purge ses fichiers associés."""
        job = self.get_owned_job(user, job_id)
        job.ensure_deletable()
        self._storage.delete_job_files(job.job_id, output_path=job.output_path)
        self._write_store.delete_job(job.job_id)
        logger.info("Deleted job_id=%s by user_id=%s", job.job_id, user.user_id)

    def queue_metrics(self) -> dict[JobStatus, int]:
        """Retourne la profondeur de la file par statut."""
        return self._read_store.count_by_status()
