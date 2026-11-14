"""Answer routes: one turn, buffered or streamed as it happens."""

from __future__ import annotations

import hashlib
import logging

from litestar import Request, post
from litestar.datastructures import State
from litestar.di import NamedDependency
from litestar.params import JSONBody
from litestar.response import ServerSentEvent
from ocrrag_core import (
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
from ocrrag_services import ChatService, Principal
from ocrrag_services.use_cases.checks import check_query

from ..openapi import ASK_ERRORS, event_stream
from ..schemas import AskRequest, AskResponse
from .common import SSE_HEADERS, _json, _stream_turn


@post("/ask", status_code=200, responses=ASK_ERRORS)
async def ask(
    data: JSONBody[AskRequest], principal: NamedDependency[Principal], state: State
) -> AskResponse:
    flt = StoreFilter(document_ids=data.document_ids) if data.document_ids else None
    escalate = data.escalation == "auto"
    question_seq = message_seq = 0

    def recorded(question: int, message: int) -> None:
        nonlocal question_seq, message_seq
        question_seq, message_seq = question, message

    if data.session:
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
    return AskResponse(
        namespace=state.service.namespace,
        answer=answer,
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
    """The same turn as `POST /ask`, delivered as it happens.

    Events are `step`, `hits`, `delta…`, then one final `answer` that carries the whole
    `AskResponse`, so a listener that missed every delta still has the answer. Everything
    that can refuse the turn runs before the first byte: a blank query, a foreign session
    and a session from another namespace get the same `400`/`404` envelopes as `POST /ask`
    instead of an empty `200`. If the answerer fails after the stream opened, the last
    frame is `error` with the code and message, and the journaled question is closed.

    A disconnect cancels the turn: the streaming response owns the `http.disconnect` watch
    (Litestar `ASGIStreamingResponse.send_body`) and cancels this generator, whose task
    group then cancels the answerer.
    """
    principal.require("ask")
    check_query(data.query)
    flt = StoreFilter(document_ids=data.document_ids) if data.document_ids else None
    namespace = state.service.namespace
    session = data.session

    if session:
        await _check_preconditions(state.chat, principal, session)

    escalate = data.escalation == "auto"
    question_seq = message_seq = 0

    def recorded(question: int, message: int) -> None:
        nonlocal question_seq, message_seq
        question_seq, message_seq = question, message

    async def run(sink: ProgressSink) -> None:
        try:
            if session:
                await state.chat.ask(
                    principal,
                    session,
                    data.query,
                    k=data.k,
                    candidates=data.candidates,
                    max_per_document=data.max_per_document,
                    flt=flt,
                    escalate=escalate,
                    progress=sink,
                    on_recorded=recorded,
                )
            else:
                await state.service.ask(
                    principal,
                    data.query,
                    k=data.k,
                    candidates=data.candidates,
                    max_per_document=data.max_per_document,
                    flt=flt,
                    escalate=escalate,
                    progress=sink,
                )
        except OcrRagError:
            # The turn is already closed in the journal by the use case that owned it; this
            # line only records that the stream failed. No exception message, query, path or
            # session id is written to this log.
            request_id = getattr(request.state, "request_id", "")
            fingerprint = hashlib.sha256(request_id.encode()).hexdigest()[:16]
            logging.getLogger("ocrrag.api.failures").warning(
                "stream_failure request_hash=%s", fingerprint
            )
            raise

    def encode(event: ProgressEvent) -> tuple[str, str]:
        if isinstance(event, StepStarted):
            return "step", _json({"step": event.step, "kind": event.kind, "query": event.query})
        if isinstance(event, HitsFound):
            return "hits", _json(
                {
                    "step": event.step,
                    "kind": event.kind,
                    "query": event.query,
                    "duration_ms": event.duration_ms,
                    "hits": [fragment.model_dump(mode="json") for fragment in event.hits],
                }
            )
        if isinstance(event, AnswerDelta):
            return "delta", _json({"text": event.text})
        if isinstance(event, AnswerCompleted):
            return "answer", AskResponse(
                namespace=namespace,
                answer=event.answer,
                session=session,
                question_seq=question_seq,
                message_seq=message_seq,
            ).model_dump_json()
        raise PermanentError(f"unsupported progress event: {type(event).__name__}")

    return ServerSentEvent(_stream_turn(run, encode), headers=SSE_HEADERS)
