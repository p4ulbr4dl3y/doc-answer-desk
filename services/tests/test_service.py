"""Use cases: build a pipeline from a spec, ingest, ask, close."""

from __future__ import annotations

from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from itertools import count
from pathlib import Path

import pytest
from ocrrag_core import (
    Block,
    ConfigError,
    IngestEvent,
    IngestNoticeKind,
    Registry,
    SourceRef,
    StoreFilter,
    registry_with,
)
from ocrrag_core.testing import (
    FakeAnswerer,
    FakeChunker,
    FakeConnector,
    FakeEmbedder,
    FakeOcr,
    FakeStore,
)
from ocrrag_services import (
    LOCAL_PRINCIPAL,
    MAX_READ_CHUNKS,
    AttrFacet,
    DocumentNotFound,
    Forbidden,
    OriginFacet,
    PageView,
    PipelineService,
    Principal,
)

SPEC = """
version: "2"
corpus: test
corpus_version: v1
stages:
  - {port: ocr, plugin: fake}
  - {port: chunker, plugin: fake}
  - {port: embedder, plugin: fake}
  - {port: store, plugin: fake}
  - {port: answerer, plugin: fake}
"""

CORPUS_SPEC = """
version: "2"
corpus: test
corpus_version: v1
options:
  chunk: {min_tokens: 1}
stages:
  - {port: connector, plugin: fake}
  - {port: ocr, plugin: fake}
  - {port: chunker, plugin: fake}
  - {port: embedder, plugin: fake}
  - {port: store, plugin: fake}
  - {port: answerer, plugin: fake}
"""


def _spec(tmp_path: Path, text: str = SPEC) -> Path:
    path = tmp_path / "pipeline.yaml"
    path.write_text(text, encoding="utf-8")
    return path


class TitledOcr(FakeOcr):
    """OCR that types the first line as a heading: the title must survive ingest."""

    async def to_document(self, raw):  # type: ignore[no-untyped-def]
        doc = await super().to_document(raw)
        page = doc.pages[0]
        heading = Block(id="title-1", type="title", text="  Договор аренды  ")
        page = page.model_copy(update={"blocks": (heading, *page.blocks)})
        return doc.model_copy(update={"pages": (page, *doc.pages[1:])})


class SizedConnector(FakeConnector):
    """A connector that reports the file size, as the files connector does."""

    async def discover(self):  # type: ignore[no-untyped-def]
        async for ref in super().discover():
            yield SourceRef(uri=ref.uri, attrs={"size": str(len(self._docs[ref.uri]))})


def _ticking_store() -> FakeStore:
    """A store whose every arrival is a second after the previous one."""
    ticks = iter(datetime(2026, 11, 1, tzinfo=UTC) + timedelta(seconds=n) for n in count())
    return FakeStore(clock=lambda: next(ticks))


def _registry(
    docs: dict[str, bytes] | None = None,
    *,
    ocr: type[FakeOcr] = FakeOcr,
    store: Callable[[], FakeStore] = FakeStore,
) -> Registry:
    items = {
        "ocr": {"fake": ocr},
        "chunker": {"fake": FakeChunker},
        "embedder": {"fake": FakeEmbedder},
        "store": {"fake": store},
        "answerer": {"fake": FakeAnswerer},
    }
    if docs is not None:
        items["connector"] = {"fake": lambda: FakeConnector(docs)}
    return registry_with(items)


async def test_describe_exposes_identity_without_plugin_internals(tmp_path: Path) -> None:
    async with await PipelineService.open(_spec(tmp_path), registry=_registry()) as service:
        info = service.describe()

    assert info.corpus == "test"
    assert info.namespace == service.namespace
    assert info.pipeline_hash
    assert [stage.port for stage in info.stages] == [
        "ocr",
        "chunker",
        "embedder",
        "store",
        "answerer",
    ]


async def test_ingest_then_ask_returns_citations(tmp_path: Path) -> None:
    document = tmp_path / "act.txt"
    document.write_text("Акт подписан директором. Оплата произведена вовремя.", encoding="utf-8")

    async with await PipelineService.open(_spec(tmp_path), registry=_registry()) as service:
        reports = await service.ingest_paths(LOCAL_PRINCIPAL, [document])
        answer = await service.ask(LOCAL_PRINCIPAL, "кто подписал акт")

    assert len(reports) == 1
    report = reports[0]
    assert report.document_id
    assert report.source == str(document)
    assert report.pages == 1
    assert report.chunks >= 1
    assert answer.citations
    assert answer.citations[0].document_id == report.document_id
    assert answer.citations[0].page_from == 0


async def test_ingest_is_idempotent_per_document(tmp_path: Path) -> None:
    document = tmp_path / "act.txt"
    document.write_text("Один и тот же документ.", encoding="utf-8")

    async with await PipelineService.open(_spec(tmp_path), registry=_registry()) as service:
        first = await service.ingest_paths(LOCAL_PRINCIPAL, [document])
        second = await service.ingest_paths(LOCAL_PRINCIPAL, [document])

    assert first[0].document_id == second[0].document_id
    assert first[0].namespace == second[0].namespace
    assert first[0].chunks == second[0].chunks


async def test_ingest_corpus_ingests_what_the_connector_discovers(tmp_path: Path) -> None:
    docs = {
        "b.txt": "Второй документ про оплату.".encode(),
        "a.txt": "Первый документ про акт.".encode(),
    }

    async with await PipelineService.open(
        _spec(tmp_path, CORPUS_SPEC), registry=_registry(docs)
    ) as service:
        reports = await service.ingest_corpus(LOCAL_PRINCIPAL)

    assert [report.source for report in reports] == ["a.txt", "b.txt"]
    assert all(report.chunks >= 1 for report in reports)
    assert {report.namespace for report in reports} == {service.namespace}


