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
import math
import re
from collections import Counter
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from difflib import SequenceMatcher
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
    parse_tables,
)
from ocrrag_core.types import BlockType
from ocrrag_lib_pdf import RenderedPage, iter_pages
from PIL import Image
from pydantic import BaseModel, ValidationError

from .settings import PaddleSettings

log = logging.getLogger(__name__)

COORD_DIGITS = 2
WORD_RE = re.compile(r"\w+", re.UNICODE)
# Word-order agreement a table's markup must reach with the lines the detector read. Real
# tables score 0.91-0.99: rows are read the same way by both. A whole page of prose that
# the layout model labels a table scores 0.46-0.78 - same words, different order.
TABLE_ORDER: Final = 0.85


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
            # One detection pass per page serves both modes: layout assigns the lines it
            # recognises, line mode emits them as they are. Cropping each region and
            # re-running the detector there lost every line the layout model missed.
            lines = await recognizer.recognize(page.png)
            if ordered:
                layout_page = await self._with_layout(sha, page, lines)
                if layout_page is not None and layout_page.blocks:
                    pages.append(layout_page)
                    continue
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

    async def _with_layout(
        self,
        sha: str,
        rendered: RenderedPage,
        lines: Sequence[Line],
    ) -> Page | None:
        """Build a typed page; `None` hands the page back to line mode.

        The layout model supplies the regions and their classes, not the text and not the
        order: each detected line is owned by the region whose box contains its centre, and
        blocks follow detection order, merging only consecutive lines of the same region.
        Region order rearranged forms and two-column signature blocks; detection order is
        the order line mode already emits and the order a reader of the page sees.
        Lines inside a table region are replaced by the table markup when the structure
        model can read it, and kept as text when it cannot.
        """
        layout = self._layout
        if layout is None:
            return None
        settings = self._require_settings()
        try:
            regions = await layout.analyze(rendered.png)
        except OcrFailed as exc:
            log.warning("layout failed on page %s, falling back to lines: %s", rendered.index, exc)
            return None

        # Confidence gates the label, not the text: a weak region would otherwise take
        # real lines down with it. Weak regions fall through as plain text below.
        kept: list[Region] = []
        boxes: list[BBox] = []
        for region in sorted(regions, key=lambda item: item.order):
            bbox = _bbox(region.bbox, width=rendered.width, height=rendered.height)
            if bbox is None or bbox.width <= 0 or bbox.height <= 0:
                continue
            kept.append(region)
            boxes.append(bbox)
        if not kept:
            log.warning("layout found no regions on page %s, falling back to lines", rendered.index)
            return None

        owners = _owners(boxes, lines)
        owned: dict[int, int] = {}
        for owner in owners:
            if owner is not None:
                owned[owner] = owned.get(owner, 0) + 1
        image: Image.Image | None = None
        blocks: list[Block] = []
        for position, run in enumerate(_runs(owners)):
            region_lines = [lines[index] for index in run]
            block_id = f"{sha[:8]}-p{rendered.index}-b{position}"
            owner = owners[run[0]]
            if owner is None:
                text = _join_lines(region_lines)
                if not text:
                    continue
                blocks.append(
                    Block(
                        id=block_id,
                        type="text",
                        text=text,
                        bbox=_union_bbox(
                            region_lines, width=rendered.width, height=rendered.height
                        ),
                        confidence=_line_confidence(region_lines, fallback=1.0),
                    )
                )
                continue

            region = kept[owner]
            block_type: BlockType = TO_BLOCK_TYPE.get(region.kind, "text")
            if region.confidence < settings.layout_score_threshold:
                block_type = "text"
            # Only a whole table at once: splitting a table across runs would parse the
            # same crop twice and emit the markup twice.
            whole_table = owned.get(owner, 0) == len(run)
            if block_type == "table" and self._tables is not None and whole_table:
                if image is None:
                    image = await anyio.to_thread.run_sync(_open_image, rendered.png)
                crop = await anyio.to_thread.run_sync(
                    partial(_crop, image, region.bbox, padding=settings.layout_padding)
                )
                html = None
                if crop is not None:
                    try:
                        html = await self._tables.parse(crop)
                    except OcrFailed as exc:
                        log.warning(
                            "table failed on page %s block %s: %s", rendered.index, block_id, exc
                        )
                if html and _table_covers(html, region_lines):
                    blocks.append(
                        Block(
                            id=block_id,
                            type="table",
                            text=html,
                            bbox=boxes[owner],
                            confidence=_clamp01(region.confidence),
                        )
                    )
                    continue
                # A table the structure model could not parse, or parsed partially, is
                # still text: the lines of this run are the fallback, not a reason to
                # drop what the page detector read.

            text = _join_lines(region_lines)
            if block_type == "formula":
                # A formula is not Cyrillic print: the recogniser would invent words.
                text = ""
            if not text and block_type not in ("figure", "formula"):
                continue
            blocks.append(
                Block(
                    id=block_id,
                    type=block_type,
                    text=text,
                    bbox=boxes[owner],
                    confidence=_line_confidence(region_lines, fallback=region.confidence),
                )
            )

        # A figure or a formula the detector found no text in still has geometry a chunker
        # must not cut through, so it is emitted where it sits on the page.
        extra = 0
        for index, region in enumerate(kept):
            kind = TO_BLOCK_TYPE.get(region.kind, "text")
            if index in owned or kind not in ("figure", "formula"):
                continue
            blocks.insert(
                _by_position(blocks, boxes[index]),
                Block(
                    id=f"{sha[:8]}-p{rendered.index}-g{extra}",
                    type=kind,
                    text="",
                    bbox=boxes[index],
                    confidence=_clamp01(region.confidence),
                ),
            )
            extra += 1
        return Page(
            index=rendered.index,
            width=rendered.width,
            height=rendered.height,
            blocks=tuple(blocks),
            ordered=True,
        )

    def _require_settings(self) -> PaddleSettings:
        if self._settings is None:
            raise ConfigError(f"{self.name}: setup() was not called")
        return self._settings

    def _require_recognizer(self) -> LineRecognizer:
        if self._recognizer is None:
            raise ConfigError(f"{self.name}: no recognizer — setup() was not called")
        return self._recognizer


