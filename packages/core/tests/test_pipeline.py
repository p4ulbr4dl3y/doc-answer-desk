"""Walking skeleton: plain pipeline over fake plugins, no I/O, no network."""

from __future__ import annotations

from collections.abc import Sequence

import pytest
from helpers import DOC_TEXT, DOC_URI, default_options, make_registry, make_spec
from ocrrag_core import (
    Answer,
    AnswerCompleted,
    AnswerDelta,
    AnswerOptions,
    BBox,
    Block,
    Capabilities,
    CapabilityMismatch,
    ChunkOptions,
    Citation,
    ConfigError,
    Hit,
    HitsFound,
    IngestEvent,
    IngestNoticeKind,
    IngestStage,
    OcrOptions,
    Pipeline,
    PipelineSpec,
    ProgressEvent,
    RawDoc,
    RetrieveOptions,
    SourceRef,
    StageOptions,
    StageRef,
    StepStarted,
    StoreFilter,
)
from ocrrag_core.corrections import PageVersion, page_fingerprint
from ocrrag_core.rules import (
    ContextFits,
    DimMatch,
    IngestCompleteness,
    OcrOptionsSupported,
    QueryCompleteness,
    _int_or_none,
)
from ocrrag_core.testing import (
    FakeAnswerer,
    FakeConnector,
    FakeEmbedder,
    FakeOcr,
    FakeRetriever,
    FakeStore,
)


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
    """`k` cuts the result, `retrieve.k` is the pool, `candidates` overrides it."""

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

    assert store.depths == [3, 5, 3], "k does not shrink the pool; candidates overrides it"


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
    seen: list[IngestEvent] = []
    try:
        await pipeline.ingest_document(SourceRef(uri=DOC_URI), progress=seen.append)
    finally:
        await pipeline.aclose()

    assert [event.stage for event in seen] == [
        IngestStage.OCR,
        IngestStage.CHUNKING,
        IngestStage.CONTEXTUALIZER,
        IngestStage.EMBEDDING,
        IngestStage.INDEXING,
    ]


async def test_ingest_skips_a_stage_that_is_not_configured():
    pipeline = await Pipeline.build(make_spec(), make_registry())
    seen: list[IngestEvent] = []
    try:
        await pipeline.ingest_document(SourceRef(uri=DOC_URI), progress=seen.append)
    finally:
        await pipeline.aclose()

    assert [event.stage for event in seen] == [
        IngestStage.OCR,
        IngestStage.CHUNKING,
        IngestStage.EMBEDDING,
        IngestStage.INDEXING,
    ]


async def test_a_batch_reports_the_sequence_for_every_document():
    """The stage is per document: a batch restarts at OCR, it does not accumulate."""
    other = "doc-2"
    registry = make_registry(
        connector={
            "fake": lambda: FakeConnector({DOC_URI: DOC_TEXT.encode(), other: DOC_TEXT.encode()})
        }
    )
    pipeline = await Pipeline.build(make_spec(), registry)
    seen: list[IngestEvent] = []
    try:
        for uri in (DOC_URI, other):
            await pipeline.ingest_document(SourceRef(uri=uri), progress=seen.append)
    finally:
        await pipeline.aclose()

    assert [event.stage for event in seen] == [
        IngestStage.OCR,
        IngestStage.CHUNKING,
        IngestStage.EMBEDDING,
        IngestStage.INDEXING,
    ] * 2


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


class _ReReadingOcr(FakeOcr):
    """Reads the same file differently on a later pass, the way a changed engine would.

    `round` is set by the test: a real re-read is the same bytes through a new model, and the
    only way to see what happens to a correction is to make the second reading differ.
    """

    round = 1

    async def to_document(self, raw: RawDoc):
        doc = await super().to_document(raw)
        if type(self).round == 1:
            return doc
        pages = tuple(
            page.model_copy(
                update={
                    "blocks": tuple(
                        block.model_copy(update={"text": f"{block.text} (перечитано)"})
                        for block in page.blocks
                    )
                }
            )
            for page in doc.pages
        )
        return doc.model_copy(update={"pages": pages})


