#!/usr/bin/env python3
"""Generate deterministic multi-format golden corpus under `data/golden/formats/`.

Usage:
    uv run python scripts/make_format_golden_docs.py
"""

from __future__ import annotations

import io
import json
import re
import zipfile
from datetime import datetime
from pathlib import Path

from docx import Document as DocxDocument
from format_golden_manifest import build_manifest
from openpyxl import Workbook
from PIL import Image, ImageDraw

ROOT = Path(__file__).resolve().parents[1]
OUT_DIR = ROOT / "data" / "golden" / "formats"


def _make_digital_pdf() -> bytes:
    """Two-page Latin digital PDF with running header, page numbers and 2-column page 1."""
    # Minimal deterministic PDF 1.4 with Helvetica (Type1) so no external font file is needed
    p1_stream = (
        b"BT /F1 9 Tf 50 760 Td (ACME CORP CONTRACT SPEC) Tj ET\n"
        b"BT /F1 16 Tf 50 715 Td (Section 1. Scope of Work) Tj ET\n"
        b"BT /F1 11 Tf 50 680 Td (Left column first line of digital text.) Tj ET\n"
        b"BT /F1 11 Tf 50 664 Td (Left column second line continues here.) Tj ET\n"
        b"BT /F1 11 Tf 330 680 Td (Right column third line after gutter.) Tj ET\n"
        b"BT /F1 11 Tf 330 664 Td (Right column fourth line concludes.) Tj ET\n"
        b"BT /F1 9 Tf 290 35 Td (Page 1 of 2) Tj ET\n"
    )
    p2_stream = (
        b"BT /F1 9 Tf 50 760 Td (ACME CORP CONTRACT SPEC) Tj ET\n"
        b"BT /F1 16 Tf 50 715 Td (Section 2. Payment Terms) Tj ET\n"
        b"BT /F1 11 Tf 50 680 Td (Settlement occurs within 15 banking days after invoice.) Tj ET\n"
        b"BT /F1 9 Tf 290 35 Td (Page 2 of 2) Tj ET\n"
    )

    objs: list[bytes] = [
        b"1 0 obj << /Type /Catalog /Pages 2 0 R >> endobj\n",
        b"2 0 obj << /Type /Pages /Kids [3 0 R 4 0 R] /Count 2 >> endobj\n",
        (
            b"3 0 obj << /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] "
            b"/Resources << /Font << /F1 5 0 R >> >> /Contents 6 0 R >> endobj\n"
        ),
        (
            b"4 0 obj << /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] "
            b"/Resources << /Font << /F1 5 0 R >> >> /Contents 7 0 R >> endobj\n"
        ),
        b"5 0 obj << /Type /Font /Subtype /Type1 /BaseFont /Helvetica >> endobj\n",
        (
            f"6 0 obj << /Length {len(p1_stream)} >> stream\n".encode("ascii")
            + p1_stream
            + b"endstream endobj\n"
        ),
        (
            f"7 0 obj << /Length {len(p2_stream)} >> stream\n".encode("ascii")
            + p2_stream
            + b"endstream endobj\n"
        ),
    ]
    out = bytearray(b"%PDF-1.4\n")
    offsets = [0]
    for obj in objs:
        offsets.append(len(out))
        out.extend(obj)
    xref_pos = len(out)
    out.extend(f"xref\n0 {len(offsets)}\n0000000000 65535 f \n".encode("ascii"))
    for off in offsets[1:]:
        out.extend(f"{off:010d} 00000 n \n".encode("ascii"))
    out.extend(
        f"trailer << /Size {len(offsets)} /Root 1 0 R >>\nstartxref\n{xref_pos}\n%%EOF\n".encode(
            "ascii"
        )
    )
    return bytes(out)


def _draw_card(size: tuple[int, int], label: str, *, rgba: bool = False) -> Image.Image:
    mode = "RGBA" if rgba else "RGB"
    bg = (255, 255, 255, 0) if rgba else (255, 255, 255)
    fg = (15, 20, 30, 255) if rgba else (15, 20, 30)
    img = Image.new(mode, size, bg)
    draw = ImageDraw.Draw(img)
    draw.rectangle((12, 12, size[0] - 12, size[1] - 12), outline=fg, width=2)
    draw.text((24, 28), label, fill=fg)
    return img


def _make_png_alpha() -> bytes:
    img = _draw_card((240, 120), "PNG ALPHA SCAN", rgba=True)
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()


