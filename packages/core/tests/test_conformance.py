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


async def test_connector_conformance():
    from ocrrag_core.conformance import check_connector
    from ocrrag_core.testing import FakeConnector

    await check_connector(FakeConnector({"a.txt": b"payload"}))


async def test_retriever_conformance():
    from ocrrag_core.conformance import check_retriever
    from ocrrag_core.testing import FakeRetriever

    store = FakeStore()
    retriever = FakeRetriever()
    await retriever.setup(object(), {"store": store})  # type: ignore[arg-type]
    await check_retriever(retriever, store, ns="conf-retriever")


async def test_reranker_conformance():
    from ocrrag_core.conformance import check_reranker
    from ocrrag_core.types import Chunk, Hit

    def hit(chunk_id: str, text: str) -> Hit:
        chunk = Chunk(id=chunk_id, document_id="d", text=text, order=0, page_from=0, page_to=0)
        return Hit(chunk=chunk, score=1.0, score_kind="cosine")

    from ocrrag_core.testing import FakeReranker

    await check_reranker(FakeReranker(), [hit("d:1", "aa"), hit("d:2", "bbbb")])


async def test_answerer_conformance():
    from ocrrag_core.conformance import check_answerer
    from ocrrag_core.testing import FakeAnswerer
    from ocrrag_core.types import Chunk, Hit

    chunk = Chunk(id="d:1", document_id="d", text="аренда 100", order=0, page_from=0, page_to=0)
    await check_answerer(FakeAnswerer(), [Hit(chunk=chunk, score=1.0, score_kind="cosine")])
