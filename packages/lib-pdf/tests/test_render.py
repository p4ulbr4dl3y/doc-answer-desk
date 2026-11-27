"""Rasterisation parity: the move out of the OCR plugin must not move a single pixel.

The pixel hash is the contract. A page rendered from `single.pdf` at the defaults the index
was built with has one exact pixel output; if this test fails, every stored bbox now points
at a different raster than the viewer shows, even when the picture "looks the same".

It pins the decoded pixels, not the PNG bytes. Those bytes are the zlib encoder's output:
they differ between Pillow builds and `optimize=` flags while the picture is identical, so a
byte hash reports drift that no bbox can feel. The first version of this test did hash the
PNG and went red on a clean tree for exactly that reason - the picture was right, the
container was not.
"""

from __future__ import annotations

import hashlib
import io
import threading
from pathlib import Path

import pytest
from ocrrag_core import OcrFailed, PermanentError, UnsupportedFormat
from ocrrag_lib_pdf import (
    MAX_PDF_PAGES,
    MIN_RENDER_SIDE,
    PdfPageLimitExceeded,
    RenderedPage,
    adaptive_dpi,
    extract_page_text,
    iter_pages,
    page_count,
    page_size,
    render_page,
)
from ocrrag_lib_pdf import render as render_module
from PIL import Image

FIXTURES = Path(__file__).parent / "fixtures"

# 240x160 RGB, 72 dpi, straight from `single.pdf`. Stable across pypdfium2 5.0-5.14 (checked by
# rendering the fixture with each), so a mismatch means the picture moved, not the library.
SINGLE_PAGE_PIXELS_SHA256 = "52d039ddabe224a0e125988941887661756573a7a36a8db6c616e7728114fa0d"


def pixels(page: RenderedPage) -> str:
    """sha256 over the decoded RGB pixels - what a bbox is relative to."""
    image = Image.open(io.BytesIO(page.png)).convert("RGB")
    return hashlib.sha256(image.tobytes()).hexdigest()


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


# --- one engine, one thread -------------------------------------------------


def test_the_engine_survives_pages_asked_for_at_once():
    """PDFium is not thread safe and does not raise when two threads meet: it segfaults.

    A page viewer asks for several pages at once, so this used to kill the whole API
    process inside `FPDF_RenderPageBitmap`. The threads here are the ones that crashed it;
    with the engine serialised they all answer, and all answer the same page.
    """
    data = fixture("single.pdf")
    results: list[str] = []
    errors: list[BaseException] = []

    def render_one() -> None:
        try:
            (page,) = render(data)
            results.append(pixels(page))
        except BaseException as exc:  # a crash here is the finding, not a test failure
            errors.append(exc)

    threads = [threading.Thread(target=render_one) for _ in range(8)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=30)

    assert errors == []
    assert results == [SINGLE_PAGE_PIXELS_SHA256] * 8


# --- parity ----------------------------------------------------------------


def test_a_page_renders_exactly_as_it_did_inside_the_plugin():
    (page,) = render(fixture("single.pdf"))
    assert (page.index, page.width, page.height) == (0, 240, 160)
    assert pixels(page) == SINGLE_PAGE_PIXELS_SHA256
    assert Image.open(io.BytesIO(page.png)).size == (240, 160)


def test_pages_keep_their_order_and_index():
    first, second = render(fixture("two-pages.pdf"))
    assert (first.index, second.index) == (0, 1)
    # The first page is byte-identical to the one-page fixture: order, not position,
    # decides what the model sees.
    assert pixels(first) == SINGLE_PAGE_PIXELS_SHA256
    assert pixels(second) != SINGLE_PAGE_PIXELS_SHA256


def test_an_image_is_one_page():
    (page,) = render(png_bytes(), media_type="image/png")
    assert (page.index, page.width, page.height) == (0, 300, 400)


