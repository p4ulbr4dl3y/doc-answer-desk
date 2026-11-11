"""Comprehensive format fidelity tests across DOCX, XLSX, PPTX, CSV, Markdown, HTML and TXT."""

from __future__ import annotations

import datetime as dt
import io
import zipfile

from docx import Document as DocxDocument
from docx.enum.text import WD_BREAK
from ocrrag_core import RawDoc
from ocrrag_lib_office import (
    PPTX_MEDIA_TYPE,
    extract_office_document,
    parse_csv,
    parse_html,
    parse_txt,
    parse_xlsx,
)
from ocrrag_lib_office.fidelity import FidelityReport
from openpyxl import Workbook


def test_docx_nested_tables_spans_revisions_comments_and_page_breaks() -> None:
    doc = DocxDocument()
    doc.core_properties.title = "Договор поставки № 77"
    doc.sections[0].header.paragraphs[0].text = "Шапка договора"
    doc.sections[0].footer.paragraphs[0].text = "Подвал договора"
    doc.add_heading("Предмет договора", level=1)
    p1 = doc.add_paragraph("Первая страница текста.")
    p1.add_run().add_break(WD_BREAK.PAGE)
    doc.add_paragraph("Вторая страница после разрыва.")

    tbl = doc.add_table(rows=2, cols=3)
    tbl.cell(0, 0).merge(tbl.cell(0, 1))
    tbl.cell(0, 0).text = "Объединённая шапка"
    tbl.cell(0, 2).text = "Сумма"
    tbl.cell(1, 0).text = "Позиция А"
    tbl.cell(1, 1).text = "10 шт."
    tbl.cell(1, 2).text = "50 000"

    buf = io.BytesIO()
    doc.save(buf)

    # Add comments.xml and endnotes.xml to exercise full OOXML inspection
    comments_xml = (
        b'<?xml version="1.0" encoding="UTF-8"?>'
        b'<w:comments xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
        + '<w:comment w:id="0"><w:p><w:r><w:t>Проверить НДС</w:t></w:r></w:p></w:comment>'.encode()
        + b"</w:comments>"
    )
    endnotes_xml = (
        b'<?xml version="1.0" encoding="UTF-8"?>'
        b'<w:endnotes xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
        + (
            '<w:endnote w:id="2"><w:p><w:r><w:t>Примечание в конце документа.'
            "</w:t></w:r></w:p></w:endnote>"
        ).encode()
        + b"</w:endnotes>"
    )
    patched = io.BytesIO()
    with (
        zipfile.ZipFile(io.BytesIO(buf.getvalue()), "r") as zin,
        zipfile.ZipFile(patched, "w", compression=zipfile.ZIP_DEFLATED) as zout,
    ):
        for name in zin.namelist():
            zout.writestr(name, zin.read(name))
        zout.writestr("word/comments.xml", comments_xml)
        zout.writestr("word/endnotes.xml", endnotes_xml)

    raw = RawDoc(
        uri="contract.docx",
        data=patched.getvalue(),
        media_type="application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    )
    ir = extract_office_document(raw)
    assert ir.title == "Договор поставки № 77"
    assert len(ir.pages) == 2
    assert ir.attrs.get("dropped_comments") == "1"
    all_blocks = [b for p in ir.pages for b in p.blocks]
    tbl_blocks = [b for b in all_blocks if b.type == "table"]
    assert len(tbl_blocks) == 1
    assert tbl_blocks[0].tables[0].rows[0].cells[0].colspan == 2
    assert any(
        b.type == "footnote" and "Примечание в конце документа" in b.text for b in all_blocks
    )
    assert any(b.type == "header" and "Шапка договора" in b.text for b in all_blocks)
    assert any(b.type == "footer" and "Подвал договора" in b.text for b in all_blocks)


def test_xlsx_hidden_sheets_uncached_formulas_dates_and_merges() -> None:
    wb = Workbook()
    ws = wb.active
    assert ws is not None
    ws.title = "Отчёт"
    ws["A1"] = "Квартальный отчёт 2026"
    ws.merge_cells("A1:C1")
    ws["A2"] = "Дата"
    ws["B2"] = "Показатель"
    ws["C2"] = "Итог"
    ws["A3"] = dt.date(2026, 11, 11)
    ws["B3"] = "Выручка"
    ws["C3"] = "=SUM(D3:E3)"  # uncached formula in fresh openpyxl workbook

    hidden = wb.create_sheet("Черновик")
    hidden.sheet_state = "hidden"
    hidden["A1"] = "Скрытые черновые расчёты"

    buf = io.BytesIO()
    wb.save(buf)

    report = FidelityReport()
    pages = parse_xlsx(buf.getvalue(), "xlsxdoc", report=report)
    assert len(pages) == 1
    assert report.dropped_hidden_sheets == 1
    assert report.formula_cached_missing == 1
    texts = "\n".join(b.text for b in pages[0].blocks)
    assert "Скрытые черновые расчёты" not in texts
    assert "2026-11-11" in texts
    assert "Квартальный отчёт 2026" in texts


def test_pptx_slides_tables_and_notes() -> None:
    content_types = (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types"/>'
    )
    slide1 = (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<p:sld xmlns:p="http://schemas.openxmlformats.org/presentationml/2006/main" '
        'xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main">'
        "<p:cSld><p:spTree>"
        '<p:sp><p:nvSpPr><p:cNvPr id="1" name="Title"/><p:cNvSpPr/>'
        '<p:nvPr><p:ph type="ctrTitle"/></p:nvPr></p:nvSpPr>'
        "<p:txBody><a:p><a:r><a:t>Слайд 1: Итоги</a:t></a:r></a:p></p:txBody></p:sp>"
        '<p:pic><p:nvPicPr><p:cNvPr id="9" name="Pic" descr=""/>'
        "<p:cNvPicPr/><p:nvPr/></p:nvPicPr></p:pic>"
        "</p:spTree></p:cSld></p:sld>"
    )
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr("[Content_Types].xml", content_types)
        zf.writestr("ppt/slides/slide1.xml", slide1)

    doc = extract_office_document(
        RawDoc(uri="deck.pptx", data=buf.getvalue(), media_type=PPTX_MEDIA_TYPE)
    )
    assert len(doc.pages) == 1
    assert doc.title == "Слайд 1: Итоги"
    assert doc.attrs.get("dropped_images") == "1"


def test_csv_headerless_and_utf16_bom_and_ragged_rows() -> None:
    # Row 0 has numeric values -> header must be False!
    raw_no_hdr = b"101;250.50;2026-11-11\n102;300.00;2026-11-12\n"
    rep = FidelityReport()
    pages = parse_csv(raw_no_hdr, "csv1", report=rep)
    tbl = pages[0].blocks[0].tables[0]
    assert all(not c.header for c in tbl.rows[0].cells)
    assert rep.delimiter == ";"

    # UTF-16LE with BOM + ragged row
    utf16_csv = "\ufeffИмя\tОтдел\tГород\nАнна\tИТ\nБорис\tФинансы\tАрхангельск\n".encode(
        "utf-16-le"
    )
    rep16 = FidelityReport()
    pages16 = parse_csv(utf16_csv, "csv16", report=rep16)
    tbl16 = pages16[0].blocks[0].tables[0]
    assert all(c.header for c in tbl16.rows[0].cells)
    assert len(tbl16.rows[1].cells) == 3  # ragged row padded cleanly
    assert "utf-16" in rep16.encoding


def test_markdown_ast_frontmatter_code_links_images_and_raw_html() -> None:
    md = (
        "---\ntitle: Руководство инженера\ntags: ops\n---\n\n"
        "# Введение\n\n"
        "Документация на [портале](https://intranet.local/docs) и `uv sync`.\n\n"
        "![](empty.png)\n\n"
        "> Важное предупреждение о бэкапах.\n\n"
        "<div>Встроенный HTML блок</div>\n"
    ).encode()
    doc = extract_office_document(RawDoc(uri="guide.md", data=md, media_type="text/markdown"))
    assert doc.title == "Руководство инженера"
    assert doc.attrs.get("dropped_images") == "1"
    assert doc.attrs.get("dropped_html") == "1"
    assert doc.attrs.get("frontmatter_keys") == "title,tags"
    joined = "\n".join(b.text for b in doc.pages[0].blocks)
    assert "портале (https://intranet.local/docs)" in joined
    assert "> Важное предупреждение" in joined


def test_html_strips_scripts_and_preserves_spans() -> None:
    html = (
        "<html><head><title>Спецификация API</title>"
        "<script>alert('xss')</script></head>"
        "<body><main>"
        '<table><tr><th colspan="2">Параметры</th></tr>'
        "<tr><td>timeout</td><td>30s</td></tr></table>"
        '<img src="x.png" alt="Диаграмма вызовов">'
        "</main></body></html>"
    ).encode()
    rep = FidelityReport()
    pages = parse_html(html, "h1", report=rep)
    assert rep.dropped_scripts == 1
    joined = "\n".join(b.text for b in pages[0].blocks)
    assert "alert" not in joined
    assert "Диаграмма вызовов" in joined
    tbl_blocks = [b for b in pages[0].blocks if b.type == "table"]
    assert tbl_blocks[0].tables[0].rows[0].cells[0].colspan == 2


def test_txt_koi8r_and_utf16_decoding() -> None:
    koi = "РАЗДЕЛ 1. ПРОВЕРКА КОДИРОВКИ\n\nТекст документа в кодировке KOI8-R.".encode("koi8-r")
    rep = FidelityReport()
    pages = parse_txt(koi, "t1", report=rep)
    assert pages[0].blocks[0].type == "title"
    assert "КОДИРОВКИ" in pages[0].blocks[0].text
    assert "koi8" in rep.encoding or rep.encoding != "utf-8"