async def test_a_re_read_keeps_the_page_a_person_corrected():
    """Clause 4 and clause 18: a re-read replaces what the machine said, not what a person did."""
    _ReReadingOcr.round = 1
    pipeline = await Pipeline.build(make_spec(), make_registry(ocr={"fake": _ReReadingOcr}))
    try:
        first = await pipeline.ingest_document(SourceRef(uri=DOC_URI))
        stored = await pipeline.document(first.document.id)
        assert stored is not None
        corrected_page = stored.pages[0]
        version = PageVersion(
            document_id=stored.id,
            page=corrected_page.model_copy(
                update={"blocks": (Block(id="human-1", text="исправлено человеком"),)}
            ),
            revision=1,
            machine_hash=page_fingerprint(corrected_page),
        )
        _ReReadingOcr.round = 2
        seen: list[IngestEvent] = []
        result = await pipeline.ingest_document(
            SourceRef(uri=DOC_URI),
            progress=seen.append,
            versions_for=lambda _id: (version,),
            keep_corrected=stored,
        )
        again = await pipeline.document(stored.id)
    finally:
        await pipeline.aclose()

    assert result.kept_pages == (0,)
    notice = next(event.notice for event in seen if event.notice is not None)
    assert notice.kind == IngestNoticeKind.KEPT_CORRECTED
    assert notice.count == 1
    assert again is not None
    # The machine may only replace what is still the machine's: page 0 was not re-read.
    assert [block.text for block in again.pages[0].blocks] == [
        block.text for block in corrected_page.blocks
    ]
    # The page nobody corrected took the new reading.
    assert all("(перечитано)" in block.text for block in again.pages[1].blocks)
    # And the person's page is what the index holds, not the machine's text.
    assert any("исправлено человеком" in chunk.text for chunk in result.chunks)


async def test_a_re_read_keeps_a_title_a_person_typed():
    """A re-read is not a reason to lose a rename (titles are data, ADR-0033)."""
    _ReReadingOcr.round = 1
    pipeline = await Pipeline.build(make_spec(), make_registry(ocr={"fake": _ReReadingOcr}))
    try:
        first = await pipeline.ingest_document(SourceRef(uri=DOC_URI), title="Мой договор")
        assert first.document.title == "Мой договор"
        stored = await pipeline.document(first.document.id)
        _ReReadingOcr.round = 2
        result = await pipeline.ingest_document(
            SourceRef(uri=DOC_URI),
            title=stored.title,
            versions_for=None,
            keep_corrected=stored,
        )
    finally:
        await pipeline.aclose()

    assert result.document.title == "Мой договор"


async def test_a_re_read_of_one_page_leaves_the_other_pages_alone():
    pipeline = await Pipeline.build(make_spec(), make_registry())
    try:
        first = await pipeline.ingest_document(SourceRef(uri=DOC_URI))
        stored = await pipeline.document(first.document.id)
        assert stored is not None
        result = await pipeline.reread_page(
            stored.id, 1, "совсем другая строка".encode(), versions_for=lambda _id: ()
        )
        again = await pipeline.document(stored.id)
    finally:
        await pipeline.aclose()

    assert again is not None
    assert [block.text for block in again.pages[1].blocks] == ["совсем другая строка"]
    assert [block.text for block in again.pages[0].blocks] == [
        block.text for block in stored.pages[0].blocks
    ]
    # A page's size belongs to the page: a block read from a raster in another frame would
    # carry boxes measured against the wrong one.
    assert (again.pages[1].width, again.pages[1].height) == (
        stored.pages[1].width,
        stored.pages[1].height,
    )
    assert any("совсем другая строка" in chunk.text for chunk in result.chunks)


