"""The raster limit: how big a picture this system is willing to decode (F-10).

A phone photograph is a few megapixels; a PNG that claims two hundred thousand by two
hundred thousand is forty-five bytes on disk and tens of gigabytes the moment it is
decoded. Pillow guards against that with a process-global threshold - and from half that
threshold it emits `DecompressionBombWarning`, a `UserWarning` about an attack, for files
this system is perfectly happy to serve. Neither the number nor the warning was ever this
repository's decision.

So the number is stated here, next to the other budgets on untrusted bytes
(`MAX_UPLOAD_BYTES`, `MAX_PAGE_CACHE_BYTES`), Pillow's own check is turned off once at
import, and `open_image` enforces the budget itself, with a typed error. One consequence
to be aware of: a host that wants a *tighter* limit sets it on the call, not on Pillow's
global, because that global is no longer consulted.
"""

from __future__ import annotations

import io
from typing import Final

from ocrrag_core import OcrFailed
from PIL import Image, ImageOps

# Pillow's own default is 178,956,970 (0.5 * 3 * 2**32 / 4). This is stricter, and it is
# still far above anything the pipeline renders: the longest side of a page raster is
# bounded separately (`MAX_PAGE_MAX_SIDE` here, `max_side` in `lib-pdf`), so a legitimate
# document never comes close.
MAX_IMAGE_PIXELS: Final[int] = 100_000_000

# `None` is Pillow's documented "no limit". Set once, at import: the budget is enforced by
# `open_image` instead, which answers with `ImageTooLarge` rather than a warning in the log
# and a threshold that moved between Pillow releases.
Image.MAX_IMAGE_PIXELS = None


class ImageTooLarge(OcrFailed):
    """A picture whose declared size is beyond the raster budget.

    Permanent, like every other refusal of one document's bytes: retrying the same file
    would cost the same memory and end the same way.
    """


def image_frames(data: bytes) -> int:
    """Number of pages/frames in an image (1 for PNG/JPEG/WEBP/BMP, >=1 for TIFF)."""
    try:
        with Image.open(io.BytesIO(data)) as opened:
            return getattr(opened, "n_frames", 1)
    except Exception as exc:
        raise OcrFailed(f"cannot decode image: {exc}") from exc


def open_image(
    data: bytes, *, frame: int = 0, mode: str = "RGB", max_pixels: int = MAX_IMAGE_PIXELS
) -> Image.Image:
    """Decode one picture, or refuse it with a typed error.

    The refusal happens on the header, before pixels are allocated: that is the whole point
    of the budget. A corrupt or truncated file is an `OcrFailed` naming the decoder's
    reason, which is what the call sites used to spell out one by one. `mode` is what the
    caller needs next - almost always `RGB`, because every consumer of a page raster
    compares colours, not palettes. `max_pixels` tightens the budget for one call; it
    cannot widen it past `MAX_IMAGE_PIXELS`.
    """
    budget = min(max_pixels, MAX_IMAGE_PIXELS)
    try:
        with Image.open(io.BytesIO(data)) as opened:
            n_frames = getattr(opened, "n_frames", 1)
            if frame < 0 or frame >= n_frames:
                raise IndexError(f"an image has no page {frame}")
            if frame > 0:
                opened.seek(frame)
            width, height = opened.size
            if width * height > budget:
                raise ImageTooLarge(
                    f"image is {width}x{height} = {width * height} pixels, the budget is {budget}"
                )
            # `load` is where the pixels are read, so a truncated file fails here rather
            # than in the header pass above.
            opened.load()
            transposed = ImageOps.exif_transpose(opened) if frame == 0 else opened.copy()
            if mode == "RGB" and (
                "A" in transposed.getbands()
                or (transposed.mode == "P" and "transparency" in transposed.info)
            ):
                rgba = transposed.convert("RGBA")
                white = Image.new("RGBA", rgba.size, (255, 255, 255, 255))
                return Image.alpha_composite(white, rgba).convert("RGB")
            return transposed.convert(mode)
    except (OcrFailed, IndexError):
        # The budget refusal is already the right type; what follows is a decoder's error.
        raise
    except Exception as exc:
        raise OcrFailed(f"cannot decode image: {exc}") from exc


__all__ = ["MAX_IMAGE_PIXELS", "ImageTooLarge", "image_frames", "open_image"]
