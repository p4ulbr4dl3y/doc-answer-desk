"""Walking skeleton: plain pipeline over fake plugins, no I/O, no network."""

from __future__ import annotations

from collections.abc import Sequence

import pytest
from helpers import DOC_TEXT, DOC_URI, make_registry, make_spec
from ocrrag_core import (
    Answer,
    AnswerCompleted,
    AnswerDelta,
    AnswerOptions,
    Block,
    CapabilityMismatch,
    Citation,
    ConfigError,
    Hit,
    HitsFound,
    Pipeline,
    ProgressEvent,
    RawDoc,
    RetrieveOptions,
    SourceRef,
    StageOptions,
    StepStarted,
)
from ocrrag_core.testing import FakeAnswerer, FakeConnector, FakeEmbedder, FakeOcr, FakeStore


async def test_ingest_then_ask():
    pipeline = await Pipeline.build(make_spec(), make_registry())
    try:
        doc = await pipeline.ingest(SourceRef(uri=DOC_URI))
        assert len(doc.pages) == 2
        assert doc.id

        store: FakeStore = pipeline.part("store")
        indexed = await store.count(pipeline.namespace)
        assert indexed > 0

        answer = await pipeline.ask("какая оплата")
        assert answer.text
        assert answer.citations, "answer must carry citations"
        assert answer.citations[0].document_id == doc.id
        assert answer.citations[0].snippet
    finally:
        await pipeline.aclose()


async def test_ingest_is_idempotent():
    pipeline = await Pipeline.build(make_spec(), make_registry())
    try:
        await pipeline.ingest(SourceRef(uri=DOC_URI))
        store: FakeStore = pipeline.part("store")
        first = await store.count(pipeline.namespace)
        await pipeline.ingest(SourceRef(uri=DOC_URI))
        assert await store.count(pipeline.namespace) == first, "re-ingest duplicated chunks"
    finally:
        await pipeline.aclose()


async def test_raw_doc_bypasses_connector():
    spec = make_spec(without=("connector",))
    pipeline = await Pipeline.build(spec, make_registry())
    try:
        raw = RawDoc(uri="inline", data=DOC_TEXT.encode(), media_type="text/plain")
        doc = await pipeline.ingest(raw)
        assert doc.content_hash
    finally:
        await pipeline.aclose()


async def test_incomplete_ingest_pipeline_fails_at_build():
    """Fail fast: an ingest stage without a store is a composition error, not a runtime one."""
    with pytest.raises(CapabilityMismatch, match="incomplete"):
        await Pipeline.build(make_spec(without=("store",)), make_registry())


async def test_dim_mismatch_fails_at_build():
    with pytest.raises(CapabilityMismatch, match="dim"):
        await Pipeline.build(make_spec(), make_registry(store={"fake": lambda: FakeStore(dim=4)}))


async def test_store_dim_may_be_known_only_after_setup():
    """pgvector reports dim from its settings, not from the class: build must wait for setup()."""

    class LateDimStore(FakeStore):
        def __init__(self) -> None:
            super().__init__(dim=0)

        async def setup(self, config, deps):
            await super().setup(config, deps)
            self.dim = 8

    pipeline = await Pipeline.build(make_spec(), make_registry(store={"fake": LateDimStore}))
    try:
        assert pipeline.part("store").dim == pipeline.part("embedder").dim
        await pipeline.ingest(SourceRef(uri=DOC_URI))
        assert await pipeline.part("store").count(pipeline.namespace) > 0
    finally:
        await pipeline.aclose()


async def test_dim_mismatch_after_setup_fails_and_closes_created_plugins():
    created: dict[str, FakeStore] = {}

    class WrongDimStore(FakeStore):
        def __init__(self) -> None:
            super().__init__(dim=0)

        async def setup(self, config, deps):
            await super().setup(config, deps)
            self.dim = 4

    def factory():
        created["store"] = WrongDimStore()
        return created["store"]

    with pytest.raises(CapabilityMismatch, match="dim"):
        await Pipeline.build(make_spec(), make_registry(store={"fake": factory}))
    assert created["store"].closed is True, "failed post-setup rule must close created plugins"


