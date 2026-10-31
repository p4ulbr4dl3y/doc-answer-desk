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
from ocrrag_core.errors import PermanentError, StoreUnavailable
from ocrrag_core.types import (
    Capabilities,
    Chunk,
    ChunkVec,
    DocumentChunks,
    DocumentStat,
    Embedding,
    Hit,
    ScoreKind,
    StoreFilter,
)
from psycopg import AsyncConnection, sql
from psycopg_pool import AsyncConnectionPool, PoolTimeout
from pydantic import BaseModel

from .settings import PgVectorSettings

log = logging.getLogger(__name__)

_DIM_RE = re.compile(r"^vector\((?P<dim>\d+)\)$")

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
    protocol_version = "store@3"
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
        rows = await self._fetch_ann(stmt, args)
        return [self._hit(row, "cosine") for row in rows]

    async def replace_document(
        self,
        ns: str,
        document_id: str,
        items: Sequence[ChunkVec],
        *,
        source: str = "",
    ) -> None:
        """Delete-then-insert in one transaction: no window with a half-swapped document.

        The source lives in a side table keyed by `(ns, document_id)`: chunks are the
        searchable rows, the uri is document metadata, and repeating it on every chunk
        would rewrite the whole document just to rename it.
        """
        for item in items:
            if item.chunk.document_id != document_id:
                raise ValueError(
                    f"chunk {item.chunk.id!r} belongs to {item.chunk.document_id!r}, "
                    f"not to {document_id!r}"
                )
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
        drop_source = sql.SQL("DELETE FROM {documents} WHERE ns = %s AND document_id = %s").format(
            documents=sql.Identifier(self._documents_table())
        )
        async with self._connection() as conn:
            async with conn.cursor() as cur:
                await cur.execute(delete, (ns, document_id))
                if rows:
                    await cur.execute(replace_source, (ns, document_id, source))
                else:
                    await cur.execute(drop_source, (ns, document_id))
            await self._insert_rows(conn, rows)

    async def delete_document(self, ns: str, document_id: str) -> int:
        stmt = sql.SQL("DELETE FROM {table} WHERE ns = %s AND document_id = %s").format(
            table=sql.Identifier(self._table())
        )
        drop_source = sql.SQL("DELETE FROM {documents} WHERE ns = %s AND document_id = %s").format(
            documents=sql.Identifier(self._documents_table())
        )
        async with self._connection() as conn, conn.cursor() as cur:
            await cur.execute(stmt, (ns, document_id))
            removed = cur.rowcount
            await cur.execute(drop_source, (ns, document_id))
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
            SELECT c.document_id, count(*), min(c.page_from), max(c.page_to),
                   coalesce(max(d.source), '')
            FROM {table} AS c
            LEFT JOIN {documents} AS d
                ON d.ns = c.ns AND d.document_id = c.document_id
            WHERE c.ns = %s
            GROUP BY c.document_id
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
            )
            for row in rows
        )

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
                    PRIMARY KEY (ns, document_id)
                )
                """
            ).format(documents=sql.Identifier(f"{settings.table}_documents")),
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

    async def _has_column(self, name: str) -> bool:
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
            await cur.execute(stmt, (self._table(), name))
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
        self, stmt: sql.SQL | sql.Composed, args: Sequence[Any]
    ) -> list[tuple[Any, ...]]:
        """ANN query: `hnsw.ef_search` is thread-local, so it must be set per transaction."""
        async with self._connection() as conn, conn.cursor() as cur:
            await cur.execute(
                "SELECT set_config('hnsw.ef_search', %s, true)",
                (str(self._need_settings().hnsw_ef_search),),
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

    def _need_settings(self) -> PgVectorSettings:
        settings = self._settings
        if settings is None:
            raise StoreUnavailable("pgvector: store is not set up (call setup() first)")
        return settings