class _RasterOcr(FakeOcr):
    """Answers in the frame of the image it was given, and the second image is downscaled."""

    round = 1

    async def to_document(self, raw: RawDoc):
        doc = await super().to_document(raw)
        # The same line, in the frame the caller sent: a page rasterised large comes back
        # large, a page downscaled to `max_side` comes back small.
        scale = 1 if type(self).round == 1 else 0.5
        page = doc.pages[0].model_copy(
            update={
                "width": 1700 * scale,
                "height": 2400 * scale,
                "blocks": (
                    Block(
                        id="raster-1",
                        text="строка из растра",
                        bbox=BBox(
                            x0=170 * scale,
                            y0=240 * scale,
                            x1=1360 * scale,
                            y1=300 * scale,
                        ),
                    ),
                ),
            }
        )
        return doc.model_copy(update={"pages": (page,)})


async def test_a_page_read_from_a_smaller_raster_keeps_the_page_s_own_units():
    """The engine answers in pixels of what it was given; the page is kept in its own units.

    Copying the boxes across unscaled is invisible on the editing screen — it shows no
    geometry — and only surfaces where the boxes are used: the chunker orders blocks by
    geometry, so a box a thousand units off re-reads the page in a different order.
    """
    _RasterOcr.round = 1
    pipeline = await Pipeline.build(make_spec(), make_registry(ocr={"fake": _RasterOcr}))
    try:
        first = await pipeline.ingest_document(SourceRef(uri=DOC_URI))
        stored = await pipeline.document(first.document.id)
        assert stored is not None
        assert stored.pages[0].blocks[0].bbox == BBox(x0=170, y0=240, x1=1360, y1=300)
        _RasterOcr.round = 2
        result = await pipeline.reread_page(
            stored.id, 0, b"half-size-png", versions_for=lambda _id: ()
        )
    finally:
        await pipeline.aclose()

    page = result.document.pages[0]
    # Half the raster, twice the scale: the line lands where it already was.
    assert (page.width, page.height) == (stored.pages[0].width, stored.pages[0].height)
    assert page.blocks[0].bbox == BBox(x0=170, y0=240, x1=1360, y1=300)


async def test_a_re_read_of_a_page_that_is_not_there_says_so():
    pipeline = await Pipeline.build(make_spec(), make_registry())
    try:
        first = await pipeline.ingest_document(SourceRef(uri=DOC_URI))
        with pytest.raises(ConfigError, match="has no page"):
            await pipeline.reread_page(first.document.id, 9, b"x", versions_for=lambda _id: ())
        with pytest.raises(ConfigError, match="not in the store"):
            await pipeline.reread_page("nope", 0, b"x", versions_for=lambda _id: ())
    finally:
        await pipeline.aclose()


async def test_reindex_keeps_a_tag_searchable():
    """A tag is a filter on chunks, so a rebuild must put it back on every chunk (store@7)."""
    pipeline = await Pipeline.build(make_spec(), make_registry())
    try:
        first = await pipeline.ingest_document(SourceRef(uri=DOC_URI))
        document_id = first.document.id
        await pipeline.update_document_meta(document_id, attrs={"project": "alpha"})
        assert await pipeline.retrieve("аренда", flt=StoreFilter(attrs={"project": "alpha"})), (
            "the tag must be searchable before the rebuild"
        )

        await pipeline.reindex_document(document_id, versions_for=lambda _id: ())

        hits = await pipeline.retrieve("аренда", flt=StoreFilter(attrs={"project": "alpha"}))
        stored = await pipeline.document(document_id)
    finally:
        await pipeline.aclose()

    assert hits, "reindex dropped the tag from every chunk"
    assert all(hit.chunk.attrs.get("project") == "alpha" for hit in hits)
    assert stored is not None
    assert stored.attrs.get("project") == "alpha"


