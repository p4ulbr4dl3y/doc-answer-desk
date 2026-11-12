"""Stored text as a reader reads it: markup out, a table row still a row.

OCR writes a page as inline markup (`<table><tr><td>`, `<br/>`, `&nbsp;`) because that is
how the engine reports a layout, not because a reader wants to see it. The core parses that
once into `TableData` (ADR-0031), but the chunk text and the block text keep the original
markup, and every screen that shows a passage used to strip it again with its own regexes.

This module is the one place that turns that markup into text, for three readers: the search
row's window, the citation's quote and the page block's paragraph. All three must say the
same thing - a row of a table is three values, so it stays three values separated by a
visible divider, and a paragraph is one run of words, so a break the column produced is not
kept as a line.

Pure and standard-library only: it runs on the ingest path as well as on the wire.
"""

from __future__ import annotations

import html
import re
from typing import Final

from .tables import parse_tables
from .types import Block, Document, TableData

# What separates two cells of a row. It has to survive a copy into another window, so it is
# a visible mark with non-breaking spaces around it rather than a tab or a run of spaces: a
# line that begins with a plain ` - ` reads as a bullet, and a row welded into one string
# ("20417+20418458-45818") reads as one number.
CELL_DIVIDER: Final = "\u00a0\u00b7\u00a0"

TAG_RE: Final = re.compile(r"</?[a-z][^>]*>", re.IGNORECASE)
BR_RE: Final = re.compile(r"<br\s*/?>", re.IGNORECASE)
TABLE_RE: Final = re.compile(r"<table\b[^>]*>.*?</table\s*>", re.IGNORECASE | re.DOTALL)
# A chunk cut inside a table has no `</table>` at all: the rows are still rows, and the
# tail after the last complete table is read as one.
ROW_START_RE: Final = re.compile(r"<tr\b", re.IGNORECASE)
_TOKEN_RE: Final = re.compile(r"<\s*/?\s*(?P<name>tr|td|th|br)\b[^>]*>|<[^>]*>", re.IGNORECASE)
# Anything inside a cell that is not structure: emphasis, spans, the engine's own marks.
_INNER_TAG_RE: Final = re.compile(r"^(?!<\s*/?\s*(?:tr|td|th|br)\b)<[^>]*>$", re.IGNORECASE)
# A heading sometimes arrives with its markdown marker still attached; the marker is
# notation, not a word.
HEADING_MARK_RE: Final = re.compile(r"(?m)^#{1,6}\s+")
SPACES_RE: Final = re.compile(r"[^\S\n]+")
BLANK_LINES_RE: Final = re.compile(r"\n{3,}")
# A space before a comma is the column boundary, not the language.
LOOSE_PUNCT_RE: Final = re.compile(r"[ \t]+([,.;:!?])")


def plain_markup(text: str) -> str:
    """`text` without markup: tags out, entities decoded, spaces collapsed.

    Line breaks are kept, because `<br/>` and the engine's own newlines are the only signal
    that separates a heading from the paragraph under it. Deciding whether a break is a
    new line of a paragraph or the start of a new one is the caller's job.
    """
    flat = BR_RE.sub("\n", text)
    flat = html.unescape(TAG_RE.sub(" ", flat)).replace("\u00a0", " ")
    flat = SPACES_RE.sub(" ", flat)
    flat = HEADING_MARK_RE.sub("", flat)
    flat = LOOSE_PUNCT_RE.sub(r"\1", flat)
    lines = [line.strip() for line in flat.split("\n")]
    return BLANK_LINES_RE.sub("\n\n", "\n".join(lines)).strip()


# A row of a table is not a sentence, and a citation that prints one without saying so
# reads as one: "Наименование · Сумма · Арендная плата · 120 000" is four values of two
# columns, and nothing in that line says where one cell ended. Every row carries the same
# mark, so a reader - and a screen reader, and a copy into another window - can tell a row
# of a table from a line of prose (ADR-0098).
ROW_MARK: Final = "| "


def _table_grid(table: TableData) -> list[list[str]]:
    """The table as a rectangle, each merged cell's value repeated over the area it covers.

    `rowspan`/`colspan` are stored as declared, so the rows of the data are not the rows of
    the table: the second reader-row of a two-row merge has no cell of its own. A grid is
    the only shape in which every row is a whole record.
    """
    covered: dict[tuple[int, int], str] = {}
    for row_index, row in enumerate(table.rows):
        column = 0
        for cell in row.cells:
            while (row_index, column) in covered:
                column += 1
            value = cell.text.strip().replace("\n", " ")
            for down in range(max(1, cell.rowspan)):
                for across in range(max(1, cell.colspan)):
                    covered[(row_index + down, column + across)] = value
            column += max(1, cell.colspan)
    width = max((column for _, column in covered), default=-1) + 1
    # A `rowspan` that reaches past the stored rows (a table continued on the next page)
    # covers rows this table does not have; the cells it does have are still its rows.
    return [
        [covered.get((row_index, column), "") for column in range(width)]
        for row_index in range(len(table.rows))
    ]


