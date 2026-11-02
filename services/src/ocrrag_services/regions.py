"""Reading one rectangle of a page: the crop, and where its blocks belong.

A region is recognised as if it were a page of its own — the OCR port takes a raster, so a
crop is a document whose single page is small. The engine therefore answers in the crop's
frame, with no idea that the crop was cut out of something larger. Everything in this module
is about the two frames: which rectangle of the raster was sent, and where the answer goes on
the page it came from.

Nothing here writes: a recognized region is text a person has not accepted yet, and the page
is still saved through the one write path (`PUT …/layout`).
"""

from __future__ import annotations

import io
from typing import Final

from ocrrag_core import BBox, Block, ConfigError, Page
from PIL import Image

# A rectangle this small on a 200 dpi scan is a smudge, not a line: the model would answer
# with a guess, and a guess that costs a model call is worse than «выделите побольше».
MIN_REGION_SIDE: Final = 16

# What a region may come back as. Everything else becomes `text`, because the chunker drops
# boilerplate types: a line a person asked to read and then saved would be indexed as nothing
# — the exact trap this button exists to avoid. `caption` and `footnote` stay themselves:
# they are body text with a position, not noise.
_REGION_TYPES: Final = frozenset(
    {"text", "title", "table", "caption", "footnote", "formula", "other"}
)

Region = tuple[float, float, float, float]


def raster_box(box: Region, *, page_size: tuple[float, float], raster: tuple[int, int]) -> Region:
    """The same rectangle in pixels of the rendered raster.

    A page is stored in its own units (points of the scan, `Page.width` x `Page.height`) and
    rasterised at whatever size the renderer produced. A box from `/pages` is in the first
    frame; `PIL` crops in the second. Skipping this step crops a different rectangle than the
    one a person drew, and the difference is invisible until the answer lands in the wrong
    place.
    """
    if page_size[0] <= 0 or page_size[1] <= 0:
        raise ConfigError("page has no size to crop")
    sx = raster[0] / page_size[0]
    sy = raster[1] / page_size[1]
    return (box[0] * sx, box[1] * sy, box[2] * sx, box[3] * sy)


def page_rect(box: Region, *, page_size: tuple[float, float], raster: tuple[int, int]) -> Region:
    """The inverse of `raster_box`: a rectangle in the raster back in the page's units."""
    if raster[0] <= 0 or raster[1] <= 0:
        raise ConfigError("page has no size to crop")
    sx = page_size[0] / raster[0]
    sy = page_size[1] / raster[1]
    return (box[0] * sx, box[1] * sy, box[2] * sx, box[3] * sy)


def crop_raster(png: bytes, box: Region) -> tuple[bytes, Region]:
    """Cut `box` out of `png`, clipping it to the image; return the PNG and the box used.

    Clipping rather than refusing: a drag can overshoot by a few pixels, and refusing that
    would teach a person to aim instead of to read. A rectangle that clips down to a smudge
    is refused, because there is nothing there to recognise.
    """
    if box[0] >= box[2] or box[1] >= box[3]:
        raise ConfigError(f"region {box!r} is empty: x0 < x1 and y0 < y1 are required")
    image = Image.open(io.BytesIO(png)).convert("RGB")
    width, height = image.size
    clipped = (
        min(max(box[0], 0.0), float(width)),
        min(max(box[1], 0.0), float(height)),
        min(max(box[2], 0.0), float(width)),
        min(max(box[3], 0.0), float(height)),
    )
    if clipped[2] - clipped[0] < MIN_REGION_SIDE or clipped[3] - clipped[1] < MIN_REGION_SIDE:
        raise ConfigError(
            f"region {box!r} is smaller than {MIN_REGION_SIDE}px: выделите область покрупнее"
        )
    crop = image.crop(
        (
            round(clipped[0]),
            round(clipped[1]),
            round(clipped[2]),
            round(clipped[3]),
        )
    )
    buffer = io.BytesIO()
    crop.save(buffer, format="PNG")
    return buffer.getvalue(), clipped


def place_blocks(
    region: Page,
    *,
    box: Region,
    raster: tuple[int, int],
    page_size: tuple[int, int],
    prefix: str,
) -> tuple[Block, ...]:
    """Move the region's blocks from the crop's frame onto the page they were cut from.

    Three frames meet here: the engine's (whatever the crop was rasterised to), the page's
    raster, and the page's own units — the ones `/pages` reports and `PUT …/layout` expects.
    The engine's frame is read from the page it returned, never assumed: a large crop is
    downscaled to `max_side`, and a constant would silently shift every box.
    """
    box_w, box_h = box[2] - box[0], box[3] - box[1]
    if region.width <= 0 or region.height <= 0:
        raise ConfigError("OCR returned a region with no size")
    to_raster_x = box_w / region.width
    to_raster_y = box_h / region.height
    to_page_x = page_size[0] / raster[0] if raster[0] else 1.0
    to_page_y = page_size[1] / raster[1] if raster[1] else 1.0

    out: list[Block] = []
    for position, block in enumerate(region.blocks):
        text = block.text.strip()
        if not text:
            continue
        bbox: BBox | None = None
        if block.bbox is not None:
            bbox = BBox(
                x0=(box[0] + block.bbox.x0 * to_raster_x) * to_page_x,
                y0=(box[1] + block.bbox.y0 * to_raster_y) * to_page_y,
                x1=(box[0] + block.bbox.x1 * to_raster_x) * to_page_x,
                y1=(box[1] + block.bbox.y1 * to_raster_y) * to_page_y,
            )
        out.append(
            Block(
                id=f"{prefix}-r{position}",
                type=block.type if block.type in _REGION_TYPES else "text",
                text=text,
                bbox=bbox,
            )
        )
    return tuple(out)
