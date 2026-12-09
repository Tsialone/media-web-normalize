from __future__ import annotations

import logging
from datetime import timedelta
from pathlib import Path
from uuid import uuid4

from transcodage.domain.common import (
    FileStateConflictError,
    InvalidMediaError,
    PaginatedResult,
    StorageBackend,
    StoredFileNotFoundError,
)
from transcodage.domain.files import (
    FileReadStore,
    FileStatusHistoryEntry,
    FileType,
    FileWriteStore,
    StoredFile,
)
from transcodage.domain.jobs import JobReadStore
from transcodage.domain.users import User
from transcodage.infrastructure.persistence.database import utcnow

logger = logging.getLogger(__name__)


class FileService:
    """Cas d'usage métier de gestion des fichiers (`files`) et d'upload asynchrone."""

    def __init__(
        self,
        read_store: FileReadStore,
        write_store: FileWriteStore,
        job_read_store: JobReadStore,
        storage: StorageBackend,
        *,
        file_retention_hours: int = 24,
    ) -> None:
        self._read_store = read_store
        self._write_store = write_store
        self._job_read_store = job_read_store
        self._storage = storage
        self._file_retention_hours = int(file_retention_hours)

    def init_upload(
        self,
        user: User,
        *,
        filename: str,
        file_type: FileType | str | None = None,
        mime_type: str | None = None,
    ) -> StoredFile:
        """Initialise un fichier en phase `uploading` sans déclencher de transcodage."""
        user.ensure_active()
        file_id = uuid4().hex
        storage_path = self._storage.prepare_file_upload_target(file_id, filename)
        try:
            stored_file = StoredFile.create_uploading(
                file_id=file_id,
                user=user,
                original_filename=filename,
                storage_path=storage_path,
                file_type=file_type,
                mime_type=mime_type,
            )
            created = self._write_store.create(stored_file)
        except ValueError as exc:
            self._storage.delete_file_dir(file_id)
            raise InvalidMediaError(str(exc)) from exc
        except Exception:
            self._storage.delete_file_dir(file_id)
            raise

        logger.info(
            "Initialized async file upload file_id=%s type=%s for user_id=%s",
            created.file_id,
            created.file_type.value,
            user.user_id,
        )
        return created

    def prepare_owned_upload_target(self, user: User, file_id: str) -> StoredFile:
        """Vérifie propriété et statut `uploading` avant écriture streamée."""
        stored_file = self.get_owned_file(user, file_id)
        stored_file.ensure_uploadable()
        return stored_file

    def write_stream_chunk(
        self,
        stored_file: StoredFile,
        data: bytes,
        *,
        offset: int | None = None,
        refresh_record: bool = False,
    ) -> int:
        """Écrit un bloc binaire sur disque avec contrôle d'offset et plafond de taille."""
        total_bytes = self._storage.append_upload_chunk(
            stored_file.storage_path,
            data,
            expected_offset=offset,
        )
        if refresh_record:
            self._write_store.update_upload_bytes(stored_file.file_id, total_bytes)
        return total_bytes

    def refresh_upload_bytes(self, file_id: str, total_bytes: int) -> StoredFile:
        """Met à jour la taille reçue sur la fiche `files`."""
        return self._write_store.update_upload_bytes(file_id, total_bytes)

    def commit_upload(self, user: User, *, file_id: str) -> StoredFile:
        """Finalise l'upload (`status=ready`) avec TTL configurable, sans transcodage."""
        stored_file = self.get_owned_file(user, file_id)
        stored_file.ensure_uploadable()
        _, size_bytes = self._storage.finalize_upload(stored_file.storage_path)
        expires_at = utcnow() + timedelta(hours=self._file_retention_hours)
        committed = self._write_store.mark_ready(
            file_id,
            size_bytes=size_bytes,
            expires_at=expires_at,
        )
        logger.info(
            "Committed file_id=%s (%d bytes, type=%s) for user_id=%s",
            committed.file_id,
            size_bytes,
            committed.file_type.value,
            user.user_id,
        )
        return committed

    def list_user_files(
        self,
        user: User,
        *,
        file_type: FileType | None = None,
        limit: int = 50,
    ) -> list[StoredFile]:
        """Liste les fichiers appartenant à l'utilisateur authentifié."""
        user.ensure_active()
        return self._read_store.list_by_user(
            user.user_id,
            file_type=file_type,
            limit=limit,
        )

    def list_user_files_paginated(
        self,
        user: User,
        *,
        file_filter: object | None = None,
        page: int = 1,
        size: int = 50,
        paginated: bool = True,
    ) -> PaginatedResult[StoredFile]:
        """Liste et filtre avec pagination optionnelle les fichiers de l'utilisateur."""
        user.ensure_active()
        return self._read_store.list_by_user_paginated(
            user.user_id,
            file_filter=file_filter,
            page=page,
            size=size,
            paginated=paginated,
        )

    def list_file_statuses_paginated(
        self,
        user: User,
        *,
        file_id: str,
        page: int = 1,
        size: int = 50,
        paginated: bool = True,
    ) -> PaginatedResult[FileStatusHistoryEntry]:
        """Retourne l'historique des statuts d'un fichier appartenant à l'utilisateur."""
        self.get_owned_file(user, file_id)
        return self._read_store.list_status_history_paginated(
            file_id,
            page=page,
            size=size,
            paginated=paginated,
        )

    def get_owned_file(self, user: User, file_id: str) -> StoredFile:
        """Retourne un fichier après vérification stricte d'existence et de propriété."""
        stored_file = self._read_store.get(file_id)
        if stored_file is None:
            raise StoredFileNotFoundError(f"File '{file_id}' not found")
        stored_file.assert_owned_by(user)
        return stored_file

    def get_download_target(self, user: User, file_id: str) -> tuple[Path, str, str]:
        """Retourne `(chemin, filename, mime_type)` d'un fichier prêt."""
        stored_file = self.get_owned_file(user, file_id)
        return stored_file.ensure_downloadable()

    def delete_owned_file(self, user: User, file_id: str) -> None:
        """Supprime un fichier possédé s'il n'est utilisé par aucun job actif."""
        stored_file = self.get_owned_file(user, file_id)
        if self._job_read_store.has_active_jobs_for_file(file_id):
            raise FileStateConflictError(
                f"Cannot delete file '{file_id}' while a transcode job is active"
            )
        self._storage.delete_stored_file(stored_file.file_id, storage_path=stored_file.storage_path)
        self._write_store.delete_file(stored_file.file_id)
        logger.info("Deleted file_id=%s by user_id=%s", stored_file.file_id, user.user_id)
