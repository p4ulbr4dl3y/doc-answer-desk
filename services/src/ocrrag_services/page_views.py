"""Page-shaped views: blocks, tables, canonical pages and correction results.

They change with the reader's idea of a page, not with how a document enters or leaves
the index, so they live apart from the corpus and ingest views.
"""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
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
    file_label,
    parse_fenced_code,
    parse_tables,
    plain_block,
)
from ocrrag_lib_layout import Doubt
from pydantic import Field

from .evidence import analyze_table_rows, table_numeric_cell
from .models import ServiceModel

BlockKind = Literal["heading", "paragraph", "code", "note", "table", "decoration"]

_DECORATION_TYPES: Final = frozenset({"header", "footer", "page_number"})
_WHITESPACE_RE: Final = re.compile(r"\s+")
_SECTION_MIN: Final = 8
_SECTION_RATIO: Final = 1.35


class CellView(ServiceModel):
    """One table cell: text, declared spans, and server-computed numeric flag."""

    text: str = ""
    rowspan: int = Field(default=1, ge=1)
    colspan: int = Field(default=1, ge=1)
    header: bool = False
    numeric: bool = False


class RowView(ServiceModel):
    cells: tuple[CellView, ...] = ()


def _cell_line(text: str) -> str:
    return "\n".join(
        re.sub(r"[ \t]+([,.;:!?])", r"\1", line).rstrip() for line in text.split("\n")
    ).strip()


class TableView(ServiceModel):
    rows: tuple[RowView, ...] = ()
    has_header: bool = False
    total_rows: tuple[int, ...] = ()
    column_aligns: tuple[Literal["left", "right"], ...] = ()
    column_kinds: tuple[Literal["hug", "flow"], ...] = ()
    slack_column: int | None = None

    @classmethod
    def from_table_rows(cls, rows: Sequence[Sequence[tuple[str, int, int, bool]]]) -> Self:
        cleaned = [
            [(_cell_line(text), colspan, rowspan, header) for text, colspan, rowspan, header in row]
            for row in rows
            if any(_cell_line(text) for text, _, _, _ in row)
        ]
        analysis = analyze_table_rows(cleaned)
        return cls(
            rows=tuple(
                RowView(
                    cells=tuple(
                        CellView(
                            text=text,
                            rowspan=rowspan,
                            colspan=colspan,
                            header=header,
                            numeric=analysis.numeric_cells[row_idx][cell_idx],
                        )
                        for cell_idx, (text, colspan, rowspan, header) in enumerate(row)
                    )
                )
                for row_idx, row in enumerate(cleaned)
            ),
            has_header=analysis.has_header,
            total_rows=analysis.total_rows,
            column_aligns=analysis.column_aligns,
            column_kinds=analysis.column_kinds,
            slack_column=analysis.slack_column,
        )


def _table_view_from_domain(table: object) -> TableView:
    raw_rows = [
        [(cell.text, cell.colspan, cell.rowspan, cell.header) for cell in row.cells]
        for row in table.rows  # type: ignore[attr-defined]
    ]
    return TableView.from_table_rows(raw_rows)


def _classify_block(
    block: Block, plain: str, tables: tuple[TableView, ...]
) -> tuple[BlockKind, str]:
    if block.type in _DECORATION_TYPES:
        return "decoration", plain
    if any(tbl.rows for tbl in tables):
        return "table", plain
    fenced = parse_fenced_code(plain) or parse_fenced_code(block.text)
    if fenced is not None:
        return "code", fenced
    if block.type == "figure":
        return ("note", plain) if plain.strip() else ("decoration", "")
    if block.type == "title":
        return ("heading", plain) if plain.strip() else ("decoration", "")
    if block.type == "footnote":
        return ("note", plain) if plain.strip() else ("decoration", "")
    return ("paragraph", plain) if plain.strip() else ("decoration", "")


class BlockView(ServiceModel):
    """A typed OCR block. `tables` is data, so a client never parses markup (ADR-0031)."""

    block_id: str
    type: BlockType
    text: str
    text_plain: str = ""
    bbox: tuple[float, float, float, float] | None = None
    tables: tuple[TableView, ...] = ()
    kind: BlockKind = "paragraph"
    tight: bool = False

    @classmethod
    def from_block(cls, block: Block, *, include_markup: bool = True, tight: bool = False) -> Self:
        bbox = block.bbox
        plain = plain_block(block)
        tables = tuple(_table_view_from_domain(table) for table in block.tables)
        kind, text_plain = _classify_block(block, plain, tables)
        return cls(
            block_id=block.id,
            type=block.type,
            text=block.text if include_markup else "",
            text_plain=text_plain,
            bbox=((bbox.x0, bbox.y0, bbox.x1, bbox.y1) if bbox is not None else None),
            tables=tables,
            kind=kind,
            tight=tight,
        )


class PageView(ServiceModel):
    """One canonical page: its geometry and every block the OCR produced."""

    index: int = Field(ge=0)
    width: int = Field(default=0, ge=0)
    height: int = Field(default=0, ge=0)
    blocks: tuple[BlockView, ...] = ()

    @classmethod
    def from_page(cls, page: Page, *, include_markup: bool = True) -> Self:
        views: list[BlockView] = []
        last_bbox: BBox | None = None
        last_kind: BlockKind | None = None
        for block in page.blocks:
            candidate = BlockView.from_block(block, include_markup=include_markup)
            tight = False
            if (
                candidate.kind == "paragraph"
                and last_kind == "paragraph"
                and page.height > 0
                and block.bbox is not None
                and last_bbox is not None
            ):
                curr_h = block.bbox.y1 - block.bbox.y0
                gap = block.bbox.y0 - last_bbox.y1
                tight = curr_h > 0 and 0 <= gap < 0.55 * curr_h
            if tight:
                candidate = candidate.model_copy(update={"tight": True})
            views.append(candidate)
            if candidate.kind == "decoration":
                continue
            last_bbox = block.bbox if candidate.kind not in ("table", "code") else None
            last_kind = candidate.kind
        return cls(index=page.index, width=page.width, height=page.height, blocks=tuple(views))

    def to_page(self) -> Page:
        """The correction travels in the shape the reader saw, so it is not a second format."""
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


