"""Keys and their audit log in Postgres: the same contract as the JSON store (ADR-0041).

The file store is one JSON document replaced atomically next to an append-only log; this
adapter keeps the same promises inside one database. Every mutation is one transaction,
and every transaction takes `pg_advisory_xact_lock(hashtext('ocrrag:keys'))` first, so
"the last administrator" is safe to check-and-modify on several replicas at once, and a
read-compute-write sequence cannot lose an update between them. The audit line lands in
the same transaction: a key mutated without an audit row is not something the file store
ever allowed either, it simply could not prevent it.

Three deliberate differences from the file store, consequences of the engine:

- **Usage counters are columns**, incremented atomically per request (`UPDATE ... SET x =
  x + 1`). The file store's 5 s flush window exists because rewriting a document per
  request is disk churn; Postgres does not have that problem.
- **No crash tail.** A row is whole or absent; the "unflushed at most 5 seconds" loss
  window the file store tolerates does not exist here.
- **Refusals are counted on a sync side-connection.** Litestar exception handlers are
  synchronous, so the 403 path cannot await; it uses one dedicated short-timeout
  connection, best-effort, like a metric.

The DDL, the row mapping and the one-shot `keys.json` import live in `pg_schema`;
this module is only the operations. Schema is applied idempotently at startup (by the
backend factory, synchronously, so a broken database stops the API like a broken file
would) and lazily on first pool use.
"""

from __future__ import annotations

import logging
import secrets
import threading
from collections.abc import Sequence
from contextlib import suppress
from datetime import datetime
from typing import Any, Final, LiteralString

import anyio
from ocrrag_core import PG_CONNECTION_OPTIONS
from psycopg import AsyncConnection, Connection
from psycopg.rows import dict_row
from psycopg.sql import SQL
from psycopg.types.json import Jsonb
from psycopg_pool import AsyncConnectionPool

from .model import (
    ADMIN_SCOPE,
    AuditAction,
    AuditEvent,
    Bucket,
    CreatedKey,
    KeyConflict,
    KeyInvalid,
    KeyNotFound,
    KeyRecord,
    _check_expiry,
    _clean_name,
    _clean_scopes,
    _effective_expiry,
    _now,
    digest_of,
    hint_of,
    mint_secret,
)
from .pg_schema import (
    _COLUMNS,
    _CONNECT_TIMEOUT,
    _DDL,
    _TOUCH_BUCKET_SQL,
    _row_to_audit,
    _row_to_record,
)

_LOCK_SQL: Final[LiteralString] = "SELECT pg_advisory_xact_lock(hashtext('ocrrag:keys'))"

logger = logging.getLogger(__name__)

__all__ = ["PgKeysStore"]


