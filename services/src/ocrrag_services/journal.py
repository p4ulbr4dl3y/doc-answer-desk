"""Journal-only use cases: a dialogue is readable without building a pipeline.

A journal belongs to an index, not to a pipeline revision (ADR-0026), so listing, reading,
renaming and deleting a dialogue needs no spec, no registry and no plugins - the terminal
must be able to inspect history on a machine where a plugin failed to import. `ChatService`
keeps the same methods and delegates here, so both adapters answer with one policy: newest
first, a keyset cursor, and a filter that runs *before* the cursor.
"""

from __future__ import annotations

import os
from pathlib import Path
from typing import Final

from ocrrag_core import ConfigError
from ocrrag_session_jsonl import (
    AssistantMessage,
    SessionCorrupt,
    SessionLog,
    SessionNotFound,
    SessionRenamed,
    SessionStarted,
    SessionStore,
    UserMessage,
    effective_title,
)

from .models import ServiceModel
from .policy import DEFAULT_PAGE_SIZE, MAX_CORPUS_QUERY_CHARS, MAX_PAGE_SIZE
from .principal import Principal
from .session_views import SessionMessage, steps_by_answer, to_message

DEFAULT_SESSIONS_ROOT = Path("data/sessions")
TITLE_CHARS = 80
# The loopback compose Postgres: the same default `plugin-store-pgvector` uses for its
# local development database. It never leaves this machine; a real deployment sets
# `OCRAG_SESSIONS_DSN`.
DEFAULT_SESSIONS_DSN: Final[str] = "postgresql://ocrrag_state:ocrrag@127.0.0.1:55432/ocrrag"
SESSIONS_BACKEND_ENV: Final[str] = "OCRAG_SESSIONS_BACKEND"
SESSIONS_DSN_ENV: Final[str] = "OCRAG_SESSIONS_DSN"


def default_journal(root: str | Path = DEFAULT_SESSIONS_ROOT) -> SessionStore:
    """The journal the environment asks for: JSONL unless `OCRAG_SESSIONS_BACKEND=pg`.

    Selection is configuration, not a fork (ADR-0073 §3): `jsonl` keeps the zero-infra
    default, `pg` writes `sessions`/`session_events` in Postgres so every replica of the
    chat reads and writes one journal. `OCRAG_SESSIONS_DSN` overrides the loopback default.
    """
    backend = os.environ.get(SESSIONS_BACKEND_ENV, "jsonl").strip().lower() or "jsonl"
    if backend == "jsonl":
        return SessionLog(root)
    if backend == "pg":
        try:
            from ocrrag_session_pg import PgSessionLog
        except ImportError as exc:  # pragma: no cover - services declares the dependency
            raise ConfigError(
                "OCRAG_SESSIONS_BACKEND=pg needs the ocrrag-session-pg package"
            ) from exc
        dsn = os.environ.get(SESSIONS_DSN_ENV, "").strip() or DEFAULT_SESSIONS_DSN
        return PgSessionLog(dsn)
    raise ConfigError(f"OCRAG_SESSIONS_BACKEND must be 'jsonl' or 'pg', got {backend!r}")


class SessionInfo(ServiceModel):
    """Safe projection of a journal header for list screens."""

    session_id: str
    title: str
    namespace: str
    pipeline_hash: str
    model: str
    started_at: str


class SessionPage(ServiceModel):
    """One page of sessions, newest first. `next_before` is the cursor for the next page."""

    sessions: tuple[SessionInfo, ...] = ()
    next_before: str | None = None


class SessionDetail(ServiceModel):
    """A session header plus a page of messages, oldest first.

    `next_before` is the `seq` to pass as `before` for older messages, or `None` when the
    page reaches the start of the dialogue.

    `questions_before` is how many questions the dialogue asked **before** this page. A
    screen that prints «1, 2, 3» over the questions it happens to hold is numbering its own
    page, not the dialogue: the same question is `1` before and `11` after the older page
    loads. The count belongs to the dialogue and travels with the page.
    """

    session: SessionInfo
    messages: tuple[SessionMessage, ...] = ()
    next_before: int | None = None
    questions_before: int = 0


