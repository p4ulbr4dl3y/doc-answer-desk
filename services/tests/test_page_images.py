"""Page rasters and original bytes: blob first, connector second, cache once.

The service must answer "show me page 3" without the caller knowing whether the document
came from an upload or a connector scan. These tests use real PDF bytes and a fake OCR
that only needs the hash: rendering is the thing under test, not recognition.
"""

from __future__ import annotations

import hashlib
import io
from pathlib import Path

import pytest
from ocrrag_core import (
    BBox,
    Block,
    ConfigError,
    Document,
    Page,
    Registry,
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
    MAX_PAGE_MAX_SIDE,
    DocumentNotFound,
    PipelineService,
    SourceGone,
)
from PIL import Image

_STAGES = """
version: "2"
corpus: test
corpus_version: v1
options:
  chunk: {min_tokens: 1}
stages:
  - {port: ocr, plugin: fake}
  - {port: chunker, plugin: fake}
  - {port: embedder, plugin: fake}
  - {port: store, plugin: fake}
  - {port: answerer, plugin: fake}
"""

CONNECTOR_SPEC = _STAGES.replace(
    "  - {port: ocr, plugin: fake}",
    "  - {port: connector, plugin: fake}\n  - {port: ocr, plugin: fake}",
)


def pdf_bytes(pages: int = 1) -> bytes:
    images = [Image.new("RGB", (240, 160), "white") for _ in range(pages)]
    buffer = io.BytesIO()
    images[0].save(
        buffer,
        format="PDF",
        save_all=True,
        append_images=images[1:],
        resolution=72,
    )
    return buffer.getvalue()


class ScanOcr(FakeOcr):
    """A document with real geometry but no text decoding: the bytes are a PDF, not utf-8."""

    def __init__(self, pages: int = 1) -> None:
        super().__init__()
        self.pages = pages

    async def to_document(self, raw):  # type: ignore[no-untyped-def]
        return Document(
            id="",
            source=raw.uri,
            content_hash=raw.content_hash,
            media_type=raw.media_type,
            pages=tuple(
                Page(
                    index=index,
                    width=240,
                    height=160,
                    blocks=(
                        Block(
                            id=f"p{index}-b0",
                            text="скан страницы",
                            bbox=BBox(x0=0, y0=0, x1=10, y1=10),
                        ),
                    ),
                )
                for index in range(self.pages)
            ),
        )


class CountingConnector(FakeConnector):
    """Counts fetches: the second page request must not touch the connector again."""

    def __init__(self, docs: dict[str, bytes]) -> None:
        super().__init__(docs)
        self.fetches = 0

    async def fetch(self, ref):  # type: ignore[no-untyped-def]
        self.fetches += 1
        return await super().fetch(ref)


def registry(ocr: ScanOcr, connector: FakeConnector | None = None) -> Registry:
    items = {
        "ocr": {"fake": lambda: ocr},
        "chunker": {"fake": FakeChunker},
        "embedder": {"fake": FakeEmbedder},
        "store": {"fake": FakeStore},
        "answerer": {"fake": FakeAnswerer},
    }
    if connector is not None:
        items["connector"] = {"fake": lambda: connector}
    return registry_with(items)


def spec(tmp_path: Path, text: str) -> Path:
    path = tmp_path / "pipeline.yaml"
    path.write_text(text, encoding="utf-8")
    return path


async def open_service(
    tmp_path: Path,
    *,
    pages: int = 1,
    connector: FakeConnector | None = None,
) -> PipelineService:
    return await PipelineService.open(
        spec(tmp_path, CONNECTOR_SPEC if connector is not None else _STAGES),
        registry=registry(ScanOcr(pages), connector),
        uploads_root=tmp_path / "uploads",
        page_cache_root=tmp_path / "pages",
    )


async def ingested_upload(service: PipelineService) -> tuple[str, bytes]:
    data = pdf_bytes()
    staged = await service.stage_upload(LOCAL_PRINCIPAL, name="scan.pdf", data=data)
    report = await service.ingest_upload(LOCAL_PRINCIPAL, staged.upload_id, name=staged.name)
    return report.document_id, data


# --- deletion --------------------------------------------------------------


