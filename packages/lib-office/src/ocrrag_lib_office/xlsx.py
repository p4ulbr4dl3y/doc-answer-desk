"""Streaming XLSX parser converting workbook sheets into ordered pages with tables."""

from __future__ import annotations

import io

import openpyxl
from ocrrag_core import Block, Page, TableCell, TableData, TableRow

from .security import check_zip_bomb


def parse_xlsx(data: bytes, doc_id: str) -> list[Page]:
    """Parse XLSX byte content into pages, one page per worksheet."""
    check_zip_bomb(data)
    wb = openpyxl.load_workbook(filename=io.BytesIO(data), read_only=True, data_only=True)
    pages: list[Page] = []
    try:
        for idx, sheet in enumerate(wb.worksheets):
            blocks: list[Block] = []
            block_idx = 0
            sheet_title = sheet.title.strip() if sheet.title else ""
            if sheet_title:
                blocks.append(
                    Block(
                        id=f"{doc_id}-p{idx}-b{block_idx}",
                        type="title",
                        text=sheet_title,
                    )
                )
                block_idx += 1

            table_rows: list[TableRow] = []
            for r_idx, row in enumerate(sheet.iter_rows(values_only=True)):
                cells_text = ["" if val is None else str(val).strip() for val in row]
                if not any(cells_text):
                    continue
                row_cells = tuple(
                    TableCell(
                        text=txt,
                        header=(r_idx == 0),
                    )
                    for txt in cells_text
                )
                table_rows.append(TableRow(cells=row_cells))

            if table_rows:
                table_data = TableData(rows=tuple(table_rows))
                blocks.append(
                    Block(
                        id=f"{doc_id}-p{idx}-b{block_idx}",
                        type="table",
                        text=table_data.text(),
                        tables=(table_data,),
                    )
                )

            pages.append(
                Page(
                    index=idx,
                    ordered=True,
                    blocks=tuple(blocks),
                )
            )
    finally:
        wb.close()

    if not pages:
        return [Page(index=0, ordered=True, blocks=())]
    return pages
