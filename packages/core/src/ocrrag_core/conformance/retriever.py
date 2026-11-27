"""Retriever conformance: honours k, orders by score, respects filters."""

from __future__ import annotations

from ..ports import Retriever, Store
from ..types import RetrievalRequest, StoreFilter
from .plugin import check_plugin_identity
from .store import seed_items


async def check_retriever(
    retriever: Retriever, store: Store, ns: str = "conformance-retriever"
) -> None:
    check_plugin_identity("retriever", retriever)

    items = seed_items("doc-r", 3, store.dim)
    await store.upsert(ns, items)

    request = RetrievalRequest(query="запрос", embedding=items[0].embedding, k=2, ns=ns)
    hits = await retriever.retrieve(request)
    assert hits, "retriever returned nothing for an indexed query"
    assert len(hits) <= 2, "retriever ignored k"
    assert hits[0].chunk.id == items[0].chunk.id, "retriever did not rank the exact vector first"
    scores = [hit.score for hit in hits]
    assert scores == sorted(scores, reverse=True), "retriever hits must be ordered by score desc"
    assert all(hit.score_kind != "other" for hit in hits), "retriever must report score_kind"

    assert await retriever.retrieve(request.model_copy(update={"k": 0})) == [], "k=0 must be empty"

    filtered = await retriever.retrieve(
        request.model_copy(update={"k": 10, "filter": StoreFilter(document_ids=("doc-other",))})
    )
    assert filtered == [], "retriever ignored the filter"

    empty = await retriever.retrieve(request.model_copy(update={"query": "   "}))
    assert isinstance(empty, list), "empty query must return a list, not raise"
