"""An opt-in page envelope for Creator endpoints with older response formats."""
from typing import Any, Generic, TypeVar

from pydantic import BaseModel

T = TypeVar("T")


class Pagination(BaseModel):
    total: int
    limit: int
    offset: int
    page: int
    total_pages: int
    has_next: bool
    has_prev: bool


class ListPage(BaseModel, Generic[T]):
    success: bool
    data: list[T]
    pagination: Pagination
    filters_applied: dict[str, Any]
    sort: dict[str, str]
