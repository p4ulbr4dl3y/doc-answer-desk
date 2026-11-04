"""Conformance self-test: the shipped fakes must pass their own suites.

If a fake fails here, the suite is wrong or the contract is wrong — both block plugin work.
"""

from __future__ import annotations

import pytest
from ocrrag_core import PluginDeps
from ocrrag_core.conformance import (
    check_chunker,
    check_connector,
    check_contextualizer,
    check_embedder,
    check_lexical,
    check_ocr,
    check_plugin_identity,
    check_store,
)
from ocrrag_core.testing import (
    FakeChunker,
    FakeConnector,
    FakeContextualizer,
    FakeEmbedder,
    FakeOcr,
    FakeStore,
)
from ocrrag_core.types import ChunkOptions, ConnectorInfo, RawDoc
from pydantic import BaseModel, ConfigDict

SAMPLE = "страница один\nвторая строка\n\fстраница два\nтретья строка"


async def test_ocr_conformance():
    await check_ocr(FakeOcr(), [RawDoc(uri="a.txt", data=SAMPLE.encode(), media_type="text/plain")])


async def test_ocr_conformance_parses_the_tables_the_fake_claims():
    markup = "<table><tr><th>Код</th><th>Сумма</th></tr><tr><td>1</td><td>100</td></tr></table>"
    raw = RawDoc(uri="table.txt", data=markup.encode(), media_type="text/plain")
    engine = FakeOcr()

    await check_ocr(engine, [raw])

    tables = (await engine.to_document(raw)).pages[0].blocks[0].tables
    assert len(tables) == 1
    assert [tuple(cell.text for cell in row.cells) for row in tables[0].rows] == [
        ("Код", "Сумма"),
        ("1", "100"),
    ]
    assert tables[0].rows[0].cells[0].header is True


async def test_chunker_conformance():
    engine = FakeOcr()
    doc = await engine.to_document(
        RawDoc(uri="a.txt", data=SAMPLE.encode(), media_type="text/plain")
    )
    doc = doc.model_copy(update={"id": "doc-a"})
    await check_chunker(FakeChunker(), doc, ChunkOptions(max_tokens=4, overlap=1, min_tokens=1))


async def sample_document():
    doc = await FakeOcr().to_document(
        RawDoc(uri="a.txt", data=SAMPLE.encode(), media_type="text/plain")
    )
    return doc.model_copy(update={"id": "doc-a"})


async def test_contextualizer_conformance():
    await check_contextualizer(FakeContextualizer(), await sample_document())


async def test_contextualizer_conformance_accepts_a_reproducible_fresh_instance():
    async def fresh():
        return FakeContextualizer()

    await check_contextualizer(FakeContextualizer(), await sample_document(), fresh=fresh)


async def test_contextualizer_conformance_rejects_a_drifting_fresh_instance():
    class Drifting(FakeContextualizer):
        def __init__(self) -> None:
            self.calls = 0

        async def contextualize(self, doc, chunks):  # type: ignore[override]
            self.calls += 1
            return [c.model_copy(update={"text": f"[{self.calls}] {c.text}"}) for c in chunks]

    async def fresh():
        return Drifting()

    with pytest.raises(AssertionError, match="fresh instance"):
        await check_contextualizer(FakeContextualizer(), await sample_document(), fresh=fresh)


async def test_embedder_conformance():
    await check_embedder(FakeEmbedder())


async def test_store_conformance():
    await check_store(FakeStore(), ns="conf-store")


async def test_lexical_conformance():
    store = FakeStore()
    await check_lexical(store, store, ns="conf-lexical")


async def test_connector_conformance():
    await check_connector(FakeConnector({"a.txt": b"payload"}))


async def test_connector_conformance_rejects_a_missing_describe():
    class NoDescribe(FakeConnector):
        describe = None  # type: ignore[assignment]

    with pytest.raises(AssertionError, match="connector"):
        await check_connector(NoDescribe({"a.txt": b"payload"}))


async def test_connector_conformance_rejects_a_non_connector_info():
    class BadInfo(FakeConnector):
        def describe(self):  # type: ignore[override]
            return {"name": self.name}

    with pytest.raises(AssertionError, match="ConnectorInfo"):
        await check_connector(BadInfo({"a.txt": b"payload"}))


async def test_connector_conformance_rejects_an_empty_name():
    class Anonymous(FakeConnector):
        def describe(self):
            return ConnectorInfo(location="memory")

    with pytest.raises(AssertionError, match="empty name"):
        await check_connector(Anonymous({"a.txt": b"payload"}))


