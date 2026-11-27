"""A running turn's steps, written to the journal as the answerer reports them.

`TurnWatch` is the live edge of one process, so a screen that attaches while another node
runs the turn has nothing to join. What both processes do share is the journal, and the
journal is therefore where a step belongs the moment it happens: a reader who attaches
mid-turn replays the searches it missed instead of watching an empty screen (ADR-0117).

The write must not make the model wait for a disk. The pipeline reports progress through a
plain callback, so the sink hands the event to a writer task without awaiting and keeps it
for the closing pass if the writer is behind. A journal that fails mid-turn does not kill
the answer either: the error is held and raised once the turn ends, so the caller fails
where a failed end-of-turn write always failed it.
"""

from __future__ import annotations

import json
from collections.abc import Awaitable, Callable
from typing import Final

import anyio
from ocrrag_core import Answer, HitsFound, OcrRagError, ProgressEvent, StepStarted
from ocrrag_session_jsonl import HitRef, SessionStore, ToolCallEvent, ToolResultEvent

# Steps the writer may fall behind by. A turn reports a handful of moves, so this is
# headroom, not a queue: an event that does not fit is kept for the closing pass.
STEP_BUFFER: Final[int] = 64


def _call_id(step: int) -> str:
    """One step is two records with one id; a reader pairs them in order."""
    return f"step-{step}"


def _arguments(step: int, query: str) -> str:
    """A tool call's arguments, in the shape `steps_by_answer` reads back."""
    return json.dumps({"query": query, "step": step}, ensure_ascii=False)


class TurnSteps:
    """The steps of one turn, journaled while it runs and completed when it ends.

    `report` is the pipeline's synchronous sink: it never waits for the disk. `write` is
    the task that appends, `close` says no more events are coming, and `finish` writes what
    the writer could not - a step whose result never arrived, or an event that found the
    buffer full.
    """

    def __init__(self, log: SessionStore, session_id: str) -> None:
        self._log = log
        self._session = session_id
        self._send, self._receive = anyio.create_memory_object_stream[ProgressEvent](STEP_BUFFER)
        self._held: list[ProgressEvent] = []
        self._calls: set[int] = set()
        self._results: set[int] = set()
        self._failure: OcrRagError | None = None

    def report(self, event: ProgressEvent) -> None:
        """Take one move from the pipeline, without making the model wait for the journal."""
        if not isinstance(event, (StepStarted, HitsFound)):
            return
        try:
            self._send.send_nowait(event)
        except (anyio.WouldBlock, anyio.ClosedResourceError):
            # The writer is behind or already gone; `finish` writes it from here.
            self._held.append(event)

    async def write(self) -> None:
        """Task body: journal every step until the turn closes the stream."""
        try:
            async for event in self._receive:
                await self._write(event)
        except OcrRagError as exc:
            # Kept, not raised: the task group would cancel the answer in progress. The
            # turn fails where a failed end-of-turn write failed it - at `finish`.
            self._failure = exc

    def close(self) -> None:
        """The pipeline is done: the writer finishes what it was given."""
        self._send.close()

    async def run(self, ask: Callable[[], Awaitable[Answer]]) -> Answer:
        """Run the model with this writer beside it, and report the model's own failure.

        The run happens in a child task rather than in the task group's body: a group
        wraps whatever escapes it in an `ExceptionGroup`, and a turn's ending is built
        from the error's own name (`TransientError`, `Cancelled`), so an envelope above it
        would reach the journal as `ExceptionGroup`. The pipeline's exception is therefore
        kept and re-raised here, unwrapped, once the writer has finished.
        """
        answered: list[Answer] = []
        failed: list[Exception] = []

        async def model() -> None:
            try:
                answered.append(await ask())
            except Exception as exc:
                failed.append(exc)
            finally:
                self.close()

        async with anyio.create_task_group() as live:
            live.start_soon(self.write)
            live.start_soon(model)
        if failed:
            raise failed[0]
        return answered[0]

    async def finish(self) -> None:
        """Complete the record: every started step gets its result, empty if it found none.

        A step without hits - `read_chunk`, `list_documents`, the hand-off to a deeper
        answerer - is still how the answer was reached, so it is written with an empty
        result instead of disappearing on reload.
        """
        if self._failure is not None:
            raise self._failure
        for event in self._held:
            await self._write(event)
        self._held.clear()
        for step in sorted(self._calls - self._results):
            await self._appended(ToolResultEvent(call_id=_call_id(step)))

    async def _write(self, event: ProgressEvent) -> None:
        """One step as two records, each written at most once."""
        if not isinstance(event, (StepStarted, HitsFound)):
            self._held.append(event)
            return
        if event.step not in self._calls:
            self._calls.add(event.step)
            await self._appended(
                ToolCallEvent(
                    call_id=_call_id(event.step),
                    name=event.kind,
                    arguments=_arguments(event.step, event.query),
                )
            )
        if isinstance(event, HitsFound) and event.step not in self._results:
            self._results.add(event.step)
            await self._appended(
                ToolResultEvent(
                    call_id=_call_id(event.step),
                    hits=tuple(
                        HitRef(chunk_id=fragment.chunk_id, document_id=fragment.document_id)
                        for fragment in event.hits
                    ),
                )
            )

    async def _appended(self, event: ToolCallEvent | ToolResultEvent) -> None:
        await self._log.append(self._session, event)


__all__ = ["STEP_BUFFER", "TurnSteps"]
