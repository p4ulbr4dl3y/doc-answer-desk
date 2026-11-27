"""Foundation invariants: composition, namespace, atomicity, budgets, provenance."""

from __future__ import annotations

from typing import Any

import anyio
import pytest
from helpers import DOC_URI, factories, make_registry, make_spec
from ocrrag_core import (
    Answer,
    AnswerOptions,
    BudgetOptions,
    CapabilityMismatch,
    ChunkOptions,
    ConfigError,
    DeadlineExceeded,
    EmbedFailed,
    Pipeline,
    Registry,
    RerankOptions,
    RetrieveOptions,
    RetryOptions,
    SourceRef,
    StageOptions,
    StageRef,
    registry_with,
)
from ocrrag_core.errors import PermanentError, TransientError
from ocrrag_core.stage_kinds import validate_structure
from ocrrag_core.testing import (
    FakeAnswerer,
    FakeChunker,
    FakeConnector,
    FakeEmbedder,
    FakeOcr,
    FakeStore,
    RecordingTracer,
)
from pydantic import ValidationError

# --- composition -----------------------------------------------------------


def test_unknown_stage_port_is_rejected():
    spec = make_spec(extra=("nonexistent",))
    with pytest.raises(ConfigError, match="unknown stage port"):
        validate_structure(spec)


def test_stage_order_is_enforced():
    spec = make_spec()
    reordered = spec.model_copy(
        update={"stages": (StageRef(port="store", plugin="fake"), *spec.stages)}
    )
    with pytest.raises(ConfigError, match="must come after"):
        validate_structure(reordered)


def test_duplicate_stage_is_rejected():
    spec = make_spec()
    duplicated = spec.model_copy(
        update={"stages": (*spec.stages, StageRef(port="ocr", plugin="fake"))}
    )
    with pytest.raises(ConfigError, match="duplicate stage"):
        validate_structure(duplicated)


# --- lifecycle -------------------------------------------------------------


def _tracking_registry(fail_setup: bool = False) -> tuple[Registry, list[Any]]:
    """Registry whose factories record every instance, so closing is observable."""

    class FailingSetup(FakeEmbedder):
        async def setup(self, config, deps) -> None:  # type: ignore[override]
            raise RuntimeError("setup failed")

    created: list[Any] = []

    def track(factory: Any) -> Any:
        def make() -> Any:
            plugin = factory()
            created.append(plugin)
            return plugin

        return make

    embedder = {"fake": FailingSetup} if fail_setup else {"fake": FakeEmbedder}
    table = {
        port: {name: track(factory) for name, factory in items.items()}
        for port, items in factories(embedder=embedder).items()
    }
    return registry_with(table), created


async def test_setup_failure_closes_every_created_plugin():
    """A build that dies halfway must not leak the plugins it already built."""
    registry, created = _tracking_registry(fail_setup=True)
    with pytest.raises(RuntimeError, match="setup failed"):
        await Pipeline.build(make_spec(), registry)
    assert len(created) == len(make_spec().stages)
    assert [plugin.name for plugin in created if not plugin.closed] == []


async def test_rule_failure_closes_created_plugins():
    """`before_setup` runs after creation, so its failure owns the cleanup too."""
    registry, created = _tracking_registry()
    with pytest.raises(CapabilityMismatch):
        await Pipeline.build(make_spec(without=("embedder", "store")), registry)
    assert len(created) == len(make_spec(without=("embedder", "store")).stages)
    assert [plugin.name for plugin in created if not plugin.closed] == []


# --- namespace -------------------------------------------------------------


async def test_namespace_is_derived_from_embedding_space_and_index():
    pipeline = await Pipeline.build(make_spec(), make_registry())
    try:
        assert pipeline.namespace.startswith("test_v1_fake_8_"), pipeline.namespace
        assert pipeline.namespace.endswith(pipeline.index_hash[:8])
    finally:
        await pipeline.aclose()


async def test_query_only_changes_keep_the_index_but_change_runtime_identity():
    """A new answerer is a new pipeline, not a reason to reindex."""
    spec = make_spec()
    swapped_spec = spec.model_copy(
        update={
            "stages": tuple(
                StageRef(port=stage.port, plugin="other", config=stage.config)
                if stage.port == "answerer"
                else stage
                for stage in spec.stages
            )
        }
    )
    plain = await Pipeline.build(spec, make_registry())
    swapped = await Pipeline.build(swapped_spec, make_registry(answerer={"other": FakeAnswerer}))
    try:
        assert plain.namespace == swapped.namespace
        assert plain.index_hash == swapped.index_hash
        assert plain.pipeline_hash != swapped.pipeline_hash
    finally:
        await plain.aclose()
        await swapped.aclose()


