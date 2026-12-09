from __future__ import annotations

from datetime import datetime
from typing import Protocol

from transcodage.domain.common.pagination import PaginatedResult
from transcodage.domain.files.entities import FileStatusHistoryEntry, FileType, StoredFile
from transcodage.domain.files.specifications import FileSpecifications


class FileReadStore(Protocol):
    """Port de lecture des fichiers stockés."""

    def get(self, file_id: str) -> StoredFile | None:
        ...

    def list_by_user(
        self,
        user_id: str,
        *,
        file_type: FileType | None = None,
        limit: int = 50,
    ) -> list[StoredFile]:
        ...

    def list_by_user_paginated(
        self,
        user_id: str,
        *,
        file_filter: object | None = None,
        page: int = 1,
        size: int = 50,
        paginated: bool = True,
    ) -> PaginatedResult[StoredFile]:
        ...

    def list_status_history_paginated(
        self,
        file_id: str,
        *,
        page: int = 1,
        size: int = 50,
        paginated: bool = True,
    ) -> PaginatedResult[FileStatusHistoryEntry]:
        ...


class FileWriteStore(Protocol):
    """Port d'écriture et de cycle de vie des fichiers stockés."""

    def create(self, stored_file: StoredFile) -> StoredFile:
        ...

    def update_upload_bytes(self, file_id: str, size_bytes: int) -> StoredFile:
        ...

    def mark_ready(
        self,
        file_id: str,
        *,
        size_bytes: int,
        expires_at: datetime | None,
    ) -> StoredFile:
        ...

    def mark_failed(self, file_id: str) -> StoredFile:
        ...

    def list_expired_files(self, *, now: datetime | None = None) -> list[StoredFile]:
        ...

    def delete_file(self, file_id: str) -> bool:
        ...


class FileSpecificationsRepository(Protocol):
    """Port de lecture et mise en cache persistante des spécifications d'un fichier."""

    def get_by_file_id(self, file_id: str) -> FileSpecifications | None:
        ...

    def upsert(self, specs: FileSpecifications) -> FileSpecifications:
        ...

    def delete_by_file_id(self, file_id: str) -> bool:
        ...