class OutlineEntry(ServiceModel):
    """One heading in the document outline, with server-computed section level."""

    block_id: str
    text: str
    page: int = Field(ge=0)
    level: Literal[1, 2] = 2


def _norm_title(value: str) -> str:
    return _WHITESPACE_RE.sub(" ", value).strip().casefold()


def _line_count(text: str) -> int:
    return max(1, sum(1 for line in text.split("\n") if line.strip()))


def leading_title_for_pages(page_views: Sequence[PageView], display_name: str) -> str:
    target = _norm_title(display_name)
    if not target:
        return ""
    for page in page_views:
        content = [block for block in page.blocks if block.kind != "decoration"]
        if not content:
            continue
        first = content[0]
        if first.kind != "heading" or _norm_title(first.text_plain) != target:
            continue
        second = content[1] if len(content) > 1 else None
        if second is not None and second.kind != "table":
            lead = second.text_plain.lstrip()
            if lead and lead[0].islower():
                continue
        return first.block_id
    return ""


def _section_break(sizes: Sequence[float]) -> float:
    measured = sorted(size for size in sizes if size > 0)
    if len(measured) < _SECTION_MIN:
        return 0.0
    median = measured[len(measured) // 2]
    largest = measured[-1]
    threshold = median * _SECTION_RATIO
    return threshold if largest >= threshold else 0.0


def document_outline(
    pages: Sequence[Page], display_name: str
) -> tuple[tuple[OutlineEntry, ...], str]:
    """Compute document-wide outline entries and duplicate-H1 block id across all pages."""
    views = [PageView.from_page(page, include_markup=False) for page in pages]
    leading_id = leading_title_for_pages(views, display_name)
    raw_items: list[tuple[str, str, int, float]] = []
    for page_view in views:
        height = page_view.height
        for block in page_view.blocks:
            if block.kind != "heading" or block.block_id == leading_id or not block.text_plain:
                continue
            size = 0.0
            if height > 0 and block.bbox is not None:
                box_h = max(0.0, block.bbox[3] - block.bbox[1])
                size = (box_h / _line_count(block.text_plain)) / height
            raw_items.append((block.block_id, block.text_plain, page_view.index, size))
    threshold = _section_break([size for _, _, _, size in raw_items])
    entries = tuple(
        OutlineEntry(
            block_id=block_id,
            text=text,
            page=page_no,
            level=1 if threshold > 0 and size >= threshold else 2,
        )
        for block_id, text, page_no, size in raw_items
    )
    return entries, leading_id


ReadingRoute = Literal["digital", "fast", "vlm"]


class PageReading(ServiceModel):
    """How one page got its text (ADR-0094): which path read it and what sent it there."""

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
    """How many pages of one document took each path: the reading of a document in three numbers."""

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
    """The canonical document: pages, blocks, outline, and its own title."""

    namespace: str
    document_id: str
    source: str = ""
    source_name: str = ""
    file_label: str = ""
    content_hash: str = ""
    media_type: str = ""
    title: str = ""
    title_source: TitleSource = ""
    heading: str = ""
    origin: SourceKind = ""
    page_count: int = 0
    has_scan: bool = True
    pages: tuple[PageView, ...] = ()
    outline: tuple[OutlineEntry, ...] = ()
    leading_title_block_id: str = ""
    display_name: str = ""
    readings: tuple[PageReading, ...] = ()

    @classmethod
    def from_document(
        cls, namespace: str, document: Document, *, include_markup: bool = True
    ) -> Self:
        display_name = document_display_name(
            document.title,
            document.heading,
            document.source_name,
            document.source,
            document.id,
            title_source=document.title_source,
        )
        outline, leading_id = document_outline(document.pages, display_name)
        return cls(
            namespace=namespace,
            document_id=document.id,
            source=document.source,
            source_name=document.source_name,
            file_label=file_label(document.source_name or document.source),
            content_hash=document.content_hash,
            media_type=document.media_type,
            title=document.title,
            title_source=document.title_source,
            heading=document.heading,
            display_name=display_name,
            origin=document.origin,
            page_count=len(document.pages),
            has_scan=True,
            pages=tuple(
                PageView.from_page(page, include_markup=include_markup) for page in document.pages
            ),
            outline=outline,
            leading_title_block_id=leading_id,
            readings=page_readings(document),
        )


class PageReviewView(ServiceModel):
    """One page a reader should check, and the revision a correction must echo back."""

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
    """The result of a correction: what the page is now, and what it costs the search."""

    index: int
    revision: int = 0
    blocks: int = 0
    reindex_required: bool = True
    author: str = ""


__all__ = [
    "BlockKind",
    "BlockView",
    "CellView",
    "DocumentPages",
    "DocumentReview",
    "OutlineEntry",
    "PageLayout",
    "PageReviewView",
    "PageView",
    "RowView",
    "TableView",
    "document_outline",
    "leading_title_for_pages",
    "table_numeric_cell",
]
