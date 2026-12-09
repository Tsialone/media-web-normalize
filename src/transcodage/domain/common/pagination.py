from __future__ import annotations

from dataclasses import dataclass
from typing import Generic, TypeVar

ItemT = TypeVar("ItemT")


@dataclass(frozen=True)
class PaginatedResult(Generic[ItemT]):
    """Résultat paginé neutre côté domaine (indépendant du transport HTTP/ORM)."""

    items: list[ItemT]
    total: int
    page: int
    size: int
    pages: int

    @property
    def has_next(self) -> bool:
        return self.page < self.pages

    @property
    def has_prev(self) -> bool:
        return self.page > 1