async def test_reindex_renames_from_a_corrected_title_block():
    """A corrected heading is the document's name unless an uploader typed one (ADR-0032)."""

    class TitledOcr(FakeOcr):
        async def to_document(self, raw):  # type: ignore[no-untyped-def]
            doc = await super().to_document(raw)
            first = doc.pages[0]
            heading = Block(id="title-1", type="title", text="Договор аренды")
            page = first.model_copy(update={"blocks": (heading, *first.blocks)})
            return doc.model_copy(update={"pages": (page, *doc.pages[1:])})

    pipeline = await Pipeline.build(make_spec(), make_registry(ocr={"fake": TitledOcr}))
    try:
        first = await pipeline.ingest_document(SourceRef(uri=DOC_URI))
        stored = await pipeline.document(first.document.id)
        assert stored is not None
        page = stored.pages[0]
        corrected_page = page.model_copy(
            update={
                "blocks": tuple(
                    block.model_copy(update={"text": "Новый договор"})
                    if block.type == "title"
                    else block
                    for block in page.blocks
                )
            }
        )
        version = PageVersion(
            document_id=stored.id,
            page=corrected_page,
            revision=1,
            machine_hash=page_fingerprint(page),
        )

        await pipeline.reindex_document(stored.id, versions_for=lambda _id: (version,))
        after = await pipeline.document(stored.id)
    finally:
        await pipeline.aclose()

    assert after is not None
    assert after.title == "Новый договор"
    assert after.title_source == "ocr"


async def test_reread_page_keeps_the_reading_order_the_engine_declared():
    """PP-StructureV3 emits blocks in reading order; `ordered=True` is not a guess to undo."""

    class OrderedOcr(FakeOcr):
        async def to_document(self, raw):  # type: ignore[no-untyped-def]
            doc = await super().to_document(raw)
            pages = tuple(page.model_copy(update={"ordered": True}) for page in doc.pages)
            return doc.model_copy(update={"pages": pages})

    pipeline = await Pipeline.build(make_spec(), make_registry(ocr={"fake": OrderedOcr}))
    try:
        first = await pipeline.ingest_document(SourceRef(uri=DOC_URI))
        stored = await pipeline.document(first.document.id)
        assert stored is not None
        assert stored.pages[0].ordered is True

        await pipeline.reread_page(stored.id, 0, b"page", versions_for=lambda _id: ())
        after = await pipeline.document(stored.id)
    finally:
        await pipeline.aclose()

    assert after is not None
    assert after.pages[0].ordered is True, "a re-read dropped the engine's reading order"


# --- capability rules ------------------------------------------------------
# `rules.py` states the contract as "appending a check here plus one test". Each block
# below is a claim a plugin can make that the pipeline must refuse before it spends money:
# a rule without a test is a claim nobody verified.


class _TerminalAnswerer:
    """A hop in the escalation chain that is not an answerer at all."""

    name = "terminal"


def test_ingest_completeness_missing_stages():
    with pytest.raises(CapabilityMismatch, match="ingest pipeline is incomplete, missing stages"):
        IngestCompleteness().apply(make_spec(), {"ocr": FakeOcr()})


async def test_a_query_pipeline_needs_something_to_search():
    """`dim-match` and the answerer are present, but nothing can be retrieved."""
    with pytest.raises(CapabilityMismatch, match=r"store.*retriever"):
        await Pipeline.build(
            make_spec(without=("connector", "ocr", "chunker", "store")),
            make_registry(),
        )


def test_query_completeness_missing_query_stages():
    with pytest.raises(CapabilityMismatch, match=r"query pipeline is incomplete, missing stages"):
        QueryCompleteness().apply(make_spec(), {"answerer": FakeAnswerer(), "store": FakeStore()})


def test_query_completeness_without_store_and_without_retriever():
    with pytest.raises(
        CapabilityMismatch, match=r"query pipeline needs a 'store' or a 'retriever'"
    ):
        QueryCompleteness().apply(
            make_spec(), {"answerer": FakeAnswerer(), "embedder": FakeEmbedder()}
        )