def test_webp_image_rendering():
    import io

    from PIL import Image

    buf = io.BytesIO()
    Image.new("RGB", (200, 100), color="blue").save(buf, format="WEBP")
    data = buf.getvalue()
    (page,) = render(data, media_type="image/webp")
    assert (page.index, page.width, page.height) == (0, 200, 100)
    assert page_count(data, "image/webp") == 1


def test_multipage_tiff_rendering():
    import io

    from PIL import Image

    buf = io.BytesIO()
    p1 = Image.new("RGB", (100, 150), color="red")
    p2 = Image.new("RGB", (120, 180), color="green")
    p1.save(buf, format="TIFF", save_all=True, append_images=[p2])
    data = buf.getvalue()
    assert page_count(data, "image/tiff") == 2
    pages = list(render(data, media_type="image/tiff"))
    assert len(pages) == 2
    assert (pages[0].index, pages[0].width, pages[0].height) == (0, 100, 150)
    assert (pages[1].index, pages[1].width, pages[1].height) == (1, 120, 180)
    p_page1 = render_page(data, media_type="image/tiff", index=1, dpi=72, max_side=1000)
    assert p_page1.index == 1


def test_the_long_side_is_capped_without_changing_the_ratio():
    (page,) = render(png_bytes(), media_type="image/png", max_side=100)
    assert (page.width, page.height) == (75, 100)


# --- one page, not the prefix ----------------------------------------------


def test_render_page_does_not_rasterise_the_pages_before_it(monkeypatch):
    """Page 40 of a scan costs one raster, not forty: the viewer asks for one page."""
    touched: list[int] = []
    rendered: list[int] = []

    class Bitmap:
        def to_pil(self):
            return Image.new("RGB", (24, 16), "white")

    class Page:
        def __init__(self, index: int) -> None:
            self.index = index

        def get_size(self) -> tuple[float, float]:
            return (24.0, 16.0)

        def render(self, *, scale):
            rendered.append(self.index)
            return Bitmap()

    class Document:
        def __len__(self) -> int:
            return 50

        def __getitem__(self, index: int) -> Page:
            touched.append(index)
            return Page(index)

        def close(self) -> None:
            pass

    monkeypatch.setattr(render_module, "_open_pdf", lambda data: Document())

    page = render_page(
        b"not read: the engine is faked",
        media_type="application/pdf",
        index=40,
        dpi=72,
        max_side=1000,
    )

    assert page.index == 40
    assert touched == [40], "only the requested page is taken from the document"
    assert rendered == [40], "no page before the requested one is rasterised"


def test_render_page_matches_the_page_the_stream_produces():
    data = fixture("two-pages.pdf")
    streamed = render(data)

    second = render_page(data, media_type="application/pdf", index=1, dpi=72, max_side=1000)

    assert second.index == 1
    assert pixels(second) == pixels(streamed[1])


def test_render_page_refuses_an_index_the_document_does_not_have():
    with pytest.raises(IndexError):
        render_page(
            fixture("single.pdf"), media_type="application/pdf", index=1, dpi=72, max_side=1000
        )
    with pytest.raises(IndexError):
        render_page(png_bytes(), media_type="image/png", index=1, dpi=72, max_side=1000)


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


# --- resource limits -------------------------------------------------------


class FakeBitmap:
    def to_pil(self):
        return Image.new("RGB", (24, 16), "white")


class RecordingPage:
    """A page that records the scale pdfium was asked for, without allocating a bitmap."""

    def __init__(self, size: tuple[float, float], scales: list[float]) -> None:
        self.size = size
        self.scales = scales

    def get_size(self) -> tuple[float, float]:
        return self.size

    def render(self, *, scale):
        self.scales.append(scale)
        return FakeBitmap()


