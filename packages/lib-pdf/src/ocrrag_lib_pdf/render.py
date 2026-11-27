"""PDF/image rasterisation. pypdfium2 (MIT), never PyMuPDF (AGPL).

Rendering is lazy: a 300-page PDF must not become 3 GB of PNGs in RAM. The defaults are
the ones the OCR index was built with; changing `dpi` or `max_side` would move every
bbox relative to the raster the page viewer shows.
"""

from __future__ import annotations

import io
import threading
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from typing import cast

import pypdfium2 as pdfium
import pypdfium2.raw as pdfium_c
from ocrrag_core import OcrFailed, Page, UnsupportedFormat
from ocrrag_lib_storage import image_frames, open_image
from PIL import Image

from .digital import DigitalPageInput, build_digital_pages

PDF_MAGIC = b"%PDF-"

# Compact pages (receipts, A5) at the top of the ramp, A4 and larger at `base_dpi`.
COMPACT_PAGE_PT: float = 280.0
FULL_PAGE_PT: float = 540.0


def adaptive_dpi(
    page_size_pts: tuple[float, float],
    *,
    base_dpi: int = 200,
    max_dpi: int = 300,
    compact_pt: float = COMPACT_PAGE_PT,
    full_pt: float = FULL_PAGE_PT,
) -> int:
    """Scale DPI up for compact pages (A5, receipts, slips) while keeping A4 at `base_dpi`.

    `compact_pt` is where a page gets `max_dpi`, `full_pt` where it is already large enough
    for `base_dpi`; sizes in between interpolate. A ramp that is not a ramp asks for the
    configuration to be fixed instead of silently collapsing to `base_dpi`.
    """
    if compact_pt >= full_pt:
        raise ValueError(f"compact_pt ({compact_pt}) must be below full_pt ({full_pt})")
    longest = max(page_size_pts)
    if longest <= 0 or longest >= full_pt or max_dpi <= base_dpi:
        return base_dpi
    ratio = min(1.0, max(0.0, (full_pt - longest) / (full_pt - compact_pt)))
    return round(base_dpi + ratio * (max_dpi - base_dpi))


# A PDF with more pages than this is refused before the first raster. Ten thousand empty
# pages are cheap to author and expensive to process: the OCR queue would spend hours on
# a document nobody asked for, and a crash-loop would start it over on every restart.
MAX_PDF_PAGES = 500

# The long side of a raster never drops below this many pixels. A pathologically small
# MediaBox would otherwise collapse to one pixel, and every bbox on it would be a guess.
MIN_RENDER_SIDE = 8


class PdfPageLimitExceeded(OcrFailed):
    """The document has more pages than this library is willing to rasterise.

    Permanent by construction (`OcrFailed` is a `PermanentError`): retrying the same file
    cannot succeed, so a caller must report a refusal instead of restarting the job.
    """


class PdfEncryptedError(OcrFailed):
    """A password-protected PDF that cannot be opened without credentials."""


# PDFium is not thread safe, and it does not raise when two threads meet: it segfaults.
# A page viewer asks for several pages at once, so the second request used to abort the
# whole API process inside `FPDF_RenderPageBitmap` (SIGSEGV in `GetGlyphsBBox`). The engine
# is therefore serialised for the whole life of one document handle: correctness of a
# process beats throughput of a raster that is cached after the first read anyway.
_PDFIUM_LOCK = threading.RLock()


@contextmanager
def _engine() -> Iterator[None]:
    with _PDFIUM_LOCK:
        yield


@dataclass(frozen=True)
class RenderedPage:
    index: int
    png: bytes
    width: int
    height: int


def iter_pages(
    data: bytes,
    *,
    media_type: str,
    dpi: int,
    max_side: int,
    adaptive_dpi_enabled: bool = False,
    adaptive_dpi_compact_pt: float = COMPACT_PAGE_PT,
    adaptive_dpi_full_pt: float = FULL_PAGE_PT,
) -> Iterator[RenderedPage]:
    """Rasterise each page of a PDF, or each page/frame of an image."""
    if media_type == "application/pdf" or data[:5] == PDF_MAGIC:
        yield from _iter_pdf(
            data,
            dpi=dpi,
            max_side=max_side,
            adaptive_dpi_enabled=adaptive_dpi_enabled,
            adaptive_dpi_compact_pt=adaptive_dpi_compact_pt,
            adaptive_dpi_full_pt=adaptive_dpi_full_pt,
        )
        return
    if media_type.startswith("image/"):
        count = image_frames(data)
        _check_page_limit(count)
        for index in range(count):
            yield _render_image_page(data, index=index, max_side=max_side)
        return
    raise UnsupportedFormat(f"cannot rasterise {media_type!r} (pdf or image only)")


