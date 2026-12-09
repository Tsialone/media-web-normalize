from __future__ import annotations

from datetime import datetime

from pydantic import BaseModel

from transcodage.infrastructure.persistence import StatusEntry


class StatusResponse(BaseModel):
    """Représentation HTTP d'un statut du référentiel (`statuses`)."""

    status_id: str
    entity_name: str
    code: str
    label: str
    created_at: datetime

    @classmethod
    def from_domain(cls, entry: StatusEntry) -> StatusResponse:
        return cls(
            status_id=entry.status_id,
            entity_name=entry.entity_name,
            code=entry.code,
            label=entry.label,
            created_at=entry.created_at,
        )
