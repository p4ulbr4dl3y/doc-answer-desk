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
        block_ids, attrs, embedding, tsv
    )
    VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s::jsonb, %s::vector, to_tsvector('russian', %s))
    ON CONFLICT (ns, chunk_id) DO UPDATE SET
        document_id = EXCLUDED.document_id,
        text = EXCLUDED.text,
        page_from = EXCLUDED.page_from,
        page_to = EXCLUDED.page_to,
        order_idx = EXCLUDED.order_idx,
        block_ids = EXCLUDED.block_ids,
        attrs = EXCLUDED.attrs,
        embedding = EXCLUDED.embedding,
        tsv = EXCLUDED.tsv
    """
)

# `ts_rank_cd` is not BM25: PostgreSQL has no IDF over the corpus and no term-frequency
# saturation. It is a cover-density rank over the same tsvector index, so hits are marked
# `score_kind="lexical"`: "lexical, not comparable with cosine" (see README).
#
# Query semantics: the terms of a question are alternatives, not requirements. `plainto_tsquery`
# joins them with `&`, so a natural-language question demanded one chunk with every term and
# matched almost nothing (docs/experiments/2026-10-30-golden-retrieval.md). Here the query is
# built from the lexemes the analyzer already produced and joined with `|`.
#
# `quote_literal` is not cosmetic: re-parsing unquoted lexemes through `to_tsquery` applies the
# analyzer again and turns `369,9520` into the phrase `'369' <-> '9520'`, tightening the query.
# A question of stop-words only leaves `string_agg` empty, the cast yields NULL, `tsv @@ NULL`
# is NULL, and the statement returns no rows instead of failing with a syntax error.
_LEXICAL_SQL = sql.SQL(
    """
    WITH q AS MATERIALIZED (
        SELECT (
            SELECT string_agg(quote_literal(lexeme), ' | ')
            FROM unnest(tsvector_to_array(to_tsvector('russian', %s))) AS lexeme
        )::tsquery AS query
    )
    SELECT c.chunk_id, c.document_id, c.text, c.page_from, c.page_to, c.order_idx,
           c.block_ids, c.attrs, ts_rank_cd(c.tsv, q.query) AS score
    FROM {table} AS c, q
    WHERE c.tsv @@ q.query AND {where}
    ORDER BY score DESC, c.chunk_id
    LIMIT %s
    """
)


class PgVectorStore:
    """Store + LexicalIndex over one `chunks` table. Addressed by namespace (ns)."""

    name = "pgvector"
    protocol_version = "store@1"
    settings_model = PgVectorSettings
    capabilities = Capabilities(
        incremental=True,
        extra={
            "backend": "pgvector",
            "index": "hnsw",
            "metric": "cosine",
            "analyzer": "russian",
            "score_kinds": "cosine,lexical",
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
    ) -> None:
        """Delete-then-insert in one transaction: no window with a half-swapped document."""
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
        async with self._connection() as conn:
            async with conn.cursor() as cur:
                await cur.execute(delete, (ns, document_id))
            await self._insert_rows(conn, rows)

    async def delete_document(self, ns: str, document_id: str) -> int:
        stmt = sql.SQL("DELETE FROM {table} WHERE ns = %s AND document_id = %s").format(
            table=sql.Identifier(self._table())
        )
        async with self._connection() as conn, conn.cursor() as cur:
            await cur.execute(stmt, (ns, document_id))
            return cur.rowcount

    async def count(self, ns: str) -> int:
        stmt = sql.SQL("SELECT count(*) FROM {table} WHERE ns = %s").format(
            table=sql.Identifier(self._table())
        )
        async with self._connection() as conn, conn.cursor() as cur:
            await cur.execute(stmt, (ns,))
            row = await cur.fetchone()
        return int(row[0]) if row else 0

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
        where, params = self._where(ns, flt)
        stmt = _LEXICAL_SQL.format(table=sql.Identifier(self._table()), where=where)
        async with self._connection() as conn, conn.cursor() as cur:
            await cur.execute(stmt, [query, *params, k])
            rows = await cur.fetchall()
        return [self._hit(row, "lexical") for row in rows]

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
                    PRIMARY KEY (ns, chunk_id)
                )
                """
            ).format(table=table, dim=dim),
            sql.SQL("CREATE INDEX IF NOT EXISTS {idx} ON {table} (ns, document_id)").format(
                idx=sql.Identifier(f"{settings.table}_ns_document_idx"), table=table
            ),
            sql.SQL("CREATE INDEX IF NOT EXISTS {idx} ON {table} USING gin (tsv)").format(
                idx=sql.Identifier(f"{settings.table}_tsv_gin_idx"), table=table
            ),
            sql.SQL(
                "CREATE INDEX IF NOT EXISTS {idx} ON {table} "
                "USING hnsw (embedding vector_cosine_ops)"
            ).format(idx=sql.Identifier(f"{settings.table}_embedding_hnsw_idx"), table=table),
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
        chunk_id, document_id, text, page_from, page_to, order_idx, block_ids, attrs, score = row
        chunk = Chunk(
            id=str(chunk_id),
            document_id=str(document_id),
            text=str(text),
            order=int(order_idx),
            page_from=int(page_from),
            page_to=int(page_to),
            block_ids=tuple(str(item) for item in block_ids or ()),
            attrs={str(key): str(value) for key, value in dict(attrs or {}).items()},
        )
        return Hit(chunk=chunk, score=float(score), score_kind=score_kind, source="pgvector")

    def _table(self) -> str:
        return self._need_settings().table

    def _need_settings(self) -> PgVectorSettings:
        settings = self._settings
        if settings is None:
            raise StoreUnavailable("pgvector: store is not set up (call setup() first)")
        return settings