async def test_ingest_corpus_with_nothing_discovered_is_a_config_error(tmp_path: Path) -> None:
    async with await PipelineService.open(
        _spec(tmp_path, CORPUS_SPEC), registry=_registry({})
    ) as service:
        with pytest.raises(ConfigError, match="no sources"):
            await service.ingest_corpus(LOCAL_PRINCIPAL)


async def test_ask_can_be_restricted_to_a_document(tmp_path: Path) -> None:
    document = tmp_path / "act.txt"
    document.write_text("Текст для поиска.", encoding="utf-8")

    async with await PipelineService.open(_spec(tmp_path), registry=_registry()) as service:
        await service.ingest_paths(LOCAL_PRINCIPAL, [document])
        answer = await service.ask(
            LOCAL_PRINCIPAL,
            "поиск",
            flt=StoreFilter(document_ids=("another-document",)),
        )

    assert answer.citations == ()


async def test_documents_describes_what_the_store_holds(tmp_path: Path) -> None:
    document = tmp_path / "act.txt"
    document.write_text("Акт подписан.", encoding="utf-8")

    async with await PipelineService.open(_spec(tmp_path), registry=_registry()) as service:
        empty = await service.document_page(LOCAL_PRINCIPAL)
        report = (await service.ingest_paths(LOCAL_PRINCIPAL, [document]))[0]
        page = await service.document_page(LOCAL_PRINCIPAL)

    assert empty.documents == ()
    assert (empty.total, empty.next_after) == (0, None)
    assert [item.document_id for item in page.documents] == [report.document_id]
    assert page.total == 1
    assert page.next_after is None
    assert page.documents[0].chunks == report.chunks
    assert (page.documents[0].page_from, page.documents[0].page_to) == (0, 0)


async def test_document_page_walks_by_cursor(tmp_path: Path) -> None:
    docs = {f"{name}.txt": name.encode() for name in ("a", "b", "c")}

    async with await PipelineService.open(
        _spec(tmp_path, CORPUS_SPEC), registry=_registry(docs)
    ) as service:
        await service.ingest_corpus(LOCAL_PRINCIPAL)
        everything = await service.document_page(LOCAL_PRINCIPAL)
        first = await service.document_page(LOCAL_PRINCIPAL, limit=2)
        second = await service.document_page(LOCAL_PRINCIPAL, limit=2, after=first.next_after)
        with pytest.raises(ConfigError, match="unknown document cursor"):
            await service.document_page(LOCAL_PRINCIPAL, after="missing")
        with pytest.raises(ConfigError, match=r"limit must be 1\.\.200"):
            await service.document_page(LOCAL_PRINCIPAL, limit=0)

    ordered = [item.document_id for item in everything.documents]
    assert len(ordered) == 3
    assert [item.document_id for item in first.documents] == ordered[:2]
    assert first.total == 3
    assert first.next_after == ordered[1]
    assert [item.document_id for item in second.documents] == ordered[2:]
    assert second.next_after is None


async def test_one_document_has_one_name_in_the_row_the_order_and_the_report(
    tmp_path: Path,
) -> None:
    """One rule names a document everywhere it is printed, including where it sorts.

    What the OCR read as a heading is kept and offered, but it is not the name: an unnamed
    document is called by its file (ADR-0091).
    """
    document = tmp_path / "act.txt"
    document.write_text("Акт подписан директором.", encoding="utf-8")

    async with await PipelineService.open(
        _spec(tmp_path), registry=_registry(ocr=TitledOcr)
    ) as service:
        reports = await service.ingest_paths(LOCAL_PRINCIPAL, [document])
        page = await service.document_page(LOCAL_PRINCIPAL, sort="title")
        pages = await service.document_pages(LOCAL_PRINCIPAL, reports[0].document_id)

    name = "act.txt"
    assert reports[0].display_name == name
    assert pages.display_name == name
    assert page.documents[0].display_name == name
    assert page.documents[0].heading == "Договор аренды", "the heading is kept to be offered"
    # The order follows the names it prints.
    assert [item.display_name for item in page.documents] == sorted(
        (item.display_name for item in page.documents), key=str.casefold
    )


async def test_an_answer_names_its_sources_without_being_asked(tmp_path: Path) -> None:
    """Citations carry the document's name and page count: the screen asks for neither.

    A dialogue with twelve sources used to make twelve `GET /pages` requests — window `0..0`
    — for two values the server had when it built the answer.
    """
    document = tmp_path / "act.txt"
    document.write_text("Акт подписан директором. Оплата произведена вовремя.", encoding="utf-8")

    async with await PipelineService.open(_spec(tmp_path), registry=_registry()) as service:
        reports = await service.ingest_paths(LOCAL_PRINCIPAL, [document])
        answer = await service.ask(LOCAL_PRINCIPAL, "кто подписал акт")

    assert answer.citations, "the fake answerer must cite, or this test proves nothing"
    for citation in answer.citations:
        assert citation.document_title == reports[0].display_name
        assert citation.page_count == 1