def render_page(
    data: bytes,
    *,
    media_type: str,
    index: int,
    dpi: int,
    max_side: int,
    adaptive_dpi_enabled: bool = False,
    adaptive_dpi_compact_pt: float = COMPACT_PAGE_PT,
    adaptive_dpi_full_pt: float = FULL_PAGE_PT,
) -> RenderedPage:
    """Rasterise exactly one page, without rendering the pages before it.

    `iter_pages` is a stream: reaching page `index` costs `index + 1` rasters, so a viewer
    asking for page 200 of a scan paid for 200 pages to show one. Opening the document and
    indexing the page tree is cheap; only the requested page is rasterised here.
    """
    if media_type == "application/pdf" or data[:5] == PDF_MAGIC:
        return _render_pdf_page(
            data,
            index=index,
            dpi=dpi,
            max_side=max_side,
            adaptive_dpi_enabled=adaptive_dpi_enabled,
            adaptive_dpi_compact_pt=adaptive_dpi_compact_pt,
            adaptive_dpi_full_pt=adaptive_dpi_full_pt,
        )
    if media_type.startswith("image/"):
        count = image_frames(data)
        _check_page_limit(count)
        if index < 0 or index >= count:
            raise IndexError(f"the document has {count} pages, not {index + 1}")
        return _render_image_page(data, index=index, max_side=max_side)
    raise UnsupportedFormat(f"cannot rasterise {media_type!r} (pdf or image only)")


def page_count(data: bytes, media_type: str) -> int:
    """How many pages a document has, without rendering any of them.

    A PDF is opened and its page tree read; the pages themselves stay untouched, so the
    answer costs milliseconds even for a long scan. An image is a single page whatever its
    size. An unknown media type is refused for the same reason `iter_pages` refuses it:
    the caller asked for something this library cannot rasterise.
    """
    if media_type == "application/pdf" or data[:5] == PDF_MAGIC:
        with _engine():
            document = _open_pdf(data)
            try:
                return len(document)
            finally:
                document.close()
    if media_type.startswith("image/"):
        return image_frames(data)
    raise UnsupportedFormat(f"cannot rasterise {media_type!r} (pdf or image only)")


def _open_pdf(data: bytes) -> pdfium.PdfDocument:
    try:
        return pdfium.PdfDocument(data)
    except pdfium.PdfiumError as exc:
        msg = str(exc).lower()
        if "password" in msg or b"/Encrypt" in data[:16384] or b"/Encrypt" in data[-16384:]:
            raise PdfEncryptedError(
                "PDF is password-protected and cannot be opened without credentials"
            ) from exc
        raise OcrFailed(f"cannot open PDF: {exc}") from exc


def _render_pdf_page(
    data: bytes,
    *,
    index: int,
    dpi: int,
    max_side: int,
    adaptive_dpi_enabled: bool = False,
    adaptive_dpi_compact_pt: float = COMPACT_PAGE_PT,
    adaptive_dpi_full_pt: float = FULL_PAGE_PT,
) -> RenderedPage:
    if index < 0:
        raise IndexError(f"a document has no page {index}")
    with _engine():
        document = _open_pdf(data)
    try:
        with _engine():
            count = len(document)
        _check_page_limit(count)
        if index >= count:
            raise IndexError(f"the document has {count} pages, not {index + 1}")
        try:
            image = _rasterise(
                document,
                index,
                dpi=dpi,
                max_side=max_side,
                adaptive_dpi_enabled=adaptive_dpi_enabled,
                adaptive_dpi_compact_pt=adaptive_dpi_compact_pt,
                adaptive_dpi_full_pt=adaptive_dpi_full_pt,
            )
        except Exception as exc:
            raise OcrFailed(f"cannot render page {index + 1}: {exc}") from exc
        return _fit(image, index=index, max_side=max_side)
    finally:
        with _engine():
            document.close()


def _check_page_limit(count: int) -> None:
    if count > MAX_PDF_PAGES:
        raise PdfPageLimitExceeded(
            f"PDF has {count} pages; this library renders at most {MAX_PDF_PAGES}"
        )


