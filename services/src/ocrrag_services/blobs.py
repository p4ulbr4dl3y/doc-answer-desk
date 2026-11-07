"""Uploaded bytes in Postgres: the same contract as the filesystem store (ADR-0073 §3, B3).

The filesystem store is content-addressed bytes under `root/<first two hash chars>/<hash>`;
this adapter keeps the same promises inside one database — an upload today, read by any
replica tomorrow, without a shared mount. Two modes exist and the choice is configuration,
not code: `OCRAG_BLOBS=fs` (default) keeps the battle-tested disk layout and expects
`OCRAG_UPLOADS_ROOT` on a mount every node sees; `pg` writes `blobs (digest, bytes bytea)`
into Postgres, which is already there.

The bytes are the same bytes: the address is the SHA-256 of the content, an existing row is
never rewritten (`INSERT ... ON CONFLICT (digest) DO NOTHING`), a missing blob is
`PermanentError`, and the 64 MiB ceiling is the filesystem store's own — a scan is tens of
megabytes, not a database workload. Page raster cache is *not* here and stays local to each
node (ADR-0073 §5).

Schema is applied idempotently (`CREATE TABLE IF NOT EXISTS`) both at selection time (a
sync probe in `default_blobs`, so a broken database stops the service the way a broken
uploads root would) and lazily on first pool use. `IF NOT EXISTS` is not safe when
replicas cold-start together, so the DDL is taken under the shared `ocrrag:schema`
transaction-scoped advisory lock; the loser waits and then sees the winner's table.
"""

from __future__ import annotations

import hashlib
import os
import re
from pathlib import Path
from typing import Any, Final, LiteralString

import anyio
import psycopg
from ocrrag_core import ConfigError, PermanentError, TransientError
from ocrrag_lib_storage import (
    DEFAULT_UPLOADS_ROOT,
    MAX_UPLOAD_BYTES,
    BlobStorage,
    BlobStore,
)
from psycopg import AsyncConnection
from psycopg.rows import dict_row
from psycopg.sql import SQL
from psycopg_pool import AsyncConnectionPool

_CONNECT_TIMEOUT: Final[int] = 5
_SHA256_RE = re.compile(r"^[0-9a-f]{64}$")

BLOBS_BACKEND_ENV: Final[str] = "OCRAG_BLOBS"
BLOBS_DSN_ENV: Final[str] = "OCRAG_BLOBS_DSN"
# The loopback compose Postgres: the same default the sessions and keys backends use.
DEFAULT_BLOBS_DSN: Final[str] = "postgresql://ocrrag:ocrrag@127.0.0.1:55432/ocrrag"

_SCHEMA_LOCK_SQL: Final[LiteralString] = "SELECT pg_advisory_xact_lock(hashtext('ocrrag:schema'))"

_DDL: Final[tuple[LiteralString, ...]] = (
    """
    CREATE TABLE IF NOT EXISTS blobs (
      digest     text PRIMARY KEY,
      bytes      bytea NOT NULL,
      size_bytes bigint NOT NULL CHECK (size_bytes >= 0),
      created_at timestamptz NOT NULL DEFAULT now()
    )
    """,
)


def _apply_schema(conn: psycopg.Connection[Any]) -> None:
    conn.execute(_SCHEMA_LOCK_SQL)
    for statement in _DDL:
        conn.execute(SQL(statement))


async def _apply_schema_async(conn: AsyncConnection[Any]) -> None:
    await conn.execute(_SCHEMA_LOCK_SQL)
    for statement in _DDL:
        await conn.execute(SQL(statement))


def _check_digest(digest: str) -> str:
    if not _SHA256_RE.fullmatch(digest):
        raise ConfigError(f"not a sha256 digest: {digest!r}")
    return digest


