"""Reader-facing projections of the session journal.

The journal is a flat event list; a screen needs messages and the steps that produced
them. Rebuilding that shape on read keeps the writer simple and makes a streamed and a
blocking turn produce the same file.
"""

from __future__ import annotations

import json
from collections.abc import Sequence
from typing import Literal

from ocrrag_core import AnswerPart, Citation, EscalationInfo
from ocrrag_session_jsonl import (
    AssistantMessage,
    Event,
    ToolCallEvent,
    ToolResultEvent,
    UserMessage,
)
from pydantic import Field

from .models import ServiceModel


class AgentStepView(ServiceModel):
    """One recorded move of the answerer: what it searched and how much came back.

    A view rather than the core `AgentStep`: the journal stores tool calls and results,
    and a reader rebuilds the reader-facing shape instead of replaying a wire type from
    another layer. `hits` is a count; fragments live in their own journal events.
    """

    step: int
    kind: str = "tool_search"
    query: str = ""
    hits: int = 0


class SessionMessage(ServiceModel):
    """One dialogue message as the API publishes it.

    Assistant messages carry the steps their turn took, rebuilt from the tool events
    that precede them, so a reloaded screen can still show how the answer was found.
    The verdict fields (`refused`, `truncated`, `escalation`) and `grounding` mirror
    `Answer`: a reloaded turn must say the same thing a live one did, and a client must
    not have to re-read the wording to guess whether the answer was refused or cut.
    """

    seq: int
    question_seq: int | None = None
    role: Literal["user", "assistant"]
    text: str
    ts: str
    citations: tuple[Citation, ...] = ()
    # The answer laid out for a reader; empty for a dialogue recorded before ADR-0078, which
    # the client renders from `text` through one compatibility branch.
    body: tuple[AnswerPart, ...] = ()
    steps: tuple[AgentStepView, ...] = ()
    grounding: Literal["answerer", "auto"] = "answerer"
    refused: bool | None = None
    truncated: bool = False
    escalation: EscalationInfo | None = None
    attrs: dict[str, str] = Field(default_factory=dict)


def steps_by_answer(events: Sequence[Event]) -> dict[int, tuple[AgentStepView, ...]]:
    """Pair tool calls with results and attach them to the answer that follows.

    A journal is a flat event list; assigning a step to a message on read keeps the
    writer simple and makes a streamed and a blocking turn produce the same file.
    """
    calls: dict[str, ToolCallEvent] = {}
    current: list[AgentStepView] = []
    steps: dict[int, tuple[AgentStepView, ...]] = {}
    for event in events:
        if isinstance(event, ToolCallEvent):
            calls[event.call_id] = event
        elif isinstance(event, ToolResultEvent):
            call = calls.pop(event.call_id, None)
            if call is not None:
                current.append(_to_step(call, len(event.hits), len(current) + 1))
        elif isinstance(event, UserMessage):
            calls.clear()
            current = []
        elif isinstance(event, AssistantMessage):
            steps[event.seq] = tuple(current)
            calls.clear()
            current = []
    return steps


def _to_step(call: ToolCallEvent, hits: int, fallback_step: int) -> AgentStepView:
    """Arguments are the tool's own JSON; a malformed one still yields a step."""
    try:
        arguments = json.loads(call.arguments)
    except ValueError:
        arguments = {}
    if not isinstance(arguments, dict):
        arguments = {}
    query = arguments.get("query")
    step = arguments.get("step")
    return AgentStepView(
        step=step if isinstance(step, int) else fallback_step,
        kind=call.name,
        query=query if isinstance(query, str) else "",
        hits=hits,
    )


def _question_seq(event: AssistantMessage) -> int | None:
    """Read the optional link; older records and invalid metadata have no trusted link."""
    value = event.attrs.get("ocrrag.question_seq", "")
    if len(value) > 20 or not value.isascii() or not value.isdecimal():
        return None
    seq = int(value)
    return seq if 0 < seq < event.seq else None


def to_message(
    event: UserMessage | AssistantMessage,
    steps: tuple[AgentStepView, ...] = (),
) -> SessionMessage:
    if isinstance(event, AssistantMessage):
        return SessionMessage(
            seq=event.seq,
            question_seq=_question_seq(event),
            role="assistant",
            text=event.text,
            ts=event.ts,
            citations=event.citations,
            body=event.body,
            steps=steps,
            grounding=event.grounding,
            refused=event.refused,
            truncated=event.truncated,
            escalation=event.escalation,
            attrs=event.attrs,
        )
    return SessionMessage(
        seq=event.seq,
        role="user",
        text=event.text,
        ts=event.ts,
    )


__all__ = ["AgentStepView", "SessionMessage", "steps_by_answer", "to_message"]
