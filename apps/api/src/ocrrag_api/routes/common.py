"""Shared route helpers: SSE framing and the bridge from a synchronous sink."""

from __future__ import annotations

import json
import math
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import suppress
from typing import Final

import anyio
from ocrrag_core import OcrRagError, ProgressEvent, ProgressSink

# A proxy that buffers would hide every event until the turn ends; the header tells it not
# to. `no-cache` keeps the browser from replaying a finished turn as if it were current.
SSE_HEADERS: Final[dict[str, str]] = {
    "Cache-Control": "no-cache",
    "X-Accel-Buffering": "no",
}
# The queue is already polled by the screen; the stream only needs to be faster than a
# person noticing a change, not faster than the job itself.
JOB_STREAM_POLL_S = 0.5


def _json(payload: object) -> str:
    """One compact line per event: a newline inside `data` would end the frame."""
    return json.dumps(payload, ensure_ascii=False, separators=(",", ":"))


def _error_frame(exc: OcrRagError) -> dict[str, str]:
    """The last frame of a failed turn: a client sees why, not a truncated stream."""
    return {
        "event": "error",
        "data": _json({"code": type(exc).__name__, "message": str(exc)}),
    }


async def _stream_turn(
    run: Callable[[ProgressSink], Awaitable[None]],
    encode: Callable[[ProgressEvent], tuple[str, str]],
) -> AsyncIterator[dict[str, str]]:
    """Run one turn with a synchronous sink and yield its events as SSE frames.

    The answerer emits from plain code while the response body is an async generator, so
    an unbounded memory stream bridges the two and the producer never blocks. Closing the
    generator (a disconnect) exits the task group, which cancels the turn: the scope that
    owns the answerer is cancelled with it, so a closed tab stops work instead of leaving
    an orphan.
    """
    send, receive = anyio.create_memory_object_stream[ProgressEvent](math.inf)
    failure: list[OcrRagError] = []

    def emit(event: ProgressEvent) -> None:
        # The listener is gone; the task group is already unwinding.
        with suppress(anyio.ClosedResourceError, anyio.BrokenResourceError):
            send.send_nowait(event)

    async def produce() -> None:
        try:
            await run(emit)
        except OcrRagError as exc:
            # The response already started, so the status code cannot say this. Keep the
            # error until the consumer has drained the events that did make it out.
            failure.append(exc)
        finally:
            send.close()

    async with anyio.create_task_group() as tasks:
        tasks.start_soon(produce)
        try:
            async with receive:
                async for event in receive:
                    name, data = encode(event)
                    yield {"event": name, "data": data}
        except GeneratorExit:
            # `aclose()` means the listener is gone: cancel the turn instead of leaving
            # an answer running for nobody. Returning keeps the close a normal one.
            tasks.cancel_scope.cancel()
            return
        for exc in failure:
            yield _error_frame(exc)
