"""Answer routes: a queued turn and the stream that follows it.

A turn with a dialogue is a job, not a request: the question is made durable before the
response starts, and this module only *follows* it. Closing the tab stops the follower, a
reload attaches again, and the answer lands in the journal either way (ADR-0117). A
question without a dialogue has nowhere to be remembered, so it stays inline.
"""

from __future__ import annotations

import hashlib
import logging
from typing import Final

import anyio
from litestar import Request, get, post
from litestar.datastructures import State
from litestar.di import NamedDependency
from litestar.exceptions import NotFoundException
from litestar.params import FromQuery, JSONBody
from litestar.response import ServerSentEvent
from ocrrag_core import (
    Answer,
    AnswerCompleted,
    AnswerDelta,
    HitsFound,
    OcrRagError,
    PermanentError,
    ProgressEvent,
    ProgressSink,
    StepStarted,
    StoreFilter,
)
from ocrrag_services import (
    AssistantMessage,
    ChatService,
    Principal,
    TurnReplay,
    maybe_escalate_ticket,
    present_answer,
    present_citation,
)
from ocrrag_services.jobs import TERMINAL_STATES, Job
from ocrrag_services.use_cases.checks import check_query

from ..ask_schemas import AskRequest, AskResponse, TurnStopRequest, TurnStopResponse
from ..openapi import ASK_ERRORS, event_stream
from .common import SSE_HEADERS, _json, _stream_turn

# How often a follower on another node asks the ledger whether the turn is over, and reads
# what the turn has written since the last look. The turn is not streamed to this process, so
# live frames are not available; half a second keeps "waiting" short while the replay makes
# the wait visible, without turning one question into a poll storm.
TURN_POLL_S = 0.5

# The journal's own words for an ending, in the order a client reads them.
_ENDINGS: Final = {
    "Cancelled": "the answer was stopped",
    "Interrupted": "the answer was interrupted by a restart",
}


class TurnEnded(OcrRagError):
    """A turn the journal recorded as ended without an answer.

    The code is the journal's own word (`Cancelled`, `Interrupted`, or the error type the
    answerer raised), so a client sees the same reason after a reload it saw live.
    """

    def __init__(self, code: str, message: str = "") -> None:
        super().__init__(message or _ENDINGS.get(code, "the turn ended without an answer"))
        self.code = code


class _Frames:
    """Turn events as SSE frames; the sequences come from the journal, not the model."""

    def __init__(self, namespace: str, session: str | None) -> None:
        self.namespace = namespace
        self.session = session
        self.question_seq = 0
        self.message_seq = 0
        self.truncated = False

    def __call__(self, event: ProgressEvent) -> tuple[str, str]:
        if isinstance(event, StepStarted):
            return "step", _json({"step": event.step, "kind": event.kind, "query": event.query})
        if isinstance(event, HitsFound):
            return "hits", _json(
                {
                    "step": event.step,
                    "kind": event.kind,
                    "query": event.query,
                    "duration_ms": event.duration_ms,
                    "hits": [
                        present_citation(fragment).model_dump(mode="json")
                        for fragment in event.hits
                    ],
                }
            )
        if isinstance(event, AnswerDelta):
            return "delta", _json({"text": event.text})
        if isinstance(event, AnswerCompleted):
            answer = present_answer(event.answer)
            if self.truncated and not answer.truncated:
                answer = answer.model_copy(update={"truncated": True})
            return "answer", AskResponse(
                namespace=self.namespace,
                answer=answer,
                session=self.session,
                question_seq=self.question_seq,
                message_seq=self.message_seq,
            ).model_dump_json()
        raise PermanentError(f"unsupported progress event: {type(event).__name__}")


