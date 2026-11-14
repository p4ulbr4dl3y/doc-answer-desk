"""Postgres schema and one-shot migration for the jobs ledger (`jobs`).

Split from `jobs_pg` so each module has one reason to change: this one knows the DDL and
the `jobs.json` import; `jobs_pg` knows the operations. The payload column is the journal
document (`journal._dump`/`_load`), the same format the file backend writes, so an
import is a file-read and an insert — there is no second mapping to keep honest.

`CREATE TABLE IF NOT EXISTS` alone is not concurrency-safe (see `keys_pg_schema`); the
schema application takes the shared `ocrrag:schema` advisory lock first.
"""

from __future__ import annotations

import json
import logging
from pathlib import Path
from typing import Any, Final, LiteralString

import psycopg
from ocrrag_core import PG_CONNECTION_OPTIONS
from ocrrag_lib_pgstate import CONNECT_TIMEOUT as _CONNECT_TIMEOUT
from psycopg import AsyncConnection
from psycopg.sql import SQL
from psycopg.types.json import Jsonb

from .journal import _dump, _load
from .model import Job, JobState
from .store import reset_interrupted

log = logging.getLogger(__name__)

_DDL: Final[tuple[LiteralString, ...]] = (
    """
    CREATE TABLE IF NOT EXISTS jobs (
      id           text PRIMARY KEY,
      subject      text NOT NULL,
      state        text NOT NULL,
      retry_of     text NOT NULL DEFAULT '',
      created_at   timestamptz NOT NULL,
      lease_until  timestamptz,
      lease_owner  text NOT NULL DEFAULT '',
      payload      jsonb NOT NULL
    )
    """,
    # Claim and sweep both scan by state; the restart timestamp keeps FIFO order.
    "CREATE INDEX IF NOT EXISTS jobs_state_created ON jobs (state, created_at, id)",
    "CREATE INDEX IF NOT EXISTS jobs_retry_of ON jobs (retry_of) WHERE retry_of <> ''",
    # One dialogue owes one answer at a time (ADR-0117 §5). In file mode the process-local
    # lock in `TurnQueue` is the whole queue, so it can keep that promise; with a shared
    # ledger two replicas would each be sure the dialogue is free, and a second question
    # would land in the journal while the first answer is still being written. The
    # partial index is the promise made where the rows are: "unfinished" is the
    # predicate, so a turn leaves the index the moment it ends and the dialogue may ask
    # again. `payload->'turn'` is JSON null (not SQL NULL) for an ingest job, which is why
    # the predicate speaks of the text extraction instead.
    "CREATE UNIQUE INDEX IF NOT EXISTS jobs_one_active_turn"
    " ON jobs (subject, (payload->'turn'->>'session_id'))"
    " WHERE state IN ('queued', 'running') AND payload->>'turn' IS NOT NULL",
)

SCHEMA_LOCK_SQL: Final[LiteralString] = "SELECT pg_advisory_xact_lock(hashtext('ocrrag:schema'))"


def apply_jobs_schema(conn: psycopg.Connection[Any]) -> None:
    """Apply the jobs DDL under the cluster-wide schema lock."""
    conn.execute(SCHEMA_LOCK_SQL)
    for statement in _DDL:
        conn.execute(SQL(statement))


async def apply_jobs_schema_async(conn: AsyncConnection[Any]) -> None:
    """The pool-side twin: same lock, same statements, one transaction."""
    await conn.execute(SCHEMA_LOCK_SQL)
    for statement in _DDL:
        await conn.execute(SQL(statement))


# Terminal states as a SQL list literal member; matches jobs_model.TERMINAL_STATES.
_TERMINAL: Final[LiteralString] = "('done', 'partial', 'failed', 'cancelled')"


def row_to_job(row: dict[str, Any]) -> Job:
    payload = row["payload"]
    return _load(payload)


def jsonb(job: Job) -> Jsonb:
    """The payload parameter: the versioned journal document, JSON-encoded for jsonb."""
    return Jsonb(_dump(job))


def import_jobs_jsonl(dsn: str, path: str | Path, *, max_attempts: int) -> tuple[int, int]:
    """One-shot, idempotent migration of a file journal into Postgres.

    Non-terminal jobs are crash-recovered (`reset_interrupted`): a job the old process
    left running is queued again, never silently dropped. Existing ids are kept, so
    re-running the import is a no-op (`ON CONFLICT DO NOTHING`). Returns
    `(inserted, skipped)`.
    """
    root = Path(path)
    inserted = 0
    skipped = 0
    if not root.is_dir():
        raise FileNotFoundError(f"jobs import path is not a directory: {root}")
    with psycopg.connect(
        dsn, connect_timeout=_CONNECT_TIMEOUT, options=PG_CONNECTION_OPTIONS
    ) as conn:
        apply_jobs_schema(conn)
        for file in sorted(root.glob("*.json")):
            try:
                payload = json.loads(file.read_text(encoding="utf-8"))
                if not isinstance(payload, dict):
                    raise ValueError("not a journal object")
                job = _load(payload)
            except Exception as exc:  # a broken journal entry must not stop the rest
                log.warning("skipping job journal %s during import: %s", file, exc)
                skipped += 1
                continue
            if job.state in (JobState.queued, JobState.running):
                reset_interrupted(job, max_attempts)
            cur = conn.execute(
                "INSERT INTO jobs (id, subject, state, retry_of, created_at, payload)"
                " VALUES (%s, %s, %s, %s, %s, %s) ON CONFLICT (id) DO NOTHING",
                (
                    job.id,
                    job.subject,
                    job.state.value,
                    job.retry_of,
                    job.created_at,
                    jsonb(job),
                ),
            )
            if cur.rowcount == 1:
                inserted += 1
            else:
                skipped += 1
    return inserted, skipped


__all__ = [
    "_CONNECT_TIMEOUT",
    "_DDL",
    "_TERMINAL",
    "import_jobs_jsonl",
    "jsonb",
    "row_to_job",
]