async def test_document_page_filters_and_sorts_before_the_cursor(tmp_path: Path) -> None:
    docs = {f"{name}.txt": name.encode() for name in ("alpha", "beta", "gamma")}

    async with await PipelineService.open(
        _spec(tmp_path, CORPUS_SPEC), registry=_registry(docs)
    ) as service:
        await service.ingest_corpus(LOCAL_PRINCIPAL)
        found = await service.document_page(LOCAL_PRINCIPAL, q="beta.txt", sort="title")
        first = await service.document_page(LOCAL_PRINCIPAL, limit=1, sort="title")
        second = await service.document_page(
            LOCAL_PRINCIPAL, limit=2, after=first.next_after, sort="title"
        )
        empty = await service.document_page(LOCAL_PRINCIPAL, q="nothing")
        with pytest.raises(ConfigError, match="q must be at most"):
            await service.document_page(LOCAL_PRINCIPAL, q="x" * 201)

    assert (found.total, len(found.documents), found.next_after) == (1, 1, None)
    assert found.documents[0].source.endswith("beta.txt")
    assert (first.total, second.total) == (3, 3)
    assert [item.source.rsplit("/", 1)[-1] for item in second.documents] == [
        "beta.txt",
        "gamma.txt",
    ]
    assert empty.documents == ()


async def test_newest_first_follows_the_arrival_and_a_reindex_does_not_move_it(
    tmp_path: Path,
) -> None:
    """`sort="added"` is the arrival, not the last write (ADR-0095).

    A document somebody re-chunked or renamed is the same document: it stays where it
    stood. That is the whole reason the order is safe as a default - a row cannot jump
    away from the hand that just edited it.
    """
    paths = []
    for name in ("beta", "alpha", "gamma"):
        path = tmp_path / f"{name}.txt"
        path.write_text(f"Документ {name}.", encoding="utf-8")
        paths.append(path)

    async with await PipelineService.open(
        _spec(tmp_path), registry=_registry(store=_ticking_store)
    ) as service:
        ids = [
            (await service.ingest_paths(LOCAL_PRINCIPAL, [path]))[0].document_id for path in paths
        ]
        before = await service.document_page(LOCAL_PRINCIPAL, sort="added")
        await service.reindex_document(LOCAL_PRINCIPAL, ids[0])
        await service.update_document_meta(LOCAL_PRINCIPAL, ids[0], title="Яблоко")
        after = await service.document_page(LOCAL_PRINCIPAL, sort="added")
        first = await service.document_page(LOCAL_PRINCIPAL, sort="added", limit=1)
        rest = await service.document_page(
            LOCAL_PRINCIPAL, sort="added", limit=2, after=first.next_after
        )

    newest_first = list(reversed(ids))
    assert [item.document_id for item in before.documents] == newest_first
    assert [item.document_id for item in after.documents] == newest_first
    assert [item.added_at for item in after.documents] == [
        item.added_at for item in before.documents
    ], "a reindex and a rename must not touch the arrival"
    assert all(item.added_at is not None for item in before.documents)
    # The cursor walks the same order the page was sorted in.
    assert [item.document_id for item in (*first.documents, *rest.documents)] == newest_first


async def test_documents_that_arrived_together_read_by_name(tmp_path: Path) -> None:
    """A batch and a migrated corpus share one instant: inside it the list is alphabetical."""
    docs = {f"{name}.txt": name.encode() for name in ("gamma", "alpha", "beta")}
    instant = datetime(2026, 11, 1, tzinfo=UTC)

    async with await PipelineService.open(
        _spec(tmp_path, CORPUS_SPEC),
        registry=_registry(docs, store=lambda: FakeStore(clock=lambda: instant)),
    ) as service:
        await service.ingest_corpus(LOCAL_PRINCIPAL)
        page = await service.document_page(LOCAL_PRINCIPAL, sort="added")

    assert [item.display_name for item in page.documents] == ["alpha.txt", "beta.txt", "gamma.txt"]
    assert {item.added_at for item in page.documents} == {instant}


async def test_document_page_filters_by_origin_and_tags_before_the_cursor(tmp_path: Path) -> None:
    """A chip narrows `total`, the pages and the rows together; the facets stay full."""
    docs = {f"{name}.txt": name.encode() for name in ("alpha", "beta", "gamma")}

    async with await PipelineService.open(
        _spec(tmp_path, CORPUS_SPEC), registry=_registry(docs)
    ) as service:
        reports = await service.ingest_corpus(LOCAL_PRINCIPAL)
        by_name = {item.source.rsplit("/", 1)[-1]: item.document_id for item in reports}
        for name in ("alpha.txt", "beta.txt"):
            await service.update_document_meta(
                LOCAL_PRINCIPAL, by_name[name], attrs={"collection": "2026"}
            )
        await service.update_document_meta(
            LOCAL_PRINCIPAL, by_name["gamma.txt"], attrs={"collection": "2025", "dpi": "300"}
        )
        everything = await service.document_page(LOCAL_PRINCIPAL, sort="title")
        tagged = await service.document_page(
            LOCAL_PRINCIPAL, sort="title", attrs=(("collection", "2026"),)
        )
        first = await service.document_page(
            LOCAL_PRINCIPAL, limit=1, sort="title", attrs=(("collection", "2026"),)
        )
        second = await service.document_page(
            LOCAL_PRINCIPAL,
            limit=1,
            after=first.next_after,
            sort="title",
            attrs=(("collection", "2026"),),
        )
        by_origin = await service.document_page(LOCAL_PRINCIPAL, origins=("connector",))
        uploaded = await service.document_page(LOCAL_PRINCIPAL, origins=("upload",))
        crossed = await service.document_page(
            LOCAL_PRINCIPAL, origins=("upload",), attrs=(("collection", "2026"),)
        )
        with pytest.raises(ConfigError, match="unknown origin"):
            await service.document_page(LOCAL_PRINCIPAL, origins=("cloud",))
        with pytest.raises(ConfigError, match="provenance"):
            await service.document_page(LOCAL_PRINCIPAL, attrs=(("dpi", "300"),))
        with pytest.raises(ConfigError, match="at most 32 tags"):
            await service.document_page(
                LOCAL_PRINCIPAL, attrs=tuple((f"k{index}", "v") for index in range(33))
            )

    # `dpi` is provenance: it is refused as a filter and absent from the facets, so the
    # count over `collection` is the only reader tag in the corpus.
    assert everything.facets.origins == (OriginFacet(origin="connector", count=3),)
    assert everything.facets.attrs == (
        AttrFacet(key="collection", value="2026", count=2),
        AttrFacet(key="collection", value="2025", count=1),
    )
    assert tagged.total == 2
    assert set(item.document_id for item in tagged.documents) == {
        by_name["alpha.txt"],
        by_name["beta.txt"],
    }
    # The cursor walks the filtered set: one page each, no repeat, no gap.
    assert (first.total, second.total) == (2, 2)
    assert first.next_after is not None
    assert second.next_after is None
    assert [item.document_id for item in first.documents] != [
        item.document_id for item in second.documents
    ]
    # Counted before the chips: a selected filter never erases the alternatives.
    assert tagged.facets == everything.facets
    assert uploaded.facets == everything.facets
    # Provenance never reaches a reader surface: not a chip, not a filter, not a row.
    tagged_gamma = next(
        item for item in everything.documents if item.document_id == by_name["gamma.txt"]
    )
    assert tagged_gamma.attrs == {"collection": "2025"}
    assert (by_origin.total, len(by_origin.documents)) == (3, 3)
    assert (uploaded.total, uploaded.documents, uploaded.next_after) == (0, (), None)
    assert crossed.total == 0


