"""Chunk-row access: writes, the vector query, document listings and metadata.

Every statement here targets the `chunks` table (or reads the document side table to keep a
listing honest). Canonical pages and blocks live in `canonical`; the BM25 path lives in
`lexical`. One row is one chunk, so upsert/replace/delete and the ANN read all share the same
transactional plumbing.
"""

from __future__ import annotations

import json
from collections.abc import Mapping, Sequence
from typing import TYPE_CHECKING, Any

from ocrrag_core import current_tenant_owner
from ocrrag_core.types import (
    ChunkVec,
    Document,
    DocumentChunks,
    DocumentStat,
    Embedding,
    Hit,
    StoreFilter,
)
from psycopg import AsyncConnection, AsyncCursor, sql

from . import canonical, mapping, schema

if TYPE_CHECKING:
    from .store import PgVectorStore

# How far past `k` the ANN window reaches. A namespace filter is applied after the graph
# walk, so the window must be wider than the answer to survive it: five namespaces in one
# table means roughly four of every five candidates are dropped.
EF_OVERSAMPLE = 4

_INSERT_SQL = sql.SQL(
    """
    INSERT INTO {table} (
        ns, chunk_id, document_id, text, page_from, page_to, order_idx,
        block_ids, attrs, embedding, tsv, doc_len
    )
    VALUES (
        %s, %s, %s, %s, %s, %s, %s, %s, %s::jsonb, %s::vector, to_tsvector('russian', %s),
        (
            SELECT coalesce(sum(nentry), 0)
            FROM ts_stat(format('SELECT to_tsvector(%%L, %%L)', 'russian', %s::text))
        )
    )
    ON CONFLICT (ns, chunk_id) DO UPDATE SET
        document_id = EXCLUDED.document_id,
        text = EXCLUDED.text,
        page_from = EXCLUDED.page_from,
        page_to = EXCLUDED.page_to,
        order_idx = EXCLUDED.order_idx,
        block_ids = EXCLUDED.block_ids,
        attrs = EXCLUDED.attrs,
        embedding = EXCLUDED.embedding,
        tsv = EXCLUDED.tsv,
        doc_len = EXCLUDED.doc_len
    """
)


async def upsert(store: PgVectorStore, ns: str, items: Sequence[ChunkVec]) -> None:
    if not items:
        return
    await store._insert(mapping.rows(store, ns, items))


async def insert(store: PgVectorStore, rows: Sequence[tuple[Any, ...]]) -> None:
    if not rows:
        return
    async with store._connection() as conn:
        await store._insert_rows(conn, rows)


async def insert_rows(
    store: PgVectorStore, conn: AsyncConnection[Any], rows: Sequence[tuple[Any, ...]]
) -> None:
    """Single hook on purpose: tests inject a failure here to prove atomicity."""
    if not rows:
        return
    stmt = _INSERT_SQL.format(table=sql.Identifier(schema.table(store)))
    async with conn.cursor() as cur:
        await cur.executemany(stmt, rows)
        await _refresh_stats(store, cur, rows)


async def query(
    store: PgVectorStore,
    ns: str,
    vec: Embedding,
    k: int,
    flt: StoreFilter | None = None,
) -> list[Hit]:
    if k <= 0:
        return []
    where, params = mapping.where(ns, flt)
    stmt = sql.SQL(
        """
        WITH q AS (SELECT %s::vector AS vec)
        SELECT c.chunk_id, c.document_id, c.text, c.page_from, c.page_to, c.order_idx,
               c.block_ids, c.attrs, 1 - (c.embedding <=> q.vec) AS score,
               coalesce(d.source, '') AS source
        FROM {table} AS c
        CROSS JOIN q
        LEFT JOIN {documents} AS d
               ON d.ns = c.ns AND d.document_id = c.document_id
        WHERE {where}
        ORDER BY c.embedding <=> q.vec, c.chunk_id
        LIMIT %s
        """
    ).format(
        table=sql.Identifier(schema.table(store)),
        documents=sql.Identifier(schema.documents_table(store)),
        where=where,
    )
    args = [mapping.vector_literal(store, vec), *params, k]
    rows = await fetch_ann(store, stmt, args, k=k)
    return [mapping.hit(row, "cosine") for row in rows]


