"""Agentic RAG: same ports, loop inside the answerer, budget enforced by the core."""

from __future__ import annotations

import logging

import anyio
import pytest
from helpers import DOC_URI, make_registry, make_spec
from ocrrag_core import (
    Answer,
    AnswerOptions,
    BudgetOptions,
    Citation,
    DeadlineExceeded,
    Hit,
    Pipeline,
    SourceRef,
    StageOptions,
    StoreFilter,
    Turn,
    hash_spec,
)
from ocrrag_core.pipeline_answer import intersect_filters
from ocrrag_core.testing import (
    FakeAgentAnswerer,
    FakeAnswerer,
    FakeConnector,
    FakeSettings,
)
from pydantic import BaseModel, ConfigDict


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


async def test_ask_reuses_hits_without_a_second_search():
    pipeline = await Pipeline.build(make_spec(), make_registry())
    try:
        await pipeline.ingest(SourceRef(uri=DOC_URI))
        hits = await pipeline.retrieve("оплата")

        async def no_search(*args: object, **kwargs: object) -> object:
            raise AssertionError("ask retrieved again despite explicit hits")

        pipeline.retrieve = no_search  # type: ignore[method-assign]
        answer = await pipeline.ask("оплата", hits=hits)
        assert answer.text, "the answerer still ran on the passed hits"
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

    options = StageOptions(
        budget=BudgetOptions(deadline_s=0.01),
        chunk=make_spec().options.chunk,
        retrieve=make_spec().options.retrieve,
    )
    spec = make_spec(options=options)
    pipeline = await Pipeline.build(spec, make_registry(answerer={"fake": SlowAnswerer}))
    try:
        await pipeline.ingest(SourceRef(uri=DOC_URI))
        with pytest.raises(DeadlineExceeded):
            await pipeline.ask("оплата")
    finally:
        await pipeline.aclose()


async def test_budget_defaults_are_generous_but_finite():
    budget = BudgetOptions()
    assert budget.deadline_s == 120.0
    assert budget.stage_deadline_s == 300.0


