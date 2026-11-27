"""Tests for XLSX streaming extraction into multi-page documents."""

from __future__ import annotations

import datetime as dt
import io
import re
import zipfile

import openpyxl
import pytest
from ocrrag_core import PermanentError, RawDoc, UnsupportedFormat
from ocrrag_lib_office import (
    XLSX_MEDIA_TYPE,
    FidelityReport,
    extract_office_document,
    format_xlsx_value,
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


def _inject_cached_value(data: bytes, formula: str, cached: str) -> bytes:
    """Patch a cached `<v>` into the sheet XML for an uncached formula cell."""
    zin = zipfile.ZipFile(io.BytesIO(data))
    names = zin.namelist()
    sheet = next(n for n in names if n.startswith("xl/worksheets/sheet"))
    xml = zin.read(sheet).decode("utf-8")
    pattern = re.compile(f"<f>{re.escape(formula)}</f><v\\s*/>|<f>{re.escape(formula)}</f><v></v>")
    assert pattern.search(xml), f"formula {formula!r} not found in sheet XML"
    xml = pattern.sub(f"<f>{formula}</f><v>{cached}</v>", xml, count=1)
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as zout:
        for n in names:
            zout.writestr(n, xml.encode("utf-8") if n == sheet else zin.read(n))
    return out.getvalue()


def test_xlsx_dual_pass_cached_and_uncached_formulas() -> None:
    wb = openpyxl.Workbook()
    ws = wb.active
    ws["A1"] = "Item"
    ws["B1"] = "Total"
    ws["A2"] = "X"
    ws["C2"] = 1
    ws["D2"] = 2
    ws["B2"] = "=SUM(C2:D2)"  # stays uncached: fresh openpyxl writes `<v />`
    ws["A3"] = 10
    ws["B3"] = "=A3*2"  # gets a cached value injected below
    buf = io.BytesIO()
    wb.save(buf)
    data = _inject_cached_value(buf.getvalue(), "A3*2", "20")

    report = FidelityReport()
    pages = parse_xlsx(data, "formulas", report=report)
    assert report.formula_cells == 2
    assert report.formula_cached_missing == 1
    texts = [c.text for b in pages[0].blocks for t in b.tables for r in t.rows for c in r.cells]
    assert "=SUM(C2:D2)" in texts  # uncached formula preserved as text, never dropped
    assert "20" in texts  # cached value wins over formula text


def test_xlsx_number_and_date_formatting() -> None:
    assert format_xlsx_value(True, "General") == "TRUE"
    assert format_xlsx_value(False, "General") == "FALSE"
    assert format_xlsx_value(None, "General") == ""
    assert format_xlsx_value(float("nan"), "General") == ""
    assert format_xlsx_value(dt.date(2026, 11, 11), "DD.MM.YYYY") == "2026-11-11"
    assert format_xlsx_value(dt.datetime(2026, 11, 11, 0, 0), "General") == "2026-11-11"
    assert format_xlsx_value(dt.datetime(2026, 11, 11, 14, 30), "General") == "2026-11-11 14:30:00"
    assert format_xlsx_value(500, "General") == "500"
    assert format_xlsx_value(500, "0%") == "50000%"
    assert format_xlsx_value(500.0, "General") == "500"
    assert format_xlsx_value(0.15, "0%") == "15%"
    assert format_xlsx_value(0.1234, "0.00%") == "12.34%"
    assert format_xlsx_value(3.14159, "0.00") == "3.14"

    wb = openpyxl.Workbook()
    ws = wb.active
    ws["A1"] = "Доля"
    ws["B1"] = "Дата"
    ws["A2"] = 0.25
    ws["A2"].number_format = "0%"
    ws["B2"] = dt.date(2026, 11, 11)
    ws["B2"].number_format = "DD.MM.YYYY"
    buf = io.BytesIO()
    wb.save(buf)
    pages = parse_xlsx(buf.getvalue(), "fmt")
    texts = [c.text for b in pages[0].blocks for t in b.tables for r in t.rows for c in r.cells]
    assert "25%" in texts
    assert "2026-11-11" in texts


def test_xlsx_merged_cells_spans() -> None:
    wb = openpyxl.Workbook()
    ws = wb.active
    ws["A1"] = "Report"
    ws.merge_cells("A1:C1")
    ws["A2"] = "N"
    ws["B2"] = "V"
    ws["C2"] = "W"
    ws["A3"] = 1
    ws["B3"] = 2
    ws["C3"] = 3
    buf = io.BytesIO()
    wb.save(buf)
    pages = parse_xlsx(buf.getvalue(), "merged")
    table = next(b.tables[0] for b in pages[0].blocks if b.type == "table")
    origin = table.rows[0].cells[0]
    assert origin.text == "Report"
    assert (origin.rowspan, origin.colspan) == (1, 3)
    assert len(table.rows[0].cells) == 1  # covered B1/C1 skipped, not empties

    wb2 = openpyxl.Workbook()
    ws2 = wb2.active
    ws2["A1"] = "g"
    ws2["B1"] = "v"
    ws2["A2"] = "grp"
    ws2.merge_cells("A2:A3")
    ws2["B2"] = 1
    ws2["B3"] = 2
    buf2 = io.BytesIO()
    wb2.save(buf2)
    pages2 = parse_xlsx(buf2.getvalue(), "merged-v")
    table2 = next(b.tables[0] for b in pages2[0].blocks if b.type == "table")
    body = [r for r in table2.rows if not r.cells[0].header]
    assert body[0].cells[0].text == "grp"
    assert (body[0].cells[0].rowspan, body[0].cells[0].colspan) == (2, 1)
    assert len(body[1].cells) == 1  # covered A3 skipped


def test_xlsx_hidden_rows_cols_and_block_slicing() -> None:
    wb = openpyxl.Workbook()
    ws = wb.active
    ws["A1"] = "H1"
    ws["B1"] = "H2"
    ws["C1"] = "H3"
    ws["D1"] = "H4"
    for i in range(2, 8):
        ws.cell(row=i, column=1, value=f"a{i}")
        ws.cell(row=i, column=2, value=f"secret{i}")
        ws.cell(row=i, column=3, value=f"hidden{i}")
        ws.cell(row=i, column=4, value=f"d{i}")
    ws.row_dimensions[4].hidden = True
    # Grouped range: one ColumnDimension entry with min/max covering B..C.
    ws.column_dimensions.group("B", "C", hidden=True)
    buf = io.BytesIO()
    wb.save(buf)

    report = FidelityReport()
    pages = parse_xlsx(buf.getvalue(), "hidden", report=report, rows_per_block=2)
    assert report.dropped_hidden_rows == 1
    assert report.dropped_hidden_cols == 2
    tables = [b.tables[0] for b in pages[0].blocks if b.type == "table"]
    assert len(tables) == 3  # 5 visible body rows sliced 2/2/1
    for t in tables:
        assert [c.text for c in t.rows[0].cells] == ["H1", "H4"]  # header repeated
        assert all(c.header for c in t.rows[0].cells)
    joined = "\n".join(b.text for b in pages[0].blocks)
    assert "secret" not in joined
    assert "hidden" not in joined
    assert "a4" not in joined  # hidden row filtered
    assert "a2" in joined
    assert "a7" in joined
    assert len(tables[0].rows) == 3  # header + 2 body rows