def _render_scale(page_size: tuple[float, float], *, dpi: int, max_side: int) -> float:
    """Scale that fits the page inside `max_side` *before* pdfium allocates its bitmap.

    pdfium sizes the bitmap from `scale` alone. Rendering a `MediaBox [0 0 14400 14400]`
    at 200 dpi therefore asks for a 40 000 x 40 000 px buffer (gigabytes) even though the
    result is immediately shrunk to `max_side`. Capping the scale up front keeps the
    allocation bounded by `max_side`.

    The floor is relative to the page, not absolute: an absolute floor would let a huge
    MediaBox allocate a huge buffer again, while a tiny page should still not become a
    single pixel. For an A4 page at 200 dpi and `max_side=2400` the cap is above the dpi
    target, so `min` returns the unchanged `dpi / 72` and the raster is pixel-identical.
    """
    longest = max(page_size)
    if longest <= 0:
        return dpi / 72
    target = min(dpi / 72, max_side / longest)
    floor = min(MIN_RENDER_SIDE, max_side) / longest
    return max(target, floor)


def _rasterise(
    document: pdfium.PdfDocument,
    index: int,
    *,
    dpi: int,
    max_side: int,
    adaptive_dpi_enabled: bool = False,
    adaptive_dpi_compact_pt: float = COMPACT_PAGE_PT,
    adaptive_dpi_full_pt: float = FULL_PAGE_PT,
) -> Image.Image:
    # Every call into the engine is serialised, not the whole document: the generator must
    # be able to yield a page and resume later, and a lock held across `yield` would be
    # released by whoever collects the generator next.
    with _engine():
        page = document[index]
        p_size = page.get_size()
        eff_dpi = (
            adaptive_dpi(
                p_size,
                base_dpi=dpi,
                compact_pt=adaptive_dpi_compact_pt,
                full_pt=adaptive_dpi_full_pt,
            )
            if adaptive_dpi_enabled
            else dpi
        )
        scale = _render_scale(p_size, dpi=eff_dpi, max_side=max_side)
        # pypdfium2 5 leaves `scale` unannotated, so a type checker infers `int` from the
        # default; the runtime documents float (dpi / 72).
        render = cast("Callable[..., pdfium.PdfBitmap]", page.render)
        bitmap = render(scale=scale)
    return bitmap.to_pil().convert("RGB")


def _iter_pdf(
    data: bytes,
    *,
    dpi: int,
    max_side: int,
    adaptive_dpi_enabled: bool = False,
    adaptive_dpi_compact_pt: float = COMPACT_PAGE_PT,
    adaptive_dpi_full_pt: float = FULL_PAGE_PT,
) -> Iterator[RenderedPage]:
    with _engine():
        document = _open_pdf(data)
    try:
        with _engine():
            count = len(document)
        _check_page_limit(count)
        for index in range(count):
            try:
                image = _rasterise(
                    document,
                    index,
                    dpi=dpi,
                    max_side=max_side,
                    adaptive_dpi_enabled=adaptive_dpi_enabled,
                    adaptive_dpi_compact_pt=adaptive_dpi_compact_pt,
                    adaptive_dpi_full_pt=adaptive_dpi_full_pt,
                )
            except Exception as exc:
                raise OcrFailed(f"cannot render page {index + 1}: {exc}") from exc
            yield _fit(image, index=index, max_side=max_side)
    finally:
        with _engine():
            document.close()


def _render_image(data: bytes, *, max_side: int) -> RenderedPage:
    return _render_image_page(data, index=0, max_side=max_side)


def _render_image_page(data: bytes, *, index: int, max_side: int) -> RenderedPage:
    return _fit(open_image(data, frame=index), index=index, max_side=max_side)


def _fit(image: Image.Image, *, index: int, max_side: int) -> RenderedPage:
    width, height = image.size
    longest = max(width, height)
    if longest > max_side:
        ratio = max_side / longest
        width, height = max(1, int(width * ratio)), max(1, int(height * ratio))
        image = image.resize((width, height), Image.Resampling.LANCZOS)
    buffer = io.BytesIO()
    image.save(buffer, format="PNG", optimize=False)
    return RenderedPage(index=index, png=buffer.getvalue(), width=width, height=height)


