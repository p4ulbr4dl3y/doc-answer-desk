"""Answering use cases: ranked search and the answer built over it.

Both take the same retrieval knobs and enforce the same policy, so they live together.
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import TYPE_CHECKING

from ocrrag_core import Answer, ProgressSink, StoreFilter, Turn, dedupe_by_document

from ..naming import named_citations
from ..policy import (
    DEFAULT_SEARCH_K,
    MAX_SEARCH_CANDIDATES,
    MAX_SEARCH_K,
    MIN_SEARCH_K,
)
from ..principal import Principal
from ..views import SearchHit
from .checks import _check_range, check_filter, check_query, check_window

if TYPE_CHECKING:
    from ..service import PipelineService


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
    """Ranked chunks without an answerer: the retrieval `ask` performs, then `k` of it.

    `candidates` widens the pool a reranker sees before the result is cut to `k`, so a
    chunk that dense retrieval ranks below `k` can still surface - the same split the
    agentic answerer uses. `max_per_document` trades redundancy for coverage: a page
    that produced ten adjacent chunks should not fill the whole window.

    The window is a per-call knob (`retrieve.k` in the spec is the default for `ask`),
    which is why the limits are checked here and not in an adapter.
    """
    principal.require("search")
    check_query(query)
    check_filter(flt)
    _check_range("k", k, MIN_SEARCH_K, MAX_SEARCH_K)
    pool = k if candidates is None else max(k, candidates)
    _check_range("candidates", pool, MIN_SEARCH_K, MAX_SEARCH_CANDIDATES)
    if max_per_document is not None:
        _check_range("max_per_document", max_per_document, 1, MAX_SEARCH_K)
    hits = await service._pipeline.retrieve(query, k=pool, candidates=candidates, flt=flt)
    kept = dedupe_by_document(hits, max_per_document) if max_per_document else list(hits)
    return tuple(SearchHit.from_hit(hit, claim=query) for hit in kept[:k])


async def ask(
    service: PipelineService,
    principal: Principal,
    query: str,
    *,
    k: int | None = None,
    candidates: int | None = None,
    max_per_document: int | None = None,
    flt: StoreFilter | None = None,
    history: Sequence[Turn] = (),
    escalate: bool = False,
    progress: ProgressSink | None = None,
) -> Answer:
    """Answer with the same retrieval knobs `/search` exposes.

    `k=None` keeps the spec's `retrieve.k`, so the default does not move; a caller
    that names a window gets exactly what `search` would have returned for it.
    `progress` observes the turn: the journal records its steps and a streamed route
    forwards them to the client, both through the same sink.
    """
    principal.require("ask")
    check_query(query)
    check_filter(flt)
    check_window(k, candidates)
    if max_per_document is not None:
        _check_range("max_per_document", max_per_document, 1, MAX_SEARCH_K)
    answer = await service._pipeline.ask(
        query,
        flt,
        k=k,
        candidates=candidates,
        max_per_document=max_per_document,
        history=history,
        escalate=escalate,
        progress=progress,
    )
    # The name and page count of each cited document, read once here instead of once per
    # citation on the screen (`GET /pages` with a `0..0` window for a name).
    return await named_citations(service, answer)
