"""The v2 corpus read as it should have been written: a table replaced by its cell grid.

`plugin-ocr-paddle` hands over tables as `<table><tr><td>`, the chunker cuts them like
prose, and the text that reaches the prompt has lost which column a number belongs to. The
same tables are also stored as a grid: `metal_chunks_tables` and `metal_chunks_cells`, with
`rowspan`, `colspan` and a `header` flag. So the losing step can be undone at render time
without touching `chunk_id`.

That matters: `chunk_id = sha1(document_id:order)[:16]`, it does not depend on the text at all, and
every trace, dataset row and stand measurement keys on it. Re-chunking would renumber the corpus;
re-rendering keeps every id alive.

    from corpus_v2 import load_chunks
    chunks = load_chunks(["b3c213d95cfaf6f2"])
    chunks["b3c213d95cfaf6f2"].text  # a table as `| январь | 17,12 | 17,47 |`
"""

from __future__ import annotations

import pathlib
import re
import sys
import unicodedata
from typing import Any

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))

from ocrrag_core.types import Chunk
from table_cells import Cell
from table_text import normalize_tables

NS = "doc2seek-distill_uocr2-q4km-ru-v2-20261106_giga_1024_ba85939c"
NS_LIKE = "%ba85939c"
DSN = "postgresql://yegor@127.0.0.1:5432/ocrrag"

TABLE_HTML = re.compile(r"<table\b.*?</table>", re.IGNORECASE | re.DOTALL)
MARKUP = re.compile(r"</?(?:tr|td|th|table)\b[^>]{0,20}>?", re.IGNORECASE)


def table_of(cells: list[Cell], n_rows: int, n_cols: int) -> str:
    """The grid as lines. Kept in `table_cells.render`'s shape, which the tests pin."""
    from table_cells import render

    return render(cells, n_rows, n_cols)


def substitute(text: str, tables: list[str]) -> tuple[str, str]:
    """`<table>` number i becomes `tables[i]`, in document order.

    Returns `(text, how)`: `exact` when every markup table was replaced, `normalised` when the
    chunk carries cells for a different number of tables than the OCR put in the text - then the
    columns are gone for good and flattening the markup is all that is left, `none` when there is
    nothing to do.
    """
    matches = list(TABLE_HTML.finditer(text))
    if not matches:
        # Orphan `<td>` from a table the OCR cut mid-way: no grid can place it, only flattening.
        bare = bool(MARKUP.search(text))
        cleaned = MARKUP.sub(" ", text)
        return (normalize_tables(cleaned), "orphans") if bare else (text, "none")
    if len(matches) != len(tables):
        return normalize_tables(text), "normalised"
    out: list[str] = []
    last = 0
    for match, table in zip(matches, tables, strict=True):
        out.append(text[last : match.start()])
        out.append(table)
        last = match.end()
    out.append(text[last:])
    # Whatever the chunker left outside the `<table>` tags is still markup: flatten it, so a
    # window that claims to be cell-rendered never carries `<td>` for the model to read.
    return normalize_tables(MARKUP.sub(" ", "".join(out))), "exact"


def numbering_row(values: list[str]) -> bool:
    """`1 | 2 | 3 | ... | 17` is the OCR's column ruler, not data: answering it teaches nothing."""
    if len(values) < 3:
        return False
    digits = [value.strip() for value in values]
    if not all(value.isdigit() for value in digits):
        return False
    numbers = [int(value) for value in digits]
    return numbers == list(range(numbers[0], numbers[0] + len(numbers)))


def _norm(text: str) -> str:
    return " ".join(unicodedata.normalize("NFKC", text or "").split())


def _connection(dsn: str) -> Any:
    import psycopg

    return psycopg.connect(dsn)


