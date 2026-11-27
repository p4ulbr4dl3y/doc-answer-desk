"""Reading a page — or a document — a second time (ADR-0044, clause 18).

Two different repairs, one rule: a re-read replaces what the *machine* said. A page a person
took over is not the machine's to replace, and the cheap unit is the page — 168 OCR calls to
fix one mangled page would be a tool nobody uses.
"""

from __future__ import annotations

import io
from pathlib import Path

import pytest
from ocrrag_core import (
    BBox,
    Block,
    ConfigError,
    Document,
    IngestEvent,
    IngestNoticeKind,
    Page,
    Registry,
    StoreFilter,
    registry_with,
)
from ocrrag_core.testing import (
    FakeAnswerer,
    FakeChunker,
    FakeEmbedder,
    FakeOcr,
    FakeStore,
)
from ocrrag_services import (
    LOCAL_PRINCIPAL,
    DocumentNotFound,
    PageView,
    PipelineService,
)
from PIL import Image

_SPEC = """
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


def pdf_bytes(pages: int) -> bytes:
    images = [Image.new("RGB", (240, 160), "white") for _ in range(pages)]
    buffer = io.BytesIO()
    images[0].save(buffer, format="PDF", save_all=True, append_images=images[1:], resolution=72)
    return buffer.getvalue()


class RereadingOcr(FakeOcr):
    """A scan reader that numbers its passes, so a second reading differs from the first.

    A real engine is re-read because it changed; the only way to see what happens to a
    correction is for the second pass to say something else.
    """

    def __init__(self) -> None:
        super().__init__()
        # Per instance: a class counter carries one test's passes into the next, so the
        # exact "чтение 2" assertion below only held in the order the module happened to run.
        self.passes = 0

    async def to_document(self, raw):  # type: ignore[no-untyped-def]
        # A re-read hands the engine one rendered page; an ingest hands it the file.
        count = 1 if raw.media_type.startswith("image/") else 2
        self.passes += 1
        reading = f"чтение {self.passes}"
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
                            text=f"{reading} страницы {index}",
                            bbox=BBox(x0=0, y0=0, x1=200, y1=20),
                        ),
                    ),
                )
                for index in range(count)
            ),
        )


def registry() -> Registry:
    return registry_with(
        {
            "ocr": {"fake": RereadingOcr},
            "chunker": {"fake": FakeChunker},
            "embedder": {"fake": FakeEmbedder},
            "store": {"fake": FakeStore},
            "answerer": {"fake": FakeAnswerer},
        }
    )


async def open_service(tmp_path: Path) -> PipelineService:
    path = tmp_path / "pipeline.yaml"
    path.write_text(_SPEC, encoding="utf-8")
    return await PipelineService.open(
        path,
        registry=registry(),
        uploads_root=tmp_path / "uploads",
        page_cache_root=tmp_path / "pages",
        layouts_path=tmp_path / "layouts.json",
    )


async def ingested(tmp_path: Path, service: PipelineService, pages: int = 2) -> str:
    staged = await service.stage_upload(LOCAL_PRINCIPAL, name="scan.pdf", data=pdf_bytes(pages))
    report = await service.ingest_upload(LOCAL_PRINCIPAL, staged.upload_id, name=staged.name)
    return report.document_id


def page_texts(document: Document) -> list[list[str]]:
    return [[block.text for block in page.blocks] for page in document.pages]


def corrected(page: PageView, index: int, text: str) -> PageView:
    """The page as a person leaves it: one line, their own, in place of the machine's."""
    return PageView(
        index=index,
        width=page.width,
        height=page.height,
        blocks=(
            {
                "block_id": f"{index}:human",
                "type": "text",
                "text": text,
                "bbox": None,
                "tables": (),
            },
        ),
    )


