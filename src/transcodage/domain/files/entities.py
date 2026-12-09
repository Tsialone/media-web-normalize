from __future__ import annotations

import mimetypes
from dataclasses import dataclass
from datetime import datetime
from enum import Enum
from pathlib import Path

from transcodage.domain.common.exceptions import (
    AuthorizationError,
    FileStateConflictError,
    InvalidMediaError,
    StoredFileNotFoundError,
)
from transcodage.domain.users.entities import User

_EXTRA_MIME_TYPES: dict[str, str] = {
    ".mkv": "video/x-matroska",
    ".mp4": "video/mp4",
    ".m4v": "video/x-m4v",
    ".mov": "video/quicktime",
    ".webm": "video/webm",
    ".avi": "video/x-msvideo",
    ".flv": "video/x-flv",
    ".ts": "video/mp2t",
    ".wmv": "video/x-ms-wmv",
    ".aac": "audio/aac",
    ".m4a": "audio/mp4",
    ".mp3": "audio/mpeg",
    ".wav": "audio/wav",
    ".flac": "audio/flac",
    ".ogg": "audio/ogg",
    ".srt": "application/x-subrip",
    ".vtt": "text/vtt",
    ".ass": "text/x-ssa",
    ".ssa": "text/x-ssa",
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".webp": "image/webp",
    ".gif": "image/gif",
}
_VIDEO_EXTENSIONS = frozenset({".mkv", ".mp4", ".m4v", ".mov", ".webm", ".avi", ".flv", ".ts", ".wmv"})
_AUDIO_EXTENSIONS = frozenset({".aac", ".m4a", ".mp3", ".wav", ".flac", ".ogg", ".opus"})
_SUBTITLE_EXTENSIONS = frozenset({".srt", ".vtt", ".ass", ".ssa"})
_IMAGE_EXTENSIONS = frozenset({".png", ".jpg", ".jpeg", ".webp", ".gif", ".bmp"})


class FileType(str, Enum):
    """Catégorie métier d'un fichier stocké."""

    VIDEO = "video"
    AUDIO = "audio"
    SUBTITLE = "subtitle"
    IMAGE = "image"
    OTHER = "other"

    @classmethod
    def resolve(
        cls,
        filename: str,
        *,
        requested_type: FileType | str | None = None,
        mime_type: str | None = None,
    ) -> tuple[FileType, str]:
        """Détermine le type métier et le type MIME d'un fichier."""
        ext = Path(filename).suffix.lower()
        guessed_mime, _ = mimetypes.guess_type(filename)
        resolved_mime = (
            (mime_type or "").strip()
            or _EXTRA_MIME_TYPES.get(ext)
            or guessed_mime
            or "application/octet-stream"
        )

        if requested_type is not None:
            resolved_type = (
                requested_type
                if isinstance(requested_type, FileType)
                else cls(str(requested_type).strip().lower())
            )
            return resolved_type, resolved_mime

        if resolved_mime.startswith("video/") or ext in _VIDEO_EXTENSIONS:
            return cls.VIDEO, resolved_mime
        if resolved_mime.startswith("audio/") or ext in _AUDIO_EXTENSIONS:
            return cls.AUDIO, resolved_mime
        if ext in _SUBTITLE_EXTENSIONS or resolved_mime in {"text/vtt", "application/x-subrip"}:
            return cls.SUBTITLE, resolved_mime
        if resolved_mime.startswith("image/") or ext in _IMAGE_EXTENSIONS:
            return cls.IMAGE, resolved_mime
        return cls.OTHER, resolved_mime


class FileStatus(str, Enum):
    """Cycle de vie d'un fichier persisté."""

    UPLOADING = "uploading"
    READY = "ready"
    FAILED = "failed"


@dataclass(frozen=True)
class FileStatusHistoryEntry:
    """Entrée d'historique d'une transition de statut dans `file_statuses`."""

    file_status_id: str
    file_id: str
    status_id: str
    code: FileStatus
    label: str
    changed_at: datetime


