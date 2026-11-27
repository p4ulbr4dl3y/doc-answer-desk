"""Bounded completeness heuristics; suspicious visual evidence is not proof of text."""

from __future__ import annotations

import itertools
import math
from typing import Final

import pypdfium2.raw as pdfium_c
from ocrrag_core import Document, OcrFailed
from ocrrag_lib_storage import open_image
from PIL import Image, ImageChops, ImageDraw, ImageFilter

from .render import _check_page_limit, _engine, _open_pdf

# A pixel darker than this is a stroke candidate; the plate subtraction below removes fills.
INK_LUMINANCE: Final[int] = 160
SAMPLE_SIDE: Final[int] = 256
MIN_INK_PIXELS: Final[int] = 32


def pdf_raster_fractions(data: bytes) -> tuple[float, ...]:
    """Union root image/Form bounds in page units, without decoding embedded images.

    Root forms are treated as opaque potentially raster content. Nested object bounds
    alone would be wrong without composing parent transforms, so don't guess them.
    """
    fractions: list[float] = []
    with _engine():
        document = _open_pdf(data)
        try:
            _check_page_limit(len(document))
            for index in range(len(document)):
                page = document[index]
                try:
                    width, height = page.get_size()
                    rectangles = []
                    for position, obj in enumerate(page.get_objects(max_depth=1)):
                        if position >= 4096 or len(rectangles) >= 512:
                            rectangles = [(0.0, 0.0, width, height)]
                            break
                        if pdfium_c.FPDFPageObj_GetType(obj) not in (
                            pdfium_c.FPDF_PAGEOBJ_IMAGE,
                            pdfium_c.FPDF_PAGEOBJ_FORM,
                        ):
                            continue
                        x0, y0, x1, y1 = obj.get_bounds()
                        if not all(math.isfinite(v) for v in (x0, y0, x1, y1)):
                            raise OcrFailed("PDF object has invalid geometry")
                        rectangles.append(
                            (
                                max(0.0, min(x0, x1)),
                                max(0.0, min(y0, y1)),
                                min(width, max(x0, x1)),
                                min(height, max(y0, y1)),
                            )
                        )
                    area = _union_area([r for r in rectangles if r[2] > r[0] and r[3] > r[1]])
                    fractions.append(
                        min(1.0, area / (width * height)) if width * height > 0 else 1.0
                    )
                finally:
                    page.close()
        finally:
            document.close()
    return tuple(fractions)


def _union_area(rects: list[tuple[float, float, float, float]]) -> float:
    """Exact rectangle union using a sweep over x coordinates."""
    edges = sorted({x for r in rects for x in (r[0], r[2])})
    area = 0.0
    for left, right in itertools.pairwise(edges):
        intervals = sorted((r[1], r[3]) for r in rects if r[0] < right and r[2] > left)
        height, end = 0.0, -math.inf
        for low, high in intervals:
            height += max(0.0, high - max(low, end))
            end = max(end, high)
        area += (right - left) * height
    return area


def _stroke_foreground(gray: Image.Image) -> list[bool]:
    """Foreground strokes only: text, not a coloured plate, a photo shadow or a dark theme.

    A single luminance cut calls a saturated header (green at ~148), a scan shadow or a
    whole dark background "ink", so a page whose text was read correctly still looked
    uncovered. Eroding then dilating the cut keeps only regions thick enough to be a fill,
    and subtracting those leaves the thin strokes a reader would call text.
    """
    dark = Image.frombytes(
        "L", gray.size, bytes(255 if value < INK_LUMINANCE else 0 for value in gray.tobytes())
    )
    plates = dark.filter(ImageFilter.MinFilter(3)).filter(ImageFilter.MaxFilter(3))
    return [value > 0 for value in ImageChops.subtract(dark, plates).tobytes()]


def raster_coverage_reason(
    data: bytes,
    doc: Document,
    max_uncovered: float = 0.35,
    *,
    min_ink_pixels: int = MIN_INK_PIXELS,
) -> str:
    """Check sampled foreground coverage, mapping candidate coordinates to image units.

    An empty return value means no *detected* problem, not verified completeness. Both the
    share of strokes a candidate may leave uncovered and the amount of ink needed before
    the sample says anything are caller parameters, so the decision is visible where it is
    used and in a plugin's spec rather than in this body.
    """
    with open_image(data) as source:
        source.thumbnail((SAMPLE_SIDE, SAMPLE_SIDE))
        gray = source.convert("L")
    ink = _stroke_foreground(gray)
    count = sum(ink)
    if count < min_ink_pixels:
        return ""
    if len(doc.pages) != 1:
        return "coverage_unavailable"
    page = doc.pages[0]
    if page.width <= 0 or page.height <= 0:
        return "coverage_unavailable"
    mask = Image.new("1", gray.size)
    draw = ImageDraw.Draw(mask)
    width, height = gray.size
    boxes = 0
    for block in page.blocks:
        box = block.bbox
        if box is None or not (block.text.strip() or block.tables or block.type == "figure"):
            continue
        coords = (box.x0, box.y0, box.x1, box.y1)
        if not all(math.isfinite(v) for v in coords) or box.width <= 0 or box.height <= 0:
            continue
        x0 = max(0, math.floor(box.x0 * width / page.width) - 1)
        y0 = max(0, math.floor(box.y0 * height / page.height) - 1)
        x1 = min(width - 1, math.ceil(box.x1 * width / page.width) + 1)
        y1 = min(height - 1, math.ceil(box.y1 * height / page.height) + 1)
        if x1 >= x0 and y1 >= y0:
            draw.rectangle((x0, y0, x1, y1), fill=1)
            boxes += 1
    if not boxes:
        return "coverage_unavailable"
    covered = list(mask.get_flattened_data())
    missing = sum(foreground and not hit for foreground, hit in zip(ink, covered, strict=True))
    return "uncovered_foreground" if missing / count > max_uncovered else ""
