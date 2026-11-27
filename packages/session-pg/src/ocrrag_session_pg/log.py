"""One journal in Postgres: the same contract as the JSONL file log.

The file log gets its crash tolerance from the filesystem (one writer, `O_APPEND`, `flock`);
this adapter gets it from the engine. A row either commits or it does not, so there is no
partial tail to truncate and no lock file: every write is one transaction, writers serialize
on the session's `sessions` row (`SELECT ... FOR UPDATE`), and `(session_id, seq)` is the
uniqueness invariant the file log keeps by construction.

Schema is applied on first use (`CREATE TABLE IF NOT EXISTS`), the same way
`plugin-store-pgvector` installs itself (ADR-0073 §10): expand-only, safe to re-apply on
every start, no orchestrator. The DDL takes the shared `ocrrag:schema` advisory lock
because concurrent `CREATE TABLE IF NOT EXISTS` is not race-free (see `keys_pg_schema`).
The header exists twice by design — `session_events` is the
source of truth, `sessions` is a projection for listing — and both are written in one
transaction, so a list can never run ahead of the journal.

Events are validated on read exactly like in the file log: a row that is not valid payload
for a known event type is `SessionCorrupt`, never silently dropped. Rows are atomic, so the
file log's "unfinished last line" case does not exist here.
"""

from __future__ import annotations

import re
from collections.abc import Callable, Sequence
from datetime import UTC, datetime
from typing import Any, Final, LiteralString

import anyio
from ocrrag_core import PG_CONNECTION_OPTIONS, Turn
from ocrrag_lib_pgstate import CONNECT_TIMEOUT as _CONNECT_TIMEOUT
from ocrrag_session_jsonl import (
    FALLBACK_TITLE_CHARS,
    FORMAT_VERSION,
    SESSION_ID_PATTERN,
    SUPPORTED_VERSIONS,
    AssistantMessage,
    Event,
    SessionCorrupt,
    SessionError,
    SessionExists,
    SessionNotFound,
    SessionStarted,
    UserMessage,
)
from psycopg import AsyncConnection
from psycopg import errors as pg_errors
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb
from psycopg_pool import AsyncConnectionPool
from pydantic import TypeAdapter, ValidationError

_SESSION_ID_RE = re.compile(SESSION_ID_PATTERN)
_EVENTS_SQL: Final[LiteralString] = (
    "SELECT payload FROM session_events WHERE session_id = %s ORDER BY seq ASC"
)

# Cluster-wide bootstrap mutex: `CREATE TABLE IF NOT EXISTS` is not safe under a race,
# so every replica applies the schema while holding this transaction-scoped lock.
_SCHEMA_LOCK_SQL: Final[str] = "SELECT pg_advisory_xact_lock(hashtext('ocrrag:schema'))"

_DDL: Final[tuple[str, ...]] = (
    """
    CREATE TABLE IF NOT EXISTS sessions (
      session_id    text PRIMARY KEY,
      namespace     text NOT NULL,
      pipeline_hash text NOT NULL,
      model         text NOT NULL DEFAULT '',
      title         text NOT NULL DEFAULT '',
      attrs         jsonb NOT NULL DEFAULT '{}'::jsonb,
      version       integer NOT NULL DEFAULT 2,
      created_at    timestamptz NOT NULL DEFAULT now()
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS session_events (
      session_id text NOT NULL REFERENCES sessions(session_id) ON DELETE CASCADE,
      seq        integer NOT NULL,
      type       text NOT NULL,
      payload    jsonb NOT NULL,
      ts         timestamptz NOT NULL DEFAULT now(),
      PRIMARY KEY (session_id, seq)
    )
    """,
)

_EVENTS = TypeAdapter(Event)


def _decode(session_id: str, rows: Sequence[dict[str, Any]]) -> list[Event]:
    """Payload rows as events; a row this build cannot read is corruption, not a gap."""
    events: list[Event] = []
    for index, row in enumerate(rows):
        try:
            event = _EVENTS.validate_python(row["payload"])
        except ValidationError as exc:
            # A row that is not a known event is corruption wherever it sits — the
            # engine makes the row whole, so there is no "partial tail" to drop.
            raise SessionCorrupt(f"{session_id}:{index + 1}: {exc}") from exc
        if isinstance(event, SessionStarted) and event.version not in SUPPORTED_VERSIONS:
            raise SessionCorrupt(
                f"{session_id}:{index + 1}: unsupported journal version {event.version}"
            )
        events.append(event)
    return events


def _check_id(session_id: str) -> None:
    if not _SESSION_ID_RE.match(session_id):
        raise SessionError(f"invalid session id {session_id!r}")


def _question_title(text: str) -> str:
    """The first question, flattened to one line and cut where a list row ends."""
    clean = " ".join(text.split())
    if len(clean) <= FALLBACK_TITLE_CHARS:
        return clean
    return clean[:FALLBACK_TITLE_CHARS].rstrip() + "…"


