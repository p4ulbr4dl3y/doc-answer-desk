"""Answer routes: one turn, buffered or streamed as it happens."""

from __future__ import annotations

from litestar import post
from litestar.datastructures import State
from litestar.di import NamedDependency
from litestar.params import JSONBody
from litestar.response import ServerSentEvent
from ocrrag_core import (
    AnswerCompleted,
    AnswerDelta,
    HitsFound,
    PermanentError,
    ProgressEvent,
    ProgressSink,
    StepStarted,
    StoreFilter,
)
from ocrrag_services import Principal

from ..schemas import AskRequest, AskResponse
from .common import SSE_HEADERS, _json, _stream_turn


@post("/ask", status_code=200)
async def ask(
    data: JSONBody[AskRequest], principal: NamedDependency[Principal], state: State
) -> AskResponse:
    flt = StoreFilter(document_ids=data.document_ids) if data.document_ids else None
    escalate = data.escalation == "auto"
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
    return AskResponse(namespace=state.service.namespace, answer=answer, session=data.session)


@post("/ask/stream", status_code=200)
async def ask_stream(
    data: JSONBody[AskRequest], principal: NamedDependency[Principal], state: State
) -> ServerSentEvent:
    """The same turn as `POST /ask`, delivered as it happens.

    Events are `step`, `hits`, `delta…`, then one final `answer` that carries the whole
    `AskResponse`, so a listener that missed every delta still has the answer. The scope
    is checked before the stream opens: a denied caller gets a normal 403, not an empty
    200. A disconnect cancels the turn: the streaming response owns the `http.disconnect`
    watch (Litestar `ASGIStreamingResponse.send_body`) and cancels this generator, whose
    task group then cancels the answerer.
    """
    principal.require("ask")
    flt = StoreFilter(document_ids=data.document_ids) if data.document_ids else None
    namespace = state.service.namespace
    session = data.session

    escalate = data.escalation == "auto"

    async def run(sink: ProgressSink) -> None:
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
                namespace=namespace, answer=event.answer, session=session
            ).model_dump_json()
        raise PermanentError(f"unsupported progress event: {type(event).__name__}")

    return ServerSentEvent(_stream_turn(run, encode), headers=SSE_HEADERS)
