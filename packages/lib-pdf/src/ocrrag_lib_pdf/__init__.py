"""Rasterising and extracting PDF and image documents for viewers and OCR engines."""

from .completeness import pdf_raster_fractions, raster_coverage_reason
from .digital import (
    DigitalPageInput,
    DigitalSpan,
    build_digital_pages,
    is_garbled_tounicode,
    normalize_pdf_text,
)
from .preprocess import (
    PreprocessReport,
    adaptive_dpi,
    preprocess_png_bytes,
    preprocess_raster,
)
from .render import (
    MAX_PDF_PAGES,
    MIN_RENDER_SIDE,
    PdfEncryptedError,
    PdfPageLimitExceeded,
    RenderedPage,
    count_pdf_annotations,
    extract_digital_pdf_pages,
    extract_page_text,
    iter_pages,
    page_count,
    page_size,
    render_page,
)

__all__ = [
    "MAX_PDF_PAGES",
    "MIN_RENDER_SIDE",
    "DigitalPageInput",
    "DigitalSpan",
    "PdfEncryptedError",
    "PdfPageLimitExceeded",
    "PreprocessReport",
    "RenderedPage",
    "adaptive_dpi",
    "build_digital_pages",
    "count_pdf_annotations",
    "extract_digital_pdf_pages",
    "extract_page_text",
    "is_garbled_tounicode",
    "iter_pages",
    "normalize_pdf_text",
    "page_count",
    "page_size",
    "pdf_raster_fractions",
    "preprocess_png_bytes",
    "preprocess_raster",
    "raster_coverage_reason",
    "render_page",
]