async def test_a_stage_label_does_not_move_the_namespace():
    """`id` and `escalate_to` describe the query path, so they must not invalidate a store.

    They do not reach the stored bytes; hashing the whole `StageRef` made removing one
    unused field look like a corpus change and silently pointed the API at an empty
    namespace.
    """
    spec = make_spec()
    labelled = spec.model_copy(
        update={
            "stages": tuple(
                stage.model_copy(update={"id": "primary"}) if stage.port == "answerer" else stage
                for stage in spec.stages
            )
        }
    )
    a = await Pipeline.build(spec, make_registry())
    b = await Pipeline.build(labelled, make_registry())
    try:
        assert a.index_hash == b.index_hash
        assert a.namespace == b.namespace
    finally:
        await a.aclose()
        await b.aclose()


def test_quality_knobs_have_no_default_in_the_model():
    """`rrf_k` and `top_n` are quality decisions: a spec states them, the model does not guess."""
    with pytest.raises(ValidationError, match="rrf_k"):
        RetrieveOptions(k=40, mode="hybrid")
    with pytest.raises(ValidationError, match="top_n"):
        RerankOptions()


async def test_retrieval_options_do_not_move_the_namespace():
    dense = StageOptions(chunk=make_spec().options.chunk, retrieve=RetrieveOptions(k=3, rrf_k=60))
    broad = StageOptions(chunk=make_spec().options.chunk, retrieve=RetrieveOptions(k=40, rrf_k=60))
    a = await Pipeline.build(make_spec(options=dense), make_registry())
    b = await Pipeline.build(make_spec(options=broad), make_registry())
    try:
        assert a.namespace == b.namespace
    finally:
        await a.aclose()
        await b.aclose()


async def test_different_options_give_a_different_namespace():
    options_a = StageOptions(chunk=ChunkOptions(max_tokens=6, overlap=2, min_tokens=1))
    options_b = StageOptions(chunk=ChunkOptions(max_tokens=200, overlap=10, min_tokens=1))
    a = await Pipeline.build(make_spec(options=options_a), make_registry())
    b = await Pipeline.build(make_spec(options=options_b), make_registry())
    try:
        assert a.namespace != b.namespace, "chunking change must not reuse the old index"
    finally:
        await a.aclose()
        await b.aclose()


async def test_retrieve_rejects_more_than_one_query_vector():
    """One query, one vector: anything else is a broken embedder, not a ranking hint."""

    class DoublingEmbedder(FakeEmbedder):
        async def embed(self, texts, opts, *, kind="document"):  # type: ignore[override]
            return await super().embed([*texts, *texts], opts, kind=kind)

    pipeline = await Pipeline.build(make_spec(), make_registry(embedder={"fake": DoublingEmbedder}))
    try:
        with pytest.raises(EmbedFailed, match="one query"):
            await pipeline.retrieve("аренда")
    finally:
        await pipeline.aclose()


# --- atomicity -------------------------------------------------------------


async def test_failed_replace_keeps_the_old_document():
    class ExplodingStore(FakeStore):
        async def replace_document(  # type: ignore[override]
            self, ns, document_id, items, *, source: str = "", document=None
        ) -> None:
            if document_id:
                raise TransientError("disk on fire")
            await super().replace_document(ns, document_id, items, source=source, document=document)

    options = StageOptions(
        retry=RetryOptions(transient=0),
        chunk=make_spec().options.chunk,
        retrieve=make_spec().options.retrieve,
    )
    pipeline = await Pipeline.build(
        make_spec(options=options), make_registry(store={"fake": ExplodingStore})
    )
    try:
        with pytest.raises(TransientError):
            await pipeline.ingest(SourceRef(uri=DOC_URI))
        assert await pipeline.part("store").count(pipeline.namespace) == 0
    finally:
        await pipeline.aclose()


# --- budgets and retries ---------------------------------------------------


