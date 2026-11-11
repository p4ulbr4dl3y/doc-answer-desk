"""Completeness heuristics use real rasters and PDF geometry, no models."""

import io

import pytest
from ocrrag_core import BBox, Block, Document, OcrFailed, Page
from ocrrag_lib_pdf import pdf_raster_fractions, raster_coverage_reason
from ocrrag_lib_pdf.completeness import _union_area
from PIL import Image, ImageDraw


def page_image():
    image = Image.new("RGB", (200, 300), "white")
    draw = ImageDraw.Draw(image)
    draw.rectangle((20, 20, 180, 40), fill="black")
    draw.rectangle((20, 180, 180, 220), fill="black")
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
