"""Retrieval route: ranked chunks without an answerer."""

from __future__ import annotations

from litestar import post
from litestar.datastructures import State
from litestar.di import NamedDependency
from litestar.params import JSONBody
from ocrrag_core import StoreFilter
from ocrrag_services import Principal

from ..openapi import SEARCH_ERRORS
from ..search_schemas import SearchRequest, SearchResponse


@post("/search", status_code=200, responses=SEARCH_ERRORS)
async def search(
    data: JSONBody[SearchRequest], principal: NamedDependency[Principal], state: State
) -> SearchResponse:
    """Ranked chunks, no answerer: the retrieval behind `/ask`, exposed for inspection."""
    flt = StoreFilter(document_ids=data.document_ids) if data.document_ids else None
    found = await state.service.search_result(
        principal,
        data.query,
        # Omitted means "the service's default", which is where the number lives.
        **({} if data.k is None else {"k": data.k}),
        candidates=data.candidates,
        max_per_document=data.max_per_document,
        flt=flt,
    )
    return SearchResponse(
        namespace=state.service.namespace, hits=found.hits, total=found.total, pool=found.pool
    )
