"""Answerer conformance: shape, non-empty text, citations only from given hits."""

from __future__ import annotations

from collections.abc import Sequence

from ..ports import Answerer
from ..types import Answer, AnswerOptions, Hit
from .plugin import check_plugin_identity


async def check_answerer(
    answerer: Answerer,
    hits: Sequence[Hit],
    *,
    query: str = "сколько стоит аренда",
    opts: AnswerOptions | None = None,
    seen_hits: Sequence[Hit] = (),
) -> None:
    """`seen_hits` are chunks found through the injected `deps["search"]`.

    The suite cannot observe the search facade, so an agentic plugin passes its tool
    results explicitly. Citations must stay inside everything the answerer saw.
    """
    check_plugin_identity("answerer", answerer)

    answer = await answerer.answer(query, hits, opts or AnswerOptions())
    assert isinstance(answer, Answer), "answerer must return Answer"
    assert answer.text.strip(), "answer text must be non-empty"
    allowed = {hit.chunk.id for hit in hits} | {hit.chunk.id for hit in seen_hits}
    cited = {citation.chunk_id for citation in answer.citations}
    assert cited <= allowed, f"answerer cited chunks it never saw: {sorted(cited - allowed)}"
    assert answer.grounding in ("answerer", "auto"), "grounding must be explicit"

    empty = await answerer.answer(query, [], opts or AnswerOptions())
    assert isinstance(empty, Answer), "answerer must handle an empty hit list"
