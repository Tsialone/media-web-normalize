from __future__ import annotations

from typing import Generic, Literal, TypeVar

from pydantic import BaseModel

DataT = TypeVar("DataT")
ItemT = TypeVar("ItemT")


class PaginationMeta(BaseModel):
    """Métadonnées de pagination standardisées pour les listes."""

    page: int
    size: int
    total: int
    pages: int
    has_next: bool
    has_prev: bool


class HttpResponse(BaseModel, Generic[DataT]):
    """Enveloppe HTTP standardisée (SRP/OCP/LSP) pour toutes les réponses JSON."""

    status: Literal["success", "error"]
    code: int
    message: str = "OK"
    data: DataT | None = None
    meta: PaginationMeta | None = None
    error: str | None = None

    @classmethod
    def ok(
        cls,
        data: DataT | None = None,
        *,
        message: str = "OK",
        code: int = 200,
        meta: PaginationMeta | None = None,
    ) -> HttpResponse[DataT]:
        """Construit une réponse JSON de succès."""
        return cls(
            status="success",
            code=code,
            message=message,
            data=data,
            meta=meta,
            error=None,
        )

    @classmethod
    def paginated(
        cls,
        items: list[ItemT],
        *,
        page: int,
        size: int,
        total: int,
        pages: int,
        message: str = "OK",
        code: int = 200,
    ) -> HttpResponse[list[ItemT]]:
        """Construit une réponse paginée gardant `data` directement comme une liste."""
        meta = PaginationMeta(
            page=page,
            size=size,
            total=total,
            pages=pages,
            has_next=page < pages,
            has_prev=page > 1,
        )
        return cls(
            status="success",
            code=code,
            message=message,
            data=items,
            meta=meta,
            error=None,
        )

    @classmethod
    def fail(
        cls,
        error: str,
        *,
        message: str | None = None,
        code: int,
    ) -> HttpResponse[None]:
        """Construit une réponse JSON d'erreur."""
        return cls(
            status="error",
            code=code,
            message=message if message is not None else error,
            data=None,
            meta=None,
            error=error,
        )
