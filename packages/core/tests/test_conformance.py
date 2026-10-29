"""Conformance self-test: the shipped fakes must pass their own suites.

If a fake fails here, the suite is wrong or the contract is wrong — both block plugin work.
"""

from __future__ import annotations

from ocrrag_core.conformance import (
    check_chunker,
    check_embedder,
    check_lexical,
    check_ocr,
    check_store,
)
from ocrrag_core.testing import FakeChunker, FakeEmbedder, FakeOcr, FakeStore
from ocrrag_core.types import ChunkOptions, RawDoc

SAMPLE = "страница один\nвторая строка\n\fстраница два\nтретья строка"


async def test_ocr_conformance():
    await check_ocr(FakeOcr(), [RawDoc(uri="a.txt", data=SAMPLE.encode(), media_type="text/plain")])


async def test_chunker_conformance():
    engine = FakeOcr()
    doc = await engine.to_document(
        RawDoc(uri="a.txt", data=SAMPLE.encode(), media_type="text/plain")
    )
    doc = doc.model_copy(update={"id": "doc-a"})
    await check_chunker(FakeChunker(), doc, ChunkOptions(max_tokens=4, overlap=1, min_tokens=1))


async def test_embedder_conformance():
    await check_embedder(FakeEmbedder())


async def test_store_conformance():
    await check_store(FakeStore(), ns="conf-store")


async def test_lexical_conformance():
    store = FakeStore()
    await check_lexical(store, store, ns="conf-lexical")
