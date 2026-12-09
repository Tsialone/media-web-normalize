from __future__ import annotations

from datetime import datetime
from pathlib import Path
import threading

from fastapi_pagination import Params
from fastapi_pagination.ext.sqlalchemy import paginate
from sqlalchemy import delete, select

from transcodage.domain.common.exceptions import FileStateConflictError, StoredFileNotFoundError
from transcodage.domain.common.pagination import PaginatedResult
from transcodage.domain.files import FileRole, FileStatus, FileType, StoredFile
from transcodage.infrastructure.persistence.database import (
    DatabaseManager,
    StoredFileRecord,
    ensure_utc,
    ensure_utc_optional,
    utcnow,
)


class SQLAlchemyFileRepository:
    """Dépôt persistant thread-safe des fichiers utilisateur et sorties générées."""

    def __init__(self, db: DatabaseManager) -> None:
        self._db = db
        self._lock = threading.Lock()

    def create(self, stored_file: StoredFile) -> StoredFile:
        """Persiste une nouvelle entrée dans la table `files`."""
        now = utcnow()
        created_at = ensure_utc(stored_file.created_at) if stored_file.created_at is not None else now
        updated_at = ensure_utc(stored_file.updated_at) if stored_file.updated_at is not None else created_at
        record = StoredFileRecord(
            file_id=stored_file.file_id,
            user_id=stored_file.user_id,
            original_filename=stored_file.original_filename,
            file_type=stored_file.file_type.value,
            role=stored_file.role.value,
            mime_type=stored_file.mime_type,
            storage_path=str(stored_file.storage_path),
            size_bytes=int(stored_file.size_bytes),
            status=stored_file.status.value,
            source_file_id=stored_file.source_file_id,
            created_at=created_at,
            updated_at=updated_at,
            expires_at=ensure_utc_optional(stored_file.expires_at),
        )
        with self._lock, self._db.session_scope() as session:
            session.add(record)
            session.flush()
            return self._to_domain(record)

    def update_upload_bytes(self, file_id: str, size_bytes: int) -> StoredFile:
        """Met à jour la taille reçue durant un upload asynchrone."""
        with self._lock, self._db.session_scope() as session:
            record = self._require_record(session, file_id)
            if record.status != FileStatus.UPLOADING.value:
                raise FileStateConflictError(
                    f"File '{file_id}' is not uploading (status={record.status})"
                )
            record.size_bytes = int(size_bytes)
            record.updated_at = utcnow()
            session.flush()
            return self._to_domain(record)

    def mark_ready(
        self,
        file_id: str,
        *,
        size_bytes: int,
        expires_at: datetime | None,
    ) -> StoredFile:
        """Finalise un fichier en le passant au statut `ready`."""
        with self._lock, self._db.session_scope() as session:
            record = self._require_record(session, file_id)
            if record.status != FileStatus.UPLOADING.value:
                raise FileStateConflictError(
                    f"File '{file_id}' cannot be committed from status '{record.status}'"
                )
            record.status = FileStatus.READY.value
            record.size_bytes = int(size_bytes)
            record.expires_at = ensure_utc_optional(expires_at)
            record.updated_at = utcnow()
            session.flush()
            return self._to_domain(record)

    def mark_failed(self, file_id: str) -> StoredFile:
        """Marque un fichier en échec si son upload a avorté."""
        with self._lock, self._db.session_scope() as session:
            record = self._require_record(session, file_id)
            record.status = FileStatus.FAILED.value
            record.updated_at = utcnow()
            session.flush()
            return self._to_domain(record)

    def get(self, file_id: str) -> StoredFile | None:
        """Retourne un fichier par son identifiant ou `None`."""
        with self._db.session_scope() as session:
            record = session.get(StoredFileRecord, file_id)
            return self._to_domain(record) if record is not None else None

    def list_by_user(
        self,
        user_id: str,
        *,
        file_type: FileType | None = None,
        role: FileRole | None = None,
        limit: int = 50,
    ) -> list[StoredFile]:
        """Liste les fichiers d'un utilisateur du plus récent au plus ancien."""
        if limit <= 0:
            raise ValueError("limit must be positive")
        with self._db.session_scope() as session:
            stmt = select(StoredFileRecord).where(StoredFileRecord.user_id == user_id)
            if file_type is not None:
                stmt = stmt.where(StoredFileRecord.file_type == file_type.value)
            if role is not None:
                stmt = stmt.where(StoredFileRecord.role == role.value)
            stmt = stmt.order_by(
                StoredFileRecord.created_at.desc(),
                StoredFileRecord.file_id.desc(),
            ).limit(limit)
            records = session.scalars(stmt).all()
            return [self._to_domain(record) for record in records]

    def list_by_user_paginated(
        self,
        user_id: str,
        *,
        file_filter: object | None = None,
        page: int = 1,
        size: int = 50,
        paginated: bool = True,
    ) -> PaginatedResult[StoredFile]:
        """Pagine et filtre les fichiers via `fastapi-pagination` et `fastapi-filter`."""
        with self._db.session_scope() as session:
            stmt = select(StoredFileRecord).where(StoredFileRecord.user_id == user_id)
            if file_filter is not None and hasattr(file_filter, "filter") and hasattr(file_filter, "sort"):
                stmt = file_filter.filter(stmt)
                stmt = file_filter.sort(stmt)
            else:
                stmt = stmt.order_by(
                    StoredFileRecord.created_at.desc(),
                    StoredFileRecord.file_id.desc(),
                )
            if not paginated:
                items = [self._to_domain(record) for record in session.scalars(stmt).all()]
                total = len(items)
                return PaginatedResult(
                    items=items,
                    total=total,
                    page=1,
                    size=total or 1,
                    pages=1 if total else 0,
                )
            page_result = paginate(
                session,
                stmt,
                params=Params(page=page, size=size),
                transformer=lambda records: [self._to_domain(record) for record in records],
            )
            return PaginatedResult(
                items=list(page_result.items),
                total=int(page_result.total or 0),
                page=int(page_result.page or page),
                size=int(page_result.size or size),
                pages=int(page_result.pages or 0),
            )

    def list_expired_files(self, *, now: datetime | None = None) -> list[StoredFile]:
        """Retourne les fichiers ayant dépassé leur TTL."""
        cutoff = ensure_utc(now) if now is not None else utcnow()
        with self._db.session_scope() as session:
            records = session.scalars(
                select(StoredFileRecord)
                .where(StoredFileRecord.expires_at.is_not(None))
                .where(StoredFileRecord.expires_at <= cutoff)
                .order_by(StoredFileRecord.expires_at.asc())
            ).all()
            return [self._to_domain(record) for record in records]

    def delete_file(self, file_id: str) -> bool:
        """Supprime l'entrée `files` en base."""
        with self._lock, self._db.session_scope() as session:
            result = session.execute(
                delete(StoredFileRecord).where(StoredFileRecord.file_id == file_id)
            )
            return bool(result.rowcount)

    @staticmethod
    def _require_record(session, file_id: str) -> StoredFileRecord:
        record = session.get(StoredFileRecord, file_id)
        if record is None:
            raise StoredFileNotFoundError(f"Unknown file '{file_id}'")
        return record

    @staticmethod
    def _to_domain(record: StoredFileRecord) -> StoredFile:
        return StoredFile(
            file_id=record.file_id,
            user_id=record.user_id,
            original_filename=record.original_filename,
            file_type=FileType(record.file_type),
            role=FileRole(record.role),
            mime_type=record.mime_type,
            storage_path=Path(record.storage_path),
            size_bytes=int(record.size_bytes),
            status=FileStatus(record.status),
            source_file_id=record.source_file_id,
            created_at=ensure_utc(record.created_at),
            updated_at=ensure_utc(record.updated_at),
            expires_at=ensure_utc_optional(record.expires_at),
        )
