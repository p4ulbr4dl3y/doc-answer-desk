"""`OcrEngine` over PP-OCRv6 and PP-DocLayoutV3.

The engine knows nothing about paddle. It rasterises pages through `ocrrag-lib-pdf`,
asks a `LayoutAnalyzer` for regions, a `LineRecognizer` for line text and a `TableParser`
for table markup, then clamps what comes back into the page rectangle. A layout model is
optional: without one the engine keeps the old line-only behaviour, one block per line.
"""

from __future__ import annotations

import hashlib
import logging
from collections.abc import Sequence
from dataclasses import dataclass
from functools import partial
from typing import Final, Protocol, runtime_checkable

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
from ocrrag_core.types import BlockType
from ocrrag_lib_office import extract_office_document, is_office_or_text
from ocrrag_lib_pdf import PreprocessReport, RenderedPage, iter_pages, preprocess_png_bytes
from ocrrag_lib_uocr_format import parse_tables
from PIL import Image
from pydantic import BaseModel, ValidationError

from .confidence import confidence_attrs
from .layout import (
    _by_position,
    _join_lines,
    _line_confidence,
    _owners,
    _page,
    _runs,
    _table_covers,
    _union_bbox,
)
from .raster import _bbox, _clamp01, _crop, _open_image
from .settings import PaddleSettings

log = logging.getLogger(__name__)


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
    protocol_version = "ocr@2"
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

    async def setup(self, config: BaseModel, deps: PluginDeps) -> None:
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
        if is_office_or_text(raw.media_type):
            return extract_office_document(raw)
        settings = self._require_settings()
        recognizer = self._require_recognizer()
        sha = raw.content_hash or hashlib.sha256(raw.data).hexdigest()
        rendered = iter_pages(
            raw.data,
            media_type=raw.media_type,
            dpi=settings.dpi,
            max_side=settings.max_side,
            adaptive_dpi_enabled=settings.adaptive_dpi,
        )
        ordered = self._layout is not None and settings.layout
        attrs = {"ocr": self.name, "size": settings.size, "dpi": str(settings.dpi)}
        if ordered:
            attrs["layout"] = settings.layout_model
        if self._tables is not None and settings.tables:
            attrs["tables"] = settings.table_structure_model or "SLANet"
        prep_report = PreprocessReport()
        pages: list[Page] = []
        while True:
            page = await anyio.to_thread.run_sync(lambda: next(rendered, None))
            if page is None:
                break
            if settings.preprocess:
                png, pw, ph, rep = await anyio.to_thread.run_sync(preprocess_png_bytes, page.png)
                prep_report.merge(rep)
                page = RenderedPage(index=page.index, png=png, width=pw, height=ph)
            # One detection pass per page serves both modes: layout assigns the lines it
            # recognises, line mode emits them as they are. Cropping each region and
            # re-running the detector there lost every line the layout model missed.
            lines = await recognizer.recognize(page.png)
            attrs.update(confidence_attrs(lines, page.index))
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
            media_type=raw.media_type,
            pages=tuple(pages),
            attrs=attrs | prep_report.to_attrs(),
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
                # The engine declares `tables=True`, so the markup is parsed here, not
                # left for the pipeline: a consumer must never see `<table>` in the IR.
                tables = parse_tables(html) if html else ()
                if html and tables and _table_covers(html, region_lines):
                    blocks.append(
                        Block(
                            id=block_id,
                            type="table",
                            text=html,
                            bbox=boxes[owner],
                            confidence=_clamp01(region.confidence),
                            tables=tables,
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


def _as_settings(config: BaseModel) -> PaddleSettings:
    if isinstance(config, PaddleSettings):
        return config
    try:
        return PaddleSettings.model_validate(config.model_dump())
    except ValidationError as exc:
        raise ConfigError(f"paddle OCR settings are invalid: {exc}") from exc
