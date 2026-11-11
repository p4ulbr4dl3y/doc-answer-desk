"""Conformance self-test: the shipped fakes must pass their own suites.

If a fake fails here, the suite is wrong or the contract is wrong — both block plugin work.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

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
from ocrrag_core.conformance.store import seed_document, seed_items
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

SAMPLE = "# Заголовок\nстраница один\nвторая строка\n\fстраница два\nтретья строка"
TABLE = "<table><tr><th>Код</th><th>Сумма</th></tr><tr><td>1</td><td>100</td></tr></table>"


def _ocr_samples() -> list[RawDoc]:
    return [
        RawDoc(uri="a.txt", data=SAMPLE.encode(), media_type="text/plain"),
        RawDoc(uri="table.txt", data=TABLE.encode(), media_type="text/plain"),
    ]


async def test_ocr_conformance():
    await check_ocr(FakeOcr(), _ocr_samples())


async def test_ocr_conformance_parses_the_tables_the_fake_claims():
    raw = RawDoc(uri="table.txt", data=TABLE.encode(), media_type="text/plain")
    engine = FakeOcr()

    await check_ocr(engine, [raw])

    tables = (await engine.to_document(raw)).pages[0].blocks[0].tables
    assert len(tables) == 1
    assert [tuple(cell.text for cell in row.cells) for row in tables[0].rows] == [
        ("Код", "Сумма"),
        ("1", "100"),
    ]
    assert tables[0].rows[0].cells[0].header is True


async def test_ocr_conformance_rejects_a_non_deterministic_document():
    from ocrrag_core.types import Capabilities

    class DriftingOcr(FakeOcr):
        capabilities = Capabilities(languages=("ru", "en"), bbox=True, tables=False, layout=True)

        def __init__(self) -> None:
            super().__init__()
            self.calls = 0

        async def to_document(self, raw):  # type: ignore[no-untyped-def]
            doc = await super().to_document(raw)
            self.calls += 1
            return doc.model_copy(update={"attrs": {"call": str(self.calls)}})

    with pytest.raises(AssertionError, match="deterministic"):
        await check_ocr(
            DriftingOcr(), [RawDoc(uri="a.txt", data=SAMPLE.encode(), media_type="text/plain")]
        )


async def test_ocr_conformance_rejects_a_layout_claim_without_structure():
    from ocrrag_core.types import Capabilities

    class FlatOcr(FakeOcr):
        capabilities = Capabilities(languages=("ru", "en"), bbox=True, layout=True)

        async def to_document(self, raw):  # type: ignore[no-untyped-def]
            doc = await super().to_document(raw)
            pages = tuple(
                page.model_copy(
                    update={
                        "ordered": False,
                        "blocks": tuple(
                            block.model_copy(update={"type": "text"}) for block in page.blocks
                        ),
                    }
                )
                for page in doc.pages
            )
            return doc.model_copy(update={"pages": pages})

    with pytest.raises(AssertionError, match=r"capabilities\.layout=True"):
        await check_ocr(
            FlatOcr(), [RawDoc(uri="a.txt", data=SAMPLE.encode(), media_type="text/plain")]
        )


async def test_ocr_conformance_rejects_a_tables_claim_without_a_table():
    class TableLiar(FakeOcr):
        async def to_document(self, raw):  # type: ignore[no-untyped-def]
            doc = await super().to_document(raw)
            pages = tuple(
                page.model_copy(
                    update={
                        "blocks": tuple(
                            block.model_copy(update={"text": "plain", "tables": ()})
                            for block in page.blocks
                        )
                    }
                )
                for page in doc.pages
            )
            return doc.model_copy(update={"pages": pages})

    with pytest.raises(AssertionError, match="no sample produced"):
        await check_ocr(
            TableLiar(), [RawDoc(uri="table.txt", data=TABLE.encode(), media_type="text/plain")]
        )


async def test_chunker_conformance():
    engine = FakeOcr()
    doc = await engine.to_document(
        RawDoc(uri="a.txt", data=SAMPLE.encode(), media_type="text/plain")
    )
    doc = doc.model_copy(update={"id": "doc-a"})
    await check_chunker(FakeChunker(), doc, ChunkOptions(max_tokens=4, overlap=1, min_tokens=1))


async def test_chunker_conformance_rejects_a_non_deterministic_chunk():
    class DriftingChunker(FakeChunker):
        def __init__(self) -> None:
            super().__init__()
            self.calls = 0

        async def chunk(self, doc, opts):  # type: ignore[no-untyped-def]
            chunks = await super().chunk(doc, opts)
            self.calls += 1
            if not chunks:
                return chunks
            return [
                chunk.model_copy(update={"text": f"{chunk.text} call-{self.calls}"})
                for chunk in chunks
            ]

    with pytest.raises(AssertionError, match="deterministic"):
        await check_chunker(DriftingChunker(), await sample_document(), ChunkOptions(max_tokens=4))


async def test_chunker_conformance_rejects_a_chunk_over_the_budget():
    class IgnoringBudget(FakeChunker):
        async def chunk(self, doc, opts):  # type: ignore[no-untyped-def]
            chunks = await super().chunk(doc, opts)
            if not chunks:
                return chunks
            text = " ".join(["abc"] * (opts.max_tokens * 4))
            return [chunks[0].model_copy(update={"text": text})]

    with pytest.raises(AssertionError, match=r"ignored ChunkOptions\.max_tokens"):
        await check_chunker(IgnoringBudget(), await sample_document(), ChunkOptions(max_tokens=4))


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


async def test_embedder_conformance_rejects_a_non_unit_vector():
    class Unnormalised(FakeEmbedder):
        async def embed(self, texts, opts, *, kind="document"):  # type: ignore[no-untyped-def]
            vectors = await super().embed(texts, opts, kind=kind)
            return [tuple(value * 2.0 for value in vec) for vec in vectors]

    with pytest.raises(AssertionError, match="L2 norm"):
        await check_embedder(Unnormalised())


async def test_store_conformance():
    await check_store(FakeStore(), ns="conf-store")


async def test_store_conformance_rejects_a_store_that_forgets_the_arrival():
    """A swap that dates the document anew is a store@9 store: the suite must say so."""

    class Forgetful(FakeStore):
        async def replace_document(self, ns, document_id, items, *, source="", document=None):
            self._added.pop((ns, document_id), None)
            await super().replace_document(ns, document_id, items, source=source, document=document)

    ticks = iter(range(10_000))
    start = datetime(2026, 11, 1, tzinfo=UTC)
    store = Forgetful(clock=lambda: start + timedelta(seconds=next(ticks)))
    with pytest.raises(AssertionError, match="the arrival must survive"):
        await check_store(store, ns="conf-store-forgetful")


async def test_fake_store_ends_the_arrival_with_the_document():
    """Only a delete ends an arrival: a document that comes back afterwards is new."""
    ticks = iter(range(10_000))
    start = datetime(2026, 11, 1, tzinfo=UTC)
    store = FakeStore(clock=lambda: start + timedelta(seconds=next(ticks)))
    ns = "arrival"
    doc = seed_document("doc-arrival")
    items = seed_items(doc.id, 2, store.dim)

    async def arrival() -> datetime | None:
        stat = await store.document_stat(ns, doc.id)
        return stat.added_at if stat is not None else None

    await store.replace_document(ns, doc.id, items, source=doc.source, document=doc)
    first = await arrival()
    assert first == start

    await store.replace_document(ns, doc.id, items[:1], source=doc.source, document=doc)
    assert await arrival() == first, "a re-read is the same document"

    await store.delete_document(ns, doc.id)
    assert await arrival() is None
    await store.replace_document(ns, doc.id, items, source=doc.source, document=doc)
    again = await arrival()
    assert again is not None
    assert again > first, "a deleted document that comes back is new"

    # An empty swap is a delete by another name, and ends the arrival the same way.
    await store.replace_document(ns, doc.id, [], source=doc.source)
    await store.replace_document(ns, doc.id, items, source=doc.source, document=doc)
    once_more = await arrival()
    assert once_more is not None
    assert once_more > again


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


async def test_reranker_conformance_rejects_ascending_scores():
    from ocrrag_core.conformance import check_reranker
    from ocrrag_core.testing import FakeReranker
    from ocrrag_core.types import Chunk, Hit

    def hit(chunk_id: str, text: str) -> Hit:
        chunk = Chunk(id=chunk_id, document_id="d", text=text, order=0, page_from=0, page_to=0)
        return Hit(chunk=chunk, score=1.0, score_kind="cosine")

    class Ascending(FakeReranker):
        async def rerank(self, query, hits, opts):  # type: ignore[no-untyped-def]
            out = await super().rerank(query, hits, opts)
            return [
                ranked.model_copy(update={"score": float(index)})
                for index, ranked in enumerate(out)
            ]

    with pytest.raises(AssertionError, match="descending score"):
        await check_reranker(Ascending(), [hit("d:1", "aa"), hit("d:2", "bbbb")])


async def test_answerer_conformance():
    from ocrrag_core.conformance import check_answerer
    from ocrrag_core.testing import FakeAnswerer
    from ocrrag_core.types import AnswerOptions, Chunk, Hit

    chunk = Chunk(id="d:1", document_id="d", text="аренда 100", order=0, page_from=0, page_to=0)
    hit = Hit(chunk=chunk, score=1.0, score_kind="cosine")
    answerer = FakeAnswerer()
    fake_answer = await answerer.answer("сколько", [hit], AnswerOptions())
    assert fake_answer.citations, "the fake must cite hits or the citation check is dead"
    assert fake_answer.citations[0].chunk_id == hit.chunk.id

    await check_answerer(answerer, [hit])


async def test_answerer_conformance_rejects_a_citation_outside_hits():
    from ocrrag_core.conformance import check_answerer
    from ocrrag_core.testing import FakeAnswerer
    from ocrrag_core.types import Answer, Chunk, Citation, Hit

    chunk = Chunk(id="d:1", document_id="d", text="аренда 100", order=0, page_from=0, page_to=0)
    hit = Hit(chunk=chunk, score=1.0, score_kind="cosine")

    class Inventing(FakeAnswerer):
        async def answer(self, query, hits, opts):  # type: ignore[no-untyped-def]
            return Answer(
                text="аренда 100",
                citations=(
                    Citation(
                        document_id="d",
                        chunk_id="ghost",
                        page_from=0,
                        page_to=0,
                        snippet="аренда 100",
                    ),
                ),
            )

    with pytest.raises(AssertionError, match="never saw"):
        await check_answerer(Inventing(), [hit])


async def test_answerer_conformance_rejects_a_claim_the_answer_never_said():
    """A citation quotes a sentence of the answer; one it invented is not evidence.

    The claim reaches the reader as «what the answer said», so an answerer that made one up
    would put words in the answer's mouth on the screen that exists to check it.
    """
    from ocrrag_core.conformance import check_answerer
    from ocrrag_core.testing import FakeAnswerer
    from ocrrag_core.types import Answer, Chunk, Citation, Hit

    chunk = Chunk(id="d:1", document_id="d", text="аренда 100", order=0, page_from=0, page_to=0)
    hit = Hit(chunk=chunk, score=1.0, score_kind="cosine")

    class Claiming(FakeAnswerer):
        async def answer(self, query, hits, opts):  # type: ignore[no-untyped-def]
            return Answer(
                text="аренда 100",
                citations=(
                    Citation(
                        document_id="d",
                        chunk_id="d:1",
                        page_from=0,
                        page_to=0,
                        snippet="аренда 100",
                        claim="аренда 200",
                    ),
                ),
            )

    with pytest.raises(AssertionError, match="never said"):
        await check_answerer(Claiming(), [hit])


async def test_answerer_conformance_accepts_a_claim_with_other_whitespace():
    """A claim is a sentence, not a line break: the check compares text, not formatting."""
    from ocrrag_core.conformance import check_answerer
    from ocrrag_core.testing import FakeAnswerer
    from ocrrag_core.types import Answer, Chunk, Citation, Hit

    chunk = Chunk(id="d:1", document_id="d", text="аренда 100", order=0, page_from=0, page_to=0)
    hit = Hit(chunk=chunk, score=1.0, score_kind="cosine")

    class Wrapped(FakeAnswerer):
        async def answer(self, query, hits, opts):  # type: ignore[no-untyped-def]
            return Answer(
                text="Аренда\nстоит 100.",
                citations=(
                    Citation(
                        document_id="d",
                        chunk_id="d:1",
                        page_from=0,
                        page_to=0,
                        snippet="аренда 100",
                        claim="Аренда стоит 100.",
                    ),
                ),
            )

    await check_answerer(Wrapped(), [hit])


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
