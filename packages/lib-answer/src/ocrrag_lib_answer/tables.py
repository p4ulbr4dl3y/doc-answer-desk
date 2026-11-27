"""Hybrid table formatting for LLM prompts.

LLMs read flat regular tables in GFM Markdown (| col1 | col2 |) with fewer tokens and higher
accuracy than raw HTML. Complex tables with rowspans in data rows break in Markdown and remain
in HTML.

- Branch 1 (Flat regular): no colspans or rowspans > 1, all rows have identical cell counts.
  Converted to GFM Markdown.
- Branch 2 (Multi-level header): header rows carry colspans, data rows are regular with no
  rowspans > 1. Header levels are collapsed with ' · ' into composite column titles.
- Branch 3 (Complex / irregular): rowspans in data rows, divergent row lengths, or any
  parse error. Returns the original HTML unchanged (fail-closed, zero data loss).
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from html.parser import HTMLParser
from typing import Final

TABLE_RE: Final = re.compile(r"<table\b[^>]*>.*?</table>", re.DOTALL | re.IGNORECASE)
BR_RE: Final = re.compile(r"<br\s*/?>", re.IGNORECASE)
LINE_SPLIT_RE: Final = re.compile(r"[\r\n]+")
SPACE_COLLAPSE_RE: Final = re.compile(r"[ \t\u00a0]+")
HEADER_SEPARATOR: Final = " · "


@dataclass(frozen=True)
class _Cell:
    text: str
    is_th: bool
    colspan: int
    rowspan: int


@dataclass
class _Row:
    cells: list[_Cell] = field(default_factory=list)
    in_thead: bool = False


def _extract_span(attrs: list[tuple[str, str | None]], name: str) -> int:
    for attr_name, attr_val in attrs:
        if attr_name.lower() == name and attr_val is not None:
            try:
                return max(1, int(attr_val.strip()))
            except ValueError:
                return 1
    return 1


def _clean_cell_text(raw: str) -> str:
    """Escape pipes, normalize whitespace, replace line breaks with <br/>."""
    text = BR_RE.sub("\n", raw)
    text = text.replace("|", "&#124;")
    text = text.replace("\u00a0", " ")
    lines = [SPACE_COLLAPSE_RE.sub(" ", line).strip() for line in LINE_SPLIT_RE.split(text)]
    non_empty = [line for line in lines if line]
    if not non_empty:
        return ""
    return "<br/>".join(non_empty)


class _TableParser(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.rows: list[_Row] = []
        self._current_row: list[_Cell] | None = None
        self._current_row_in_thead: bool = False
        self._current_cell_chunks: list[str] | None = None
        self._current_cell_is_th: bool = False
        self._current_cell_colspan: int = 1
        self._current_cell_rowspan: int = 1
        self._in_thead: bool = False

    def _flush_cell(self) -> None:
        if self._current_cell_chunks is not None:
            raw = "".join(self._current_cell_chunks)
            cleaned = _clean_cell_text(raw)
            cell = _Cell(
                text=cleaned,
                is_th=self._current_cell_is_th,
                colspan=self._current_cell_colspan,
                rowspan=self._current_cell_rowspan,
            )
            if self._current_row is not None:
                self._current_row.append(cell)
            self._current_cell_chunks = None

    def _flush_row(self) -> None:
        self._flush_cell()
        if self._current_row is not None:
            if self._current_row:
                self.rows.append(_Row(cells=self._current_row, in_thead=self._current_row_in_thead))
            self._current_row = None

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        tag_lower = tag.lower()
        if tag_lower == "thead":
            self._flush_row()
            self._in_thead = True
        elif tag_lower in ("tbody", "tfoot"):
            self._flush_row()
            self._in_thead = False
        elif tag_lower == "tr":
            self._flush_row()
            self._current_row = []
            self._current_row_in_thead = self._in_thead
        elif tag_lower in ("th", "td"):
            self._flush_cell()
            if self._current_row is None:
                self._current_row = []
                self._current_row_in_thead = self._in_thead
            self._current_cell_is_th = tag_lower == "th"
            self._current_cell_colspan = _extract_span(attrs, "colspan")
            self._current_cell_rowspan = _extract_span(attrs, "rowspan")
            self._current_cell_chunks = []
        elif tag_lower == "br":
            if self._current_cell_chunks is not None:
                self._current_cell_chunks.append("\n")
        elif (
            tag_lower == "p" and self._current_cell_chunks is not None and self._current_cell_chunks
        ):
            self._current_cell_chunks.append("\n")

    def handle_endtag(self, tag: str) -> None:
        tag_lower = tag.lower()
        if tag_lower in ("th", "td"):
            self._flush_cell()
        elif tag_lower == "tr":
            self._flush_row()
        elif tag_lower == "thead":
            self._flush_row()
            self._in_thead = False
        elif tag_lower in ("tbody", "tfoot", "table"):
            self._flush_row()
        elif tag_lower == "p" and self._current_cell_chunks is not None:
            self._current_cell_chunks.append("\n")

    def handle_data(self, data: str) -> None:
        if self._current_cell_chunks is not None:
            self._current_cell_chunks.append(data)

    def close_all(self) -> None:
        self._flush_row()


def _format_single_table(table_html: str) -> str:
    parser = _TableParser()
    try:
        parser.feed(table_html)
        parser.close_all()
    except Exception:
        return table_html

    rows = parser.rows
    if not rows:
        return table_html

    # Identify header vs data rows
    thead_rows = [r for r in rows if r.in_thead]
    if thead_rows:
        header_rows = thead_rows
        data_rows = [r for r in rows if not r.in_thead]
    else:
        first_non_th = next(
            (i for i, r in enumerate(rows) if not any(c.is_th for c in r.cells)),
            len(rows),
        )
        if first_non_th > 0:
            header_rows = rows[:first_non_th]
            data_rows = rows[first_non_th:]
        else:
            header_rows = [rows[0]]
            data_rows = rows[1:]

    # Branch 3 check: data rows must not have rowspan > 1 or colspan > 1
    for row in data_rows:
        if any(c.rowspan > 1 or c.colspan > 1 for c in row.cells):
            return table_html

    n_h = len(header_rows)
    occupied: dict[tuple[int, int], str] = {}
    max_col = 0

    for r, row in enumerate(header_rows):
        c = 0
        for cell in row.cells:
            while (r, c) in occupied:
                c += 1
            if cell.rowspan < 1 or cell.colspan < 1:
                return table_html
            if r + cell.rowspan > n_h:
                return table_html
            for dr in range(cell.rowspan):
                for dc in range(cell.colspan):
                    occupied[(r + dr, c + dc)] = cell.text
            c += cell.colspan
            if c > max_col:
                max_col = c

    width = max_col
    if width <= 0:
        return table_html

    # Check header has no unfilled holes
    for r in range(n_h):
        for c in range(width):
            if (r, c) not in occupied:
                return table_html

    # Check data rows have identical column width
    for row in data_rows:
        if len(row.cells) != width:
            return table_html

    # Build composite column headers
    headers: list[str] = []
    for c in range(width):
        parts: list[str] = []
        for r in range(n_h):
            val = occupied[(r, c)].strip()
            if val and (not parts or parts[-1] != val):
                parts.append(val)
        headers.append(HEADER_SEPARATOR.join(parts))

    lines: list[str] = [
        "| " + " | ".join(headers) + " |",
        "| " + " | ".join([":---"] * width) + " |",
    ]
    for row in data_rows:
        lines.append("| " + " | ".join(c.text for c in row.cells) + " |")

    return "\n".join(lines)


def format_tables_for_prompt(text: str) -> str:
    """Find all table blocks and format them for prompt consumption.

    Flat and regular multi-level tables are turned into GFM Markdown.
    Complex tables with rowspans in data rows remain HTML (fail-closed).
    """
    if "<table" not in text.lower():
        return text

    def _replace(match: re.Match[str]) -> str:
        original = match.group(0)
        try:
            return _format_single_table(original)
        except Exception:
            return original

    return TABLE_RE.sub(_replace, text)


__all__ = ["format_tables_for_prompt"]