def _effective_title(header: str, rename_title: str | None, first_user: str | None) -> str:
    """`effective_title` for a listing row: last rename wins, else the header, else the question.

    Mirrors `ocrrag_session_jsonl.effective_title`; kept local because SQL hands us the
    three candidates directly instead of the event stream.
    """
    title = rename_title if rename_title is not None else header
    if title.strip():
        return title
    if first_user:
        return _question_title(first_user)
    return ""


class PgSessionLog:
    """PostgreSQL-backed session journal: `(session_id, seq)` rows in `session_events`."""

    def __init__(self, dsn: str, *, pool_maxsize: int = 4) -> None:
        if not dsn.strip():
            raise SessionError("the postgres journal needs a dsn")
        self.dsn = dsn
        self._pool_maxsize = pool_maxsize
        # Created lazily on first use: constructing the journal must not dial the
        # database, so a missing Postgres fails there with a typed error, not at
        # import or at app start.
        self._pool: AsyncConnectionPool[AsyncConnection[Any]] | None = None
        self._ready_lock = anyio.Lock()
        self._ready = False

    async def aclose(self) -> None:
        """Release the pool. Optional: journals are long-lived for a process's lifetime."""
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
                kwargs={
                    "connect_timeout": _CONNECT_TIMEOUT,
                    "options": PG_CONNECTION_OPTIONS,
                    "row_factory": dict_row,
                },
            )
            try:
                await pool.open()
                async with pool.connection() as conn:
                    await conn.execute(_SCHEMA_LOCK_SQL)
                    for statement in _DDL:
                        await conn.execute(statement)
            except Exception as exc:
                # A pool that could not open or could not apply the DDL is closed and
                # forgotten; the next call builds a fresh one, so a transient outage heals.
                await pool.close()
                raise SessionError(
                    f"postgres journal is unavailable ({exc}); "
                    "check OCRAG_SESSIONS_DSN and that the database accepts connections"
                ) from exc
            self._pool = pool
            self._ready = True

    @staticmethod
    def _payload(event: Event) -> Jsonb:
        # `mode="json"` keeps tuples as JSON arrays, so the row round-trips through
        # `model_validate` — the same data the file log writes as one line.
        return Jsonb(event.model_dump(mode="json"))

    async def _ready_pool(self) -> AsyncConnectionPool[AsyncConnection[Any]]:
        await self._ensure_ready()
        pool = self._pool
        if pool is None:  # _ensure_ready() always sets it
            raise RuntimeError("connection pool is not open")
        return pool

    # --- write -------------------------------------------------------------

    async def start(
        self,
        session_id: str,
        *,
        namespace: str,
        pipeline_hash: str,
        model: str = "",
        title: str = "",
        attrs: dict[str, str] | None = None,
    ) -> SessionStarted:
        """Open a journal. `attrs` carries application metadata such as the owner subject."""
        _check_id(session_id)
        pool = await self._ready_pool()
        event = SessionStarted(
            version=FORMAT_VERSION,
            session_id=session_id,
            namespace=namespace,
            pipeline_hash=pipeline_hash,
            model=model,
            title=title,
            attrs=dict(attrs or {}),
        )
        ts = datetime.fromisoformat(event.ts)
        try:
            async with pool.connection() as conn, conn.transaction():
                await conn.execute(
                    "INSERT INTO sessions"
                    " (session_id, namespace, pipeline_hash, model, title,"
                    "  attrs, version, created_at)"
                    " VALUES (%s, %s, %s, %s, %s, %s, %s, %s)",
                    (
                        session_id,
                        namespace,
                        pipeline_hash,
                        model,
                        title,
                        Jsonb(dict(attrs or {})),
                        FORMAT_VERSION,
                        ts,
                    ),
                )
                await conn.execute(
                    "INSERT INTO session_events (session_id, seq, type, payload, ts)"
                    " VALUES (%s, 0, %s, %s, %s)",
                    (session_id, event.type, self._payload(event), ts),
                )
        except pg_errors.UniqueViolation as exc:
            raise SessionExists(f"session already exists: {session_id}") from exc
        except Exception as exc:
            raise SessionError(
                f"postgres journal failed to start session {session_id!r}: {exc}"
            ) from exc
        return event

    async def append(self, session_id: str, event: Event) -> Event:
        """Append `event` with the next `seq`. The caller's `seq` is ignored."""
        stored = await self._append(session_id, event, None)
        if stored is None:  # pragma: no cover - only a predicate can decline
            raise SessionError(f"postgres journal declined an unconditional append: {session_id}")
        return stored

    async def append_unless(
        self, session_id: str, event: Event, taken: Callable[[Sequence[Event]], bool]
    ) -> Event | None:
        """Append unless `taken(events so far)`, decided under the header row lock.

        Every writer of a dialogue locks its header first, so the events this predicate
        sees are the events the insert follows: two replicas closing one turn cannot
        both find it open.
        """
        return await self._append(session_id, event, taken)

    async def _append(
        self, session_id: str, event: Event, taken: Callable[[Sequence[Event]], bool] | None
    ) -> Event | None:
        _check_id(session_id)
        pool = await self._ready_pool()
        try:
            async with pool.connection() as conn, conn.transaction():
                # Serialize writers on the header row, then take the next free seq.
                cur = await conn.execute(
                    "SELECT session_id FROM sessions WHERE session_id = %s FOR UPDATE",
                    (session_id,),
                )
                if await cur.fetchone() is None:
                    raise SessionNotFound(f"session not found: {session_id}")
                if taken is not None:
                    cur = await conn.execute(_EVENTS_SQL, (session_id,))
                    if taken(_decode(session_id, await cur.fetchall())):
                        return None
                cur = await conn.execute(
                    "SELECT max(seq) AS max_seq FROM session_events WHERE session_id = %s",
                    (session_id,),
                )
                row = await cur.fetchone()
                max_seq = row["max_seq"] if row else None
                stored = event.model_copy(update={"seq": (max_seq or 0) + 1})
                await conn.execute(
                    "INSERT INTO session_events (session_id, seq, type, payload, ts)"
                    " VALUES (%s, %s, %s, %s, %s)",
                    (
                        session_id,
                        stored.seq,
                        stored.type,
                        self._payload(stored),
                        datetime.fromisoformat(stored.ts),
                    ),
                )
        except (SessionNotFound, SessionCorrupt):
            raise
        except Exception as exc:
            raise SessionError(
                f"postgres journal failed to append to {session_id!r}: {exc}"
            ) from exc
        return stored

    # --- read --------------------------------------------------------------

    async def read(self, session_id: str) -> list[Event]:
        _check_id(session_id)
        pool = await self._ready_pool()
        try:
            async with pool.connection() as conn:
                cur = await conn.execute(
                    "SELECT 1 AS ok FROM sessions WHERE session_id = %s", (session_id,)
                )
                if await cur.fetchone() is None:
                    raise SessionNotFound(f"session not found: {session_id}")
                cur = await conn.execute(_EVENTS_SQL, (session_id,))
                rows = await cur.fetchall()
        except SessionNotFound:
            raise
        except Exception as exc:
            raise SessionError(f"postgres journal failed to read {session_id!r}: {exc}") from exc
        return _decode(session_id, rows)

    async def history(self, session_id: str, *, limit: int = 10) -> tuple[Turn, ...]:
        """Last `limit` user/assistant turns, ready for `AnswerOptions.history`.

        Assistant turns keep their citations, so an agent can resolve a `[chunk_id]`
        from an earlier answer even when the chunk is not in the current hits.
        """
        events = await self.read(session_id)
        turns: list[Turn] = []
        for event in events:
            if isinstance(event, UserMessage):
                turns.append(Turn(role="user", text=event.text))
            elif isinstance(event, AssistantMessage):
                turns.append(
                    Turn(
                        role="assistant",
                        text=event.text,
                        citations=event.citations,
                        decision=(event.attrs or {}).get("decision", ""),
                    )
                )
        if limit <= 0:
            return ()
        return tuple(turns[-limit:])

    async def list_sessions(self) -> list[SessionStarted]:
        pool = await self._ready_pool()
        try:
            async with pool.connection() as conn:
                cur = await conn.execute(
                    "SELECT s.session_id, s.namespace, s.pipeline_hash, s.model, s.title,"
                    "       s.attrs, s.version, s.created_at,"
                    "       (SELECT payload->>'title' FROM session_events"
                    "         WHERE session_id = s.session_id AND type = 'session_renamed'"
                    "         ORDER BY seq DESC LIMIT 1) AS rename_title,"
                    "       (SELECT payload->>'text' FROM session_events"
                    "         WHERE session_id = s.session_id AND type = 'user'"
                    "         ORDER BY seq ASC LIMIT 1) AS first_user"
                    " FROM sessions s"
                    " ORDER BY s.created_at DESC, s.session_id ASC"
                )
                rows = await cur.fetchall()
        except Exception as exc:
            raise SessionError(f"postgres journal failed to list sessions: {exc}") from exc

        sessions: list[SessionStarted] = []
        for row in rows:
            sessions.append(
                SessionStarted(
                    version=row["version"],
                    seq=0,
                    ts=row["created_at"].astimezone(UTC).isoformat(),
                    session_id=row["session_id"],
                    namespace=row["namespace"],
                    pipeline_hash=row["pipeline_hash"],
                    model=row["model"],
                    title=_effective_title(row["title"], row["rename_title"], row["first_user"]),
                    attrs=dict(row["attrs"]),
                )
            )
        return sessions

    async def delete(self, session_id: str) -> None:
        """Remove one journal; its events go with it. A missing id is a typed error, like `read`."""
        _check_id(session_id)
        pool = await self._ready_pool()
        try:
            async with pool.connection() as conn:
                cur = await conn.execute(
                    "DELETE FROM sessions WHERE session_id = %s", (session_id,)
                )
                if cur.rowcount == 0:
                    raise SessionNotFound(f"session not found: {session_id}")
        except SessionNotFound:
            raise
        except Exception as exc:
            raise SessionError(f"postgres journal failed to delete {session_id!r}: {exc}") from exc
