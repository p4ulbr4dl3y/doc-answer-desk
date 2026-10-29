"""Lexical conformance: tsvector search over the same rows as the dense index."""

from __future__ import annotations

import pytest
from ocrrag_core.conformance.lexical import check_lexical
from ocrrag_core.types import Chunk, ChunkVec, StoreFilter
from ocrrag_plugin_store_pgvector.store import PgVectorStore

DIM = 8

pytestmark = [pytest.mark.integration]


def _seed(doc_id: str, texts: list[str]) -> list[ChunkVec]:
    items = []
    for order, text in enumerate(texts):
        vec = [0.0] * DIM
        vec[order % DIM] = 1.0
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


async def test_lexical_conformance(store: PgVectorStore, ns: str) -> None:
    await check_lexical(store, store, ns)


async def test_russian_analyzer_matches_morphology(store: PgVectorStore, ns: str) -> None:
    await store.upsert(
        ns,
        _seed("doc-ru", ["договор аренды помещения", "протокол собрания участников"]),
    )
    hits = await store.search_lexical(ns, "помещение", 5)
    assert [hit.chunk.id for hit in hits] == ["doc-ru:0"], "russian stemming not applied"
    assert hits[0].score_kind == "lexical"
    assert hits[0].chunk.document_id == "doc-ru"
    assert await store.count_lexical(ns) == await store.count(ns) == 2


async def test_question_matches_on_any_term(store: PgVectorStore, ns: str) -> None:
    """A question is a set of alternatives: no chunk contains all of its terms."""
    await store.upsert(
        ns,
        _seed(
            "doc-ru",
            [
                "договор аренды помещения",
                "протокол собрания участников",
                "сведения о доходах физического лица",
            ],
        ),
    )
    hits = await store.search_lexical(ns, "Какие сведения о доходах указаны в справке?", 5)
    assert "doc-ru:2" in [hit.chunk.id for hit in hits], "terms are still combined with AND"


async def test_numeric_lexemes_are_not_reanalyzed(store: PgVectorStore, ns: str) -> None:
    """Quoting lexemes keeps `369,9520` two alternatives instead of a proximity phrase."""
    await store.upsert(ns, _seed("doc-num", ["код 369 указан в отчёте, сумма 9520 рублей"]))
    hits = await store.search_lexical(ns, "369,9520", 5)
    assert [hit.chunk.id for hit in hits] == ["doc-num:0"], "lexemes analyzed twice"
    assert await store.search_lexical(ns, "111,222", 5) == []


async def test_lexical_degrades_on_empty_and_zero_k(store: PgVectorStore, ns: str) -> None:
    await store.upsert(ns, _seed("doc-ru", ["договор аренды помещения"]))
    assert await store.search_lexical(ns, "", 5) == []
    assert await store.search_lexical(ns, "   ", 5) == []
    assert await store.search_lexical(ns, "и в на", 5) == [], "stop-words only must return nothing"
    assert await store.search_lexical(ns, "аренды", 0) == []
    assert await store.search_lexical(ns, "аренды", -1) == []
    assert await store.search_lexical(ns, "ипотека", 5) == [], "unknown term must score nothing"


async def test_lexical_filter_and_delete(store: PgVectorStore, ns: str) -> None:
    await store.upsert(ns, _seed("doc-a", ["арендная плата за помещение"]))
    await store.upsert(ns, _seed("doc-b", ["арендная плата за оборудование"]))

    filtered = await store.search_lexical(ns, "арендная", 5, StoreFilter(document_ids=("doc-b",)))
    assert [hit.chunk.document_id for hit in filtered] == ["doc-b"]

    assert await store.delete_document(ns, "doc-b") == 1
    assert await store.count_lexical(ns) == await store.count(ns) == 1
    assert await store.search_lexical(ns, "оборудование", 5) == [], "delete left tsv behind"