def table_rows(table: TableData, *, marked: bool = True) -> list[str]:
    """Every row of `table` as a line: its cells, divided, empty cells dropped.

    A merged cell repeats its value over the area it covers rather than leaving the rest
    blank: a citation window shows one row, and a row whose heading was a `rowspan` above
    it read as a number under nothing.
    """
    rows: list[str] = []
    for values in _table_grid(table):
        line = CELL_DIVIDER.join(value for value in values if value)
        if line:
            rows.append(f"{ROW_MARK}{line}" if marked else line)
    return rows


def plain_text(text: str) -> str:
    """Stored markup as a reader reads it, with the tables of it still rows.

    A table is replaced by its rows before the tags come out of the rest, because stripping
    the tags first welds the cells of a row into one string and nothing in the text says
    where one value ended.
    """
    parts: list[str] = []
    position = 0
    for match in TABLE_RE.finditer(text):
        parts.append(plain_markup(text[position : match.start()]))
        rows = [row for table in parse_tables(match.group(0)) for row in table_rows(table)]
        parts.append("\n".join(rows))
        position = match.end()
    parts.append(_plain_tail(text[position:]))
    return "\n".join(part for part in parts if part)


def _plain_tail(text: str) -> str:
    """The text after the last complete table, where a table may still be running.

    A chunk is cut to a retrieval budget and stops wherever it stops, so an unclosed
    `<tr><td>` is the normal case rather than a broken document: the rows before the cut are
    still rows, and the cells of the last one are still cells.
    """
    opening = ROW_START_RE.search(text)
    if opening is None:
        return plain_markup(text)
    head = plain_markup(text[: opening.start()])
    tables = parse_tables(_closed_table(text[opening.start() :]))
    rows = [row for table in tables for row in table_rows(table)]
    return "\n".join(part for part in [head, *rows] if part)


def _closed_table(tail: str) -> str:
    """`tail` as a table the parser accepts: the tags a cut or a sloppy engine left out.

    Only closing tags are invented - the cells are the source's own - so a row cut in the
    middle of its last cell still reads as the values that made it into the chunk. OCR drops
    closing tags often enough that they are the normal case: `<tr><td>A<td>B` is one row of
    two cells, not one cell holding `AB`.
    """
    out: list[str] = []
    in_row = False
    in_cell = False
    position = 0
    for match in _TOKEN_RE.finditer(tail):
        out.append(tail[position : match.start()])
        position = match.end()
        token = match.group(0)
        name = (match.group(1) or "").lower()
        closing = token.startswith("</")
        if name == "tr":
            if in_cell:
                out.append("</td>")
            if in_row:
                out.append("</tr>")
            out.append("<tr>")
            in_row, in_cell = True, False
        elif name in {"td", "th"}:
            if in_cell:
                out.append("</td>")
            if not in_row:
                out.append("<tr>")
                in_row = True
            out.append(f"<{name}>")
            in_cell = True
        elif name == "br":
            out.append("<br/>")
        elif closing:
            # A closing tag the walk already wrote is not written twice; a stray one that
            # matches nothing is dropped rather than trusted.
            if name in {"td", "th"} and in_cell:
                out.append("</td>")
                in_cell = False
            elif name == "tr" and in_row:
                out.append("</tr>")
                in_row, in_cell = False, False
        else:
            out.append(_INNER_TAG_RE.sub("", token))
    out.append(tail[position:])
    if in_cell:
        out.append("</td>")
    if in_row:
        out.append("</tr>")
    return f"<table>{''.join(out)}</table>"


def plain_block(block: Block) -> str:
    """A block as a reader reads it: its rows where it has tables, its text otherwise.

    A block that carries parsed tables is rendered from them, because the markup is a
    transport format and the cells are the data (ADR-0031): the same block must not read
    differently depending on whether the engine filled `tables`.
    """
    if not block.tables:
        return plain_text(block.text)
    rows = [row for table in block.tables for row in table_rows(table)]
    if not rows:
        return plain_text(block.text)
    surrounding = plain_markup(TABLE_RE.sub(" ", block.text))
    return "\n".join([surrounding, *rows] if surrounding else rows)


def plain_document(doc: Document) -> str:
    """Every block of `doc`, page after page, as the text a reader would see."""
    return "\n".join(
        text for page in doc.pages for block in page.blocks if (text := plain_block(block))
    )


__all__ = [
    "CELL_DIVIDER",
    "ROW_MARK",
    "plain_block",
    "plain_document",
    "plain_markup",
    "plain_text",
    "table_rows",
]
