"""Store conformance plus the properties the pipeline relies on: atomicity, idempotency."""

from __future__ import annotations

import random
import uuid
from datetime import timedelta
from types import MappingProxyType
from typing import Any

import psycopg
import pytest
from conftest import DSN, KNOBS, TABLE, drop_tables
from ocrrag_core.conformance.store import check_store, seed_document, seed_items
from ocrrag_core.errors import StoreUnavailable
from ocrrag_core.types import ChunkVec, StoreFilter
from ocrrag_plugin_store_pgvector.settings import PgVectorSettings
from ocrrag_plugin_store_pgvector.store import PgVectorStore

DIM = 8

pytestmark = [pytest.mark.integration, pytest.mark.postgres]


def _with_attrs(item: ChunkVec, attrs: dict[str, str]) -> ChunkVec:
    return item.model_copy(update={"chunk": item.chunk.model_copy(update={"attrs": attrs})})


def _with_text(item: ChunkVec, text: str) -> ChunkVec:
    return item.model_copy(update={"chunk": item.chunk.model_copy(update={"text": text})})


def _crowded(doc_id: str, n: int, around: tuple[float, ...], *, seed: int) -> list[ChunkVec]:
    """`n` chunk vectors crowded around one point: two namespaces then interleave in a walk."""
    rng = random.Random(seed)
    return [
        item.model_copy(
            update={"embedding": tuple(value + rng.uniform(-0.05, 0.05) for value in around)}
        )
        for item in seed_items(doc_id, n, len(around))
    ]


async def test_store_conformance(store: PgVectorStore, ns: str) -> None:
    await check_store(store, ns)


async def test_upsert_is_idempotent_per_chunk_id(store: PgVectorStore, ns: str) -> None:
    items = seed_items("doc-a", 3, DIM)
    await store.upsert(ns, items)
    await store.upsert(ns, items)
    assert await store.count(ns) == 3

    rewritten = [_with_text(item, "переписанный текст") for item in items]
    await store.upsert(ns, rewritten)
    assert await store.count(ns) == 3, "second upsert appended instead of overwriting"
    hits = await store.query(ns, rewritten[0].embedding, 3)
    assert hits[0].chunk.text == "переписанный текст"


async def test_stats_counters_migrate_from_old_schema(pg_available: bool) -> None:
    """Rows written before this change still list, with counters backfilled."""
    table = f"mig_{uuid.uuid4().hex[:12]}"
    docs = f"{table}_documents"
    dim = 8
    vector = "[" + ",".join(["0.1"] * dim) + "]"
    try:
        with psycopg.connect(DSN, autocommit=True) as conn:
            conn.execute("CREATE EXTENSION IF NOT EXISTS vector")
            conn.execute(
                f"CREATE TABLE {table} (ns text NOT NULL, chunk_id text NOT NULL, "
                f"document_id text NOT NULL, text text NOT NULL, page_from integer NOT NULL, "
                f"page_to integer NOT NULL, order_idx integer NOT NULL, block_ids text[] NOT NULL "
                f"DEFAULT '{{}}', attrs jsonb NOT NULL DEFAULT '{{}}'::jsonb, "
                f"embedding vector({dim}) NOT NULL, tsv tsvector NOT NULL, "
                f"doc_len integer NOT NULL DEFAULT -1, PRIMARY KEY (ns, chunk_id))"
            )
            conn.execute(
                f"CREATE TABLE {docs} (ns text NOT NULL, document_id text NOT NULL, "
                f"source text NOT NULL DEFAULT '', source_name text NOT NULL DEFAULT '', "
                f"content_hash text NOT NULL DEFAULT '', media_type text NOT NULL DEFAULT '', "
                f"page_count integer NOT NULL DEFAULT 0, title text NOT NULL DEFAULT '', "
                f"title_source text NOT NULL DEFAULT '', heading text NOT NULL DEFAULT '', "
                f"origin text NOT NULL DEFAULT '', attrs jsonb NOT NULL DEFAULT '{{}}'::jsonb, "
                f"created_at timestamptz NOT NULL DEFAULT now(), PRIMARY KEY (ns, document_id))"
            )
            conn.execute(
                f"INSERT INTO {table} (ns, chunk_id, document_id, text, page_from, page_to, "
                f"order_idx, embedding, tsv) VALUES ('ns', 'c1', 'doc1', 'text', 0, 2, 0, "
                f"'{vector}'::vector, to_tsvector('simple', 'text'))"
            )
            conn.execute(
                f"INSERT INTO {docs} (ns, document_id, source) VALUES ('ns', 'doc1', 'src.txt')"
            )

        plugin = PgVectorStore()
        settings = PgVectorSettings(dsn=DSN, dim=dim, table=table, **KNOBS)
        await plugin.setup(settings, MappingProxyType({}))
        try:
            stats = await plugin.document_stats("ns")
            assert len(stats) == 1
            assert stats[0].document_id == "doc1"
            assert stats[0].chunks == 1
            assert (stats[0].page_from, stats[0].page_to) == (0, 2)
            assert stats[0].source == "src.txt"
            with psycopg.connect(DSN) as conn:
                row = conn.execute(
                    f"SELECT chunk_count, chunk_page_from, chunk_page_to FROM {docs} "
                    f"WHERE ns = 'ns' AND document_id = 'doc1'"
                ).fetchone()
            assert row == (1, 0, 2)
        finally:
            await plugin.aclose()
    finally:
        drop_tables(table)


