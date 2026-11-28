"""Reader-facing projections of the session journal.

The journal is a flat event list; a screen needs messages and the steps that produced
them. Rebuilding that shape on read keeps the writer simple and makes a streamed and a
blocking turn produce the same file.
"""

from __future__ import annotations

import json
import re
from collections.abc import Sequence
from typing import Literal

from ocrrag_core import (
    Answer,
    AnswerPart,
    Citation,
    EscalationInfo,
    file_label,
    matched_terms,
    plain_text,
)
from ocrrag_session_jsonl import (
    AssistantMessage,
    Event,
    ToolCallEvent,
    ToolResultEvent,
    UserMessage,
)
from pydantic import Field

from .evidence import (
    answer_fragments_cut,
    clean_prose,
    evidence_overlap,
    strip_truncation_marker,
)
from .models import ServiceModel
from .search_views import TableRowView, TextSpan

_LEGACY_MARKER_RE = re.compile(r"\[([^[\]\s]{1,90})\]")
_SENTENCE_MARKS = ".,;:!?…"


class AgentStepView(ServiceModel):
    """One recorded move of the answerer: what it searched and how much came back."""

    step: int
    kind: str = "tool_search"
    query: str = ""
    hits: int = 0
    duration_ms: int = 0


class CitationView(ServiceModel):
    """Wire-facing citation with precomputed evidence spans, terms, file label, and table meta."""

    document_id: str
    chunk_id: str
    page_from: int
    page_to: int
    snippet: str
    snippet_plain: str = ""
    source: str = ""
    file_label: str = ""
    block_ids: tuple[str, ...] = ()
    claim: str = ""
    document_title: str = ""
    page_count: int = 0
    table_row: TableRowView | None = None
    evidence_spans: tuple[TextSpan, ...] = ()
    evidence_terms: tuple[str, ...] = ()
    evidence_empty: bool = False
    evidence_trivial: bool = False
    highlight_terms: tuple[str, ...] = ()


DecisionView = Literal["", "answer", "clarify", "escalate"]


def _extract_kuznitsa_fields(
    attrs: dict[str, str],
) -> tuple[DecisionView, tuple[str, ...], str, str, str, str]:
    raw_dec = attrs.get("decision", "")
    decision: DecisionView = (
        raw_dec if raw_dec in ("answer", "clarify", "escalate") else ""  # type: ignore[assignment]
    )
    options: tuple[str, ...] = ()
    raw_opts = attrs.get("clarify_options", "")
    if raw_opts:
        try:
            parsed = json.loads(raw_opts)
            if isinstance(parsed, list):
                options = tuple(str(x) for x in parsed if isinstance(x, str) and x.strip())
        except ValueError:
            options = ()
    return (
        decision,
        options,
        attrs.get("ticket_id", ""),
        attrs.get("ticket_number", ""),
        attrs.get("ticket_email_to", ""),
        attrs.get("ticket_email_subject", ""),
    )


class AnswerView(ServiceModel):
    """Wire-facing answer with normalized prose, truncation flag, and enriched citations."""

    text: str
    body: tuple[AnswerPart, ...] = ()
    citations: tuple[CitationView, ...] = ()
    grounding: Literal["answerer", "auto"] = "answerer"
    refused: bool | None = None
    steps: tuple[AgentStepView, ...] = ()
    escalation: EscalationInfo | None = None
    attrs: dict[str, str] = Field(default_factory=dict)
    fragments_cut: bool = False
    truncated: bool = False
    decision: DecisionView = ""
    clarify_options: tuple[str, ...] = ()
    ticket_id: str = ""
    ticket_number: str = ""
    ticket_email_to: str = ""
    ticket_email_subject: str = ""


class SessionMessage(ServiceModel):
    """One dialogue message as the service publishes it."""

    seq: int
    question_seq: int | None = None
    role: Literal["user", "assistant"]
    text: str
    ts: str
    citations: tuple[Citation, ...] = ()
    body: tuple[AnswerPart, ...] = ()
    steps: tuple[AgentStepView, ...] = ()
    grounding: Literal["answerer", "auto"] = "answerer"
    refused: bool | None = None
    escalation: EscalationInfo | None = None
    attrs: dict[str, str] = Field(default_factory=dict)
    fragments_cut: bool = False
    truncated: bool = False
    decision: DecisionView = ""
    clarify_options: tuple[str, ...] = ()
    ticket_id: str = ""
    ticket_number: str = ""
    ticket_email_to: str = ""
    ticket_email_subject: str = ""