async def test_composition_rules_fail_before_any_setup():
    touched: list[str] = []

    class RecordingStore(FakeStore):
        async def setup(self, config, deps):
            touched.append("store")
            await super().setup(config, deps)

    with pytest.raises(CapabilityMismatch, match="incomplete"):
        await Pipeline.build(
            make_spec(without=("embedder",)),
            make_registry(store={"fake": RecordingStore}),
        )
    assert touched == [], "structural rules must fail before expensive setup"


async def test_answerer_context_window_is_checked_up_front():
    with pytest.raises(CapabilityMismatch, match="context"):
        await Pipeline.build(
            make_spec(),
            make_registry(answerer={"fake": lambda: FakeAnswerer(context_window=5)}),
        )


async def test_hybrid_mode_requires_lexical_index():
    class DenseOnlyStore(FakeStore):
        search_lexical = None  # type: ignore[assignment]

    with pytest.raises(CapabilityMismatch, match="LexicalIndex"):
        await Pipeline.build(
            make_spec(options=StageOptions(retrieve=RetrieveOptions(k=3, mode="hybrid"))),
            make_registry(store={"fake": DenseOnlyStore}),
        )


async def test_hybrid_mode_fuses_dense_and_lexical():
    spec = make_spec(options=StageOptions(retrieve=RetrieveOptions(k=3, mode="hybrid")))
    pipeline = await Pipeline.build(spec, make_registry())
    try:
        await pipeline.ingest(SourceRef(uri=DOC_URI))
        answer = await pipeline.ask("аренда")
        assert answer.citations
        assert len({c.chunk_id for c in answer.citations}) == len(answer.citations), (
            "duplicate hits"
        )
    finally:
        await pipeline.aclose()


async def test_close_closes_every_stage():
    pipeline = await Pipeline.build(make_spec(), make_registry())
    await pipeline.ingest(SourceRef(uri=DOC_URI))
    await pipeline.aclose()
    for port in ("ocr", "chunker", "embedder", "store", "answerer"):
        assert pipeline.part(port).closed is True, f"{port} not closed"


async def test_embedder_dim_is_what_store_sees():
    pipeline = await Pipeline.build(make_spec(), make_registry())
    try:
        assert pipeline.part("embedder").dim == pipeline.part("store").dim
        assert isinstance(pipeline.part("embedder"), FakeEmbedder)
    finally:
        await pipeline.aclose()


async def test_sources_enumerates_the_connector_corpus():
    registry = make_registry(
        connector={"fake": lambda: FakeConnector({"b.txt": b"b", "a.txt": b"a"})}
    )
    pipeline = await Pipeline.build(make_spec(), registry)
    try:
        refs = await pipeline.sources()
    finally:
        await pipeline.aclose()

    assert [ref.uri for ref in refs] == ["a.txt", "b.txt"]


async def test_sources_sorts_and_deduplicates_what_the_connector_yields():
    class NoisyConnector(FakeConnector):
        async def discover(self):
            for uri in ("z.txt", "a.txt", "z.txt"):
                yield SourceRef(uri=uri)

    pipeline = await Pipeline.build(make_spec(), make_registry(connector={"fake": NoisyConnector}))
    try:
        refs = await pipeline.sources()
    finally:
        await pipeline.aclose()

    assert [ref.uri for ref in refs] == ["a.txt", "z.txt"]


async def test_fetch_raw_returns_bytes_without_indexing_them():
    pipeline = await Pipeline.build(make_spec(), make_registry())
    try:
        raw = await pipeline.fetch_raw(SourceRef(uri=DOC_URI))
        stats = await pipeline.document_stats()
    finally:
        await pipeline.aclose()

    assert raw.data == DOC_TEXT.encode()
    assert stats == (), "a viewer read must not create an index entry"