async def list_sessions(
    principal: Principal, root: str | Path = DEFAULT_SESSIONS_ROOT
) -> tuple[SessionInfo, ...]:
    """Every visible session, newest first, header only (the terminal's whole view)."""
    return await list_in(principal, default_journal(root))


async def page_sessions(
    principal: Principal,
    root: str | Path = DEFAULT_SESSIONS_ROOT,
    *,
    limit: int = DEFAULT_PAGE_SIZE,
    before: str | None = None,
    q: str | None = None,
) -> SessionPage:
    """One page of a journal root, for an adapter that has no pipeline to open."""
    return await page_in(principal, default_journal(root), limit=limit, before=before, q=q)


async def read_session(
    principal: Principal,
    session_id: str,
    root: str | Path = DEFAULT_SESSIONS_ROOT,
    *,
    limit: int = DEFAULT_PAGE_SIZE,
    before: int | None = None,
) -> SessionDetail:
    """One dialogue, oldest message first, without requiring the current pipeline."""
    return await read_in(principal, default_journal(root), session_id, limit=limit, before=before)


async def rename_session(
    principal: Principal,
    session_id: str,
    title: str,
    root: str | Path = DEFAULT_SESSIONS_ROOT,
) -> SessionInfo:
    """Give a dialogue the name a person chose; the header in the file never changes."""
    return await rename_in(principal, default_journal(root), session_id, title)


async def delete_session(
    principal: Principal, session_id: str, root: str | Path = DEFAULT_SESSIONS_ROOT
) -> None:
    """Remove one dialogue; a foreign id is a 404, never a delete."""
    await delete_in(principal, default_journal(root), session_id)


async def list_in(principal: Principal, log: SessionStore) -> tuple[SessionInfo, ...]:
    principal.require("sessions:read")
    entries = visible(principal, await log.list_sessions())
    return tuple(to_session_info(entry) for entry in entries)


async def page_in(
    principal: Principal,
    log: SessionStore,
    *,
    limit: int = DEFAULT_PAGE_SIZE,
    before: str | None = None,
    q: str | None = None,
) -> SessionPage:
    """One page of visible sessions, newest first.

    `before` is the `session_id` of the last item of the previous page: keyset, not offset,
    so a session started between two requests cannot shift an item across a page boundary.

    `q` filters by the name the list prints - the header, a rename, or the first question -
    and is applied **before** the cursor, so the page and the search describe one set. A
    client-side filter over the first loaded page would lie about the rest of the history.
    """
    principal.require("sessions:read")
    check_limit(limit)
    if q is not None and len(q) > MAX_CORPUS_QUERY_CHARS:
        raise ConfigError(f"q must be at most {MAX_CORPUS_QUERY_CHARS} characters")
    entries = visible(principal, await log.list_sessions())
    # Every word must be there, in any order: «приказ премия» is how a person remembers a
    # dialogue, and demanding the words be contiguous would answer «не найдено» to a name
    # the list prints in full.
    needles = (q or "").casefold().split()
    if needles:
        entries = [
            entry
            for entry in entries
            if all(needle in entry.title.casefold() for needle in needles)
        ]
    if before is not None:
        position = next(
            (index for index, entry in enumerate(entries) if entry.session_id == before),
            None,
        )
        if position is None:
            # A deleted or foreign cursor is an unknown cursor: the next page is defined
            # relative to an item this caller can see.
            raise ConfigError(f"unknown session cursor {before!r}")
        entries = entries[position + 1 :]
    page = entries[:limit]
    return SessionPage(
        sessions=tuple(to_session_info(entry) for entry in page),
        next_before=page[-1].session_id if len(entries) > len(page) else None,
    )


