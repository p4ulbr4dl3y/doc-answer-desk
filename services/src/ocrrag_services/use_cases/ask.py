"""Answering use cases: ranked search and the answer built over it.

Both take the same retrieval knobs and enforce the same policy, so they live together.
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import TYPE_CHECKING

from ocrrag_core import Answer, AnswerCompleted, ProgressEvent, ProgressSink, StoreFilter, Turn

from ..naming import named_citations
from ..policy import (
    DEFAULT_SEARCH_K,
    MAX_SEARCH_CANDIDATES,
    MAX_SEARCH_K,
    MIN_SEARCH_K,
    merge_owner_filter,
)
from ..principal import Principal
from ..search_windows import distinct_windows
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
    if candidates is not None:
        _check_range("candidates", candidates, MIN_SEARCH_K, MAX_SEARCH_CANDIDATES)
    # A bounded reserve replaces duplicate windows before the final k. An explicit
    # candidate budget remains authoritative (apart from the existing k floor).
    pool = max(k, candidates) if candidates is not None else min(k * 2, MAX_SEARCH_CANDIDATES)
    if max_per_document is not None:
        _check_range("max_per_document", max_per_document, 1, MAX_SEARCH_K)
    hits = await service._pipeline.retrieve(
        query, k=pool, candidates=candidates, flt=merge_owner_filter(principal, flt)
    )
    return distinct_windows(hits, query, limit=k, max_per_document=max_per_document)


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

    def forward(event: ProgressEvent) -> None:
        """Hold the answer back until its citations can name their documents.

        A stream ends by publishing the turn's final event, so it has to leave this layer
        already named: a client that printed it as it arrived showed every source as
        «документ больше недоступен», which is the state reserved for a document that is
        really gone. Every other event travels untouched, in order.
        """
        if isinstance(event, AnswerCompleted) or progress is None:
            return
        progress(event)

    answer = await service._pipeline.ask(
        query,
        merge_owner_filter(principal, flt),
        k=k,
        candidates=candidates,
        max_per_document=max_per_document,
        history=history,
        escalate=escalate,
        progress=forward,
    )
    # The name and page count of each cited document, read once here instead of once per
    # citation on the screen (`GET /pages` with a `0..0` window for a name).
    named = await named_citations(service, answer)
    if progress is not None:
        progress(AnswerCompleted(answer=named))
    return named
