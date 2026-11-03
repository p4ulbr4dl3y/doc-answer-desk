"""Postgres + pgvector: `Store` and `LexicalIndex` on the same table, one transaction.

Vectors, chunk metadata and the lexical index live in one row, so `upsert` and
`replace_document` update all three views atomically (ADR-0003). No ORM: psycopg 3
async + a connection pool, SQL as `psycopg.sql` composables.
"""

from __future__ import annotations

import json
import logging
import math
import re
from collections.abc import AsyncIterator, Mapping, Sequence
from contextlib import asynccontextmanager
from typing import Any

import psycopg
from ocrrag_core import refine_type
from ocrrag_core.errors import PermanentError, StoreUnavailable
from ocrrag_core.types import (
    BBox,
    Block,
    Capabilities,
    Chunk,
    ChunkVec,
    Document,
    DocumentChunks,
    DocumentStat,
    Embedding,
    Hit,
    Page,
    ScoreKind,
    StoreFilter,
    TableCell,
    TableData,
    TableRow,
)
from psycopg import AsyncConnection, AsyncCursor, sql
from psycopg_pool import AsyncConnectionPool, PoolTimeout
from pydantic import BaseModel

from .settings import PgVectorSettings

log = logging.getLogger(__name__)

_DIM_RE = re.compile(r"^vector\((?P<dim>\d+)\)$")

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

# BM25 over the tsvector the store already keeps: real IDF and term-frequency saturation,
# unlike `ts_rank_cd`, which ranks by cover density (ADR-0012 keeps `bm25` for exactly this).
# The analyzer is the table's `russian` config, so there is no second tokenizer to drift from
# the index; frequencies come from `ts_stat` on the same row, document lengths from `doc_len`.
#
# Query semantics: the terms of a question are alternatives, not requirements. `plainto_tsquery`
# joins them with `&`, so a natural-language question demanded one chunk with every term and
# matched almost nothing (docs/experiments/2026-10-30-lexical-or-semantics.md). Here the query
# is built from the lexemes the analyzer already produced and joined with `|`.
#
# `quote_literal` is not cosmetic: re-parsing unquoted lexemes through `to_tsquery` applies the
# analyzer again and turns `369,9520` into the phrase `'369' <-> '9520'`, tightening the query.
# A question of stop-words only leaves `string_agg` empty, the cast yields NULL, `tsv @@ NULL`
# is NULL, and the statement returns no rows instead of failing with a syntax error.
_LEXICAL_SQL = sql.SQL(
    """
    WITH scope AS MATERIALIZED (
        SELECT %s::text AS ns,
               tsvector_to_array(to_tsvector('russian', %s::text)) AS terms
    ),
    tsq AS MATERIALIZED (
        SELECT (
            SELECT string_agg(quote_literal(lexeme), ' | ')
            FROM scope, unnest(scope.terms) AS lexeme
        )::tsquery AS query
    ),
    stats AS MATERIALIZED (
        SELECT count(*)::float AS docs,
               coalesce(avg(c.doc_len), 0)::float AS avgdl
        FROM {table} AS c, scope
        WHERE c.ns = scope.ns
    ),
    df AS (
        SELECT term,
               (
                   SELECT count(*)::float
                   FROM {table} AS c, scope
                   WHERE c.ns = scope.ns AND c.tsv @@ quote_literal(term)::tsquery
               ) AS docs
        FROM scope, unnest(scope.terms) AS term
    ),
    matched AS MATERIALIZED (
        -- Only the id and the length: `text` of every match would be megabytes of heap for a
        -- ten-term question. The final join fetches the columns of the k rows we return.
        SELECT c.chunk_id, c.doc_len
        FROM {table} AS c, tsq
        WHERE c.tsv @@ tsq.query AND {where}
    ),
    tf AS (
        SELECT m.chunk_id, s.word, s.nentry::float AS tf
        FROM matched AS m
        CROSS JOIN scope
        CROSS JOIN LATERAL ts_stat(
            format(
                'SELECT tsv FROM {table} WHERE ns = %%L AND chunk_id = %%L',
                scope.ns, m.chunk_id
            )
        ) AS s
        WHERE s.word = ANY(scope.terms)
    ),
    scored AS (
        SELECT m.chunk_id,
               sum(
                   ln(1 + (st.docs - df.docs + 0.5) / (df.docs + 0.5))
                   * tf.tf * (%s + 1)
                   / (tf.tf + %s * (1 - %s + %s * m.doc_len / NULLIF(st.avgdl, 0)))
               ) AS score
        FROM matched AS m
        JOIN tf ON tf.chunk_id = m.chunk_id
        JOIN df ON df.term = tf.word
        CROSS JOIN stats AS st
        GROUP BY m.chunk_id
    ),
    best AS (
        SELECT chunk_id, score FROM scored ORDER BY score DESC, chunk_id LIMIT %s
    )
    SELECT c.chunk_id, c.document_id, c.text, c.page_from, c.page_to, c.order_idx,
           c.block_ids, c.attrs, best.score
    FROM best
    JOIN {table} AS c ON c.ns = %s AND c.chunk_id = best.chunk_id
    ORDER BY best.score DESC, best.chunk_id
    """
)


