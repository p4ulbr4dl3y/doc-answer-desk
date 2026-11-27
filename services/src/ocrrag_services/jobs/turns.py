"""One queued question: the job ledger in front of the dialogue journal.

An answer is not a document. The pipeline composes it while a person watches, and the only
durable trace of it is the dialogue journal — the job therefore owns *when* a question is
asked and *whether* it is still owed an answer, while `ChatService.ask` owns the asking and
the turn-closing rules. A closed tab, a reload or a restart can no longer throw the work
away, and the same dialogue read on another device shows it running (ADR-0117).

`TurnWatch` is the live edge, not the record: whoever is looking right now gets the events
as they happen; a follower that arrives late reads the journal for the steps that already
landed and this for the rest.
"""

from __future__ import annotations

import logging
import secrets
from collections.abc import AsyncIterator, Sequence
from contextlib import asynccontextmanager
from typing import TYPE_CHECKING

import anyio
from anyio.streams.memory import MemoryObjectReceiveStream, MemoryObjectSendStream
from ocrrag_core import (
    AnswerCompleted,
    AnswerDelta,
    ConfigError,
    ProgressEvent,
    StoreFilter,
    TransientError,
)

from ..journal import TITLE_CHARS
from ..policy import MAX_FILTER_DOCUMENTS  # noqa: F401 - re-exported for callers of turns
from ..principal import Principal
from ..use_cases.checks import check_filter, check_query, check_window
from .model import (
    MAX_TURN_JOBS,
    AskTurn,
    Job,
    JobDomain,
    JobErrorCode,
    JobState,
    JobUnit,
    TurnRunning,
    UnitState,
    _refresh_progress,
)
from .store import JobLedger, unsettled_turn

if TYPE_CHECKING:
    from ..sessions import ChatService
    from .registry import JobRegistry

log = logging.getLogger(__name__)

# A follower that cannot keep up loses frames, never the answer: the journal is the record.
WATCH_BUFFER = 256
# What a follower that arrives late is told about the part it missed. Steps are few and
# named by id, so they are kept whole; text is a preview that the journal's answer replaces,
# so a long one is cut at the head rather than kept twice: the preview has to meet the live
# edge, and the part that no longer fits is the oldest, not the newest.
MAX_REPLAY_STEPS = 64
MAX_REPLAY_CHARS = 4000
# Turns get their own headroom on top of the ingest budget: a long ingest must not silence
# the chat, and a person waiting for an answer is waiting for one thing, not for the index.
MAX_PENDING_TURNS = 16
# A question that ended without an answer says so in its own words, not in the error of
# whichever layer noticed the loss last.
CANCELLED = "Cancelled"
INTERRUPTED = "Interrupted"