class PgKeysStore:
    """PostgreSQL-backed keys store: one `keys` table, one append-only `key_audit`."""

    def __init__(self, dsn: str, *, pool_maxsize: int = 4) -> None:
        if not dsn.strip():
            raise KeyInvalid("the postgres keys backend needs a dsn")
        self.dsn = dsn
        self._pool_maxsize = pool_maxsize
        self._pool: AsyncConnectionPool[AsyncConnection[Any]] | None = None
        self._ready_lock = anyio.Lock()
        self._ready = False
        self._sync: Connection[Any] | None = None
        self._sync_lock = threading.Lock()

    async def aclose(self) -> None:
        if self._pool is not None:
            await self._pool.close()
            self._pool = None
        self._ready = False
        if self._sync is not None:
            sync, self._sync = self._sync, None

            def _close() -> None:
                with suppress(Exception):
                    sync.close()

            await anyio.to_thread.run_sync(_close)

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
                kwargs={
                    "connect_timeout": _CONNECT_TIMEOUT,
                    "options": PG_CONNECTION_OPTIONS,
                    "row_factory": dict_row,
                },
            )
            try:
                await pool.open()
                async with pool.connection() as conn:
                    for statement in _DDL:
                        await conn.execute(SQL(statement))
            except Exception as exc:
                await pool.close()
                raise KeyInvalid(f"postgres keys backend is unavailable ({exc})") from exc
            self._pool = pool
            self._ready = True

    async def _ready_pool(self) -> AsyncConnectionPool[AsyncConnection[Any]]:
        await self._ensure_ready()
        pool = self._pool
        if pool is None:  # pragma: no cover - _ensure_ready() always sets it
            raise RuntimeError("connection pool is not open")
        return pool

    @staticmethod
    async def _lock(conn: AsyncConnection[Any]) -> None:
        """One mutation at a time across the whole deployment (admin ops are rare)."""
        await conn.execute(_LOCK_SQL)

    @staticmethod
    async def _fetch(conn: AsyncConnection[Any], key_id: str) -> KeyRecord:
        cur = await conn.execute(f"SELECT {_COLUMNS} FROM keys WHERE id = %s FOR UPDATE", (key_id,))
        row = await cur.fetchone()
        if row is None:
            raise KeyNotFound(f"unknown key {key_id!r}")
        return _row_to_record(row)

    @staticmethod
    async def _audit(
        conn: AsyncConnection[Any],
        action: AuditAction,
        record: KeyRecord,
        actor: str,
        detail: str = "",
    ) -> None:
        await conn.execute(
            "INSERT INTO audit.key_audit (at, actor, action, key_id, name, detail)"
            " VALUES (%s, %s, %s, %s, %s, %s)",
            (_now(), actor or "unknown", action, record.id, record.name, detail),
        )

    @staticmethod
    async def _other_live_admins(conn: AsyncConnection[Any], key_id: str) -> int:
        cur = await conn.execute(
            "SELECT count(*) AS others FROM keys"
            " WHERE id <> %s"
            "   AND scopes @> '[\"keys:admin\"]'::jsonb"
            "   AND revoked_at IS NULL"
            "   AND (expires_at IS NULL OR expires_at > now())",
            (key_id,),
        )
        row = await cur.fetchone()
        return int(row["others"]) if row else 0

    async def _refuse_last_admin(
        self, conn: AsyncConnection[Any], record: KeyRecord, action: str
    ) -> None:
        if not record.has(ADMIN_SCOPE):
            return
        others = await self._other_live_admins(conn, record.id)
        if others == 0:
            raise KeyConflict(
                f"{action} the last key with {ADMIN_SCOPE} would leave nobody able to manage keys"
            )

    # --- reads --------------------------------------------------------------

    async def list(self) -> tuple[KeyRecord, ...]:
        """Newest first, then by name descending — the in-memory order, both reversed."""
        pool = await self._ready_pool()
        try:
            async with pool.connection() as conn:
                cur = await conn.execute(
                    f"SELECT {_COLUMNS} FROM keys ORDER BY created_at DESC, name DESC"
                )
                rows = await cur.fetchall()
        except Exception as exc:
            raise KeyInvalid(f"postgres keys backend failed to list keys: {exc}") from exc
        return tuple(_row_to_record(row) for row in rows)

    async def by_digest(self, digest: str) -> KeyRecord | None:
        pool = await self._ready_pool()
        try:
            async with pool.connection() as conn:
                cur = await conn.execute(
                    f"SELECT {_COLUMNS} FROM keys WHERE digest = %s", (digest,)
                )
                row = await cur.fetchone()
        except Exception as exc:
            raise KeyInvalid(f"postgres keys backend failed to look up a key: {exc}") from exc
        if row is None:
            return None
        # Timing-safe compare kept: the hash is the secret's fingerprint, not the secret.
        if not secrets.compare_digest(row["digest"], digest):
            return None
        return _row_to_record(row)

    async def get(self, key_id: str) -> KeyRecord:
        pool = await self._ready_pool()
        try:
            async with pool.connection() as conn:
                cur = await conn.execute(f"SELECT {_COLUMNS} FROM keys WHERE id = %s", (key_id,))
                row = await cur.fetchone()
        except Exception as exc:
            raise KeyInvalid(f"postgres keys backend failed to read a key: {exc}") from exc
        if row is None:
            raise KeyNotFound(f"unknown key {key_id!r}")
        return _row_to_record(row)

    async def stale(self, days: int = 30) -> tuple[KeyRecord, ...]:
        now = _now()
        cutoff = now.timestamp() - days * 86_400
        return tuple(
            record
            for record in await self.list()
            if record.is_live(now)
            and (record.last_used_at or record.created_at).timestamp() < cutoff
        )

    async def audit(self, limit: int = 50) -> tuple[AuditEvent, ...]:
        pool = await self._ready_pool()
        try:
            async with pool.connection() as conn:
                cur = await conn.execute(
                    "SELECT at, actor, action, key_id, name, detail FROM audit.key_audit"
                    " ORDER BY id DESC LIMIT %s",
                    (limit,),
                )
                rows = await cur.fetchall()
        except Exception as exc:
            raise KeyInvalid(f"postgres keys backend failed to read the audit log: {exc}") from exc
        return tuple(_row_to_audit(row) for row in rows)

    # --- writes -------------------------------------------------------------

    async def create(
        self,
        *,
        name: str,
        scopes: Sequence[str],
        expires_at: datetime | None,
        actor: str,
    ) -> CreatedKey:
        clean_name = _clean_name(name)
        clean_scopes = _clean_scopes(scopes)
        expires_at = _effective_expiry(expires_at)
        secret = mint_secret()
        record = KeyRecord(
            id=secrets.token_hex(8),
            name=clean_name,
            hint=hint_of(secret),
            digest=digest_of(secret),
            scopes=clean_scopes,
            created_at=_now(),
            created_by=actor,
            expires_at=expires_at,
        )
        pool = await self._ready_pool()
        try:
            async with pool.connection() as conn, conn.transaction():
                await self._lock(conn)
                await conn.execute(
                    "INSERT INTO keys"
                    " (id, name, hint, digest, scopes, created_at, created_by, expires_at)"
                    " VALUES (%s, %s, %s, %s, %s, %s, %s, %s)",
                    (
                        record.id,
                        record.name,
                        record.hint,
                        record.digest,
                        Jsonb(list(record.scopes)),
                        record.created_at,
                        record.created_by,
                        expires_at,
                    ),
                )
                await self._audit(conn, "create", record, actor, f"scopes={','.join(clean_scopes)}")
        except Exception as exc:
            raise KeyInvalid(f"postgres keys backend failed to create a key: {exc}") from exc
        return CreatedKey(key=record, secret=secret)

    async def update(
        self,
        key_id: str,
        *,
        actor: str,
        name: str | None = None,
        scopes: Sequence[str] | None = None,
        expires_at: datetime | None = None,
        clear_expiry: bool = False,
    ) -> KeyRecord:
        clean_name = _clean_name(name) if name is not None else None
        clean_scopes = _clean_scopes(scopes) if scopes is not None else None
        if clear_expiry:
            raise KeyInvalid("an API key must have an expiry")
        if expires_at is not None:
            _check_expiry(expires_at)
        pool = await self._ready_pool()
        try:
            async with pool.connection() as conn, conn.transaction():
                await self._lock(conn)
                record = await self._fetch(conn, key_id)
                changes: dict[str, object] = {}
                if clean_name is not None:
                    changes["name"] = clean_name
                if clean_scopes is not None:
                    if record.has(ADMIN_SCOPE) and ADMIN_SCOPE not in clean_scopes:
                        await self._refuse_last_admin(conn, record, "narrowing")
                    changes["scopes"] = clean_scopes
                if expires_at is not None:
                    changes["expires_at"] = expires_at
                if not changes:
                    return record
                updated = record.model_copy(update=changes)
                await conn.execute(
                    "UPDATE keys SET name = %s, scopes = %s, expires_at = %s WHERE id = %s",
                    (
                        updated.name,
                        Jsonb(list(updated.scopes)),
                        updated.expires_at,
                        key_id,
                    ),
                )
                detail = ", ".join(f"{field}={value}" for field, value in changes.items())
                await self._audit(conn, "update", updated, actor, detail)
                return updated
        except KeyNotFound:
            raise
        except KeyConflict:
            raise
        except KeyInvalid:
            raise
        except Exception as exc:
            raise KeyInvalid(f"postgres keys backend failed to update a key: {exc}") from exc

    async def rotate(self, key_id: str, *, actor: str) -> CreatedKey:
        secret = mint_secret()
        pool = await self._ready_pool()
        try:
            async with pool.connection() as conn, conn.transaction():
                await self._lock(conn)
                record = await self._fetch(conn, key_id)
                if record.revoked_at is not None:
                    raise KeyConflict("a revoked key cannot be rotated; create a new one")
                updated = record.model_copy(
                    update={
                        "hint": hint_of(secret),
                        "digest": digest_of(secret),
                        "expires_at": record.expires_at or _effective_expiry(None),
                    }
                )
                await conn.execute(
                    "UPDATE keys SET hint = %s, digest = %s, expires_at = %s WHERE id = %s",
                    (updated.hint, updated.digest, updated.expires_at, key_id),
                )
                await self._audit(conn, "rotate", updated, actor, f"hint={updated.hint}")
                return CreatedKey(key=updated, secret=secret)
        except KeyNotFound:
            raise
        except KeyConflict:
            raise
        except Exception as exc:
            raise KeyInvalid(f"postgres keys backend failed to rotate a key: {exc}") from exc

    async def revoke(self, key_id: str, *, actor: str) -> KeyRecord:
        pool = await self._ready_pool()
        try:
            async with pool.connection() as conn, conn.transaction():
                await self._lock(conn)
                record = await self._fetch(conn, key_id)
                if record.revoked_at is not None:
                    return record  # idempotent: no second audit line for the same revoke
                await self._refuse_last_admin(conn, record, "revoking")
                updated = record.model_copy(update={"revoked_at": _now()})
                await conn.execute(
                    "UPDATE keys SET revoked_at = %s WHERE id = %s",
                    (updated.revoked_at, key_id),
                )
                await self._audit(conn, "revoke", updated, actor)
                return updated
        except KeyNotFound:
            raise
        except KeyConflict:
            raise
        except Exception as exc:
            raise KeyInvalid(f"postgres keys backend failed to revoke a key: {exc}") from exc

    async def touch(self, key_id: str, bucket: Bucket | None = None) -> None:
        """One atomic increment per request; a missing id is a quiet no-op, as in the file store."""
        statement = _TOUCH_BUCKET_SQL.get(bucket or "")
        pool = await self._ready_pool()
        try:
            async with pool.connection() as conn:
                if statement is not None:
                    await conn.execute(statement, (key_id,))
                else:
                    await conn.execute(
                        "UPDATE keys SET last_used_at = now(),"
                        " usage_requests = usage_requests + 1 WHERE id = %s",
                        (key_id,),
                    )
        except Exception:
            # A request must not fail because a counter could not be bumped; the gap is
            # acceptable for metrics, the same way the file store accepts a 5 s window.
            logger.debug("usage counter not bumped for %s", key_id, exc_info=True)

    def count_refusal(self, key_id: str) -> None:
        """Best-effort refusal counter for the sync 403 handler; never raises."""
        try:
            with self._sync_lock:
                conn = self._refusal_connection()
                conn.execute(
                    "UPDATE keys SET usage_refusals = usage_refusals + 1 WHERE id = %s",
                    (key_id,),
                )
        except Exception:
            # A dead side-connection is dropped; the next refusal reconnects.
            if self._sync is not None:
                with suppress(Exception):
                    self._sync.close()
                self._sync = None

    def _refusal_connection(self) -> Connection[Any]:
        if self._sync is None or self._sync.closed:
            self._sync = Connection.connect(
                self.dsn,
                connect_timeout=_CONNECT_TIMEOUT,
                autocommit=True,
                options="-c statement_timeout=2000 -c lock_timeout=1000 "
                "-c idle_in_transaction_session_timeout=5000",
            )
        return self._sync
