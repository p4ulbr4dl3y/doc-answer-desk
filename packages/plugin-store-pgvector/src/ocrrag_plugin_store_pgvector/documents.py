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

from ocrrag_core.types import (
    ChunkVec,
    Document,
    DocumentChunks,
    DocumentStat,
    Embedding,
    Hit,
    StoreFilter,
)
from psycopg import AsyncConnection, sql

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
    replace_source = sql.SQL(
        """
        INSERT INTO {documents} (ns, document_id, source)
        VALUES (%s, %s, %s)
        ON CONFLICT (ns, document_id) DO UPDATE SET source = EXCLUDED.source
        """
    ).format(documents=sql.Identifier(schema.documents_table(store)))
    async with store._connection() as conn:
        async with conn.cursor() as cur:
            await cur.execute(delete, (ns, document_id))
            await canonical.delete_canonical(store, cur, ns, document_id)
            if rows:
                await cur.execute(replace_source, (ns, document_id, source))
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


async def document_stats(store: PgVectorStore, ns: str) -> tuple[DocumentStat, ...]:
    """One grouped query: the page range is the min/max over stored chunks.

    The source comes from the side table, so a row written before store@3 still lists
    with an empty source instead of disappearing.
    """
    stmt = sql.SQL(
        """
        SELECT c.document_id, count(*),
               CASE WHEN max(d.page_count) > 0 THEN 0 ELSE min(c.page_from) END,
               CASE WHEN max(d.page_count) > 0 THEN max(d.page_count) - 1
                    ELSE max(c.page_to) END,
               coalesce(max(d.source), ''), coalesce(max(d.source_name), ''),
               coalesce(max(d.content_hash), ''), coalesce(max(d.title), ''),
               coalesce(max(d.title_source), ''), coalesce(max(d.heading), ''),
               coalesce(max(d.origin), ''), coalesce(d.attrs, '{{}}'::jsonb)
        FROM {table} AS c
        LEFT JOIN {documents} AS d
            ON d.ns = c.ns AND d.document_id = c.document_id
        WHERE c.ns = %s
        GROUP BY c.document_id, d.attrs
        ORDER BY c.document_id
        """
    ).format(
        table=sql.Identifier(schema.table(store)),
        documents=sql.Identifier(schema.documents_table(store)),
    )
    async with store._connection() as conn, conn.cursor() as cur:
        await cur.execute(stmt, (ns,))
        rows = await cur.fetchall()
    return tuple(mapping.document_stat(row) for row in rows)


async def document_by_hash(store: PgVectorStore, ns: str, content_hash: str) -> DocumentStat | None:
    """One indexed document for these exact bytes; the upload dedupe seam (ADR-0033)."""
    if not content_hash:
        return None
    stmt = sql.SQL(
        """
        SELECT d.document_id, count(c.chunk_id),
               CASE WHEN d.page_count > 0 THEN 0 ELSE min(c.page_from) END,
               CASE WHEN d.page_count > 0 THEN d.page_count - 1 ELSE max(c.page_to) END,
               d.source, d.source_name, d.content_hash, d.title,
               d.title_source, d.heading, d.origin, d.attrs
        FROM {documents} AS d
        LEFT JOIN {table} AS c
            ON c.ns = d.ns AND c.document_id = d.document_id
        WHERE d.ns = %s AND d.content_hash = %s
        GROUP BY d.ns, d.document_id, d.attrs
        LIMIT 1
        """
    ).format(
        documents=sql.Identifier(schema.documents_table(store)),
        table=sql.Identifier(schema.table(store)),
    )
    async with store._connection() as conn, conn.cursor() as cur:
        await cur.execute(stmt, (ns, content_hash))
        row = await cur.fetchone()
    if row is None or row[0] is None:
        return None
    return mapping.document_stat_from_hash(row)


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
    stats = await store.document_stats(ns)
    return next((stat for stat in stats if stat.document_id == document_id), None)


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
