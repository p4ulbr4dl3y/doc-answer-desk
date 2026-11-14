"""OCR table markup -> structured cells.

The OCR contract for a table is inline HTML (`<table><tr><td>`), which is a transport
format, not data: `rowspan` cannot be resolved one cell at a time, cell text cannot be
queried and every reader re-implements the same regexes. This module is the single
conversion point: the ingest path parses each table block once and the IR carries
`TableData` from then on (ADR-0031). The wire-format library re-exports it, so the parser
lives where the IR types live and a correction can rebuild a block's tables from its text.

Only the standard library is used: the core may not depend on an HTML parser package.
"""

from __future__ import annotations

import html
import re
from collections.abc import Iterable

from .types import Block, Document, Page, TableCell, TableData, TableRow

TABLE_RE = re.compile(r"<table\b[^>]*>(?P<body>.*?)</table\s*>", re.IGNORECASE | re.DOTALL)
ROW_RE = re.compile(r"<tr\b[^>]*>(?P<body>.*?)</tr\s*>", re.IGNORECASE | re.DOTALL)
CELL_RE = re.compile(
    r"<t(?P<tag>[dh])\b(?P<attrs>[^>]*)>(?P<body>.*?)</t(?P=tag)\s*>",
    re.IGNORECASE | re.DOTALL,
)
SPAN_RE = re.compile(
    r"(?P<name>rowspan|colspan)\s*=\s*(?:\"(?P<double>\d*)\"|'(?P<single>\d*)'|(?P<bare>\d+))",
    re.IGNORECASE,
)
BR_RE = re.compile(r"<br\s*/?>", re.IGNORECASE)
TAG_RE = re.compile(r"<[^>]*>")
# A cell keeps its line structure: a multi-line address is one value, not three.
# A run of ordinary spaces is markup noise; a non-breaking space is a character of the
# value ("1 200") and a place the browser may NOT break the line.
SPACE_RE = re.compile(r"[^\S\n\u00a0]+")
BLANK_LINES_RE = re.compile(r"\n{3,}")


def parse_tables(text: str) -> tuple[TableData, ...]:
    """Every `<table>` in `text`, in emission order. Malformed tables are skipped."""
    tables: list[TableData] = []
    for match in TABLE_RE.finditer(text):
        table = _parse_table(match.group("body"))
        if table is not None:
            tables.append(table)
    return tuple(tables)


def attach_tables(doc: Document) -> Document:
    """Return `doc` with `Block.tables` filled from table markup.

    Idempotent: a document that already carries structured tables (an OCR engine that
    parses its own output, or a replay of stored pages) is returned unchanged.
    """
    pages: list[Page] = []
    changed = False
    for page in doc.pages:
        blocks: list[Block] = []
        page_changed = False
        for block in page.blocks:
            if block.tables or "<table" not in block.text.lower():
                blocks.append(block)
                continue
            tables = parse_tables(block.text)
            if not tables:
                blocks.append(block)
                continue
            page_changed = True
            blocks.append(block.model_copy(update={"tables": tables}))
        if page_changed:
            changed = True
            pages.append(page.model_copy(update={"blocks": tuple(blocks)}))
        else:
            pages.append(page)
    if not changed:
        return doc
    return doc.model_copy(update={"pages": tuple(pages)})


def _parse_table(body: str) -> TableData | None:
    rows: list[TableRow] = []
    for row_match in ROW_RE.finditer(body):
        cells = tuple(_parse_cell(cell) for cell in CELL_RE.finditer(row_match.group("body")))
        if cells:
            rows.append(TableRow(cells=cells))
    if not rows:
        return None
    return TableData(rows=tuple(rows))


def _parse_cell(match: re.Match[str]) -> TableCell:
    spans = {name.lower(): _span(value) for name, value in _spans(match.group("attrs"))}
    return TableCell(
        text=_cell_text(match.group("body")),
        rowspan=spans.get("rowspan", 1),
        colspan=spans.get("colspan", 1),
        header=match.group("tag").lower() == "h",
    )


def _spans(attrs: str) -> Iterable[tuple[str, str]]:
    for match in SPAN_RE.finditer(attrs):
        value = match.group("double") or match.group("single") or match.group("bare") or ""
        if value:
            yield match.group("name"), value


def _span(value: str) -> int:
    """Clamp to 1: `rowspan="0"` and a truncated attribute are markup noise, not spans."""
    try:
        return max(1, int(value))
    except ValueError:
        return 1


def _cell_text(body: str) -> str:
    """One cell's text: lines kept, tags gone, a value's inner space never a line break.

    `&nbsp;` stays a non-breaking space. It is how a document writes a number with spaces in
    it - "1 200", "40 608" - and a plain space there is a place the browser may break the
    line, which is the defect D2 of the fragment audit: the value arrived on screen as
    "40 / 608". Ordinary spaces still collapse, because a run of them is markup noise.
    """
    text = BR_RE.sub("\n", body)
    text = html.unescape(TAG_RE.sub("", text))
    text = SPACE_RE.sub(" ", text)
    lines = [line.strip(" \t") for line in text.split("\n")]
    return BLANK_LINES_RE.sub("\n\n", "\n".join(lines)).strip(" \t\n")


__all__ = ["attach_tables", "parse_tables"]