async def test_a_query_pipeline_accepts_retriever_without_store():
    spec = PipelineSpec(
        corpus="test",
        corpus_version="v1",
        options=default_options(),
        stages=(
            StageRef(port="embedder", plugin="fake"),
            StageRef(port="retriever", plugin="fake"),
            StageRef(port="answerer", plugin="fake"),
        ),
    )
    pipeline = await Pipeline.build(spec, make_registry())
    try:
        assert pipeline.part("retriever") is not None
        assert pipeline.part("store") is None
    finally:
        await pipeline.aclose()


def test_query_completeness_accepts_retriever_without_store():
    QueryCompleteness().apply(
        make_spec(),
        {"answerer": FakeAnswerer(), "embedder": FakeEmbedder(), "retriever": FakeRetriever()},
    )


def test_query_completeness_accepts_store_without_retriever():
    QueryCompleteness().apply(
        make_spec(),
        {"answerer": FakeAnswerer(), "embedder": FakeEmbedder(), "store": FakeStore()},
    )


def test_dim_match_needs_a_real_store_not_just_a_key_in_the_mapping():
    """The registry already rejects an impostor; the rule is the second gate for a part that
    arrives some other way, so it must refuse a store-shaped object that is not a `Store`."""

    class NotAStore:
        dim = 8

    class FakeEmbedderPart:
        dim = 8

    with pytest.raises(CapabilityMismatch, match="real embedder and store"):
        DimMatch().apply(make_spec(), {"embedder": FakeEmbedderPart(), "store": NotAStore()})


def test_dim_match_rejects_non_plugin_store():
    class NotAStore:
        dim = 8

    with pytest.raises(CapabilityMismatch, match="real embedder and store"):
        DimMatch().apply(make_spec(), {"embedder": FakeEmbedder(), "store": NotAStore()})


def test_dim_match_rejects_non_plugin_embedder():
    class NotAnEmbedder:
        dim = 8

    with pytest.raises(CapabilityMismatch, match="real embedder and store"):
        DimMatch().apply(make_spec(), {"embedder": NotAnEmbedder(), "store": FakeStore()})


def test_dim_match_compares_the_two_declared_dims():
    class Store8:
        name = "eight"
        dim = 8

    class Embedder4:
        name = "four"
        dim = 4

    # A rule that only checked `isinstance` would let a 4-dim embedder write into an
    # 8-dim store and fail at the first insert instead of at build time.
    assert Store8.dim == 8
    with pytest.raises(CapabilityMismatch):
        DimMatch().apply(make_spec(), {"embedder": Embedder4(), "store": Store8()})


def test_ocr_options_supported_rejects_non_plugin_ocr():
    class NotAnOcr:
        name = "not_ocr"

    with pytest.raises(CapabilityMismatch, match="ocr-options-supported needs a real OCR engine"):
        OcrOptionsSupported().apply(make_spec(), {"ocr": NotAnOcr()})


def test_ocr_options_supported_rejects_unsupported_bbox():
    class FlatOcr(FakeOcr):
        capabilities = FakeOcr.capabilities.model_copy(update={"bbox": False})

    with pytest.raises(CapabilityMismatch, match="bbox requested"):
        OcrOptionsSupported().apply(make_spec(), {"ocr": FlatOcr()})


def test_ocr_options_supported_rejects_unsupported_tables():
    class TextOnlyOcr(FakeOcr):
        capabilities = FakeOcr.capabilities.model_copy(update={"tables": False})

    options = StageOptions(ocr=OcrOptions(tables=True))
    with pytest.raises(CapabilityMismatch, match="tables requested"):
        OcrOptionsSupported().apply(make_spec(options=options), {"ocr": TextOnlyOcr()})


def test_ocr_options_supported_rejects_unsupported_languages():
    class RussianOnlyOcr(FakeOcr):
        capabilities = FakeOcr.capabilities.model_copy(update={"languages": ("ru",)})

    options = StageOptions(ocr=OcrOptions(languages=("ru", "de")))
    with pytest.raises(CapabilityMismatch, match="languages"):
        OcrOptionsSupported().apply(make_spec(options=options), {"ocr": RussianOnlyOcr()})