async def test_transient_errors_are_retried():
    class FlakyEmbedder(FakeEmbedder):
        def __init__(self) -> None:
            super().__init__()
            self.failures = 1

        async def embed(self, texts, opts, *, kind="document"):  # type: ignore[override]
            if self.failures:
                self.failures -= 1
                raise TransientError("temporary")
            return await super().embed(texts, opts, kind=kind)

    options = StageOptions(
        retry=RetryOptions(transient=1, backoff_s=0.0),
        chunk=make_spec().options.chunk,
        retrieve=make_spec().options.retrieve,
    )
    pipeline = await Pipeline.build(
        make_spec(options=options), make_registry(embedder={"fake": FlakyEmbedder})
    )
    try:
        await pipeline.ingest(SourceRef(uri=DOC_URI))
        assert await pipeline.part("store").count(pipeline.namespace) > 0
    finally:
        await pipeline.aclose()


def test_embed_failure_is_permanent():
    """A 4xx or a wrong dim cannot be fixed by a retry, so the core must not spend the budget."""
    assert issubclass(EmbedFailed, PermanentError)
    assert not issubclass(EmbedFailed, TransientError)


async def test_permanent_errors_are_not_retried():
    class BrokenOcr(FakeOcr):
        def __init__(self) -> None:
            super().__init__()
            self.calls = 0

        async def to_document(self, raw):  # type: ignore[override]
            self.calls += 1
            raise ValueError("permanent")

    pipeline = await Pipeline.build(make_spec(), make_registry(ocr={"fake": BrokenOcr}))
    try:
        with pytest.raises(ValueError, match="permanent"):
            await pipeline.ingest(SourceRef(uri=DOC_URI))
        assert pipeline.part("ocr").calls == 1
    finally:
        await pipeline.aclose()


async def test_stage_deadline_is_enforced():
    class SlowEmbedder(FakeEmbedder):
        async def embed(self, texts, opts, *, kind="document"):  # type: ignore[override]
            await anyio.sleep(0.5)
            return await super().embed(texts, opts, kind=kind)

    options = StageOptions(
        budget=BudgetOptions(stage_deadline_s=0.01),
        chunk=make_spec().options.chunk,
        retrieve=make_spec().options.retrieve,
    )
    pipeline = await Pipeline.build(
        make_spec(options=options), make_registry(embedder={"fake": SlowEmbedder})
    )
    try:
        with pytest.raises(DeadlineExceeded):
            await pipeline.ingest(SourceRef(uri=DOC_URI))
    finally:
        await pipeline.aclose()


# --- observability ---------------------------------------------------------


async def test_every_stage_call_is_traced():
    tracer = RecordingTracer()
    pipeline = await Pipeline.build(make_spec(), make_registry(), tracer=tracer)
    try:
        await pipeline.ingest(SourceRef(uri=DOC_URI))
        await pipeline.ask("аренда")
    finally:
        await pipeline.aclose()
    for expected in (
        "pipeline.ingest",
        "stage.ocr.to_document",
        "stage.chunker.chunk",
        "stage.embedder.embed",
        "stage.store.replace_document",
        "pipeline.ask",
        "stage.store.query",
        "stage.answerer.answer",
    ):
        assert expected in tracer.names, f"missing span {expected}: {tracer.names}"


# --- provenance ------------------------------------------------------------


async def test_hit_score_kind_is_never_ambiguous():
    pipeline = await Pipeline.build(make_spec(extra=("reranker",)), make_registry())
    try:
        await pipeline.ingest(SourceRef(uri=DOC_URI))
        hits = await pipeline.retrieve("аренда")
        assert hits
        assert all(hit.score_kind == "rerank" for hit in hits)
    finally:
        await pipeline.aclose()


async def test_hits_and_citations_carry_the_document_uri_not_the_plugin_name():
    class SourcedStore(FakeStore):
        """FakeStore that reports the uri, like the pgvector store does."""

        async def query(self, ns, vec, k, flt=None):  # type: ignore[no-untyped-def]
            hits = await super().query(ns, vec, k, flt)
            return [
                hit.model_copy(
                    update={"source": self._sources.get((ns, hit.chunk.document_id), "")}
                )
                for hit in hits
            ]

    pipeline = await Pipeline.build(
        make_spec(extra=("reranker",)), make_registry(store={"fake": SourcedStore})
    )
    try:
        await pipeline.ingest(SourceRef(uri=DOC_URI))
        hits = await pipeline.retrieve("аренда")
        assert hits
        assert all(hit.source == DOC_URI for hit in hits), (
            "a store or reranker name is not where the chunk came from"
        )

        answer = await pipeline.ask("аренда")
        assert answer.citations
        assert all(citation.source == DOC_URI for citation in answer.citations)
    finally:
        await pipeline.aclose()


