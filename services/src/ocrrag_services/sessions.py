"""Chat use case: one pipeline plus the append-only session journal.

The journal is application data, not a port (ADR-0009): history goes into
`AnswerOptions.history`, the core stays stateless. Services own the orchestration so
every app gets the same ordering, identity checks and history window.
"""

from __future__ import annotations

from pathlib import Path
from typing import Literal, Self

from ocrrag_core import Answer, Citation, ConfigError, Registry, StoreFilter
from ocrrag_session_jsonl import (
    AssistantMessage,
    SessionCorrupt,
    SessionExists,
    SessionLog,
    SessionNotFound,
    SessionStarted,
    UserMessage,
)

from .models import ServiceModel
from .principal import Principal
from .service import (
    DEFAULT_PAGE_SIZE,
    MAX_PAGE_SIZE,
    MAX_SEARCH_K,
    PipelineService,
    _check_range,
    check_filter,
    check_query,
    check_window,
)

DEFAULT_SESSIONS_ROOT = Path("data/sessions")
TITLE_CHARS = 80


class SessionInfo(ServiceModel):
    """Safe projection of a journal header for list screens."""

    session_id: str
    title: str
    namespace: str
    pipeline_hash: str
    model: str
    started_at: str


class SessionMessage(ServiceModel):
    """One dialogue message as the API publishes it.

    Tool events are journaled but not published: they are the answerer's working memory,
    not part of the conversation a client can render or continue (ADR-0026).
    """

    seq: int
    role: Literal["user", "assistant"]
    text: str
    ts: str
    citations: tuple[Citation, ...] = ()


class SessionPage(ServiceModel):
    """One page of sessions, newest first. `next_before` is the cursor for the next page."""

    sessions: tuple[SessionInfo, ...] = ()
    next_before: str | None = None


class SessionDetail(ServiceModel):
    """A session header plus a page of messages, oldest first.

    `next_before` is the `seq` to pass as `before` for older messages, or `None` when the
    page reaches the start of the dialogue.
    """

    session: SessionInfo
    messages: tuple[SessionMessage, ...] = ()
    next_before: int | None = None


class ChatService:
    """One pipeline and one journal root; a session is the unit of continuity."""

    def __init__(
        self,
        pipeline: PipelineService,
        log: SessionLog,
        *,
        history_limit: int = 10,
    ) -> None:
        self._pipeline = pipeline
        self._log = log
        self._history_limit = history_limit

    @classmethod
    async def open(
        cls,
        spec_path: str | Path,
        *,
        sessions_root: str | Path = DEFAULT_SESSIONS_ROOT,
        registry: Registry | None = None,
        history_limit: int = 10,
    ) -> Self:
        pipeline = await PipelineService.open(spec_path, registry=registry)
        return cls(pipeline, SessionLog(sessions_root), history_limit=history_limit)

    @classmethod
    def attach(
        cls,
        pipeline: PipelineService,
        sessions_root: str | Path = DEFAULT_SESSIONS_ROOT,
        *,
        history_limit: int = 10,
    ) -> Self:
        """Build the chat use case on an already opened service, e.g. shared by HTTP routes."""
        return cls(pipeline, SessionLog(sessions_root), history_limit=history_limit)

    async def __aenter__(self) -> Self:
        return self

    async def __aexit__(self, *exc_info: object) -> None:
        await self.aclose()

    @property
    def namespace(self) -> str:
        return self._pipeline.namespace

    async def ask(
        self,
        principal: Principal,
        session_id: str,
        query: str,
        *,
        k: int | None = None,
        candidates: int | None = None,
        max_per_document: int | None = None,
        flt: StoreFilter | None = None,
        title: str = "",
    ) -> Answer:
        """Read history, journal the question, ask, journal the answer.

        The question is journaled even if the answerer fails: a turn happened. Retrying
        is a new turn, and `seq` stays monotonic without guesswork.
        """
        principal.require("ask")
        # Validate before the journal: a rejected query must not leave a session with a
        # question that was never answered.
        check_query(query)
        check_filter(flt)
        check_window(k, candidates)
        if max_per_document is not None:
            _check_range("max_per_document", max_per_document, 1, MAX_SEARCH_K)
        started = await self._ensure_session(
            principal, session_id, title or query.strip()[:TITLE_CHARS]
        )
        self._check_owner(session_id, started, principal)
        self._check_identity(session_id, started)
        history = await self._log.history(session_id, limit=self._history_limit)
        await self._log.append(session_id, UserMessage(text=query))
        answer = await self._pipeline.ask(
            principal,
            query,
            k=k,
            candidates=candidates,
            max_per_document=max_per_document,
            flt=flt,
            history=history,
        )
        await self._log.append(
            session_id,
            AssistantMessage(text=answer.text, citations=answer.citations, attrs=answer.attrs),
        )
        return answer

    async def aclose(self) -> None:
        await self._pipeline.aclose()

    async def _ensure_session(
        self, principal: Principal, session_id: str, title: str
    ) -> SessionStarted:
        try:
            return await self._read_started(session_id)
        except SessionNotFound:
            try:
                return await self._log.start(
                    session_id,
                    namespace=self._pipeline.namespace,
                    pipeline_hash=self._pipeline.pipeline_hash,
                    title=title,
                    attrs={"subject": principal.subject},
                )
            except SessionExists:
                # Another writer won the start race; read what it wrote.
                return await self._read_started(session_id)

    async def _read_started(self, session_id: str) -> SessionStarted:
        events = await self._log.read(session_id)
        if not events or not isinstance(events[0], SessionStarted):
            raise SessionCorrupt(f"{session_id}: journal does not start with a session event")
        return events[0]

    def _check_identity(self, session_id: str, started: SessionStarted) -> None:
        """A session belongs to an index, not to a pipeline revision.

        Swapping the answerer or the reranker keeps the same corpus and the same stored
        chunks, so the conversation can continue. A different namespace means different
        evidence, and continuing would silently answer from another index.
        """
        if started.namespace == self._pipeline.namespace:
            return
        raise ConfigError(
            f"session {session_id!r} belongs to {started.namespace}, "
            f"pipeline is {self._pipeline.namespace}"
        )

    def _check_owner(self, session_id: str, started: SessionStarted, principal: Principal) -> None:
        """A session belongs to the subject that started it.

        Runs before the namespace check: otherwise a foreign session would answer `400`
        with its namespace instead of `404`, which both leaks the index identity and
        distinguishes "exists but not yours" from "does not exist" (ADR-0021 §6).
        A journal written before ADR-0021 has no owner and stays local-only, so the CLI
        keeps working on old files while tokens never see them.
        """
        check_session_owner(principal, session_id, started)