@post("/ask", status_code=200, responses=ASK_ERRORS)
async def ask(
    data: JSONBody[AskRequest], principal: NamedDependency[Principal], state: State
) -> AskResponse:
    """One turn, buffered: the shape a terminal and a test want.

    A dialogue still gets its ending in the journal — the use case closes a failed or
    cancelled turn — but a caller that waits for the answer has no way to lose it, so
    there is no reason to queue it. It does have to respect the queue's one rule: a
    dialogue asks one question at a time, whichever transport the second one arrives on,
    which is what `inline_turn` claims for the length of the answer.
    """
    flt = StoreFilter(document_ids=data.document_ids) if data.document_ids else None
    escalate = data.escalation == "auto"
    question_seq = message_seq = 0

    def recorded(question: int, message: int) -> None:
        nonlocal question_seq, message_seq
        question_seq, message_seq = question, message

    if data.session:
        await _check_preconditions(state.chat, principal, data.session)
        # Waiting for the answer here does not make it a different kind of turn: the
        # dialogue may already be thinking, and two answers interleaved in one journal is
        # exactly what the queued transport refuses. The claim closes both directions —
        # a queued turn submitted meanwhile is refused as well.
        async with state.jobs.inline_turn(principal, data.session):
            answer = await state.chat.ask(
                principal,
                data.session,
                data.query,
                k=data.k,
                candidates=data.candidates,
                max_per_document=data.max_per_document,
                flt=flt,
                escalate=escalate,
                on_recorded=recorded,
            )
    else:
        answer = await state.service.ask(
            principal,
            data.query,
            k=data.k,
            candidates=data.candidates,
            max_per_document=data.max_per_document,
            flt=flt,
            escalate=escalate,
        )
        answer = await maybe_escalate_ticket(
            state.chat.quality_tickets, principal, None, data.query, (), answer
        )
    return AskResponse(
        namespace=state.service.namespace,
        answer=present_answer(answer),
        session=data.session,
        question_seq=question_seq,
        message_seq=message_seq,
    )


async def _check_preconditions(chat: ChatService, principal: Principal, session: str) -> None:
    """Run the use case's own session checks before the response starts.

    `ChatService.check_session` repeats them once the generator runs, but by then a failure
    can no longer change the status code. The route calls the use case instead of copying
    the owner and namespace rules, so the two transports cannot drift - and the check
    *reads*: a preflight that created the session would leave an empty dialogue behind
    every caller that aborts before its first question is journaled.
    """
    await chat.check_session(principal, session)


@post(
    "/ask/stream",
    status_code=200,
    responses={
        **ASK_ERRORS,
        200: event_stream("one turn, as it happens (step, hits, delta, answer)"),
    },
)
async def ask_stream(
    data: JSONBody[AskRequest],
    principal: NamedDependency[Principal],
    state: State,
    request: Request,
) -> ServerSentEvent:
    """Queue the turn and follow it: the answer outlives this response.

    Everything that can refuse the question runs before the first byte: a blank query, a
    foreign session and a session from another namespace get the same `400`/`404`
    envelopes as `POST /ask`, and a dialogue that is already thinking refuses the second
    question with `409` instead of answering two at once. After that the caller is a
    viewer: a disconnect ends the stream and nothing else, and `GET /ask/stream` attaches
    to the same turn again.
    """
    principal.require("ask")
    check_query(data.query)
    frames = _Frames(state.service.namespace, data.session)
    escalate = data.escalation == "auto"

    if not data.session:
        question = data.query
        flt = StoreFilter(document_ids=data.document_ids) if data.document_ids else None

        async def inline(sink: ProgressSink) -> None:
            def forward(event: ProgressEvent) -> None:
                if isinstance(event, AnswerCompleted):
                    return
                sink(event)

            try:
                answer = await state.service.ask(
                    principal,
                    question,
                    k=data.k,
                    candidates=data.candidates,
                    max_per_document=data.max_per_document,
                    flt=flt,
                    escalate=escalate,
                    progress=forward,
                )
                answer = await maybe_escalate_ticket(
                    state.chat.quality_tickets, principal, None, question, (), answer
                )
                sink(AnswerCompleted(answer=answer))
            except OcrRagError:
                _log_failure(request)
                raise

        return ServerSentEvent(_stream_turn(inline, frames), headers=SSE_HEADERS)

    session = data.session
    await _check_preconditions(state.chat, principal, session)
    job = await state.jobs.submit_turn(
        principal,
        session_id=session,
        query=data.query,
        k=data.k,
        candidates=data.candidates,
        max_per_document=data.max_per_document,
        document_ids=tuple(data.document_ids),
        escalate=escalate,
    )

    async def follow(sink: ProgressSink) -> None:
        try:
            frames.question_seq, frames.message_seq, frames.truncated = await _follow(
                state, principal, session, job.id, sink
            )
        except OcrRagError:
            _log_failure(request)
            raise

    return ServerSentEvent(_stream_turn(follow, frames), headers=SSE_HEADERS)


