"""Lexical conformance: tsvector search over the same rows as the dense index."""

from __future__ import annotations

import uuid

import psycopg
import pytest
from conftest import make_store
from ocrrag_core.conformance.lexical import check_lexical
from ocrrag_core.types import Chunk, ChunkVec, StoreFilter
from ocrrag_plugin_store_pgvector.settings import LOCAL_DSN
from ocrrag_plugin_store_pgvector.store import PgVectorStore

DIM = 8
TABLE = "chunks"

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
    assert hits[0].score_kind == "bm25"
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


def _scores(hits: list) -> dict[str, float]:
    return {hit.chunk.id: hit.score for hit in hits}


async def test_capabilities_declare_bm25(store: PgVectorStore) -> None:
    assert "bm25" in store.capabilities.extra["score_kinds"].split(",")


async def test_idf_weighs_a_rare_term_above_a_common_one(store: PgVectorStore, ns: str) -> None:
    """`ts_rank_cd` has no IDF: a term every chunk repeats would be as good as a rare one."""
    await store.upsert(
        ns, _seed("doc-filler", [f"общий признак раздела {index}" for index in range(9)])
    )
    await store.upsert(ns, _seed("doc-rare", ["редкий случай в отчёте"]))

    hits = await store.search_lexical(ns, "редкий общий", 10)
    scores = _scores(hits)
    assert hits[0].chunk.id == "doc-rare:0", "a term unique to one chunk did not win"
    assert scores["doc-rare:0"] > max(
        score for chunk_id, score in scores.items() if chunk_id != "doc-rare:0"
    )


async def test_term_frequency_saturates(ns: str) -> None:
    """Repeating a term adds less and less, so one chunk cannot win by repetition alone."""
    store = await make_store(bm25_b=0.0)  # no length normalisation: isolate the tf part
    try:
        for repeats in (1, 4, 16):
            await store.upsert(ns, _seed(f"doc-tf{repeats}", [" ".join(["ставка"] * repeats)]))
        hits = await store.search_lexical(ns, "ставка", 5)
        scores = _scores(hits)
        one, four, sixteen = (scores[f"doc-tf{count}:0"] for count in (1, 4, 16))
        assert one < four < sixteen, "term frequency must still help"
        assert (sixteen - four) < (four - one), "gain per repetition must shrink"
        assert sixteen < 2.2 * one, "score must stay below the k1+1 asymptote"
    finally:
        await store.aclose()


async def test_length_normalisation_prefers_the_short_chunk(store: PgVectorStore, ns: str) -> None:
    """Same term once in both chunks: the long one must pay for its length."""
    long_text = "налоговый вычет " + " ".join(f"слово{index}" for index in range(60))
    await store.upsert(ns, _seed("doc-short", ["налоговый вычет"]))
    await store.upsert(ns, _seed("doc-long", [long_text]))

    hits = await store.search_lexical(ns, "налоговый вычет", 5)
    assert [hit.chunk.id for hit in hits] == ["doc-short:0", "doc-long:0"]

    # Control: with b=0 the same two chunks score the same, so the order above is the norm.
    flat = await make_store(bm25_b=0.0)
    try:
        control_ns = f"{ns}-b0"
        await flat.upsert(control_ns, _seed("doc-short", ["налоговый вычет"]))
        await flat.upsert(control_ns, _seed("doc-long", [long_text]))
        scores = _scores(await flat.search_lexical(control_ns, "налоговый вычет", 5))
        assert scores["doc-short:0"] == pytest.approx(scores["doc-long:0"], rel=1e-9)
    finally:
        await flat.aclose()


def _doc_lengths(ns: str, table: str = TABLE) -> dict[str, int]:
    with psycopg.connect(LOCAL_DSN, autocommit=True) as conn:
        rows = conn.execute(
            f"SELECT chunk_id, doc_len FROM {table} WHERE ns = %s ORDER BY chunk_id", (ns,)
        ).fetchall()
    return {chunk_id: length for chunk_id, length in rows}


async def test_doc_len_backfill_restores_rows_written_before_bm25(
    store: PgVectorStore, ns: str
) -> None:
    """Old rows carry `doc_len = -1`: the first search must compute it, not skip the row."""
    await store.upsert(
        ns, _seed("doc-old", ["арендная плата за помещение", "протокол собрания участников"])
    )
    ingested = _doc_lengths(ns)
    assert all(length > 0 for length in ingested.values()), "upsert did not record doc_len"

    with psycopg.connect(LOCAL_DSN, autocommit=True) as conn:
        conn.execute(f"UPDATE {TABLE} SET doc_len = -1 WHERE ns = %s", (ns,))

    hits = await store.search_lexical(ns, "помещение", 5)
    assert [hit.chunk.id for hit in hits] == ["doc-old:0"], "backfilled rows are not searchable"
    assert _doc_lengths(ns) == ingested, "doc_len from the backfill differs from ingest"


async def test_doc_len_equals_the_term_count(store: PgVectorStore, ns: str) -> None:
    """`doc_len` is what `ts_stat` reports, so scores cannot drift from the analyzer."""
    await store.upsert(ns, _seed("doc-len", ["мама мыла раму мама"]))
    with psycopg.connect(LOCAL_DSN, autocommit=True) as conn:
        row = conn.execute(
            f"""
            SELECT c.doc_len,
                   (SELECT sum(s.nentry) FROM ts_stat(format(
                       'SELECT tsv FROM {TABLE} WHERE ns = %%L AND chunk_id = %%L',
                       c.ns, c.chunk_id)) AS s)
            FROM {TABLE} AS c
            WHERE c.ns = %s
            """,
            (ns,),
        ).fetchone()
    assert row is not None
    assert row[0] == row[1] == 4, "doc_len must count lexeme occurrences, not distinct lexemes"


async def test_table_without_doc_len_is_migrated_on_setup(pg_available: bool) -> None:
    """A deployment that predates BM25 must gain the column, not fail on the missing one."""
    table = f"bm25_old_{uuid.uuid4().hex[:8]}"
    first = await make_store(table=table)
    with psycopg.connect(LOCAL_DSN, autocommit=True) as conn:
        conn.execute(f"ALTER TABLE {table} DROP COLUMN doc_len")
    await first.aclose()

    second = await make_store(table=table)
    try:
        ns = f"it_{uuid.uuid4().hex[:12]}"
        await second.upsert(ns, _seed("doc-old", ["арендная плата за помещение"]))
        assert _doc_lengths(ns, table)["doc-old:0"] > 0, "setup did not add doc_len"
        hits = await second.search_lexical(ns, "помещение", 5)
        assert [hit.chunk.id for hit in hits] == ["doc-old:0"]
    finally:
        await second.aclose()
        with psycopg.connect(LOCAL_DSN, autocommit=True) as conn:
            conn.execute(f"DROP TABLE {table}")