def _make_table_scan() -> bytes:
    """Small labelled raster table; references are authored independently in the manifest."""
    image = Image.new("RGB", (320, 160), "white")
    draw = ImageDraw.Draw(image)
    for x in (10, 155, 310):
        draw.line((x, 10, x, 130), fill="black", width=2)
    for y in (10, 50, 90, 130):
        draw.line((10, y, 310, y), fill="black", width=2)
    for row, values in enumerate((("ITEM", "QTY"), ("PUMP", "12"), ("VALVE", "8"))):
        for col, value in enumerate(values):
            draw.text((20 + col * 145, 24 + row * 40), value, fill="black")
    buf = io.BytesIO()
    image.save(buf, format="PNG")
    return buf.getvalue()


def _make_jpeg_exif() -> bytes:
    # Stored sideways 120x240 with EXIF Orientation=6 (rotate 90 CW -> 240x120)
    img = _draw_card((120, 240), "EXIF6")
    exif = Image.Exif()
    exif[0x0112] = 6
    buf = io.BytesIO()
    img.save(buf, format="JPEG", exif=exif.tobytes(), quality=90)
    return buf.getvalue()


def _make_webp() -> bytes:
    img = _draw_card((220, 110), "WEBP RASTER")
    buf = io.BytesIO()
    img.save(buf, format="WEBP", lossless=True)
    return buf.getvalue()


def _make_multipage_tiff() -> bytes:
    f1 = _draw_card((200, 110), "TIFF PAGE 1")
    f2 = _draw_card((200, 110), "TIFF PAGE 2")
    buf = io.BytesIO()
    f1.save(buf, format="TIFF", save_all=True, append_images=[f2])
    return buf.getvalue()


def _make_bmp() -> bytes:
    img = _draw_card((200, 100), "BMP RASTER")
    buf = io.BytesIO()
    img.save(buf, format="BMP")
    return buf.getvalue()


def _make_gif_multiframe() -> bytes:
    f1 = _draw_card((180, 100), "GIF FRAME 1").convert("P")
    f2 = _draw_card((180, 100), "GIF FRAME 2").convert("P")
    buf = io.BytesIO()
    f1.save(buf, format="GIF", save_all=True, append_images=[f2])
    return buf.getvalue()


def _make_docx() -> bytes:
    doc = DocxDocument()
    doc.core_properties.title = "Регламент закупок ООО Альфа"
    sec = doc.sections[0]
    sec.header.paragraphs[0].text = "ООО Альфа — Внутренний документ"
    sec.footer.paragraphs[0].text = "Конфиденциально"
    doc.add_heading("1. Общие положения", level=1)
    doc.add_paragraph("Закупки свыше 500 000 руб. согласуются тендерным комитетом.")
    doc.add_paragraph("Проверка поставщика по ИНН", style="List Bullet")
    doc.add_paragraph("Согласование договора с юристом", style="List Bullet")
    tbl = doc.add_table(rows=2, cols=2)
    tbl.cell(0, 0).text = "Категория"
    tbl.cell(0, 1).text = "Лимит"
    tbl.cell(1, 0).text = "ИТ-оборудование"
    tbl.cell(1, 1).text = "1 200 000 руб."

    raw_buf = io.BytesIO()
    doc.save(raw_buf)

    # Inject a Word footnote part (`word/footnotes.xml`) deterministically for fidelity coverage
    footnotes_xml = (
        b'<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        b'<w:footnotes xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
        b'<w:footnote w:type="separator" w:id="-1"><w:p/></w:footnote>'
        b'<w:footnote w:id="1"><w:p><w:r><w:t>'
        + "Суммы указаны без учёта НДС 20%.".encode()
        + b"</w:t></w:r></w:p></w:footnote></w:footnotes>"
    )
    out_buf = io.BytesIO()
    with (
        zipfile.ZipFile(io.BytesIO(raw_buf.getvalue()), "r") as zin,
        zipfile.ZipFile(out_buf, "w", compression=zipfile.ZIP_DEFLATED) as zout,
    ):
        for item in sorted(zin.infolist(), key=lambda i: i.filename):
            info = zipfile.ZipInfo(item.filename, date_time=(2026, 11, 11, 0, 0, 0))
            info.compress_type = zipfile.ZIP_DEFLATED
            zout.writestr(info, zin.read(item.filename))
        fn_info = zipfile.ZipInfo("word/footnotes.xml", date_time=(2026, 11, 11, 0, 0, 0))
        fn_info.compress_type = zipfile.ZIP_DEFLATED
        zout.writestr(fn_info, footnotes_xml)
    return out_buf.getvalue()