async def test_a_page_is_read_again_and_only_that_page_changes(tmp_path: Path) -> None:
    async with await open_service(tmp_path) as service:
        document_id = await ingested(tmp_path, service)
        before = await service.document_pages(LOCAL_PRINCIPAL, document_id)

        report = await service.reread_page(LOCAL_PRINCIPAL, document_id, 1)

        after = await service.document_pages(LOCAL_PRINCIPAL, document_id)

    # The engine read one rendered page, not the file: the block it returned belongs to that
    # raster, and the answer carries it instead of making the caller fetch the page to diff.
    assert [block.text for block in report.blocks] == ["чтение 2 страницы 0"]
    assert report.chunks > 0
    # Only the page that was asked for changed; its neighbour kept the first reading.
    assert [block.text for block in after.pages[1].blocks] == ["чтение 2 страницы 0"]
    assert [block.text for block in after.pages[0].blocks] == [
        block.text for block in before.pages[0].blocks
    ]


async def test_a_page_a_person_corrected_is_not_read_again(tmp_path: Path) -> None:
    async with await open_service(tmp_path) as service:
        document_id = await ingested(tmp_path, service)
        pages = await service.document_pages(LOCAL_PRINCIPAL, document_id)
        await service.put_page_layout(
            LOCAL_PRINCIPAL,
            document_id,
            1,
            corrected(pages.pages[1], 1, "исправлено человеком"),
            expected_revision=0,
        )

        with pytest.raises(ConfigError, match="сначала верните машинную разметку"):
            await service.reread_page(LOCAL_PRINCIPAL, document_id, 1)


async def test_a_document_re_read_keeps_the_page_a_person_corrected(tmp_path: Path) -> None:
    async with await open_service(tmp_path) as service:
        document_id = await ingested(tmp_path, service)
        pages = await service.document_pages(LOCAL_PRINCIPAL, document_id)
        await service.put_page_layout(
            LOCAL_PRINCIPAL,
            document_id,
            0,
            corrected(pages.pages[0], 0, "исправлено человеком"),
            expected_revision=0,
        )
        heard: list[IngestEvent] = []

        report = await service.reread_document(LOCAL_PRINCIPAL, document_id, progress=heard.append)

        after = await service.document_pages(LOCAL_PRINCIPAL, document_id)
        review = await service.document_review(LOCAL_PRINCIPAL, document_id)

    assert report.kept == 1, "a re-read must say how much of a person's work it kept"
    assert any(
        event.notice is not None
        and event.notice.kind == IngestNoticeKind.KEPT_CORRECTED
        and event.notice.count == 1
        for event in heard
    )
    # The corrected page is still there, at its revision, and the machine did not touch it.
    assert [block.text for block in after.pages[0].blocks] == ["исправлено человеком"]
    assert review.corrected == 1
    # The page nobody corrected took the second reading, not the first one again.
    assert after.pages[1].blocks[0].text == "чтение 2 страницы 1"


async def test_a_document_re_read_of_an_unknown_document_is_not_found(tmp_path: Path) -> None:
    async with await open_service(tmp_path) as service:
        with pytest.raises(DocumentNotFound):
            await service.reread_document(LOCAL_PRINCIPAL, "nope")


async def test_a_re_read_names_the_document_the_way_a_person_does(tmp_path: Path) -> None:
    async with await open_service(tmp_path) as service:
        document_id = await ingested(tmp_path, service)
        await service.update_document_meta(LOCAL_PRINCIPAL, document_id, title="Мой договор")

        label = await service.document_label(LOCAL_PRINCIPAL, document_id)

    # A job card shows this; a content hash is not a name a person recognises.
    assert label == "Мой договор"


async def test_a_document_re_read_keeps_tags_and_a_typed_title(tmp_path: Path) -> None:
    """A new reading is not a new document: a tag and an uploader's name survive it."""
    async with await open_service(tmp_path) as service:
        document_id = await ingested(tmp_path, service)
        await service.update_document_meta(
            LOCAL_PRINCIPAL,
            document_id,
            title="Мой договор",
            attrs={"department": "legal"},
        )

        await service.reread_document(LOCAL_PRINCIPAL, document_id)

        corpus = await service.document_page(LOCAL_PRINCIPAL)
        hits = await service.search(
            LOCAL_PRINCIPAL, "чтение", flt=StoreFilter(attrs={"department": "legal"})
        )

    document = next(item for item in corpus.documents if item.document_id == document_id)
    assert (document.title, document.title_source) == ("Мой договор", "uploader")
    assert document.attrs.get("department") == "legal"
    assert hits, "a re-read dropped the tag from the chunks the filter reads"
    assert all(hit.document_id == document_id for hit in hits)
