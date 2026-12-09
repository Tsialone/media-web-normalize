from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime

from fastapi_pagination import Params
from fastapi_pagination.ext.sqlalchemy import paginate
from sqlalchemy import select

from transcodage.domain.common.pagination import PaginatedResult
from transcodage.infrastructure.persistence.database import (
    DatabaseManager,
    StatusRecord,
    ensure_utc,
)


@dataclass(frozen=True)
class StatusEntry:
    """Représentation domaine d'un statut du référentiel `statuses`."""

    status_id: str
    entity_name: str
    code: str
    label: str
    created_at: datetime


class SQLAlchemyStatusRepository:
    """Dépôt de lecture paginée et filtrée du référentiel `statuses`."""

    def __init__(self, db: DatabaseManager) -> None:
        self._db = db

    def get(self, status_id: str) -> StatusEntry | None:
        """Retourne un statut par son `uuid` externe ou `None`."""
        with self._db.session_scope() as session:
            record = session.scalar(select(StatusRecord).where(StatusRecord.uuid == status_id))
            return self._to_domain(record) if record is not None else None

    def list_paginated(
        self,
        *,
        status_filter: object | None = None,
        page: int = 1,
        size: int = 50,
        paginated: bool = True,
    ) -> PaginatedResult[StatusEntry]:
        """Liste les statuts avec filtrage `fastapi-filter` et pagination optionnelle."""
        with self._db.session_scope() as session:
            stmt = select(StatusRecord)
            if status_filter is not None and hasattr(status_filter, "filter") and hasattr(status_filter, "sort"):
                stmt = status_filter.filter(stmt)
                stmt = status_filter.sort(stmt)
            else:
                stmt = stmt.order_by(StatusRecord.entity_name.asc(), StatusRecord.code.asc())

            if not paginated:
                items = [self._to_domain(rec) for rec in session.scalars(stmt).all()]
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
                transformer=lambda records: [self._to_domain(rec) for rec in records],
            )
            return PaginatedResult(
                items=list(page_result.items),
                total=int(page_result.total or 0),
                page=int(page_result.page or page),
                size=int(page_result.size or size),
                pages=int(page_result.pages or 0),
            )

    @staticmethod
    def _to_domain(record: StatusRecord) -> StatusEntry:
        return StatusEntry(
            status_id=record.uuid,
            entity_name=record.entity_name,
            code=record.code,
            label=record.label,
            created_at=ensure_utc(record.created_at),
        )
