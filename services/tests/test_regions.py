"""Where a region's blocks land on the page, and what a crop refuses to read.

The numbers are the point: three frames meet in one place (the engine's, the page's raster,
the page's own units), and a wrong scale puts a person's new text under the wrong sentence.
"""

from __future__ import annotations

import io

import pytest
from ocrrag_core import BBox, Block, ConfigError, Page
from ocrrag_services.regions import (
    MIN_REGION_SIDE,
    crop_raster,
    page_rect,
    place_blocks,
    raster_box,
)
from PIL import Image


def test_a_page_box_becomes_the_raster_box_before_it_is_cut() -> None:
    """The bug this exists for: a 667-unit page rendered at 2000px, cropped with page units.

    Without the scale the crop is a sliver of the top-left corner, and the engine's answer
    lands somewhere the person never asked about.
    """
    page_box = (100.0, 200.0, 300.0, 400.0)

    box = raster_box(page_box, page_size=(667, 445), raster=(2000, 1334))

    assert box[0] == pytest.approx(100 * 2000 / 667)
    assert box[1] == pytest.approx(200 * 1334 / 445)
    assert box[2] == pytest.approx(300 * 2000 / 667)
    assert box[3] == pytest.approx(400 * 1334 / 445)


def test_the_answer_names_the_rectangle_in_page_units() -> None:
    page_size, raster = (667, 445), (2000, 1334)
    wanted = (100.0, 200.0, 300.0, 400.0)

    back = page_rect(
        raster_box(wanted, page_size=page_size, raster=raster), page_size=page_size, raster=raster
    )

    assert back == pytest.approx(wanted)


def test_a_page_without_a_size_is_refused_rather_than_divided_by_it() -> None:
    with pytest.raises(ConfigError):
        raster_box((0.0, 0.0, 10.0, 10.0), page_size=(0, 0), raster=(100, 100))


def _png(width: int, height: int) -> bytes:
    buffer = io.BytesIO()
    Image.new("RGB", (width, height), "white").save(buffer, format="PNG")
    return buffer.getvalue()


def test_a_crop_keeps_the_rectangle_it_cut() -> None:
    png, box = crop_raster(_png(400, 300), (100.0, 50.0, 300.0, 250.0))
    image = Image.open(io.BytesIO(png))

    assert image.size == (200, 200)
    assert box == (100.0, 50.0, 300.0, 250.0)


def test_an_overshooting_drag_is_clipped_not_refused() -> None:
    """A hand that goes past the edge of the scan asked for a region, not for an error."""
    png, box = crop_raster(_png(400, 300), (-20.0, -10.0, 460.0, 340.0))

    assert box == (0.0, 0.0, 400.0, 300.0)
    assert Image.open(io.BytesIO(png)).size == (400, 300)


def test_a_smudge_is_not_read() -> None:
    with pytest.raises(ConfigError, match="выделите область покрупнее"):
        crop_raster(_png(400, 300), (10.0, 10.0, 10.0 + MIN_REGION_SIDE - 1, 200.0))


def test_an_inverted_rectangle_is_refused() -> None:
    with pytest.raises(ConfigError, match="is empty"):
        crop_raster(_png(400, 300), (300.0, 50.0, 100.0, 250.0))


def _region(width: int, height: int, blocks: tuple[Block, ...]) -> Page:
    return Page(index=0, width=width, height=height, blocks=blocks)


def test_a_block_comes_back_at_the_place_it_was_cut_from() -> None:
    """The page frame, not the crop frame: a box at the crop's origin is not at the page's."""
    region = _region(
        500,
        400,
        (Block(id="a", type="text", text="подпись", bbox=BBox(x0=0, y0=0, x1=500, y1=400)),),
    )

    blocks = place_blocks(
        region,
        box=(100.0, 200.0, 350.0, 400.0),
        raster=(1000, 1200),
        page_size=(2000, 2400),
        prefix="doc-p3",
    )

    (block,) = blocks
    assert block.text == "подпись"
    assert block.id == "doc-p3-r0"
    # crop is 500 raster px wide inside a 1000px raster = half the page width (2000).
    assert block.bbox is not None
    assert block.bbox.x0 == pytest.approx(200.0)
    assert block.bbox.y0 == pytest.approx(400.0)
    assert block.bbox.x1 == pytest.approx(700.0)
    assert block.bbox.y1 == pytest.approx(800.0)


def test_a_downscaled_crop_is_read_from_the_size_the_engine_reported() -> None:
    """`max_side` may shrink a big crop; assuming the crop's size would shift every box."""
    region = _region(
        250,
        200,
        (Block(id="a", type="text", text="строка", bbox=BBox(x0=125, y0=0, x1=250, y1=200)),),
    )

    blocks = place_blocks(
        region,
        box=(0.0, 0.0, 500.0, 400.0),
        raster=(500, 400),
        page_size=(500, 400),
        prefix="doc-p0",
    )

    (block,) = blocks
    assert block.bbox is not None
    assert block.bbox.x0 == pytest.approx(250.0)
    assert block.bbox.x1 == pytest.approx(500.0)


def test_a_line_read_out_of_a_figure_is_body_text() -> None:
    """A `figure` block is dropped by the chunker: saving it would index nothing."""
    region = _region(
        100,
        100,
        (
            Block(id="a", type="figure", text="выручка 2025", bbox=BBox(x0=0, y0=0, x1=10, y1=5)),
            Block(id="b", type="header", text="Газпром", bbox=BBox(x0=0, y0=5, x1=10, y1=9)),
            Block(id="c", type="table", text="1 234", bbox=None),
            Block(id="d", type="text", text="   ", bbox=BBox(x0=0, y0=0, x1=10, y1=10)),
        ),
    )

    blocks = place_blocks(
        region, box=(0.0, 0.0, 100.0, 100.0), raster=(100, 100), page_size=(100, 100), prefix="p"
    )

    assert [(block.text, block.type) for block in blocks] == [
        ("выручка 2025", "text"),
        ("Газпром", "text"),
        ("1 234", "table"),
    ]
    assert blocks[2].bbox is None