class FakeDocument:
    def __init__(self, *, pages: int, size: tuple[float, float] = (24.0, 16.0)) -> None:
        self.pages = pages
        self.size = size
        self.indexes: list[int] = []
        self.scales: list[float] = []
        self.closed = False

    def __len__(self) -> int:
        return self.pages

    def __getitem__(self, index: int) -> RecordingPage:
        self.indexes.append(index)
        return RecordingPage(self.size, self.scales)

    def close(self) -> None:
        self.closed = True


def fake_pdf(monkeypatch, document: FakeDocument) -> FakeDocument:
    monkeypatch.setattr(render_module, "_open_pdf", lambda data: document)
    return document


def test_a_giant_mediabox_is_scaled_before_the_bitmap_is_allocated(monkeypatch):
    """A 14 400 pt square at 200 dpi used to ask pdfium for 40 000 x 40 000 px (~6 GB).

    The scale is asserted, not the picture: pdfium is not available in every CI image and
    the defect is the allocation, which happens before a single pixel is drawn.
    """
    document = fake_pdf(monkeypatch, FakeDocument(pages=1, size=(14400.0, 14400.0)))

    (page,) = render(b"fake", dpi=200, max_side=2400)

    assert page.index == 0
    (scale,) = document.scales
    assert scale == pytest.approx(2400 / 14400)
    assert 14400 * scale == pytest.approx(2400), "the long side is capped by max_side"
    assert scale < 200 / 72, "the old dpi scale would still allocate the giant buffer"


def test_an_a4_page_keeps_the_old_dpi_scale():
    """The cap must not touch ordinary pages: A4 at 200 dpi is still rendered at 200/72."""
    a4 = (595.276, 841.89)
    scale = render_module._render_scale(a4, dpi=200, max_side=2400)
    assert scale == pytest.approx(200 / 72)
    assert max(a4) * scale == pytest.approx(2338.58, abs=0.01)
    assert max(a4) * scale <= 2400, "A4 never needed the post-render shrink"


def test_an_a4_render_uses_the_unchanged_scale(monkeypatch):
    a4 = (595.276, 841.89)
    document = fake_pdf(monkeypatch, FakeDocument(pages=1, size=a4))

    render(b"fake", dpi=200, max_side=2400)

    assert document.scales[0] == pytest.approx(200 / 72)


def test_a_tiny_page_does_not_collapse_to_one_pixel():
    scale = render_module._render_scale((0.5, 0.25), dpi=72, max_side=2400)
    assert 0.5 * scale == pytest.approx(MIN_RENDER_SIDE)


def test_a_document_over_the_page_limit_is_refused_before_any_render(monkeypatch):
    document = fake_pdf(monkeypatch, FakeDocument(pages=MAX_PDF_PAGES + 1))

    with pytest.raises(PdfPageLimitExceeded, match=f"at most {MAX_PDF_PAGES}"):
        render(b"fake")

    assert document.indexes == [], "a refused document opens no page"
    assert document.scales == []


def test_the_page_limit_is_a_permanent_domain_error():
    assert issubclass(PdfPageLimitExceeded, PermanentError)


def test_render_page_refuses_a_document_over_the_page_limit(monkeypatch):
    document = fake_pdf(monkeypatch, FakeDocument(pages=MAX_PDF_PAGES + 1))

    with pytest.raises(PdfPageLimitExceeded):
        render_page(b"fake", media_type="application/pdf", index=0, dpi=200, max_side=2400)

    assert document.indexes == []


def test_render_page_accepts_the_last_page_at_the_limit(monkeypatch):
    document = fake_pdf(monkeypatch, FakeDocument(pages=MAX_PDF_PAGES))

    page = render_page(
        b"fake",
        media_type="application/pdf",
        index=MAX_PDF_PAGES - 1,
        dpi=200,
        max_side=2400,
    )

    assert page.index == MAX_PDF_PAGES - 1
    assert document.indexes == [MAX_PDF_PAGES - 1], "only the requested page is opened"