async def test_document_chunks_carry_the_source_and_the_text(tmp_path: Path) -> None:
    document = tmp_path / "act.txt"
    document.write_text("Акт подписан директором.", encoding="utf-8")

    async with await PipelineService.open(_spec(tmp_path), registry=_registry()) as service:
        report = (await service.ingest_paths(LOCAL_PRINCIPAL, [document]))[0]
        page = await service.document_page(LOCAL_PRINCIPAL)
        window = await service.document_chunks(LOCAL_PRINCIPAL, report.document_id)

    assert page.documents[0].source == str(document)
    assert window.namespace == page.namespace
    assert window.source == str(document)
    assert window.chunks, "an ingested document must expose its stored text"
    assert all(chunk.document_id == report.document_id for chunk in window.chunks)
    assert all(chunk.text for chunk in window.chunks)


async def test_document_chunks_are_bounded_validated_and_scoped(tmp_path: Path) -> None:
    asker = Principal(subject="token:asker", scopes=frozenset({"ask"}), kind="token")

    async with await PipelineService.open(_spec(tmp_path), registry=_registry()) as service:
        empty = await service.document_chunks(LOCAL_PRINCIPAL, "missing")
        with pytest.raises(ConfigError, match="page_to must be >= page_from"):
            await service.document_chunks(LOCAL_PRINCIPAL, "doc", page_from=2, page_to=1)
        with pytest.raises(ConfigError, match=r"page_from must be >= 0"):
            await service.document_chunks(LOCAL_PRINCIPAL, "doc", page_from=-1)
        with pytest.raises(ConfigError, match="document_id is empty"):
            await service.document_chunks(LOCAL_PRINCIPAL, "")
        with pytest.raises(Forbidden, match="search"):
            await service.document_chunks(asker, "doc")
        namespace = service.namespace

    assert (empty.namespace, empty.source, empty.chunks) == (namespace, "", ())


async def test_document_pages_are_the_canonical_document(tmp_path: Path) -> None:
    document = tmp_path / "two-pages.txt"
    document.write_text("Первая страница.\fВторая страница.", encoding="utf-8")
    asker = Principal(subject="token:asker", scopes=frozenset({"ask"}), kind="token")

    async with await PipelineService.open(_spec(tmp_path), registry=_registry()) as service:
        report = (await service.ingest_paths(LOCAL_PRINCIPAL, [document]))[0]
        whole = await service.document_pages(LOCAL_PRINCIPAL, report.document_id)
        first = await service.document_pages(
            LOCAL_PRINCIPAL, report.document_id, page_from=0, page_to=0
        )
        missing = await service.document_pages(LOCAL_PRINCIPAL, "missing")
        with pytest.raises(ConfigError, match="page_to must be >= page_from"):
            await service.document_pages(LOCAL_PRINCIPAL, "doc", page_from=2, page_to=1)
        with pytest.raises(ConfigError, match=r"page_from must be >= 0"):
            await service.document_pages(LOCAL_PRINCIPAL, "doc", page_from=-1)
        with pytest.raises(Forbidden, match="search"):
            await service.document_pages(asker, "doc")

    assert whole.document_id == report.document_id
    assert whole.page_count == 2, "the count is the document, not the requested window"
    assert [page.index for page in whole.pages] == [0, 1]
    assert whole.pages[0].blocks[0].text == "Первая страница."
    assert whole.source_name == "two-pages.txt"
    assert whole.title == "", "no title block means no title, not a name from the file"
    assert [page.index for page in first.pages] == [0]
    assert first.page_count == 2
    assert (missing.page_count, missing.pages) == (0, ())


async def test_the_document_title_travels_from_ocr_to_both_reads(tmp_path: Path) -> None:
    document = tmp_path / "act.txt"
    document.write_text("Акт подписан директором.", encoding="utf-8")

    async with await PipelineService.open(
        _spec(tmp_path), registry=_registry(ocr=TitledOcr)
    ) as service:
        report = (await service.ingest_paths(LOCAL_PRINCIPAL, [document]))[0]
        page = await service.document_page(LOCAL_PRINCIPAL)
        pages = await service.document_pages(LOCAL_PRINCIPAL, report.document_id)

    assert page.documents[0].title == "Договор аренды", "the list names the document"
    assert pages.title == "Договор аренды", "the reader names the document"