class TurnWatch:
    """The events of one turn, fanned out to whoever is looking at it right now.

    A follower is not always the caller who asked: a reload joins a turn that has been
    running for half a minute, and the stages it missed are the only answer to "what is it
    doing". The watch therefore remembers the steps and the text so far, and a joiner is
    handed that before the live edge — otherwise a reloaded screen says «Ищу в документах»
    while the model is already writing.
    """

    def __init__(self) -> None:
        self._subscribers: set[MemoryObjectSendStream[ProgressEvent]] = set()
        self._finished = False
        self._steps: list[ProgressEvent] = []
        self._text: list[str] = []
        self._chars = 0

    def join(
        self,
    ) -> tuple[Sequence[ProgressEvent], str, MemoryObjectReceiveStream[ProgressEvent]]:
        """Join in one step: what was missed, and the live edge after it.

        Snapshot and subscription happen without an await between them, so no event falls
        into the seam and none is delivered twice.
        """
        send, receive = anyio.create_memory_object_stream[ProgressEvent](WATCH_BUFFER)
        replay: tuple[Sequence[ProgressEvent], str] = tuple(self._steps), "".join(self._text)
        if self._finished:
            send.close()
            return replay[0], replay[1], receive
        self._subscribers.add(send)
        return replay[0], replay[1], receive

    def subscribe(self) -> MemoryObjectReceiveStream[ProgressEvent]:
        """Join the live edge only: a caller that does not need the part it missed."""
        return self.join()[2]

    @property
    def finished(self) -> bool:
        """Whether the turn itself is over here, as opposed to this follower being gone."""
        return self._finished

    def publish(self, event: ProgressEvent) -> None:
        self._remember(event)
        for send in tuple(self._subscribers):
            try:
                send.send_nowait(event)
            except (anyio.WouldBlock, anyio.ClosedResourceError, anyio.BrokenResourceError):
                # Slow or gone: stop feeding this one instead of failing the turn. The
                # stream is closed, not abandoned: a follower that is dropped must be able
                # to tell "my frames ended" from "the turn ended", and wait on the ledger
                # for the answer the journal already holds.
                self._subscribers.discard(send)
                send.close()

    def _remember(self, event: ProgressEvent) -> None:
        """Keep the part of the turn a late follower cannot get from anywhere else."""
        if isinstance(event, AnswerCompleted):
            # The answer is journaled, so it is the last thing a follower needs replayed.
            return
        if isinstance(event, AnswerDelta):
            self._text.append(event.text)
            self._chars += len(event.text)
            self._trim()
            return
        if len(self._steps) < MAX_REPLAY_STEPS:
            self._steps.append(event)

    def _trim(self) -> None:
        """Cut the text at the head, so the preview ends where the live edge begins.

        Cutting the newest text instead leaves a reloaded screen with the start of the
        answer, then the current tail, and a hole in the middle: two sentences that were
        never next to each other, and a jump when the answer frame replaces them.
        """
        while self._chars > MAX_REPLAY_CHARS and len(self._text) > 1:
            self._chars -= len(self._text.pop(0))
        if self._chars > MAX_REPLAY_CHARS:
            self._text[0] = self._text[0][self._chars - MAX_REPLAY_CHARS :]
            self._chars = MAX_REPLAY_CHARS

    def finish(self) -> None:
        """The turn is over; every follower's stream ends after the frames it holds."""
        if self._finished:
            return
        self._finished = True
        for send in tuple(self._subscribers):
            send.close()
        self._subscribers.clear()


async def run_turn(registry: JobRegistry, job: Job) -> None:
    """Ask the queued question and mark the unit done once the answer is in the journal.

    The turn is one unit because everything the registry already does — admission, cancel,
    progress, terminal state — is per unit and this work cannot be split. Errors travel as
    they are: `ChatService.ask` has already closed the journal turn with the reason, and
    the registry turns the exception into the job's own `failed` state.
    """
    turn = job.turn
    if turn is None:  # pragma: no cover - the registry dispatches on the same field
        raise RuntimeError("run_turn called for a job without a turn")
    chat = registry.chat
    unit = job.units[0]
    job.stage = "reading history"

    async def question(seq: int) -> None:
        # Recorded before the model call: a process that dies after this owes the journal
        # an ending, and the next one closes it instead of asking the same thing twice.
        job.turn_question_seq = seq
        job.stage = "asking"
        await registry.journal(job)

    def progress(event: ProgressEvent) -> None:
        # Looked up per event, not once: a follower may attach after the turn started, and
        # a turn nobody watches publishes to nobody.
        live = registry.watch(job.id)
        if live is not None:
            live.publish(event)

    flt = StoreFilter(document_ids=turn.document_ids) if turn.document_ids else None

    try:
        await chat.ask(
            job.principal,
            turn.session_id,
            turn.query,
            k=turn.k,
            candidates=turn.candidates,
            max_per_document=turn.max_per_document,
            flt=flt,
            escalate=turn.escalation,
            progress=progress,
            on_question=question,
        )
    except BaseException:
        # The use case closes the journal turn with the reason it failed, but it can also
        # fail while writing that very ending. Inferring "closed" from a recorded question
        # would then leave a turn that waits forever, because the orphan pass trusts this
        # flag. Leaving it false costs one idempotent `close_turn` at the next startup.
        raise
    finally:
        live = registry.watch(job.id)
        if live is not None:
            live.finish()

    unit.state = UnitState.done
    unit.error = None
    unit.error_code = JobErrorCode.none
    job.stage = ""
    job.turn_closed = True


