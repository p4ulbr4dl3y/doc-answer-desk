"""Turning a model reply, or a searcher's stop, into an `Answer`.

The loop decides *when* a turn ends; this module decides what the turn ended with. They are
separate because the two modes (ADR-0070) differ only here: `mode: answer` reads citations out of
the text and honours `ОТКАЗ:`, `mode: search` hands over the window and a boolean. Keeping the two
shapes next to each other is what makes the difference visible - and what stops the searcher's
handoff from quietly growing a refusal detector it does not need.

Nothing here talks to the network or mutates the message list, so every rule below is testable on
a `Reply` and a dict of hits.
"""

from __future__ import annotations

import json
import logging
from collections.abc import Mapping
from typing import Any

from ocrrag_core import Answer, AnswerOptions, Citation, Hit
from ocrrag_lib_answer import (
    HitSelection,
    selection_attrs,
    answer_body,
    citation,
    citation_markers,
    parse_verdict,
    resolve_citations,
    strip_citation_markers,
    strip_tool_markup,
)
from ocrrag_lib_llm import Reply, ToolCall

from .settings import AgentSettings
from .stats import Stats

log = logging.getLogger(__name__)

REFUSAL_FALLBACK = "В найденных фрагментах нет ответа на этот вопрос."
# The plugin's own placeholder for "the model returned nothing usable". It lives here and not in
# `lib-answer`: it is this plugin's failure text, and a shared constant would tie two products'
# wording together.
EMPTY_ANSWER = "Не удалось сформулировать ответ по найденным фрагментам."
# A searcher stops because the window is ready, and says only that. The text below is the
# handoff marker, not an answer: whoever owns the answer rewrites it from the window.
HANDOFF_TEXT = "Найдены фрагменты, отвечающие на вопрос."
FINISH_ARGS_PROMPT = (
    "error: finish_search takes exactly one argument, `found`, a boolean. "
    'Send {"found": true} if the shown fragments answer the question, {"found": false} if not.'
)


def shape_answer(
    settings: AgentSettings,
    reply: Reply,
    seen: Mapping[str, Hit],
    earlier: Mapping[str, Citation],
    opts: AnswerOptions,
    stats: Stats,
    *,
    selection: HitSelection | None = None,
) -> Answer:
    """The answer mode's ending: text, citations, refusal, truncation."""
    text, stripped_markup = strip_tool_markup(reply.content.strip())
    if stripped_markup:
        log.warning("%s: dropped a textual tool call from the final answer", settings.model)
    truncated = reply.finish_reason == "length"
    # A refusal is a field, never a wording (ADR-0113): `mode: search` never asks for the
    # verdict, so its answers carry `refused=None` - "the searcher does not know" - and the
    # text is passed through as written instead of being sniffed for a marker.
    verdict: bool | None = None
    if settings.json_verdict:
        parsed = parse_verdict(text)
        if parsed is None:
            log.warning("%s: json verdict missing, the answer keeps refused=None", settings.model)
        else:
            text, verdict = parsed
    markers = citation_markers(text)
    citations = resolve_citations(markers, seen, history=earlier, text=text)[: opts.max_citations]
    refused = verdict
    if refused:
        citations = []
        text = strip_citation_markers(text).strip() or REFUSAL_FALLBACK

    if not text:
        text = EMPTY_ANSWER

    # `text` is the log; the reader gets the laid-out body (ADR-0078). Truncation is the
    # typed flag below, not a bracket inside the sentence.
    return Answer(
        text=text,
        citations=tuple(citations),
        body=answer_body(text, citations),
        grounding="answerer",
        refused=refused,
        truncated=truncated,
        attrs=attrs(
            settings,
            stats,
            citations="model" if citations else "none",
            tool_markup="stripped" if stripped_markup else "none",
            history_citations=len(earlier),
            selection=selection,
        ),
    )


