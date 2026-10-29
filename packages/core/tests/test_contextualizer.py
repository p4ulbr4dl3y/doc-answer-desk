"""Ingest-time contextualisation: one optional stage, no branch in the pipeline code."""

from __future__ import annotations

import pytest
from helpers import DOC_URI, make_registry, make_spec
from ocrrag_core import ConfigError, ContextFailed, Pipeline, SourceRef
from ocrrag_core.stage_kinds import validate_structure
from ocrrag_core.testing import FakeContextualizer


async def test_prefix_reaches_the_indexed_chunks():
    pipeline = await Pipeline.build(make_spec(with_contextualizer=True), make_registry())
    try:
        result = await pipeline.ingest_document(SourceRef(uri=DOC_URI))
    finally:
        await pipeline.aclose()

    assert result.chunks, "ingest produced no chunks"
    assert all(chunk.text.startswith(f"[{DOC_URI}] ") for chunk in result.chunks)


async def test_prefix_is_what_the_store_returns():
    pipeline = await Pipeline.build(make_spec(with_contextualizer=True), make_registry())
    try:
        await pipeline.ingest(SourceRef(uri=DOC_URI))
        hits = await pipeline.retrieve("аренда помещения")
    finally:
        await pipeline.aclose()

    assert hits, "retrieval returned nothing"
    assert all(hit.chunk.text.startswith(f"[{DOC_URI}] ") for hit in hits)


async def test_pipeline_without_the_stage_keeps_raw_chunks():
    pipeline = await Pipeline.build(make_spec(), make_registry())
    try:
        result = await pipeline.ingest_document(SourceRef(uri=DOC_URI))
    finally:
        await pipeline.aclose()

    assert all(not chunk.text.startswith(f"[{DOC_URI}] ") for chunk in result.chunks)


async def test_dropping_a_chunk_is_a_typed_failure():
    class Dropping(FakeContextualizer):
        async def contextualize(self, doc, chunks):  # type: ignore[override]
            return list(chunks)[:-1]

    pipeline = await Pipeline.build(
        make_spec(with_contextualizer=True), make_registry(contextualizer={"fake": Dropping})
    )
    try:
        with pytest.raises(ContextFailed, match="returned"):
            await pipeline.ingest(SourceRef(uri=DOC_URI))
    finally:
        await pipeline.aclose()


async def test_renaming_a_chunk_is_a_typed_failure():
    class Renaming(FakeContextualizer):
        async def contextualize(self, doc, chunks):  # type: ignore[override]
            return [chunk.model_copy(update={"id": f"x{chunk.id}"}) for chunk in chunks]

    pipeline = await Pipeline.build(
        make_spec(with_contextualizer=True), make_registry(contextualizer={"fake": Renaming})
    )
    try:
        with pytest.raises(ContextFailed, match="identity"):
            await pipeline.ingest(SourceRef(uri=DOC_URI))
    finally:
        await pipeline.aclose()


async def test_changing_document_id_is_a_typed_failure():
    class Foreign(FakeContextualizer):
        async def contextualize(self, doc, chunks):  # type: ignore[override]
            return [chunk.model_copy(update={"document_id": "other"}) for chunk in chunks]

    await _expect_failure(Foreign, "document_id")


async def test_changing_page_span_is_a_typed_failure():
    class Shifting(FakeContextualizer):
        async def contextualize(self, doc, chunks):  # type: ignore[override]
            return [chunk.model_copy(update={"page_to": chunk.page_to + 1}) for chunk in chunks]

    await _expect_failure(Shifting, "page span")


async def test_rewriting_text_is_a_typed_failure():
    class Rewriting(FakeContextualizer):
        async def contextualize(self, doc, chunks):  # type: ignore[override]
            return [chunk.model_copy(update={"text": f"{chunk.text} хвост"}) for chunk in chunks]

    await _expect_failure(Rewriting, "prepend")


async def test_returning_a_chunk_unchanged_is_a_typed_failure():
    class Idle(FakeContextualizer):
        async def contextualize(self, doc, chunks):  # type: ignore[override]
            return list(chunks)

    await _expect_failure(Idle, "unchanged")


async def _expect_failure(plugin: type[FakeContextualizer], match: str) -> None:
    pipeline = await Pipeline.build(
        make_spec(with_contextualizer=True), make_registry(contextualizer={"fake": plugin})
    )
    try:
        with pytest.raises(ContextFailed, match=match):
            await pipeline.ingest(SourceRef(uri=DOC_URI))
    finally:
        await pipeline.aclose()


def test_contextualizer_must_run_before_the_embedder():
    with pytest.raises(ConfigError, match="must come after"):
        validate_structure(make_spec(extra=("contextualizer",)))