async def test_delete_removes_the_blob_and_pages_of_only_that_document(tmp_path: Path) -> None:
    first_data = pdf_bytes(1)
    second_data = pdf_bytes(2)
    async with await open_service(tmp_path) as service:
        first_staged = await service.stage_upload(
            LOCAL_PRINCIPAL, name="first.pdf", data=first_data
        )
        second_staged = await service.stage_upload(
            LOCAL_PRINCIPAL, name="second.pdf", data=second_data
        )
        first = await service.ingest_upload(
            LOCAL_PRINCIPAL, first_staged.upload_id, name=first_staged.name
        )
        second = await service.ingest_upload(
            LOCAL_PRINCIPAL, second_staged.upload_id, name=second_staged.name
        )
        await service.page_image(LOCAL_PRINCIPAL, first.document_id, 0)
        await service.page_image(LOCAL_PRINCIPAL, second.document_id, 0)

        removed = await service.delete_document(LOCAL_PRINCIPAL, first.document_id)
        corpus = await service.document_page(LOCAL_PRINCIPAL)
        still_there = await service.page_image(LOCAL_PRINCIPAL, second.document_id, 0)
        with pytest.raises(DocumentNotFound, match="not found"):
            await service.delete_document(LOCAL_PRINCIPAL, first.document_id)

    first_digest = hashlib.sha256(first_data).hexdigest()
    second_digest = hashlib.sha256(second_data).hexdigest()
    first_blob = tmp_path / "uploads" / first_digest[:2] / first_digest
    second_blob = tmp_path / "uploads" / second_digest[:2] / second_digest

    assert removed.chunks == first.chunks
    assert [item.document_id for item in corpus.documents] == [second.document_id]
    assert not first_blob.exists(), "the deleted document's bytes are gone"
    assert not list((tmp_path / "pages" / first_digest[:2]).glob(f"{first_digest}-*.webp"))
    assert second_blob.is_file(), "another document keeps its bytes"
    assert list((tmp_path / "pages" / second_digest[:2]).glob(f"{second_digest}-*.webp"))
    assert still_there.content_hash == second_digest


async def test_delete_succeeds_when_the_blob_and_page_cache_are_already_gone(
    tmp_path: Path,
) -> None:
    async with await open_service(tmp_path) as service:
        document_id, data = await ingested_upload(service)
        digest = hashlib.sha256(data).hexdigest()
        (tmp_path / "uploads" / digest[:2] / digest).unlink()

        removed = await service.delete_document(LOCAL_PRINCIPAL, document_id)

        assert removed.chunks > 0
        with pytest.raises(DocumentNotFound, match="not found"):
            await service.delete_document(LOCAL_PRINCIPAL, document_id)


# --- rendering -------------------------------------------------------------


async def test_a_page_is_rendered_from_stored_upload_bytes(tmp_path: Path) -> None:
    async with await open_service(tmp_path) as service:
        document_id, _ = await ingested_upload(service)
        image = await service.page_image(LOCAL_PRINCIPAL, document_id, 0)

    assert image.media_type == "image/webp"
    assert image.data.startswith(b"RIFF")
    assert Image.open(io.BytesIO(image.data)).size == (480, 320)
    assert image.content_hash
    assert (tmp_path / "pages" / image.content_hash[:2]).is_dir()


async def test_a_page_is_cached_and_not_rendered_twice(tmp_path: Path) -> None:
    async with await open_service(tmp_path) as service:
        document_id, _ = await ingested_upload(service)
        first = await service.page_image(LOCAL_PRINCIPAL, document_id, 0)
        second = await service.page_image(LOCAL_PRINCIPAL, document_id, 0)

    assert first.data == second.data
    cache = tmp_path / "pages" / first.content_hash[:2]
    assert [path.name for path in cache.iterdir()] == [f"{first.content_hash}-0-1600.webp"]