async def test_sources_without_a_connector_is_a_config_error():
    pipeline = await Pipeline.build(make_spec(without=("connector",)), make_registry())
    try:
        with pytest.raises(ConfigError, match="no 'connector' stage"):
            await pipeline.sources()
    finally:
        await pipeline.aclose()


async def test_ask_retrieves_the_requested_window():
    """`k` is the pool depth, `candidates` may widen it; neither changes stored bytes."""

    class RecordingStore(FakeStore):
        def __init__(self) -> None:
            super().__init__()
            self.depths: list[int] = []

        async def query(self, ns, vec, k, flt=None):  # type: ignore[no-untyped-def]
            self.depths.append(k)
            return await super().query(ns, vec, k, flt)

    store = RecordingStore()
    pipeline = await Pipeline.build(make_spec(), make_registry(store={"fake": lambda: store}))
    try:
        await pipeline.ingest(SourceRef(uri=DOC_URI))
        await pipeline.ask("аренда", k=2)
        await pipeline.ask("аренда", k=2, candidates=5)
        await pipeline.ask("аренда")
    finally:
        await pipeline.aclose()

    assert store.depths == [2, 5, 3], "spec retrieve.k is the default, candidates widens"


async def test_ingest_names_the_document_from_its_own_heading():
    """The title is data: the OCR typed a block, the pipeline stored it once (ADR-0032)."""

    class TitledOcr(FakeOcr):
        async def to_document(self, raw):  # type: ignore[no-untyped-def]
            doc = await super().to_document(raw)
            first = doc.pages[0]
            heading = Block(id="title-1", type="title", text="  Договор аренды\n № 42 ")
            page = first.model_copy(update={"blocks": (heading, *first.blocks)})
            return doc.model_copy(update={"pages": (page, *doc.pages[1:])})

    pipeline = await Pipeline.build(make_spec(), make_registry(ocr={"fake": TitledOcr}))
    try:
        result = await pipeline.ingest_document(SourceRef(uri=DOC_URI))
        stats = await pipeline.document_stats()
    finally:
        await pipeline.aclose()

    assert result.document.title == "Договор аренды № 42"
    assert [stat.title for stat in stats] == ["Договор аренды № 42"]


async def test_ingest_reports_each_stage_it_is_about_to_run():
    """A job can say "распознавание" while OCR is minutes long, without a port change."""
    pipeline = await Pipeline.build(make_spec(with_contextualizer=True), make_registry())
    seen: list[str] = []
    try:
        await pipeline.ingest_document(SourceRef(uri=DOC_URI), progress=seen.append)
    finally:
        await pipeline.aclose()

    assert seen == ["ocr", "chunking", "contextualizer", "embedding", "indexing"]


async def test_ingest_skips_a_stage_that_is_not_configured():
    pipeline = await Pipeline.build(make_spec(), make_registry())
    seen: list[str] = []
    try:
        await pipeline.ingest_document(SourceRef(uri=DOC_URI), progress=seen.append)
    finally:
        await pipeline.aclose()

    assert seen == ["ocr", "chunking", "embedding", "indexing"]


async def test_a_batch_reports_the_sequence_for_every_document():
    """The stage is per document: a batch restarts at OCR, it does not accumulate."""
    other = "doc-2"
    registry = make_registry(
        connector={
            "fake": lambda: FakeConnector({DOC_URI: DOC_TEXT.encode(), other: DOC_TEXT.encode()})
        }
    )
    pipeline = await Pipeline.build(make_spec(), registry)
    seen: list[str] = []
    try:
        for uri in (DOC_URI, other):
            await pipeline.ingest_document(SourceRef(uri=uri), progress=seen.append)
    finally:
        await pipeline.aclose()

    assert seen == ["ocr", "chunking", "embedding", "indexing"] * 2


