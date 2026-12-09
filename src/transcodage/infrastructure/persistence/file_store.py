from __future__ import annotations

import threading
from datetime import datetime
from pathlib import Path
from uuid import uuid4

from fastapi_pagination import Params
from fastapi_pagination.ext.sqlalchemy import paginate
from sqlalchemy import delete, select
from sqlalchemy.orm import aliased

from transcodage.domain.common.exceptions import FileStateConflictError, StoredFileNotFoundError
from transcodage.domain.common.pagination import PaginatedResult
from transcodage.domain.files import FileStatus, FileStatusHistoryEntry, FileType, StoredFile
from transcodage.infrastructure.persistence.database import (
    DatabaseManager,
    FileStatusHistoryRecord,
    FileTypeRecord,
    StatusRecord,
    StoredFileRecord,
    UserRecord,
    ensure_utc,
    ensure_utc_optional,
    utcnow,
)

_DEFAULT_FILE_TYPES: tuple[tuple[str, str], ...] = (
    (FileType.VIDEO.value, "Vidéo"),
    (FileType.AUDIO.value, "Audio"),
    (FileType.SUBTITLE.value, "Sous-titres"),
    (FileType.IMAGE.value, "Image"),
    (FileType.OTHER.value, "Autre"),
)

_DEFAULT_FILE_STATUSES: tuple[tuple[str, str], ...] = (
    (FileStatus.UPLOADING.value, "Upload en cours"),
    (FileStatus.READY.value, "Prêt"),
    (FileStatus.FAILED.value, "Échec"),
)

_SOURCE_FILE = aliased(StoredFileRecord)


