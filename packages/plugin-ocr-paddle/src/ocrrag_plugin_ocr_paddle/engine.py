"""`OcrEngine` over PP-OCRv6 and PP-DocLayoutV3.

The engine knows nothing about paddle. It rasterises pages through `ocrrag-lib-pdf`,
asks a `LayoutAnalyzer` for regions, a `LineRecognizer` for line text and a `TableParser`
for table markup, then clamps what comes back into the page rectangle. A layout model is
optional: without one the engine keeps the old line-only behaviour, one block per line.
"""

from __future__ import annotations

import hashlib
import io
import logging
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from functools import partial
from typing import Any, Final, Protocol, runtime_checkable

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
from ocrrag_core.types import BlockType
from ocrrag_lib_pdf import RenderedPage, iter_pages
from PIL import Image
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


@dataclass(frozen=True)
class Region:
    """One layout region: the model's class, pixel box and position in reading order."""

    kind: str
    bbox: tuple[float, float, float, float]
    confidence: float = 1.0
    order: int = 0


@runtime_checkable
class LineRecognizer(Protocol):
    """What the engine needs from an OCR backend. Async because inference blocks."""

    async def recognize(self, png: bytes) -> Sequence[Line]: ...

    async def aclose(self) -> None: ...


@runtime_checkable
class LayoutAnalyzer(Protocol):
    """Regions in reading order. The engine never sees a polygon or a model tensor."""

    async def analyze(self, png: bytes) -> Sequence[Region]: ...

    async def aclose(self) -> None: ...


@runtime_checkable
class TableParser(Protocol):
    """A table crop in, `<table>` markup out; `None` when the crop is not a table."""

    async def parse(self, png: bytes) -> str | None: ...

    async def aclose(self) -> None: ...


# PP-DocLayoutV3's 25 labels mapped onto the closed IR vocabulary. The same class can
# mean different things in different domains; a seal is a figure, a formula number is
# not body text, and `reference` is a bibliography paragraph.
TO_BLOCK_TYPE: Final[dict[str, BlockType]] = {
    "abstract": "text",
    "algorithm": "other",
    "aside_text": "text",
    "chart": "figure",
    "content": "text",
    "display_formula": "formula",
    "doc_title": "title",
    "figure_title": "caption",
    "footer": "footer",
    "footer_image": "figure",
    "footnote": "footnote",
    "formula_number": "formula",
    "header": "header",
    "header_image": "figure",
    "image": "figure",
    "inline_formula": "formula",
    "number": "page_number",
    "paragraph_title": "title",
    "reference": "text",
    "reference_content": "text",
    "seal": "figure",
    "table": "table",
    "text": "text",
    "vertical_text": "text",
    "vision_footnote": "footnote",
}
# Types whose text the recogniser can read. Figures and formulas carry geometry only.
TEXT_TYPES: Final[frozenset[BlockType]] = frozenset(
    {"text", "title", "caption", "footnote", "header", "footer", "page_number", "list", "other"}
)