async def test_query_filters_k0_and_scores(store: PgVectorStore, ns: str) -> None:
    items = seed_items("doc-a", 2, DIM)
    items[0] = _with_attrs(items[0], {"lang": "ru"})
    await store.upsert(ns, items)
    await store.upsert(ns, seed_items("doc-b", 2, DIM))
    assert await store.count(ns) == 4

    assert await store.query(ns, items[0].embedding, 0) == [], "k=0 must return no hits"
    assert await store.query(ns, items[0].embedding, -3) == [], "k<0 must return no hits"

    by_document = await store.query(
        ns, items[0].embedding, 10, StoreFilter(document_ids=("doc-b",))
    )
    assert {hit.chunk.document_id for hit in by_document} == {"doc-b"}

    by_attr = await store.query(ns, items[0].embedding, 10, StoreFilter(attrs={"lang": "ru"}))
    assert [hit.chunk.id for hit in by_attr] == ["doc-a:0"]
    assert by_attr[0].score_kind == "cosine"
    assert by_attr[0].chunk.block_ids == ()
    assert by_attr[0].chunk.attrs == {"lang": "ru"}


async def test_hits_carry_the_document_uri(store: PgVectorStore, ns: str) -> None:
    """Dense and lexical hits name the document, not the store that read the row."""
    document = seed_document("doc-src")
    items = seed_items(document.id, 2, DIM)
    await store.replace_document(ns, document.id, items, source=document.source, document=document)

    dense = await store.query(ns, items[0].embedding, 5)
    assert dense
    assert all(item.source == document.source for item in dense)

    lexical = await store.search_lexical(ns, "chunk", 5)
    assert lexical
    assert all(item.source == document.source for item in lexical)


async def test_update_document_meta_writes_document_and_chunks(
    store: PgVectorStore, ns: str
) -> None:
    """A tag lives in two rows: the corpus listing and the chunk filter must agree."""
    document = seed_document("doc-meta")
    items = [_with_attrs(item, {"split": "layout"}) for item in seed_items(document.id, 2, DIM)]
    await store.replace_document(ns, document.id, items, source=document.source, document=document)

    renamed = await store.update_document_meta(ns, document.id, title="Акт за октябрь")
    assert renamed is not None
    assert renamed.title == "Акт за октябрь"
    assert renamed.title_source == "uploader"
    assert renamed.heading == document.heading, "a rename must keep the OCR heading"
    assert renamed.attrs == document.attrs, "a rename must not touch the tags"

    tagged = await store.update_document_meta(
        ns, document.id, attrs={"collection": "2026", "ocr": ""}
    )
    assert tagged is not None
    assert tagged.attrs == {"collection": "2026"}
    hits = await store.query(ns, items[0].embedding, 10, StoreFilter(attrs={"collection": "2026"}))
    assert {hit.chunk.document_id for hit in hits} == {document.id}
    assert all(hit.chunk.attrs.get("split") == "layout" for hit in hits), (
        "a tag must merge into chunk attrs, not replace the chunker's own keys"
    )
    stored = await store.document(ns, document.id)
    assert stored is not None
    assert stored.attrs == {"collection": "2026"}
    assert (stored.title, stored.title_source) == ("Акт за октябрь", "uploader")

    assert await store.update_document_meta(ns, "missing", title="Нет") is None


async def test_delete_document_counts(store: PgVectorStore, ns: str) -> None:
    await store.upsert(ns, seed_items("doc-a", 3, DIM))
    assert await store.delete_document(ns, "doc-a") == 3
    assert await store.delete_document(ns, "doc-a") == 0
    assert await store.count(ns) == 0


