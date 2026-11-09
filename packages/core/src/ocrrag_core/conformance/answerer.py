"""Answerer conformance: shape, non-empty text, citations only from given hits."""

from __future__ import annotations

import re
from collections.abc import Sequence

from ..ports import Answerer
from ..types import AgentStep, Answer, AnswerOptions, Hit, PriorAttempt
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
    # Flags are typed data, not strings in `attrs`: a client branches on them, and an
    # answerer that does not report a refusal leaves it absent instead of guessing.
    assert answer.refused in (None, True, False), "refused must be a bool or None"
    assert isinstance(answer.truncated, bool), "truncated must be a bool"
    assert isinstance(answer.steps, tuple), "steps must be a tuple"
    assert all(isinstance(step, AgentStep) for step in answer.steps), (
        "every step must be an AgentStep"
    )
    # A citation carries the blocks of its chunk, so a viewer can highlight the scan
    # rather than guess at the text. The field is additive, so an empty list is legal
    # for a legacy chunk without blocks; a chunk with blocks must be copied verbatim.
    chunks = {hit.chunk.id: hit.chunk for hit in (*hits, *seen_hits)}
    for item in answer.citations:
        chunk = chunks.get(item.chunk_id)
        assert chunk is not None, f"answerer cited a chunk it never saw: {item.chunk_id}"
        assert item.document_id == chunk.document_id, (
            f"citation {item.chunk_id} names document {item.document_id!r}, "
            f"not {chunk.document_id!r}"
        )
        assert (item.page_from, item.page_to) == (chunk.page_from, chunk.page_to), (
            f"citation {item.chunk_id} points at pages "
            f"{item.page_from}..{item.page_to}, not {chunk.page_from}..{chunk.page_to}"
        )
        if chunk.block_ids:
            assert item.block_ids == chunk.block_ids, (
                f"citation {item.chunk_id} lost its blocks: "
                f"{item.block_ids!r} != {chunk.block_ids!r}"
            )
        # A claim is the sentence of the answer that leaned on this chunk, so it has to be
        # in the answer. An empty claim is legal: an auto-citation quotes no sentence, and a
        # citation carried over from an earlier turn keeps what it had. One the text does
        # not contain is an answerer inventing its own evidence.
        if item.claim:
            assert _flatten(item.claim) in _flatten(answer.text), (
                f"citation {item.chunk_id} claims a sentence the answer never said: {item.claim!r}"
            )

    # The reader's body: every number it points at exists, and the prose holds no marker —
    # a hash a reader cannot open is exactly what `body` exists to remove (ADR-0078). An
    # empty body is legal: an answerer that lays nothing out leaves the client on `text`.
    if answer.body:
        prose = "".join(part.text for part in answer.body if part.kind == "text")
        assert not _MARKER.search(prose), (
            "an answer body must not carry chunk markers: they belong in the log"
        )
        for part in answer.body:
            if part.kind == "citation":
                assert 1 <= part.number <= len(answer.citations), (
                    f"answer body points at citation {part.number}, "
                    f"and the answer has {len(answer.citations)}"
                )

    empty = await answerer.answer(query, [], opts or AnswerOptions())
    assert isinstance(empty, Answer), "answerer must handle an empty hit list"

    # Escalation is additive (ADR-0035): the first answerer never sets `escalation`, and
    # every answerer must survive being handed a prior attempt it may ignore. A plugin
    # that crashes here would break the deep search only after the first answer was paid
    # for, which is the worst place to discover it.
    assert answer.escalation is None, "an answerer never reports an escalation it did not run"
    prior = PriorAttempt(
        refusal_text="в найденных фрагментах нет ответа",
        chunk_ids=tuple(sorted(allowed)),
        queries=(query,),
    )
    again = await answerer.answer(
        query, hits, (opts or AnswerOptions()).model_copy(update={"prior": prior})
    )
    assert isinstance(again, Answer), "answerer must return Answer when given a prior attempt"
    assert again.text.strip(), "answer text must be non-empty when a prior attempt is given"
    # Citations are not bounded here: a deeper answerer is expected to search and cite
    # fragments the first pass never saw. Only the return shape is the contract.
    assert again.refused in (None, True, False), "refused must be a bool or None"
    assert again.escalation is None, "an answerer never reports an escalation it did not run"


_MARKER = re.compile(r"\[[^\[\]\s]+\]")


def _flatten(text: str) -> str:
    """Text with its whitespace collapsed: a claim is a sentence, not a line break."""
    return re.sub(r"\s+", " ", text).strip()
