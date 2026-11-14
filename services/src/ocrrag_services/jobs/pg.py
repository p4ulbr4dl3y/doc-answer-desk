"""Jobs in Postgres: one table, a lease and a claim (ADR-0073 §4, B4).

The payload is the journal v2 document; the table adds only what a cluster needs to
answer its questions without jsonb spelunking: who owns the job (`lease_owner`,
`lease_until`), which state to lock for claiming (`state`) and the caller (`subject`).

Claim is `FOR UPDATE SKIP LOCKED` inside a transaction that also bumps `attempts` and
stamps the lease, so a job is never started twice and a worker that dies mid-claim holds
nothing. A broken database stops the API at startup, like a broken uploads root; every
state-changing write from a worker is fenced by `lease_owner`, so a node that lost its
lease cannot overwrite the node that now owns the job. Cross-node cancel is a
`cancel_requested` flag in the payload: set unconditionally by the canceller, seen by
the owner on its next heartbeat (at most five seconds). Requests about one unit
(`skip_requested`, `title_requested`, ADR-0092) travel the same way, and the owner's
fenced write keeps all three as the row has them: its copy of the job is older than
the request, so writing it back would erase what a peer just asked for. Admission is
the insert itself: the queue budget is counted under a per-database lock, and a second
turn for a dialogue that is still waiting for an answer is refused by a partial unique
index, not by a lock a sibling replica never sees (ADR-0117 §5).
"""

from __future__ import annotations

import logging
import os
import secrets
import socket
from collections.abc import Mapping, Sequence
from typing import Any, Final

import anyio
from ocrrag_core import PG_CONNECTION_OPTIONS, ConfigError, TransientError
from psycopg import AsyncConnection
from psycopg.rows import dict_row
from psycopg_pool import AsyncConnectionPool

from .model import (
    TERMINAL_STATES,
    Job,
    JobQueueFull,
    JobState,
    TurnRunning,
    _now,
    _refresh_progress,
)
from .pg_schema import _CONNECT_TIMEOUT, apply_jobs_schema_async, jsonb, row_to_job
from .store import reset_interrupted

log = logging.getLogger(__name__)

# One admission serializer per database: count-then-insert must not lose decisions
# between replicas (the last-admin rule used the same shape for keys).
_ADMIT_LOCK: Final[str] = "SELECT pg_advisory_xact_lock(hashtext('ocrrag:jobs:admit'))"
_PENDING: Final[str] = "state IN ('queued', 'running')"
# What peers asked for, as the row has it now; an absent key leaves the writer's value.
_KEEP_REQUESTS: Final[str] = (
    "jsonb_strip_nulls(jsonb_build_object("
    "'cancel_requested', CASE WHEN payload->>'cancel_requested' = 'true' THEN true END,"
    " 'skip_requested', payload->'skip_requested',"
    " 'title_requested', payload->'title_requested'))"
)


def default_node() -> str:
    """One owner per process: host and pid are unique enough for a lease."""
    return f"{socket.gethostname()}-{os.getpid()}-{secrets.token_hex(3)}"


def _jobs_from_rows(rows: Sequence[dict[str, Any]]) -> tuple[Job, ...]:
    """Decode payload rows, skipping the one written by a version we cannot read.

    An unreadable row is a warning, never a startup failure: the queue must still come up
    with the rows it does understand, in the order the query asked for.
    """
    jobs: list[Job] = []
    for row in rows:
        try:
            jobs.append(row_to_job(row))
        except (KeyError, TypeError, ValueError) as exc:
            log.warning("skipping an unreadable jobs row: %s", exc)
    return tuple(jobs)


