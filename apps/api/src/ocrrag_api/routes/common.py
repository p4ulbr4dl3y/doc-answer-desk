"""Shared route helpers: SSE framing, the bridge from a synchronous sink, conditional GET."""

from __future__ import annotations

import json
import logging
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import suppress
from typing import Annotated, Final

import anyio
from litestar import Request
from litestar.params import FromPath, FromQuery, Parameter
from litestar.response import ServerSentEventMessage
from ocrrag_core import AnswerCompleted, OcrEffort, OcrRagError, ProgressEvent, ProgressSink

# A proxy that buffers would hide every event until the turn ends; the header tells it not
# to. `no-cache` keeps the browser from replaying a finished turn as if it were current.
SSE_HEADERS: Final[dict[str, str]] = {
    "Cache-Control": "no-cache",
    "X-Accel-Buffering": "no",
}
# The queue is already polled by the screen; the stream only needs to be faster than a
# person noticing a change, not faster than the job itself.
JOB_STREAM_POLL_S = 0.5
# A reader that falls behind must not become a memory leak: the buffer is bounded, and an
# intermediate event that does not fit is dropped. The protocol says this is safe: the
# final `answer` carries the whole text, so a client that missed every delta still has it.
STREAM_BUFFER: Final[int] = 256
# A proxy drops a silent stream. A comment frame costs nothing and says "still working"
# while the model is thinking, which is exactly the gap a model call produces.
STREAM_HEARTBEAT_S: Final[float] = 10.0
# The code of the closing frame for a turn that died of something nobody typed.
CRASHED: Final[str] = "InternalError"

log = logging.getLogger(__name__)

DocumentId = Annotated[str, FromPath[str], Parameter(min_length=1, max_length=128)]
# How hard a re-read should look (ADR-0094): the engine's own choice, or its best reading.
Effort = Annotated[OcrEffort, FromQuery[OcrEffort]]


def _json(payload: object) -> str:
    """One compact line per event: a newline inside `data` would end the frame."""
    return json.dumps(payload, ensure_ascii=False, separators=(",", ":"))


def _error_frame(exc: OcrRagError) -> dict[str, str]:
    """The last frame of a failed turn: a client sees why, not a truncated stream."""
    # A queued turn's ending is the journal's word, not this class's name: `TurnEnded`
    # carries `Cancelled` or `Interrupted` so a reloaded screen shows the same reason.
    return _frame(getattr(exc, "code", "") or type(exc).__name__, str(exc))


def _frame(code: str, message: str) -> dict[str, str]:
    return {"event": "error", "data": _json({"code": code, "message": message})}


def _tag_value(tag: str) -> str:
    """Compare weakly: `W/"x"`, `"x"` and `x` name the same version for a GET."""
    return tag.strip().removeprefix("W/").strip().strip('"')


def etag_matches(request: Request, etag: str) -> bool:
    """Whether `If-None-Match` already names this representation, so `304` is the answer.

    The same URL can never describe another image or another file - it is addressed by the
    content hash - so a matching tag means the caller's copy is current and the bytes do
    not need to travel again (ADR-0034).
    """
    header = request.headers.get("if-none-match", "")
    if not header:
        return False
    if header.strip() == "*":
        return True
    wanted = _tag_value(etag)
    return any(_tag_value(candidate) == wanted for candidate in header.split(","))


async def _stream_turn(
    run: Callable[[ProgressSink], Awaitable[None]],
    encode: Callable[[ProgressEvent], tuple[str, str]],
) -> AsyncIterator[dict[str, str] | ServerSentEventMessage]:
    """Run one turn with a synchronous sink and yield its events as SSE frames.

    The answerer emits from plain code while the response body is an async generator, so a
    bounded memory stream bridges the two and the producer never blocks: an event that does
    not fit is dropped, except the final `answer`, which is kept aside and always delivered.
    An idle stream sends a comment frame so a proxy does not take silence for a dead
    connection. Closing the generator (a disconnect) exits the task group. What that
    means depends on the turn: a question without a dialogue is worked here and dies with
    the request, while a dialogue turn is a job in the ledger (ADR-0117) — a closed tab
    unsubscribes from it and the work continues, and stopping it is `POST /ask/stop`.
    """
    send, receive = anyio.create_memory_object_stream[ProgressEvent](STREAM_BUFFER)
    failure: list[dict[str, str]] = []
    terminal: list[ProgressEvent] = []

    def emit(event: ProgressEvent) -> None:
        if isinstance(event, AnswerCompleted):
            # Not "one more event": the answer itself. Losing it would end the stream
            # without the thing the caller waited for.
            terminal.append(event)
            return
        with suppress(anyio.ClosedResourceError, anyio.BrokenResourceError):
            try:
                send.send_nowait(event)
            except anyio.WouldBlock:
                # A delta the reader cannot keep up with is redundant: the final answer
                # repeats the full text, so dropping it costs a jump, not an answer.
                return

    async def produce() -> None:
        try:
            await run(emit)
        except OcrRagError as exc:
            # The response already started, so the status code cannot say this. Keep the
            # error until the consumer has drained the events that did make it out.
            failure.append(_error_frame(exc))
        except Exception:  # boundary: the reply is already a stream, end it with a frame
            # Anything else used to leave through the task group: the stream was cut
            # mid-frame and the connection reset, which a client cannot tell from a
            # network fault. The reader gets a closing frame; the cause goes to the log,
            # not into the frame — an unexpected exception's text is not a public message.
            log.exception("a streamed turn crashed")
            failure.append(_frame(CRASHED, "the answer could not be completed"))
        finally:
            send.close()

    async with anyio.create_task_group() as tasks:
        tasks.start_soon(produce)
        try:
            async with receive:
                while True:
                    event: ProgressEvent | None = None
                    drained = False
                    with anyio.move_on_after(STREAM_HEARTBEAT_S) as window:
                        try:
                            event = await receive.receive()
                        except anyio.EndOfStream:
                            drained = True
                    if drained:
                        break
                    if window.cancelled_caught:
                        yield ServerSentEventMessage(comment="keep-alive", data=None)
                        continue
                    if event is not None:
                        name, data = encode(event)
                        yield {"event": name, "data": data}
        except GeneratorExit:
            # `aclose()` means the listener is gone: cancel the turn instead of leaving
            # an answer running for nobody. Returning keeps the close a normal one.
            tasks.cancel_scope.cancel()
            return
        # A model may emit its final answer before the journal write fails. Never publish
        # that answer as committed if the producer subsequently reported an error.
        for event in terminal if not failure else ():
            name, data = encode(event)
            yield {"event": name, "data": data}
        for frame in failure:
            yield frame