async def fetch_ann(
    store: PgVectorStore,
    stmt: sql.SQL | sql.Composed,
    args: Sequence[Any],
    *,
    k: int = 0,
) -> list[tuple[Any, ...]]:
    """ANN query: `hnsw.ef_search` is thread-local, so it must be set per transaction.

    The walk is over one index per table, and the namespace is a filter applied *after*
    it, so a plain `ef_search = 40` answers a `LIMIT 40` with whatever survived the
    filter — 29 rows on this corpus, not 40. A short pool is indistinguishable from a
    worse ranking downstream, which is how a broken measurement gets read as a
    regression, so the window is over-sampled by the size of the ask.
    """
    async with store._connection() as conn, conn.cursor() as cur:
        await cur.execute(
            "SELECT set_config('hnsw.ef_search', %s, true)",
            (str(max(store._need_settings().hnsw_ef_search, k * EF_OVERSAMPLE)),),
        )
        await cur.execute(stmt, args)
        return await cur.fetchall()


async def replace_document(
    store: PgVectorStore,
    ns: str,
    document_id: str,
    items: Sequence[ChunkVec],
    *,
    source: str = "",
    document: Document | None = None,
) -> None:
    """Delete-then-insert in one transaction: no window with a half-swapped document.

    The source lives in a side table keyed by `(ns, document_id)`: chunks are the
    searchable rows, the uri is document metadata, and repeating it on every chunk
    would rewrite the whole document just to rename it.

    The canonical OCR result is written in the same transaction as the chunks, so
    `document()` can never return blocks that the current index does not cover, and a
    failed ingest leaves neither a new page nor new vectors (ADR-0031).

    The metadata row is deleted and written again, so its `created_at` would say "now" on
    every re-read. The arrival is read first and handed to the new row: a swap is the same
    document (store@10, ADR-0095). `FOR UPDATE` keeps two swaps of one document in line.
    """
    for item in items:
        if item.chunk.document_id != document_id:
            raise ValueError(
                f"chunk {item.chunk.id!r} belongs to {item.chunk.document_id!r}, "
                f"not to {document_id!r}"
            )
    if document is not None and document.id != document_id:
        raise ValueError(f"document {document.id!r} does not match {document_id!r}")
    rows = mapping.rows(store, ns, items)
    delete = sql.SQL("DELETE FROM {table} WHERE ns = %s AND document_id = %s").format(
        table=sql.Identifier(schema.table(store))
    )
    documents = sql.Identifier(schema.documents_table(store))
    # ADR-0075: the fence is a WITH CHECK, so the seed row must carry the claim as
    # its owner from birth; the canonical write below overwrites the tags, not this.
    claim = current_tenant_owner.get()
    seed_attrs = json.dumps({"owner": claim}, ensure_ascii=False) if claim else "{}"
    read_arrival = sql.SQL(
        "SELECT created_at FROM {documents} WHERE ns = %s AND document_id = %s FOR UPDATE"
    ).format(documents=documents)
    replace_source = sql.SQL(
        """
        INSERT INTO {documents} (ns, document_id, source, created_at, attrs)
        VALUES (%s, %s, %s, COALESCE(%s::timestamptz, now()), %s::jsonb)
        ON CONFLICT (ns, document_id) DO UPDATE SET source = EXCLUDED.source
        """
    ).format(documents=documents)
    async with store._connection() as conn:
        async with conn.cursor() as cur:
            await cur.execute(read_arrival, (ns, document_id))
            kept = await cur.fetchone()
            await cur.execute(delete, (ns, document_id))
            await canonical.delete_canonical(store, cur, ns, document_id)
            if rows:
                arrival = kept[0] if kept else None
                await cur.execute(replace_source, (ns, document_id, source, arrival, seed_attrs))
                if document is not None:
                    await canonical.write_document(store, cur, ns, document)
        await store._insert_rows(conn, rows)


async def delete_document(store: PgVectorStore, ns: str, document_id: str) -> int:
    stmt = sql.SQL("DELETE FROM {table} WHERE ns = %s AND document_id = %s").format(
        table=sql.Identifier(schema.table(store))
    )
    async with store._connection() as conn, conn.cursor() as cur:
        await cur.execute(stmt, (ns, document_id))
        removed = cur.rowcount
        await canonical.delete_canonical(store, cur, ns, document_id)
    return removed


async def count(store: PgVectorStore, ns: str) -> int:
    stmt = sql.SQL("SELECT count(*) FROM {table} WHERE ns = %s").format(
        table=sql.Identifier(schema.table(store))
    )
    async with store._connection() as conn, conn.cursor() as cur:
        await cur.execute(stmt, (ns,))
        row = await cur.fetchone()
    return int(row[0]) if row else 0


