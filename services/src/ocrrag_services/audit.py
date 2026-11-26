"""The operations journal: who did what, under which request (F-13, ADR-0074 §8).

The keys store keeps its own audit log (who minted or revoked which key); this module
records everything else the corpus answers for: ingest, delete, metadata updates, reads
of documents, pages and raw bytes, search, ask, dialogue, job, feedback, sign-in and key
operations — the full vocabulary is the `ACTION_*` constants below. One row per operation:

`request_id, at, subject, key_id, scope, action, resource, result, bytes, status`.

The journal never carries document content, only identifiers and volumes — it is
observability, not a second store. Two backends, chosen by configuration like every
other backend (ADR-0073 §3):

- `jsonl` (default) writes `audit.jsonl` next to the keys file. Appending is
  best-effort: a failed write is a warning, never a refused operation — the same promise
  the key audit log always made.
- `pg` writes `audit.operations` under the `ocrrag_audit` role (provisioned by
  `scripts/db_roles.sql`). The row lands in an explicit transaction and a failed write
  raises `AuditFailure`, so the caller sees it instead of silently losing the trace.

Reading is newest-first with optional `action`/`request_id` filters; `GET /audit`
serves it under `keys:admin`.
"""

from __future__ import annotations

import logging
import os
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Final, Protocol, runtime_checkable

import anyio
from ocrrag_core import ConfigError, TransientError
from ocrrag_lib_pgstate import sync_probe
from psycopg.sql import SQL
from pydantic import BaseModel, ConfigDict, Field

logger = logging.getLogger(__name__)

AUDIT_BACKEND_ENV: Final[str] = "OCRAG_AUDIT_BACKEND"
AUDIT_DSN_ENV: Final[str] = "OCRAG_AUDIT_DSN"
AUDIT_FILE_ENV: Final[str] = "OCRAG_AUDIT_FILE"
AUDIT_NAME: Final[str] = "operations.jsonl"
DEFAULT_AUDIT_DSN: Final[str] = "postgresql://ocrrag_audit:ocrrag@127.0.0.1:55432/ocrrag"
AUDIT_TAIL_BYTES: Final[int] = 64 * 1024
MIN_LINE_BYTES: Final[int] = 512
SCHEMA_LOCK_SQL: Final[str] = "SELECT pg_advisory_xact_lock(hashtext('ocrrag:schema'))"

# The operations the journal records. Key mutations reuse these names through the `keys`
# scope, so one filter answers "everything this key did".
INGEST: Final[str] = "ingest"
DELETE: Final[str] = "delete"
UPDATE_META: Final[str] = "update_meta"
READ_DOCUMENT: Final[str] = "read_document"
READ_PAGES: Final[str] = "read_pages"
READ_RAW: Final[str] = "read_raw"
SEARCH: Final[str] = "search"
ASK: Final[str] = "ask"
KEY_CREATE: Final[str] = "key_create"
KEY_UPDATE: Final[str] = "key_update"
KEY_ROTATE: Final[str] = "key_rotate"
KEY_REVOKE: Final[str] = "key_revoke"
# What the first table left out (sec10): work that is stopped, repeated or renamed after
# it was submitted, a dialogue that is renamed or deleted, a verdict on an answer, an
# error report, and a browser signing in or out. `WRITE` is the name of a mutating route
# nobody named yet: a new route is journaled the day it ships, not the day it is listed.
JOB_CANCEL: Final[str] = "job_cancel"
JOB_RETRY: Final[str] = "job_retry"
JOB_UNIT_SKIP: Final[str] = "job_unit_skip"
JOB_UNIT_RENAME: Final[str] = "job_unit_rename"
SESSION_UPDATE: Final[str] = "session_update"
SESSION_DELETE: Final[str] = "session_delete"
FEEDBACK: Final[str] = "feedback"
ERROR_REPORT: Final[str] = "error_report"
ERROR_REPORT_DELETE: Final[str] = "error_report_delete"
QUALITY_TICKET_CREATE: Final[str] = "quality_ticket_create"
QUALITY_TICKET_READ: Final[str] = "quality_ticket_read"
QUALITY_TICKET_RESOLVE: Final[str] = "quality_ticket_resolve"
QUALITY_TICKET_EXPORT: Final[str] = "quality_ticket_export"
LOGIN: Final[str] = "login"
LOGOUT: Final[str] = "logout"
WRITE: Final[str] = "write"