async def list_sessions(
    principal: Principal, root: str | Path = DEFAULT_SESSIONS_ROOT
) -> tuple[SessionInfo, ...]:
    """Every visible session, newest first, header only.

    Unbounded on purpose: this is the CLI view. HTTP pages through `list_session_page`.
    A token principal sees only its own sessions, so two clients sharing one node cannot
    enumerate each other's dialogues.
    """
    principal.require("sessions:read")
    entries = _visible(principal, await SessionLog(root).list_sessions())
    return tuple(_to_info(entry) for entry in entries)


async def list_session_page(
    principal: Principal,
    root: str | Path = DEFAULT_SESSIONS_ROOT,
    *,
    limit: int = DEFAULT_PAGE_SIZE,
    before: str | None = None,
) -> SessionPage:
    """One page of visible sessions, newest first.

    `before` is the `session_id` of the last item of the previous page: keyset, not offset,
    so a session started between two requests cannot shift an item across a page boundary.
    """
    principal.require("sessions:read")
    _check_limit(limit)
    entries = _visible(principal, await SessionLog(root).list_sessions())
    if before is not None:
        position = next(
            (index for index, entry in enumerate(entries) if entry.session_id == before), None
        )
        if position is None:
            # A deleted or foreign cursor is an unknown cursor: the next page is defined
            # relative to an item this caller can see.
            raise ConfigError(f"unknown session cursor {before!r}")
        entries = entries[position + 1 :]
    page = entries[:limit]
    return SessionPage(
        sessions=tuple(_to_info(entry) for entry in page),
        next_before=page[-1].session_id if len(entries) > len(page) else None,
    )


async def read_session(
    principal: Principal,
    session_id: str,
    root: str | Path = DEFAULT_SESSIONS_ROOT,
    *,
    limit: int = DEFAULT_PAGE_SIZE,
    before: int | None = None,
) -> SessionDetail:
    """Read one dialogue, oldest message first, without requiring the current pipeline.

    A journal belongs to an index, not to a pipeline revision (ADR-0020), so history stays
    readable after the answerer or reranker changes. `before` is the `seq` of the oldest
    message of the previous page; `next_before` says how to get older ones.
    """
    principal.require("sessions:read")
    _check_limit(limit)
    events = await SessionLog(root).read(session_id)
    if not events or not isinstance(events[0], SessionStarted):
        raise SessionCorrupt(f"{session_id}: journal does not start with a session event")
    started = events[0]
    check_session_owner(principal, session_id, started)
    messages = [event for event in events if isinstance(event, UserMessage | AssistantMessage)]
    if before is not None:
        messages = [message for message in messages if message.seq < before]
    page = messages[-limit:]
    return SessionDetail(
        session=_to_info(started),
        messages=tuple(_to_message(message) for message in page),
        next_before=page[0].seq if len(messages) > len(page) else None,
    )


def check_session_owner(principal: Principal, session_id: str, started: SessionStarted) -> None:
    """A foreign journal is indistinguishable from a missing one (ADR-0021 §6)."""
    if principal.sees_every_session():
        return
    owner = started.attrs.get("subject")
    if owner is None or owner != principal.subject:
        raise SessionNotFound(f"session {session_id!r} not found")


def _visible(principal: Principal, entries: list[SessionStarted]) -> list[SessionStarted]:
    if principal.sees_every_session():
        return entries
    return [entry for entry in entries if entry.attrs.get("subject") == principal.subject]


def _check_limit(limit: int) -> None:
    if not 1 <= limit <= MAX_PAGE_SIZE:
        raise ConfigError(f"limit must be 1..{MAX_PAGE_SIZE}")


def _to_info(entry: SessionStarted) -> SessionInfo:
    return SessionInfo(
        session_id=entry.session_id,
        title=entry.title,
        namespace=entry.namespace,
        pipeline_hash=entry.pipeline_hash,
        model=entry.model,
        started_at=entry.ts,
    )


def _to_message(event: UserMessage | AssistantMessage) -> SessionMessage:
    return SessionMessage(
        seq=event.seq,
        role="user" if isinstance(event, UserMessage) else "assistant",
        text=event.text,
        ts=event.ts,
        citations=event.citations if isinstance(event, AssistantMessage) else (),
    )


__all__ = [
    "DEFAULT_PAGE_SIZE",
    "DEFAULT_SESSIONS_ROOT",
    "MAX_PAGE_SIZE",
    "ChatService",
    "SessionDetail",
    "SessionInfo",
    "SessionMessage",
    "SessionNotFound",
    "SessionPage",
    "check_session_owner",
    "list_session_page",
    "list_sessions",
    "read_session",
]