@get(
    "/ask/stream",
    responses={
        **ASK_ERRORS,
        200: event_stream("the turn this dialogue is waiting for, as it happens"),
    },
)
async def attach_turn(
    principal: NamedDependency[Principal],
    state: State,
    session: FromQuery[str],
    request: Request,
) -> ServerSentEvent:
    """Follow the turn a dialogue is still waiting for, without asking again.

    A reloaded screen calls this with the dialogue id: the question is already in the
    journal and the answer is either on its way or already there. Nothing here starts
    work, so a page that opens twice cannot ask twice.
    """
    principal.require("ask")
    await _check_preconditions(state.chat, principal, session)
    job = await state.jobs.turn_for_session(principal, session)
    if job is None:
        raise NotFoundException(detail="this dialogue has no turn in flight")
    frames = _Frames(state.service.namespace, session)

    async def follow(sink: ProgressSink) -> None:
        try:
            frames.question_seq, frames.message_seq, frames.truncated = await _follow(
                state, principal, session, job.id, sink
            )
        except OcrRagError:
            _log_failure(request)
            raise

    return ServerSentEvent(_stream_turn(follow, frames), headers=SSE_HEADERS)


@post("/ask/stop", status_code=202, responses=ASK_ERRORS)
async def stop_turn(
    data: JSONBody[TurnStopRequest], principal: NamedDependency[Principal], state: State
) -> TurnStopResponse:
    """Stop the turn this dialogue is waiting for; nothing waiting is not a failure.

    A turn that already ended is left alone: the state it reached is the truth, and a
    reader who pressed stop twice should see the dialogue, not an error.
    """
    job = await state.jobs.cancel_turn(principal, data.session)
    return TurnStopResponse(cancelled=job is not None)


async def _follow(
    state: State, principal: Principal, session: str, job_id: str, sink: ProgressSink
) -> tuple[int, int, bool]:
    """Follow a queued turn to its ending, and report that ending from the journal.

    The response is a viewer: while the turn runs in this process every frame is forwarded
    as it happens; on a node where another process runs it there is no watch, so the
    follower replays what the turn has already written and keeps reading while it waits for
    the ledger. Either way the final frame is built from the journal, not from the model,
    so a live answer and a reloaded one cannot disagree.
    """
    watch = state.jobs.watch(job_id)
    if watch is not None:
        # A follower that arrives late — a reload, a second tab — is told what the stages
        # it missed were, so the screen shows the work that is already done instead of
        # starting the picture from «Ищу в документах».
        steps, text, live = watch.join()
        for event in steps:
            sink(event)
        if text:
            sink(AnswerDelta(text=text))
        async with anyio.create_task_group() as tg:

            async def drain() -> None:
                async for event in live:
                    # The model's last word is not the record: the journal write is.
                    if not isinstance(event, AnswerCompleted):
                        sink(event)
                if not watch.finished:
                    # The frames ended because this follower was too slow to keep up, not
                    # because the turn ended. The ledger is the remaining witness, and the
                    # journal already holds whatever the model said in the meantime.
                    await _await_settled(state, job_id)
                tg.cancel_scope.cancel()

            async def witness() -> None:
                # A process that dies mid-turn never closes its watch. The ledger is what
                # tells this follower the turn is over, whichever process ran it.
                await _await_settled(state, job_id)
                tg.cancel_scope.cancel()

            tg.start_soon(drain)
            tg.start_soon(witness)
    else:
        await _replay_until_settled(state, principal, session, job_id, sink)
    job = await state.jobs.get(job_id)
    question_seq = job.turn_question_seq if job is not None else 0
    ending = await state.chat.last_ending(principal, session)
    if (
        question_seq
        and ending is not None
        and ending.attrs.get("ocrrag.question_seq") == str(question_seq)
    ):
        code = ending.attrs.get("error", "")
        if code:
            raise TurnEnded(code, _turn_message(code, job))
        sink(AnswerCompleted(answer=_answer_of(ending)))
        return question_seq, ending.seq, ending.truncated
    # The turn failed before it journalled a question, or the journal lost it: report the
    # ending the ledger reached instead of inventing one.
    ending_code = _job_ending(job)
    raise TurnEnded(ending_code, _turn_message(ending_code, job))


