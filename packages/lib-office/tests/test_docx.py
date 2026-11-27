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


def _set_raw_style_id(paragraph, style_id: str) -> None:
    from docx.oxml import OxmlElement
    from docx.oxml.ns import qn

    p_pr = paragraph._p.get_or_add_pPr()
    tag = OxmlElement("w:pStyle")
    tag.set(qn("w:val"), style_id)
    p_pr.append(tag)


def _inject_document_xml(data: bytes, old: bytes, new: bytes) -> bytes:
    out = io.BytesIO()
    with (
        zipfile.ZipFile(io.BytesIO(data), "r") as zin,
        zipfile.ZipFile(out, "w", compression=zipfile.ZIP_DEFLATED) as zout,
    ):
        for name in zin.namelist():
            if name == "word/document.xml":
                payload = zin.read(name)
                assert old in payload
                zout.writestr(name, payload.replace(old, new, 1))
            else:
                zout.writestr(name, zin.read(name))
    return out.getvalue()


def test_docx_ru_styles_by_styleid_and_name() -> None:
    from docx.enum.style import WD_STYLE_TYPE

    doc = docx.Document()
    p_ru_id = doc.add_paragraph("Русский заголовок по styleId")
    _set_raw_style_id(p_ru_id, "Zagolovok1")
    p_ru_list = doc.add_paragraph("Русский пункт списка")
    _set_raw_style_id(p_ru_list, "SpisokMarkirovannyi")
    ru_named = doc.styles.add_style("Заголовок договора", WD_STYLE_TYPE.PARAGRAPH)
    assert "заголовок" in ru_named.name.lower()
    p_ru_name = doc.add_paragraph("Заголовок по русскому имени", style=ru_named)
    assert p_ru_name.style.name == "Заголовок договора"
    doc.add_paragraph("Обычный текст.")
    buf = io.BytesIO()
    doc.save(buf)

    pages = parse_docx(buf.getvalue(), "ru-styles")
    got = [(b.type, b.text) for p in pages for b in p.blocks]
    assert got[0] == ("title", "Русский заголовок по styleId")
    assert got[1][0] == "list"
    assert "Русский пункт списка" in got[1][1]
    assert got[2] == ("title", "Заголовок по русскому имени")
    assert got[3] == ("text", "Обычный текст.")


def test_docx_vmerge_rowspan_and_nested_tables() -> None:
    from docx.oxml import OxmlElement
    from docx.oxml.ns import qn

    doc = docx.Document()
    tbl = doc.add_table(rows=2, cols=2)
    tbl.cell(0, 0).text = "Top"
    tbl.cell(0, 1).text = "A"
    tbl.cell(1, 1).text = "B"
    for tc, mode in ((tbl.cell(0, 0)._tc, "restart"), (tbl.cell(1, 0)._tc, None)):
        v_merge = OxmlElement("w:vMerge")
        if mode is not None:
            v_merge.set(qn("w:val"), mode)
        tc.get_or_add_tcPr().append(v_merge)
    buf = io.BytesIO()
    doc.save(buf)
    nested_xml = (
        b"<w:r><w:t>Top</w:t></w:r></w:p>"
        b"<w:tbl><w:tr><w:tc><w:p><w:r><w:t>inner-cell</w:t></w:r></w:p></w:tc></w:tr></w:tbl><w:p>"
    )
    data = _inject_document_xml(buf.getvalue(), b"<w:r><w:t>Top</w:t></w:r>", nested_xml)

    pages = parse_docx(data, "vm-nested")
    tables = [b for p in pages for b in p.blocks if b.type == "table"]
    assert len(tables) == 2
    outer = tables[0].tables[0]
    assert outer.rows[0].cells[0].rowspan == 2
    assert outer.rows[0].cells[0].text == "Top"
    assert tables[1].text == "inner-cell"


def test_docx_hyperlink_figure_textbox() -> None:
    from docx.opc.constants import RELATIONSHIP_TYPE as RT
    from docx.oxml import OxmlElement
    from docx.oxml.ns import qn

    doc = docx.Document()
    para = doc.add_paragraph()
    para.add_run("См. ")
    r_id = doc.part.relate_to("https://example.com/docs", RT.HYPERLINK, is_external=True)
    link = OxmlElement("w:hyperlink")
    link.set(qn("r:id"), r_id)
    run = OxmlElement("w:r")
    text = OxmlElement("w:t")
    text.text = "портал"
    run.append(text)
    link.append(run)
    para._p.append(link)
    buf = io.BytesIO()
    doc.save(buf)
    drawing = b"</w:body>"
    ns = (
        'xmlns:wp="http://schemas.openxmlformats.org/drawingml/2006/wordprocessingDrawing" '
        'xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main" '
        'xmlns:v="urn:schemas-microsoft-com:vml"'
    )
    figure_para = (
        f"<w:p><w:r><w:drawing {ns}><wp:inline>"
        '<wp:docPr descr="Схема сети"/>'
        "<a:blip/>"
        "</wp:inline></w:drawing></w:r></w:p>"
        f"<w:p><w:r><w:pict {ns}><v:shape><v:textbox><w:txbxContent>"
        "<w:p><w:r><w:t>Текст в рамке</w:t></w:r></w:p>"
        "</w:txbxContent></v:textbox></v:shape></w:pict></w:r></w:p>"
        "</w:body>"
    ).encode()
    data = _inject_document_xml(buf.getvalue(), drawing, figure_para)

    pages = parse_docx(data, "hl-fig")
    blocks = [b for p in pages for b in p.blocks]
    assert blocks[0].type == "text"
    assert blocks[0].text == "См. портал (https://example.com/docs)"
    assert ("figure", "Схема сети") in [(b.type, b.text) for b in blocks]
    assert ("text", "Текст в рамке") in [(b.type, b.text) for b in blocks]