async def test_connector_conformance_rejects_a_drifting_description():
    class Drifting(FakeConnector):
        def __init__(self, docs=None) -> None:
            super().__init__(docs)
            self.calls = 0

        def describe(self):
            self.calls += 1
            return ConnectorInfo(name=self.name, location=f"memory-{self.calls}")

    with pytest.raises(AssertionError, match="idempotent"):
        await check_connector(Drifting({"a.txt": b"payload"}))


def test_plugin_identity_requires_frozen_settings():
    class MutableSettings(BaseModel):
        model_config = ConfigDict(extra="forbid")

        note: str = ""

    class Mutable(FakeOcr):
        settings_model = MutableSettings

    with pytest.raises(AssertionError, match="frozen"):
        check_plugin_identity("ocr", Mutable())


def test_plugin_identity_requires_forbid_extra():
    class LooseSettings(BaseModel):
        model_config = ConfigDict(frozen=True, extra="allow")

        note: str = ""

    class Loose(FakeOcr):
        settings_model = LooseSettings

    with pytest.raises(AssertionError, match='extra="forbid"'):
        check_plugin_identity("ocr", Loose())


def test_plugin_identity_rejects_a_plugin_without_a_port_method():
    class NoToDocument(FakeOcr):
        to_document = None  # type: ignore[assignment]

    with pytest.raises(AssertionError, match="does not implement"):
        check_plugin_identity("ocr", NoToDocument())


async def test_retriever_conformance():
    from ocrrag_core.conformance import check_retriever
    from ocrrag_core.testing import FakeRetriever

    store = FakeStore()
    retriever = FakeRetriever()
    await retriever.setup(object(), PluginDeps(store=store))  # type: ignore[arg-type]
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


async def test_answerer_conformance_checks_the_blocks_of_a_citation():
    from ocrrag_core.conformance import check_answerer
    from ocrrag_core.testing import FakeAnswerer
    from ocrrag_core.types import Answer, Chunk, Citation, Hit

    chunk = Chunk(
        id="d:1",
        document_id="d",
        text="аренда 100",
        order=0,
        page_from=0,
        page_to=0,
        block_ids=("b1", "b2"),
    )
    hit = Hit(chunk=chunk, score=1.0, score_kind="cosine")
    citation = Citation(
        document_id="d",
        chunk_id="d:1",
        page_from=0,
        page_to=0,
        snippet="аренда 100",
        block_ids=("b1", "b2"),
    )

    class CopyingAnswerer(FakeAnswerer):
        async def answer(self, query, hits, opts):  # type: ignore[no-untyped-def]
            return Answer(text="аренда 100 [d:1]", citations=(citation,))

    class DroppingAnswerer(FakeAnswerer):
        async def answer(self, query, hits, opts):  # type: ignore[no-untyped-def]
            return Answer(
                text="аренда 100 [d:1]", citations=(citation.model_copy(update={"block_ids": ()}),)
            )

    await check_answerer(CopyingAnswerer(), [hit])
    with pytest.raises(AssertionError, match="lost its blocks"):
        await check_answerer(DroppingAnswerer(), [hit])


async def test_answerer_conformance_allows_citations_from_tool_search():
    from ocrrag_core.conformance import check_answerer
    from ocrrag_core.testing import FakeAnswerer, FakeSettings
    from ocrrag_core.types import Answer, Chunk, Citation, Hit

    def hit(chunk_id: str, text: str) -> Hit:
        chunk = Chunk(id=chunk_id, document_id="d", text=text, order=0, page_from=1, page_to=1)
        return Hit(chunk=chunk, score=1.0, score_kind="cosine")

    initial = hit("d:1", "аренда 100")
    tool_found = hit("d:2", "штраф 500")

    async def search(query, k=None, flt=None):
        return [tool_found]

    class ToolCitingAnswerer(FakeAnswerer):
        async def setup(self, config, deps):
            await super().setup(config, deps)
            self._search = deps.search

        async def answer(self, query, hits, opts):
            chunk = (await self._search(query))[0].chunk
            return Answer(
                text="штраф указан в другом чанке",
                citations=(
                    Citation(
                        document_id=chunk.document_id,
                        chunk_id=chunk.id,
                        page_from=chunk.page_from,
                        page_to=chunk.page_to,
                        snippet=chunk.text,
                    ),
                ),
            )

    plugin = ToolCitingAnswerer()
    await plugin.setup(FakeSettings(), PluginDeps(search=search))

    await check_answerer(plugin, [initial], seen_hits=[tool_found])
    with pytest.raises(AssertionError, match="never saw"):
        await check_answerer(plugin, [initial])