async def test_a_connector_document_is_fetched_once(tmp_path: Path) -> None:
    connector = CountingConnector({"scan.pdf": pdf_bytes()})
    async with await open_service(tmp_path, connector=connector) as service:
        report = await service.ingest_source(LOCAL_PRINCIPAL, "scan.pdf")
        fetched_for_ingest = connector.fetches
        await service.page_image(LOCAL_PRINCIPAL, report.document_id, 0)
        await service.page_image(LOCAL_PRINCIPAL, report.document_id, 0)

    # Ingest reads the file once; the first page read fetches it again because an earlier
    # index has no local blob. The second page read is served from the blob store.
    assert connector.fetches == fetched_for_ingest + 1


async def test_a_page_beyond_the_end_is_a_not_found(tmp_path: Path) -> None:
    async with await open_service(tmp_path) as service:
        document_id, _ = await ingested_upload(service)
        with pytest.raises(DocumentNotFound, match="has no page 1"):
            await service.page_image(LOCAL_PRINCIPAL, document_id, 1)

    assert not (tmp_path / "pages").exists()


async def test_an_unknown_document_is_a_not_found(tmp_path: Path) -> None:
    async with await open_service(tmp_path) as service:
        with pytest.raises(DocumentNotFound):
            await service.page_image(LOCAL_PRINCIPAL, "nope", 0)


async def test_max_side_is_bounded(tmp_path: Path) -> None:
    async with await open_service(tmp_path) as service:
        document_id, _ = await ingested_upload(service)
        with pytest.raises(ConfigError, match="max_side"):
            await service.page_image(
                LOCAL_PRINCIPAL, document_id, 0, max_side=MAX_PAGE_MAX_SIDE + 1
            )


# --- source gone -----------------------------------------------------------


async def test_an_upload_whose_blob_disappeared_is_gone(tmp_path: Path) -> None:
    async with await open_service(tmp_path) as service:
        document_id, data = await ingested_upload(service)
        blob = tmp_path / "uploads"
        for path in blob.rglob("*"):
            if path.is_file():
                path.unlink()
        with pytest.raises(SourceGone, match="stored bytes"):
            await service.page_image(LOCAL_PRINCIPAL, document_id, 0)
        with pytest.raises(SourceGone):
            await service.document_raw(LOCAL_PRINCIPAL, document_id)

    assert data  # the fixture was real, only the copy is gone


async def test_a_connector_that_cannot_answer_is_gone(tmp_path: Path) -> None:
    docs: dict[str, bytes] = {"scan.pdf": pdf_bytes()}
    connector = CountingConnector(docs)
    async with await open_service(tmp_path, connector=connector) as service:
        report = await service.ingest_source(LOCAL_PRINCIPAL, "scan.pdf")
        connector._docs.clear()
        with pytest.raises(SourceGone, match="cannot read the source"):
            await service.page_image(LOCAL_PRINCIPAL, report.document_id, 0)


async def test_a_changed_source_is_not_shown_under_the_old_citation(tmp_path: Path) -> None:
    docs: dict[str, bytes] = {"scan.pdf": pdf_bytes()}
    connector = CountingConnector(docs)
    async with await open_service(tmp_path, connector=connector) as service:
        report = await service.ingest_source(LOCAL_PRINCIPAL, "scan.pdf")
        for path in (tmp_path / "uploads").rglob("*"):
            if path.is_file():
                path.unlink()
        connector._docs["scan.pdf"] = pdf_bytes() + b"\n% changed"
        with pytest.raises(SourceGone, match="changed after indexing"):
            await service.page_image(LOCAL_PRINCIPAL, report.document_id, 0)


# --- raw bytes -------------------------------------------------------------


async def test_raw_bytes_are_the_indexed_bytes_with_a_sniffed_type(tmp_path: Path) -> None:
    async with await open_service(tmp_path) as service:
        document_id, data = await ingested_upload(service)
        raw = await service.document_raw(LOCAL_PRINCIPAL, document_id)

    assert raw.data == data
    assert raw.media_type == "application/pdf"
    assert raw.content_hash


async def test_a_text_document_has_no_original_scan(tmp_path: Path) -> None:
    document = tmp_path / "act.txt"
    document.write_text("Акт подписан.", encoding="utf-8")
    async with await open_service(tmp_path) as service:
        report = (await service.ingest_paths(LOCAL_PRINCIPAL, [document]))[0]
        with pytest.raises(SourceGone):
            await service.document_raw(LOCAL_PRINCIPAL, report.document_id)