def test_docx_revisions_kept_dropped_and_counted() -> None:
    from ocrrag_lib_office.fidelity import FidelityReport

    doc = docx.Document()
    doc.add_paragraph("Базовый текст.")
    buf = io.BytesIO()
    doc.save(buf)
    anchor = b"</w:t></w:r>"
    patch = (
        b"</w:t></w:r>"
        b'<w:ins w:author="x"><w:r><w:t>added</w:t></w:r></w:ins>'
        b'<w:del w:author="y"><w:r><w:t>gone</w:t></w:r></w:del>'
    )
    data = _inject_document_xml(buf.getvalue(), anchor, patch)

    report = FidelityReport()
    pages = parse_docx(data, "rev1", report=report)
    texts = [b.text for p in pages for b in p.blocks]
    assert any("added" in t for t in texts)
    assert all("gone" not in t for t in texts)
    assert report.dropped_revisions == 2


def test_docx_section_break_splits_pages() -> None:
    doc = docx.Document()
    doc.add_paragraph("Первая секция.")
    doc.add_section()
    doc.add_paragraph("Вторая секция.")
    buf = io.BytesIO()
    doc.save(buf)

    pages = parse_docx(buf.getvalue(), "sect1")
    assert len(pages) == 2
    assert pages[0].blocks[0].text == "Первая секция."
    assert pages[1].blocks[0].text == "Вторая секция."


def test_docx_normal_style_headings_and_filename_stem_enrichment() -> None:
    doc = docx.Document()
    p0 = doc.add_paragraph()
    p0.add_run("Организация проектной деятельности").bold = True

    for sec_idx in (1, 2, 3):
        ps = doc.add_paragraph()
        ps.add_run(f"{sec_idx}. Раздел номер {sec_idx}").bold = sec_idx != 2
        if sec_idx == 3:
            psub = doc.add_paragraph()
            psub.add_run("3.1. Внутренняя приемка работ").bold = True
        for clause in range(1, 20):
            doc.add_paragraph(f"{sec_idx}.{clause + 1}. Обычный пункт регламента в конце точка.")

    buf = io.BytesIO()
    doc.save(buf)
    raw = RawDoc(
        uri="Организация проектной деятельности Тех дирекции.docx",
        data=buf.getvalue(),
        media_type=DOCX_MEDIA_TYPE,
    )
    ir = extract_office_document(raw)
    assert ir.title == "Организация проектной деятельности Тех дирекции"
    assert ir.heading == "Организация проектной деятельности"
    # Long single-page regulation splits cleanly across top-level numbered sections (1, 2, 3)
    assert len(ir.pages) == 3
    all_titles = [b.text for p in ir.pages for b in p.blocks if b.type == "title"]
    assert "Организация проектной деятельности" in all_titles
    assert "1. Раздел номер 1" in all_titles
    assert "2. Раздел номер 2" in all_titles
    assert "3. Раздел номер 3" in all_titles
    assert "3.1. Внутренняя приемка работ" in all_titles
    assert all(not t.endswith(".") for t in all_titles)


def _with_rendered_breaks() -> bytes:
    """Three Word pages and no hard break: the page starts are Word's own saved layout."""
    from docx.oxml import OxmlElement

    doc = docx.Document()
    for text in ("Page one, first.", "Page one, second.", "Page two starts here.", "Spans pages:"):
        doc.add_paragraph(text)
    doc.add_paragraph("Page three.")

    def mark(paragraph, *, at_start: bool) -> None:
        run = paragraph.runs[0]._r
        marker = OxmlElement("w:lastRenderedPageBreak")
        if at_start:
            run.insert(0, marker)
        else:
            run.append(marker)

    paragraphs = doc.paragraphs
    mark(paragraphs[2], at_start=True)  # the page begins with this paragraph
    mark(paragraphs[3], at_start=False)  # the page begins inside this one
    buf = io.BytesIO()
    doc.save(buf)
    return buf.getvalue()


def test_word_saved_page_starts_are_the_pages() -> None:
    """Without these marks a regulation with no hard break was one page split by sections,
    and «стр. 6» could be ten lines while «стр. 7» was two pages of Word."""
    pages = parse_docx(_with_rendered_breaks(), "doc")
    texts = [[block.text for block in page.blocks] for page in pages]
    assert texts == [
        ["Page one, first.", "Page one, second."],
        ["Page two starts here.", "Spans pages:"],
        ["Page three."],
    ]