class _SearchingAnswerer(FakeAnswerer):
    """Reports two searches, the way the agent plugin does, and nothing else."""

    async def answer(self, query: str, hits: Sequence[Hit], opts: AnswerOptions) -> Answer:
        sink = opts.progress
        assert sink is not None, "the pipeline must always install a collector"
        fragment = tuple(
            Citation(
                document_id=found.chunk.document_id,
                chunk_id=found.chunk.id,
                page_from=found.chunk.page_from,
                page_to=found.chunk.page_to,
                snippet=found.chunk.text[:40],
            )
            for found in hits[:1]
        )
        for step, term in enumerate(("штраф", "оплата"), 1):
            sink(StepStarted(step=step, kind="tool_search", query=term))
            sink(
                HitsFound(
                    step=step,
                    kind="tool_search",
                    query=term,
                    hits=fragment,
                    duration_ms=step * 10,
                )
            )
        return Answer(text=f"итог по {query}")


async def test_two_searches_become_two_ordered_steps_without_a_listener():
    """`Answer.steps` belongs to the core: a plugin reports, the answer keeps the list."""
    pipeline = await Pipeline.build(
        make_spec(), make_registry(answerer={"fake": _SearchingAnswerer})
    )
    try:
        await pipeline.ingest(SourceRef(uri=DOC_URI))
        answer = await pipeline.ask("аренда")
    finally:
        await pipeline.aclose()

    assert [(step.step, step.kind, step.query, step.hits) for step in answer.steps] == [
        (1, "tool_search", "штраф", 1),
        (2, "tool_search", "оплата", 1),
    ]
    assert [step.duration_ms for step in answer.steps] == [10, 20]


async def test_a_listener_sees_each_step_then_the_completed_answer():
    """The same sink serves a live screen now and SSE later: events end with the answer."""
    events: list[ProgressEvent] = []
    pipeline = await Pipeline.build(
        make_spec(), make_registry(answerer={"fake": _SearchingAnswerer})
    )
    try:
        await pipeline.ingest(SourceRef(uri=DOC_URI))
        answer = await pipeline.ask("аренда", progress=events.append)
    finally:
        await pipeline.aclose()

    assert [type(event) for event in events] == [
        StepStarted,
        HitsFound,
        StepStarted,
        HitsFound,
        AnswerCompleted,
    ]
    completed = events[-1]
    assert isinstance(completed, AnswerCompleted)
    assert completed.answer.steps == answer.steps
    fragments = [event for event in events if isinstance(event, HitsFound)]
    assert [len(event.hits) for event in fragments] == [1, 1]


class _StreamingAnswerer(FakeAnswerer):
    """Writes two fragments, the way a streaming answerer does."""

    async def answer(self, query: str, hits: Sequence[Hit], opts: AnswerOptions) -> Answer:
        sink = opts.progress
        assert sink is not None
        sink(AnswerDelta(text="Штраф "))
        sink(AnswerDelta(text="500"))
        return Answer(text="Штраф 500")


async def test_text_deltas_reach_the_listener_but_never_become_steps():
    """A live screen appends text; `Answer.steps` stays a list of moves."""
    events: list[ProgressEvent] = []
    pipeline = await Pipeline.build(
        make_spec(), make_registry(answerer={"fake": _StreamingAnswerer})
    )
    try:
        await pipeline.ingest(SourceRef(uri=DOC_URI))
        answer = await pipeline.ask("штраф", progress=events.append)
    finally:
        await pipeline.aclose()

    assert [event.text for event in events if isinstance(event, AnswerDelta)] == [
        "Штраф ",
        "500",
    ]
    assert answer.text == "Штраф 500"
    assert answer.steps == ()
    completed = events[-1]
    assert isinstance(completed, AnswerCompleted)
    assert completed.answer.text == "Штраф 500"
