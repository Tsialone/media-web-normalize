from __future__ import annotations

from typing import ClassVar

from fastapi_filter.contrib.sqlalchemy import Filter

from transcodage.infrastructure.persistence.database import StatusRecord


class StatusFilter(Filter):
    """Filtres et tri dynamiques sur `statuses` (`fastapi-filter`)."""

    entity_name: str | None = None
    code: str | None = None
    search: str | None = None
    order_by: list[str] | None = ["entity_name", "code"]  # noqa: RUF012

    class Constants(Filter.Constants):
        model = StatusRecord
        search_model_fields: ClassVar[list[str]] = ["code", "label", "entity_name"]
