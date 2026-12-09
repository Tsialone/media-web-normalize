from __future__ import annotations

from datetime import datetime

from pydantic import BaseModel, ConfigDict, Field

from transcodage.domain.files import FileStatus, FileStatusHistoryEntry, FileType, StoredFile


class FileUploadInitRequest(BaseModel):
    """Paramètres d'initialisation d'un upload asynchrone dans `files`."""

    model_config = ConfigDict(str_strip_whitespace=True)

    filename: str = Field(min_length=1, max_length=255)
    type: FileType | None = None
    mime_type: str | None = Field(default=None, max_length=128)


class FileChunkUploadResponse(BaseModel):
    """État après réception d'un morceau binaire ou d'un flux streamé sur un fichier."""

    file_id: str
    status: FileStatus
    type: FileType
    received_bytes: int


class FileResponse(BaseModel):
    """Représentation HTTP d'un fichier persisté."""

    file_id: str
    user_id: str
    filename: str
    type: FileType
    mime_type: str
    size_bytes: int
    status: FileStatus
    source_file_id: str | None = None
    created_at: datetime | None = None
    updated_at: datetime | None = None
    expires_at: datetime | None = None
    download_url: str | None = None

    @classmethod
    def from_domain(cls, stored_file: StoredFile) -> FileResponse:
        download_url = (
            f"/files/{stored_file.file_id}/download"
            if stored_file.status == FileStatus.READY
            else None
        )
        return cls(
            file_id=stored_file.file_id,
            user_id=stored_file.user_id,
            filename=stored_file.original_filename,
            type=stored_file.file_type,
            mime_type=stored_file.mime_type,
            size_bytes=stored_file.size_bytes,
            status=stored_file.status,
            source_file_id=stored_file.source_file_id,
            created_at=stored_file.created_at,
            updated_at=stored_file.updated_at,
            expires_at=stored_file.expires_at,
            download_url=download_url,
        )


class FileStatusHistoryResponse(BaseModel):
    """Représentation HTTP d'une transition historique dans `file_statuses`."""

    file_status_id: str
    file_id: str
    status_id: str
    code: FileStatus
    label: str
    changed_at: datetime

    @classmethod
    def from_domain(cls, entry: FileStatusHistoryEntry) -> FileStatusHistoryResponse:
        return cls(
            file_status_id=entry.file_status_id,
            file_id=entry.file_id,
            status_id=entry.status_id,
            code=entry.code,
            label=entry.label,
            changed_at=entry.changed_at,
        )