class _TurnBudgetSettings(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    turn_budget_s: float = 45.0


async def test_a_declared_turn_budget_raises_the_core_deadline(caplog: pytest.LogCaptureFixture):
    """The global deadline must not kill a loop that declared a longer turn budget."""

    class SlowAnswerer(FakeAnswerer):
        settings_model = _TurnBudgetSettings

        async def answer(self, query, hits, opts) -> Answer:  # type: ignore[override]
            await anyio.sleep(0.2)
            return Answer(text="успел")

    base = make_spec()
    options = StageOptions(
        budget=BudgetOptions(deadline_s=0.01),
        chunk=base.options.chunk,
        retrieve=base.options.retrieve,
    )
    spec = make_spec(options=options)
    stages = tuple(
        stage.model_copy(update={"config": {"turn_budget_s": 5.0}})
        if stage.port == "answerer"
        else stage
        for stage in spec.stages
    )
    spec = spec.model_copy(update={"stages": stages})
    pipeline = await Pipeline.build(spec, make_registry(answerer={"fake": SlowAnswerer}))
    try:
        await pipeline.ingest(SourceRef(uri=DOC_URI))
        with caplog.at_level(logging.WARNING):
            answer = await pipeline.ask("оплата")
    finally:
        await pipeline.aclose()

    assert answer.text == "успел", "0.01s deadline was raised to the declared 5s budget"
    assert any("turn_budget_s=5" in record.message for record in caplog.records), (
        "the mismatch is surfaced, not silently swallowed"
    )


async def test_history_is_not_part_of_pipeline_hash():
    spec = make_spec()
    with_history = spec.model_copy(
        update={
            "options": spec.options.model_copy(
                update={
                    "answer": spec.options.answer.model_copy(
                        update={"history": (Turn(role="user", text="прошлый вопрос"),)}
                    )
                }
            )
        }
    )
    assert hash_spec(spec) == hash_spec(with_history), "chat turns must not change the index"


def test_trace_path_is_not_part_of_pipeline_hash():
    spec = make_spec()
    stages = tuple(
        stage.model_copy(update={"config": {"trace_path": "/tmp/turn-log.jsonl"}})
        if stage.port == "answerer"
        else stage
        for stage in spec.stages
    )
    traced = spec.model_copy(update={"stages": stages})
    assert hash_spec(spec) == hash_spec(traced), "a diagnostic sink must not re-index"


def test_turn_keeps_earlier_evidence():
    citation = Citation(
        document_id="d", chunk_id="d:2", page_from=3, page_to=3, snippet="штраф 500"
    )
    turn = Turn(role="assistant", text="Штраф 500 [d:2]", citations=(citation,))
    assert turn.citations == (citation,)


async def test_ask_passes_history_to_answerer():
    class HistoryAnswerer(FakeAnswerer):
        history: tuple[Turn, ...] = ()

        async def answer(self, query, hits, opts) -> Answer:  # type: ignore[override]
            self.history = opts.history
            return await super().answer(query, hits, opts)

    answerer = HistoryAnswerer()
    pipeline = await Pipeline.build(make_spec(), make_registry(answerer={"fake": lambda: answerer}))
    try:
        await pipeline.ingest(SourceRef(uri=DOC_URI))
        history = (
            Turn(role="user", text="какая оплата"),
            Turn(role="assistant", text="оплата ежемесячно [d:0]"),
        )
        await pipeline.ask("а штраф?", history=history)
        assert answerer.history == history

        await pipeline.ask("ещё вопрос")
        assert answerer.history == (), "history comes from the request, not from the spec"
    finally:
        await pipeline.aclose()


TWO_DOCS = {
    "doc-a": "аренда помещения оплата по договору".encode(),
    "doc-b": "секретная инструкция оплата чужих счетов".encode(),
}


def _two_doc_registry(answerer: FakeAgentAnswerer):
    return make_registry(
        connector={"fake": lambda: FakeConnector(TWO_DOCS)},
        answerer={"fake": lambda: answerer},
    )


async def test_agent_tool_search_stays_inside_the_request_filter():
    class RecordingAgent(FakeAgentAnswerer):
        def __init__(self) -> None:
            super().__init__()
            self.seen: list[Hit] = []
            self.opts: AnswerOptions | None = None

        async def answer(self, query, hits, opts) -> Answer:  # type: ignore[override]
            self.opts = opts
            assert self._search is not None
            self.seen.extend(await self._search(query, 10))
            return await super().answer(query, hits, opts)

    agent = RecordingAgent()
    pipeline = await Pipeline.build(make_spec(), _two_doc_registry(agent))
    try:
        doc_a = await pipeline.ingest(SourceRef(uri="doc-a"))
        doc_b = await pipeline.ingest(SourceRef(uri="doc-b"))
        unfiltered = await pipeline.retrieve("оплата", k=10)
        assert {hit.chunk.document_id for hit in unfiltered} == {doc_a.id, doc_b.id}

        await pipeline.ask("оплата", StoreFilter(document_ids=(doc_a.id,)))
        assert agent.seen, "the tool search did not run"
        assert {hit.chunk.document_id for hit in agent.seen} == {doc_a.id}
        assert agent.opts is not None
        assert agent.opts.flt == StoreFilter(document_ids=(doc_a.id,))
    finally:
        await pipeline.aclose()


async def test_agent_tool_cannot_widen_the_filter_by_naming_another_document():
    class ForeignAgent(FakeAgentAnswerer):
        def __init__(self) -> None:
            super().__init__()
            self.foreign = ""
            self.found: list[Hit] = []

        async def answer(self, query, hits, opts) -> Answer:  # type: ignore[override]
            assert self._search is not None
            self.found = await self._search(query, 10, StoreFilter(document_ids=(self.foreign,)))
            return Answer(text=f"foreign={len(self.found)}")

    agent = ForeignAgent()
    pipeline = await Pipeline.build(make_spec(), _two_doc_registry(agent))
    try:
        doc_a = await pipeline.ingest(SourceRef(uri="doc-a"))
        doc_b = await pipeline.ingest(SourceRef(uri="doc-b"))
        agent.foreign = doc_b.id
        answer = await pipeline.ask("оплата", StoreFilter(document_ids=(doc_a.id,)))
        assert agent.found == [], "a tool call must not read a document outside the filter"
        assert answer.text == "foreign=0"
    finally:
        await pipeline.aclose()


def test_filter_intersection_narrows_ids_and_merges_attrs():
    left = StoreFilter(document_ids=("a", "b"), attrs={"tenant": "x"})
    right = StoreFilter(document_ids=("b", "c"), attrs={"year": "2024"})
    assert intersect_filters(left, right) == StoreFilter(
        document_ids=("b",), attrs={"tenant": "x", "year": "2024"}
    )
    assert intersect_filters(left, StoreFilter(document_ids=("c",))) is None
    assert intersect_filters(left, StoreFilter(attrs={"tenant": "y"})) is None
