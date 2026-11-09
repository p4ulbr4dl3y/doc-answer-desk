"""Rasterising a document for a viewer or an OCR engine.

Pages are produced lazily: a 300-page PDF must not become 3 GB of PNGs in RAM. The
module knows nothing about pipelines, ports or HTTP; callers decide what to do with a
page and how many of them to keep.
"""

from .render import (
    MAX_PDF_PAGES,
    MIN_RENDER_SIDE,
    PdfPageLimitExceeded,
    RenderedPage,
    extract_page_text,
    iter_pages,
    page_count,
    page_size,
    render_page,
)

__all__ = [
    "MAX_PDF_PAGES",
    "MIN_RENDER_SIDE",
    "PdfPageLimitExceeded",
    "RenderedPage",
    "extract_page_text",
    "iter_pages",
    "page_count",
    "page_size",
    "render_page",
]
