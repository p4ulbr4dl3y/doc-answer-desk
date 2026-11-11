"""Canonical IR cache: one row per (content hash, engine fingerprint).

OCR is the stage that needs a GPU; chunking and embedding are derived from the IR and get
recomputed on every policy change. Keeping the IR makes re-chunking and re-embedding
possible without re-reading the source, and therefore without the model at all.

The cache is *not* a port: the key and the payload are properties of this engine, so a
second consumer appears before the shape is general enough to freeze into `ports@1`
(ADR-0008). Only the IR is cached; chunks and vectors stay derived (ADR-0002).
"""

from __future__ import annotations

import hashlib
import json
import logging
import re
from collections.abc import Mapping
from typing import Any, Protocol

import psycopg
from ocrrag_core.errors import StoreUnavailable
from ocrrag_core.types import Document
from psycopg import AsyncConnection, sql
from psycopg_pool import AsyncConnectionPool, PoolTimeout
from pydantic import ValidationError

from .settings import UnlimitedSettings

log = logging.getLogger(__name__)

# Bump whenever `parser.py` or the parser -> IR mapping in `engine._page` changes: the
# fingerprint is the only thing that invalidates a row, there is no schema migration.
CACHE_VERSION = "2"

_IDENT_RE = re.compile(r"^[a-z_][a-z0-9_]{0,39}$")

# Fields that change the bytes the model sees or the decoding, hence the IR. Everything
# else (`base_url`, `timeout_s`, `api_key`, `cache_*`) must *not* split the cache: moving
# the same checkpoint to another host or raising a timeout does not change its output.
_FINGERPRINT_FIELDS = (
    "mode",
    "strict_parse",
    "pages_per_request",
    "dpi",
    "max_side",
    "preprocess",
    "adaptive_dpi",
    "max_tokens_per_page",
    "no_repeat_ngram_size",
    "no_repeat_ngram_window",
)

_CREATE_SQL = sql.SQL(
    """
    CREATE TABLE IF NOT EXISTS {table} (
        content_hash text NOT NULL,
        engine_fp    text NOT NULL,
        document     jsonb NOT NULL,
        source_uri   text NOT NULL DEFAULT '',
        created_at   timestamptz NOT NULL DEFAULT now(),
        updated_at   timestamptz NOT NULL DEFAULT now(),
        PRIMARY KEY (content_hash, engine_fp)
    )
    """
)

_GET_SQL = sql.SQL(
    """
    SELECT document::text
    FROM {table}
    WHERE content_hash = %s AND engine_fp = %s
    """
)

# `DO UPDATE` rather than `DO NOTHING`: if the stored JSON ever stops validating while the
# key stays the same, the next successful OCR repairs the row instead of being shadowed
# by it forever.
_PUT_SQL = sql.SQL(
    """
    INSERT INTO {table} (content_hash, engine_fp, document, source_uri)
    VALUES (%s, %s, %s::jsonb, %s)
    ON CONFLICT (content_hash, engine_fp) DO UPDATE SET
        document = EXCLUDED.document,
        source_uri = EXCLUDED.source_uri,
        updated_at = now()
    """
)

# One row per fingerprint: deleting a document's bytes must drop every cached reading of
# them, not only the one this process would ask for.
_DELETE_SQL = sql.SQL(
    """
    DELETE FROM {table}
    WHERE content_hash = %s
    """
)


class DocumentCache(Protocol):
    """What the engine needs from a cache; `NullCache` is the disabled state.

    A row is keyed by `(content_hash, engine_fp)`. `put` replaces the row for the same key.
    `delete` drops every fingerprint of one content hash, is a no-op when the hash is
    absent and leaves the other hashes alone. `NullCache` is deliberately a miss on every
    call: the disabled state does not pretend to store anything.
    """

    async def get(self, content_hash: str, engine_fp: str) -> Document | None: ...

    async def put(self, content_hash: str, engine_fp: str, document: Document) -> None: ...

    async def delete(self, content_hash: str) -> None: ...

    async def aclose(self) -> None: ...