async def test_an_engine_without_bbox_cannot_be_asked_for_boxes():
    class FlatOcr(FakeOcr):
        capabilities = FakeOcr.capabilities.model_copy(update={"bbox": False})

    with pytest.raises(CapabilityMismatch, match="bbox requested"):
        await Pipeline.build(make_spec(), make_registry(ocr={"fake": FlatOcr}))


async def test_an_engine_without_tables_cannot_be_asked_for_tables():
    class TextOnlyOcr(FakeOcr):
        capabilities = FakeOcr.capabilities.model_copy(update={"tables": False})

    options = StageOptions(ocr=OcrOptions(tables=True))
    with pytest.raises(CapabilityMismatch, match="tables requested"):
        await Pipeline.build(make_spec(options=options), make_registry(ocr={"fake": TextOnlyOcr}))


async def test_a_language_the_engine_never_declared_is_refused():
    class RussianOnlyOcr(FakeOcr):
        capabilities = FakeOcr.capabilities.model_copy(update={"languages": ("ru",)})

    options = StageOptions(ocr=OcrOptions(languages=("ru", "de")))
    with pytest.raises(CapabilityMismatch, match="languages"):
        await Pipeline.build(
            make_spec(options=options), make_registry(ocr={"fake": RussianOnlyOcr})
        )


async def test_respect_layout_needs_an_engine_that_has_a_layout():
    """A flat engine would silently ignore the chunks that asked to keep structure."""

    class FlatOcr(FakeOcr):
        capabilities = FakeOcr.capabilities.model_copy(update={"layout": False})

    options = StageOptions(chunk=ChunkOptions(max_tokens=6, respect_layout=True))
    with pytest.raises(CapabilityMismatch, match="respect_layout"):
        await Pipeline.build(make_spec(options=options), make_registry(ocr={"fake": FlatOcr}))


def test_respect_layout_without_chunker_is_ignored():
    class FlatOcr(FakeOcr):
        capabilities = FakeOcr.capabilities.model_copy(update={"layout": False})

    options = StageOptions(chunk=ChunkOptions(max_tokens=6, respect_layout=True))
    OcrOptionsSupported().apply(make_spec(options=options), {"ocr": FlatOcr()})


def test_every_answerer_in_the_escalation_chain_must_be_an_answerer():
    """A deeper hop fails on its own call, after the first answer was already paid for.

    The registry rejects such a plugin when it is created, so this guards the part mapping
    itself: `ContextFits` walks the whole chain, not only the primary answerer.
    """

    class Echo:
        name = "echo"
        capabilities = FakeAnswerer.capabilities

    spec = make_spec()
    with pytest.raises(CapabilityMismatch, match="needs a real answerer"):
        ContextFits().apply(spec, {"answerer": FakeAnswerer(), "answerer:deep": Echo()})


def test_context_fits_rejects_non_answerer_primary():
    with pytest.raises(
        CapabilityMismatch, match=r"context-fits needs a real answerer, got answerer\b"
    ):
        ContextFits().apply(make_spec(), {"answerer": _TerminalAnswerer()})


def test_context_fits_rejects_non_answerer_in_escalation_chain():
    with pytest.raises(
        CapabilityMismatch, match=r"context-fits needs a real answerer, got answerer:second"
    ):
        ContextFits().apply(
            make_spec(),
            {"answerer": FakeAnswerer(), "answerer:second": _TerminalAnswerer()},
        )


def test_context_fits_skips_an_answerer_that_declares_no_window():
    """`context_window` is optional: an engine that cannot say gets no estimate, not a crash."""
    assert _int_or_none(None) is None
    assert _int_or_none("not a number") is None
    assert _int_or_none("4096") == 4096

    class Windowless(FakeAnswerer):
        capabilities = Capabilities(extra={})

    ContextFits().apply(make_spec(), {"answerer": Windowless()})
