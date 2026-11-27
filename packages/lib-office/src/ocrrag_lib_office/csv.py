"""CSV parser with multi-encoding support, header detection, ragged-row padding and paging."""

from __future__ import annotations

import csv
import io
import re
from collections.abc import Sequence
from typing import Final

from ocrrag_core import Block, Page, PermanentError, TableCell, TableData, TableRow

from .encoding import decode_text_bytes
from .fidelity import FidelityReport

_CANDIDATE_DELIMITERS: Final[tuple[str, ...]] = (",", ";", "\t", "|")
_DELIMITER_CHARS: Final[str] = ",;\t|"
MAX_CSV_ROWS_PER_PAGE: Final[int] = 1000
MAX_CSV_ROWS: Final[int] = 200_000
_NUMERIC_OR_DATE_RE: Final = re.compile(
    r"^[+-]?(?:\d+(?:[.,]\d+)?|\d{2}[./-]\d{2}[./-]\d{2,4}|\d{4}-\d{2}-\d{2})%?$"
)


def decode_csv_bytes(data: bytes, report: FidelityReport | None = None) -> str:
    """Decode raw CSV bytes across UTF-8/16/32, CP1251, KOI8-R and Latin-1."""
    text, _ = decode_text_bytes(data, report=report)
    return text


def detect_delimiter(sample: str) -> str:
    """Sniff CSV delimiter with fallback to per-line consistency and frequency analysis."""
    snippet = sample[:8192]
    lines = [line for line in snippet.splitlines() if line.strip()][:20]
    if len(lines) >= 2:
        # Prefer the uniform delimiter producing the highest column count across initial rows
        uniform: list[tuple[int, str]] = []
        for cand in _CANDIDATE_DELIMITERS:
            per_line = [line.count(cand) for line in lines[:5]]
            if per_line[0] > 0 and len(set(per_line)) == 1:
                uniform.append((per_line[0], cand))
        if uniform:
            uniform.sort(key=lambda item: item[0], reverse=True)
            return uniform[0][1]

    try:
        dialect = csv.Sniffer().sniff(snippet, delimiters=_DELIMITER_CHARS)
        if dialect.delimiter in _CANDIDATE_DELIMITERS:
            return dialect.delimiter
    except (csv.Error, TypeError):
        dialect = None

    counts = {d: sum(line.count(d) for line in lines[:10]) for d in _CANDIDATE_DELIMITERS}
    best = max(counts, key=lambda k: counts[k])
    if counts[best] > 0:
        return best
    return ","


def _is_value_like(cell: str) -> bool:
    stripped = cell.strip()
    if not stripped:
        return False
    return _NUMERIC_OR_DATE_RE.match(stripped) is not None


def detect_has_header(rows: Sequence[Sequence[str]], sample: str) -> bool:
    """Determine whether row 0 is a column header rather than a data record."""
    if len(rows) < 2:
        return False
    first = [c.strip() for c in rows[0]]
    non_empty_first = [c for c in first if c]
    if not non_empty_first:
        return False
    # If any cell in row 0 looks like a bare number or date, row 0 is data, not a header
    if any(_is_value_like(c) for c in non_empty_first):
        return False
    # Duplicate non-empty labels in row 0 are rarely headers when subsequent rows match types
    if len(set(c.lower() for c in non_empty_first)) < len(non_empty_first):
        return False
    # If row 0 is all text labels and row 1+ has at least one numeric/date cell -> header
    rest_has_values = any(_is_value_like(c) for row in rows[1:10] for c in row)
    if rest_has_values:
        return True
    try:
        return bool(csv.Sniffer().has_header(sample[:8192]))
    except (csv.Error, TypeError):
        # All-string table with distinct non-empty labels in row 0 defaults to header
        return True


def parse_csv(
    data: bytes,
    doc_id: str,
    report: FidelityReport | None = None,
    *,
    rows_per_page: int = MAX_CSV_ROWS_PER_PAGE,
) -> list[Page]:
    """Parse CSV bytes into ordered page(s) with rectangular `TableData`."""
    text = decode_csv_bytes(data, report=report)
    if not text.strip():
        return [Page(index=0, ordered=True, blocks=())]

    delimiter = detect_delimiter(text)
    if report is not None:
        report.delimiter = delimiter

    reader = csv.reader(io.StringIO(text), delimiter=delimiter)
    raw_rows: list[list[str]] = []
    for row in reader:
        cleaned = [cell.strip() for cell in row]
        if not any(cleaned):
            continue
        raw_rows.append(cleaned)
        if len(raw_rows) > MAX_CSV_ROWS:
            raise PermanentError(f"CSV row limit exceeded: > {MAX_CSV_ROWS} rows")

    if not raw_rows:
        return [Page(index=0, ordered=True, blocks=())]

    max_cols = max(len(r) for r in raw_rows)
    ragged = any(len(r) != max_cols for r in raw_rows)
    if ragged and report is not None:
        report.warn("ragged_rows_padded")

    padded_rows = [r + [""] * (max_cols - len(r)) for r in raw_rows]
    has_header = detect_has_header(padded_rows, text)

    header_row: TableRow | None = None
    data_start = 0
    if has_header:
        header_row = TableRow(
            cells=tuple(TableCell(text=cell, header=True) for cell in padded_rows[0])
        )
        data_start = 1

    body_cells = [
        TableRow(cells=tuple(TableCell(text=cell, header=False) for cell in row))
        for row in padded_rows[data_start:]
    ]

    if not body_cells and header_row is not None:
        table_data = TableData(rows=(header_row,))
        block = Block(
            id=f"{doc_id}-p0-b0",
            type="table",
            text=table_data.text(),
            tables=(table_data,),
        )
        return [Page(index=0, ordered=True, blocks=(block,))]

    step = max(1, rows_per_page)
    pages: list[Page] = []
    for page_idx, offset in enumerate(range(0, len(body_cells), step)):
        chunk_rows = body_cells[offset : offset + step]
        rows_tuple = (header_row, *chunk_rows) if header_row is not None else tuple(chunk_rows)
        table_data = TableData(rows=rows_tuple)
        block = Block(
            id=f"{doc_id}-p{page_idx}-b0",
            type="table",
            text=table_data.text(),
            tables=(table_data,),
        )
        pages.append(Page(index=page_idx, ordered=True, blocks=(block,)))

    return pages