@dataclass(frozen=True)
class StoredFile:
    """Entité métier représentant un fichier persisté appartenant à un utilisateur."""

    file_id: str
    user_id: str
    original_filename: str
    file_type: FileType
    mime_type: str
    storage_path: Path
    size_bytes: int = 0
    status: FileStatus = FileStatus.UPLOADING
    source_file_id: str | None = None
    created_at: datetime | None = None
    updated_at: datetime | None = None
    expires_at: datetime | None = None

    @property
    def is_output(self) -> bool:
        """Indique si le fichier est une sortie générée à partir d'un autre fichier."""
        return self.source_file_id is not None

    @classmethod
    def create_uploading(
        cls,
        *,
        file_id: str,
        user: User,
        original_filename: str,
        storage_path: Path,
        file_type: FileType | str | None = None,
        mime_type: str | None = None,
    ) -> StoredFile:
        """Initialise un fichier utilisateur en cours d'upload asynchrone."""
        user.ensure_active()
        clean_name = Path(original_filename).name or "upload.bin"
        resolved_type, resolved_mime = FileType.resolve(
            clean_name,
            requested_type=file_type,
            mime_type=mime_type,
        )
        return cls(
            file_id=file_id,
            user_id=user.user_id,
            original_filename=clean_name,
            file_type=resolved_type,
            mime_type=resolved_mime,
            storage_path=storage_path,
            size_bytes=0,
            status=FileStatus.UPLOADING,
        )

    @classmethod
    def create_output(
        cls,
        *,
        file_id: str,
        user_id: str,
        original_filename: str,
        storage_path: Path,
        size_bytes: int,
        source_file_id: str | None = None,
        expires_at: datetime | None = None,
    ) -> StoredFile:
        """Enregistre un MP4 Web généré par un transcodage comme fichier réutilisable."""
        stem = Path(original_filename).stem or "video"
        output_name = f"{stem}.mp4"
        return cls(
            file_id=file_id,
            user_id=user_id,
            original_filename=output_name,
            file_type=FileType.VIDEO,
            mime_type="video/mp4",
            storage_path=storage_path,
            size_bytes=size_bytes,
            status=FileStatus.READY,
            source_file_id=source_file_id,
            expires_at=expires_at,
        )

    def assert_owned_by(self, user: User) -> None:
        """Garantit que seul le propriétaire du fichier peut y accéder."""
        if self.user_id != user.user_id:
            raise AuthorizationError("Access denied")

    def ensure_uploadable(self) -> None:
        """Vérifie que le fichier attend encore des morceaux binaires."""
        if self.status != FileStatus.UPLOADING:
            raise FileStateConflictError(
                f"File '{self.file_id}' is not accepting upload chunks (status={self.status.value})"
            )

    def ensure_ready(self) -> Path:
        """Vérifie que le fichier est finalisé et présent sur disque."""
        if self.status != FileStatus.READY:
            raise FileStateConflictError(
                f"File '{self.file_id}' is not ready yet (status={self.status.value})"
            )
        if not self.storage_path.is_file():
            raise StoredFileNotFoundError(f"Stored file '{self.file_id}' no longer exists on disk")
        return self.storage_path

    def ensure_video(self) -> Path:
        """Garantit que le fichier est prêt et de type vidéo pour analyse ou transcodage."""
        path = self.ensure_ready()
        if self.file_type != FileType.VIDEO:
            raise InvalidMediaError(
                f"File '{self.file_id}' has type '{self.file_type.value}' (expected 'video')"
            )
        return path

    def ensure_downloadable(self) -> tuple[Path, str, str]:
        """Retourne `(chemin, nom_fichier, mime_type)` si le fichier est téléchargeable."""
        path = self.ensure_ready()
        return path, self.original_filename, self.mime_type
