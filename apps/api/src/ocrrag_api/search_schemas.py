"""Request and response bodies of retrieval.

They live apart from `schemas.py` for the reason `batch_schemas.py` does: a body that changes
when retrieval changes should not sit in the module every other route also imports. The
search row grew a field (`block_ids`) and the response grew two (`total`, `pool`), and a file
that carries every body on the wire has no room left for the next one.
"""

from __future__ import annotations

from ocrrag_services import (
    MAX_FILTER_DOCUMENTS,
    MAX_QUERY_CHARS,
    MAX_SEARCH_CANDIDATES,
    MAX_SEARCH_K,
    MIN_SEARCH_K,
    SearchHit,
)
from pydantic import Field, field_validator

from .schemas import ApiModel, _no_blank_items


class SearchRequest(ApiModel):
    """Read-only retrieval: the body, not a query string, because queries get long."""

    query: str = Field(min_length=1, max_length=MAX_QUERY_CHARS)
    document_ids: tuple[str, ...] = Field(default=(), max_length=MAX_FILTER_DOCUMENTS)
    # Omitted rather than filled in by a client: the default window is this constant, and a
    # copy in the browser would keep sending the old one after it changed here.
    k: int | None = Field(default=None, ge=MIN_SEARCH_K, le=MAX_SEARCH_K)
    candidates: int | None = Field(default=None, ge=MIN_SEARCH_K, le=MAX_SEARCH_CANDIDATES)
    max_per_document: int | None = Field(default=None, ge=1, le=MAX_SEARCH_K)

    @field_validator("document_ids")
    @classmethod
    def _document_ids_are_not_blank(cls, values: tuple[str, ...]) -> tuple[str, ...]:
        return _no_blank_items(values)


class SearchResponse(ApiModel):
    """The window, and what it was cut from: a list of `k` rows is not a list of everything."""

    namespace: str
    hits: tuple[SearchHit, ...]
    total: int = 0
    """Distinct places the pool held, before it was cut to `k`.

    A client that shows `k` rows of 400 cannot tell a complete list from a cut one, and
    «Показать ещё» becomes a guess. `total > len(hits)` is the honest statement that there
    is more; equal to the list, nothing was cut.
    """
    pool: int = 0
    """The retrieval window behind `total`: bigger than `k` when a reranker widened it."""


__all__ = ["SearchRequest", "SearchResponse"]
