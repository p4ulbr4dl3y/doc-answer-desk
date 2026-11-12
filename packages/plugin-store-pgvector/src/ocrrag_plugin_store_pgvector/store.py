"""Postgres + pgvector: `Store` and `LexicalIndex` on the same table, one transaction.

Vectors, chunk metadata and the lexical index live in one row, so `upsert` and
`replace_document` update all three views atomically (ADR-0003). No ORM: psycopg 3
async + a connection pool, SQL as `psycopg.sql` composables.

This module is the facade: lifecycle, the public port methods, and the connection seam every
other module shares. The SQL itself lives by reason to change: `schema` owns DDL, `mapping`
owns row <-> IR, `documents` owns chunk rows, `canonical` owns the OCR graph and `lexical`
owns BM25.
"""

from __future__ import annotations

import logging
import os
from collections.abc import AsyncIterator, Mapping, Sequence
from contextlib import asynccontextmanager
from typing import Any

import psycopg
from ocrrag_core import PG_CONNECTION_OPTIONS, current_tenant_owner
from ocrrag_core.errors import PermanentError, StoreUnavailable
from ocrrag_core.ports import PluginDeps
from ocrrag_core.types import (
    Capabilities,
    ChunkVec,
    Document,
    DocumentChunks,
    DocumentStat,
    Embedding,
    Hit,
    StoreFilter,
)
from psycopg import AsyncConnection, sql
from psycopg_pool import AsyncConnectionPool, PoolTimeout
from pydantic import BaseModel

from . import canonical, documents, lexical, schema
from .settings import PgVectorSettings

log = logging.getLogger(__name__)


class PgVectorStore:
    """Store + LexicalIndex over one `chunks` table. Addressed by namespace (ns)."""

    name = "pgvector"
    protocol_version = "store@10"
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

    async def setup(self, config: BaseModel, deps: PluginDeps) -> None:
        settings = PgVectorSettings.model_validate(config)
        pool: AsyncConnectionPool[AsyncConnection[Any]] = AsyncConnectionPool(
            conninfo=settings.dsn,
            min_size=1,
            max_size=settings.pool_size,
            open=False,
            timeout=15.0,
            kwargs={"application_name": "ocrrag-store-pgvector", "options": PG_CONNECTION_OPTIONS},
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
            await schema.install_schema(self)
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
        await documents.upsert(self, ns, items)

    async def query(
        self,
        ns: str,
        vec: Embedding,
        k: int,
        flt: StoreFilter | None = None,
    ) -> list[Hit]:
        return await documents.query(self, ns, vec, k, flt)

    async def replace_document(
        self,
        ns: str,
        document_id: str,
        items: Sequence[ChunkVec],
        *,
        source: str = "",
        document: Document | None = None,
    ) -> None:
        await documents.replace_document(
            self, ns, document_id, items, source=source, document=document
        )

    async def document(
        self,
        ns: str,
        document_id: str,
        *,
        page_from: int | None = None,
        page_to: int | None = None,
    ) -> Document | None:
        return await canonical.document(self, ns, document_id, page_from=page_from, page_to=page_to)

    async def delete_document(self, ns: str, document_id: str) -> int:
        return await documents.delete_document(self, ns, document_id)

    async def count(self, ns: str) -> int:
        return await documents.count(self, ns)

    async def document_stats(self, ns: str) -> tuple[DocumentStat, ...]:
        return await documents.document_stats(self, ns)

    async def document_by_hash(self, ns: str, content_hash: str) -> DocumentStat | None:
        return await documents.document_by_hash(self, ns, content_hash)

    async def document_stat(self, ns: str, document_id: str) -> DocumentStat | None:
        return await documents.document_stat(self, ns, document_id)

    async def documents_by_source(self, ns: str, source: str) -> tuple[DocumentStat, ...]:
        return await documents.documents_by_source(self, ns, source)

    async def update_document_meta(
        self,
        ns: str,
        document_id: str,
        *,
        title: str | None = None,
        attrs: Mapping[str, str] | None = None,
    ) -> DocumentStat | None:
        return await documents.update_document_meta(self, ns, document_id, title=title, attrs=attrs)

    async def chunks(
        self,
        ns: str,
        document_id: str,
        *,
        page_from: int | None = None,
        page_to: int | None = None,
    ) -> DocumentChunks:
        return await documents.chunks(self, ns, document_id, page_from=page_from, page_to=page_to)

    # --- LexicalIndex ------------------------------------------------------

    async def search_lexical(
        self,
        ns: str,
        query: str,
        k: int,
        flt: StoreFilter | None = None,
    ) -> list[Hit]:
        return await lexical.search_lexical(self, ns, query, k, flt)

    async def count_lexical(self, ns: str) -> int:
        return await lexical.count_lexical(self, ns)

    # --- shared SQL plumbing -----------------------------------------------

    @asynccontextmanager
    async def _connection(self) -> AsyncIterator[AsyncConnection[Any]]:
        pool = self._pool
        if pool is None:
            raise StoreUnavailable("pgvector: store is not set up (call setup() first)")
        try:
            async with pool.connection() as conn:
                # ADR-0075, second layer: the seat for this transaction. `SET LOCAL`
                # dies with the transaction, so a pooled connection never leaks a
                # claim into the next request; without one the policy shows only
                # ownerless or public rows (fail-closed).
                owner = current_tenant_owner.get()
                if (
                    owner is not None
                    and os.environ.get("OCRAG_TENANCY_RLS", "on").strip().lower() != "off"
                ):
                    await conn.execute(
                        sql.SQL("SELECT set_config('ocrrag.owner', {o}, true)").format(
                            o=sql.Literal(owner)
                        )
                    )
                yield conn
        except (psycopg.OperationalError, PoolTimeout) as exc:
            raise StoreUnavailable(f"pgvector: {exc}") from exc
        except psycopg.Error as exc:
            raise PermanentError(f"pgvector: {exc}") from exc

    async def _insert(self, rows: Sequence[tuple[Any, ...]]) -> None:
        await documents.insert(self, rows)

    async def _insert_rows(
        self, conn: AsyncConnection[Any], rows: Sequence[tuple[Any, ...]]
    ) -> None:
        """Single hook on purpose: tests inject a failure here to prove atomicity."""
        await documents.insert_rows(self, conn, rows)

    # --- table names and settings (facade over `schema`) -------------------

    def _table(self) -> str:
        return schema.table(self)

    def _documents_table(self) -> str:
        return schema.documents_table(self)

    def _pages_table(self) -> str:
        return schema.pages_table(self)

    def _blocks_table(self) -> str:
        return schema.blocks_table(self)

    def _tables_table(self) -> str:
        return schema.tables_table(self)

    def _cells_table(self) -> str:
        return schema.cells_table(self)

    def _canonical_tables(self) -> tuple[str, ...]:
        return schema.canonical_tables(self)

    def _need_settings(self) -> PgVectorSettings:
        return schema.need_settings(self)
