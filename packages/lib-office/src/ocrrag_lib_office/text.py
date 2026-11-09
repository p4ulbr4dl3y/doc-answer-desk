"""Markdown and plain text parsers creating structured blocks and tables."""

from __future__ import annotations

import re

from ocrrag_core import Block, Page, TableCell, TableData, TableRow

from .csv import decode_csv_bytes

_HEADING_RE = re.compile(r"^#{1,6}\s+(.+)$")
_LIST_ITEM_RE = re.compile(r"^(\*|-|\+|\d+\.)\s+(.+)$")
_TABLE_SEP_CELL_RE = re.compile(r"^:?-+:?$")


def parse_txt(data: bytes, doc_id: str) -> list[Page]:
    """Parse plain text bytes into paragraph blocks."""
    text = decode_csv_bytes(data)
    raw_paras = [p.strip() for p in re.split(r"\n\s*\n", text)]
    blocks: list[Block] = []
    for idx, para in enumerate(raw_paras):
        if not para:
            continue
        blocks.append(
            Block(
                id=f"{doc_id}-p0-b{idx}",
                type="text",
                text=para,
            )
        )
    return [Page(index=0, ordered=True, blocks=tuple(blocks))]


def _parse_table_cells(line: str) -> list[str]:
    stripped = line.strip()
    if stripped.startswith("|"):
        stripped = stripped[1:]
    if stripped.endswith("|"):
        stripped = stripped[:-1]
    return [c.strip() for c in stripped.split("|")]


def _parse_markdown_table(lines: list[str]) -> TableData | None:
    if not lines:
        return None
    has_separator = False
    if len(lines) >= 2:
        sep_cells = _parse_table_cells(lines[1])
        if sep_cells and all(_TABLE_SEP_CELL_RE.match(c) for c in sep_cells):
            has_separator = True

    table_rows: list[TableRow] = []
    for r_idx, line in enumerate(lines):
        if has_separator and r_idx == 1:
            continue
        cells = _parse_table_cells(line)
        is_header = (r_idx == 0) if has_separator else False
        table_rows.append(
            TableRow(cells=tuple(TableCell(text=cell_txt, header=is_header) for cell_txt in cells))
        )
    if not table_rows:
        return None
    return TableData(rows=tuple(table_rows))


def parse_markdown(data: bytes, doc_id: str) -> list[Page]:
    """Parse Markdown bytes into ordered title, list, table, and text blocks."""
    text = decode_csv_bytes(data)
    lines = text.splitlines()
    blocks: list[Block] = []
    block_idx = 0

    current_para: list[str] = []
    current_list: list[str] = []
    current_table: list[str] = []

    def flush_para() -> None:
        nonlocal block_idx
        if current_para:
            content = "\n".join(current_para).strip()
            if content:
                blocks.append(
                    Block(
                        id=f"{doc_id}-p0-b{block_idx}",
                        type="text",
                        text=content,
                    )
                )
                block_idx += 1
            current_para.clear()

    def flush_list() -> None:
        nonlocal block_idx
        if current_list:
            content = "\n".join(current_list).strip()
            if content:
                blocks.append(
                    Block(
                        id=f"{doc_id}-p0-b{block_idx}",
                        type="list",
                        text=content,
                    )
                )
                block_idx += 1
            current_list.clear()

    def flush_table() -> None:
        nonlocal block_idx
        if current_table:
            table_data = _parse_markdown_table(current_table)
            if table_data is not None and table_data.rows:
                blocks.append(
                    Block(
                        id=f"{doc_id}-p0-b{block_idx}",
                        type="table",
                        text=table_data.text(),
                        tables=(table_data,),
                    )
                )
                block_idx += 1
            current_table.clear()

    for line in lines:
        stripped = line.strip()
        if not stripped:
            flush_para()
            flush_list()
            flush_table()
            continue

        if stripped.startswith("|") and stripped.endswith("|") and stripped.count("|") >= 2:
            flush_para()
            flush_list()
            current_table.append(stripped)
            continue
        elif current_table:
            flush_table()

        heading_match = _HEADING_RE.match(stripped)
        if heading_match:
            flush_para()
            flush_list()
            blocks.append(
                Block(
                    id=f"{doc_id}-p0-b{block_idx}",
                    type="title",
                    text=heading_match.group(1).strip(),
                )
            )
            block_idx += 1
            continue

        list_match = _LIST_ITEM_RE.match(stripped)
        if list_match:
            flush_para()
            current_list.append(stripped)
            continue
        elif current_list:
            flush_list()

        current_para.append(line)

    flush_para()
    flush_list()
    flush_table()

    return [Page(index=0, ordered=True, blocks=tuple(blocks))]
