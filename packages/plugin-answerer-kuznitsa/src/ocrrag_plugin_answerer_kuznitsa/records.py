"""Answer attributes and private trace records, kept out of the answerer's control flow."""

from __future__ import annotations

import json
from collections.abc import Mapping, Sequence
from typing import Any

from ocrrag_core import Citation
from ocrrag_lib_answer import HitSelection, selection_attrs

from ._chat import _Stats


def answer_attrs(
    *,
    stats: _Stats,
    selection: HitSelection,
    history_citations: int,
    citations: Sequence[Citation],
    stripped_markup: bool,
    json_verdict: bool,
    decision: str,
    clarify_rounds: int,
    model: str,
    rewritten_queries: int,
    focus_documents: int,
    options: Sequence[str],
    missing_topic: str,
    guard_tripped: str,
    verdict_citations: int,
    repair_used: bool,
) -> dict[str, str]:
    """The `attrs` a caller and the eval harness read: no secrets, no prompt text."""
    attrs: dict[str, str] = {
        "llm_calls": str(stats.llm_calls),
        **selection_attrs(selection),
        "history_citations": str(history_citations),
        "citations": "model" if citations else "none",
        "tool_markup": "stripped" if stripped_markup else "none",
        "context_overflow": "true" if stats.context_overflow else "false",
        "verdict": "json" if json_verdict else "plain",
        "decision": decision,
        "clarify_rounds": str(clarify_rounds),
        "prompt_tokens": str(stats.prompt_tokens),
        "completion_tokens": str(stats.completion_tokens),
        "cached_tokens": str(stats.cached_tokens),
        "reasoning_tokens": str(stats.reasoning_tokens),
        "reasoning_chars": str(stats.reasoning_chars),
        "cost_usd": f"{stats.cost_usd:.8f}" if stats.priced else "",
        "list_cost_usd": f"{stats.list_cost_usd:.8f}" if stats.priced else "",
        "model": model,
        "rewritten_queries": str(rewritten_queries),
        "focus_documents": str(focus_documents) if focus_documents else "",
    }
    if options:
        attrs["clarify_options"] = json.dumps(list(options), ensure_ascii=False)
    if missing_topic:
        attrs["missing_topic"] = missing_topic
    if guard_tripped:
        attrs["guard_tripped"] = guard_tripped
    if verdict_citations:
        attrs["verdict_citations"] = str(verdict_citations)
    if repair_used:
        attrs["citation_repair"] = "used"
    return attrs


def trace_record(
    *,
    trace_meta: Mapping[str, Any],
    query: str,
    effective_query: str,
    decision: str,
    options: Sequence[str],
    missing_topic: str,
    guard_tripped: str,
    citations: Sequence[Citation],
) -> dict[str, Any]:
    """One private entry: ids and decisions only, never the question's full text twice."""
    return {
        **trace_meta,
        "query": query,
        "effective_query": effective_query,
        "decision": decision,
        "clarify_options": list(options),
        "missing_topic": missing_topic,
        "guard_tripped": guard_tripped,
        "cited_chunks": [c.chunk_id for c in citations],
    }