def _make_xlsx() -> bytes:
    wb = Workbook()
    # Fixed core-properties dates: openpyxl stamps `now()` otherwise, breaking
    # byte-determinism of the golden corpus across runs (ADR-0088).
    wb.properties.created = datetime(2026, 11, 11, 0, 0, 0)
    wb.properties.modified = datetime(2026, 11, 11, 0, 0, 0)
    ws = wb.active
    assert ws is not None
    ws.title = "Смета_2026"
    ws["A1"] = "Сводная смета расходов"
    ws.merge_cells("A1:C1")
    ws["A2"] = "Статья"
    ws["B2"] = "Квартал"
    ws["C2"] = "Сумма, руб."
    ws["A3"] = "Серверы GPU"
    ws["B3"] = "Q1"
    ws["C3"] = 850000
    ws["A4"] = "Лицензии ПО"
    ws["B4"] = "Q2"
    ws["C4"] = 150000

    ws2 = wb.create_sheet("Резерв")
    ws2["A1"] = "Код"
    ws2["B1"] = "Резервный фонд"
    ws2["A2"] = "R-01"
    ws2["B2"] = 100000

    raw = io.BytesIO()
    wb.save(raw)
    # Re-pack with fixed zip timestamps for byte-determinism. openpyxl also stamps
    # `dcterms:modified` with `now()` at save time, so normalize both core-property
    # dates to the fixed corpus date while re-packing.
    out = io.BytesIO()
    stamp = re.compile(
        rb"(<dcterms:(?:created|modified)[^>]*>)\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z(</dcterms:(?:created|modified)>)",
    )
    with (
        zipfile.ZipFile(io.BytesIO(raw.getvalue()), "r") as zin,
        zipfile.ZipFile(out, "w", compression=zipfile.ZIP_DEFLATED) as zout,
    ):
        for item in sorted(zin.infolist(), key=lambda i: i.filename):
            info = zipfile.ZipInfo(item.filename, date_time=(2026, 11, 11, 0, 0, 0))
            info.compress_type = zipfile.ZIP_DEFLATED
            payload = zin.read(item.filename)
            if item.filename == "docProps/core.xml":
                payload = stamp.sub(rb"\g<1>2026-11-11T00:00:00Z\g<2>", payload)
            zout.writestr(info, payload)
    return out.getvalue()


def _make_pptx() -> bytes:
    content_types = (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
        '<Default Extension="rels" '
        'ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
        '<Default Extension="xml" ContentType="application/xml"/>'
        '<Override PartName="/ppt/presentation.xml" '
        'ContentType="application/vnd.openxmlformats-officedocument.presentationml.presentation.main+xml"/>'
        '<Override PartName="/ppt/slides/slide1.xml" '
        'ContentType="application/vnd.openxmlformats-officedocument.presentationml.slide+xml"/>'
        '<Override PartName="/ppt/notesSlides/notesSlide1.xml" '
        'ContentType="application/vnd.openxmlformats-officedocument.presentationml.notesSlide+xml"/>'
        "</Types>"
    )
    presentation = (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<p:presentation xmlns:p="http://schemas.openxmlformats.org/presentationml/2006/main" '
        'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships">'
        '<p:sldIdLst><p:sldId id="256" r:id="rId1"/></p:sldIdLst>'
        "</p:presentation>"
    )
    pres_rels = (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
        '<Relationship Id="rId1" '
        'Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/slide" '
        'Target="slides/slide1.xml"/>'
        "</Relationships>"
    )
    slide1 = (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<p:sld xmlns:p="http://schemas.openxmlformats.org/presentationml/2006/main" '
        'xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main">'
        "<p:cSld><p:spTree>"
        "<p:sp>"
        '<p:nvSpPr><p:cNvPr id="2" name="Title 1"/><p:cNvSpPr/>'
        '<p:nvPr><p:ph type="title"/></p:nvPr></p:nvSpPr>'
        "<p:txBody><a:p><a:r><a:t>Архитектура индексации 2026</a:t></a:r></a:p></p:txBody>"
        "</p:sp>"
        "<p:graphicFrame><a:graphic><a:graphicData>"
        "<a:tbl>"
        "<a:tr><a:tc><a:txBody><a:p><a:r><a:t>Модуль</a:t></a:r></a:p></a:txBody></a:tc>"
        "<a:tc><a:txBody><a:p><a:r><a:t>SLA</a:t></a:r></a:p></a:txBody></a:tc></a:tr>"
        "<a:tr><a:tc><a:txBody><a:p><a:r><a:t>OCR Гибрид</a:t></a:r></a:p></a:txBody></a:tc>"
        "<a:tc><a:txBody><a:p><a:r><a:t>99.5%</a:t></a:r></a:p></a:txBody></a:tc></a:tr>"
        "</a:tbl>"
        "</a:graphicData></a:graphic></p:graphicFrame>"
        "</p:spTree></p:cSld></p:sld>"
    )
    slide1_rels = (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">'
        '<Relationship Id="rIdNotes1" '
        'Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/notesSlide" '
        'Target="../notesSlides/notesSlide1.xml"/>'
        "</Relationships>"
    )
    notes1 = (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<p:notes xmlns:p="http://schemas.openxmlformats.org/presentationml/2006/main" '
        'xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main">'
        "<p:cSld><p:spTree><p:sp>"
        '<p:nvSpPr><p:cNvPr id="3" name="Notes"/><p:cNvSpPr/>'
        '<p:nvPr><p:ph type="body"/></p:nvPr></p:nvSpPr>'
        "<p:txBody><a:p><a:r><a:t>Комментарий докладчика по резервированию узлов."
        "</a:t></a:r></a:p></p:txBody>"
        "</p:sp></p:spTree></p:cSld></p:notes>"
    )
    parts = {
        "[Content_Types].xml": content_types,
        "ppt/presentation.xml": presentation,
        "ppt/_rels/presentation.xml.rels": pres_rels,
        "ppt/slides/slide1.xml": slide1,
        "ppt/slides/_rels/slide1.xml.rels": slide1_rels,
        "ppt/notesSlides/notesSlide1.xml": notes1,
    }
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        for name, xml_str in sorted(parts.items()):
            info = zipfile.ZipInfo(name, date_time=(2026, 11, 11, 0, 0, 0))
            info.compress_type = zipfile.ZIP_DEFLATED
            zf.writestr(info, xml_str.encode("utf-8"))
    return buf.getvalue()


