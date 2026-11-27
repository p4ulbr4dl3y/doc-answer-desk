"""Contract detail: ingest embeds as `document`, retrieve embeds as `query`.

Asymmetric embedding models (Giga-Embeddings, e5, bge-instruct) put a question and a
passage in the same space only through different prompts. The core owns the choice:
a plugin must never guess what it is looking at.
"""

from __future__ import annotations

from helpers import DOC_URI, make_registry, make_spec
from ocrrag_core import Pipeline, SourceRef
from ocrrag_core.testing import FakeEmbedder


async def test_ingest_uses_document_kind_and_retrieve_uses_query_kind():
    embedder = FakeEmbedder()

    pipeline = await Pipeline.build(make_spec(), make_registry(embedder={"fake": lambda: embedder}))
    try:
        await pipeline.ingest(SourceRef(uri=DOC_URI))
        assert embedder.last_kind == "document"
        assert set(embedder.kinds) == {"document"}

        await pipeline.retrieve("когда платить аренду")
        assert embedder.last_kind == "query"
        assert embedder.kinds[-1] == "query"
        assert embedder.kinds.count("query") == 1
    finally:
        await pipeline.aclose()


async def test_both_kinds_are_requested_when_question_follows_ingest():
    embedder = FakeEmbedder()

    pipeline = await Pipeline.build(make_spec(), make_registry(embedder={"fake": lambda: embedder}))
    try:
        await pipeline.ingest(SourceRef(uri=DOC_URI))
        await pipeline.ask("какой штраф за просрочку")
        assert embedder.kinds[0] == "document"
        assert "query" in embedder.kinds
    finally:
        await pipeline.aclose()


async def test_embed_kind_defaults_to_document_for_direct_calls():
    embedder = FakeEmbedder()
    vectors = await embedder.embed(["текст"], make_spec().options.embed)
    assert embedder.last_kind == "document"
    assert len(vectors) == 1