async def test_a_reread_keeps_the_arrival_and_a_delete_ends_it(
    store: PgVectorStore, ns: str
) -> None:
    """`replace_document` rewrites the metadata row; the arrival must not ride on it."""
    doc = seed_document("doc-arrival")
    items = seed_items(doc.id, 2, DIM)
    await store.replace_document(ns, doc.id, items, source=doc.source, document=doc)
    first = await store.document_stat(ns, doc.id)
    assert first is not None
    assert first.added_at is not None
    assert first.added_at.utcoffset() == timedelta(0), "the port speaks UTC, not the session zone"

    await store.replace_document(ns, doc.id, items[:1], source=doc.source, document=doc)
    reread = await store.document_stat(ns, doc.id)
    assert reread is not None
    assert reread.added_at == first.added_at, "a re-read is the same document"

    await store.delete_document(ns, doc.id)
    await store.replace_document(ns, doc.id, items, source=doc.source, document=doc)
    again = await store.document_stat(ns, doc.id)
    assert again is not None
    assert again.added_at is not None
    assert again.added_at > first.added_at, "a deleted document that comes back is new"


async def test_replace_document_rolls_back_mid_insert(
    store: PgVectorStore, ns: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A crash in the middle of the swap must leave the previous document intact."""
    old = seed_items("doc-a", 3, DIM)
    await store.upsert(ns, old)
    await store.upsert(ns, seed_items("doc-b", 2, DIM))

    original: Any = store._insert_rows

    async def failing_insert(conn: Any, rows: Any) -> None:
        await original(conn, rows[:1])
        raise StoreUnavailable("injected failure in the middle of the insert")

    monkeypatch.setattr(store, "_insert_rows", failing_insert)
    with pytest.raises(StoreUnavailable):
        await store.replace_document(ns, "doc-a", seed_items("doc-a", 3, DIM))
    monkeypatch.undo()

    assert await store.count(ns) == 5, "rollback lost the other document"
    kept = await store.query(ns, old[0].embedding, 10, StoreFilter(document_ids=("doc-a",)))
    assert sorted(hit.chunk.id for hit in kept) == ["doc-a:0", "doc-a:1", "doc-a:2"]
    assert await store.replace_document(ns, "doc-a", []) is None
    assert await store.count(ns) == 2


async def test_replace_document_rejects_foreign_chunks(store: PgVectorStore, ns: str) -> None:
    await store.upsert(ns, seed_items("doc-b", 1, DIM))
    with pytest.raises(ValueError, match="belongs to"):
        await store.replace_document(ns, "doc-a", seed_items("doc-b", 1, DIM))
    assert await store.count(ns) == 1, "rejected replace must not touch the table"


async def test_setup_is_idempotent_and_namespaces_are_isolated(
    store: PgVectorStore, ns: str
) -> None:
    await store.upsert(ns, seed_items("doc-a", 2, DIM))
    again = PgVectorStore()
    await again.setup(
        PgVectorSettings(dsn=DSN, dim=DIM, table=TABLE, **KNOBS), MappingProxyType({})
    )
    try:
        assert await again.count(ns) == 2, "re-running setup lost data"
        assert await again.count(f"{ns}_other") == 0, "namespaces are not isolated"
    finally:
        await again.aclose()


async def test_dim_mismatch_raises_store_unavailable(store: PgVectorStore) -> None:
    wrong = PgVectorStore()
    settings = PgVectorSettings(dsn=DSN, dim=DIM + 1, table=TABLE, **KNOBS)
    with pytest.raises(StoreUnavailable, match=r"store\.dim"):
        await wrong.setup(settings, MappingProxyType({}))
    await wrong.aclose()


async def test_aclose_closes_pool(store: PgVectorStore, ns: str) -> None:
    plugin = PgVectorStore()
    await plugin.setup(
        PgVectorSettings(dsn=DSN, dim=DIM, table=TABLE, **KNOBS), MappingProxyType({})
    )
    await plugin.aclose()
    with pytest.raises(StoreUnavailable, match=r"not set up"):
        await plugin.count(ns)


async def test_a_namespace_filter_does_not_shorten_the_window(
    store: PgVectorStore, ns: str
) -> None:
    """`k` asked for is `k` returned: the namespace filter runs after the graph walk.

    One HNSW index per table, one table for every namespace: the walk ranks candidates from
    all of them and the filter discards the strangers afterwards, so a 40-row window answered
    with about half. Downstream a short pool is indistinguishable from a worse ranking, which
    is how a broken measurement reads as a regression.
    """
    query = seed_items("doc-a", 1, DIM)[0].embedding
    await store.upsert(ns, _crowded("doc-a", 40, query, seed=1))
    await store.upsert(f"{ns}-other", _crowded("doc-b", 400, query, seed=2))

    hits = await store.query(ns, query, 40)

    assert len(hits) == 40, "the namespace filter shortened the pool"
    assert {hit.chunk.document_id for hit in hits} == {"doc-a"}