# Rows written before BM25 carry `doc_len = -1`; one statement fixes a whole namespace with the
# same `tsv` the index keeps, so the numbers stay consistent with `ts_stat` at query time.
_BACKFILL_SQL = sql.SQL(
    """
    UPDATE {table} AS c
    SET doc_len = coalesce(
        (
            SELECT sum(s.nentry)
            FROM ts_stat(
                format(
                    'SELECT tsv FROM {table} WHERE ns = %%L AND chunk_id = %%L',
                    %s::text, c.chunk_id
                )
            ) AS s
        ),
        0
    )
    WHERE c.ns = %s AND c.doc_len < 0
    """
)


class PgVectorStore:
    """Store + LexicalIndex over one `chunks` table. Addressed by namespace (ns)."""

    name = "pgvector"
    protocol_version = "store@7"
    settings_model = PgVectorSettings
    capabilities = Capabilities(
        incremental=True,
        extra={
            "backend": "pgvector",
            "index": "hnsw",
            "metric": "cosine",
            "analyzer": "russian",
            "score_kinds": "cosine,bm25",
        },
    )

    # `dim` is only known after setup(): the config arrives through `setup()`.
    dim: int = 0

    def __init__(self) -> None:
        self._settings: PgVectorSettings | None = None
        self._pool: AsyncConnectionPool[AsyncConnection[Any]] | None = None

    # --- lifecycle ---------------------------------------------------------

    async def setup(self, config: BaseModel, deps: Mapping[str, Any]) -> None:
        settings = PgVectorSettings.model_validate(config)
        pool: AsyncConnectionPool[AsyncConnection[Any]] = AsyncConnectionPool(
            conninfo=settings.dsn,
            min_size=1,
            max_size=settings.pool_size,
            open=False,
            timeout=15.0,
            kwargs={"application_name": "ocrrag-store-pgvector"},
        )
        try:
            await pool.open(wait=True, timeout=5.0)
        except (psycopg.Error, PoolTimeout, OSError) as exc:
            await pool.close()
            raise StoreUnavailable(
                f"pgvector: cannot reach postgres ({type(exc).__name__}: {exc})"
            ) from exc

        self._settings = settings
        self.dim = settings.dim
        self._pool = pool
        try:
            await self._install_schema()
        except BaseException:
            await self.aclose()
            raise
        log.info(
            "pgvector store ready",
            extra={"table": settings.table, "dim": settings.dim, "pool_size": settings.pool_size},
        )

    async def aclose(self) -> None:
        pool, self._pool = self._pool, None
        if pool is not None:
            await pool.close()

    # --- Store -------------------------------------------------------------

    async def upsert(self, ns: str, items: Sequence[ChunkVec]) -> None:
        if not items:
            return
        await self._insert(self._rows(ns, items))

    async def query(
        self,
        ns: str,
        vec: Embedding,
        k: int,
        flt: StoreFilter | None = None,
    ) -> list[Hit]:
        if k <= 0:
            return []
        where, params = self._where(ns, flt)
        stmt = sql.SQL(
            """
            WITH q AS (SELECT %s::vector AS vec)
            SELECT c.chunk_id, c.document_id, c.text, c.page_from, c.page_to, c.order_idx,
                   c.block_ids, c.attrs, 1 - (c.embedding <=> q.vec) AS score
            FROM {table} AS c, q
            WHERE {where}
            ORDER BY c.embedding <=> q.vec, c.chunk_id
            LIMIT %s
            """
        ).format(table=sql.Identifier(self._table()), where=where)
        args = [self._vector_literal(vec), *params, k]
        rows = await self._fetch_ann(stmt, args, k=k)
        return [self._hit(row, "cosine") for row in rows]

    async def replace_document(
        self,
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
        rows = self._rows(ns, items)
        delete = sql.SQL("DELETE FROM {table} WHERE ns = %s AND document_id = %s").format(
            table=sql.Identifier(self._table())
        )
        replace_source = sql.SQL(
            """
            INSERT INTO {documents} (ns, document_id, source)
            VALUES (%s, %s, %s)
            ON CONFLICT (ns, document_id) DO UPDATE SET source = EXCLUDED.source
            """
        ).format(documents=sql.Identifier(self._documents_table()))
        async with self._connection() as conn:
            async with conn.cursor() as cur:
                await cur.execute(delete, (ns, document_id))
                await self._delete_canonical(cur, ns, document_id)
                if rows:
                    await cur.execute(replace_source, (ns, document_id, source))
                    if document is not None:
                        await self._write_document(cur, ns, document)
            await self._insert_rows(conn, rows)

    async def document(self, ns: str, document_id: str) -> Document | None:
        """Reassemble pages, typed blocks and structured tables from the canonical rows."""
        sql_document = sql.SQL(
            """
            SELECT source, source_name, content_hash, media_type, attrs, page_count, title,
                   title_source, heading, origin
            FROM {documents}
            WHERE ns = %s AND document_id = %s
            """
        ).format(documents=sql.Identifier(self._documents_table()))
        sql_pages = sql.SQL(
            "SELECT page_no, width, height FROM {pages} WHERE ns = %s AND document_id = %s "
            "ORDER BY page_no"
        ).format(pages=sql.Identifier(self._pages_table()))
        sql_blocks = sql.SQL(
            """
            SELECT block_id, page_no, kind, text, bbox, confidence
            FROM {blocks}
            WHERE ns = %s AND document_id = %s
            ORDER BY page_no, order_idx, block_id
            """
        ).format(blocks=sql.Identifier(self._blocks_table()))
        sql_tables = sql.SQL(
            "SELECT table_id, table_no, page_no, block_id FROM {tables} "
            "WHERE ns = %s AND document_id = %s ORDER BY page_no, table_no"
        ).format(tables=sql.Identifier(self._tables_table()))
        sql_cells = sql.SQL(
            """
            SELECT table_id, row_no, col_no, rowspan, colspan, header, text
            FROM {cells}
            WHERE ns = %s AND document_id = %s
            ORDER BY table_id, row_no, col_no
            """
        ).format(cells=sql.Identifier(self._cells_table()))
        async with self._connection() as conn, conn.cursor() as cur:
            await cur.execute(sql_document, (ns, document_id))
            meta = await cur.fetchone()
            if meta is None or int(meta[5]) == 0:
                # A metadata row without pages is a chunk-only document: there is no
                # canonical text to return, and inventing an empty one would hide that.
                return None
            await cur.execute(sql_pages, (ns, document_id))
            page_rows = await cur.fetchall()
            await cur.execute(sql_blocks, (ns, document_id))
            block_rows = await cur.fetchall()
            await cur.execute(sql_tables, (ns, document_id))
            table_rows = await cur.fetchall()
            await cur.execute(sql_cells, (ns, document_id))
            cell_rows = await cur.fetchall()
        return Document(
            id=document_id,
            source=str(meta[0]),
            source_name=str(meta[1]),
            content_hash=str(meta[2]),
            media_type=str(meta[3]),
            attrs={str(key): str(value) for key, value in dict(meta[4] or {}).items()},
            title=str(meta[6]),
            title_source=str(meta[7]),  # type: ignore[arg-type]
            heading=str(meta[8]),
            origin=str(meta[9]),  # type: ignore[arg-type]
            pages=self._pages(page_rows, block_rows, table_rows, cell_rows),
        )

    def _pages(
        self,
        page_rows: Sequence[tuple[Any, ...]],
        block_rows: Sequence[tuple[Any, ...]],
        table_rows: Sequence[tuple[Any, ...]],
        cell_rows: Sequence[tuple[Any, ...]],
    ) -> tuple[Page, ...]:
        """Join the four canonical reads into the IR, preserving stored order.

        Reading is one query per level, not a join: a join over blocks x cells would
        multiply a two-cell row by its page's block count and lose the order it implies.
        """
        cells_by_table: dict[str, dict[int, list[TableCell]]] = {}
        for table_id, row_no, _col_no, rowspan, colspan, header, text in cell_rows:
            cells_by_table.setdefault(str(table_id), {}).setdefault(int(row_no), []).append(
                TableCell(
                    text=str(text),
                    rowspan=int(rowspan),
                    colspan=int(colspan),
                    header=bool(header),
                )
            )
        tables_by_block: dict[tuple[int, str], list[TableData]] = {}
        for table_id, _table_no, page_no, block_id in table_rows:
            rows = cells_by_table.get(str(table_id), {})
            tables_by_block.setdefault((int(page_no), str(block_id)), []).append(
                TableData(
                    rows=tuple(TableRow(cells=tuple(cells)) for _row, cells in sorted(rows.items()))
                )
            )
        blocks_by_page: dict[int, list[Block]] = {}
        for block_id, page_no, kind, text, bbox, confidence in block_rows:
            blocks_by_page.setdefault(int(page_no), []).append(
                Block(
                    id=str(block_id),
                    # A row written before ADR-0054 still calls its page number a `header`:
                    # the rule is applied on the way out as well as on the way in, so the
                    # reader never sees the corpus's age.
                    type=refine_type(str(kind), str(text)),  # type: ignore[arg-type]
                    text=str(text),
                    bbox=BBox(**dict(bbox)) if bbox else None,
                    confidence=float(confidence),
                    tables=tuple(tables_by_block.get((int(page_no), str(block_id)), ())),
                )
            )
        return tuple(
            Page(
                index=int(page_no),
                width=int(width),
                height=int(height),
                blocks=tuple(blocks_by_page.get(int(page_no), ())),
            )
            for page_no, width, height in page_rows
        )

    async def _delete_canonical(self, cur: AsyncCursor[Any], ns: str, document_id: str) -> None:
        """The canonical graph is deleted with the chunks: no orphan page survives."""
        for table in self._canonical_tables():
            await cur.execute(
                sql.SQL("DELETE FROM {table} WHERE ns = %s AND document_id = %s").format(
                    table=sql.Identifier(table)
                ),
                (ns, document_id),
            )

    async def _write_document(self, cur: AsyncCursor[Any], ns: str, document: Document) -> None:
        """Metadata, pages, blocks, tables and cells, all inside the caller's transaction."""
        await cur.execute(
            sql.SQL(
                """
                INSERT INTO {documents} (
                    ns, document_id, source, source_name, content_hash, media_type,
                    page_count, title, title_source, heading, origin, attrs
                )
                VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s::jsonb)
                ON CONFLICT (ns, document_id) DO UPDATE SET
                    source = EXCLUDED.source,
                    source_name = EXCLUDED.source_name,
                    content_hash = EXCLUDED.content_hash,
                    media_type = EXCLUDED.media_type,
                    page_count = EXCLUDED.page_count,
                    title = EXCLUDED.title,
                    title_source = EXCLUDED.title_source,
                    heading = EXCLUDED.heading,
                    origin = EXCLUDED.origin,
                    attrs = EXCLUDED.attrs
                """
            ).format(documents=sql.Identifier(self._documents_table())),
            (
                ns,
                document.id,
                document.source,
                document.source_name,
                document.content_hash,
                document.media_type,
                len(document.pages),
                document.title,
                document.title_source,
                document.heading,
                document.origin,
                json.dumps(dict(document.attrs), ensure_ascii=False),
            ),
        )
        pages: list[tuple[Any, ...]] = []
        blocks: list[tuple[Any, ...]] = []
        tables: list[tuple[Any, ...]] = []
        cells: list[tuple[Any, ...]] = []
        for page in document.pages:
            pages.append((ns, document.id, page.index, page.width, page.height, page.text))
            for order, block in enumerate(page.blocks):
                blocks.append(
                    (
                        ns,
                        document.id,
                        block.id,
                        page.index,
                        order,
                        block.type,
                        block.text,
                        json.dumps(block.bbox.model_dump()) if block.bbox else None,
                        block.confidence,
                    )
                )
                for table_no, table in enumerate(block.tables):
                    table_id = f"{block.id}#{table_no}"
                    tables.append(
                        (
                            ns,
                            document.id,
                            table_id,
                            table_no,
                            page.index,
                            block.id,
                            table.n_rows,
                            table.n_cols,
                        )
                    )
                    for row_no, row in enumerate(table.rows):
                        for col_no, cell in enumerate(row.cells):
                            cells.append(
                                (
                                    ns,
                                    document.id,
                                    table_id,
                                    row_no,
                                    col_no,
                                    cell.rowspan,
                                    cell.colspan,
                                    cell.header,
                                    cell.text,
                                )
                            )
        if pages:
            await cur.executemany(
                sql.SQL(
                    "INSERT INTO {pages} (ns, document_id, page_no, width, height, text) "
                    "VALUES (%s, %s, %s, %s, %s, %s)"
                ).format(pages=sql.Identifier(self._pages_table())),
                pages,
            )
        if blocks:
            await cur.executemany(
                sql.SQL(
                    """
                    INSERT INTO {blocks} (
                        ns, document_id, block_id, page_no, order_idx, kind, text, bbox,
                        confidence
                    )
                    VALUES (%s, %s, %s, %s, %s, %s, %s, %s::jsonb, %s)
                    """
                ).format(blocks=sql.Identifier(self._blocks_table())),
                blocks,
            )
        if tables:
            await cur.executemany(
                sql.SQL(
                    """
                    INSERT INTO {tables} (
                        ns, document_id, table_id, table_no, page_no, block_id, n_rows,
                        n_cols
                    )
                    VALUES (%s, %s, %s, %s, %s, %s, %s, %s)
                    """
                ).format(tables=sql.Identifier(self._tables_table())),
                tables,
            )
        if cells:
            await cur.executemany(
                sql.SQL(
                    """
                    INSERT INTO {cells} (
                        ns, document_id, table_id, row_no, col_no, rowspan, colspan,
                        header, text
                    )
                    VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)
                    """
                ).format(cells=sql.Identifier(self._cells_table())),
                cells,
            )

    async def delete_document(self, ns: str, document_id: str) -> int:
        stmt = sql.SQL("DELETE FROM {table} WHERE ns = %s AND document_id = %s").format(
            table=sql.Identifier(self._table())
        )
        async with self._connection() as conn, conn.cursor() as cur:
            await cur.execute(stmt, (ns, document_id))
            removed = cur.rowcount
            await self._delete_canonical(cur, ns, document_id)
        return removed

    async def count(self, ns: str) -> int:
        stmt = sql.SQL("SELECT count(*) FROM {table} WHERE ns = %s").format(
            table=sql.Identifier(self._table())
        )
        async with self._connection() as conn, conn.cursor() as cur:
            await cur.execute(stmt, (ns,))
            row = await cur.fetchone()
        return int(row[0]) if row else 0

    async def document_stats(self, ns: str) -> tuple[DocumentStat, ...]:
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
            table=sql.Identifier(self._table()),
            documents=sql.Identifier(self._documents_table()),
        )
        async with self._connection() as conn, conn.cursor() as cur:
            await cur.execute(stmt, (ns,))
            rows = await cur.fetchall()
        return tuple(
            DocumentStat(
                document_id=row[0],
                chunks=int(row[1]),
                page_from=int(row[2]),
                page_to=int(row[3]),
                source=str(row[4]),
                source_name=str(row[5]),
                content_hash=str(row[6]),
                title=str(row[7]),
                title_source=str(row[8]),  # type: ignore[arg-type]
                heading=str(row[9]),
                origin=str(row[10]),  # type: ignore[arg-type]
                attrs={str(key): str(value) for key, value in dict(row[11] or {}).items()},
            )
            for row in rows
        )

    async def document_by_hash(self, ns: str, content_hash: str) -> DocumentStat | None:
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
            documents=sql.Identifier(self._documents_table()),
            table=sql.Identifier(self._table()),
        )
        async with self._connection() as conn, conn.cursor() as cur:
            await cur.execute(stmt, (ns, content_hash))
            row = await cur.fetchone()
        if row is None or row[0] is None:
            return None
        return DocumentStat(
            document_id=str(row[0]),
            chunks=int(row[1]),
            page_from=int(row[2] or 0),
            page_to=int(row[3] or 0),
            source=str(row[4] or ""),
            source_name=str(row[5] or ""),
            content_hash=str(row[6] or ""),
            title=str(row[7] or ""),
            title_source=str(row[8] or ""),  # type: ignore[arg-type]
            heading=str(row[9] or ""),
            origin=str(row[10] or ""),  # type: ignore[arg-type]
            attrs={str(key): str(value) for key, value in dict(row[11] or {}).items()},
        )

    async def update_document_meta(
        self,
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

        documents = sql.Identifier(self._documents_table())
        table = sql.Identifier(self._table())
        async with self._connection() as conn, conn.cursor() as cur:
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
        stats = await self.document_stats(ns)
        return next((stat for stat in stats if stat.document_id == document_id), None)

    async def chunks(
        self,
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
        ).format(table=sql.Identifier(self._table()), where=where)
        read_source = sql.SQL(
            "SELECT source FROM {documents} WHERE ns = %s AND document_id = %s"
        ).format(documents=sql.Identifier(self._documents_table()))
        async with self._connection() as conn, conn.cursor() as cur:
            await cur.execute(read_source, (ns, document_id))
            source_row = await cur.fetchone()
            await cur.execute(read_chunks, params)
            rows = await cur.fetchall()
        return DocumentChunks(
            document_id=document_id,
            source=str(source_row[0]) if source_row else "",
            chunks=tuple(self._chunk(row) for row in rows),
        )

    # --- LexicalIndex ------------------------------------------------------

    async def search_lexical(
        self,
        ns: str,
        query: str,
        k: int,
        flt: StoreFilter | None = None,
    ) -> list[Hit]:
        if k <= 0 or not query.strip():
            return []
        settings = self._need_settings()
        where, params = self._where(ns, flt)
        stmt = _LEXICAL_SQL.format(table=sql.Identifier(self._table()), where=where)
        async with self._connection() as conn, conn.cursor() as cur:
            await self._backfill_doc_len(conn, ns)
            # Order follows the statement: scope, the `where` clause, BM25 weights, the limit
            # of the scored set, then the namespace for the final row fetch.
            await cur.execute(
                stmt,
                [
                    ns,
                    query,
                    *params,
                    settings.bm25_k1,
                    settings.bm25_k1,
                    settings.bm25_b,
                    settings.bm25_b,
                    k,
                    ns,
                ],
            )
            rows = await cur.fetchall()
        return [self._hit(row, "bm25") for row in rows]

    async def _backfill_doc_len(self, conn: AsyncConnection[Any], ns: str) -> None:
        """Rows written before BM25 carry `doc_len = -1`; score them, do not guess.

        The backfill runs at most once per namespace: after it, every row has a length and
        the guard query is a cheap indexed miss. Same analyzer and same `tsv` as the index,
        so the number cannot drift from what `ts_stat` reports at query time.
        """
        insert = _BACKFILL_SQL.format(table=sql.Identifier(self._table()))
        async with conn.cursor() as cur:
            await cur.execute(
                sql.SQL("SELECT 1 FROM {table} WHERE ns = %s AND doc_len < 0 LIMIT 1").format(
                    table=sql.Identifier(self._table())
                ),
                (ns,),
            )
            if await cur.fetchone() is None:
                return
            await cur.execute(insert, (ns, ns))

    async def count_lexical(self, ns: str) -> int:
        """Every row carries a tsvector, so the lexical index cannot drift from the store."""
        return await self.count(ns)

    # --- schema ------------------------------------------------------------

    async def _install_schema(self) -> None:
        settings = self._need_settings()
        table = sql.Identifier(settings.table)
        dim = sql.Literal(settings.dim)
        ddl = (
            sql.SQL("CREATE EXTENSION IF NOT EXISTS vector"),
            sql.SQL(
                """
                CREATE TABLE IF NOT EXISTS {table} (
                    ns text NOT NULL,
                    chunk_id text NOT NULL,
                    document_id text NOT NULL,
                    text text NOT NULL,
                    page_from integer NOT NULL,
                    page_to integer NOT NULL,
                    order_idx integer NOT NULL,
                    block_ids text[] NOT NULL DEFAULT '{{}}',
                    attrs jsonb NOT NULL DEFAULT '{{}}'::jsonb,
                    embedding vector({dim}) NOT NULL,
                    tsv tsvector NOT NULL,
                    -- -1 marks rows written before BM25: search_lexical backfills them.
                    doc_len integer NOT NULL DEFAULT -1,
                    PRIMARY KEY (ns, chunk_id)
                )
                """
            ).format(table=table, dim=dim),
            sql.SQL("CREATE INDEX IF NOT EXISTS {idx} ON {table} (ns, document_id)").format(
                idx=sql.Identifier(f"{settings.table}_ns_document_idx"), table=table
            ),
            sql.SQL(
                """
                CREATE TABLE IF NOT EXISTS {documents} (
                    ns text NOT NULL,
                    document_id text NOT NULL,
                    source text NOT NULL DEFAULT '',
                    source_name text NOT NULL DEFAULT '',
                    content_hash text NOT NULL DEFAULT '',
                    media_type text NOT NULL DEFAULT '',
                    page_count integer NOT NULL DEFAULT 0,
                    title text NOT NULL DEFAULT '',
                    title_source text NOT NULL DEFAULT '',
                    heading text NOT NULL DEFAULT '',
                    origin text NOT NULL DEFAULT '',
                    attrs jsonb NOT NULL DEFAULT '{{}}'::jsonb,
                    created_at timestamptz NOT NULL DEFAULT now(),
                    PRIMARY KEY (ns, document_id)
                )
                """
            ).format(documents=sql.Identifier(f"{settings.table}_documents")),
            sql.SQL(
                """
                CREATE TABLE IF NOT EXISTS {pages} (
                    ns text NOT NULL,
                    document_id text NOT NULL,
                    page_no integer NOT NULL,
                    width integer NOT NULL DEFAULT 0,
                    height integer NOT NULL DEFAULT 0,
                    text text NOT NULL DEFAULT '',
                    PRIMARY KEY (ns, document_id, page_no)
                )
                """
            ).format(pages=sql.Identifier(f"{settings.table}_pages")),
            sql.SQL(
                """
                CREATE TABLE IF NOT EXISTS {blocks} (
                    ns text NOT NULL,
                    document_id text NOT NULL,
                    block_id text NOT NULL,
                    page_no integer NOT NULL,
                    order_idx integer NOT NULL,
                    kind text NOT NULL,
                    text text NOT NULL,
                    bbox jsonb,
                    confidence real NOT NULL DEFAULT 1.0,
                    PRIMARY KEY (ns, document_id, page_no, block_id)
                )
                """
            ).format(blocks=sql.Identifier(f"{settings.table}_blocks")),
            sql.SQL(
                """
                CREATE TABLE IF NOT EXISTS {tables} (
                    ns text NOT NULL,
                    document_id text NOT NULL,
                    table_id text NOT NULL,
                    table_no integer NOT NULL DEFAULT 0,
                    page_no integer NOT NULL,
                    block_id text NOT NULL,
                    n_rows integer NOT NULL DEFAULT 0,
                    n_cols integer NOT NULL DEFAULT 0,
                    PRIMARY KEY (ns, document_id, table_id)
                )
                """
            ).format(tables=sql.Identifier(f"{settings.table}_tables")),
            sql.SQL(
                """
                CREATE TABLE IF NOT EXISTS {cells} (
                    ns text NOT NULL,
                    document_id text NOT NULL,
                    table_id text NOT NULL,
                    row_no integer NOT NULL,
                    col_no integer NOT NULL,
                    rowspan integer NOT NULL DEFAULT 1,
                    colspan integer NOT NULL DEFAULT 1,
                    header boolean NOT NULL DEFAULT false,
                    text text NOT NULL DEFAULT '',
                    PRIMARY KEY (ns, document_id, table_id, row_no, col_no)
                )
                """
            ).format(cells=sql.Identifier(f"{settings.table}_cells")),
            sql.SQL(
                "CREATE INDEX IF NOT EXISTS {idx} ON {blocks} (ns, document_id, page_no, order_idx)"
            ).format(
                idx=sql.Identifier(f"{settings.table}_blocks_doc_idx"),
                blocks=sql.Identifier(f"{settings.table}_blocks"),
            ),
            sql.SQL("CREATE INDEX IF NOT EXISTS {idx} ON {documents} (ns, content_hash)").format(
                idx=sql.Identifier(f"{settings.table}_documents_hash_idx"),
                documents=sql.Identifier(f"{settings.table}_documents"),
            ),
            sql.SQL("CREATE INDEX IF NOT EXISTS {idx} ON {table} USING gin (tsv)").format(
                idx=sql.Identifier(f"{settings.table}_tsv_gin_idx"), table=table
            ),
            sql.SQL(
                "CREATE INDEX IF NOT EXISTS {idx} ON {table} "
                "USING hnsw (embedding vector_cosine_ops)"
            ).format(idx=sql.Identifier(f"{settings.table}_embedding_hnsw_idx"), table=table),
        )
        # `ALTER TABLE` takes ACCESS EXCLUSIVE even when the column is already there, so ask
        # `pg_attribute` first: a restart must not queue every reader behind a no-op lock.
        if not await self._has_column("doc_len"):
            ddl += (
                sql.SQL(
                    "ALTER TABLE {table} ADD COLUMN IF NOT EXISTS doc_len integer NOT NULL "
                    "DEFAULT -1"
                ).format(table=table),
            )
        documents = f"{settings.table}_documents"
        if not await self._has_column("source_name", table=documents):
            ddl += (
                sql.SQL(
                    "ALTER TABLE {documents} "
                    "ADD COLUMN IF NOT EXISTS source_name text NOT NULL DEFAULT '', "
                    "ADD COLUMN IF NOT EXISTS content_hash text NOT NULL DEFAULT '', "
                    "ADD COLUMN IF NOT EXISTS media_type text NOT NULL DEFAULT '', "
                    "ADD COLUMN IF NOT EXISTS page_count integer NOT NULL DEFAULT 0, "
                    "ADD COLUMN IF NOT EXISTS attrs jsonb NOT NULL DEFAULT '{{}}'::jsonb, "
                    "ADD COLUMN IF NOT EXISTS created_at timestamptz NOT NULL DEFAULT now()"
                ).format(documents=sql.Identifier(documents)),
            )
        if not await self._has_column("title", table=documents):
            # store@5 adds the title. The canonical blocks already carry the heading, so
            # this migration fills existing rows once instead of re-OCRing a corpus; the
            # SQL mirrors `ocrrag_core.titles.normalize_title` (collapse whitespace, first
            # title block in reading order).
            ddl += (
                sql.SQL(
                    "ALTER TABLE {documents} ADD COLUMN IF NOT EXISTS title text NOT NULL "
                    "DEFAULT ''"
                ).format(documents=sql.Identifier(documents)),
                sql.SQL(
                    r"""
                    UPDATE {documents} AS d
                    SET title = src.title
                    FROM (
                        SELECT DISTINCT ON (ns, document_id)
                               ns, document_id,
                               regexp_replace(btrim(text), '\s+', ' ', 'g') AS title
                        FROM {blocks}
                        WHERE kind = 'title' AND btrim(text) <> ''
                        ORDER BY ns, document_id, page_no, order_idx, block_id
                    ) AS src
                    WHERE d.ns = src.ns
                      AND d.document_id = src.document_id
                      AND d.title = ''
                    """
                ).format(
                    documents=sql.Identifier(documents),
                    blocks=sql.Identifier(f"{settings.table}_blocks"),
                ),
            )
        if not await self._has_column("title_source", table=documents):
            # store@6 adds the provenance of the name and the raw OCR heading. Existing
            # titles were extracted from a `title` block, so their source is `ocr`; the
            # block itself is the heading, and the backfill copies it once (ADR-0033).
            ddl += (
                sql.SQL(
                    "ALTER TABLE {documents} "
                    "ADD COLUMN IF NOT EXISTS title_source text NOT NULL DEFAULT '', "
                    "ADD COLUMN IF NOT EXISTS heading text NOT NULL DEFAULT '', "
                    "ADD COLUMN IF NOT EXISTS origin text NOT NULL DEFAULT ''"
                ).format(documents=sql.Identifier(documents)),
                sql.SQL(
                    r"""
                    UPDATE {documents} AS d
                    SET title_source = 'ocr', heading = d.title
                    WHERE d.title <> '' AND d.title_source = ''
                    """
                ).format(documents=sql.Identifier(documents)),
            )
        async with self._connection() as conn:
            for statement in ddl:
                async with conn.cursor() as cur:
                    await cur.execute(statement)
        actual = await self._column_dim()
        if actual != settings.dim:
            raise StoreUnavailable(
                f"pgvector: table {settings.table!r} stores vector({actual}) but store.dim="
                f"{settings.dim}: use a namespace-specific table (embedding space per table)"
            )

    async def _has_column(self, name: str, *, table: str | None = None) -> bool:
        stmt = sql.SQL(
            """
            SELECT 1
            FROM pg_attribute AS a
            JOIN pg_class AS c ON c.oid = a.attrelid
            JOIN pg_namespace AS n ON n.oid = c.relnamespace
            WHERE c.relname = %s
              AND n.nspname = current_schema()
              AND a.attname = %s
              AND a.attnum > 0
              AND NOT a.attisdropped
            """
        )
        async with self._connection() as conn, conn.cursor() as cur:
            await cur.execute(stmt, (table or self._table(), name))
            return await cur.fetchone() is not None

    async def _column_dim(self) -> int | None:
        stmt = sql.SQL(
            """
            SELECT format_type(a.atttypid, a.atttypmod)
            FROM pg_attribute AS a
            JOIN pg_class AS c ON c.oid = a.attrelid
            JOIN pg_namespace AS n ON n.oid = c.relnamespace
            WHERE c.relname = %s
              AND n.nspname = current_schema()
              AND a.attname = 'embedding'
              AND a.attnum > 0
              AND NOT a.attisdropped
            """
        )
        async with self._connection() as conn, conn.cursor() as cur:
            await cur.execute(stmt, (self._table(),))
            row = await cur.fetchone()
        if row is None or not isinstance(row[0], str):
            return None
        match = _DIM_RE.match(row[0])
        return int(match["dim"]) if match else None

    # --- SQL plumbing ------------------------------------------------------

    @asynccontextmanager
    async def _connection(self) -> AsyncIterator[AsyncConnection[Any]]:
        pool = self._pool
        if pool is None:
            raise StoreUnavailable("pgvector: store is not set up (call setup() first)")
        try:
            async with pool.connection() as conn:
                yield conn
        except (psycopg.OperationalError, PoolTimeout) as exc:
            raise StoreUnavailable(f"pgvector: {exc}") from exc
        except psycopg.Error as exc:
            raise PermanentError(f"pgvector: {exc}") from exc

    async def _fetch_ann(
        self, stmt: sql.SQL | sql.Composed, args: Sequence[Any], *, k: int = 0
    ) -> list[tuple[Any, ...]]:
        """ANN query: `hnsw.ef_search` is thread-local, so it must be set per transaction.

        The walk is over one index per table, and the namespace is a filter applied *after*
        it, so a plain `ef_search = 40` answers a `LIMIT 40` with whatever survived the
        filter — 29 rows on this corpus, not 40. A short pool is indistinguishable from a
        worse ranking downstream, which is how a broken measurement gets read as a
        regression, so the window is over-sampled by the size of the ask.
        """
        async with self._connection() as conn, conn.cursor() as cur:
            await cur.execute(
                "SELECT set_config('hnsw.ef_search', %s, true)",
                (str(max(self._need_settings().hnsw_ef_search, k * EF_OVERSAMPLE)),),
            )
            await cur.execute(stmt, args)
            return await cur.fetchall()

    async def _insert(self, rows: Sequence[tuple[Any, ...]]) -> None:
        if not rows:
            return
        async with self._connection() as conn:
            await self._insert_rows(conn, rows)

    async def _insert_rows(
        self, conn: AsyncConnection[Any], rows: Sequence[tuple[Any, ...]]
    ) -> None:
        """Single hook on purpose: tests inject a failure here to prove atomicity."""
        if not rows:
            return
        stmt = _INSERT_SQL.format(table=sql.Identifier(self._table()))
        async with conn.cursor() as cur:
            await cur.executemany(stmt, rows)

    def _rows(self, ns: str, items: Sequence[ChunkVec]) -> list[tuple[Any, ...]]:
        return [self._row(ns, item) for item in items]

    def _row(self, ns: str, item: ChunkVec) -> tuple[Any, ...]:
        chunk = item.chunk
        vector = self._vector_literal(item.embedding)
        return (
            ns,
            chunk.id,
            chunk.document_id,
            chunk.text,
            chunk.page_from,
            chunk.page_to,
            chunk.order,
            list(chunk.block_ids),
            json.dumps(dict(chunk.attrs), ensure_ascii=False),
            vector,
            chunk.text,
            chunk.text,
        )

    def _where(self, ns: str, flt: StoreFilter | None) -> tuple[sql.Composable, list[Any]]:
        clauses = [sql.SQL("c.ns = %s")]
        params: list[Any] = [ns]
        if flt is not None:
            if flt.document_ids:
                clauses.append(sql.SQL("c.document_id = ANY(%s)"))
                params.append(list(flt.document_ids))
            if flt.attrs:
                clauses.append(sql.SQL("c.attrs @> %s::jsonb"))
                params.append(json.dumps(dict(flt.attrs), ensure_ascii=False))
        return sql.SQL(" AND ").join(clauses), params

    def _vector_literal(self, vec: Sequence[float]) -> str:
        if len(vec) != self.dim:
            raise ValueError(f"vector dim {len(vec)} != store dim {self.dim}")
        parts = []
        for value in vec:
            number = float(value)
            if not math.isfinite(number):
                raise ValueError("embedding contains a non-finite value")
            parts.append(repr(number))
        return "[" + ",".join(parts) + "]"

    def _hit(self, row: tuple[Any, ...], score_kind: ScoreKind) -> Hit:
        return Hit(
            chunk=self._chunk(row[:8]),
            score=float(row[8]),
            score_kind=score_kind,
            source="pgvector",
        )

    def _chunk(self, row: tuple[Any, ...]) -> Chunk:
        chunk_id, document_id, text, page_from, page_to, order_idx, block_ids, attrs = row
        return Chunk(
            id=str(chunk_id),
            document_id=str(document_id),
            text=str(text),
            order=int(order_idx),
            page_from=int(page_from),
            page_to=int(page_to),
            block_ids=tuple(str(item) for item in block_ids or ()),
            attrs={str(key): str(value) for key, value in dict(attrs or {}).items()},
        )

    def _table(self) -> str:
        return self._need_settings().table

    def _documents_table(self) -> str:
        """Document metadata lives beside the chunks: one namespace, one pair of tables."""
        return f"{self._table()}_documents"

    def _pages_table(self) -> str:
        return f"{self._table()}_pages"

    def _blocks_table(self) -> str:
        return f"{self._table()}_blocks"

    def _tables_table(self) -> str:
        return f"{self._table()}_tables"

    def _cells_table(self) -> str:
        return f"{self._table()}_cells"

    def _canonical_tables(self) -> tuple[str, ...]:
        """Every table that stores a canonical document, in dependency order."""
        return (
            self._documents_table(),
            self._pages_table(),
            self._blocks_table(),
            self._tables_table(),
            self._cells_table(),
        )

    def _need_settings(self) -> PgVectorSettings:
        settings = self._settings
        if settings is None:
            raise StoreUnavailable("pgvector: store is not set up (call setup() first)")
        return settings
