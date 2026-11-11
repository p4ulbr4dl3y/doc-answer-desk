"""Page-shaped views: blocks, tables, canonical pages and correction results.

They change with the reader's idea of a page, not with how a document enters or leaves
the index, so they live apart from the corpus and ingest views.
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from typing import Final, Literal, Self

from ocrrag_core import (
    BBox,
    Block,
    BlockType,
    Document,
    Page,
    SourceKind,
    TitleSource,
    document_display_name,
    parse_tables,
    plain_block,
)
from ocrrag_lib_layout import Doubt
from pydantic import Field

from .models import ServiceModel


class CellView(ServiceModel):
    """One table cell: text and declared spans, exactly as the store kept them."""

    text: str = ""
    rowspan: int = Field(default=1, ge=1)
    colspan: int = Field(default=1, ge=1)
    header: bool = False


class RowView(ServiceModel):
    cells: tuple[CellView, ...] = ()


class TableView(ServiceModel):
    rows: tuple[RowView, ...] = ()


class BlockView(ServiceModel):
    """A typed OCR block. `tables` is data, so a client never parses markup (ADR-0031).

    `text` stays the stored markup, because the page editor edits it and saves it back
    (`PageLayoutRequest` is parsed with the same `parse_tables` on the way in); `text_plain`
    is the same block as a reader reads it.
    """

    block_id: str
    type: BlockType
    text: str
    text_plain: str = ""
    bbox: tuple[float, float, float, float] | None = None
    tables: tuple[TableView, ...] = ()

    @classmethod
    def from_block(cls, block: Block) -> Self:
        bbox = block.bbox
        return cls(
            block_id=block.id,
            type=block.type,
            text=block.text,
            text_plain=plain_block(block),
            bbox=((bbox.x0, bbox.y0, bbox.x1, bbox.y1) if bbox is not None else None),
            tables=tuple(
                TableView(
                    rows=tuple(
                        RowView(
                            cells=tuple(
                                CellView(
                                    text=cell.text,
                                    rowspan=cell.rowspan,
                                    colspan=cell.colspan,
                                    header=cell.header,
                                )
                                for cell in row.cells
                            )
                        )
                        for row in table.rows
                    )
                )
                for table in block.tables
            ),
        )


class PageView(ServiceModel):
    """One canonical page: its geometry and every block the OCR produced."""

    index: int = Field(ge=0)
    width: int = Field(default=0, ge=0)
    height: int = Field(default=0, ge=0)
    blocks: tuple[BlockView, ...] = ()

    @classmethod
    def from_page(cls, page: Page) -> Self:
        return cls(
            index=page.index,
            width=page.width,
            height=page.height,
            blocks=tuple(BlockView.from_block(block) for block in page.blocks),
        )

    def to_page(self) -> Page:
        """The correction travels in the shape the reader saw, so it is not a second format.

        Block ids are kept when the client sent them and minted when it did not: a version
        is read, not diffed, so an id only has to be unique inside the page. `tables` is
        rebuilt from the block's own text instead of trusted from the payload: an editor
        that changed the markup and kept the old rows would leave the chunker reading one
        table and the reader showing another.
        """
        blocks = tuple(
            Block(
                id=view.block_id or f"{self.index}:{position}",
                type=view.type,
                text=view.text,
                bbox=(
                    BBox(x0=view.bbox[0], y0=view.bbox[1], x1=view.bbox[2], y1=view.bbox[3])
                    if view.bbox is not None
                    else None
                ),
                tables=parse_tables(view.text) if view.type == "table" else (),
            )
            for position, view in enumerate(self.blocks)
        )
        return Page(index=self.index, width=self.width, height=self.height, blocks=blocks)


ReadingRoute = Literal["digital", "fast", "vlm"]


class PageReading(ServiceModel):
    """How one page got its text (ADR-0094): which path read it and what sent it there.

    The engine's diagnostics stay on the server (ADR-0065); this is the part of them a
    reader can act on. `route` is a path, not an engine name: `digital` is the file's own
    text layer, `fast` the quick reading, `vlm` the thorough one. `reasons` are the
    engine's codes for why the quick reading was not enough — `requested` when a person
    asked — and are empty when nothing was doubted.
    """

    index: int = Field(ge=0)
    route: ReadingRoute
    reasons: tuple[str, ...] = ()


def page_readings(document: Document) -> tuple[PageReading, ...]:
    """The reading of every page the engine reported one for; other pages are simply absent."""
    attrs = document.attrs
    found: list[PageReading] = []
    for page in document.pages:
        prefix = f"hybrid.page.{page.index}."
        if prefix + "route" not in attrs and len(document.pages) == 1:
            prefix = "hybrid."
        route = attrs.get(prefix + "route", "")
        if route not in ("digital", "fast", "vlm"):
            continue
        reasons = tuple(code for code in attrs.get(prefix + "reasons", "").split(",") if code)
        found.append(PageReading(index=page.index, route=route, reasons=reasons))
    return tuple(found)


class ReadingCounts(ServiceModel):
    """How many pages of one document took each path: the reading of a document in three numbers.

    All zero on a pipeline that reads one way only, and a client prints nothing then.
    """

    digital: int = Field(default=0, ge=0)
    fast: int = Field(default=0, ge=0)
    vlm: int = Field(default=0, ge=0)


_PAGE_ROUTE: Final = re.compile(r"hybrid\.page\.\d+\.route")


def reading_counts(attrs: Mapping[str, str]) -> ReadingCounts:
    """Count the pages by path from the attrs alone: a job report has no pages to walk."""
    paged = [value for key, value in attrs.items() if _PAGE_ROUTE.fullmatch(key)]
    routes = paged or [attrs.get("hybrid.route", "")]
    return ReadingCounts(
        digital=routes.count("digital"), fast=routes.count("fast"), vlm=routes.count("vlm")
    )


class DocumentPages(ServiceModel):
    """The canonical document: pages, blocks and its own title, untouched by chunking.

    `pages` is empty for an unknown id (or a chunk-only document): an empty reader, not
    invented text. `display_name` is what a client shows — the one rule
    (`ocrrag_core.titles`); `heading` is always the OCR heading, which is not always the
    name, because an uploader may have named the document themselves.
    """

    namespace: str
    document_id: str
    source: str = ""
    source_name: str = ""
    content_hash: str = ""
    media_type: str = ""
    title: str = ""
    title_source: TitleSource = ""
    heading: str = ""
    origin: SourceKind = ""
    page_count: int = 0
    pages: tuple[PageView, ...] = ()
    display_name: str = ""
    # Beside the pages, not inside them: a `PageView` is also what a correction sends back,
    # and how the machine once read the page is not something a person can submit.
    readings: tuple[PageReading, ...] = ()

    @classmethod
    def from_document(cls, namespace: str, document: Document) -> Self:
        return cls(
            namespace=namespace,
            document_id=document.id,
            source=document.source,
            source_name=document.source_name,
            content_hash=document.content_hash,
            media_type=document.media_type,
            title=document.title,
            title_source=document.title_source,
            heading=document.heading,
            display_name=document_display_name(
                document.title,
                document.heading,
                document.source_name,
                document.source,
                document.id,
                title_source=document.title_source,
            ),
            origin=document.origin,
            page_count=len(document.pages),
            pages=tuple(PageView.from_page(page) for page in document.pages),
            readings=page_readings(document),
        )


class PageReviewView(ServiceModel):
    """One page a reader should check, and the revision a correction must echo back.

    `revision` is 0 while the page is still the machine's: a client that writes without it
    is writing over whatever it did not see, which is the one mistake `409` exists for.
    """

    index: int
    reasons: tuple[Doubt, ...] = ()
    words: str = ""
    note: str = ""
    revision: int = 0

    @property
    def corrected(self) -> bool:
        return self.revision > 0


class DocumentReview(ServiceModel):
    """The doubt report for one document: a queue a person can act on, not every page."""

    namespace: str
    document_id: str
    pages: tuple[PageReviewView, ...] = ()
    checked: int = 0
    corrected: int = 0


class PageLayout(ServiceModel):
    """The result of a correction: what the page is now, and what it costs the search.

    `reindex_required` is not a warning to swallow: the page and every citation to it show
    the correction immediately, but the chunks were built from the old reading, so search
    will keep returning the old text until the document is ingested again. Saying it is the
    difference between a correction and a correction the reader believes is indexed.
    """

    index: int
    revision: int = 0
    blocks: int = 0
    reindex_required: bool = True
    author: str = ""


__all__ = [
    "BlockView",
    "CellView",
    "DocumentPages",
    "DocumentReview",
    "PageLayout",
    "PageReviewView",
    "PageView",
    "RowView",
    "TableView",
]