class BlobStorePg:
    """PostgreSQL-backed blobs: one row per content hash, written once."""

    def __init__(self, dsn: str, *, pool_maxsize: int = 4) -> None:
        if not dsn.strip():
            raise ConfigError("the postgres blobs backend needs a dsn")
        self.dsn = dsn
        self._pool_maxsize = pool_maxsize
        self._pool: AsyncConnectionPool[AsyncConnection[Any]] | None = None
        self._ready_lock = anyio.Lock()
        self._ready = False

    async def aclose(self) -> None:
        if self._pool is not None:
            await self._pool.close()
            self._pool = None
        self._ready = False

    # --- internals ---------------------------------------------------------

    async def _ensure_ready(self) -> None:
        if self._ready:
            return
        async with self._ready_lock:
            if self._ready:
                return
            pool: AsyncConnectionPool[AsyncConnection[Any]] = AsyncConnectionPool(
                self.dsn,
                min_size=0,
                max_size=self._pool_maxsize,
                open=False,
                kwargs={"connect_timeout": _CONNECT_TIMEOUT, "row_factory": dict_row},
            )
            try:
                await pool.open()
                async with pool.connection() as conn:
                    await _apply_schema_async(conn)
            except Exception as exc:
                await pool.close()
                raise ConfigError(f"postgres blobs backend is unavailable ({exc})") from exc
            self._pool = pool
            self._ready = True

    async def _ready_pool(self) -> AsyncConnectionPool[AsyncConnection[Any]]:
        await self._ensure_ready()
        assert self._pool is not None
        return self._pool

    # --- contract -----------------------------------------------------------

    async def read(self, digest: str) -> bytes:
        """The bytes stored under `digest`; a missing blob is a dead end, not a retry."""
        _check_digest(digest)
        pool = await self._ready_pool()
        try:
            async with pool.connection() as conn:
                cur = await conn.execute("SELECT bytes FROM blobs WHERE digest = %s", (digest,))
                row = await cur.fetchone()
        except Exception as exc:
            raise PermanentError(f"cannot read blob {digest}: {exc}") from exc
        if row is None:
            raise PermanentError(f"blob {digest} is gone")
        return bytes(row["bytes"])

    async def put(self, data: bytes) -> str:
        """Persist the bytes once and return their SHA-256; re-uploading is a no-op."""
        if not data:
            raise ConfigError("upload is empty")
        if len(data) > MAX_UPLOAD_BYTES:
            raise ConfigError(f"upload is {len(data)} bytes, at most {MAX_UPLOAD_BYTES} is allowed")
        digest = hashlib.sha256(data).hexdigest()
        pool = await self._ready_pool()
        try:
            async with pool.connection() as conn:
                await conn.execute(
                    "INSERT INTO blobs (digest, bytes, size_bytes) VALUES (%s, %s, %s)"
                    " ON CONFLICT (digest) DO NOTHING",
                    (digest, data, len(data)),
                )
        except Exception as exc:
            # A database outage is retryable: the API maps it to 503, never to a wrong
            # permanent verdict for the document.
            raise TransientError(f"cannot store blob {digest}: {exc}") from exc
        return digest

    async def delete(self, digest: str) -> bool:
        """Remove one blob; an absent blob is already deleted, not an error."""
        _check_digest(digest)
        pool = await self._ready_pool()
        try:
            async with pool.connection() as conn:
                cur = await conn.execute("DELETE FROM blobs WHERE digest = %s", (digest,))
                return cur.rowcount > 0
        except Exception as exc:
            raise PermanentError(f"cannot delete blob {digest}: {exc}") from exc


def default_blobs(uploads_root: str | Path = DEFAULT_UPLOADS_ROOT) -> BlobStorage:
    """The blob store the environment asks for: filesystem unless `OCRAG_BLOBS=pg`.

    Selection is configuration, not a fork (ADR-0073 §3): `fs` keeps the zero-infra
    default rooted at `uploads_root` (set `OCRAG_UPLOADS_ROOT` on a shared mount for N
    nodes); `pg` writes `blobs` into Postgres so any replica serves the bytes. A broken
    database stops the service the way a broken uploads root would, so the probe is
    synchronous.
    """
    backend = os.environ.get(BLOBS_BACKEND_ENV, "fs").strip().lower() or "fs"
    if backend == "fs":
        return BlobStore(uploads_root)
    if backend != "pg":
        raise ConfigError(f"OCRAG_BLOBS must be 'fs' or 'pg', got {backend!r}")

    dsn = os.environ.get(BLOBS_DSN_ENV, "").strip() or DEFAULT_BLOBS_DSN
    # Sync probe: selection happens inside the async service build, so the refusal
    # must not depend on a running loop and a broken database must stop the service.
    import psycopg

    try:
        with psycopg.connect(dsn, connect_timeout=_CONNECT_TIMEOUT) as conn:
            _apply_schema(conn)
    except Exception as exc:
        raise ConfigError(
            f"postgres blobs backend is unavailable ({exc}); check OCRAG_BLOBS_DSN"
        ) from exc
    return BlobStorePg(dsn)


__all__ = [
    "BLOBS_BACKEND_ENV",
    "BLOBS_DSN_ENV",
    "DEFAULT_BLOBS_DSN",
    "BlobStorePg",
    "default_blobs",
]
