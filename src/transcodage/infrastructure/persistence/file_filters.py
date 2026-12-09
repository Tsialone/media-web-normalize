from __future__ import annotations

from typing import ClassVar

from fastapi_filter.contrib.sqlalchemy import Filter

from transcodage.domain.files import FileRole, FileStatus, FileType
from transcodage.infrastructure.persistence.database import StoredFileRecord


class FileFilter(Filter):
    """Filtres et tri dynamiques façon QueryBuilder sur `files` (`fastapi-filter`)."""

    file_type: FileType | None = None
    role: FileRole | None = None
    status: FileStatus | None = None
    search: str | None = None
    order_by: list[str] | None = ["-created_at", "-file_id"]  # noqa: RUF012

    class Constants(Filter.Constants):
        model = StoredFileRecord
        search_model_fields: ClassVar[list[str]] = ["original_filename"]
