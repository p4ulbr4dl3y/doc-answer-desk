"""Rasterisation parity: the move out of the OCR plugin must not move a single pixel.

The hash is the contract. A page rendered from `single.pdf` at the defaults the index was
built with has one exact pixel output; if this test fails, every stored bbox now points at
a different raster than the viewer shows, even when the picture "looks the same".
"""

from __future__ import annotations

import hashlib
import io
from pathlib import Path

import pytest
from ocrrag_core import OcrFailed, UnsupportedFormat
from ocrrag_lib_pdf import RenderedPage, iter_pages, page_count
from PIL import Image

FIXTURES = Path(__file__).parent / "fixtures"

# Captured from the renderer as it lived in `plugin-ocr-unlimited` before the move.
SINGLE_PAGE_SHA256 = "d44ae0fcf9b5292084d9fa6fe44deed154744ca8c669a135fb887b3b01c3e441"


def fixture(name: str) -> bytes:
    return (FIXTURES / name).read_bytes()


def png_bytes(size: tuple[int, int] = (300, 400)) -> bytes:
    buffer = io.BytesIO()
    Image.new("RGB", size, "white").save(buffer, format="PNG")
    return buffer.getvalue()


def render(
    data: bytes, *, media_type: str = "application/pdf", **overrides: int
) -> list[RenderedPage]:
    options = {"dpi": 72, "max_side": 1000, **overrides}
    return list(iter_pages(data, media_type=media_type, **options))


# --- parity ----------------------------------------------------------------


def test_a_page_renders_exactly_as_it_did_inside_the_plugin():
    (page,) = render(fixture("single.pdf"))
    assert (page.index, page.width, page.height) == (0, 240, 160)
    assert hashlib.sha256(page.png).hexdigest() == SINGLE_PAGE_SHA256
    assert Image.open(io.BytesIO(page.png)).size == (240, 160)


def test_pages_keep_their_order_and_index():
    first, second = render(fixture("two-pages.pdf"))
    assert (first.index, second.index) == (0, 1)
    # The first page is byte-identical to the one-page fixture: order, not position,
    # decides what the model sees.
    assert hashlib.sha256(first.png).hexdigest() == SINGLE_PAGE_SHA256
    assert hashlib.sha256(second.png).hexdigest() != SINGLE_PAGE_SHA256


def test_an_image_is_one_page():
    (page,) = render(png_bytes(), media_type="image/png")
    assert (page.index, page.width, page.height) == (0, 300, 400)


def test_the_long_side_is_capped_without_changing_the_ratio():
    (page,) = render(png_bytes(), media_type="image/png", max_side=100)
    assert (page.width, page.height) == (75, 100)


# --- page count ------------------------------------------------------------


def test_page_count_reads_a_pdf_without_rendering_it():
    assert page_count(fixture("single.pdf"), "application/pdf") == 1
    assert page_count(fixture("two-pages.pdf"), "application/pdf") == 2


def test_page_count_of_an_image_is_one():
    assert page_count(png_bytes(), "image/png") == 1


def test_page_count_sniffs_pdf_bytes_even_without_a_media_type():
    assert page_count(fixture("two-pages.pdf"), "application/octet-stream") == 2


# --- failures --------------------------------------------------------------


def test_a_broken_pdf_is_an_ocr_failure_not_a_crash():
    with pytest.raises(OcrFailed, match="cannot open PDF"):
        page_count(b"%PDF-1.7 not really a pdf", "application/pdf")
    with pytest.raises(OcrFailed, match="cannot open PDF"):
        render(b"%PDF-1.7 not really a pdf")


def test_an_unknown_media_type_is_refused_before_any_work():
    with pytest.raises(UnsupportedFormat):
        page_count(b"plain text", "text/plain")
    with pytest.raises(UnsupportedFormat):
        render(b"plain text", media_type="text/plain")