async def test_a_read_wider_than_the_limit_is_refused_not_truncated(tmp_path: Path) -> None:
    dense = CORPUS_SPEC.replace("{min_tokens: 1}", "{max_tokens: 2, overlap: 0, min_tokens: 1}")
    # Two pages of 70 chunks each: the whole document is over the cap, one page is not.
    page = " ".join(f"слово{index}" for index in range(140))
    document = tmp_path / "long.txt"
    document.write_text(f"{page}\f{page}", encoding="utf-8")

    async with await PipelineService.open(
        _spec(tmp_path, dense), registry=_registry({})
    ) as service:
        report = (await service.ingest_paths(LOCAL_PRINCIPAL, [document]))[0]
        with pytest.raises(ConfigError, match="narrow page_from/page_to"):
            await service.document_chunks(LOCAL_PRINCIPAL, report.document_id)
        first_page = await service.document_chunks(
            LOCAL_PRINCIPAL, report.document_id, page_from=0, page_to=0
        )

    assert report.chunks > MAX_READ_CHUNKS
    # The hint in the error is actionable: a page window is what a citation asks for.
    assert len(first_page.chunks) == report.chunks // 2


async def test_documents_need_the_search_scope(tmp_path: Path) -> None:
    reader = Principal(subject="token:reader", scopes=frozenset({"search"}), kind="token")
    asker = Principal(subject="token:asker", scopes=frozenset({"ask"}), kind="token")

    async with await PipelineService.open(_spec(tmp_path), registry=_registry()) as service:
        assert (await service.document_page(reader)).documents == ()
        with pytest.raises(Forbidden, match="search"):
            await service.document_page(asker)


async def test_ingest_sources_ingests_named_connector_entries(tmp_path: Path) -> None:
    docs = {"a.txt": "Первый документ.".encode(), "b.txt": "Второй документ.".encode()}

    async with await PipelineService.open(
        _spec(tmp_path, CORPUS_SPEC), registry=_registry(docs)
    ) as service:
        reports = await service.ingest_sources(LOCAL_PRINCIPAL, ["b.txt"])

    assert [report.source for report in reports] == ["b.txt"]


async def test_ingest_paths_are_bounded(tmp_path: Path) -> None:
    async with await PipelineService.open(_spec(tmp_path), registry=_registry()) as service:
        with pytest.raises(ConfigError, match="at most 100 paths"):
            await service.ingest_paths(
                LOCAL_PRINCIPAL, [tmp_path / f"{number}.txt" for number in range(101)]
            )


async def test_ingest_paths_are_bounded_after_a_directory_expands(tmp_path: Path) -> None:
    many = tmp_path / "many"
    many.mkdir()
    for number in range(101):
        (many / f"{number}.txt").write_text("x", encoding="utf-8")

    async with await PipelineService.open(_spec(tmp_path), registry=_registry()) as service:
        with pytest.raises(ConfigError, match="at most 100 paths"):
            await service.ingest_paths(LOCAL_PRINCIPAL, [many])


async def test_ask_rejects_an_empty_query(tmp_path: Path) -> None:
    async with await PipelineService.open(_spec(tmp_path), registry=_registry()) as service:
        with pytest.raises(ConfigError, match="query is empty"):
            await service.ask(LOCAL_PRINCIPAL, "   ")


async def test_open_reports_a_broken_spec_as_config_error(tmp_path: Path) -> None:
    missing = tmp_path / "missing.yaml"
    with pytest.raises(ConfigError, match="cannot load pipeline spec"):
        await PipelineService.open(missing, registry=_registry())

    broken = tmp_path / "broken.yaml"
    broken.write_text("version: [", encoding="utf-8")
    with pytest.raises(ConfigError, match="cannot load pipeline spec"):
        await PipelineService.open(broken, registry=_registry())


async def test_close_closes_every_plugin(tmp_path: Path) -> None:
    ocr = FakeOcr()
    store = FakeStore()
    registry = Registry()
    registry.register_instance("ocr", ocr)
    registry.register_instance("chunker", FakeChunker())
    registry.register_instance("embedder", FakeEmbedder())
    registry.register_instance("store", store)
    registry.register_instance("answerer", FakeAnswerer())

    service = await PipelineService.open(_spec(tmp_path), registry=registry)
    await service.aclose()

    assert ocr.closed
    assert store.closed


class _RecordingStore(FakeStore):
    """Remembers the retrieval depth each call asked for."""

    def __init__(self) -> None:
        super().__init__()
        self.depths: list[int] = []

    async def query(self, ns, vec, k, flt=None):  # type: ignore[no-untyped-def]
        self.depths.append(k)
        return await super().query(ns, vec, k, flt)


async def test_ask_forwards_the_retrieval_window(tmp_path: Path) -> None:
    store = _RecordingStore()
    registry = _registry()
    registry.register_instance("store", store)
    document = tmp_path / "act.txt"
    document.write_text("Акт подписан директором.", encoding="utf-8")

    async with await PipelineService.open(_spec(tmp_path), registry=registry) as service:
        await service.ingest_paths(LOCAL_PRINCIPAL, [document])
        narrow = await service.ask(LOCAL_PRINCIPAL, "акт", k=1)
        await service.ask(LOCAL_PRINCIPAL, "акт", k=2, candidates=5)

    assert store.depths == [40, 5], "k cuts the result; candidates overrides the pool"
    assert len(narrow.citations) == 1, "the answerer must see the requested window"


async def test_ask_window_is_bounded(tmp_path: Path) -> None:
    async with await PipelineService.open(_spec(tmp_path), registry=_registry()) as service:
        with pytest.raises(ConfigError, match="k must be"):
            await service.ask(LOCAL_PRINCIPAL, "акт", k=0)
        with pytest.raises(ConfigError, match="k must be"):
            await service.ask(LOCAL_PRINCIPAL, "акт", k=51)
        with pytest.raises(ConfigError, match="candidates must be"):
            await service.ask(LOCAL_PRINCIPAL, "акт", candidates=201)


