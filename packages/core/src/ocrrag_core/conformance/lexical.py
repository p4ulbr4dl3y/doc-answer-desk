"""Lexical (BM25-style) conformance: parity with the store, ordering, filters."""

from __future__ import annotations

from ..ports import LexicalIndex, Store
from ..types import Chunk, ChunkVec, StoreFilter
from .plugin import check_plugin_identity


def _seed(doc_id: str, texts: list[str], dim: int) -> list[ChunkVec]:
    items: list[ChunkVec] = []
    for order, text in enumerate(texts):
        vec = [0.0] * dim
        vec[order % dim] = 1.0
        chunk = Chunk(
            id=f"{doc_id}:{order}",
            document_id=doc_id,
            text=text,
            order=order,
            page_from=0,
            page_to=0,
        )
        items.append(ChunkVec(chunk=chunk, embedding=tuple(vec)))
    return items


async def check_lexical(index: LexicalIndex, store: Store, ns: str = "conformance-lexical") -> None:
    """`index` must be the same object as `store` or share its data (one transaction)."""
    check_plugin_identity("lexical", index)

    items = _seed("doc-ru", ["договор аренды помещения", "акт приёма передачи"], store.dim)
    await store.upsert(ns, items)
    assert await index.count_lexical(ns) == await store.count(ns), (
        "lexical index out of sync with store"
    )

    hits = await index.search_lexical(ns, "аренды", 5)
    assert hits, "lexical search found nothing for an indexed term"
    assert hits[0].chunk.id == "doc-ru:0", "lexical search ranked the wrong chunk first"
    scores = [h.score for h in hits]
    assert scores == sorted(scores, reverse=True), "lexical hits must be ordered by score desc"
    # `lexical` covers ts_rank_cd and friends, `bm25` only a real BM25 (IDF + TF saturation).
    # A vector score here would make hybrid fusion silently compare incomparable scales.
    kinds = [hit.score_kind for hit in hits]
    assert all(kind in {"lexical", "bm25"} for kind in kinds), (
        f"lexical hits must report score_kind 'lexical' or 'bm25', got {kinds}"
    )

    assert await index.search_lexical(ns, "аренды", 0) == [], "k=0 must return no hits"
    assert await index.search_lexical(ns, "", 5) == [], "empty query must return no hits"

    other = _seed("doc-other", ["совершенно другой текст"], store.dim)
    await store.upsert(ns, other)
    filtered = await index.search_lexical(ns, "аренды", 5, StoreFilter(document_ids=("doc-other",)))
    assert filtered == [], "lexical filter leaked another document"

    removed = await store.delete_document(ns, "doc-ru")
    assert removed == 2, "store deleted unexpected amount"
    assert await index.count_lexical(ns) == await store.count(ns), (
        "delete left lexical entries behind"
    )
