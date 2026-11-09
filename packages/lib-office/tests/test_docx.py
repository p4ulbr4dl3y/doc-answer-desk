"""Tests for DOCX extraction and security limits."""

from __future__ import annotations

import io
import zipfile

import docx
import pytest
from ocrrag_core import PermanentError, RawDoc, UnsupportedFormat
from ocrrag_lib_office import (
    DOCX_MEDIA_TYPE,
    extract_office_document,
    is_office_or_text,
    parse_docx,
)


def _build_docx(title: str = "Test Heading") -> bytes:
    doc = docx.Document()
    doc.add_heading(title, level=1)
    doc.add_paragraph("Intro text paragraph.")
    doc.add_paragraph("Item 1", style="List Bullet")
    doc.add_paragraph("Item 2", style="List Bullet")

    table = doc.add_table(rows=2, cols=3)
    table.cell(0, 0).text = "Col1"
    table.cell(0, 1).text = "Col2"
    table.cell(0, 2).text = "Col3"
    table.cell(1, 0).text = "Merged"
    table.cell(1, 0).merge(table.cell(1, 1))
    table.cell(1, 2).text = "Single"

    doc.add_paragraph("Concluding notes.")
    buf = io.BytesIO()
    doc.save(buf)
    return buf.getvalue()


def test_docx_parsing_preserves_order_and_types() -> None:
    data = _build_docx("Quarterly Summary")
    pages = parse_docx(data, "doc-001")

    assert len(pages) == 1
    page = pages[0]
    assert page.ordered is True

    types = [b.type for b in page.blocks]
    assert types == ["title", "text", "list", "list", "table", "text"]

    title_block = page.blocks[0]
    assert title_block.text == "Quarterly Summary"

    table_block = page.blocks[4]
    assert len(table_block.tables) == 1
    table_data = table_block.tables[0]
    assert table_data.n_rows == 2
    assert table_data.rows[0].cells[0].header is True
    assert table_data.rows[0].cells[0].text == "Col1"
    # Merged cell in row 1
    assert table_data.rows[1].cells[0].colspan == 2
    assert table_data.rows[1].cells[0].text == "Merged"
    assert table_data.rows[1].cells[0].header is False
    assert table_data.rows[1].cells[1].text == "Single"


def test_docx_extractor_facade() -> None:
    data = _build_docx("Report 2026")
    raw = RawDoc(
        uri="upload:rep123",
        data=data,
        media_type=DOCX_MEDIA_TYPE,
    )
    assert is_office_or_text(raw.media_type) is True
    doc = extract_office_document(raw)

    assert doc.id
    assert doc.title == "Report 2026"
    assert doc.heading == "Report 2026"
    assert doc.media_type == DOCX_MEDIA_TYPE
    assert doc.attrs.get("extractor") == "office"
    assert len(doc.pages) == 1


def test_docx_zip_security_rejections() -> None:
    with pytest.raises(UnsupportedFormat):
        parse_docx(b"not a zip file", "id1")

    # Zip bomb: too many entries
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        for idx in range(1005):
            zf.writestr(f"file_{idx}.txt", "x")
    with pytest.raises(PermanentError, match="zip entries limit exceeded"):
        parse_docx(buf.getvalue(), "id2")