class SessionMessageView(ServiceModel):
    """HTTP-facing session message with enriched citations and normalized prose."""

    seq: int
    question_seq: int | None = None
    role: Literal["user", "assistant"]
    text: str
    ts: str
    citations: tuple[CitationView, ...] = ()
    body: tuple[AnswerPart, ...] = ()
    steps: tuple[AgentStepView, ...] = ()
    grounding: Literal["answerer", "auto"] = "answerer"
    refused: bool | None = None
    escalation: EscalationInfo | None = None
    attrs: dict[str, str] = Field(default_factory=dict)
    fragments_cut: bool = False
    truncated: bool = False
    decision: DecisionView = ""
    clarify_options: tuple[str, ...] = ()
    ticket_id: str = ""
    ticket_number: str = ""
    ticket_email_to: str = ""
    ticket_email_subject: str = ""


def _across_dropped_citation(left: str, right: str) -> str:
    tail = left.rstrip(" \t")
    if tail and tail[-1] in _SENTENCE_MARKS and right.startswith(tail[-1]):
        return tail + right[1:]
    return left + right


def _append_prose(parts: list[AnswerPart], text: str) -> None:
    """Append a prose part after a drawn citation without doubling its sentence mark.

    The model writes the sentence end on both sides of a marker — «…Компании. [a1].» —
    and the split keeps both copies: the prose before the citation already ends with the
    mark. A sentence ends once, so where the mark is repeated across a drawn citation the
    right-hand copy goes, and a lone one (the trailing «.») goes together with its part
    instead of reaching the reader as a dot on its own line.
    """
    if parts and parts[-1].kind == "citation" and len(parts) >= 2 and parts[-2].kind == "text":
        left = parts[-2].text
        tail = left.rstrip(" \t")
        mark = tail[-1:] if tail else ""
        if mark and mark in _SENTENCE_MARKS and text.startswith(mark):
            rest = text[1:]
            if rest.strip():
                parts.append(AnswerPart(kind="text", text=rest))
            return
    parts.append(AnswerPart(kind="text", text=text))


def _resolve_body(
    text: str, body: tuple[AnswerPart, ...], citations: Sequence[Citation]
) -> tuple[AnswerPart, ...]:
    """Normalize server answer body parts, resolving legacy `[chunk_id]` markers when needed."""
    parts: list[AnswerPart] = []
    if body:
        for part in body:
            if part.kind == "citation":
                parts.append(part)
                continue
            cleaned = clean_prose(part.text)
            if not cleaned:
                continue
            if parts and parts[-1].kind == "text":
                parts[-1] = AnswerPart(
                    kind="text",
                    text=_across_dropped_citation(parts[-1].text, cleaned),
                )
            else:
                _append_prose(parts, cleaned)
    elif text:
        by_chunk = {citation.chunk_id: index + 1 for index, citation in enumerate(citations)}
        prose = ""
        pos = 0
        dropped = False
        for match in _LEGACY_MARKER_RE.finditer(text):
            chunk = text[pos : match.start()]
            if chunk:
                prose = _across_dropped_citation(prose, chunk) if dropped else prose + chunk
                dropped = False
            pos = match.end()
            num = by_chunk.get(match.group(1).strip())
            if num is None:
                dropped = True
                continue
            cleaned = clean_prose(prose)
            if cleaned:
                _append_prose(parts, cleaned)
            parts.append(AnswerPart(kind="citation", number=num))
            prose = ""
        tail = text[pos:]
        if tail:
            prose = _across_dropped_citation(prose, tail) if dropped else prose + tail
        cleaned_tail = clean_prose(prose)
        if cleaned_tail:
            _append_prose(parts, cleaned_tail)
    if parts and parts[0].kind == "text":
        parts[0] = AnswerPart(kind="text", text=parts[0].text.lstrip())
    if parts and parts[-1].kind == "text":
        parts[-1] = AnswerPart(kind="text", text=parts[-1].text.rstrip())
    return tuple(p for p in parts if p.kind == "citation" or p.text != "")


