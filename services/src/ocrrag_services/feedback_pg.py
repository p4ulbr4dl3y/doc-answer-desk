"""Feedback stored separately in Postgres, sharing the session deletion transaction."""

from __future__ import annotations

from datetime import UTC
from typing import Any

from ocrrag_core import ConfigError
from ocrrag_session_jsonl import Event, SessionNotFound, SessionStarted
from ocrrag_session_pg import PgSessionLog
from psycopg import AsyncConnection
from psycopg.types.json import Jsonb
from psycopg_pool import AsyncConnectionPool
from pydantic import TypeAdapter

from .feedback import (
    FeedbackContext,
    FeedbackPage,
    FeedbackRecord,
    FeedbackRequest,
    context_from_events,
)
from .principal import Principal

_EVENTS = TypeAdapter(Event)


class PgFeedbackStore:
    """Transactional feedback: the owning session row serializes submit and delete.

    The table is separate, with a cascading FK. Snapshot creation, ownership checking and
    writing happen under the same row lock, including across API replicas. Deleting a
    session cannot leave an orphan or race a submission into a reused session id.
    """

    def __init__(self, log: PgSessionLog) -> None:
        self._log = log

    async def _pool(self) -> AsyncConnectionPool[AsyncConnection[Any]]:
        # Both stores are part of the Postgres session backend and share its lifecycle.
        pool = await self._log._ready_pool()
        async with pool.connection() as conn:
            await conn.execute("SELECT pg_advisory_xact_lock(hashtext('ocrrag:schema'))")
            await conn.execute(
                """CREATE TABLE IF NOT EXISTS session_feedback (
                    id bigserial PRIMARY KEY,
                    session_id text NOT NULL REFERENCES sessions(session_id) ON DELETE CASCADE,
                    answer_seq integer NOT NULL,
                    context jsonb NOT NULL,
                    rating text NOT NULL,
                    reason text,
                    comment text NOT NULL DEFAULT '',
                    updated_at timestamptz NOT NULL DEFAULT now(),
                    UNIQUE (session_id, answer_seq)
                )"""
            )
        return pool

    async def submit(
        self, principal: Principal, session_id: str, answer_seq: int, data: FeedbackRequest
    ) -> FeedbackRecord:
        principal.require("ask")
        pool = await self._pool()
        async with pool.connection() as conn, conn.transaction():
            cursor = await conn.execute(
                "SELECT session_id FROM sessions WHERE session_id = %s FOR UPDATE", (session_id,)
            )
            if await cursor.fetchone() is None:
                raise SessionNotFound(f"session {session_id!r} not found")
            cursor = await conn.execute(
                "SELECT payload FROM session_events WHERE session_id = %s ORDER BY seq",
                (session_id,),
            )
            events = [_EVENTS.validate_python(row["payload"]) for row in await cursor.fetchall()]
            context = context_from_events(principal, events, session_id, answer_seq)
            if not isinstance(events[0], SessionStarted) or events[0].ts != data.session_started_at:
                raise SessionNotFound(f"session {session_id!r} not found")
            cursor = await conn.execute(
                """INSERT INTO session_feedback
                   (session_id, answer_seq, context, rating, reason, comment)
                   VALUES (%s, %s, %s, %s, %s, %s)
                   ON CONFLICT (session_id, answer_seq) DO UPDATE
                     SET context = EXCLUDED.context, rating = EXCLUDED.rating,
                         reason = EXCLUDED.reason, comment = EXCLUDED.comment, updated_at = now()
                   RETURNING id, context, rating, reason, comment, updated_at""",
                (
                    session_id,
                    answer_seq,
                    Jsonb(context.model_dump(mode="json")),
                    data.rating,
                    data.reason,
                    data.comment,
                ),
            )
            row = await cursor.fetchone()
            if row is None:
                raise RuntimeError("feedback insert returned no row")
            return self._record(row)

    async def list(
        self, principal: Principal, *, limit: int = 50, before: int | None = None
    ) -> FeedbackPage:
        principal.require("feedback:read")
        if not 1 <= limit <= 100 or (before is not None and before < 1):
            raise ConfigError("invalid feedback page")
        pool = await self._pool()
        async with pool.connection() as conn:
            cursor = await conn.execute(
                """SELECT id, context, rating, reason, comment, updated_at FROM session_feedback
                   WHERE (%s::bigint IS NULL OR id < %s) ORDER BY id DESC LIMIT %s""",
                (before, before, limit + 1),
            )
            rows = await cursor.fetchall()
        items = tuple(self._record(row) for row in rows[:limit])
        return FeedbackPage(items=items, next_before=items[-1].id if len(rows) > limit else None)

    @staticmethod
    def _record(row: dict[str, Any]) -> FeedbackRecord:
        return FeedbackRecord(
            id=row["id"],
            context=FeedbackContext.model_validate(row["context"]),
            rating=row["rating"],
            reason=row["reason"],
            comment=row["comment"],
            updated_at=row["updated_at"].astimezone(UTC).isoformat(),
        )