def _owners(boxes: Sequence[BBox], lines: Sequence[Line]) -> list[int | None]:
    """The region each line's centre falls in, or `None` when no region contains it.

    Smallest containing box wins, so a field drawn inside a paragraph does not donate its
    text to the paragraph. A line the layout model missed stays unowned instead of being
    pulled into a neighbour: it keeps its place in the page and its plain `text` type.
    """
    owners: list[int | None] = []
    for line in lines:
        candidate: int | None = None
        candidate_area = math.inf
        for index, box in enumerate(boxes):
            if not _contains(box, line.bbox):
                continue
            area = box.width * box.height
            if area < candidate_area:
                candidate, candidate_area = index, area
        owners.append(candidate)
    return owners


def _contains(box: BBox, line: tuple[float, float, float, float]) -> bool:
    x0, y0, x1, y1 = line
    centre_x, centre_y = (x0 + x1) / 2, (y0 + y1) / 2
    return box.x0 <= centre_x <= box.x1 and box.y0 <= centre_y <= box.y1


def _runs(owners: Sequence[int | None]) -> list[list[int]]:
    """Consecutive lines with the same owner, in detection order.

    Detection order is already a reading order and it is the one callers see in line mode;
    regrouping by region instead reorders forms and two-column signature blocks.
    """
    runs: list[list[int]] = []
    for index, owner in enumerate(owners):
        if runs and owners[runs[-1][0]] == owner:
            runs[-1].append(index)
        else:
            runs.append([index])
    return runs


def _table_covers(html: str, lines: Sequence[Line]) -> bool:
    """Whether the table markup carries the text the page detector read for the region.

    Cell detection runs on the region crop, and it fails in three ways that all cost text:
    it drops rows the page-wide detector saw (a 1600-character form became 1400), it
    duplicates cells, and it reorders them. Structure is only worth having when it does not
    cost text, so the markup must carry the same words in the same order as the lines;
    anything else falls back to the lines with `type="table"`.

    A region the layout model calls a table but that is really a page of prose fails on all
    three counts, which is the point: markup is structure for a table, not a way to shuffle
    a page.
    """
    markup = " ".join(table.text() for table in parse_tables(html))
    if not markup:
        return False
    known = _words(markup)
    seen = _words(_join_lines(lines))
    if not seen:
        return False
    tolerance = max(1, len(seen) // 50)
    counts_known, counts_seen = Counter(known), Counter(seen)
    if sum((counts_seen - counts_known).values()) > tolerance:
        return False  # rows the page detector read are missing from the markup
    if sum((counts_known - counts_seen).values()) > tolerance:
        return False  # cells duplicated by the crop parser
    return _similarity(seen, known) >= TABLE_ORDER


def _words(text: str) -> list[str]:
    """Words and numbers only: `« 14 »`, `14.` and `14` must not read as different."""
    return WORD_RE.findall(text.casefold())


def _similarity(seen: Sequence[str], known: Sequence[str]) -> float:
    """How much of the two word sequences matches, in order (difflib ratio)."""
    return SequenceMatcher(None, seen, known, autojunk=False).ratio()


def _by_position(blocks: Sequence[Block], box: BBox) -> int:
    """Where a block with no text belongs among blocks already in reading order."""
    for index, block in enumerate(blocks):
        if block.bbox is not None and block.bbox.y0 > box.y0:
            return index
    return len(blocks)


def _union_bbox(lines: Sequence[Line], *, width: int, height: int) -> BBox | None:
    boxes = [_bbox(line.bbox, width=width, height=height) for line in lines]
    boxes = [box for box in boxes if box is not None]
    if not boxes:
        return None
    return BBox(
        x0=min(box.x0 for box in boxes),
        y0=min(box.y0 for box in boxes),
        x1=max(box.x1 for box in boxes),
        y1=max(box.y1 for box in boxes),
    )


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
    """One paragraph from the lines of a block, in detection order.

    The detector already emits lines top to bottom and left to right; re-sorting them
    breaks rows of digit cells, whose boxes differ by a few pixels vertically.

    A line ending in a hyphen continues the word when the next line starts lowercase:
    Russian typesetting breaks `кото-` / `рый` and keeping the hyphen would index a word
    that does not exist.
    """
    parts: list[str] = []
    for line in lines:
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
