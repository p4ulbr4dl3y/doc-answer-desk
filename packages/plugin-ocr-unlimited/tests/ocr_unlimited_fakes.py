"""Test doubles and byte-builders for the unlimited-OCR plugin. No network, no GPU."""

from __future__ import annotations

import io
from collections.abc import Sequence
from dataclasses import dataclass, field

from ocrrag_plugin_ocr_unlimited.client import ParseResult
from PIL import Image

BLOCK_TEXT = "страница {n}"
PAGE_TEXT = "<PAGE><BLOCK>text[10, 20, 900, 300]<FORK>" + BLOCK_TEXT


@dataclass
class Call:
    images: list[bytes]
    gundam: bool
    max_tokens: int
    no_repeat_ngram_size: int = 24
    no_repeat_ngram_window: int = 1024


@dataclass
class FakeClient:
    """Stands in for `ParseClient`; records what the engine asked for."""

    finish_reason: str = "stop"
    reply: str | None = None
    calls: list[Call] = field(default_factory=list)
    closed: bool = False

    async def parse(
        self,
        images: Sequence[bytes],
        *,
        gundam: bool,
        max_tokens: int,
        no_repeat_ngram_size: int = 24,
        no_repeat_ngram_window: int = 1024,
    ) -> ParseResult:
        self.calls.append(
            Call(
                images=list(images),
                gundam=gundam,
                max_tokens=max_tokens,
                no_repeat_ngram_size=no_repeat_ngram_size,
                no_repeat_ngram_window=no_repeat_ngram_window,
            )
        )
        text = self.reply
        if text is None:
            text = "".join(PAGE_TEXT.format(n=index) for index in range(len(images)))
        return ParseResult(text=text, finish_reason=self.finish_reason)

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
