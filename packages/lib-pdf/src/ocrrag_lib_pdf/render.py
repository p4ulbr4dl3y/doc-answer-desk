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
from ocrrag_core import OcrFailed, UnsupportedFormat
from PIL import Image

PDF_MAGIC = b"%PDF-"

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
) -> Iterator[RenderedPage]:
    """Rasterise each page of a PDF, or the single page of an image."""
    if media_type == "application/pdf" or data[:5] == PDF_MAGIC:
        yield from _iter_pdf(data, dpi=dpi, max_side=max_side)
        return
    if media_type.startswith("image/"):
        yield _render_image(data, max_side=max_side)
        return
    raise UnsupportedFormat(f"cannot rasterise {media_type!r} (pdf or image only)")


def render_page(
    data: bytes,
    *,
    media_type: str,
    index: int,
    dpi: int,
    max_side: int,
) -> RenderedPage:
    """Rasterise exactly one page, without rendering the pages before it.

    `iter_pages` is a stream: reaching page `index` costs `index + 1` rasters, so a viewer
    asking for page 200 of a scan paid for 200 pages to show one. Opening the document and
    indexing the page tree is cheap; only the requested page is rasterised here.
    """
    if media_type == "application/pdf" or data[:5] == PDF_MAGIC:
        return _render_pdf_page(data, index=index, dpi=dpi, max_side=max_side)
    if media_type.startswith("image/"):
        if index != 0:
            raise IndexError(f"an image has no page {index}")
        return _render_image(data, max_side=max_side)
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
        return 1
    raise UnsupportedFormat(f"cannot rasterise {media_type!r} (pdf or image only)")


def _open_pdf(data: bytes) -> pdfium.PdfDocument:
    try:
        return pdfium.PdfDocument(data)
    except pdfium.PdfiumError as exc:
        raise OcrFailed(f"cannot open PDF: {exc}") from exc


def _render_pdf_page(data: bytes, *, index: int, dpi: int, max_side: int) -> RenderedPage:
    if index < 0:
        raise IndexError(f"a document has no page {index}")
    with _engine():
        document = _open_pdf(data)
    try:
        with _engine():
            count = len(document)
        if index >= count:
            raise IndexError(f"the document has {count} pages, not {index + 1}")
        try:
            image = _rasterise(document, index, dpi=dpi)
        except Exception as exc:
            raise OcrFailed(f"cannot render page {index + 1}: {exc}") from exc
        return _fit(image, index=index, max_side=max_side)
    finally:
        with _engine():
            document.close()


def _rasterise(document: pdfium.PdfDocument, index: int, *, dpi: int) -> Image.Image:
    # Every call into the engine is serialised, not the whole document: the generator must
    # be able to yield a page and resume later, and a lock held across `yield` would be
    # released by whoever collects the generator next.
    with _engine():
        # pypdfium2 5 leaves `scale` unannotated, so a type checker infers `int` from the
        # default; the runtime documents float (dpi / 72).
        render = cast("Callable[..., pdfium.PdfBitmap]", document[index].render)
        bitmap = render(scale=dpi / 72)
    return bitmap.to_pil().convert("RGB")


def _iter_pdf(data: bytes, *, dpi: int, max_side: int) -> Iterator[RenderedPage]:
    with _engine():
        document = _open_pdf(data)
    try:
        with _engine():
            count = len(document)
        for index in range(count):
            try:
                image = _rasterise(document, index, dpi=dpi)
            except Exception as exc:
                raise OcrFailed(f"cannot render page {index + 1}: {exc}") from exc
            yield _fit(image, index=index, max_side=max_side)
    finally:
        with _engine():
            document.close()


def _render_image(data: bytes, *, max_side: int) -> RenderedPage:
    try:
        image = Image.open(io.BytesIO(data)).convert("RGB")
    except Exception as exc:
        raise OcrFailed(f"cannot decode image: {exc}") from exc
    return _fit(image, index=0, max_side=max_side)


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
