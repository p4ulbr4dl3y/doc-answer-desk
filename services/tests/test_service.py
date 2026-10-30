"""Use cases: build a pipeline from a spec, ingest, ask, close."""

from __future__ import annotations

from pathlib import Path

import pytest
from ocrrag_core import ConfigError, Registry, StoreFilter, registry_with
from ocrrag_core.testing import (
    FakeAnswerer,
    FakeChunker,
    FakeConnector,
    FakeEmbedder,
    FakeOcr,
    FakeStore,
)
from ocrrag_services import LOCAL_PRINCIPAL, Forbidden, PipelineService, Principal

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


def _registry(docs: dict[str, bytes] | None = None) -> Registry:
    items = {
        "ocr": {"fake": FakeOcr},
        "chunker": {"fake": FakeChunker},
        "embedder": {"fake": FakeEmbedder},
        "store": {"fake": FakeStore},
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
        assert await service.documents(LOCAL_PRINCIPAL) == ()
        report = (await service.ingest_paths(LOCAL_PRINCIPAL, [document]))[0]
        documents = await service.documents(LOCAL_PRINCIPAL)

    assert [item.document_id for item in documents] == [report.document_id]
    assert documents[0].chunks == report.chunks
    assert (documents[0].page_from, documents[0].page_to) == (0, 0)


async def test_documents_need_the_search_scope(tmp_path: Path) -> None:
    reader = Principal(subject="token:reader", scopes=frozenset({"search"}), kind="token")
    asker = Principal(subject="token:asker", scopes=frozenset({"ask"}), kind="token")

    async with await PipelineService.open(_spec(tmp_path), registry=_registry()) as service:
        assert await service.documents(reader) == ()
        with pytest.raises(Forbidden, match="search"):
            await service.documents(asker)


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

    assert store.depths == [1, 5], "candidates widens the pool before the k cut"
    assert len(narrow.citations) == 1, "the answerer must see the requested window"


async def test_ask_window_is_bounded(tmp_path: Path) -> None:
    async with await PipelineService.open(_spec(tmp_path), registry=_registry()) as service:
        with pytest.raises(ConfigError, match="k must be"):
            await service.ask(LOCAL_PRINCIPAL, "акт", k=0)
        with pytest.raises(ConfigError, match="k must be"):
            await service.ask(LOCAL_PRINCIPAL, "акт", k=51)
        with pytest.raises(ConfigError, match="candidates must be"):
            await service.ask(LOCAL_PRINCIPAL, "акт", candidates=201)
