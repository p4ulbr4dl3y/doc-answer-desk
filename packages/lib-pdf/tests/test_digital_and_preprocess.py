"""Tests for digital PDF layout/ligatures/PUA detection, encrypted PDFs and scan preprocessing."""

from __future__ import annotations

import pytest
from ocrrag_core import PermanentError
from ocrrag_lib_pdf import (
    DigitalPageInput,
    PdfEncryptedError,
    adaptive_dpi,
    build_digital_pages,
    count_pdf_annotations,
    extract_digital_pdf_pages,
    is_garbled_tounicode,
    normalize_pdf_text,
    page_count,
    preprocess_raster,
)
from PIL import Image, ImageDraw


def test_encrypted_pdf_raises_permanent_pdf_encrypted_error() -> None:
    encrypted_stub = (
        b"%PDF-1.6\n1 0 obj << /Filter /Standard /V 4 /R 4 >> endobj\n"
        b"trailer << /Encrypt 1 0 R >>\n%%EOF\n"
    )
    assert issubclass(PdfEncryptedError, PermanentError)
    with pytest.raises(PdfEncryptedError, match="password-protected"):
        page_count(encrypted_stub, "application/pdf")


def test_normalize_pdf_text_ligatures_and_dehyphenation() -> None:
    raw = "Эффек-\nтивное управ-\nление ﬁnance and ﬂow\u00adcontrol"
    cleaned = normalize_pdf_text(raw)
    assert cleaned == "Эффективное управление finance and flowcontrol"


def test_garbled_tounicode_detects_pua_and_replacement_chars() -> None:
    assert is_garbled_tounicode("\ue001\ue002\ue003\ue004\ue005 test") is True
    assert is_garbled_tounicode("Нормальный русский текст договора № 15") is False


def test_build_digital_pages_orders_two_columns_and_tags_headers_footers() -> None:
    p0 = DigitalPageInput(
        index=0,
        width=600,
        height=800,
        rects=[
            ("РЕГЛАМЕНТ БЕЗОПАСНОСТИ", (50, 30, 300, 44)),
            ("Раздел 1. Общие правила", (50, 90, 260, 112)),
            ("Левая колонка абзац один.", (50, 130, 260, 144)),
            ("Правая колонка абзац два.", (330, 130, 540, 144)),
            ("Левая колонка продолжение.", (50, 148, 260, 162)),
            ("Правая колонка завершение.", (330, 148, 540, 162)),
            ("ООО Ромашка · конфиденциально", (50, 718, 320, 732)),
            ("Стр. 1 из 2", (270, 760, 340, 774)),
        ],
    )
    p1 = DigitalPageInput(
        index=1,
        width=600,
        height=800,
        rects=[
            ("РЕГЛАМЕНТ БЕЗОПАСНОСТИ", (50, 30, 300, 44)),
            ("Раздел 2. Контроль доступа", (50, 90, 280, 112)),
            ("Пропускной режим действует круглосуточно.", (50, 130, 450, 144)),
            ("ООО Ромашка · конфиденциально", (50, 718, 320, 732)),
            ("Стр. 2 из 2", (270, 760, 340, 774)),
        ],
    )
    pages = build_digital_pages([p0, p1], "doc1")
    assert len(pages) == 2
    b_types_p0 = [b.type for b in pages[0].blocks]
    assert "header" in b_types_p0
    assert "footer" in b_types_p0
    assert "title" in b_types_p0
    assert "page_number" in b_types_p0

    body_texts = [b.text for b in pages[0].blocks if b.type == "text"]
    joined = "\n".join(body_texts)
    assert joined.index("Левая колонка продолжение.") < joined.index("Правая колонка абзац два.")


def test_annotated_digital_pdf_reports_annotation_count() -> None:
    text = "Digital document with healthy word spacing and enough characters here."
    stream_data = f"BT /F1 12 Tf 50 700 Td ({text}) Tj ET".encode("latin1")
    page_obj = (
        "3 0 obj << /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] "
        "/Resources << /Font << /F1 4 0 R >> >> /Contents 5 0 R /Annots [6 0 R] >> endobj\n"
    ).encode("latin1")
    pdf = (
        b"%PDF-1.4\n"
        b"1 0 obj << /Type /Catalog /Pages 2 0 R >> endobj\n"
        b"2 0 obj << /Type /Pages /Kids [3 0 R] /Count 1 >> endobj\n"
        + page_obj
        + b"4 0 obj << /Type /Font /Subtype /Type1 /BaseFont /Helvetica >> endobj\n"
        + f"5 0 obj << /Length {len(stream_data)} >> stream\n".encode("latin1")
        + stream_data
        + b"\nendstream\nendobj\n"
        + b"6 0 obj << /Type /Annot /Subtype /Text /Rect [10 10 60 60] /Contents (note) >> endobj\n"
        + b"xref\n0 7\n0000000000 65535 f \n"
        + b"trailer << /Size 7 /Root 1 0 R >>\nstartxref\n50\n%%EOF\n"
    )
    assert count_pdf_annotations(pdf) == 1
    pages, _raw_texts, annot_count = extract_digital_pdf_pages(pdf, "doc9")
    assert annot_count == 1
    assert len(pages) == 1


def test_preprocess_raster_auto_orient_deskew_autocontrast_and_adaptive_dpi() -> None:
    # Adaptive DPI: small receipt scales up, A4 stays at base 200 DPI
    assert adaptive_dpi((280.0, 400.0), base_dpi=200, max_dpi=300) > 240
    assert adaptive_dpi((595.0, 842.0), base_dpi=200, max_dpi=300) == 200

    # Create a low-contrast horizontal text page (gray ink 130 on light gray 215), then rotate 90°
    horiz = Image.new("RGB", (320, 220), (215, 215, 215))
    draw = ImageDraw.Draw(horiz)
    for y in range(30, 170, 18):
        draw.rectangle((25, y, 290, y + 5), fill=(125, 125, 125))
    rotated_sideways = horiz.transpose(Image.Transpose.ROTATE_90)

    cleaned, report = preprocess_raster(rotated_sideways)
    assert report.rotated_deg in (90, 270)
    assert report.contrast_stretched is True
    assert cleaned.size == (320, 220)

    # Skewed page (~4 deg) gets deskewed
    skew_src = Image.new("RGB", (360, 260), (255, 255, 255))
    sdraw = ImageDraw.Draw(skew_src)
    for y in range(40, 210, 20):
        sdraw.rectangle((40, y, 320, y + 5), fill=(20, 20, 20))
    tilted = skew_src.rotate(-4.0, resample=Image.Resampling.BICUBIC, fillcolor=(255, 255, 255))
    _, skew_rep = preprocess_raster(tilted, auto_orient=False, enhance_contrast=False)
    assert skew_rep.deskewed is True
