"""How a turn that produced no answer is recorded, and how its ending is read back.

A dialogue journal is append-only: the question cannot be taken back, so the terminal state
of a failed or stopped turn is an assistant event carrying `attrs.error` and the number of
the question it closes. That rule lives here rather than in the use case because both sides
need it — the turn itself (`ChatService.ask`) and a process closing a turn whose worker
died (the job registry) — and neither should reimplement the other's idea of "settled".
"""

from __future__ import annotations

from collections.abc import Sequence

import anyio
from ocrrag_core import OcrRagError
from ocrrag_session_jsonl import AssistantMessage, Event, SessionStore

QUESTION_SEQ = "ocrrag.question_seq"


async def settle_turn(log: SessionStore, session_id: str, question_seq: int, code: str) -> bool:
    """Append the terminal event of a turn that produced no answer.

    Best effort and shielded: the caller is already failing or being cancelled, and the
    code it raises stays its own. Returns whether this call wrote the ending; a turn has
    one ending, so a second writer (a restart closing what the previous process owed) is
    a no-op rather than a duplicate.
    """
    with anyio.CancelScope(shield=True):
        try:
            if await turn_settled(log, session_id, question_seq):
                return False
            await log.append(
                session_id,
                AssistantMessage(text="", attrs={"error": code, QUESTION_SEQ: str(question_seq)}),
            )
            return True
        except OcrRagError:
            # The journal is unreadable or full: the caller's own failure is the report.
            return False
    return False


async def turn_settled(log: SessionStore, session_id: str, question_seq: int) -> bool:
    """A turn has one ending: the answer or the reason it is missing."""
    try:
        events = await log.read(session_id)
    except OcrRagError:
        # Unreadable journal: answering with a second ending is the worse guess.
        return True
    return any(
        isinstance(event, AssistantMessage) and event.attrs.get(QUESTION_SEQ) == str(question_seq)
        for event in events
    )


async def last_ending(log: SessionStore, session_id: str) -> AssistantMessage | None:
    """The last thing the dialogue says it was told, if it was told anything."""
    events: Sequence[Event] = await log.read(session_id)
    for event in reversed(events):
        if isinstance(event, AssistantMessage):
            return event
    return None


__all__ = ["QUESTION_SEQ", "last_ending", "settle_turn", "turn_settled"]