class NullCache:
    """Caching off. A miss on every call, no I/O, no dependency on Postgres."""

    async def get(self, content_hash: str, engine_fp: str) -> Document | None:
        del content_hash, engine_fp
        return None

    async def put(self, content_hash: str, engine_fp: str, document: Document) -> None:
        del content_hash, engine_fp, document

    async def delete(self, content_hash: str) -> None:
        del content_hash

    async def aclose(self) -> None:
        return None


class PgDocumentCache:
    """`DocumentCache` on Postgres: jsonb payload, primary key is the whole question.

    Read and write failures are logged and degrade to a cache miss: the cache is an
    accelerator, and a database outage must not turn a working OCR into a failed ingest.
    Reaching the database at `connect()` is different: the operator asked for caching, so
    a typo in the DSN fails before a long GPU run starts.
    """

    def __init__(self, pool: AsyncConnectionPool[AsyncConnection[Any]], table: str) -> None:
        if not _IDENT_RE.match(table):
            raise ValueError(f"cache table {table!r} is not a safe identifier")
        self._pool = pool
        self._table = sql.Identifier(table)

    @classmethod
    async def connect(cls, dsn: str, table: str, *, pool_size: int = 2) -> PgDocumentCache:
        pool: AsyncConnectionPool[AsyncConnection[Any]] = AsyncConnectionPool(
            conninfo=dsn,
            min_size=1,
            max_size=pool_size,
            open=False,
            timeout=15.0,
            kwargs={"application_name": "ocrrag-ocr-cache"},
        )
        try:
            await pool.open(wait=True, timeout=5.0)
            async with pool.connection() as conn:
                await conn.execute(_CREATE_SQL.format(table=sql.Identifier(table)))
        except (psycopg.Error, PoolTimeout, OSError) as exc:
            await pool.close()
            raise StoreUnavailable(
                f"ocr cache: cannot reach postgres ({type(exc).__name__}: {exc})"
            ) from exc
        log.info("ocr cache ready", extra={"table": table, "pool_size": pool_size})
        return cls(pool, table)

    async def get(self, content_hash: str, engine_fp: str) -> Document | None:
        try:
            async with self._pool.connection() as conn:
                cursor = await conn.execute(
                    _GET_SQL.format(table=self._table), (content_hash, engine_fp)
                )
                row = await cursor.fetchone()
        except psycopg.Error as exc:
            log.warning("ocr cache read failed, treating as a miss: %s", exc)
            return None
        if row is None:
            return None
        try:
            return Document.model_validate_json(row[0])
        except ValidationError as exc:
            log.warning("ocr cache row does not match the IR schema, ignoring: %s", exc)
            return None

    async def put(self, content_hash: str, engine_fp: str, document: Document) -> None:
        payload = document.model_dump_json()
        try:
            async with self._pool.connection() as conn:
                await conn.execute(
                    _PUT_SQL.format(table=self._table),
                    (content_hash, engine_fp, payload, document.source),
                )
        except psycopg.Error as exc:
            log.warning("ocr cache write failed, the IR stays uncached: %s", exc)

    async def delete(self, content_hash: str) -> None:
        """Drop every fingerprint cached for these bytes; a missing row is a no-op.

        The cache is an accelerator, not the record: a database outage is logged and
        the document deletion still succeeds, exactly like a failed read degrades to a
        miss (ADR-0008).
        """
        try:
            async with self._pool.connection() as conn:
                await conn.execute(_DELETE_SQL.format(table=self._table), (content_hash,))
        except psycopg.Error as exc:
            log.warning("ocr cache delete failed, a stale IR may remain: %s", exc)

    async def aclose(self) -> None:
        await self._pool.close()


def engine_fingerprint(settings: UnlimitedSettings) -> str:
    """Stable id of everything that decides what this engine writes into the IR.

    `model_fp` is the operator's name for the checkpoint itself (weights, quantization,
    revision); it cannot be derived from settings, so caching stays opt-in and a checkpoint
    swap without bumping it would silently reuse the old IR. `CACHE_VERSION` covers this
    plugin's code.
    """
    payload: Mapping[str, Any] = {
        "engine": "unlimited",
        "cache_version": CACHE_VERSION,
        "model_fp": settings.model_fp,
        **{field: getattr(settings, field) for field in _FINGERPRINT_FIELDS},
    }
    encoded = json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return hashlib.sha256(encoded.encode("utf-8")).hexdigest()
