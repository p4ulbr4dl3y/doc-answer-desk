"""Chat use case: one pipeline plus the append-only session journal.

The journal is application data, not a port (ADR-0009): history goes into
`AnswerOptions.history`, the core stays stateless. Services own the orchestration so
every app gets the same ordering, identity checks and history window.
"""

from __future__ import annotations

import json
from collections.abc import Sequence
from pathlib import Path
from typing import Literal, Self

from ocrrag_core import (
    Answer,
    Citation,
    ConfigError,
    HitsFound,
    ProgressEvent,
    ProgressSink,
    Registry,
    StoreFilter,
)
from ocrrag_session_jsonl import (
    AssistantMessage,
    Event,
    HitRef,
    SessionCorrupt,
    SessionExists,
    SessionLog,
    SessionNotFound,
    SessionRenamed,
    SessionStarted,
    SessionStore,
    ToolCallEvent,
    ToolResultEvent,
    UserMessage,
    effective_title,
)

from .models import ServiceModel
from .policy import (
    DEFAULT_PAGE_SIZE,
    MAX_CORPUS_QUERY_CHARS,
    MAX_PAGE_SIZE,
    MAX_SEARCH_K,
)
from .principal import Principal
from .service import PipelineService
from .use_cases.checks import _check_range, check_filter, check_query, check_window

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


class AgentStepView(ServiceModel):
    """One recorded move of the answerer: what it searched and how much came back.

    A view rather than the core `AgentStep`: the journal stores tool calls and results,
    and a reader rebuilds the reader-facing shape instead of replaying a wire type from
    another layer. `hits` is a count; fragments live in their own journal events.
    """

    step: int
    kind: str = "tool_search"
    query: str = ""
    hits: int = 0


class SessionMessage(ServiceModel):
    """One dialogue message as the API publishes it.

    Assistant messages carry the steps their turn took, rebuilt from the tool events
    that precede them, so a reloaded screen can still show how the answer was found.
    """

    seq: int
    role: Literal["user", "assistant"]
    text: str
    ts: str
    citations: tuple[Citation, ...] = ()
    steps: tuple[AgentStepView, ...] = ()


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


