"""Completeness heuristics use real rasters and PDF geometry, no models."""

import io

import pytest
from ocrrag_core import BBox, Block, Document, OcrFailed, Page
from ocrrag_lib_pdf import pdf_raster_fractions, raster_coverage_reason
from ocrrag_lib_pdf.completeness import _union_area
from PIL import Image, ImageDraw


def page_image():
    # Thin strokes, as text rasterizes at coverage-check scale: a solid block reads as a plate.
    image = Image.new("RGB", (200, 300), "white")
    draw = ImageDraw.Draw(image)
    for y in (20, 30, 180, 190):
        draw.rectangle((20, y, 180, y + 1), fill="black")
    buffer = io.BytesIO()
    image.save(buffer, format="PNG")
    return buffer.getvalue()


def document(boxes):
    return Document(
        id="d",
        source="scan",
        content_hash="h",
        pages=(
            Page(
                index=0,
                width=200,
                height=300,
                blocks=tuple(
                    Block(id=str(i), text="recognized", bbox=box) for i, box in enumerate(boxes)
                ),
            ),
        ),
    )


def test_coverage_detects_missing_lower_region_despite_confident_heading():
    doc = document([BBox(x0=20, y0=20, x1=180, y1=40)])
    assert raster_coverage_reason(page_image(), doc) == "uncovered_foreground"


def test_coverage_accepts_both_regions_and_scales_coordinate_frame():
    doc = document([BBox(x0=20, y0=20, x1=180, y1=40), BBox(x0=20, y0=180, x1=180, y1=220)])
    assert raster_coverage_reason(page_image(), doc) == ""
    page = doc.pages[0]
    scaled = page.model_copy(
        update={
            "width": 400,
            "height": 600,
            "blocks": tuple(
                b.model_copy(
                    update={
                        "bbox": BBox(
                            x0=b.bbox.x0 * 2, y0=b.bbox.y0 * 2, x1=b.bbox.x1 * 2, y1=b.bbox.y1 * 2
                        )
                    }
                )
                for b in page.blocks
            ),
        }
    )
    assert raster_coverage_reason(page_image(), doc.model_copy(update={"pages": (scaled,)})) == ""


def test_missing_geometry_is_not_evidence_of_completeness():
    assert raster_coverage_reason(page_image(), document([None])) == "coverage_unavailable"


def test_white_page_has_no_foreground_evidence():
    output = io.BytesIO()
    Image.new("RGB", (100, 100), "white").save(output, format="PNG")
    assert raster_coverage_reason(output.getvalue(), document([])) == ""


def test_overlapping_rectangles_are_not_double_counted():
    assert _union_area([(0, 0, 10, 10), (5, 0, 15, 10)]) == 150
    assert _union_area([]) == 0


def test_real_raster_pdf_is_detected():
    output = io.BytesIO()
    Image.new("RGB", (200, 300), "white").save(output, format="PDF")
    assert pdf_raster_fractions(output.getvalue()) == pytest.approx((1.0,))


def test_invalid_pdf_fails_explicitly():
    with pytest.raises(OcrFailed):
        pdf_raster_fractions(b"broken")


BODY_LINES = (180, 200, 220, 240)


def title_page(cover_body: bool = False):
    """A saturated title plate with thin strokes on it, plus four body lines below."""
    image = Image.new("RGB", (200, 300), "white")
    draw = ImageDraw.Draw(image)
    draw.rectangle((0, 0, 200, 60), fill=(119, 168, 120))  # lime plate, luminance ~148
    draw.rectangle((20, 20, 180, 21), fill="black")
    draw.rectangle((20, 40, 180, 41), fill="black")
    for y in BODY_LINES:
        draw.rectangle((20, y, 180, y + 1), fill="black")
    buffer = io.BytesIO()
    image.save(buffer, format="PNG")
    boxes = [BBox(x0=20, y0=20, x1=180, y1=22), BBox(x0=20, y0=40, x1=180, y1=42)]
    if cover_body:
        boxes += [BBox(x0=20, y0=y, x1=180, y1=y + 2) for y in BODY_LINES]
    return buffer.getvalue(), document(boxes)


def test_coloured_title_plate_is_not_uncovered_foreground():
    data, doc = title_page(cover_body=True)
    assert raster_coverage_reason(data, doc) == ""


def test_body_lines_under_a_coloured_plate_are_still_evidence():
    data, doc = title_page()
    assert raster_coverage_reason(data, doc) == "uncovered_foreground"


def test_smooth_shadow_without_strokes_is_not_evidence():
    image = Image.new("RGB", (200, 300), "white")
    draw = ImageDraw.Draw(image)
    for y in range(60):  # a soft photo shadow, all of it below the luminance cut
        draw.line((0, y, 200, y), fill=(155 - y // 4,) * 3)
    buffer = io.BytesIO()
    image.save(buffer, format="PNG")
    assert raster_coverage_reason(buffer.getvalue(), document([])) == ""


def test_ink_needed_to_judge_is_a_parameter() -> None:
    # A few strokes are evidence at the shipped limit; asking for more means no judgement.
    doc = document([BBox(x0=20, y0=20, x1=180, y1=40)])
    assert raster_coverage_reason(page_image(), doc) == "uncovered_foreground"
    assert raster_coverage_reason(page_image(), doc, min_ink_pixels=10_000) == ""
