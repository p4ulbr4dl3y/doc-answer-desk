"""CSV parser with encoding detection (UTF-8 / CP1251) and delimiter sniffing."""

from __future__ import annotations

import csv
import io

from ocrrag_core import Block, Page, TableCell, TableData, TableRow

_CANDIDATE_DELIMITERS = (",", ";", "\t", "|")
_DELIMITER_CHARS = ",;\t|"


def decode_csv_bytes(data: bytes) -> str:
    """Decode raw bytes with UTF-8 BOM, UTF-8, and CP1251 fallback."""
    if data.startswith(b"\xef\xbb\xbf"):
        return data.decode("utf-8-sig")
    try:
        return data.decode("utf-8")
    except UnicodeDecodeError:
        try:
            return data.decode("cp1251")
        except UnicodeDecodeError:
            return data.decode("utf-8", errors="replace")


def detect_delimiter(sample: str) -> str:
    """Sniff CSV delimiter with fallback to frequency analysis."""
    snippet = sample[:4096]
    try:
        dialect = csv.Sniffer().sniff(snippet, delimiters=_DELIMITER_CHARS)
        if dialect.delimiter in _CANDIDATE_DELIMITERS:
            return dialect.delimiter
    except (csv.Error, TypeError):
        dialect = None

    first_lines = snippet.splitlines()[:5]
    counts = {d: sum(line.count(d) for line in first_lines) for d in _CANDIDATE_DELIMITERS}
    best = max(counts, key=lambda k: counts[k])
    if counts[best] > 0:
        return best
    return ","


def parse_csv(data: bytes, doc_id: str) -> list[Page]:
    """Parse CSV bytes into an ordered page with TableData."""
    text = decode_csv_bytes(data)
    delimiter = detect_delimiter(text)
    reader = csv.reader(io.StringIO(text), delimiter=delimiter)
    table_rows: list[TableRow] = []
    r_idx = 0
    for row in reader:
        if not any(cell.strip() for cell in row):
            continue
        row_cells = tuple(TableCell(text=cell.strip(), header=(r_idx == 0)) for cell in row)
        table_rows.append(TableRow(cells=row_cells))
        r_idx += 1

    blocks: list[Block] = []
    if table_rows:
        table_data = TableData(rows=tuple(table_rows))
        blocks.append(
            Block(
                id=f"{doc_id}-p0-b0",
                type="table",
                text=table_data.text(),
                tables=(table_data,),
            )
        )

    return [Page(index=0, ordered=True, blocks=tuple(blocks))]
