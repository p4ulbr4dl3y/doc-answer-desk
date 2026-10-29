"""Store conformance: idempotent upsert, ordering, filters, deletion."""

from __future__ import annotations

import math

from ..ports import Store
from ..types import Chunk, ChunkVec, StoreFilter
from .plugin import check_plugin_identity


def seed_items(doc_id: str, n: int, dim: int, offset: float = 0.0) -> list[ChunkVec]:
    result: list[ChunkVec] = []
    for i in range(n):
        vec = [0.0] * dim
        vec[i % dim] = 1.0
        vec[(i + 1) % dim] = 0.5
        norm = math.sqrt(sum(v * v for v in vec)) or 1.0
        chunk = Chunk(
            id=f"{doc_id}:{i}",
            document_id=doc_id,
            text=f"chunk {i} of {doc_id}",
            order=i,
            page_from=0,
            page_to=0,
        )
        result.append(ChunkVec(chunk=chunk, embedding=tuple(v / norm + offset for v in vec)))
    return result


async def check_store(store: Store, ns: str = "conformance") -> None:
    check_plugin_identity("store", store)
    assert isinstance(store.dim, int), "dim must be an int"
    assert store.dim > 0, "dim must be positive"

    assert await store.count(ns) == 0, f"namespace {ns!r} must start empty"

    items = seed_items("doc-a", 3, store.dim)
    await store.upsert(ns, items)
    assert await store.count(ns) == 3, "upsert lost items"

    await store.upsert(ns, items)
    assert await store.count(ns) == 3, "upsert must be idempotent per chunk id"

    probe = items[0].embedding
    hits = await store.query(ns, probe, 2)
    assert len(hits) <= 2, "query ignored k"
    assert hits, "query returned nothing for indexed vector"
    scores = [h.score for h in hits]
    assert scores == sorted(scores, reverse=True), "hits must be ordered by score desc"
    assert hits[0].chunk.id == items[0].chunk.id, "exact vector must rank its own chunk first"
    assert all(math.isfinite(h.score) for h in hits), "non-finite score"
    assert all(h.score_kind == "cosine" for h in hits), "store must report score_kind=cosine"

    assert await store.query(ns, probe, 0) == [], "k=0 must return no hits"

    other = seed_items("doc-b", 2, store.dim)
    await store.upsert(ns, other)
    filtered = await store.query(ns, probe, 10, StoreFilter(document_ids=("doc-b",)))
    assert filtered, "document_ids filter returned nothing"
    assert {h.chunk.document_id for h in filtered} == {"doc-b"}, "filter leaked other documents"

    replaced = seed_items("doc-a", 2, store.dim)
    await store.replace_document(ns, "doc-a", replaced)
    assert await store.count(ns) == 4, "replace_document must swap chunks, not append"
    swapped = await store.query(ns, replaced[0].embedding, 10, StoreFilter(document_ids=("doc-a",)))
    assert len(swapped) == 2, "replace_document left stale chunks behind"
    await store.replace_document(ns, "doc-a", [])
    assert await store.count(ns) == 2, "replace_document with empty items must delete the document"
    await store.upsert(ns, items)

    removed = await store.delete_document(ns, "doc-a")
    assert removed == 3, f"delete_document returned {removed}, expected 3"
    assert await store.count(ns) == 2, "delete_document removed wrong amount"
    assert await store.delete_document(ns, "doc-a") == 0, "repeated delete must be a no-op"
