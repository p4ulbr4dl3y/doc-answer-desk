"""Test doubles and byte-builders for the paddle plugin. No paddle, no network."""

from __future__ import annotations

import io
from collections.abc import Sequence
from dataclasses import dataclass, field

from ocrrag_plugin_ocr_paddle import Line, Region
from PIL import Image

LINE_TEXT = "строка"
TABLE_HTML = "<table><tr><td>ячейка</td></tr></table>"


@dataclass
class FakeRecognizer:
    """Stands in for `PaddleRecognizer`; records every page it was handed."""

    reply: Sequence[Line] | None = None
    replies: Sequence[Sequence[Line]] | None = None
    error: Exception | None = None
    calls: list[bytes] = field(default_factory=list)
    closed: bool = False

    async def recognize(self, png: bytes) -> Sequence[Line]:
        self.calls.append(png)
        if self.error is not None:
            raise self.error
        if self.replies is not None:
            position = len(self.calls) - 1
            if position < len(self.replies):
                return self.replies[position]
        if self.reply is not None:
            return self.reply
        return [Line(text=LINE_TEXT, bbox=(10, 20, 100, 40))]

    async def aclose(self) -> None:
        self.closed = True


@dataclass
class FakeLayout:
    """Stands in for `PaddleLayout`: regions in the order the model would emit them."""

    regions: Sequence[Region] | None = None
    error: Exception | None = None
    calls: list[bytes] = field(default_factory=list)
    closed: bool = False

    async def analyze(self, png: bytes) -> Sequence[Region]:
        self.calls.append(png)
        if self.error is not None:
            raise self.error
        if self.regions is not None:
            return self.regions
        return [Region(kind="text", bbox=(10, 20, 100, 40))]

    async def aclose(self) -> None:
        self.closed = True


@dataclass
class FakeTableParser:
    """Stands in for `PaddleTableParser`: a crop in, table markup out."""

    reply: str | None = TABLE_HTML
    error: Exception | None = None
    calls: list[bytes] = field(default_factory=list)
    closed: bool = False

    async def parse(self, png: bytes) -> str | None:
        self.calls.append(png)
        if self.error is not None:
            raise self.error
        return self.reply

    async def aclose(self) -> None:
        self.closed = True


def pdf_bytes(pages: int = 2, size: tuple[int, int] = (595, 842)) -> bytes:
    """A real (tiny) PDF so the pypdfium2 path is exercised, not mocked."""
    images = [Image.new("RGB", size, "white") for _ in range(pages)]
    buffer = io.BytesIO()
    images[0].save(
        buffer,
        format="PDF",
        save_all=True,
        append_images=images[1:],
        resolution=72,
    )
    return buffer.getvalue()


def png_bytes(size: tuple[int, int] = (300, 400)) -> bytes:
    buffer = io.BytesIO()
    Image.new("RGB", size, "white").save(buffer, format="PNG")
    return buffer.getvalue()
