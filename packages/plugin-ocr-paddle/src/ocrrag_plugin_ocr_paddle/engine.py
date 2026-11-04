"""`OcrEngine` over PP-OCRv6: detected lines become blocks with pixel geometry.

The engine knows nothing about paddle. It rasterises pages through `ocrrag-lib-pdf`,
asks a `LineRecognizer` for lines, and clamps what comes back into the page rectangle:
a detector that reports a box one pixel outside the image must not fail conformance.
"""

from __future__ import annotations

import hashlib
import logging
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Protocol, runtime_checkable

import anyio
from ocrrag_core import (
    BBox,
    Block,
    Capabilities,
    ConfigError,
    Document,
    OcrFailed,
    Page,
    RawDoc,
)
from ocrrag_core.ports import PluginDeps
from ocrrag_lib_pdf import RenderedPage, iter_pages
from pydantic import BaseModel, ValidationError

from .settings import PaddleSettings

log = logging.getLogger(__name__)

COORD_DIGITS = 2


@dataclass(frozen=True)
class Line:
    """One detected text line: text, pixel box `(x0, y0, x1, y1)` and CTC confidence."""

    text: str
    bbox: tuple[float, float, float, float]
    confidence: float = 1.0


@runtime_checkable
class LineRecognizer(Protocol):
    """What the engine needs from an OCR backend. Async because inference blocks."""

    async def recognize(self, png: bytes) -> Sequence[Line]: ...

    async def aclose(self) -> None: ...


class PaddleOcr:
    """PP-OCRv6 on CPU: per-line text and geometry, no layout or table model."""

    name = "paddle"
    protocol_version = "ocr@2"
    settings_model = PaddleSettings
    capabilities = Capabilities(
        languages=("ru", "en"),
        bbox=True,
        tables=False,
        layout=False,
        needs_gpu=False,
        max_batch=1,
    )

    def __init__(self, recognizer: LineRecognizer | None = None) -> None:
        self._recognizer = recognizer
        self._owns_recognizer = False
        self._settings: PaddleSettings | None = None

    async def setup(self, config: BaseModel, deps: PluginDeps) -> None:
        """Store settings and load the pipeline, unless a test injected a recogniser."""
        del deps  # the OCR stage depends on no other stage
        self._settings = _as_settings(config)
        if self._recognizer is not None:
            return
        from .backend import build_recognizer

        try:
            self._recognizer = await anyio.to_thread.run_sync(build_recognizer, self._settings)
            self._owns_recognizer = True
        except BaseException:
            await self.aclose()
            raise

    async def to_document(self, raw: RawDoc) -> Document:
        settings = self._require_settings()
        recognizer = self._require_recognizer()
        sha = raw.content_hash or hashlib.sha256(raw.data).hexdigest()
        rendered = iter_pages(
            raw.data,
            media_type=raw.media_type,
            dpi=settings.dpi,
            max_side=settings.max_side,
        )
        pages: list[Page] = []
        while True:
            page = await anyio.to_thread.run_sync(lambda: next(rendered, None))
            if page is None:
                break
            lines = await recognizer.recognize(page.png)
            pages.append(_page(sha, page, lines))
        if not pages:
            raise OcrFailed(f"no pages rendered from {raw.uri}")
        return Document(
            id=sha[:16],
            source=raw.uri,
            content_hash=sha,
            pages=tuple(pages),
            attrs={"ocr": self.name, "size": settings.size, "dpi": str(settings.dpi)},
        )

    async def aclose(self) -> None:
        recognizer, self._recognizer = self._recognizer, None
        if recognizer is not None and self._owns_recognizer:
            await recognizer.aclose()
        self._owns_recognizer = False
        self._settings = None

    # --- internals ---------------------------------------------------------

    def _require_settings(self) -> PaddleSettings:
        if self._settings is None:
            raise ConfigError(f"{self.name}: setup() was not called")
        return self._settings

    def _require_recognizer(self) -> LineRecognizer:
        if self._recognizer is None:
            raise ConfigError(f"{self.name}: no recognizer — setup() was not called")
        return self._recognizer


def _page(sha: str, rendered: RenderedPage, lines: Sequence[Line]) -> Page:
    blocks: list[Block] = []
    for position, line in enumerate(lines):
        text = line.text.strip()
        if not text:
            continue  # the detector saw a line but rec had nothing to add
        bbox = _bbox(line.bbox, width=rendered.width, height=rendered.height)
        blocks.append(
            Block(
                id=f"{sha[:8]}-p{rendered.index}-b{position}",
                type="text",
                text=text,
                bbox=bbox,
                confidence=min(max(line.confidence, 0.0), 1.0),
            )
        )
    return Page(
        index=rendered.index,
        width=rendered.width,
        height=rendered.height,
        blocks=tuple(blocks),
    )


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


def _as_settings(config: BaseModel) -> PaddleSettings:
    if isinstance(config, PaddleSettings):
        return config
    try:
        return PaddleSettings.model_validate(config.model_dump())
    except ValidationError as exc:
        raise ConfigError(f"paddle OCR settings are invalid: {exc}") from exc
