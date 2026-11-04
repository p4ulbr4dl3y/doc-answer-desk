"""Raster geometry: decode, crop and clamp the boxes an OCR backend returns."""

from __future__ import annotations

import io

from ocrrag_core import BBox, OcrFailed
from PIL import Image

COORD_DIGITS = 2


def _open_image(png: bytes) -> Image.Image:
    try:
        return Image.open(io.BytesIO(png)).convert("RGB")
    except Exception as exc:
        raise OcrFailed(f"cannot decode rasterised page: {exc}") from exc


def _crop(
    image: Image.Image,
    box: tuple[float, float, float, float],
    *,
    padding: int,
) -> bytes | None:
    """Crop a region with padding, clamped to the raster. `None` for an empty box."""
    x0, x1 = sorted((box[0], box[2]))
    y0, y1 = sorted((box[1], box[3]))
    left = max(0, int(x0) - padding)
    top = max(0, int(y0) - padding)
    right = min(image.width, int(x1) + padding)
    bottom = min(image.height, int(y1) + padding)
    if right <= left or bottom <= top:
        return None
    crop = image.crop((left, top, right, bottom))
    buffer = io.BytesIO()
    crop.save(buffer, format="PNG")
    return buffer.getvalue()


def _bbox(
    box: tuple[float, float, float, float],
    *,
    width: int,
    height: int,
) -> BBox | None:
    """Pixel box -> clamped BBox. Inverted coordinates are normalised, not rejected."""
    if width <= 0 or height <= 0:
        return None
    x0, x1 = sorted((box[0], box[2]))
    y0, y1 = sorted((box[1], box[3]))
    return BBox(
        x0=_clamp(x0, width),
        y0=_clamp(y0, height),
        x1=_clamp(x1, width),
        y1=_clamp(y1, height),
    )


def _clamp(value: float, side: int) -> float:
    return round(min(max(value, 0.0), float(side)), COORD_DIGITS)


def _clamp01(value: float) -> float:
    return min(max(value, 0.0), 1.0)