_STAT_COLUMNS = sql.SQL(
    """
    document_id, chunk_count,
    CASE WHEN page_count > 0 THEN 0 ELSE chunk_page_from END AS page_from,
    CASE WHEN page_count > 0 THEN page_count - 1 ELSE chunk_page_to END AS page_to,
    source, source_name, content_hash, title, title_source, heading, origin, attrs,
    page_count, created_at
    """
)


def _stat_select(store: PgVectorStore) -> sql.Composable:
    """The listing columns, read from the counters the chunk writer keeps (ADR-0068)."""
    return sql.SQL("SELECT {columns} FROM {documents}").format(
        columns=_STAT_COLUMNS,
        documents=sql.Identifier(schema.documents_table(store)),
    )


async def _refresh_stats(
    store: PgVectorStore, cur: AsyncCursor[Any], rows: Sequence[tuple[Any, ...]]
) -> None:
    """Keep the document counters equal to the chunk rows in the same transaction.

    A metadata row may not exist yet: a chunk-only `upsert` must stay visible to
    `document_stats`, just as it was when the listing grouped the chunks themselves.
    The upsert only touches the counters, so canonical metadata is preserved.
    """
    pairs = sorted({(str(row[0]), str(row[2])) for row in rows})
    if not pairs:
        return
    # ADR-0075: `ON CONFLICT DO UPDATE` checks the proposed row before the arbiter
    # runs, so the counters-only insert must seed the claim as its owner too — the
    # update then keeps the stored tags, it never widens them.
    claim = current_tenant_owner.get()
    seed = json.dumps({"owner": claim}, ensure_ascii=False) if claim else "{}"
    stmt = sql.SQL(
        """
        INSERT INTO {documents} (
            ns, document_id, chunk_count, chunk_page_from, chunk_page_to, chunk_len_sum,
            attrs
        )
        SELECT %s, %s, count(*)::integer, min(page_from), max(page_to),
               sum(greatest(doc_len, 0))::bigint, %s::jsonb
        FROM {table}
        WHERE ns = %s AND document_id = %s
        ON CONFLICT (ns, document_id) DO UPDATE SET
            chunk_count = EXCLUDED.chunk_count,
            chunk_page_from = EXCLUDED.chunk_page_from,
            chunk_page_to = EXCLUDED.chunk_page_to,
            chunk_len_sum = EXCLUDED.chunk_len_sum
        """
    ).format(
        documents=sql.Identifier(schema.documents_table(store)),
        table=sql.Identifier(schema.table(store)),
    )
    await cur.executemany(
        stmt, [(ns, document_id, seed, ns, document_id) for ns, document_id in pairs]
    )


async def document_stats(store: PgVectorStore, ns: str) -> tuple[DocumentStat, ...]:
    """One indexed read of the counters written with the chunks (ADR-0068).

    The page range follows `page_count` when the canonical document has one, and the
    covered chunk range otherwise; the migration materialises metadata rows for data
    written before store@3, so no document disappears from the listing.
    """
    stmt = _stat_select(store) + sql.SQL(" WHERE ns = %s AND chunk_count > 0 ORDER BY document_id")
    async with store._connection() as conn, conn.cursor() as cur:
        await cur.execute(stmt, (ns,))
        rows = await cur.fetchall()
    return tuple(mapping.document_stat(row) for row in rows)


async def _stat_by_id(store: PgVectorStore, ns: str, document_id: str) -> DocumentStat | None:
    stmt = _stat_select(store) + sql.SQL(" WHERE ns = %s AND document_id = %s")
    async with store._connection() as conn, conn.cursor() as cur:
        await cur.execute(stmt, (ns, document_id))
        row = await cur.fetchone()
    return None if row is None else mapping.document_stat(row)


async def document_stat(store: PgVectorStore, ns: str, document_id: str) -> DocumentStat | None:
    """One indexed document aggregate, or None when it is unknown (store@9)."""
    return await _stat_by_id(store, ns, document_id)


async def documents_by_source(
    store: PgVectorStore, ns: str, source: str
) -> tuple[DocumentStat, ...]:
    """Documents whose connector source is `source`, ordered by id (store@9)."""
    if not source:
        return ()
    stmt = _stat_select(store) + sql.SQL(
        " WHERE ns = %s AND source = %s AND chunk_count > 0 ORDER BY document_id"
    )
    async with store._connection() as conn, conn.cursor() as cur:
        await cur.execute(stmt, (ns, source))
        rows = await cur.fetchall()
    return tuple(mapping.document_stat(row) for row in rows)