# Every session read and write goes through the injected `SessionStore`; only the
# `open`/`attach` factories and the CLI `list_sessions` shim know about a filesystem root.
class ChatService:
    """One pipeline and one injected journal; a session is the unit of continuity."""

    def __init__(
        self,
        pipeline: PipelineService,
        log: SessionStore,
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
        log: SessionStore | None = None,
        registry: Registry | None = None,
        history_limit: int = 10,
    ) -> Self:
        pipeline = await PipelineService.open(spec_path, registry=registry)
        return cls(pipeline, log or SessionLog(sessions_root), history_limit=history_limit)

    @classmethod
    def attach(
        cls,
        pipeline: PipelineService,
        sessions_root: str | Path = DEFAULT_SESSIONS_ROOT,
        *,
        log: SessionStore | None = None,
        history_limit: int = 10,
    ) -> Self:
        """Build the chat use case on an already opened service, e.g. shared by HTTP routes.

        `log` replaces the filesystem default: an app that keeps sessions elsewhere injects it.
        """
        return cls(pipeline, log or SessionLog(sessions_root), history_limit=history_limit)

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
        escalate: bool = False,
        progress: ProgressSink | None = None,
    ) -> Answer:
        """Read history, journal the question, ask, journal the answer.

        The question is journaled even if the answerer fails: a turn happened. Retrying
        is a new turn, and `seq` stays monotonic without guesswork. `progress` observes
        the turn live; the journal is written from the same events after it ends, so a
        streamed and a blocking question leave the same file.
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
        events: list[ProgressEvent] = []

        def report(event: ProgressEvent) -> None:
            events.append(event)
            if progress is not None:
                progress(event)

        answer = await self._pipeline.ask(
            principal,
            query,
            k=k,
            candidates=candidates,
            max_per_document=max_per_document,
            flt=flt,
            history=history,
            escalate=escalate,
            progress=report,
        )
        await self._journal_steps(session_id, events)
        await self._log.append(
            session_id,
            AssistantMessage(text=answer.text, citations=answer.citations, attrs=answer.attrs),
        )
        return answer

    async def _journal_steps(self, session_id: str, events: Sequence[ProgressEvent]) -> None:
        """Write a tool call and its result for every search the answerer reported.

        The journal is append-only, so one step is two events with a shared `call_id`;
        a reader pairs them in order. A search that found nothing is recorded too -
        "looked and found nothing" is part of how the answer was reached.
        """
        for event in events:
            if not isinstance(event, HitsFound):
                continue
            call_id = f"step-{event.step}"
            await self._log.append(
                session_id,
                ToolCallEvent(
                    call_id=call_id,
                    name=event.kind,
                    arguments=json.dumps(
                        {"query": event.query, "step": event.step}, ensure_ascii=False
                    ),
                ),
            )
            await self._log.append(
                session_id,
                ToolResultEvent(
                    call_id=call_id,
                    hits=tuple(
                        HitRef(chunk_id=fragment.chunk_id, document_id=fragment.document_id)
                        for fragment in event.hits
                    ),
                ),
            )

    async def aclose(self) -> None:
        await self._pipeline.aclose()

    async def list_sessions(self, principal: Principal) -> tuple[SessionInfo, ...]:
        """Every visible session, newest first, header only.

        Unbounded on purpose: this is the CLI view; HTTP pages through `list_session_page`.
        A token principal sees only its own sessions, never another client's dialogues.
        """
        principal.require("sessions:read")
        entries = _visible(principal, await self._log.list_sessions())
        return tuple(_to_info(entry) for entry in entries)

    async def list_session_page(
        self,
        principal: Principal,
        *,
        limit: int = DEFAULT_PAGE_SIZE,
        before: str | None = None,
        q: str | None = None,
    ) -> SessionPage:
        """One page of visible sessions, newest first.

        `before` is the `session_id` of the last item of the previous page: keyset, not offset,
        so a session started between two requests cannot shift an item across a page boundary.

        `q` filters by the name the list prints — the header, a rename, or the first question —
        and is applied **before** the cursor, so the page and the search describe one set. A
        client-side filter over the first loaded page would lie about the rest of the history.
        """
        principal.require("sessions:read")
        _check_limit(limit)
        if q is not None and len(q) > MAX_CORPUS_QUERY_CHARS:
            raise ConfigError(f"q must be at most {MAX_CORPUS_QUERY_CHARS} characters")
        entries = _visible(principal, await self._log.list_sessions())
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
            sessions=tuple(_to_info(entry) for entry in page),
            next_before=page[-1].session_id if len(entries) > len(page) else None,
        )

    async def read_session(
        self,
        principal: Principal,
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
        _check_limit(limit)
        events = await self._log.read(session_id)
        if not events or not isinstance(events[0], SessionStarted):
            raise SessionCorrupt(f"{session_id}: journal does not start with a session event")
        started = events[0]
        check_session_owner(principal, session_id, started)
        steps = _steps_by_answer(events)
        messages = [event for event in events if isinstance(event, UserMessage | AssistantMessage)]
        if before is not None:
            messages = [message for message in messages if message.seq < before]
        page = messages[-limit:]
        # Questions older than this page, counted on the dialogue: a page is a window onto a
        # conversation, and the window does not get to renumber what it does not hold.
        older = messages[: len(messages) - len(page)]
        return SessionDetail(
            session=_to_info(started, title=effective_title(events, started.title)),
            messages=tuple(_to_message(message, steps.get(message.seq, ())) for message in page),
            next_before=page[0].seq if len(messages) > len(page) else None,
            questions_before=sum(1 for message in older if isinstance(message, UserMessage)),
        )

    async def rename_session(
        self,
        principal: Principal,
        session_id: str,
        title: str,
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
        events = await self._log.read(session_id)
        if not events or not isinstance(events[0], SessionStarted):
            raise SessionCorrupt(f"{session_id}: journal does not start with a session event")
        started = events[0]
        check_session_owner(principal, session_id, started)
        await self._log.append(session_id, SessionRenamed(title=clean))
        return _to_info(started, title=clean)

    async def delete_session(self, principal: Principal, session_id: str) -> None:
        """Remove one dialogue. The check comes first, so a foreign id is a 404, not a delete."""
        principal.require("sessions:write")
        events = await self._log.read(session_id)
        if not events or not isinstance(events[0], SessionStarted):
            raise SessionCorrupt(f"{session_id}: journal does not start with a session event")
        check_session_owner(principal, session_id, events[0])
        await self._log.delete(session_id)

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


def _to_info(entry: SessionStarted, *, title: str | None = None) -> SessionInfo:
    return SessionInfo(
        session_id=entry.session_id,
        title=entry.title if title is None else title,
        namespace=entry.namespace,
        pipeline_hash=entry.pipeline_hash,
        model=entry.model,
        started_at=entry.ts,
    )


def _steps_by_answer(events: Sequence[Event]) -> dict[int, tuple[AgentStepView, ...]]:
    """Pair tool calls with results and attach them to the answer that follows.

    A journal is a flat event list; assigning a step to a message on read keeps the
    writer simple and makes a streamed and a blocking turn produce the same file.
    """
    calls: dict[str, ToolCallEvent] = {}
    current: list[AgentStepView] = []
    steps: dict[int, tuple[AgentStepView, ...]] = {}
    for event in events:
        if isinstance(event, ToolCallEvent):
            calls[event.call_id] = event
        elif isinstance(event, ToolResultEvent):
            call = calls.pop(event.call_id, None)
            if call is not None:
                current.append(_to_step(call, len(event.hits), len(current) + 1))
        elif isinstance(event, UserMessage):
            calls.clear()
            current = []
        elif isinstance(event, AssistantMessage):
            steps[event.seq] = tuple(current)
            calls.clear()
            current = []
    return steps


def _to_step(call: ToolCallEvent, hits: int, fallback_step: int) -> AgentStepView:
    """Arguments are the tool's own JSON; a malformed one still yields a step."""
    try:
        arguments = json.loads(call.arguments)
    except ValueError:
        arguments = {}
    if not isinstance(arguments, dict):
        arguments = {}
    query = arguments.get("query")
    step = arguments.get("step")
    return AgentStepView(
        step=step if isinstance(step, int) else fallback_step,
        kind=call.name,
        query=query if isinstance(query, str) else "",
        hits=hits,
    )


def _to_message(
    event: UserMessage | AssistantMessage,
    steps: tuple[AgentStepView, ...] = (),
) -> SessionMessage:
    return SessionMessage(
        seq=event.seq,
        role="user" if isinstance(event, UserMessage) else "assistant",
        text=event.text,
        ts=event.ts,
        citations=event.citations if isinstance(event, AssistantMessage) else (),
        steps=steps,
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
    "list_sessions",
]