class _CountingOcr(FakeOcr):
    """Counts OCR runs: a deduplicated upload must not call the engine twice."""

    def __init__(self) -> None:
        super().__init__()
        self.calls = 0

    async def to_document(self, raw):  # type: ignore[no-untyped-def]
        self.calls += 1
        return await super().to_document(raw)


PDF = "%PDF-1.7\nАкт подписан директором.\n".encode()


async def test_an_uploaded_title_wins_but_the_ocr_heading_is_kept(tmp_path: Path) -> None:
    async with await PipelineService.open(
        _spec(tmp_path),
        registry=_registry(ocr=TitledOcr),
        uploads_root=tmp_path / "uploads",
    ) as service:
        staged = await service.stage_upload(LOCAL_PRINCIPAL, name=r"C:\scans\scan.pdf", data=PDF)
        report = await service.ingest_upload(
            LOCAL_PRINCIPAL, staged.upload_id, title="Мой акт", name=staged.name
        )
        pages = await service.document_pages(LOCAL_PRINCIPAL, report.document_id)

    assert staged.media_type == "application/pdf"
    assert staged.name == "scan.pdf"
    assert report.title == "Мой акт", "a name typed by the uploader is data and wins"
    assert report.title_source == "uploader"
    assert report.heading == "Договор аренды", "the OCR heading is not destroyed"
    assert report.origin == "upload"
    assert pages.title == "Мой акт"
    assert pages.source_name == "scan.pdf"
    assert pages.pages[0].blocks[0].type == "title"


async def test_the_same_bytes_are_ocr_ed_once(tmp_path: Path) -> None:
    ocr = _CountingOcr()
    registry = _registry()
    registry.register_instance("ocr", ocr)

    async with await PipelineService.open(
        _spec(tmp_path), registry=registry, uploads_root=tmp_path / "uploads"
    ) as service:
        staged = await service.stage_upload(LOCAL_PRINCIPAL, name="act.pdf", data=PDF)
        first = await service.ingest_upload(LOCAL_PRINCIPAL, staged.upload_id, name=staged.name)
        again = await service.stage_upload(LOCAL_PRINCIPAL, name="copy.pdf", data=PDF)
        second = await service.ingest_upload(LOCAL_PRINCIPAL, again.upload_id, name=again.name)
        corpus = await service.document_page(LOCAL_PRINCIPAL)

    assert second.document_id == first.document_id, "the bytes are the identity"
    assert second.chunks == first.chunks
    assert second.pages == first.pages
    assert ocr.calls == 1, "a repeated upload must not run OCR again"
    assert len(corpus.documents) == 1


async def test_delete_removes_the_document_from_both_reads(tmp_path: Path) -> None:
    async with await PipelineService.open(
        _spec(tmp_path), registry=_registry(), uploads_root=tmp_path / "uploads"
    ) as service:
        staged = await service.stage_upload(LOCAL_PRINCIPAL, name="act.pdf", data=PDF)
        report = await service.ingest_upload(LOCAL_PRINCIPAL, staged.upload_id, name=staged.name)
        removed = await service.delete_document(LOCAL_PRINCIPAL, report.document_id)
        corpus = await service.document_page(LOCAL_PRINCIPAL)
        pages = await service.document_pages(LOCAL_PRINCIPAL, report.document_id)
        with pytest.raises(DocumentNotFound, match="not found"):
            await service.delete_document(LOCAL_PRINCIPAL, report.document_id)

    assert removed.chunks == report.chunks
    assert corpus.documents == ()
    assert pages.pages == ()


async def test_scan_names_added_changed_and_missing(tmp_path: Path) -> None:
    connector = FakeConnector({"a.txt": "Первый.".encode(), "b.txt": "Второй.".encode()})
    registry = _registry({})
    registry.register_instance("connector", connector)

    async with await PipelineService.open(
        _spec(tmp_path, CORPUS_SPEC),
        registry=registry,
        uploads_root=tmp_path / "uploads",
    ) as service:
        before = await service.sources(LOCAL_PRINCIPAL)
        await service.ingest_source(LOCAL_PRINCIPAL, "a.txt")
        after = await service.sources(LOCAL_PRINCIPAL)
        first = await service.scan_sources(LOCAL_PRINCIPAL)

        connector._docs["a.txt"] = "Первый, но изменённый.".encode()
        second = await service.scan_sources(LOCAL_PRINCIPAL)

        del connector._docs["a.txt"]
        third = await service.scan_sources(LOCAL_PRINCIPAL)

    assert [(item.uri, item.document_id) for item in before.sources] == [
        ("a.txt", ""),
        ("b.txt", ""),
    ]
    assert before.connector == "fake"
    assert before.location == ""
    assert after.sources[0].uri == "a.txt"
    assert after.sources[0].document_id
    assert after.sources[0].pages == 1
    assert after.sources[0].size == 0, "a connector without a size reports unknown, not zero bytes"
    assert after.sources[1].document_id == "", "a list knows the address, not the bytes"

    assert first.scanned_at <= second.scanned_at

    assert [change.uri for change in first.unchanged] == ["a.txt"]
    assert [change.uri for change in first.added] == ["b.txt"]
    assert first.changed == ()
    assert [change.uri for change in second.changed] == ["a.txt"]
    assert second.changed[0].document_id
    assert [change.uri for change in third.missing] == ["a.txt"]
    assert third.missing[0].document_id == second.changed[0].document_id