async def test_fused_hits_are_tagged_rrf():
    options = StageOptions(
        chunk=make_spec().options.chunk,
        retrieve=make_spec().options.retrieve.model_copy(update={"mode": "hybrid"}),
    )
    pipeline = await Pipeline.build(make_spec(options=options), make_registry())
    try:
        await pipeline.ingest(SourceRef(uri=DOC_URI))
        hits = await pipeline.retrieve("аренда")
        assert hits
        assert all(hit.score_kind == "rrf" for hit in hits)
    finally:
        await pipeline.aclose()


class _SilentAnswerer(FakeAnswerer):
    """Returns no citations: proves the core fills (or refuses to fill) them itself."""

    async def answer(self, query, hits, opts):  # type: ignore[no-untyped-def]
        return Answer(text=f"silent: {query}")


async def test_auto_citations_are_marked_as_auto():
    class BlockedChunker(FakeChunker):
        async def chunk(self, doc, opts):  # type: ignore[no-untyped-def]
            chunks = await super().chunk(doc, opts)
            blocks = {page.index: tuple(block.id for block in page.blocks) for page in doc.pages}
            return [
                item.model_copy(update={"block_ids": blocks[item.page_from]}) for item in chunks
            ]

    registry = make_registry(chunker={"fake": BlockedChunker}, answerer={"fake": _SilentAnswerer})
    pipeline = await Pipeline.build(make_spec(), registry)
    try:
        await pipeline.ingest(SourceRef(uri=DOC_URI))
        answer = await pipeline.ask("аренда")
        assert answer.citations, "the answerer returned none, core must fill them"
        assert answer.grounding == "auto"
        # The auto citation points at the same blocks as the chunk it cites.
        assert answer.citations[0].block_ids
    finally:
        await pipeline.aclose()


async def test_auto_citations_can_be_disabled():
    options = StageOptions(
        answer=AnswerOptions(auto_citations=False),
        chunk=make_spec().options.chunk,
        retrieve=make_spec().options.retrieve,
    )
    pipeline = await Pipeline.build(
        make_spec(options=options), make_registry(answerer={"fake": _SilentAnswerer})
    )
    try:
        await pipeline.ingest(SourceRef(uri=DOC_URI))
        answer = await pipeline.ask("аренда")
        assert answer.citations == ()
        assert answer.grounding == "answerer"
    finally:
        await pipeline.aclose()


# --- rules -----------------------------------------------------------------


async def test_ingest_only_pipeline_does_not_need_answerer():
    pipeline = await Pipeline.build(make_spec(without=("answerer",)), make_registry())
    try:
        await pipeline.ingest(SourceRef(uri=DOC_URI))
        with pytest.raises(ConfigError):
            await pipeline.ask("аренда")
    finally:
        await pipeline.aclose()


async def test_query_only_pipeline_needs_no_ocr():
    spec = make_spec(without=("connector", "ocr", "chunker"))
    pipeline = await Pipeline.build(spec, make_registry())
    try:
        assert pipeline.part("ocr") is None
        with pytest.raises(CapabilityMismatch):
            await Pipeline.build(make_spec(without=("connector", "ocr")), make_registry())
    finally:
        await pipeline.aclose()


async def test_an_auto_citation_over_a_table_carries_its_row():
    """The core fills the citation, so the core fills the row: nothing else has the window."""
    table_text = (
        "аренда помещения договор\n"
        "<table><tr><th>Наименование</th><th>Сумма</th></tr>"
        "<tr><td>Аренда</td><td>120 000</td></tr></table>"
    )

    class TableAnswerer(FakeAnswerer):
        async def answer(self, query, hits, opts):  # type: ignore[no-untyped-def]
            # The answer names the row, so the auto-citation's claim lands inside it.
            return Answer(text="Аренда 120 000")

    registry = make_registry(
        connector={"fake": lambda: FakeConnector({DOC_URI: table_text.encode()})},
        answerer={"fake": TableAnswerer},
    )
    pipeline = await Pipeline.build(make_spec(), registry)
    try:
        await pipeline.ingest(SourceRef(uri=DOC_URI))
        answer = await pipeline.ask("аренда")
        assert answer.grounding == "auto"
        windows = [citation.table_row for citation in answer.citations if citation.table_row]
        assert windows, "the cited chunk is a table, and its rows must travel with it"
        assert windows[0].header == ("Наименование", "Сумма")
        assert ("Аренда", "120 000") in windows[0].rows
    finally:
        await pipeline.aclose()
