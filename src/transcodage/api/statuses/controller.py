from __future__ import annotations

from fastapi import APIRouter, Depends, Query
from fastapi_filter import FilterDepends
from fastapi_pagination import Params

from transcodage.api.common import HttpResponse, get_current_user, get_status_repository
from transcodage.api.statuses.schemas import StatusResponse
from transcodage.domain.common import StatusNotFoundError
from transcodage.domain.users import User
from transcodage.infrastructure.persistence import SQLAlchemyStatusRepository, StatusFilter


class StatusesController:
    """Adaptateur HTTP de lecture du référentiel des statuts (`/statuses`)."""

    def __init__(self) -> None:
        self.router = APIRouter(prefix="/statuses", tags=["statuses"])
        self.router.add_api_route(
            "",
            self.list_statuses,
            methods=["GET"],
            response_model=HttpResponse[list[StatusResponse]],
        )
        self.router.add_api_route(
            "/{status_id}",
            self.get_status,
            methods=["GET"],
            response_model=HttpResponse[StatusResponse],
        )

    def list_statuses(
        self,
        status_filter: StatusFilter = FilterDepends(StatusFilter),
        paginated: bool = Query(default=True),
        params: Params = Depends(),
        _: User = Depends(get_current_user),
        repo: SQLAlchemyStatusRepository = Depends(get_status_repository),
    ) -> HttpResponse[list[StatusResponse]]:
        """Liste et filtre les statuts disponibles (`files`, `jobs`, ...)."""
        result = repo.list_paginated(
            status_filter=status_filter,
            page=params.page,
            size=params.size,
            paginated=paginated,
        )
        items = [StatusResponse.from_domain(entry) for entry in result.items]
        if not paginated:
            return HttpResponse.ok(items, message="Statuses retrieved")
        return HttpResponse.paginated(
            items,
            page=result.page,
            size=result.size,
            total=result.total,
            pages=result.pages,
            message="Statuses retrieved",
        )

    def get_status(
        self,
        status_id: str,
        _: User = Depends(get_current_user),
        repo: SQLAlchemyStatusRepository = Depends(get_status_repository),
    ) -> HttpResponse[StatusResponse]:
        """Retourne le détail d'un statut par `status_id`."""
        entry = repo.get(status_id)
        if entry is None:
            raise StatusNotFoundError(f"Status '{status_id}' not found")
        return HttpResponse.ok(StatusResponse.from_domain(entry), message="Status retrieved")
