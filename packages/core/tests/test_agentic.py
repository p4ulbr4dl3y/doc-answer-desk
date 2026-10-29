"""Agentic RAG: same ports, loop inside the answerer, budget enforced by the core."""

from __future__ import annotations

import anyio
import pytest
from helpers import DOC_URI, make_registry, make_spec
from ocrrag_core import (
    Answer,
    AnswerOptions,
    BudgetOptions,
    DeadlineExceeded,
    Pipeline,
    SourceRef,
    StageOptions,
)
from ocrrag_core.testing import FakeAgentAnswerer, FakeAnswerer, FakeSettings


async def test_agentic_answerer_uses_injected_search():
    pipeline = await Pipeline.build(
        make_spec(), make_registry(answerer={"fake": FakeAgentAnswerer})
    )
    try:
        await pipeline.ingest(SourceRef(uri=DOC_URI))
        answer = await pipeline.ask("договор аренды")
        agent: FakeAgentAnswerer = pipeline.part("answerer")
        assert agent.searches, "core did not inject deps['search']"
        assert answer.text.startswith("agent[")
        assert answer.citations, "agentic answer must still be citation-mapped"
    finally:
        await pipeline.aclose()


async def test_plain_and_agentic_share_the_same_spec_shape():
    plain = await Pipeline.build(make_spec(), make_registry())
    agentic = await Pipeline.build(make_spec(), make_registry(answerer={"fake": FakeAgentAnswerer}))
    try:
        for pipeline in (plain, agentic):
            await pipeline.ingest(SourceRef(uri=DOC_URI))
            answer = await pipeline.ask("оплата")
            assert answer.citations
        assert plain.part("answerer").name != agentic.part("answerer").name
    finally:
        await plain.aclose()
        await agentic.aclose()


async def test_core_enforces_deadline():
    class SlowAnswerer(FakeAnswerer):
        name = "slow"
        settings_model = FakeSettings

        async def answer(self, query, hits, opts) -> Answer:  # type: ignore[override]
            await anyio.sleep(0.5)
            return Answer(text="too late")

    spec = make_spec(
        options=StageOptions(
            chunk=make_spec().options.chunk,
            retrieve=make_spec().options.retrieve,
            answer=AnswerOptions(budget=BudgetOptions(deadline_s=0.01)),
        )
    )
    pipeline = await Pipeline.build(spec, make_registry(answerer={"fake": SlowAnswerer}))
    try:
        await pipeline.ingest(SourceRef(uri=DOC_URI))
        with pytest.raises(DeadlineExceeded):
            await pipeline.ask("оплата")
    finally:
        await pipeline.aclose()


async def test_budget_defaults_are_generous_but_finite():
    assert AnswerOptions().budget.deadline_s == 120.0
    assert AnswerOptions().budget.max_llm_calls == 8
