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


def test_contextualizer_must_run_before_the_embedder():
    with pytest.raises(ConfigError, match="must come after"):
        validate_structure(make_spec(extra=("contextualizer",)))
