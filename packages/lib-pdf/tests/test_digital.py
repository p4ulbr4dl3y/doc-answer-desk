"""Tests for digital PDF layout/ligatures/PUA detection and encrypted PDFs."""

from __future__ import annotations

import pytest
from ocrrag_core import PermanentError
from ocrrag_lib_pdf import (
    DigitalPageInput,
    PdfEncryptedError,
    TounicodeDefect,
    build_digital_pages,
    count_pdf_annotations,
    extract_digital_pdf_pages,
    is_garbled_tounicode,
    normalize_pdf_text,
    page_count,
    tounicode_defect,
)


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


def test_tounicode_defect_reports_the_measured_share() -> None:
    defect = tounicode_defect("\ue001\ue002\ue003\ue004\ue005 test")
    assert isinstance(defect, TounicodeDefect)
    assert defect.bad_chars == 5
    assert defect.chars == 9
    assert defect.ratio == pytest.approx(5 / 9)
    assert defect.max_ratio == pytest.approx(0.04)
    assert tounicode_defect("Нормальный русский текст договора № 15") is None
    assert is_garbled_tounicode("\ue001\ue002\ue003\ue004\ue005 test", max_ratio=0.9) is False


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