_DDL: Final[tuple[str, ...]] = (
    """
    CREATE TABLE IF NOT EXISTS audit.operations (
      id          bigserial PRIMARY KEY,
      request_id  text NOT NULL,
      at          timestamptz NOT NULL,
      subject     text NOT NULL,
      key_id      text,
      scope       text NOT NULL,
      action      text NOT NULL,
      resource    text NOT NULL DEFAULT '',
      result      text NOT NULL DEFAULT 'ok',
      bytes       bigint NOT NULL DEFAULT 0,
      status      integer NOT NULL DEFAULT 200
    )
    """,
    "CREATE INDEX IF NOT EXISTS operations_request_id ON audit.operations (request_id)",
    "CREATE INDEX IF NOT EXISTS operations_action_at ON audit.operations (action, at DESC)",
)


class AuditFailure(TransientError):
    """The Postgres journal refused the row: the caller decides what that costs.

    A `TransientError`: the HTTP adapter writes the row before the reply leaves and
    answers 503 with `Retry-After` when it cannot, so in profile B a lost audit row
    fails the request instead of silently losing the trace (ADR-0074 §8)."""


class AuditEntry(BaseModel):
    """One journaled operation: identifiers and volumes, never document content."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    request_id: str = Field(min_length=1, max_length=64)
    at: datetime
    subject: str = Field(min_length=1, max_length=256)
    key_id: str | None = Field(default=None, max_length=64)
    scope: str = Field(min_length=1, max_length=64)
    action: str = Field(min_length=1, max_length=64)
    resource: str = Field(default="", max_length=1024)
    result: str = Field(default="ok", max_length=64)
    bytes: int = Field(default=0, ge=0)
    status: int = Field(default=200, ge=100, le=599)


def utcnow() -> datetime:
    return datetime.now(UTC)


@runtime_checkable
class AuditStoreLike(Protocol):
    """What the HTTP adapter needs from the journal, either backend."""

    async def append(self, entry: AuditEntry) -> None: ...
    async def list(
        self,
        limit: int = 50,
        *,
        action: str | None = None,
        request_id: str | None = None,
    ) -> tuple[AuditEntry, ...]: ...
    async def aclose(self) -> None: ...


class JsonlAuditStore:
    """Append-only JSONL journal. A failed write warns; the operation it traces stands."""

    def __init__(self, path: Path) -> None:
        self._path = path

    @property
    def path(self) -> Path:
        return self._path

    async def append(self, entry: AuditEntry) -> None:
        try:
            await anyio.to_thread.run_sync(self._append_sync, entry.model_dump_json() + "\n")
        except OSError as exc:
            logger.warning("operations journal entry not written: %s", exc)

    def _append_sync(self, line: str) -> None:
        self._path.parent.mkdir(parents=True, exist_ok=True)
        with self._path.open("a", encoding="utf-8") as handle:
            handle.write(line)

    async def list(
        self,
        limit: int = 50,
        *,
        action: str | None = None,
        request_id: str | None = None,
    ) -> tuple[AuditEntry, ...]:
        return await anyio.to_thread.run_sync(self._read_sync, limit, action, request_id)

    def _read_sync(
        self, limit: int, action: str | None, request_id: str | None
    ) -> tuple[AuditEntry, ...]:
        if not self._path.exists():
            return ()
        window = max(AUDIT_TAIL_BYTES, limit * MIN_LINE_BYTES)
        try:
            with self._path.open("rb") as handle:
                handle.seek(0, os.SEEK_END)
                size = handle.tell()
                start = max(0, size - window)
                handle.seek(start)
                data = handle.read()
        except OSError:
            return ()
        lines = data.decode("utf-8", "replace").splitlines()
        if start > 0 and lines:
            lines = lines[1:]
        events: list[AuditEntry] = []
        for line in reversed(lines):
            if not line.strip():
                continue
            try:
                event = AuditEntry.model_validate_json(line)
            except ValueError:
                continue
            if action is not None and event.action != action:
                continue
            if request_id is not None and event.request_id != request_id:
                continue
            events.append(event)
            if len(events) >= limit:
                break
        return tuple(events)

    async def aclose(self) -> None:
        return None


class PgAuditStore:
    """Postgres journal under the append-only `ocrrag_audit` role.

    Each row lands in its own transaction; a failure raises `AuditFailure` so profile B
    (ADR-0074 §8) fails loudly instead of losing the trace. The table itself is
    provisioned by `scripts/db_roles.sql`, never by this backend.
    """

    def __init__(self, dsn: str) -> None:
        from ocrrag_core import PG_CONNECTION_OPTIONS
        from psycopg_pool import AsyncConnectionPool

        self._pool = AsyncConnectionPool(dsn, kwargs={"options": PG_CONNECTION_OPTIONS})

    async def append(self, entry: AuditEntry) -> None:
        try:
            async with self._pool.connection() as conn, conn.transaction():
                await conn.execute(
                    "INSERT INTO audit.operations"
                    " (request_id, at, subject, key_id, scope, action,"
                    " resource, result, bytes, status)"
                    " VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s)",
                    (
                        entry.request_id,
                        entry.at,
                        entry.subject,
                        entry.key_id,
                        entry.scope,
                        entry.action,
                        entry.resource,
                        entry.result,
                        entry.bytes,
                        entry.status,
                    ),
                )
        except Exception as exc:
            raise AuditFailure(f"operations journal write failed: {type(exc).__name__}") from exc

    async def list(
        self,
        limit: int = 50,
        *,
        action: str | None = None,
        request_id: str | None = None,
    ) -> tuple[AuditEntry, ...]:
        clauses: list[SQL] = []
        params: list[Any] = []
        if action is not None:
            clauses.append(SQL("action = %s"))
            params.append(action)
        if request_id is not None:
            clauses.append(SQL("request_id = %s"))
            params.append(request_id)
        where = SQL(" WHERE ") + SQL(" AND ").join(clauses) if clauses else SQL("")
        params.append(limit)
        try:
            async with self._pool.connection() as conn, conn.cursor() as cur:
                await cur.execute(
                    SQL(
                        "SELECT request_id, at, subject, key_id, scope, action,"
                        " resource, result, bytes, status"
                        " FROM audit.operations{where} ORDER BY id DESC LIMIT %s"
                    ).format(where=where),
                    tuple(params),
                )
                rows = await cur.fetchall()
        except Exception as exc:
            raise AuditFailure(f"operations journal read failed: {type(exc).__name__}") from exc
        return tuple(
            AuditEntry(
                request_id=row[0],
                at=row[1],
                subject=row[2],
                key_id=row[3],
                scope=row[4],
                action=row[5],
                resource=row[6],
                result=row[7],
                bytes=row[8],
                status=row[9],
            )
            for row in rows
        )

    async def aclose(self) -> None:
        await self._pool.close()


def default_audit_path() -> Path:
    """`OCRAG_AUDIT_FILE` if set, else next to the keys file, like `audit.jsonl`."""
    raw = os.environ.get(AUDIT_FILE_ENV, "").strip()
    if raw:
        return Path(raw).expanduser()
    from ocrrag_services.keys.paths import default_keys_path

    return default_keys_path().with_name("operations.jsonl")


def open_audit_store(path: str | Path | None = None) -> AuditStoreLike:
    """Open the configured journal; a broken Postgres stops startup, like keys and jobs."""
    backend = os.environ.get(AUDIT_BACKEND_ENV, "jsonl").strip().lower() or "jsonl"
    if backend == "jsonl":
        return JsonlAuditStore(Path(path).expanduser() if path else default_audit_path())
    if backend != "pg":
        raise ConfigError(f"{AUDIT_BACKEND_ENV} must be 'jsonl' or 'pg', got {backend!r}")
    dsn = os.environ.get(AUDIT_DSN_ENV, "").strip() or DEFAULT_AUDIT_DSN

    def _assert_operations_schema(conn: Any) -> None:
        if conn.execute("SELECT to_regclass('audit.operations')").fetchone()[0] is None:
            raise ConfigError(
                "postgres operations journal is not initialized; run scripts/db_roles.sql"
            )

    try:
        sync_probe(
            dsn,
            _DDL,
            lock=SCHEMA_LOCK_SQL,
            unavailable=f"postgres audit backend is unavailable; check {AUDIT_DSN_ENV}",
            check=_assert_operations_schema,
        )
    except ConfigError as exc:
        raise ConfigError(str(exc)) from exc
    return PgAuditStore(dsn)


__all__ = [
    "ASK",
    "AUDIT_BACKEND_ENV",
    "AUDIT_DSN_ENV",
    "AUDIT_FILE_ENV",
    "AUDIT_NAME",
    "DEFAULT_AUDIT_DSN",
    "DELETE",
    "ERROR_REPORT",
    "ERROR_REPORT_DELETE",
    "FEEDBACK",
    "INGEST",
    "JOB_CANCEL",
    "JOB_RETRY",
    "JOB_UNIT_RENAME",
    "JOB_UNIT_SKIP",
    "KEY_CREATE",
    "KEY_REVOKE",
    "KEY_ROTATE",
    "KEY_UPDATE",
    "LOGIN",
    "LOGOUT",
    "READ_DOCUMENT",
    "READ_PAGES",
    "READ_RAW",
    "SEARCH",
    "SESSION_DELETE",
    "SESSION_UPDATE",
    "UPDATE_META",
    "WRITE",
    "AuditEntry",
    "AuditFailure",
    "AuditStoreLike",
    "JsonlAuditStore",
    "PgAuditStore",
    "default_audit_path",
    "open_audit_store",
    "utcnow",
]
