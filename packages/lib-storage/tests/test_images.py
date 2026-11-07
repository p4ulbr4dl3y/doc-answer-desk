"""The raster budget: a picture is refused on its header, not after it is allocated (F-10).

The bomb fixtures are hand-built headers - forty-five bytes that claim forty billion
pixels - because a real one would be gigabytes. That is the point of the control: the cost
of refusing is reading a size, so the test can afford to try the extreme case.
"""

from __future__ import annotations

import struct
import warnings
import zlib

import pytest
from ocrrag_core import OcrFailed
from ocrrag_lib_storage import MAX_IMAGE_PIXELS, ImageTooLarge, open_image
from PIL import Image

PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"


def _chunk(tag: bytes, payload: bytes = b"") -> bytes:
    return (
        struct.pack(">I", len(payload))
        + tag
        + payload
        + struct.pack(">I", zlib.crc32(tag + payload) & 0xFFFFFFFF)
    )


def _png(width: int, height: int, rgb: tuple[int, int, int] = (10, 20, 30)) -> bytes:
    """A real, decodable picture: every row carries its filter byte."""
    raw = b"".join(b"\x00" + bytes(rgb) * width for _ in range(height))
    return (
        PNG_SIGNATURE
        + _chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0))
        + _chunk(b"IDAT", zlib.compress(raw))
        + _chunk(b"IEND")
    )


def _header_only(width: int, height: int) -> bytes:
    """A lie about size with no pixels behind it: what a bomb costs to author."""
    return (
        PNG_SIGNATURE
        + _chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0))
        + _chunk(b"IEND")
    )


def test_a_picture_beyond_the_budget_is_refused_on_its_header() -> None:
    side = 200_000
    assert side * side > MAX_IMAGE_PIXELS

    with pytest.raises(ImageTooLarge) as refusal:
        open_image(_header_only(side, side))

    assert str(side) in str(refusal.value)
    assert str(MAX_IMAGE_PIXELS) in str(refusal.value)


def test_the_refusal_is_permanent_and_maps_to_422() -> None:
    """`OcrFailed` is a `PermanentError`, which the API answers 422: retrying the same
    bytes would cost the same memory and end the same way."""
    with pytest.raises(OcrFailed):
        open_image(_header_only(20_000, 20_000))


def test_a_small_picture_decodes_to_rgb() -> None:
    image = open_image(_png(2, 2, (10, 20, 30)))

    assert image.mode == "RGB"
    assert image.size == (2, 2)
    assert image.getpixel((1, 1)) == (10, 20, 30)


def test_a_caller_may_tighten_the_budget_but_not_widen_it() -> None:
    with pytest.raises(ImageTooLarge):
        open_image(_png(8, 8), max_pixels=9)

    # Wider than the repository's number is not a wider budget.
    assert open_image(_png(2, 2), max_pixels=MAX_IMAGE_PIXELS * 100).size == (2, 2)


def test_garbage_and_truncated_bytes_are_a_decode_error_not_a_bomb() -> None:
    with pytest.raises(OcrFailed) as garbage:
        open_image(b"not an image at all")
    assert not isinstance(garbage.value, ImageTooLarge)

    with pytest.raises(OcrFailed):
        open_image(_png(4, 4)[:40])


def test_an_accepted_picture_leaves_no_warning_behind() -> None:
    """Pillow warns about an «attack» from half its own threshold; this budget is the
    repository's, and a picture inside it must not put a scary line in the log."""
    with warnings.catch_warnings():
        warnings.simplefilter("error")
        assert open_image(_png(2, 2)).size == (2, 2)


def test_pillow_owns_no_threshold_in_this_process() -> None:
    """The mechanism the budget relies on: Pillow's global check is off, so the only
    verdict comes from `open_image`. A future call site that decodes through
    `Image.open` directly is unprotected - which is what this assertion points at."""
    assert Image.MAX_IMAGE_PIXELS is None
