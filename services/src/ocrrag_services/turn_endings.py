"""How a turn that produced no answer is recorded, and how its ending is read back.

A dialogue journal is append-only: the question cannot be taken back, so the terminal state
of a failed or stopped turn is an assistant event carrying `attrs.error` and the number of
the question it closes. That rule lives here rather than in the use case because both sides
need it — the turn itself (`ChatService.ask`) and a process closing a turn whose worker
died (the job registry) — and neither should reimplement the other's idea of "settled".

The same records answer a different question: *what has this turn done so far*. A follower
on a node that does not run the turn has no `TurnWatch` to join, so the journal is the only
edge it shares with the worker — see `turn_replay`.
"""

from __future__ import annotations

import json
from collections.abc import Sequence
from typing import Final, NamedTuple, cast

import anyio
from ocrrag_core import (
    Citation,
    HitsFound,
    OcrRagError,
    ProgressEvent,
    StepKind,
    StepStarted,
)
from ocrrag_session_jsonl import (
    AssistantMessage,
    Event,
    SessionStore,
    ToolCallEvent,
    ToolResultEvent,
    UserMessage,
)

QUESTION_SEQ = "ocrrag.question_seq"
# A step's own token, or the neutral word for a move this build has no name for: a plugin
# may report one (ADR-0077), and replaying it must not fail on a closed literal.
STEP_KINDS: Final = frozenset({"retrieve", "tool_search", "rerank", "generate", "escalate"})


class TurnReplay(NamedTuple):
    """What a turn has already written: its frames, its text, and where to resume.

    `cursor` is the `seq` of the last journal record these frames came from, so the next
    poll asks for what landed after it and no step is reported twice. `text` is the
    journaled answer when the turn already wrote one; it is empty while the turn runs.
    """

    events: tuple[ProgressEvent, ...] = ()
    text: str = ""
    cursor: int = 0


async def settle_turn(log: SessionStore, session_id: str, question_seq: int, code: str) -> bool:
    """Append the terminal event of a turn that produced no answer.

    Best effort and shielded: the caller is already failing or being cancelled, and the
    code it raises stays its own. Returns whether this call wrote the ending; a turn has
    one ending, so a second writer (a restart closing what the previous process owed, a
    second replica sweeping the same orphan) is a no-op rather than a duplicate.

    "Is it settled" and "settle it" are one step inside the store (`append_unless`).
    Reading first and appending after was two steps, and two closers ran them
    interleaved: both found the turn open, and the dialogue got two endings.
    """
    ending = AssistantMessage(text="", attrs={"error": code, QUESTION_SEQ: str(question_seq)})
    with anyio.CancelScope(shield=True):
        try:
            written = await log.append_unless(
                session_id, ending, lambda events: _ended(events, question_seq)
            )
        except OcrRagError:
            # The journal is unreadable or full: the caller's own failure is the report.
            return False
        return written is not None
    return False


def _ended(events: Sequence[Event], question_seq: int) -> bool:
    return any(
        isinstance(event, AssistantMessage) and event.attrs.get(QUESTION_SEQ) == str(question_seq)
        for event in events
    )


async def turn_settled(log: SessionStore, session_id: str, question_seq: int) -> bool:
    """A turn has one ending: the answer or the reason it is missing."""
    try:
        events = await log.read(session_id)
    except OcrRagError:
        # Unreadable journal: answering with a second ending is the worse guess.
        return True
    return _ended(events, question_seq)


async def last_ending(log: SessionStore, session_id: str) -> AssistantMessage | None:
    """The last thing the dialogue says it was told, if it was told anything."""
    events: Sequence[Event] = await log.read(session_id)
    for event in reversed(events):
        if isinstance(event, AssistantMessage):
            return event
    return None


async def turn_replay(
    log: SessionStore, session_id: str, question_seq: int, after: int = 0
) -> TurnReplay:
    """The part of one turn the journal already knows, as the events a live sink saw.

    A follower that attaches on another node has nothing live to join, and a screen that
    shows an empty dialogue for half a minute is telling the reader the turn does nothing.
    The journal holds the work itself: a step is two records with one `call_id`, so a
    reader that pairs them reports the same `StepStarted`/`HitsFound` a watcher would have
    received, in the same order. A call whose result has not landed yet is reported alone
    and gets its `hits` on the next poll - a step is not withheld until it finishes.

    `after` is the `cursor` of the previous call: records at or below it were already
    reported, and a step is only re-sent when the result it was missing has arrived. The
    journal stores fragments as `HitRef` (id and document), not as citations, so a
    replayed `hits` frame carries the ids a reader can name and no page or snippet.
    """
    events = await log.read(session_id)
    calls: dict[str, ToolCallEvent] = {}
    results: dict[str, ToolResultEvent] = {}
    order: list[str] = []
    text = ""
    cursor = after
    for event in events:
        if event.seq <= question_seq:
            continue
        if isinstance(event, UserMessage):
            # The next question: this turn wrote what it wrote, and nothing after it is
            # part of the answer a follower of this turn is waiting for.
            break
        cursor = max(cursor, event.seq)
        if isinstance(event, ToolCallEvent):
            if event.call_id not in calls:
                calls[event.call_id] = event
                order.append(event.call_id)
        elif isinstance(event, ToolResultEvent) and event.call_id in calls:
            results[event.call_id] = event
        elif isinstance(event, AssistantMessage):
            if event.attrs.get(QUESTION_SEQ) == str(question_seq):
                text = event.text
            break
    return TurnReplay(events=tuple(_frames(order, calls, results, after)), text=text, cursor=cursor)


def _frames(
    order: Sequence[str],
    calls: dict[str, ToolCallEvent],
    results: dict[str, ToolResultEvent],
    after: int,
) -> list[ProgressEvent]:
    """One step as the frames a watcher saw: the call first, the result when it landed."""
    frames: list[ProgressEvent] = []
    for index, call_id in enumerate(order, start=1):
        call = calls[call_id]
        result = results.get(call_id)
        if call.seq <= after and (result is None or result.seq <= after):
            continue  # both records of this step were reported already
        step, kind, query = _step_of(call, index)
        if call.seq > after:
            frames.append(StepStarted(step=step, kind=kind, query=query))
        if result is not None and result.seq > after:
            frames.append(
                HitsFound(
                    step=step,
                    kind=kind,
                    query=query,
                    hits=tuple(
                        Citation(
                            document_id=hit.document_id,
                            chunk_id=hit.chunk_id,
                            page_from=0,
                            page_to=0,
                            snippet="",
                        )
                        for hit in result.hits
                    ),
                )
            )
    return frames


def _step_of(call: ToolCallEvent, fallback: int) -> tuple[int, StepKind, str]:
    """The step's number, kind and query as its own arguments recorded them."""
    try:
        arguments = json.loads(call.arguments)
    except ValueError:
        arguments = None
    if not isinstance(arguments, dict):
        arguments = {}
    step = arguments.get("step")
    query = arguments.get("query")
    kind = cast(StepKind, call.name) if call.name in STEP_KINDS else "tool_search"
    return (
        step if isinstance(step, int) else fallback,
        kind,
        query if isinstance(query, str) else "",
    )


__all__ = [
    "QUESTION_SEQ",
    "TurnReplay",
    "last_ending",
    "settle_turn",
    "turn_replay",
    "turn_settled",
]