class PgJobsLedger:
    """PostgreSQL-backed job ledger: `jobs` table, fenced writes, leased claims."""

    supports_leases = True

    def __init__(self, dsn: str, *, node: str | None = None, pool_maxsize: int = 4) -> None:
        if not dsn.strip():
            raise ConfigError("the postgres jobs backend needs a dsn")
        self.dsn = dsn
        self.node = node or default_node()
        self._pool_maxsize = pool_maxsize
        self._pool: AsyncConnectionPool[AsyncConnection[Any]] | None = None
        self._ready_lock = anyio.Lock()
        self._ready = False

    async def aclose(self) -> None:
        if self._pool is not None:
            await self._pool.close()
            self._pool = None
        self._ready = False

    # --- internals -----------------------------------------------------------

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
                    await apply_jobs_schema_async(conn)
            except Exception as exc:
                await pool.close()
                raise ConfigError(f"postgres jobs backend is unavailable ({exc})") from exc
            self._pool = pool
            self._ready = True

    async def _ready_pool(self) -> AsyncConnectionPool[AsyncConnection[Any]]:
        await self._ensure_ready()
        pool = self._pool
        if pool is None:  # pragma: no cover - _ensure_ready() always sets it
            raise RuntimeError("connection pool is not open")
        return pool

    # --- lifecycle -----------------------------------------------------------

    async def load(self) -> list[Job]:
        pool = await self._ready_pool()
        async with pool.connection() as conn:
            cur = await conn.execute("SELECT payload FROM jobs")
            rows = await cur.fetchall()
        return list(_jobs_from_rows(rows))

    async def load_one(self, job_id: str) -> Job | None:
        pool = await self._ready_pool()
        async with pool.connection() as conn:
            cur = await conn.execute("SELECT payload FROM jobs WHERE id = %s", (job_id,))
            row = await cur.fetchone()
        if row is None:
            return None
        try:
            return row_to_job(row)
        except (KeyError, TypeError, ValueError):
            return None

    async def list_for(self, subject: str | None, limit: int) -> tuple[Job, ...]:
        pool = await self._ready_pool()
        if subject is None:
            query = "SELECT payload FROM jobs ORDER BY created_at DESC, id DESC LIMIT %s"
            params: tuple[Any, ...] = (limit,)
        else:
            query = (
                "SELECT payload FROM jobs WHERE subject = %s"
                " ORDER BY created_at DESC, id DESC LIMIT %s"
            )
            params = (subject, limit)
        async with pool.connection() as conn:
            cur = await conn.execute(query, params)
            rows = await cur.fetchall()
        return _jobs_from_rows(rows)

    async def unsettled_turns(self) -> tuple[Job, ...]:
        """Every asked turn whose ending was never written — not the newest `MAX_JOBS` rows.

        A dialogue turn is old news the moment the next document is queued, so the history
        window is exactly the wrong question: one answer that never arrived must be found
        under a hundred newer jobs, and the same turn must not be closed twice because two
        replicas swept at once (`settle_turn` is the judge of that, this is the list).
        """
        pool = await self._ready_pool()
        async with pool.connection() as conn:
            cur = await conn.execute(
                "SELECT payload FROM jobs WHERE state = ANY(%s::text[])"
                " AND (payload->>'turn_question_seq')::integer > 0"
                " AND coalesce(payload->>'turn_closed', 'false') <> 'true'"
                " ORDER BY created_at, id",
                ([state.value for state in TERMINAL_STATES],),
            )
            rows = await cur.fetchall()
        return _jobs_from_rows(rows)

    async def save(self, job: Job, *, fencing: bool = False, strict: bool = False) -> bool:
        pool = await self._ready_pool()
        try:
            async with pool.connection() as conn:
                if fencing:
                    cur = await conn.execute(
                        "UPDATE jobs SET subject = %s, state = %s, retry_of = %s,"
                        f" created_at = %s, payload = %s::jsonb || {_KEEP_REQUESTS}"
                        " WHERE id = %s AND state = 'running' AND lease_owner = %s",
                        (
                            job.subject,
                            job.state.value,
                            job.retry_of,
                            job.created_at,
                            jsonb(job),
                            job.id,
                            self.node,
                        ),
                    )
                    return cur.rowcount == 1
                await conn.execute(
                    "INSERT INTO jobs (id, subject, state, retry_of, created_at, payload)"
                    " VALUES (%s, %s, %s, %s, %s, %s)"
                    " ON CONFLICT (id) DO UPDATE SET subject = EXCLUDED.subject,"
                    " state = EXCLUDED.state, retry_of = EXCLUDED.retry_of,"
                    " created_at = EXCLUDED.created_at, payload = EXCLUDED.payload",
                    (
                        job.id,
                        job.subject,
                        job.state.value,
                        job.retry_of,
                        job.created_at,
                        jsonb(job),
                    ),
                )
                return True
        except Exception as exc:
            raise TransientError(f"cannot persist job {job.id}: {exc}") from exc

    async def remove(self, job_ids: Sequence[str]) -> None:
        if not job_ids:
            return
        pool = await self._ready_pool()
        try:
            async with pool.connection() as conn:
                await conn.execute("DELETE FROM jobs WHERE id = ANY(%s)", (list(job_ids),))
        except Exception as exc:
            raise TransientError(f"cannot remove jobs {list(job_ids)}: {exc}") from exc

    # --- admission -----------------------------------------------------------

    async def admit(self, job: Job, limit: int, local_pending: int) -> None:
        """Accept one job, or refuse it by name: queue full, dialogue busy, id taken.

        The insert is the decision, not a read before it: the partial unique index over
        unfinished turns (`jobs_one_active_turn`) is what makes "one turn per dialogue"
        true across replicas, and `ON CONFLICT DO NOTHING` turns that rule into a refusal
        this caller can report instead of a second answer in the journal (ADR-0117 §5).
        """
        pool = await self._ready_pool()
        async with pool.connection() as conn, conn.transaction():
            await conn.execute(_ADMIT_LOCK)
            cur = await conn.execute(f"SELECT count(*) AS n FROM jobs WHERE {_PENDING}")
            pending = (await cur.fetchone() or {"n": 0})["n"]
            if pending >= limit:
                raise JobQueueFull(f"{limit} jobs are already unfinished; retry later")
            cur = await conn.execute(
                "INSERT INTO jobs (id, subject, state, retry_of, created_at, payload)"
                " VALUES (%s, %s, %s, %s, %s, %s) ON CONFLICT DO NOTHING",
                (
                    job.id,
                    job.subject,
                    job.state.value,
                    job.retry_of,
                    job.created_at,
                    jsonb(job),
                ),
            )
            if cur.rowcount != 1:
                await self._refuse(conn, job)

    async def _refuse(self, conn: AsyncConnection[Any], job: Job) -> None:
        """Say why the row is not there: a busy dialogue is a rule, an id clash is a fault.

        `ON CONFLICT DO NOTHING` absorbs every unique index `jobs` has, and only two can
        fire: `jobs_one_active_turn` (the dialogue is still waiting for its answer) and the
        primary key (an id already in the ledger, which the caller must hear as a failure,
        not as a dialogue that is thinking).
        """
        cur = await conn.execute("SELECT 1 AS present FROM jobs WHERE id = %s", (job.id,))
        if await cur.fetchone() is not None:
            raise TransientError(f"job {job.id} is already in the ledger")
        if job.turn is not None:
            raise TurnRunning(f"session {job.turn.session_id!r} already has a turn in flight")
        raise TransientError(f"job {job.id} was not admitted")

    async def pending_count(self, local_pending: int) -> int:
        pool = await self._ready_pool()
        async with pool.connection() as conn:
            cur = await conn.execute(f"SELECT count(*) AS n FROM jobs WHERE {_PENDING}")
            return int((await cur.fetchone() or {"n": 0})["n"])

    async def has_active_retry(self, parent_id: str, local_active: bool) -> bool:
        pool = await self._ready_pool()
        async with pool.connection() as conn:
            cur = await conn.execute(
                f"SELECT EXISTS(SELECT 1 FROM jobs WHERE retry_of = %s AND {_PENDING}) AS active",
                (parent_id,),
            )
            row = await cur.fetchone()
            return bool(row and row["active"])

    async def forget_overflow(self, max_jobs: int, *, subject: str | None = None) -> list[str]:
        pool = await self._ready_pool()
        try:
            async with pool.connection() as conn:
                cur = await conn.execute(
                    "DELETE FROM jobs WHERE id IN ("
                    "  SELECT id FROM ("
                    "    SELECT id, row_number() OVER ("
                    "      PARTITION BY subject ORDER BY created_at DESC, id DESC"
                    "    ) AS rn FROM jobs"
                    "    WHERE state = ANY(%s::text[]) AND (%s::text IS NULL OR subject = %s::text)"
                    "  ) ranked WHERE rn > %s"
                    ") RETURNING id",
                    ([s.value for s in TERMINAL_STATES], subject, subject, max_jobs),
                )
                rows = await cur.fetchall()
        except Exception as exc:
            raise TransientError(f"cannot prune the job ledger: {exc}") from exc
        return [row["id"] for row in rows]

    # --- the cluster ----------------------------------------------------------

    async def claim_next(self, lease_seconds: float) -> Job | None:
        pool = await self._ready_pool()
        async with pool.connection() as conn, conn.transaction():
            cur = await conn.execute(
                "SELECT id FROM jobs WHERE state = 'queued'"
                " ORDER BY created_at, id LIMIT 1 FOR UPDATE SKIP LOCKED"
            )
            row = await cur.fetchone()
            if row is None:
                return None
            job_id = row["id"]
            cur = await conn.execute("SELECT payload FROM jobs WHERE id = %s", (job_id,))
            loaded = await cur.fetchone()
            if loaded is None:
                return None
            job = row_to_job(loaded)
            job.state = JobState.running
            job.started_at = _now()
            job.attempts += 1
            job.error = None
            job.current = ""
            job.stage = ""
            _refresh_progress(job)
            cur = await conn.execute(
                "UPDATE jobs SET state = 'running', lease_owner = %s,"
                " lease_until = now() + make_interval(secs => %s), payload = %s"
                " WHERE id = %s AND state = 'queued'",
                (self.node, lease_seconds, jsonb(job), job_id),
            )
            if cur.rowcount != 1:  # lost the race to a cancel landing in the same row
                return None
            return job

    async def sweep(self, max_attempts: int) -> int:
        """Requeue leases that expired and give up queues that already died enough."""
        pool = await self._ready_pool()
        touched = 0
        async with pool.connection() as conn, conn.transaction():
            cur = await conn.execute(
                "SELECT id FROM jobs WHERE state = 'running'"
                " AND lease_until IS NOT NULL AND lease_until < now()",
            )
            expired = [row["id"] for row in await cur.fetchall()]
            cur = await conn.execute(
                "SELECT id FROM jobs WHERE state = 'queued' AND lease_owner = ''"
                " AND (payload->>'attempts')::integer >= %s",
                (max_attempts,),
            )
            exhausted = [row["id"] for row in await cur.fetchall()]
            for job_id in (*expired, *exhausted):
                cur = await conn.execute(
                    "SELECT payload FROM jobs WHERE id = %s FOR UPDATE",
                    (job_id,),
                )
                row = await cur.fetchone()
                if row is None:
                    continue
                job = row_to_job(row)
                if job.state not in (JobState.queued, JobState.running):
                    continue
                reset_interrupted(job, max_attempts)
                cur = await conn.execute(
                    "UPDATE jobs SET state = %s, lease_owner = '', lease_until = NULL,"
                    " retry_of = %s, created_at = %s, payload = %s"
                    " WHERE id = %s AND state = %s",
                    (
                        job.state.value,
                        job.retry_of,
                        job.created_at,
                        jsonb(job),
                        job.id,
                        "running" if job_id in expired else "queued",
                    ),
                )
                touched += cur.rowcount
        return touched

    async def heartbeat(self, job_id: str, lease_seconds: float) -> tuple[bool, bool]:
        pool = await self._ready_pool()
        async with pool.connection() as conn:
            cur = await conn.execute(
                "UPDATE jobs SET lease_until = now() + make_interval(secs => %s)"
                " WHERE id = %s AND state = 'running' AND lease_owner = %s",
                (lease_seconds, job_id, self.node),
            )
            owner = cur.rowcount == 1
            cur = await conn.execute(
                "SELECT (payload->>'cancel_requested') AS cancel_flag FROM jobs WHERE id = %s",
                (job_id,),
            )
            row = await cur.fetchone()
            return owner, bool(row and row["cancel_flag"] == "true")

    async def flag_cancel(self, job_id: str) -> None:
        pool = await self._ready_pool()
        async with pool.connection() as conn:
            await conn.execute(
                "UPDATE jobs SET payload ="
                " jsonb_set(payload, '{cancel_requested}', 'true'::jsonb, true)"
                " WHERE id = %s",
                (job_id,),
            )

    async def unit_requests(self, job_id: str) -> tuple[Sequence[str], Mapping[str, str]]:
        pool = await self._ready_pool()
        async with pool.connection() as conn:
            cur = await conn.execute(
                "SELECT payload->'skip_requested' AS skips,"
                " payload->'title_requested' AS titles FROM jobs WHERE id = %s",
                (job_id,),
            )
            row = await cur.fetchone()
        if row is None:
            return ((), {})
        skips = tuple(str(key) for key in row["skips"] or ())
        return skips, {str(key): str(value) for key, value in (row["titles"] or {}).items()}

    async def request_skip(self, job_id: str, index: int, key: str) -> bool:
        """Record "take this file back" while the ledger still has it waiting or in flight."""
        pool = await self._ready_pool()
        async with pool.connection() as conn:
            cur = await conn.execute(
                "UPDATE jobs SET payload = jsonb_set(payload, '{skip_requested}',"
                " coalesce(payload->'skip_requested', '[]'::jsonb) || to_jsonb(%s::text), true)"
                " WHERE id = %s AND state IN ('queued', 'running')"
                " AND payload->'units'->%s->>'key' = %s"
                " AND payload->'units'->%s->>'state' IN ('pending', 'running')",
                (key, job_id, index, key, index),
            )
            return cur.rowcount == 1

    async def request_title(self, job_id: str, index: int, key: str, title: str) -> bool:
        """Record a name only while the ledger says the file has not started.

        The owner writes `running` before it reads requests, so a name accepted here is
        always read by the worker that goes on to read the file.
        """
        pool = await self._ready_pool()
        async with pool.connection() as conn:
            cur = await conn.execute(
                "UPDATE jobs SET payload = jsonb_set(payload, '{title_requested}',"
                " coalesce(payload->'title_requested', '{}'::jsonb)"
                " || jsonb_build_object(%s::text, %s::text), true)"
                " WHERE id = %s AND state IN ('queued', 'running')"
                " AND payload->'units'->%s->>'key' = %s"
                " AND payload->'units'->%s->>'state' = 'pending'",
                (key, title, job_id, index, key, index),
            )
            return cur.rowcount == 1

    async def mark_cancelled_if_queued(self, job_id: str) -> bool:
        pool = await self._ready_pool()
        async with pool.connection() as conn, conn.transaction():
            cur = await conn.execute(
                "SELECT payload FROM jobs WHERE id = %s AND state = 'queued' FOR UPDATE",
                (job_id,),
            )
            row = await cur.fetchone()
            if row is None:
                return False
            job = row_to_job(row)
            job.cancel_requested = True
            job.state = JobState.cancelled
            job.current = ""
            job.stage = ""
            job.finished_at = _now()
            cur = await conn.execute(
                "UPDATE jobs SET state = 'cancelled', lease_owner = '', lease_until = NULL,"
                " payload = %s WHERE id = %s AND state = 'queued'",
                (jsonb(job), job_id),
            )
            return cur.rowcount == 1


__all__ = ["PgJobsLedger", "default_node"]
