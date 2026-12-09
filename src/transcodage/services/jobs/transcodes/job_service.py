from __future__ import annotations

import logging
from uuid import uuid4

from transcodage.domain.common import (
    InvalidMediaError,
    JobNotFoundError,
    StorageBackend,
    StoredFileNotFoundError,
)
from transcodage.domain.files import FileReadStore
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
    """Cas d'usage métier de soumission, consultation et suppression des jobs asynchrones."""

    def __init__(
        self,
        read_store: JobReadStore,
        write_store: JobWriteStore,
        notifier: JobQueueNotifier,
        storage: StorageBackend | None = None,
        file_read_store: FileReadStore | None = None,
    ) -> None:
        self._read_store = read_store
        self._write_store = write_store
        self._storage = storage
        self._notifier = notifier
        self._file_read_store = file_read_store

    def create_from_file(
        self,
        user: User,
        *,
        file_id: str,
        parameters: JobParameters | None = None,
    ) -> TranscodeJob:
        """Crée un job de transcodage à partir d'un fichier vidéo prêt dans `files`."""
        user.ensure_active()
        if self._file_read_store is None:
            raise InvalidMediaError("File store is not configured")

        stored_file = self._file_read_store.get(file_id)
        if stored_file is None:
            raise StoredFileNotFoundError(f"File '{file_id}' not found")
        stored_file.assert_owned_by(user)
        stored_file.ensure_video()

        job = TranscodeJob.create_pending(
            job_id=uuid4().hex,
            user=user,
            source_file_id=stored_file.file_id,
            parameters=parameters or JobParameters(),
        )
        created = self._write_store.enqueue(job)
        self._notifier.notify()
        logger.info(
            "Submitted job_id=%s (%s) from file_id=%s for user_id=%s",
            created.job_id,
            created.job_type_code,
            stored_file.file_id,
            user.user_id,
        )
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

    def delete_owned_job(self, user: User, job_id: str) -> None:
        """Supprime un job non actif."""
        job = self.get_owned_job(user, job_id)
        job.ensure_deletable()
        self._write_store.delete_job(job.job_id)
        logger.info("Deleted job_id=%s by user_id=%s", job.job_id, user.user_id)

    def queue_metrics(self) -> dict[JobStatus, int]:
        """Retourne la profondeur de la file par statut."""
        return self._read_store.count_by_status()