def _make_csv_cp1251() -> bytes:
    lines = [
        "Код;Наименование позиции;Цена, руб.",
        "А-101;Насос центробежный ПН-40;145000,50",
        "А-102;Клапан обратный КО-25;18900,00",
    ]
    return ("\r\n".join(lines) + "\r\n").encode("cp1251")


def _make_markdown() -> bytes:
    md = """---
title: Паспорт подсистемы хранения
author: Инженерная группа
---

# Обзор архитектуры

Подсистема использует контентно-адресуемое хранилище [SHA-256](https://example.org/cas).

![Схема репликации томов](diagrams/replication.png)

| Параметр | Значение |
| --- | --- |
| Лимит загрузки | 64 МБ |
| Права доступа | 0600 |

```python
def verify_digest(blob: bytes) -> str:
    return hashlib.sha256(blob).hexdigest()
```

Хранилище расположено рядом с индексом[^1].

[^1]: См. решение ADR-0033 о локальном хранении сканов.
"""
    return md.encode("utf-8")


def _make_html() -> bytes:
    html = """<!DOCTYPE html>
<html lang="ru">
<head><meta charset="utf-8"><title>Инструкция оператора стенда</title></head>
<body>
  <nav><a href="/home">Главная</a> | <a href="/logout">Выход</a></nav>
  <main>
    <h1>Запуск проверки качества</h1>
    <p>Перед обновлением индекса запустите контрольный прогон <a href="https://docs.local/eval">стенда</a>.</p>
    <table>
      <tr><th>Команда</th><th>Назначение</th></tr>
      <tr><td>make eval</td><td>Проверка регрессии метрик</td></tr>
    </table>
    <pre><code>uv run python -m ocrrag_eval formats</code></pre>
  </main>
  <footer>Служебный подвал портала</footer>
</body>
</html>
"""
    return html.encode("utf-8")


def _make_txt_cp1251() -> bytes:
    txt = """ПРИКАЗ № 44-ОД

Раздел 1. Назначение ответственных

Для контроля бесперебойной работы архива назначить следующих сотрудников:

- Иванов П.С. — главный инженер проекта
- Смирнова Е.В. — администратор безопасности

+----------+---------------+
| Участок  | Смена         |
+----------+---------------+
| Северный | Круглосуточно |
+----------+---------------+
"""
    return txt.encode("cp1251")


def build_all(target: Path = OUT_DIR) -> dict[str, object]:
    target.mkdir(parents=True, exist_ok=True)
    files: dict[str, bytes] = {
        "contract_digital.pdf": _make_digital_pdf(),
        "scan_alpha.png": _make_png_alpha(),
        "scan_table.png": _make_table_scan(),
        "photo_exif6.jpg": _make_jpeg_exif(),
        "raster_sample.webp": _make_webp(),
        "multipage_scan.tiff": _make_multipage_tiff(),
        "legacy_scan.bmp": _make_bmp(),
        "animated_doc.gif": _make_gif_multiframe(),
        "procurement_policy.docx": _make_docx(),
        "budget_2026.xlsx": _make_xlsx(),
        "architecture_deck.pptx": _make_pptx(),
        "price_list_ru.csv": _make_csv_cp1251(),
        "storage_passport.md": _make_markdown(),
        "operator_guide.html": _make_html(),
        "order_44_cp1251.txt": _make_txt_cp1251(),
    }
    for name, payload in files.items():
        (target / name).write_bytes(payload)

    manifest = build_manifest()
    (target / "manifest.json").write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    return manifest


if __name__ == "__main__":
    built = build_all()
    print(f"generated {len(built['cases'])} format golden fixtures in {OUT_DIR}")  # type: ignore[arg-type]