class PaddleOcr:
    """PP-OCRv6 on CPU with optional PP-DocLayoutV3 layout and SLANet tables."""

    name = "paddle"
    protocol_version = "ocr@1"
    settings_model = PaddleSettings
    capabilities = Capabilities(
        languages=("ru", "en"),
        bbox=True,
        tables=True,
        layout=True,
        needs_gpu=False,
        max_batch=1,
    )

    def __init__(
        self,
        recognizer: LineRecognizer | None = None,
        layout: LayoutAnalyzer | None = None,
        tables: TableParser | None = None,
    ) -> None:
        self._recognizer = recognizer
        self._layout = layout
        self._tables = tables
        self._owns_recognizer = False
        self._owns_layout = False
        self._owns_tables = False
        self._settings: PaddleSettings | None = None

    async def setup(self, config: BaseModel, deps: Mapping[str, Any]) -> None:
        """Store settings and load the backends, unless tests injected their doubles."""
        del deps  # the OCR stage depends on no other stage
        self._settings = _as_settings(config)
        if self._recognizer is not None:
            return
        from .backend import build_layout, build_recognizer, build_table_parser

        try:
            self._recognizer = await anyio.to_thread.run_sync(build_recognizer, self._settings)
            self._owns_recognizer = True
            if self._settings.layout:
                try:
                    self._layout = await anyio.to_thread.run_sync(build_layout, self._settings)
                    self._owns_layout = True
                except ConfigError as exc:
                    # Structure is an upgrade, not a prerequisite: a missing layout model
                    # must leave the line-mode engine working.
                    log.warning("layout disabled, reading lines only: %s", exc)
            if self._settings.tables and self._layout is not None:
                try:
                    self._tables = await anyio.to_thread.run_sync(
                        build_table_parser, self._settings
                    )
                    self._owns_tables = True
                except ConfigError as exc:
                    log.warning("tables disabled, table regions will be read as text: %s", exc)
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
        ordered = self._layout is not None and settings.layout
        attrs = {"ocr": self.name, "size": settings.size, "dpi": str(settings.dpi)}
        if ordered:
            attrs["layout"] = settings.layout_model
        if self._tables is not None and settings.tables:
            attrs["tables"] = settings.table_structure_model or "SLANet"
        pages: list[Page] = []
        while True:
            page = await anyio.to_thread.run_sync(lambda: next(rendered, None))
            if page is None:
                break
            if ordered:
                layout_page = await self._with_layout(sha, page)
                if layout_page is not None and layout_page.blocks:
                    pages.append(layout_page)
                    continue
            lines = await recognizer.recognize(page.png)
            pages.append(_page(sha, page, lines))
        if not pages:
            raise OcrFailed(f"no pages rendered from {raw.uri}")
        return Document(
            id=sha[:16],
            source=raw.uri,
            content_hash=sha,
            pages=tuple(pages),
            attrs=attrs,
        )

    async def aclose(self) -> None:
        tables, self._tables = self._tables, None
        if tables is not None and self._owns_tables:
            await tables.aclose()
        self._owns_tables = False

        layout, self._layout = self._layout, None
        if layout is not None and self._owns_layout:
            await layout.aclose()
        self._owns_layout = False

        recognizer, self._recognizer = self._recognizer, None
        if recognizer is not None and self._owns_recognizer:
            await recognizer.aclose()
        self._owns_recognizer = False
        self._settings = None

    # --- internals ---------------------------------------------------------

    async def _with_layout(self, sha: str, rendered: RenderedPage) -> Page | None:
        """Build a typed, ordered page; `None` hands the page back to line mode."""
        layout = self._layout
        if layout is None:
            return None
        settings = self._require_settings()
        try:
            regions = await layout.analyze(rendered.png)
        except OcrFailed as exc:
            log.warning("layout failed on page %s, falling back to lines: %s", rendered.index, exc)
            return None
        if not regions:
            log.warning("layout found no regions on page %s, falling back to lines", rendered.index)
            return None

        recognizer = self._require_recognizer()
        image = await anyio.to_thread.run_sync(_open_image, rendered.png)
        blocks: list[Block] = []
        for position, region in enumerate(sorted(regions, key=lambda item: item.order)):
            if region.confidence < settings.layout_score_threshold:
                continue
            block_type = TO_BLOCK_TYPE.get(region.kind, "text")
            bbox = _bbox(region.bbox, width=rendered.width, height=rendered.height)
            if bbox is None or bbox.width <= 0 or bbox.height <= 0:
                continue
            crop = await anyio.to_thread.run_sync(
                partial(_crop, image, region.bbox, padding=settings.layout_padding)
            )
            if crop is None:
                continue
            block = await self._block(
                sha,
                rendered,
                position,
                block_type,
                bbox,
                region.confidence,
                crop,
                recognizer,
            )
            if block is not None:
                blocks.append(block)
        return Page(
            index=rendered.index,
            width=rendered.width,
            height=rendered.height,
            blocks=tuple(blocks),
            ordered=True,
        )

    async def _block(
        self,
        sha: str,
        rendered: RenderedPage,
        position: int,
        block_type: BlockType,
        bbox: BBox,
        region_confidence: float,
        crop: bytes,
        recognizer: LineRecognizer,
    ) -> Block | None:
        block_id = f"{sha[:8]}-p{rendered.index}-b{position}"
        if block_type == "table" and self._tables is not None:
            try:
                html = await self._tables.parse(crop)
            except OcrFailed as exc:
                log.warning("table failed on page %s block %s: %s", rendered.index, block_id, exc)
                html = None
            if html:
                return Block(
                    id=block_id,
                    type="table",
                    text=html,
                    bbox=bbox,
                    confidence=_clamp01(region_confidence),
                )
            # A table the structure model could not parse is still text: read it line by
            # line rather than drop the region.

        if block_type in TEXT_TYPES or block_type == "table":
            lines = await recognizer.recognize(crop)
            text = _join_lines(lines)
            if not text:
                return None
            return Block(
                id=block_id,
                type=block_type,
                text=text,
                bbox=bbox,
                confidence=_line_confidence(lines, fallback=region_confidence),
            )

        # Figures and formulas keep geometry so a chunker can avoid cutting through them;
        # their pixels are not text and a text recogniser would only hallucinate.
        return Block(
            id=block_id,
            type=block_type,
            text="",
            bbox=bbox,
            confidence=_clamp01(region_confidence),
        )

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
                confidence=_clamp01(line.confidence),
            )
        )
    return Page(
        index=rendered.index,
        width=rendered.width,
        height=rendered.height,
        blocks=tuple(blocks),
    )


def _join_lines(lines: Sequence[Line]) -> str:
    """One paragraph from the lines of a region, in vertical then horizontal order.

    A line ending in a hyphen continues the word when the next line starts lowercase:
    Russian typesetting breaks `кото-` / `рый` and keeping the hyphen would index a word
    that does not exist.
    """
    ordered = sorted(lines, key=lambda line: (line.bbox[1], line.bbox[0]))
    parts: list[str] = []
    for line in ordered:
        text = line.text.strip()
        if not text:
            continue
        if parts and parts[-1].endswith("-") and text[0].islower():
            parts[-1] = parts[-1][:-1] + text
        else:
            parts.append(text)
    return "\n".join(parts)


def _line_confidence(lines: Sequence[Line], *, fallback: float) -> float:
    scores = [line.confidence for line in lines if line.text.strip()]
    if not scores:
        return _clamp01(fallback)
    return _clamp01(sum(scores) / len(scores))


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


def _as_settings(config: BaseModel) -> PaddleSettings:
    if isinstance(config, PaddleSettings):
        return config
    try:
        return PaddleSettings.model_validate(config.model_dump())
    except ValidationError as exc:
        raise ConfigError(f"paddle OCR settings are invalid: {exc}") from exc
