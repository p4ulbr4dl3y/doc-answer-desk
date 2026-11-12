"""Retrieval as an app reads it: rows, or a window that knows what it was cut from.

The facade had three search methods under two names, and each copied the same five keyword
arguments. Two of them are here, because they are one answer to one question - «where are my
words» - and the only difference is whether the caller is told how many places matched.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from ocrrag_core import StoreFilter

from .policy import DEFAULT_SEARCH_K
from .principal import Principal
from .search_views import SearchHit, SearchResult
from .use_cases import ask as ask_use_case

if TYPE_CHECKING:
    from .service import PipelineService


async def search(
    service: PipelineService,
    principal: Principal,
    query: str,
    *,
    k: int = DEFAULT_SEARCH_K,
    candidates: int | None = None,
    max_per_document: int | None = None,
    flt: StoreFilter | None = None,
) -> tuple[SearchHit, ...]:
    """Ranked rows; `search_result` adds the count behind them."""
    return await ask_use_case.search(
        service,
        principal,
        query,
        k=k,
        candidates=candidates,
        max_per_document=max_per_document,
        flt=flt,
    )


async def search_result(
    service: PipelineService,
    principal: Principal,
    query: str,
    *,
    k: int = DEFAULT_SEARCH_K,
    candidates: int | None = None,
    max_per_document: int | None = None,
    flt: StoreFilter | None = None,
) -> SearchResult:
    """The window and how many distinct places it was cut from.

    A window that is exactly `k` rows long does not say whether it is the whole answer. The
    count is computed from the same walk that cut it, so a screen can offer «Показать ещё»
    only when there is more, and say how much.
    """
    return await ask_use_case.search_result(
        service,
        principal,
        query,
        k=k,
        candidates=candidates,
        max_per_document=max_per_document,
        flt=flt,
    )


__all__ = ["search", "search_result"]