async def document_by_hash(store: PgVectorStore, ns: str, content_hash: str) -> DocumentStat | None:
    """One indexed document for these exact bytes; the upload dedupe seam (ADR-0033)."""
    if not content_hash:
        return None
    stmt = _stat_select(store) + sql.SQL(" WHERE ns = %s AND content_hash = %s LIMIT 1")
    async with store._connection() as conn, conn.cursor() as cur:
        await cur.execute(stmt, (ns, content_hash))
        row = await cur.fetchone()
    return None if row is None else mapping.document_stat(row)


async def update_document_meta(
    store: PgVectorStore,
    ns: str,
    document_id: str,
    *,
    title: str | None = None,
    attrs: Mapping[str, str] | None = None,
) -> DocumentStat | None:
    """Rename and tag one document in one transaction (store@7, ADR-0036).

    The document update keeps the corpus listing honest; the chunk update is what
    makes `StoreFilter(attrs=...)` see the tag. Both run on one `_connection()`
    transaction, so no reader observes a listing whose tag cannot filter a search.
    """
    assignments: list[sql.Composable] = []
    params: list[Any] = []
    deletes: list[str] = []
    tags: dict[str, str] = {}
    if title is not None:
        assignments.append(sql.SQL("title = %s"))
        params.append(title)
        assignments.append(sql.SQL("title_source = %s"))
        params.append("uploader" if title else "")
    if attrs:
        deletes = [key for key, value in attrs.items() if not value]
        tags = {key: value for key, value in attrs.items() if value}
        assignments.append(sql.SQL("attrs = (attrs - %s::text[]) || %s::jsonb"))
        params.extend([deletes, json.dumps(tags, ensure_ascii=False)])

    documents = sql.Identifier(schema.documents_table(store))
    table = sql.Identifier(schema.table(store))
    async with store._connection() as conn, conn.cursor() as cur:
        if assignments:
            update = sql.SQL(
                "UPDATE {documents} SET {assignments} "
                "WHERE ns = %s AND document_id = %s AND page_count > 0"
            ).format(documents=documents, assignments=sql.SQL(", ").join(assignments))
            await cur.execute(update, [*params, ns, document_id])
            changed = cur.rowcount
        else:
            await cur.execute(
                sql.SQL(
                    "SELECT 1 FROM {documents} "
                    "WHERE ns = %s AND document_id = %s AND page_count > 0"
                ).format(documents=documents),
                (ns, document_id),
            )
            changed = 1 if await cur.fetchone() is not None else 0
        if not changed:
            # Unknown, or known only as chunks: `document()` reports the same None.
            return None
        if attrs:
            await cur.execute(
                sql.SQL(
                    "UPDATE {table} SET attrs = (attrs - %s::text[]) || %s::jsonb "
                    "WHERE ns = %s AND document_id = %s"
                ).format(table=table),
                (deletes, json.dumps(tags, ensure_ascii=False), ns, document_id),
            )
    return await _stat_by_id(store, ns, document_id)


async def chunks(
    store: PgVectorStore,
    ns: str,
    document_id: str,
    *,
    page_from: int | None = None,
    page_to: int | None = None,
) -> DocumentChunks:
    """The document's stored chunks in `order_idx`, optionally a page window.

    Two queries, not one: a window can be empty while the document still exists, and
    the client needs the source even then.
    """
    clauses = [sql.SQL("c.ns = %s"), sql.SQL("c.document_id = %s")]
    params: list[Any] = [ns, document_id]
    if page_from is not None:
        clauses.append(sql.SQL("c.page_to >= %s"))
        params.append(page_from)
    if page_to is not None:
        clauses.append(sql.SQL("c.page_from <= %s"))
        params.append(page_to)
    where = sql.SQL(" AND ").join(clauses)
    read_chunks = sql.SQL(
        """
        SELECT c.chunk_id, c.document_id, c.text, c.page_from, c.page_to, c.order_idx,
               c.block_ids, c.attrs
        FROM {table} AS c
        WHERE {where}
        ORDER BY c.order_idx, c.chunk_id
        """
    ).format(table=sql.Identifier(schema.table(store)), where=where)
    read_source = sql.SQL(
        "SELECT source FROM {documents} WHERE ns = %s AND document_id = %s"
    ).format(documents=sql.Identifier(schema.documents_table(store)))
    async with store._connection() as conn, conn.cursor() as cur:
        await cur.execute(read_source, (ns, document_id))
        source_row = await cur.fetchone()
        await cur.execute(read_chunks, params)
        rows = await cur.fetchall()
    return DocumentChunks(
        document_id=document_id,
        source=str(source_row[0]) if source_row else "",
        chunks=tuple(mapping.chunk(row) for row in rows),
    )