async def test_source_size_is_the_discovery_attribute(tmp_path: Path) -> None:
    connector = SizedConnector({"a.txt": b"12345"})
    registry = _registry({})
    registry.register_instance("connector", connector)

    async with await PipelineService.open(
        _spec(tmp_path, CORPUS_SPEC),
        registry=registry,
        uploads_root=tmp_path / "uploads",
    ) as service:
        view = await service.sources(LOCAL_PRINCIPAL)

    assert view.sources[0].size == 5
    assert view.connector == "fake"


async def test_a_changed_source_replaces_the_previous_document(tmp_path: Path) -> None:
    connector = FakeConnector({"a.txt": "Первая версия.".encode()})
    registry = _registry({})
    registry.register_instance("connector", connector)

    async with await PipelineService.open(
        _spec(tmp_path, CORPUS_SPEC), registry=registry
    ) as service:
        first = await service.ingest_source(LOCAL_PRINCIPAL, "a.txt")
        connector._docs["a.txt"] = "Вторая версия.".encode()
        second = await service.ingest_source(LOCAL_PRINCIPAL, "a.txt")
        corpus = await service.document_page(LOCAL_PRINCIPAL)

    assert second.document_id != first.document_id
    assert [document.document_id for document in corpus.documents] == [second.document_id]


async def test_a_correction_survives_the_next_ingest(tmp_path: Path) -> None:
    """ADR-0044: a human page is not something the next scan quietly overwrites.

    The correction is written as a whole page, then the very same file is ingested again.
    The chunks that come out spell the person's text, and the run says out loud that it
    skipped a page instead of replaying OCR over it.
    """
    document = tmp_path / "act.txt"
    document.write_text("Акт подписан директором. Оплата произведена вовремя.", encoding="utf-8")

    # `layouts_path` is per-test: a document id is a content hash, so a shared file would
    # carry one test's revision into the next and turn a fresh page into a conflict.
    async with await PipelineService.open(
        _spec(tmp_path), registry=_registry(), layouts_path=tmp_path / "layouts.json"
    ) as service:
        first = await service.ingest_paths(LOCAL_PRINCIPAL, [document])
        page = (await service.document_pages(LOCAL_PRINCIPAL, first[0].document_id)).pages[0]
        corrected = PageView.from_page(page.to_page()).model_copy(
            update={
                "blocks": (
                    page.blocks[0].model_copy(update={"text": "Акт подписан Петровым."}),
                    *page.blocks[1:],
                )
            }
        )
        await service.put_page_layout(
            LOCAL_PRINCIPAL, first[0].document_id, 0, corrected, expected_revision=0
        )
        steps: list[IngestEvent] = []
        second = await service.ingest_file(LOCAL_PRINCIPAL, document, progress=steps.append)
        chunks = await service.document_chunks(LOCAL_PRINCIPAL, first[0].document_id)
        reader = await service.document_pages(LOCAL_PRINCIPAL, first[0].document_id)

    assert second.document_id == first[0].document_id
    assert "Акт подписан Петровым." in " ".join(chunk.text for chunk in chunks.chunks)
    assert "Директором" not in " ".join(chunk.text for chunk in chunks.chunks).title()
    assert any(
        event.notice is not None
        and event.notice.kind == IngestNoticeKind.APPLIED_CORRECTIONS
        and event.notice.count == 1
        for event in steps
    )
    assert reader.pages[0].blocks[0].text == "Акт подписан Петровым."


async def test_a_second_ingest_keeps_the_machine_reading_under_the_correction(
    tmp_path: Path,
) -> None:
    """The store remembers what OCR read, even while the reader is shown the correction.

    Keeping the human pages as the document's own text would make «вернуть машинную
    разметку» return the very text the person had just removed — a delete that does nothing,
    which is worse than a delete that says it is not allowed.
    """
    document = tmp_path / "act.txt"
    document.write_text("Акт подписан директором. Оплата произведена вовремя.", encoding="utf-8")

    async with await PipelineService.open(
        _spec(tmp_path), registry=_registry(), layouts_path=tmp_path / "layouts.json"
    ) as service:
        first = await service.ingest_paths(LOCAL_PRINCIPAL, [document])
        document_id = first[0].document_id
        page = (await service.document_pages(LOCAL_PRINCIPAL, document_id)).pages[0]
        machine = page.blocks[0].text
        corrected = PageView.from_page(page.to_page()).model_copy(
            update={
                "blocks": (
                    page.blocks[0].model_copy(update={"text": "Акт подписан Петровым."}),
                    *page.blocks[1:],
                )
            }
        )
        await service.put_page_layout(
            LOCAL_PRINCIPAL, document_id, 0, corrected, expected_revision=0
        )
        await service.ingest_file(LOCAL_PRINCIPAL, document)
        after_undo = await service.delete_page_layout(
            LOCAL_PRINCIPAL, document_id, 0, expected_revision=1
        )
        reader = await service.document_pages(LOCAL_PRINCIPAL, document_id)

    assert after_undo.revision == 0
    assert reader.pages[0].blocks[0].text == machine


async def test_a_second_ingest_keeps_tags_and_a_typed_title(tmp_path: Path) -> None:
    """The same file read again is the same document: tags and a rename are data."""
    document = tmp_path / "act.txt"
    document.write_text("Акт подписан директором. Оплата произведена вовремя.", encoding="utf-8")

    async with await PipelineService.open(_spec(tmp_path), registry=_registry()) as service:
        first = await service.ingest_paths(LOCAL_PRINCIPAL, [document])
        await service.update_document_meta(
            LOCAL_PRINCIPAL,
            first[0].document_id,
            title="Мой акт",
            attrs={"project": "alpha"},
        )

        second = await service.ingest_file(LOCAL_PRINCIPAL, document)

        corpus = await service.document_page(LOCAL_PRINCIPAL)
        hits = await service.search(
            LOCAL_PRINCIPAL, "акт", flt=StoreFilter(attrs={"project": "alpha"})
        )

    assert second.document_id == first[0].document_id
    stored = next(item for item in corpus.documents if item.document_id == second.document_id)
    assert (stored.title, stored.title_source) == ("Мой акт", "uploader")
    assert stored.attrs.get("project") == "alpha"
    assert hits, "a repeat ingest dropped the tag from the chunks the filter reads"