def handoff_answer(
    settings: AgentSettings,
    seen: Mapping[str, Hit],
    earlier: Mapping[str, Citation],
    opts: AnswerOptions,
    *,
    reason: str,
    stats: Stats,
    selection: HitSelection | None = None,
) -> Answer:
    """The searcher's ending: the window, and the one word the searcher said about it.

    `text` is a marker, not an answer. In `mode: search` the answer is written by whoever owns
    the answer, from this window; the fragments travel as citations (bounded by the caller's
    `max_citations`) and as `window_ids`, which is the full ordered list. A model that stopped
    without saying `found` leaves `refused=None`: "the window may or may not hold the answer" is
    a fact about the searcher, and inventing a side is how a refusal gets the wrong label.
    """
    window = list(seen.values())
    citations = tuple(citation(hit) for hit in window[: opts.max_citations])
    if reason == "not-found":
        text, refused = REFUSAL_FALLBACK, True
    else:
        text, refused = HANDOFF_TEXT, (False if reason == "found" else None)
    return Answer(
        text=text,
        citations=citations,
        grounding="answerer",
        refused=refused,
        attrs=attrs(
            settings,
            stats,
            citations="search" if citations else "none",
            tool_markup="none",
            history_citations=len(earlier),
            selection=selection,
            extra={
                "handoff": reason,
                "window_ids": ",".join(hit.chunk.id for hit in window),
                "window_size": str(len(window)),
                "steps_taken": str(stats.steps_taken),
            },
        ),
    )


def attrs(
    settings: AgentSettings,
    stats: Stats,
    *,
    citations: str,
    tool_markup: str,
    history_citations: int,
    extra: Mapping[str, str] | None = None,
    selection: HitSelection | None = None,
) -> dict[str, str]:
    """Diagnostics shared by both endings; `extra` is the mode-specific part."""
    return {
        **(selection_attrs(selection) if selection is not None else {}),
        "llm_calls": str(stats.llm_calls),
        "tool_calls": str(stats.tool_calls),
        "tool_calls_rejected": str(stats.tool_calls_rejected),
        "searches": str(stats.searches),
        "duplicate_searches": str(stats.duplicate_searches),
        "history_citations": str(history_citations),
        "citations": citations,
        "tool_markup": tool_markup,
        "prompt_tokens": str(stats.prompt_tokens),
        "completion_tokens": str(stats.completion_tokens),
        "cached_tokens": str(stats.cached_tokens),
        "reasoning_tokens": str(stats.reasoning_tokens),
        "reasoning_chars": str(stats.reasoning_chars),
        "cost_usd": f"{stats.cost_usd:.8f}" if stats.priced else "",
        "list_cost_usd": f"{stats.list_cost_usd:.8f}" if stats.priced else "",
        "deadline": "hit" if stats.deadline_hit else "none",
        "model": settings.model,
        "mode": settings.mode,
        **(extra or {}),
    }


def parse_finish(call: ToolCall) -> tuple[str, bool | None]:
    """Parse the searcher's stop: the tool message to record, and its verdict if it is valid.

    `None` means the arguments were unusable and the loop keeps going, so a model that emits
    `{"found": "yes"}` is told what the tool takes instead of being credited with a stop it never
    made.
    """
    try:
        raw = json.loads(call.arguments)
    except ValueError as exc:
        return f"error: tool arguments are not JSON: {_short(exc)}", None
    if not isinstance(raw, dict):
        return "error: tool arguments must be an object", None
    unknown: Any = set(raw) - {"found"}
    if unknown:
        return f"error: unknown arguments {sorted(unknown)}; {FINISH_ARGS_PROMPT}", None
    found = raw.get("found")
    if not isinstance(found, bool):
        return FINISH_ARGS_PROMPT, None
    return "поиск завершён", found


def _short(exc: BaseException) -> str:
    return str(exc).replace("\n", " ")[:200]


__all__ = [
    "EMPTY_ANSWER",
    "FINISH_ARGS_PROMPT",
    "HANDOFF_TEXT",
    "REFUSAL_FALLBACK",
    "attrs",
    "handoff_answer",
    "parse_finish",
    "shape_answer",
]