async def _await_settled(state: State, job_id: str) -> None:
    """Wait for another node's turn; the ledger is the only thing both processes share."""
    while True:
        job = await state.jobs.get(job_id)
        if job is None or job.state in TERMINAL_STATES:
            return
        await anyio.sleep(TURN_POLL_S)


async def _replay_until_settled(
    state: State, principal: Principal, session: str, job_id: str, sink: ProgressSink
) -> None:
    """Follow a turn another node runs: replay its journal until the ledger says it ended.

    There is no `TurnWatch` here — the watch belongs to the process that runs the turn —
    so this follower has no live edge to join. The journal is the edge both processes do
    share: every step the turn has already taken is there as a tool call and its result,
    and it is sent as the same `step`/`hits` frames a live follower would have received.
    Sent in the order the records appeared, so a reader watches the work fill in instead of
    a keep-alive for half a minute; the answer frame still comes last, from the journal.
    """
    after = 0
    said = False
    while True:
        job = await state.jobs.get(job_id)
        if job is None:
            return
        replay = await _turn_replay(state, principal, session, job, after)
        for event in replay.events:
            sink(event)
        after = replay.cursor or after
        if replay.text and not said:
            # The answer is journaled, the ledger has not settled the turn yet: the text
            # goes out before the frame that ends the stream, as it does live.
            sink(AnswerDelta(text=replay.text))
            said = True
        if job.state in TERMINAL_STATES:
            return
        await anyio.sleep(TURN_POLL_S)


async def _turn_replay(
    state: State, principal: Principal, session: str, job: Job, after: int
) -> TurnReplay:
    """What this turn already wrote, or nothing yet while its question is not journaled."""
    if not job.turn_question_seq:
        return TurnReplay()
    try:
        return await state.chat.replay_turn(principal, session, job.turn_question_seq, after)
    except OcrRagError:
        # A journal that is gone or unreadable is not this follower's failure to report:
        # the ending below says what the ledger reached, and it is the last word anyway.
        return TurnReplay()


def _job_ending(job: Job | None) -> str:
    """The ledger's verdict, for a turn that never reached the journal."""
    if job is not None and job.state.value == "cancelled":
        return "Cancelled"
    return "Interrupted"


def _turn_message(code: str, job: Job | None) -> str:
    """The reason in the answerer's own words when the ledger kept them.

    The journal stores the code, the ledger stores the message; a follower that has both
    reports the sentence the caller would have seen on the first attempt.
    """
    error = job.error or "" if job is not None else ""
    prefix = f"{code}: "
    if error.startswith(prefix):
        return error[len(prefix) :]
    return error


def _answer_of(message: AssistantMessage) -> Answer:
    """The journaled answer as the wire sees it: one shape for live and reloaded turns."""
    return Answer(
        text=message.text,
        citations=message.citations,
        body=message.body,
        grounding=message.grounding,
        refused=message.refused,
        escalation=message.escalation,
        attrs={key: value for key, value in message.attrs.items() if key != "ocrrag.question_seq"},
    )


def _log_failure(request: Request) -> None:
    """Record that a stream failed, by request hash: no query, path or session id."""
    request_id = getattr(request.state, "request_id", "")
    fingerprint = hashlib.sha256(request_id.encode()).hexdigest()[:16]
    logging.getLogger("ocrrag.api.failures").warning("stream_failure request_hash=%s", fingerprint)
