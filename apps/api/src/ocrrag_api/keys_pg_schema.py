"""Postgres schema and one-shot migration for the keys store (`keys`, `key_audit`).

Split from `keys_pg` so each module has one reason to change: this one knows the DDL,
the column contract and the `keys.json` import; `keys_pg` knows the operations.

`CREATE TABLE IF NOT EXISTS` is **not** safe when replicas cold-start together: both
transactions can pass the catalog check, and the loser dies on
`UniqueViolation: pg_type_typname_nsp_index`. Every schema application therefore takes a
transaction-scoped advisory lock first, so the losers wait and then see the winner's rows.
The lock is held for the DDL only, not for serving requests.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any, Final, LiteralString

import psycopg
from psycopg import AsyncConnection
from psycopg.sql import SQL
from psycopg.types.json import Jsonb

from .keys import (
    AuditEvent,
    KeyInvalid,
    KeyRecord,
    KeyStore,
    KeyUsage,
)

_CONNECT_TIMEOUT: Final[int] = 5

_DDL: Final[tuple[LiteralString, ...]] = (
    """
    CREATE TABLE IF NOT EXISTS keys (
      id              text PRIMARY KEY,
      name            text NOT NULL,
      hint            text NOT NULL,
      digest          text NOT NULL UNIQUE,
      scopes          jsonb NOT NULL DEFAULT '[]'::jsonb,
      created_at      timestamptz NOT NULL,
      created_by      text NOT NULL DEFAULT '',
      expires_at      timestamptz,
      revoked_at      timestamptz,
      last_used_at    timestamptz,
      usage_requests  integer NOT NULL DEFAULT 0,
      usage_questions integer NOT NULL DEFAULT 0,
      usage_searches  integer NOT NULL DEFAULT 0,
      usage_uploads   integer NOT NULL DEFAULT 0,
      usage_refusals  integer NOT NULL DEFAULT 0
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS key_audit (
      id      bigserial PRIMARY KEY,
      at      timestamptz NOT NULL,
      actor   text NOT NULL,
      action  text NOT NULL,
      key_id  text NOT NULL,
      name    text NOT NULL,
      detail  text NOT NULL DEFAULT ''
    )
    """,
)

SCHEMA_LOCK_SQL: Final[LiteralString] = "SELECT pg_advisory_xact_lock(hashtext('ocrrag:schema'))"


def apply_keys_schema(conn: psycopg.Connection[Any]) -> None:
    """Apply the keys DDL under the cluster-wide schema lock."""
    conn.execute(SCHEMA_LOCK_SQL)
    for statement in _DDL:
        conn.execute(SQL(statement))


async def apply_keys_schema_async(conn: AsyncConnection[Any]) -> None:
    """The pool-side twin: same lock, same statements, one transaction."""
    await conn.execute(SCHEMA_LOCK_SQL)
    for statement in _DDL:
        await conn.execute(SQL(statement))


_COLUMNS: Final[LiteralString] = (
    "id, name, hint, digest, scopes, created_at, created_by, expires_at, revoked_at,"
    " last_used_at, usage_requests, usage_questions, usage_searches, usage_uploads,"
    " usage_refusals"
)

_TOUCH_BUCKET_SQL: Final[dict[str, LiteralString]] = {
    "questions": (
        "UPDATE keys SET last_used_at = now(),"
        " usage_requests = usage_requests + 1, usage_questions = usage_questions + 1"
        " WHERE id = %s"
    ),
    "searches": (
        "UPDATE keys SET last_used_at = now(),"
        " usage_requests = usage_requests + 1, usage_searches = usage_searches + 1"
        " WHERE id = %s"
    ),
    "uploads": (
        "UPDATE keys SET last_used_at = now(),"
        " usage_requests = usage_requests + 1, usage_uploads = usage_uploads + 1"
        " WHERE id = %s"
    ),
    "refusals": (
        "UPDATE keys SET last_used_at = now(),"
        " usage_requests = usage_requests + 1, usage_refusals = usage_refusals + 1"
        " WHERE id = %s"
    ),
}


def _row_to_record(row: dict[str, Any]) -> KeyRecord:
    return KeyRecord(
        id=row["id"],
        name=row["name"],
        hint=row["hint"],
        digest=row["digest"],
        scopes=tuple(row["scopes"]),
        created_at=row["created_at"],
        created_by=row["created_by"],
        expires_at=row["expires_at"],
        revoked_at=row["revoked_at"],
        last_used_at=row["last_used_at"],
        usage=KeyUsage(
            requests=row["usage_requests"],
            questions=row["usage_questions"],
            searches=row["usage_searches"],
            uploads=row["usage_uploads"],
            refusals=row["usage_refusals"],
        ),
    )


def _row_to_audit(row: dict[str, Any]) -> AuditEvent:
    return AuditEvent(
        at=row["at"],
        actor=row["actor"],
        action=row["action"],
        key_id=row["key_id"],
        name=row["name"],
        detail=row["detail"],
    )


def import_keys_json(dsn: str, path: str | Path) -> tuple[int, int]:
    """Idempotently copy a `keys.json` document into Postgres.

    Digests, hints, counters, expiry and revocations are preserved, so existing clients do
    not notice the move; a key whose id is already present is left alone
    (`ON CONFLICT (id) DO NOTHING`). Returns `(inserted, skipped)`. No audit rows are
    written: an import is a migration, not an action on a key. All-or-nothing: a failure
    rolls the transaction back, so a crashed import never leaves half the file in the table.
    """
    store = KeyStore.open(Path(path))  # the file store's own validation, reused verbatim
    records = list(store._records.values())

    inserted = skipped = 0
    try:
        with psycopg.connect(dsn, connect_timeout=_CONNECT_TIMEOUT) as conn:
            apply_keys_schema(conn)
            for record in records:
                cur = conn.execute(
                    "INSERT INTO keys"
                    " (id, name, hint, digest, scopes, created_at, created_by, expires_at,"
                    "  revoked_at, last_used_at,"
                    "  usage_requests, usage_questions, usage_searches, usage_uploads,"
                    "  usage_refusals)"
                    " VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)"
                    " ON CONFLICT (id) DO NOTHING",
                    (
                        record.id,
                        record.name,
                        record.hint,
                        record.digest,
                        Jsonb(list(record.scopes)),
                        record.created_at,
                        record.created_by,
                        record.expires_at,
                        record.revoked_at,
                        record.last_used_at,
                        record.usage.requests,
                        record.usage.questions,
                        record.usage.searches,
                        record.usage.uploads,
                        record.usage.refusals,
                    ),
                )
                if cur.rowcount:
                    inserted += 1
                else:
                    skipped += 1
            conn.commit()
    except Exception as exc:
        raise KeyInvalid(f"postgres keys import from {path} failed: {exc}") from exc
    return inserted, skipped