async def read_in(
    principal: Principal,
    log: SessionStore,
    session_id: str,
    *,
    limit: int = DEFAULT_PAGE_SIZE,
    before: int | None = None,
) -> SessionDetail:
    """Read one dialogue, oldest message first, without requiring the current pipeline.

    A journal belongs to an index, not a pipeline revision (ADR-0020), so history stays
    readable after the answerer changes; `before` pages towards the start.
    """
    principal.require("sessions:read")
    check_limit(limit)
    events = await log.read(session_id)
    if not events or not isinstance(events[0], SessionStarted):
        raise SessionCorrupt(f"{session_id}: journal does not start with a session event")
    started = events[0]
    check_session_owner(principal, session_id, started)
    steps = steps_by_answer(events)
    messages = [event for event in events if isinstance(event, UserMessage | AssistantMessage)]
    if before is not None:
        messages = [message for message in messages if message.seq < before]
    page = messages[-limit:]
    # Questions older than this page, counted on the dialogue: a page is a window onto a
    # conversation, and the window does not get to renumber what it does not hold.
    older = messages[: len(messages) - len(page)]
    return SessionDetail(
        session=to_session_info(started, title=effective_title(events, started.title)),
        messages=tuple(to_message(message, steps.get(message.seq, ())) for message in page),
        next_before=page[0].seq if len(messages) > len(page) else None,
        questions_before=sum(1 for message in older if isinstance(message, UserMessage)),
    )


async def rename_in(
    principal: Principal, log: SessionStore, session_id: str, title: str
) -> SessionInfo:
    """Give a dialogue a name a person chose; the header in the file never changes.

    A rename is an event, not a rewrite: the journal stays append-only, an old reader
    still sees the original title, and the latest rename wins for every list screen.
    """
    principal.require("sessions:write")
    clean = title.strip()
    if not clean:
        raise ConfigError("title must not be empty")
    if len(clean) > TITLE_CHARS:
        raise ConfigError(f"title must be at most {TITLE_CHARS} characters")
    events = await log.read(session_id)
    if not events or not isinstance(events[0], SessionStarted):
        raise SessionCorrupt(f"{session_id}: journal does not start with a session event")
    started = events[0]
    check_session_owner(principal, session_id, started)
    await log.append(session_id, SessionRenamed(title=clean))
    return to_session_info(started, title=clean)


async def delete_in(principal: Principal, log: SessionStore, session_id: str) -> None:
    """Remove one dialogue. The check comes first, so a foreign id is a 404, not a delete."""
    principal.require("sessions:write")
    events = await log.read(session_id)
    if not events or not isinstance(events[0], SessionStarted):
        raise SessionCorrupt(f"{session_id}: journal does not start with a session event")
    check_session_owner(principal, session_id, events[0])
    await log.delete(session_id)


def check_session_owner(principal: Principal, session_id: str, started: SessionStarted) -> None:
    """A foreign journal is indistinguishable from a missing one (ADR-0021 §6)."""
    if principal.sees_every_session():
        return
    owner = started.attrs.get("subject")
    if owner is None or owner != principal.subject:
        raise SessionNotFound(f"session {session_id!r} not found")


def visible(principal: Principal, entries: list[SessionStarted]) -> list[SessionStarted]:
    if principal.sees_every_session():
        return entries
    return [entry for entry in entries if entry.attrs.get("subject") == principal.subject]


def check_limit(limit: int) -> None:
    if not 1 <= limit <= MAX_PAGE_SIZE:
        raise ConfigError(f"limit must be 1..{MAX_PAGE_SIZE}")


def to_session_info(entry: SessionStarted, *, title: str | None = None) -> SessionInfo:
    return SessionInfo(
        session_id=entry.session_id,
        title=entry.title if title is None else title,
        namespace=entry.namespace,
        pipeline_hash=entry.pipeline_hash,
        model=entry.model,
        started_at=entry.ts,
    )


__all__ = [
    "DEFAULT_SESSIONS_DSN",
    "DEFAULT_SESSIONS_ROOT",
    "SESSIONS_BACKEND_ENV",
    "SESSIONS_DSN_ENV",
    "TITLE_CHARS",
    "SessionDetail",
    "SessionInfo",
    "SessionPage",
    "check_limit",
    "check_session_owner",
    "default_journal",
    "delete_in",
    "delete_session",
    "list_in",
    "list_sessions",
    "page_in",
    "page_sessions",
    "read_in",
    "read_session",
    "rename_in",
    "rename_session",
    "to_session_info",
    "visible",
]
