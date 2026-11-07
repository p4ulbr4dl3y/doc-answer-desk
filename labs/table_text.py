"""Turn the OCR's HTML tables into lines, so a fragment reads like a table and not like markup.

Paddle OCR returns a table as `<table><tr><td>…`, and nothing between it and the chunker converts
it: half the corpus is raw markup, a window carries ~567 `<tr>`/`<td>` tags, and every model that
reads it sees `colspan="2"` instead of a number. This module is the missing step, and it is a
*rendering* step on purpose: chunk ids stay keyed to the stored text, so traces and datasets keep
resolving while the prompt stops shouting HTML.

What it cannot do is repair a header the OCR flattened. `<th></th><th>2024 г.</th><th>2025 г.</th>`
followed by thirteen month cells has lost which year owns which month, and no renderer invents that.
"""

from __future__ import annotations

import re
from html.parser import HTMLParser

CELL_SEPARATOR = " | "
# Characters an OCR dump leaks into text cells.
NOISE = re.compile(r"[ \t\u00a0]+")


class _Tables(HTMLParser):
    """Collect table rows as cell lists, everything else as plain text."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.lines: list[str] = []
        self.row: list[str] | None = None
        self.cell: list[str] | None = None
        self.text: list[str] = []

    def _flush_text(self) -> None:
        chunk = NOISE.sub(" ", "".join(self.text)).strip()
        if chunk:
            self.lines.append(chunk)
        self.text = []

    def _close_cell(self) -> None:
        if self.cell is not None and self.row is not None:
            self.row.append(NOISE.sub(" ", "".join(self.cell)).strip())
        self.cell = None

    def _close_row(self) -> None:
        self._close_cell()
        if self.row is not None:
            cells = [cell for cell in (cell.strip() for cell in self.row) if cell]
            if cells:
                self.lines.append(CELL_SEPARATOR.join(cells))
        self.row = None

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag == "tr":
            self._close_row()
            self._flush_text()
            self.row = []
        elif tag in ("td", "th"):
            if self.row is None:
                self.row = []
            self._close_cell()
            self.cell = []
        elif tag in ("table", "thead", "tbody", "tfoot"):
            self._flush_text()
        elif tag == "br":
            if self.cell is not None:
                self.cell.append(" ")
            else:
                self.text.append("\n")

    def handle_endtag(self, tag: str) -> None:
        if tag in ("td", "th"):
            self._close_cell()
        elif tag == "tr":
            self._close_row()
        elif tag in ("table", "thead", "tbody", "tfoot"):
            self._close_row()
            self._flush_text()
        elif tag == "p" and self.cell is None:
            self.text.append("\n")

    def handle_data(self, data: str) -> None:
        if self.cell is not None:
            self.cell.append(data)
        else:
            self.text.append(data)

    def result(self) -> str:
        self._close_row()
        self._flush_text()
        return "\n".join(line for line in self.lines if line.strip())


def normalize_tables(text: str) -> str:
    """`<table><tr><td>a</td><td>b</td></tr></table>` → `a | b`, prose untouched."""
    if "<t" not in text.lower():
        return text
    parser = _Tables()
    parser.feed(text)
    parser.close()
    return parser.result()