class TurnQueue:
    """The turn half of the registry: one question in a dialogue, one at a time.

    A dialogue turn is a job like any other — same ledger, same admission, same cancel —
    and the only thing it adds is the dialogue it writes into. These members live here
    because they answer one question ("is this dialogue still waiting, and for what?"),
    while the registry answers a different one ("which work runs next?").
    """

    _chat: ChatService | None
    _jobs: dict[str, Job]
    _ledger: JobLedger
    _leases: bool
    _turn_lock: anyio.Lock
    _watches: dict[str, TurnWatch]
    _inline: set[tuple[str, str]]

    async def submit_turn(
        self,
        principal: Principal,
        *,
        session_id: str,
        query: str,
        k: int | None = None,
        candidates: int | None = None,
        max_per_document: int | None = None,
        document_ids: Sequence[str] = (),
        escalate: bool = False,
    ) -> Job:
        """Queue one question; the answer lands in the dialogue journal, not in a request.

        Validation happens here, before anything is written: a query that the use case
        would refuse must not leave a question in the journal that nothing will answer.
        One turn per dialogue at a time — an answer that overtakes its own question, or
        two answers to one question, read badly in an append-only journal.
        """
        principal.require("ask")
        check_query(query)
        check_window(k, candidates)
        flt = StoreFilter(document_ids=tuple(document_ids)) if document_ids else None
        check_filter(flt)
        if self._chat is None:
            raise ConfigError("this queue has no chat service: it cannot run turns")
        async with self._turn_lock:
            if self._streaming_inline(principal, session_id):
                raise TurnRunning(f"session {session_id!r} already has a turn in flight")
            active = await self.turn_for_session(principal, session_id)
            if active is not None:
                raise TurnRunning(f"session {session_id!r} already has a turn in flight")
            job = Job(
                id=secrets.token_hex(6),
                principal=principal,
                turn=AskTurn(
                    session_id=session_id,
                    query=query,
                    k=k,
                    candidates=candidates,
                    max_per_document=max_per_document,
                    escalation=escalate,
                    document_ids=tuple(document_ids),
                ),
                units=[JobUnit(key=session_id, label=query.strip()[:TITLE_CHARS])],
            )
            _refresh_progress(job)
            await self._admit(job, turn=True)
        return job

    @asynccontextmanager
    async def inline_turn(self, principal: Principal, session_id: str) -> AsyncIterator[None]:
        """Take the dialogue for an answer that is returned inside the request.

        `POST /ask` waits for its answer instead of queueing it, so it leaves no row the
        ledger could refuse a second turn on. It is still the same rule — one question per
        dialogue — as far as this process can see, and claiming it under the same lock as
        `submit_turn` is what makes the rule hold: whoever asks second, whichever
        transport, is refused. A second replica cannot see this claim; a buffered answer
        that has to be cancellable from another node is a queued turn, and the caller
        picks it by using `POST /ask/stream`.
        """
        key = (principal.subject, session_id)
        async with self._turn_lock:
            if self._streaming_inline(principal, session_id) or (
                await self.turn_for_session(principal, session_id) is not None
            ):
                raise TurnRunning(f"session {session_id!r} already has a turn in flight")
            self._inline.add(key)
        try:
            yield
        finally:
            self._inline.discard(key)

    def _streaming_inline(self, principal: Principal, session_id: str) -> bool:
        """Is a buffered turn of this dialogue answering in this process right now?"""
        return any(
            session == session_id
            and (principal.sees_every_session() or subject == principal.subject)
            for subject, session in self._inline
        )

    async def turn_for_session(self, principal: Principal, session_id: str) -> Job | None:
        """The turn this dialogue is still waiting for, if any.

        Deliberately not behind `ingest`: a caller who may talk to a dialogue may also ask
        whether it is thinking. Ownership is the same rule as everywhere else — a token
        without `sees_every_session` only sees turns it submitted.
        """
        if self._leases:
            subject = None if principal.sees_every_session() else principal.subject
            jobs = await self._ledger.list_for(subject, MAX_TURN_JOBS, domain=JobDomain.turn)
        else:
            jobs = tuple(self._jobs.values())
        active = [
            job
            for job in jobs
            if job.turn is not None
            and job.turn.session_id == session_id
            and (principal.sees_every_session() or job.subject == principal.subject)
            and job.state in (JobState.queued, JobState.running)
        ]
        if not active:
            return None
        return max(active, key=lambda job: (job.created_at, job.id))

    def watch(self, job_id: str) -> TurnWatch | None:
        """The live edge of a turn running in this process; `None` if it runs elsewhere."""
        return self._watches.get(job_id)

    def open_watch(self, job_id: str) -> TurnWatch:
        """Join a turn without waiting for a submit: a claimed turn has no follower yet."""
        return self._watches.setdefault(job_id, TurnWatch())

    @property
    def chat(self) -> ChatService:
        """The journal writer for turns; a node without one cannot run them."""
        if self._chat is None:
            raise ConfigError("this queue has no chat service: open it with `chat=`")
        return self._chat

    async def cancel_turn(self, principal: Principal, session_id: str) -> Job | None:
        """Stop the turn a dialogue is waiting for; `None` means nothing is waiting.

        A turn is stopped by whoever may ask in its dialogue, not by the `ingest` holder:
        the person watching the answer is the one who decides it is not wanted, and asking
        them for a document-queue scope would be a different permission.
        """
        principal.require("ask")
        job = await self.turn_for_session(principal, session_id)
        if job is None:
            return None
        return await self._stop(job)

    async def _admit(self, job: Job, *, turn: bool = False) -> None:  # pragma: no cover
        """Admission is the registry's path; a turn asks for its own headroom."""
        raise NotImplementedError

    async def _stop(self, job: Job) -> Job:  # pragma: no cover - the registry stops jobs
        """Stopping one job is the registry's path; a turn uses it and adds nothing."""
        raise NotImplementedError

    async def _close_orphan_turns(self) -> None:
        """A turn whose answer died with the process is closed, never asked again.

        The question is already in an append-only journal, so the only honest endings left
        are "the answer is there" and "it is not coming". `close_turn` is idempotent: a
        turn that failed on its own already wrote that ending, and this pass skips it.

        In Postgres mode the list comes from the ledger's own query, not from the newest
        `MAX_JOBS` rows: a question asked a hundred ingests ago is exactly the one that is
        still owed an answer, and a history window would hide it forever. Called by the
        startup restore and by every sweep window — a turn the cluster sweeper gave up is
        closed by whichever replica has a `ChatService`.
        """
        if self._chat is None:
            return
        jobs = await self._ledger.unsettled_turns() if self._leases else self._jobs.values()
        for job in jobs:
            turn = job.turn
            if turn is None or not unsettled_turn(job):
                continue
            code = CANCELLED if job.state is JobState.cancelled else INTERRUPTED
            await self._chat.close_turn(turn.session_id, job.turn_question_seq, code)
            job.turn_closed = True
            try:
                await self._ledger.save(job)
            except TransientError as exc:
                log.exception("cannot record the end of turn %s: %s", job.id, exc)


__all__ = [
    "MAX_PENDING_TURNS",
    "MAX_REPLAY_CHARS",
    "WATCH_BUFFER",
    "TurnQueue",
    "TurnWatch",
    "run_turn",
]
