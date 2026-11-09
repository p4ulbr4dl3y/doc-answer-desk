"""DOCX parser preserving paragraph and table order from doc.element.body."""

from __future__ import annotations

import io

import docx
from docx.table import Table
from docx.text.paragraph import Paragraph
from ocrrag_core import Block, BlockType, Page, TableCell, TableData, TableRow

from .security import check_zip_bomb


def parse_docx(data: bytes, doc_id: str) -> list[Page]:
    """Parse DOCX byte content into ordered pages with paragraphs and tables."""
    check_zip_bomb(data)
    doc = docx.Document(io.BytesIO(data))
    blocks: list[Block] = []
    block_idx = 0

    for child in doc.element.body:
        tag = child.tag
        if tag.endswith("p"):
            p = Paragraph(child, doc)
            text = p.text.strip()
            if not text:
                continue
            style_name = p.style.name.lower() if (p.style and p.style.name) else ""
            is_num = (
                hasattr(p, "_p")
                and p._p.pPr is not None
                and getattr(p._p.pPr, "numPr", None) is not None
            )
            if "heading" in style_name or "title" in style_name:
                block_type: BlockType = "title"
            elif "list" in style_name or "bullet" in style_name or is_num:
                block_type = "list"
            else:
                block_type = "text"
            blocks.append(
                Block(
                    id=f"{doc_id}-p0-b{block_idx}",
                    type=block_type,
                    text=text,
                )
            )
            block_idx += 1
        elif tag.endswith("tbl"):
            t = Table(child, doc)
            table_rows: list[TableRow] = []
            for r_idx, row in enumerate(t.rows):
                row_cells: list[TableCell] = []
                current_tc = None
                current_text = ""
                colspan = 0
                for cell in row.cells:
                    tc = getattr(cell, "_tc", None)
                    if tc is not None and tc is current_tc:
                        colspan += 1
                    else:
                        if current_tc is not None:
                            row_cells.append(
                                TableCell(
                                    text=current_text,
                                    colspan=colspan,
                                    header=(r_idx == 0),
                                )
                            )
                        current_tc = tc
                        current_text = cell.text.strip()
                        colspan = 1
                if current_tc is not None:
                    row_cells.append(
                        TableCell(
                            text=current_text,
                            colspan=colspan,
                            header=(r_idx == 0),
                        )
                    )
                if row_cells:
                    table_rows.append(TableRow(cells=tuple(row_cells)))
            if table_rows:
                table_data = TableData(rows=tuple(table_rows))
                blocks.append(
                    Block(
                        id=f"{doc_id}-p0-b{block_idx}",
                        type="table",
                        text=table_data.text(),
                        tables=(table_data,),
                    )
                )
                block_idx += 1

    return [Page(index=0, ordered=True, blocks=tuple(blocks))]
