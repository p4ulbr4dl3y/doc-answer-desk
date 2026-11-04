"""Rasterising a document for a viewer or an OCR engine.

Pages are produced lazily: a 300-page PDF must not become 3 GB of PNGs in RAM. The
module knows nothing about pipelines, ports or HTTP; callers decide what to do with a
page and how many of them to keep.
"""

from .render import RenderedPage, iter_pages, page_count, render_page

__all__ = ["RenderedPage", "iter_pages", "page_count", "render_page"]
