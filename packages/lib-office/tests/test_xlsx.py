"""Tests for XLSX streaming extraction into multi-page documents."""

from __future__ import annotations

import io
import zipfile

import openpyxl
import pytest
from ocrrag_core import PermanentError, RawDoc, UnsupportedFormat
from ocrrag_lib_office import (
    XLSX_MEDIA_TYPE,
    extract_office_document,
    is_office_or_text,
    parse_xlsx,
)


def _build_xlsx() -> bytes:
    wb = openpyxl.Workbook()
    ws1 = wb.active
    ws1.title = "Expenses"
    ws1.append(["Category", "Amount", "Currency"])
    ws1.append(["Travel", 500, "USD"])
    ws1.append(["Meals", 120, "EUR"])

    ws2 = wb.create_sheet(title="Summary")
    ws2.append(["Metric", "Value"])
    ws2.append(["Total", 620])

    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def test_xlsx_multiple_sheets_to_pages() -> None:
    data = _build_xlsx()
    pages = parse_xlsx(data, "xls-001")

    assert len(pages) == 2
    assert pages[0].index == 0
    assert pages[0].ordered is True
    assert pages[1].index == 1
    assert pages[1].ordered is True

    # First sheet
    p0_blocks = pages[0].blocks
    assert p0_blocks[0].type == "title"
    assert p0_blocks[0].text == "Expenses"
    assert p0_blocks[1].type == "table"
    table0 = p0_blocks[1].tables[0]
    assert table0.n_rows == 3
    assert table0.rows[0].cells[0].header is True
    assert table0.rows[0].cells[0].text == "Category"
    assert table0.rows[1].cells[1].text == "500"

    # Second sheet
    p1_blocks = pages[1].blocks
    assert p1_blocks[0].type == "title"
    assert p1_blocks[0].text == "Summary"
    assert p1_blocks[1].type == "table"
    table1 = p1_blocks[1].tables[0]
    assert table1.n_rows == 2


def test_xlsx_extractor_facade() -> None:
    data = _build_xlsx()
    raw = RawDoc(
        uri="upload:finance.xlsx",
        data=data,
        media_type=XLSX_MEDIA_TYPE,
    )
    assert is_office_or_text(raw.media_type) is True
    doc = extract_office_document(raw)

    assert doc.id
    assert doc.media_type == XLSX_MEDIA_TYPE
    assert len(doc.pages) == 2
    assert doc.attrs.get("extractor") == "office"


def test_xlsx_security_rejections() -> None:
    with pytest.raises(UnsupportedFormat):
        parse_xlsx(b"not an excel zip", "id1")

    # Uncompressed limit exceeded
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr("xl/workbook.xml", b" " * (65 * 1024 * 1024))
    with pytest.raises(PermanentError, match="uncompressed size limit exceeded"):
        parse_xlsx(buf.getvalue(), "id2")
