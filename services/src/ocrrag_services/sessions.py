"""Chat use case: one pipeline plus the append-only session journal.

The journal is application data, not a port (ADR-0009): history goes into
`AnswerOptions.history`, the core stays stateless. Services own the orchestration so
every app gets the same ordering, identity checks and history window.

A dialogue outlives a pipeline revision (ADR-0026), so the journal reads and writes live
in `journal.py` and work without a pipeline at all; this module adds the one operation
that needs one - asking.
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from pathlib import Path
from typing import TYPE_CHECKING, Self

import anyio
from ocrrag_core import (
    Answer,
    AnswerCompleted,
    ConfigError,
    OcrRagError,
    ProgressEvent,
    ProgressSink,
    Registry,
    StoreFilter,
    StoreUnavailable,
)
from ocrrag_session_jsonl import (
    AssistantMessage,
    SessionCorrupt,
    SessionExists,
    SessionNotFound,
    SessionStarted,
    SessionStore,
    UserMessage,
)

from .feedback import (
    FeedbackContext,
    FeedbackPage,
    FeedbackRecord,
    FeedbackRequest,
    feedback_context,
)
from .journal import (
    DEFAULT_SESSIONS_ROOT,
    TITLE_CHARS,
    SessionDetail,
    SessionInfo,
    SessionPage,
    check_session_owner,
    default_journal,
    delete_in,
    list_in,
    list_sessions,
    page_in,
    page_sessions,
    read_in,
    rename_in,
)
from .naming import name_journal_citations
from .policy import DEFAULT_PAGE_SIZE, MAX_PAGE_SIZE, MAX_SEARCH_K
from .principal import Principal
from .quality_tickets import QualityTicketService, maybe_escalate_ticket
from .service import PipelineService
from .turn_endings import TurnReplay, last_ending, settle_turn, turn_replay
from .turn_steps import TurnSteps
from .use_cases.checks import _check_range, check_filter, check_query, check_window

if TYPE_CHECKING:
    from .feedback_pg import PgFeedbackStore


CANCELLED = "Cancelled"


class ChatService:
    """One pipeline and one injected journal; a session is the unit of continuity.

    `pipeline` is optional on purpose: listing, reading, renaming and deleting a dialogue
    never touch it, and a terminal must be able to inspect history on a machine where the
    spec cannot be built. Asking raises `ConfigError` instead of a `NoneType` traceback.
    """

    def __init__(
        self,
        pipeline: PipelineService | None,
        log: SessionStore,
        *,
        history_limit: int = 10,
        quality_tickets: QualityTicketService | None = None,
    ) -> None:
        self._pipeline = pipeline
        self._log = log
        self._history_limit = history_limit
        self._quality_tickets = quality_tickets

    @property
    def quality_tickets(self) -> QualityTicketService | None:
        return self._quality_tickets

    @classmethod
    async def open(
        cls,
        spec_path: str | Path,
        *,
        sessions_root: str | Path = DEFAULT_SESSIONS_ROOT,
        log: SessionStore | None = None,
        registry: Registry | None = None,
        history_limit: int = 10,
        quality_tickets: QualityTicketService | None = None,
    ) -> Self:
        pipeline = await PipelineService.open(spec_path, registry=registry)
        effective_log = log or default_journal(sessions_root)
        tickets = quality_tickets or QualityTicketService(
            Path(sessions_root) / "_quality_tickets",
            log=effective_log,
        )
        return cls(
            pipeline,
            effective_log,
            history_limit=history_limit,
            quality_tickets=tickets,
        )

    @classmethod
    def journal(cls, sessions_root: str | Path = DEFAULT_SESSIONS_ROOT) -> Self:
        """A pipeline-less view of a journal root: history is not a pipeline revision."""
        return cls(None, default_journal(sessions_root))

    @classmethod
    def attach(
        cls,
        pipeline: PipelineService,
        sessions_root: str | Path = DEFAULT_SESSIONS_ROOT,
        *,
        log: SessionStore | None = None,
        history_limit: int = 10,
        quality_tickets: QualityTicketService | None = None,
    ) -> Self:
        """Build the chat use case on an already opened service, e.g. shared by HTTP routes.

        `log` replaces the filesystem default: an app that keeps sessions elsewhere injects it.
        """
        effective_log = log or default_journal(sessions_root)
        tickets = quality_tickets or QualityTicketService(
            Path(sessions_root) / "_quality_tickets",
            log=effective_log,
        )
        return cls(
            pipeline,
            effective_log,
            history_limit=history_limit,
            quality_tickets=tickets,
        )

    async def __aenter__(self) -> Self:
        return self

    async def __aexit__(self, *exc_info: object) -> None:
        await self.aclose()

    @property
    def namespace(self) -> str:
        return self._pipeline_required().namespace

    @property
    def pipeline_hash(self) -> str:
        return self._pipeline_required().pipeline_hash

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
        on_recorded: Callable[[int, int], None] | None = None,
        on_question: Callable[[int], Awaitable[None]] | None = None,
    ) -> Answer:
        """Read history, journal the question, ask, journal the answer.

        The question is journaled even if the answerer fails: a turn happened. Retrying
        is a new turn, and `seq` stays monotonic without guesswork. `progress` observes
        the turn live; the journal is written from the same events after it ends, so a
        streamed and a blocking question leave the same file. `on_question` hears the
        question sequence before the model is called, so a worker can record which turn
        it is running and close it after a restart instead of asking it twice.
        """
        pipeline = self._pipeline_required()
        principal.require("ask")
        # Validate before the journal: a rejected query must not leave a session with a
        # question that was never answered.
        check_query(query)
        check_filter(flt)
        check_window(k, candidates)
        if max_per_document is not None:
            _check_range("max_per_document", max_per_document, 1, MAX_SEARCH_K)
        # Opening the dialogue and journaling the question are one step for a reader: a
        # cancellation between them would leave a session header with no messages, and a
        # list that opens onto an empty dialogue. Shielded writes are short - no model
        # call lives here - so the stop a person pressed still lands at the next await.
        with anyio.CancelScope(shield=True):
            started = await self._ensure_session(
                principal, session_id, title or query.strip()[:TITLE_CHARS]
            )
            self._check_owner(session_id, started, principal)
            self._check_identity(session_id, started, pipeline)
            history = await self._log.history(session_id, limit=self._history_limit)
            question = await self._log.append(session_id, UserMessage(text=query))
            if on_question is not None:
                # The caller's own write is part of the same opening step: a process that
                # dies after this point must know which question it owed an ending to.
                await on_question(question.seq)
        steps = TurnSteps(self._log, session_id)

        def report(event: ProgressEvent) -> None:
            # Steps go to the journal as they happen: a follower on another node has no
            # watch to join, and the journal is the only edge both processes share.
            steps.report(event)
            if isinstance(event, AnswerCompleted):
                return
            if progress is not None:
                progress(event)

        async def turn() -> Answer:
            return await pipeline.ask(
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

        try:
            # The writer runs beside the model, so a step lands while the turn is still
            # going, and is done before the turn's own records - the order a reader pairs
            # them by.
            answer = await steps.run(turn)
        except anyio.get_cancelled_exc_class():
            # A stopped turn is a turn: the question is already in an append-only journal,
            # and a reader has to see that it ended without an answer instead of finding a
            # question that waits forever.
            await self.close_turn(session_id, question.seq, CANCELLED)
            raise
        except OcrRagError as exc:
            await self.close_turn(session_id, question.seq, type(exc).__name__)
            raise
        try:
            await steps.finish()
            answer = await maybe_escalate_ticket(
                self._quality_tickets, principal, session_id, query, history, answer
            )
            recorded = await self._log.append(
                session_id,
                AssistantMessage(
                    text=answer.text,
                    citations=answer.citations,
                    body=answer.body,
                    # A completed answer must keep the identity of its own question even
                    # when concurrent turns interleave in this append-only journal. Store
                    # it in the existing attrs envelope so old readers stay compatible.
                    attrs={**answer.attrs, "ocrrag.question_seq": str(question.seq)},
                    grounding=answer.grounding,
                    refused=answer.refused,
                    escalation=answer.escalation,
                ),
            )
        except OcrRagError as exc:
            # The answer could not be written even though it exists. The turn is over
            # anyway: a question whose ending is missing waits forever on every reload.
            await self.close_turn(session_id, question.seq, type(exc).__name__)
            raise
        if on_recorded is not None:
            on_recorded(question.seq, recorded.seq)
        if progress is not None:
            progress(AnswerCompleted(answer=answer))
        return answer

    async def replay_turn(
        self, principal: Principal, session_id: str, question_seq: int, after: int = 0
    ) -> TurnReplay:
        """What one turn already wrote, for a follower that has no watch to join.

        A read, not a new turn: `ask` is the scope, and the journal is the dialogue the
        caller is already allowed to see. `after` resumes where the previous poll stopped.
        """
        principal.require("ask")
        return await turn_replay(self._log, session_id, question_seq, after)

    async def aclose(self) -> None:
        if self._pipeline is not None:
            await self._pipeline.aclose()

    async def feedback_context(
        self, principal: Principal, session_id: str, answer_seq: int
    ) -> FeedbackContext:
        """Read the owner's selected turn; this does not submit or store feedback."""
        return await feedback_context(principal, self._log, session_id, answer_seq)

    def _feedback_store(self) -> PgFeedbackStore:
        from ocrrag_session_pg import PgSessionLog

        from .feedback_pg import PgFeedbackStore

        if not isinstance(self._log, PgSessionLog):
            raise StoreUnavailable("feedback requires the PostgreSQL session backend")
        return PgFeedbackStore(self._log)

    def feedback_available(self) -> bool:
        from ocrrag_session_pg import PgSessionLog

        return isinstance(self._log, PgSessionLog)

    async def submit_feedback(
        self, principal: Principal, session_id: str, answer_seq: int, data: FeedbackRequest
    ) -> FeedbackRecord:
        principal.require("ask")
        return await self._feedback_store().submit(principal, session_id, answer_seq, data)

    async def list_feedback(
        self, principal: Principal, *, limit: int, before: int | None
    ) -> FeedbackPage:
        principal.require("feedback:read")
        return await self._feedback_store().list(principal, limit=limit, before=before)

    async def list_sessions(self, principal: Principal) -> tuple[SessionInfo, ...]:
        """Every visible session, newest first, header only."""
        return await list_in(principal, self._log)

    async def list_session_page(
        self,
        principal: Principal,
        *,
        limit: int = DEFAULT_PAGE_SIZE,
        before: str | None = None,
        q: str | None = None,
    ) -> SessionPage:
        """One page of visible sessions, newest first; see `journal.page_in`."""
        return await page_in(principal, self._log, limit=limit, before=before, q=q)

    async def read_session(
        self,
        principal: Principal,
        session_id: str,
        *,
        limit: int = DEFAULT_PAGE_SIZE,
        before: int | None = None,
    ) -> SessionDetail:
        """Read one dialogue, oldest message first, without requiring the current pipeline.

        The names of the cited documents are read from the corpus on the way out: a record
        written before citations carried a name would otherwise reach the screen as a
        dialogue whose every source is unavailable, including the ones still in the index.
        Without a pipeline there is nothing to ask, and the record is returned as stored.
        """
        detail = await read_in(principal, self._log, session_id, limit=limit, before=before)
        if self._pipeline is None or not detail.messages:
            return detail
        messages = await name_journal_citations(self._pipeline, detail.messages)
        return detail.model_copy(update={"messages": messages})

    async def rename_session(
        self,
        principal: Principal,
        session_id: str,
        title: str,
    ) -> SessionInfo:
        """Give a dialogue a name a person chose; the header in the file never changes."""
        return await rename_in(principal, self._log, session_id, title)

    async def delete_session(self, principal: Principal, session_id: str) -> None:
        """Remove one dialogue. The check comes first, so a foreign id is a 404, not a delete."""
        await delete_in(principal, self._log, session_id)

    async def _ensure_session(
        self, principal: Principal, session_id: str, title: str
    ) -> SessionStarted:
        try:
            return await self._read_started(session_id)
        except SessionNotFound:
            try:
                return await self._log.start(
                    session_id,
                    namespace=self.namespace,
                    pipeline_hash=self.pipeline_hash,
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

    async def check_session(self, principal: Principal, session_id: str) -> None:
        """Refuse a turn before its response starts, without creating the dialogue.

        The streaming route has to answer `400`/`404` before the first byte, but a preflight
        that *created* the session would leave an empty dialogue behind every caller that
        aborts before its first question reaches the journal. A new id therefore has
        nothing to check: ownership and index identity only exist once a header does.
        """
        pipeline = self._pipeline_required()
        principal.require("ask")
        try:
            started = await self._read_started(session_id)
        except SessionNotFound:
            return
        self._check_owner(session_id, started, principal)
        self._check_identity(session_id, started, pipeline)

    async def close_turn(self, session_id: str, question_seq: int, code: str) -> bool:
        """Record that a turn ended without an answer, at most once.

        Idempotent because the same ending can be reached by two paths that do not see each
        other: the worker that lost its answer, and a restarted process closing what the
        previous one owed. Returns whether this call wrote the ending.
        """
        return await settle_turn(self._log, session_id, question_seq, code)

    async def last_ending(self, principal: Principal, session_id: str) -> AssistantMessage | None:
        """The last ending in a dialogue: the answer, or the reason it is missing.

        A follower of a queued turn reports what the journal says rather than what the
        model streamed, so a live answer and a reloaded one cannot disagree. `ask` is the
        scope: this is the same dialogue the caller just asked in, not a history read.
        """
        principal.require("ask")
        started = await self._read_started(session_id)
        self._check_owner(session_id, started, principal)
        return await last_ending(self._log, session_id)

    def _check_identity(
        self, session_id: str, started: SessionStarted, pipeline: PipelineService
    ) -> None:
        """A session belongs to an index, not to a pipeline revision.

        Swapping the answerer or the reranker keeps the same corpus and the same stored
        chunks, so the conversation can continue. A different namespace means different
        evidence, and continuing would silently answer from another index.
        """
        if started.namespace == pipeline.namespace:
            return
        raise ConfigError(
            f"session {session_id!r} belongs to {started.namespace}, "
            f"pipeline is {pipeline.namespace}"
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

    def _pipeline_required(self) -> PipelineService:
        if self._pipeline is None:
            raise ConfigError("this journal has no pipeline: open a spec to ask questions")
        return self._pipeline


__all__ = [
    "DEFAULT_PAGE_SIZE",
    "DEFAULT_SESSIONS_ROOT",
    "MAX_PAGE_SIZE",
    "TITLE_CHARS",
    "ChatService",
    "SessionDetail",
    "SessionInfo",
    "SessionPage",
    "check_session_owner",
    "list_in",
    "list_sessions",
    "page_in",
    "page_sessions",
]