def extract_page_text(
    pdf_bytes: bytes,
    page_index: int,
) -> tuple[str, list[tuple[str, tuple[float, float, float, float]]]]:
    """Extract digital text and bounding rectangles from a PDF page if present.

    Thread-safe under `_PDFIUM_LOCK`. Coordinates are top-down (origin top-left):
    (x0, y0, x1, y1) where x0 <= x1 and y0 <= y1 in PDF canvas points.
    """
    if pdf_bytes[:5] != PDF_MAGIC:
        raise UnsupportedFormat("cannot extract text from non-PDF data")
    if page_index < 0:
        raise IndexError(f"a document has no page {page_index}")
    with _engine():
        document = _open_pdf(pdf_bytes)
    try:
        with _engine():
            count = len(document)
        _check_page_limit(count)
        if page_index >= count:
            raise IndexError(f"the document has {count} pages, not {page_index + 1}")
        with _engine():
            page = document[page_index]
            _, height = page.get_size()
            textpage = page.get_textpage()
            try:
                full_text = textpage.get_text_range()
                n_rects = textpage.count_rects()
                rects: list[tuple[str, tuple[float, float, float, float]]] = []
                for i in range(n_rects):
                    left, bottom, right, top = textpage.get_rect(i)
                    rect_text = textpage.get_text_bounded(left, bottom, right, top)
                    x0, x1 = sorted((float(left), float(right)))
                    y0, y1 = sorted((float(height - top), float(height - bottom)))
                    rects.append((rect_text, (x0, y0, x1, y1)))
                return full_text, rects
            finally:
                textpage.close()
                page.close()
    finally:
        with _engine():
            document.close()


def page_size(data: bytes, *, index: int = 0) -> tuple[int, int]:
    """Width and height of page `index` in PDF canvas points, or image pixels."""
    if data[:5] == PDF_MAGIC:
        with _engine():
            document = _open_pdf(data)
        try:
            with _engine():
                count = len(document)
            if index < 0 or index >= count:
                raise IndexError(f"the document has {count} pages, not {index + 1}")
            with _engine():
                w, h = document[index].get_size()
                return round(w), round(h)
        finally:
            with _engine():
                document.close()
    try:
        image = open_image(data, frame=index)
    except Exception as exc:
        raise UnsupportedFormat("cannot determine page size: unsupported format") from exc
    return image.size


def count_pdf_annotations(pdf_bytes: bytes) -> int:
    """Count PDF annotations/form widgets across all pages without rasterising."""
    if pdf_bytes[:5] != PDF_MAGIC:
        return 0
    with _engine():
        document = _open_pdf(pdf_bytes)
    try:
        with _engine():
            count = len(document)
        _check_page_limit(count)
        total = 0
        for idx in range(count):
            with _engine():
                page = document[idx]
                try:
                    raw_cnt = int(pdfium_c.FPDFPage_GetAnnotCount(page))
                    total += max(0, raw_cnt)
                finally:
                    page.close()
        return total
    finally:
        with _engine():
            document.close()


def extract_digital_pdf_pages(
    pdf_bytes: bytes,
    doc_prefix: str,
) -> tuple[list[Page], list[str], int]:
    """Extract all digital pages in one open pass, returning `(pages, raw_texts, annot_count)`."""
    if pdf_bytes[:5] != PDF_MAGIC:
        raise UnsupportedFormat("cannot extract text from non-PDF data")
    with _engine():
        document = _open_pdf(pdf_bytes)
    try:
        with _engine():
            count = len(document)
        _check_page_limit(count)
        inputs: list[DigitalPageInput] = []
        raw_texts: list[str] = []
        annot_total = 0
        for page_index in range(count):
            with _engine():
                page = document[page_index]
                w, height = page.get_size()
                annot_total += max(0, int(pdfium_c.FPDFPage_GetAnnotCount(page)))
                textpage = page.get_textpage()
                try:
                    full_text = textpage.get_text_range()
                    n_rects = textpage.count_rects()
                    rects: list[tuple[str, tuple[float, float, float, float]]] = []
                    for i in range(n_rects):
                        left, bottom, right, top = textpage.get_rect(i)
                        rect_text = textpage.get_text_bounded(left, bottom, right, top)
                        x0, x1 = sorted((float(left), float(right)))
                        y0, y1 = sorted((float(height - top), float(height - bottom)))
                        rects.append((rect_text, (x0, y0, x1, y1)))
                finally:
                    textpage.close()
                    page.close()
            raw_texts.append(full_text)
            inputs.append(
                DigitalPageInput(
                    index=page_index,
                    width=max(1, round(w)),
                    height=max(1, round(height)),
                    rects=rects,
                )
            )
        return build_digital_pages(inputs, doc_prefix), raw_texts, annot_total
    finally:
        with _engine():
            document.close()
