"""Foundation invariants: composition, namespace, atomicity, budgets, provenance."""

from __future__ import annotations

import anyio
import pytest
from helpers import DOC_URI, make_registry, make_spec
from ocrrag_core import (
    AnswerOptions,
    BudgetOptions,
    CapabilityMismatch,
    ChunkOptions,
    ConfigError,
    DeadlineExceeded,
    EmbedFailed,
    Pipeline,
    RetryOptions,
    SourceRef,
    StageOptions,
    StageRef,
)
from ocrrag_core.errors import PermanentError, TransientError
from ocrrag_core.stage_kinds import validate_structure
from ocrrag_core.testing import (
    FakeEmbedder,
    FakeOcr,
    FakeStore,
    RecordingTracer,
)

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


# --- namespace -------------------------------------------------------------


async def test_namespace_is_derived_from_embedding_space_and_pipeline():
    pipeline = await Pipeline.build(make_spec(), make_registry())
    try:
        assert pipeline.namespace.startswith("test_v1_fake_8_"), pipeline.namespace
        assert pipeline.namespace.endswith(pipeline.pipeline_hash[:8])
    finally:
        await pipeline.aclose()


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


# --- atomicity -------------------------------------------------------------


async def test_failed_replace_keeps_the_old_document():
    class ExplodingStore(FakeStore):
        async def replace_document(self, ns, document_id, items) -> None:  # type: ignore[override]
            if document_id:
                raise TransientError("disk on fire")
            await super().replace_document(ns, document_id, items)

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


async def test_auto_citations_are_marked_as_auto():
    pipeline = await Pipeline.build(make_spec(), make_registry())
    try:
        await pipeline.ingest(SourceRef(uri=DOC_URI))
        answer = await pipeline.ask("аренда")
        assert answer.citations, "fake answerer returned none, core must fill them"
        assert answer.grounding == "auto"
    finally:
        await pipeline.aclose()


async def test_auto_citations_can_be_disabled():
    options = StageOptions(
        answer=AnswerOptions(auto_citations=False),
        chunk=make_spec().options.chunk,
        retrieve=make_spec().options.retrieve,
    )
    pipeline = await Pipeline.build(make_spec(options=options), make_registry())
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
