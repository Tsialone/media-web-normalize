from __future__ import annotations

import logging
from pathlib import Path
from typing import BinaryIO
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
    """Cas d'usage métier de soumission, consultation et suppression des jobs vidéo."""

    def __init__(
        self,
        read_store: JobReadStore,
        write_store: JobWriteStore,
        storage: StorageBackend,
        notifier: JobQueueNotifier,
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
        parameters: JobParameters,
    ) -> TranscodeJob:
        """Crée un job asynchrone à partir d'un fichier vidéo déjà uploadé (`files`)."""
        user.ensure_active()
        if self._file_read_store is None:
            raise InvalidMediaError("File store is not configured")

        stored_file = self._file_read_store.get(file_id)
        if stored_file is None:
            raise StoredFileNotFoundError(f"File '{file_id}' not found")
        stored_file.assert_owned_by(user)
        input_path = stored_file.ensure_video()

        job = TranscodeJob.create_pending(
            job_id=uuid4().hex,
            user=user,
            source_filename=stored_file.original_filename,
            input_path=input_path,
            input_size_bytes=stored_file.size_bytes,
            parameters=parameters,
            source_file_id=stored_file.file_id,
        )
        created = self._write_store.enqueue(job)
        self._notifier.notify()
        logger.info(
            "Submitted transcoding job_id=%s from file_id=%s for user_id=%s",
            created.job_id,
            stored_file.file_id,
            user.user_id,
        )
        return created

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

    def init_chunked_upload(
        self,
        user: User,
        *,
        filename: str,
        parameters: JobParameters,
    ) -> TranscodeJob:
        """Initialise un job en phase `UPLOADING` sans attendre de binaire."""
        user.ensure_active()
        job_id = uuid4().hex
        input_path = self._storage.prepare_upload_target(job_id, filename)
        try:
            job = TranscodeJob.create_uploading(
                job_id=job_id,
                user=user,
                source_filename=filename,
                input_path=input_path,
                parameters=parameters,
            )
            created = self._write_store.enqueue(job)
        except Exception:
            self._storage.delete_input_dir(job_id)
            raise

        logger.info("Initialized chunked upload job_id=%s for user_id=%s", created.job_id, user.user_id)
        return created

    def append_upload_chunk(
        self,
        user: User,
        *,
        job_id: str,
        data: bytes,
        offset: int | None = None,
        refresh_record: bool = True,
    ) -> int:
        """Ajoute un morceau binaire sur un job `UPLOADING` appartenant à l'utilisateur."""
        job = self.get_owned_job(user, job_id)
        job.ensure_uploadable()
        return self.write_stream_chunk(
            job,
            data,
            offset=offset,
            refresh_record=refresh_record,
        )

    def write_stream_chunk(
        self,
        job: TranscodeJob,
        data: bytes,
        *,
        offset: int | None = None,
        refresh_record: bool = False,
    ) -> int:
        """Écrit un bloc déjà autorisé sans repasser par les vérifications DB à chaque chunk."""
        total_bytes = self._storage.append_upload_chunk(
            job.input_path,
            data,
            expected_offset=offset,
        )
        if refresh_record:
            self._write_store.update_upload_bytes(job.job_id, total_bytes)
        return total_bytes

    def prepare_owned_upload_target(self, user: User, job_id: str) -> TranscodeJob:
        """Vérifie propriété et statut `UPLOADING` avant streaming asynchrone."""
        job = self.get_owned_job(user, job_id)
        job.ensure_uploadable()
        return job

    def refresh_upload_bytes(self, job_id: str, total_bytes: int) -> TranscodeJob:
        """Met à jour la taille reçue après écriture streamée."""
        return self._write_store.update_upload_bytes(job_id, total_bytes)

    def commit_chunked_upload(self, user: User, *, job_id: str) -> TranscodeJob:
        """Finalise l'upload chunké/streamé et réveille le worker."""
        job = self.get_owned_job(user, job_id)
        job.ensure_uploadable()
        _, size_bytes = self._storage.finalize_upload(job.input_path)
        committed = self._write_store.mark_upload_committed(job_id, input_size_bytes=size_bytes)
        self._notifier.notify()
        logger.info(
            "Committed chunked upload job_id=%s (%d bytes) for user_id=%s",
            job_id,
            size_bytes,
            user.user_id,
        )
        return committed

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
        """Supprime un job non actif et nettoie uniquement ses artefacts transitoires."""
        job = self.get_owned_job(user, job_id)
        job.ensure_deletable()
        if job.source_file_id is None:
            output_to_delete = job.output_path if job.output_file_id is None else None
            self._storage.delete_job_files(job.job_id, output_path=output_to_delete)
        elif job.output_file_id is None and job.output_path is not None:
            self._storage.delete_job_files(job.job_id, output_path=job.output_path)
        self._write_store.delete_job(job.job_id)
        logger.info("Deleted job_id=%s by user_id=%s", job.job_id, user.user_id)

    def queue_metrics(self) -> dict[JobStatus, int]:
        """Retourne la profondeur de la file par statut."""
        return self._read_store.count_by_status()