DIGITAL_PDF = (
    b"%PDF-1.4\n"
    b"1 0 obj << /Type /Catalog /Pages 2 0 R >> endobj\n"
    b"2 0 obj << /Type /Pages /Kids [3 0 R] /Count 1 >> endobj\n"
    b"3 0 obj << /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] "
    b"/Resources << /Font << /F1 4 0 R >> >> /Contents 5 0 R >> endobj\n"
    b"4 0 obj << /Type /Font /Subtype /Type1 /BaseFont /Helvetica >> endobj\n"
    b"5 0 obj << /Length 44 >> stream\n"
    b"BT /F1 12 Tf 100 700 Td (Hello World) Tj ET\n"
    b"endstream\n"
    b"endobj\n"
    b"xref\n"
    b"0 6\n"
    b"0000000000 65535 f \n"
    b"0000000009 00000 n \n"
    b"0000000058 00000 n \n"
    b"0000000115 00000 n \n"
    b"0000000244 00000 n \n"
    b"0000000323 00000 n \n"
    b"trailer << /Size 6 /Root 1 0 R >>\n"
    b"startxref\n"
    b"417\n"
    b"%%EOF\n"
)


def test_extract_page_text_from_digital_pdf():
    full_text, rects = extract_page_text(DIGITAL_PDF, 0)
    assert "Hello World" in full_text
    assert len(rects) == 1
    text, (x0, y0, x1, y1) = rects[0]
    assert text == "Hello World"
    assert x1 >= x0
    assert y1 >= y0
    assert 0.0 <= x0 <= 612.0
    assert 0.0 <= y0 <= 792.0


def test_extract_page_text_from_raster_pdf():
    full_text, rects = extract_page_text(fixture("single.pdf"), 0)
    assert full_text == ""
    assert rects == []


def test_extract_page_text_validation():
    with pytest.raises(UnsupportedFormat):
        extract_page_text(b"not-a-pdf", 0)

    with pytest.raises(IndexError):
        extract_page_text(DIGITAL_PDF, -1)

    with pytest.raises(IndexError):
        extract_page_text(DIGITAL_PDF, 5)


def test_extract_page_text_survives_concurrent_threads():
    results = []
    errors = []

    def run_extract() -> None:
        try:
            txt, rects = extract_page_text(DIGITAL_PDF, 0)
            results.append((txt.strip(), len(rects)))
        except BaseException as exc:
            errors.append(exc)

    threads = [threading.Thread(target=run_extract) for _ in range(8)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=30)

    assert errors == []
    assert results == [("Hello World", 1)] * 8


def test_page_size_pdf_and_image():
    assert page_size(DIGITAL_PDF, index=0) == (612, 792)
    assert page_size(png_bytes((120, 240)), index=0) == (120, 240)

    with pytest.raises(IndexError):
        page_size(DIGITAL_PDF, index=10)

    with pytest.raises(UnsupportedFormat):
        page_size(b"bad-data")


def test_adaptive_dpi_ramp_is_a_parameter_not_a_constant() -> None:
    # Adaptive DPI: a small receipt scales up, A4 stays at base 200 DPI.
    assert adaptive_dpi((280.0, 400.0), base_dpi=200, max_dpi=300) > 240
    assert adaptive_dpi((595.0, 842.0), base_dpi=200, max_dpi=300) == 200
    # The shipped ramp puts a 280pt page at max_dpi and a 540pt page at base_dpi.
    assert adaptive_dpi((200.0, 280.0), base_dpi=200, max_dpi=300) == 300
    assert adaptive_dpi((540.0, 800.0), base_dpi=200, max_dpi=300) == 200
    # Moving the ramp moves the decision, so a spec can state it.
    assert adaptive_dpi((200.0, 280.0), base_dpi=200, max_dpi=300, compact_pt=100.0) < 300
    with pytest.raises(ValueError, match="must be below"):
        adaptive_dpi((200.0, 300.0), compact_pt=540.0, full_pt=280.0)