class SQLAlchemyFileRepository:
    """Dépôt persistant thread-safe des fichiers utilisateur et historique des statuts."""

    def __init__(self, db: DatabaseManager) -> None:
        self._db = db
        self._lock = threading.Lock()

    def create(self, stored_file: StoredFile) -> StoredFile:
        """Persiste une nouvelle entrée dans `files` et son statut initial dans `file_statuses`."""
        now = utcnow()
        created_at = ensure_utc(stored_file.created_at) if stored_file.created_at is not None else now
        updated_at = ensure_utc(stored_file.updated_at) if stored_file.updated_at is not None else created_at
        with self._lock, self._db.session_scope() as session:
            user_rec = session.scalar(
                select(UserRecord).where(UserRecord.uuid == stored_file.user_id)
            )
            assert user_rec is not None
            file_type_rec = self._ensure_file_type(session, stored_file.file_type)
            status_rec = self._ensure_status(session, stored_file.status)
            db_source_file_id: int | None = None
            if stored_file.source_file_id is not None:
                db_source_file_id = session.scalar(
                    select(StoredFileRecord.file_id).where(
                        StoredFileRecord.uuid == stored_file.source_file_id
                    )
                )
            record = StoredFileRecord(
                uuid=stored_file.file_id,
                user_id=user_rec.user_id,
                file_type_id=file_type_rec.file_type_id,
                status_id=status_rec.status_id,
                original_filename=stored_file.original_filename,
                mime_type=stored_file.mime_type,
                storage_path=str(stored_file.storage_path),
                size_bytes=int(stored_file.size_bytes),
                source_file_id=db_source_file_id,
                created_at=created_at,
                updated_at=updated_at,
                expires_at=ensure_utc_optional(stored_file.expires_at),
            )
            session.add(record)
            session.flush()
            self._append_status_history(session, record.file_id, status_rec.status_id, created_at)
            return self._to_domain(
                record,
                user_rec.uuid,
                file_type_rec.code,
                status_rec.code,
                stored_file.source_file_id,
            )

    def update_upload_bytes(self, file_id: str, size_bytes: int) -> StoredFile:
        """Met à jour la taille reçue durant un upload asynchrone."""
        with self._lock, self._db.session_scope() as session:
            record, user_uuid, type_code, status_code, source_uuid = self._require_record_with_refs(
                session, file_id
            )
            if status_code != FileStatus.UPLOADING.value:
                raise FileStateConflictError(
                    f"File '{file_id}' is not uploading (status={status_code})"
                )
            record.size_bytes = int(size_bytes)
            record.updated_at = utcnow()
            session.flush()
            return self._to_domain(record, user_uuid, type_code, status_code, source_uuid)

    def mark_ready(
        self,
        file_id: str,
        *,
        size_bytes: int,
        expires_at: datetime | None,
    ) -> StoredFile:
        """Finalise un fichier en le passant au statut `ready` et trace la transition."""
        with self._lock, self._db.session_scope() as session:
            record, user_uuid, type_code, status_code, source_uuid = self._require_record_with_refs(
                session, file_id
            )
            if status_code != FileStatus.UPLOADING.value:
                raise FileStateConflictError(
                    f"File '{file_id}' cannot be committed from status '{status_code}'"
                )
            ready_status = self._ensure_status(session, FileStatus.READY)
            now = utcnow()
            record.status_id = ready_status.status_id
            record.size_bytes = int(size_bytes)
            record.expires_at = ensure_utc_optional(expires_at)
            record.updated_at = now
            self._append_status_history(session, record.file_id, ready_status.status_id, now)
            session.flush()
            return self._to_domain(record, user_uuid, type_code, ready_status.code, source_uuid)

    def mark_failed(self, file_id: str) -> StoredFile:
        """Marque un fichier en échec et trace la transition dans `file_statuses`."""
        with self._lock, self._db.session_scope() as session:
            record, user_uuid, type_code, _, source_uuid = self._require_record_with_refs(
                session, file_id
            )
            failed_status = self._ensure_status(session, FileStatus.FAILED)
            now = utcnow()
            record.status_id = failed_status.status_id
            record.updated_at = now
            self._append_status_history(session, record.file_id, failed_status.status_id, now)
            session.flush()
            return self._to_domain(record, user_uuid, type_code, failed_status.code, source_uuid)

    def get(self, file_id: str) -> StoredFile | None:
        """Retourne un fichier par son `uuid` externe ou `None`."""
        with self._db.session_scope() as session:
            row = session.execute(
                self._base_select().where(StoredFileRecord.uuid == file_id)
            ).first()
            return self._to_domain(*row) if row is not None else None

    def list_by_user(
        self,
        user_id: str,
        *,
        file_type: FileType | None = None,
        limit: int = 50,
    ) -> list[StoredFile]:
        """Liste les fichiers d'un utilisateur du plus récent au plus ancien."""
        if limit <= 0:
            raise ValueError("limit must be positive")
        with self._db.session_scope() as session:
            stmt = self._base_select().where(UserRecord.uuid == user_id)
            if file_type is not None:
                stmt = stmt.where(FileTypeRecord.code == file_type.value)
            stmt = stmt.order_by(
                StoredFileRecord.created_at.desc(),
                StoredFileRecord.file_id.desc(),
            ).limit(limit)
            rows = session.execute(stmt).all()
            return [self._to_domain(*row) for row in rows]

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
            stmt = self._base_select().where(UserRecord.uuid == user_id)
            requested_type = getattr(file_filter, "file_type", None) if file_filter is not None else None
            if requested_type is not None:
                type_code = requested_type.value if isinstance(requested_type, FileType) else str(requested_type)
                stmt = stmt.where(FileTypeRecord.code == type_code)

            requested_status = getattr(file_filter, "status", None) if file_filter is not None else None
            if requested_status is not None:
                status_code = requested_status.value if isinstance(requested_status, FileStatus) else str(requested_status)
                stmt = stmt.where(StatusRecord.code == status_code)

            filter_to_apply = file_filter
            if (
                file_filter is not None
                and (requested_type is not None or requested_status is not None)
                and hasattr(file_filter, "model_copy")
            ):
                filter_to_apply = file_filter.model_copy(update={"file_type": None, "status": None})

            if filter_to_apply is not None and hasattr(filter_to_apply, "filter") and hasattr(filter_to_apply, "sort"):
                stmt = filter_to_apply.filter(stmt)
                stmt = filter_to_apply.sort(stmt)
            else:
                stmt = stmt.order_by(
                    StoredFileRecord.created_at.desc(),
                    StoredFileRecord.file_id.desc(),
                )
            if not paginated:
                items = [self._to_domain(*row) for row in session.execute(stmt).all()]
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
                transformer=lambda rows: [self._to_domain(*row) for row in rows],
            )
            return PaginatedResult(
                items=list(page_result.items),
                total=int(page_result.total or 0),
                page=int(page_result.page or page),
                size=int(page_result.size or size),
                pages=int(page_result.pages or 0),
            )

    def list_status_history_paginated(
        self,
        file_id: str,
        *,
        page: int = 1,
        size: int = 50,
        paginated: bool = True,
    ) -> PaginatedResult[FileStatusHistoryEntry]:
        """Retourne l'historique chronologique des transitions de statut d'un fichier."""
        with self._db.session_scope() as session:
            stmt = (
                select(
                    FileStatusHistoryRecord,
                    StoredFileRecord.uuid,
                    StatusRecord.uuid,
                    StatusRecord.code,
                    StatusRecord.label,
                )
                .join(StoredFileRecord, FileStatusHistoryRecord.file_id == StoredFileRecord.file_id)
                .join(StatusRecord, FileStatusHistoryRecord.status_id == StatusRecord.status_id)
                .where(StoredFileRecord.uuid == file_id)
                .order_by(
                    FileStatusHistoryRecord.changed_at.asc(),
                    FileStatusHistoryRecord.file_status_id.asc(),
                )
            )
            if not paginated:
                items = [self._to_history_domain(*row) for row in session.execute(stmt).all()]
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
                transformer=lambda rows: [self._to_history_domain(*row) for row in rows],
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
            rows = session.execute(
                self._base_select()
                .where(StoredFileRecord.expires_at.is_not(None))
                .where(StoredFileRecord.expires_at <= cutoff)
                .order_by(StoredFileRecord.expires_at.asc())
            ).all()
            return [self._to_domain(*row) for row in rows]

    def delete_file(self, file_id: str) -> bool:
        """Supprime l'entrée `files` en base (cascade sur `file_statuses`)."""
        with self._lock, self._db.session_scope() as session:
            result = session.execute(
                delete(StoredFileRecord).where(StoredFileRecord.uuid == file_id)
            )
            return bool(result.rowcount)

    @staticmethod
    def _base_select():
        return (
            select(
                StoredFileRecord,
                UserRecord.uuid,
                FileTypeRecord.code,
                StatusRecord.code,
                _SOURCE_FILE.uuid,
            )
            .join(UserRecord, StoredFileRecord.user_id == UserRecord.user_id)
            .join(FileTypeRecord, StoredFileRecord.file_type_id == FileTypeRecord.file_type_id)
            .join(StatusRecord, StoredFileRecord.status_id == StatusRecord.status_id)
            .outerjoin(_SOURCE_FILE, StoredFileRecord.source_file_id == _SOURCE_FILE.file_id)
        )

    @staticmethod
    def _append_status_history(session, db_file_id: int, db_status_id: int, changed_at: datetime) -> None:
        session.add(
            FileStatusHistoryRecord(
                uuid=uuid4().hex,
                file_id=db_file_id,
                status_id=db_status_id,
                changed_at=changed_at,
            )
        )

    @staticmethod
    def _ensure_file_type(session, file_type: FileType) -> FileTypeRecord:
        existing = session.scalar(
            select(FileTypeRecord).where(FileTypeRecord.code == file_type.value)
        )
        if existing is not None:
            return existing
        now = utcnow()
        for code, label in _DEFAULT_FILE_TYPES:
            if session.scalar(select(FileTypeRecord).where(FileTypeRecord.code == code)) is None:
                session.add(
                    FileTypeRecord(
                        uuid=uuid4().hex,
                        code=code,
                        label=label,
                        created_at=now,
                    )
                )
        session.flush()
        created = session.scalar(
            select(FileTypeRecord).where(FileTypeRecord.code == file_type.value)
        )
        assert created is not None
        return created

    @staticmethod
    def _ensure_status(session, status: FileStatus) -> StatusRecord:
        existing = session.scalar(
            select(StatusRecord)
            .where(StatusRecord.entity_name == "files")
            .where(StatusRecord.code == status.value)
        )
        if existing is not None:
            return existing
        now = utcnow()
        for code, label in _DEFAULT_FILE_STATUSES:
            found = session.scalar(
                select(StatusRecord)
                .where(StatusRecord.entity_name == "files")
                .where(StatusRecord.code == code)
            )
            if found is None:
                session.add(
                    StatusRecord(
                        uuid=uuid4().hex,
                        entity_name="files",
                        code=code,
                        label=label,
                        created_at=now,
                    )
                )
        session.flush()
        created = session.scalar(
            select(StatusRecord)
            .where(StatusRecord.entity_name == "files")
            .where(StatusRecord.code == status.value)
        )
        assert created is not None
        return created

    @classmethod
    def _require_record_with_refs(
        cls,
        session,
        file_id: str,
    ) -> tuple[StoredFileRecord, str, str, str, str | None]:
        row = session.execute(
            cls._base_select().where(StoredFileRecord.uuid == file_id)
        ).first()
        if row is None:
            raise StoredFileNotFoundError(f"Unknown file '{file_id}'")
        return row[0], row[1], row[2], row[3], row[4]

    @staticmethod
    def _to_domain(
        record: StoredFileRecord,
        user_uuid: str,
        file_type_code: str,
        status_code: str,
        source_file_uuid: str | None,
    ) -> StoredFile:
        return StoredFile(
            file_id=record.uuid,
            user_id=user_uuid,
            original_filename=record.original_filename,
            file_type=FileType(file_type_code),
            mime_type=record.mime_type,
            storage_path=Path(record.storage_path),
            size_bytes=int(record.size_bytes),
            status=FileStatus(status_code),
            source_file_id=source_file_uuid,
            created_at=ensure_utc(record.created_at),
            updated_at=ensure_utc(record.updated_at),
            expires_at=ensure_utc_optional(record.expires_at),
        )

    @staticmethod
    def _to_history_domain(
        record: FileStatusHistoryRecord,
        file_uuid: str,
        status_uuid: str,
        status_code: str,
        status_label: str,
    ) -> FileStatusHistoryEntry:
        return FileStatusHistoryEntry(
            file_status_id=record.uuid,
            file_id=file_uuid,
            status_id=status_uuid,
            code=FileStatus(status_code),
            label=status_label,
            changed_at=ensure_utc(record.changed_at),
        )