def present_citation(citation: Citation, *, query: str = "") -> CitationView:
    """Enrich a stored or live `Citation` with precomputed plain text, evidence, and table meta."""
    plain = citation.snippet_plain or plain_text(strip_truncation_marker(citation.snippet))
    if citation.claim:
        ev_spans, ev_terms, ev_empty, ev_trivial = evidence_overlap(citation.claim, plain)
    else:
        ev_spans, ev_terms, ev_empty, ev_trivial = (), (), False, False
    hl_terms = matched_terms(plain, query or citation.claim) if (query or citation.claim) else ()
    return CitationView(
        document_id=citation.document_id,
        chunk_id=citation.chunk_id,
        page_from=citation.page_from,
        page_to=citation.page_to,
        snippet=citation.snippet,
        snippet_plain=plain,
        source=citation.source,
        file_label=file_label(citation.source),
        block_ids=citation.block_ids,
        claim=citation.claim,
        document_title=citation.document_title,
        page_count=citation.page_count,
        table_row=TableRowView.from_window(citation.table_row),
        evidence_spans=tuple(TextSpan(start=start, end=end) for start, end in ev_spans),
        evidence_terms=ev_terms,
        evidence_empty=ev_empty,
        evidence_trivial=ev_trivial,
        highlight_terms=hl_terms,
    )


def present_answer(answer: Answer, *, query: str = "") -> AnswerView:
    """Project `Answer` for wire/UI consumption without mutating `ocrrag_core.Answer`."""
    attrs_dict = dict(answer.attrs)
    decision, options, t_id, t_num, t_to, t_subj = _extract_kuznitsa_fields(attrs_dict)
    return AnswerView(
        text=answer.text,
        body=_resolve_body(answer.text, answer.body, answer.citations),
        citations=tuple(present_citation(c, query=query) for c in answer.citations),
        grounding=answer.grounding,
        refused=answer.refused,
        steps=tuple(
            AgentStepView(
                step=step.step,
                kind=step.kind,
                query=step.query,
                hits=step.hits,
                duration_ms=getattr(step, "duration_ms", 0),
            )
            for step in answer.steps
        ),
        escalation=answer.escalation,
        attrs=attrs_dict,
        fragments_cut=answer_fragments_cut(answer.text, answer.attrs),
        truncated=bool(getattr(answer, "truncated", False)),
        decision=decision,
        clarify_options=options,
        ticket_id=t_id,
        ticket_number=t_num,
        ticket_email_to=t_to,
        ticket_email_subject=t_subj,
    )


def steps_by_answer(events: Sequence[Event]) -> dict[int, tuple[AgentStepView, ...]]:
    """Pair tool calls with results and attach them to the answer that follows."""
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
        decision, options, t_id, t_num, t_to, t_subj = _extract_kuznitsa_fields(dict(event.attrs))
        return SessionMessage(
            seq=event.seq,
            question_seq=_question_seq(event),
            role="assistant",
            text=event.text,
            ts=event.ts,
            citations=event.citations,
            body=_resolve_body(event.text, event.body, event.citations),
            steps=steps,
            grounding=event.grounding,
            refused=event.refused,
            escalation=event.escalation,
            attrs=event.attrs,
            fragments_cut=answer_fragments_cut(event.text, event.attrs),
            truncated=event.truncated,
            decision=decision,
            clarify_options=options,
            ticket_id=t_id,
            ticket_number=t_num,
            ticket_email_to=t_to,
            ticket_email_subject=t_subj,
        )
    return SessionMessage(
        seq=event.seq,
        role="user",
        text=event.text,
        ts=event.ts,
    )


def present_message(message: SessionMessage) -> SessionMessageView:
    """Convert internal `SessionMessage` to HTTP-facing `SessionMessageView`."""
    return SessionMessageView(
        seq=message.seq,
        question_seq=message.question_seq,
        role=message.role,
        text=message.text,
        ts=message.ts,
        citations=tuple(present_citation(c) for c in message.citations),
        body=message.body,
        steps=message.steps,
        grounding=message.grounding,
        refused=message.refused,
        escalation=message.escalation,
        attrs=message.attrs,
        fragments_cut=message.fragments_cut,
        truncated=message.truncated,
        decision=message.decision,
        clarify_options=message.clarify_options,
        ticket_id=message.ticket_id,
        ticket_number=message.ticket_number,
        ticket_email_to=message.ticket_email_to,
        ticket_email_subject=message.ticket_email_subject,
    )


__all__ = [
    "AgentStepView",
    "AnswerView",
    "CitationView",
    "SessionMessage",
    "SessionMessageView",
    "present_answer",
    "present_citation",
    "present_message",
    "steps_by_answer",
    "to_message",
]