async def test_a_changed_source_keeps_tags_and_a_typed_title(tmp_path: Path) -> None:
    """A new version of a connector file is a new reading, not a new document's metadata."""
    connector = FakeConnector({"a.txt": "Первая версия.".encode()})
    registry = _registry({})
    registry.register_instance("connector", connector)

    async with await PipelineService.open(
        _spec(tmp_path, CORPUS_SPEC), registry=registry
    ) as service:
        first = await service.ingest_source(LOCAL_PRINCIPAL, "a.txt")
        await service.update_document_meta(
            LOCAL_PRINCIPAL,
            first.document_id,
            title="Мой акт",
            attrs={"project": "alpha"},
        )

        connector._docs["a.txt"] = "Вторая версия.".encode()
        second = await service.ingest_source(LOCAL_PRINCIPAL, "a.txt")

        corpus = await service.document_page(LOCAL_PRINCIPAL)
        hits = await service.search(
            LOCAL_PRINCIPAL, "версия", flt=StoreFilter(attrs={"project": "alpha"})
        )

    assert second.document_id != first.document_id
    stored = next(item for item in corpus.documents if item.document_id == second.document_id)
    assert (stored.title, stored.title_source) == ("Мой акт", "uploader")
    assert stored.attrs.get("project") == "alpha"
    assert hits, "a replaced source dropped the tag from the chunks the filter reads"


async def test_a_name_typed_for_a_source_wins_and_survives_the_next_reading(
    tmp_path: Path,
) -> None:
    """A typed name is data on the document: later readings keep it, a newer one replaces it."""
    connector = FakeConnector({"a.txt": "Первая версия.".encode()})
    registry = _registry({})
    registry.register_instance("connector", connector)

    async def stored(service: PipelineService, document_id: str) -> tuple[str, str]:
        corpus = await service.document_page(LOCAL_PRINCIPAL)
        found = next(item for item in corpus.documents if item.document_id == document_id)
        return found.title, found.title_source

    async with await PipelineService.open(
        _spec(tmp_path, CORPUS_SPEC), registry=registry
    ) as service:
        first = await service.ingest_source(LOCAL_PRINCIPAL, "a.txt", title="Мой акт")
        named = await stored(service, first.document_id)

        connector._docs["a.txt"] = "Вторая версия.".encode()
        second = await service.ingest_source(LOCAL_PRINCIPAL, "a.txt")
        kept = await stored(service, second.document_id)

        connector._docs["a.txt"] = "Третья версия.".encode()
        third = await service.ingest_source(LOCAL_PRINCIPAL, "a.txt", title="Акт, редакция 3")
        renamed = await stored(service, third.document_id)

    assert named == ("Мой акт", "uploader")
    assert kept == ("Мой акт", "uploader")
    assert renamed == ("Акт, редакция 3", "uploader")


def test_saving_a_page_rebuilds_tables_from_its_text() -> None:
    """`tables` is data derived from the block's markup, not a stale copy from the editor."""
    old = ({"rows": ({"cells": ({"text": "старая", "rowspan": 1, "colspan": 1},)},)},)
    view = PageView(
        index=0,
        blocks=(
            {
                "block_id": "table-1",
                "type": "table",
                "text": "<table><tr><td>новая</td></tr></table>",
                "tables": old,
            },
            {
                "block_id": "text-1",
                "type": "text",
                "text": "просто текст",
                "tables": old,
            },
        ),
    )

    page = view.to_page()

    assert [cell.text for cell in page.blocks[0].tables[0].rows[0].cells] == ["новая"]
    assert page.blocks[1].tables == (), "a text block must not keep phantom tables"


async def test_documents_named_by_id_are_read_in_one_call(tmp_path: Path) -> None:
    # A search list knows the ten documents it is about. Asking once per id for a name and
    # a page count was one request per row; the ids are a set, so they are answered as one.
    documents = {name: name.encode() for name in ("a", "b", "c")}
    async with await PipelineService.open(
        _spec(tmp_path, CORPUS_SPEC), registry=_registry(documents)
    ) as service:
        await service.ingest_corpus(LOCAL_PRINCIPAL)
        everything = await service.document_page(LOCAL_PRINCIPAL)
        wanted = [item.document_id for item in everything.documents]
        rows = await service.document_rows(LOCAL_PRINCIPAL, [wanted[2], wanted[0], "gone"])

    # In the order asked, without the id the corpus does not hold.
    assert [row.document_id for row in rows] == [wanted[2], wanted[0]]
    assert all(row.display_name for row in rows)


async def test_a_document_row_says_how_many_pages_it_has(tmp_path: Path) -> None:
    # The covered range is one for a one-page document and says nothing about the count: a
    # search row printed «стр. 6» on a six-page document and «стр. 1» on a one-page one.
    document = tmp_path / "act.txt"
    document.write_text("Акт подписан.", encoding="utf-8")

    async with await PipelineService.open(_spec(tmp_path), registry=_registry()) as service:
        await service.ingest_paths(LOCAL_PRINCIPAL, [document])
        page = await service.document_page(LOCAL_PRINCIPAL)

    assert page.documents[0].pages == 1
