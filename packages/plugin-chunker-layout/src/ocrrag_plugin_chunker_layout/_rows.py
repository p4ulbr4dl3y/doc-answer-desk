"""Row-aware table chunks: one body row per part, spans resolved, header repeated."""

from __future__ import annotations

import html

from ocrrag_core import TableData, parse_tables

from ._counter import _Counter
from ._tables import CAPTION_RE, TABLE_BLOCK_RE, _close_dangling_row, _content


def _table_grid(table: TableData) -> list[list[str]]:
    """Cells as a rectangle: merged values repeat over the area they cover."""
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
    return [
        [covered.get((row_index, column), "") for column in range(width)]
        for row_index in range(len(table.rows))
    ]


def _expanded_rows(table: TableData) -> tuple[str, list[str]]:
    """Header HTML and body rows with every span resolved into a complete record."""
    grid = _table_grid(table)
    if not grid:
        return "", []
    header_count = 0
    while header_count < len(table.rows) and any(
        cell.header for cell in table.rows[header_count].cells
    ):
        header_count += 1
    header_cells = []
    for values in grid[:header_count]:
        cells = "".join(
            f"<th>{html.escape(value, quote=False)}</th>" for value in values
        )
        header_cells.append(f"<tr>{cells}</tr>")
    body = []
    for values in grid[header_count:]:
        cells = "".join(f"<td>{html.escape(value, quote=False)}</td>" for value in values)
        if cells:
            body.append(f"<tr>{cells}</tr>")
    return "".join(header_cells), body


def _table_row_parts(
    text: str, budget: int, counter: _Counter, max_chars: int = 0
) -> list[str] | None:
    """One body row per part, with the full header repeated and spans expanded."""
    text = _close_dangling_row(text)
    outside = TABLE_BLOCK_RE.sub("", text)
    if _content(outside):
        return None
    tables = parse_tables(text)
    if not tables:
        return None
    captions = [match.group(0) for match in CAPTION_RE.finditer(text)]
    parts: list[str] = []
    for index, table in enumerate(tables):
        header, body = _expanded_rows(table)
        if not body:
            return None
        caption = captions[index] if index < len(captions) else ""
        opening = "<table>" + caption
        wrapper = opening + (f"<thead>{header}</thead>" if header else "") + "<tbody>"
        for row in body:
            part = wrapper + row + "</tbody></table>"
            if counter.count(part) > budget or (max_chars > 0 and len(part) > max_chars):
                return None
            parts.append(part)
    return parts or None