def load_cells(cursor, chunk_ids: list[str]) -> dict[str, list[str]]:
    """Per chunk, its tables rendered from the grid, in `table_no` order."""
    if not chunk_ids:
        return {}
    cursor.execute(
        "select chunk_id, block_ids from metal_chunks where ns = %s and chunk_id = any(%s)",
        (NS, chunk_ids),
    )
    blocks = {chunk_id: list(ids or []) for chunk_id, ids in cursor.fetchall()}
    wanted = sorted({block for ids in blocks.values() for block in ids})
    if not wanted:
        return {}
    cursor.execute(
        "select document_id, table_id, block_id, n_rows, n_cols from metal_chunks_tables "
        "where ns = %s and block_id = any(%s) order by table_no",
        (NS, wanted),
    )
    tables = cursor.fetchall()
    if not tables:
        return {}
    cursor.execute(
        "select document_id, table_id, row_no, col_no, rowspan, colspan, header, text "
        "from metal_chunks_cells where ns = %s and table_id = any(%s) "
        "order by document_id, table_id, row_no, col_no",
        (NS, sorted({row[1] for row in tables})),
    )
    cells: dict[tuple[str, str], list[Cell]] = {}
    for document_id, table_id, row_no, col_no, rowspan, colspan, header, text in cursor:
        cells.setdefault((document_id, table_id), []).append(
            Cell(
                row=row_no,
                col=col_no,
                rowspan=rowspan or 1,
                colspan=colspan or 1,
                header=bool(header),
                text=_norm(MARKUP.sub(" ", text or "")),
            )
        )
    rendered: dict[str, str] = {}
    by_block: dict[str, list[str]] = {}
    for document_id, table_id, block_id, n_rows, n_cols in tables:
        grid = cells.get((document_id, table_id), [])
        if not grid:
            continue
        by_block.setdefault(block_id, []).append(table_of(grid, n_rows, n_cols))
    for chunk_id, ids in blocks.items():
        rendered[chunk_id] = [text for block in ids for text in by_block.get(block, [])]
    return rendered


def load_chunks(chunk_ids: list[str], *, dsn: str = DSN) -> dict[str, Chunk]:
    """Chunks by id, with every table replaced by its cell grid. Ids are untouched."""
    if not chunk_ids:
        return {}
    found: dict[str, Chunk] = {}
    with _connection(dsn) as connection, connection.cursor() as cursor:
        cursor.execute(
            "select chunk_id, document_id, text, order_idx, page_from, page_to "
            "from metal_chunks where ns = %s and chunk_id = any(%s)",
            (NS, sorted(set(chunk_ids))),
        )
        raw = cursor.fetchall()
        rendered = load_cells(cursor, [row[0] for row in raw])
    for chunk_id, document_id, text, order, page_from, page_to in raw:
        new_text, _ = substitute(text or "", rendered.get(chunk_id, []))
        found[chunk_id] = Chunk(
            id=chunk_id,
            document_id=document_id,
            text=new_text,
            order=order,
            page_from=page_from,
            page_to=page_to,
        )
    return found


def load_documents(*, dsn: str = DSN) -> dict[str, str]:
    """document_id -> title, for a line of context in the generated questions."""
    with _connection(dsn) as connection, connection.cursor() as cursor:
        cursor.execute(
            "select document_id, coalesce(nullif(title, ''), source_name) from chunks_documents"
        )
        return dict(cursor.fetchall())


def load_all(*, dsn: str = DSN) -> dict[str, Chunk]:
    """Every chunk of the namespace with its tables rendered from the grid, in one pass."""
    with _connection(dsn) as connection, connection.cursor() as cursor:
        cursor.execute(
            "select chunk_id, document_id, text, order_idx, page_from, page_to "
            "from metal_chunks where ns = %s",
            (NS,),
        )
        raw = cursor.fetchall()
        rendered = load_cells(cursor, [row[0] for row in raw])
    found: dict[str, Chunk] = {}
    for chunk_id, document_id, text, order, page_from, page_to in raw:
        new_text, _ = substitute(text or "", rendered.get(chunk_id, []))
        found[chunk_id] = Chunk(
            id=chunk_id,
            document_id=document_id,
            text=new_text,
            order=order,
            page_from=page_from,
            page_to=page_to,
        )
    return found
