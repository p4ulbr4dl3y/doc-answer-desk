"""Hybrid OCR engine: routes between digital PDF extraction, fast OCR and VLM OCR."""

from __future__ import annotations

import hashlib
import importlib.metadata
import logging
from typing import TYPE_CHECKING

from ocrrag_core import (
    BBox,
    Block,
    Capabilities,
    ConfigError,
    Document,
    Page,
    PermanentError,
    RawDoc,
)
from ocrrag_core.ports import PluginDeps
from ocrrag_lib_office import extract_office_document, is_office_or_text
from ocrrag_lib_pdf import (
    PreprocessReport,
    extract_digital_pdf_pages,
    normalize_pdf_text,
    preprocess_png_bytes,
    render_page,
)
from ocrrag_lib_uocr_format import attach_tables
from pydantic import BaseModel, ValidationError

from .router import has_healthy_word_spacing, should_route_to_vlm
from .settings import HybridSettings

if TYPE_CHECKING:
    from ocrrag_core.ports import OcrEngine

log = logging.getLogger(__name__)


class HybridOcr:
    """Production Hybrid OCR Router implementing `ocr@2`."""

    name = "hybrid"
    protocol_version = "ocr@2"
    settings_model = HybridSettings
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
        fast_engine: OcrEngine | None = None,
        vlm_engine: OcrEngine | None = None,
    ) -> None:
        self._fast_engine = fast_engine
        self._vlm_engine = vlm_engine
        self._settings: HybridSettings | None = None

    @property
    def fast_engine(self) -> OcrEngine | None:
        return self._fast_engine

    @property
    def vlm_engine(self) -> OcrEngine | None:
        return self._vlm_engine

    async def setup(self, config: BaseModel, deps: PluginDeps) -> None:
        """Validate settings and load sub-engines dynamically if not already injected."""
        if not isinstance(config, HybridSettings):
            try:
                self._settings = HybridSettings.model_validate(config.model_dump())
            except (ValidationError, TypeError) as exc:
                raise ConfigError(f"hybrid settings are invalid: {exc}") from exc
        else:
            self._settings = config

        fast_settings = dict(self._settings.fast_settings)
        vlm_settings = dict(self._settings.vlm_settings)

        entry_points = {ep.name: ep for ep in importlib.metadata.entry_points(group="ocrrag.ocr")}

        if self._fast_engine is None:
            ep = entry_points.get(self._settings.fast_engine_name)
            if ep is None:
                raise ConfigError(
                    f"configured fast OCR engine '{self._settings.fast_engine_name}' not found "
                    "in entry_points(group='ocrrag.ocr')"
                )
            cls = ep.load()
            self._fast_engine = cls()

        if self._fast_engine is not None and hasattr(self._fast_engine, "setup"):
            if hasattr(self._fast_engine, "settings_model") and self._fast_engine.settings_model:
                if (
                    self._settings.api_key
                    and "api_key" in self._fast_engine.settings_model.model_fields
                ):
                    fast_settings.setdefault("api_key", self._settings.api_key)
                fast_cfg = (
                    self._fast_engine.settings_model(**fast_settings)
                    if fast_settings
                    else self._fast_engine.settings_model()
                )
            else:
                fast_cfg = BaseModel()
            try:
                await self._fast_engine.setup(fast_cfg, deps)
            except ConfigError as exc:
                if self._settings.vlm_engine_name:
                    log.warning(
                        "fast engine '%s' setup failed (%s); falling back to VLM '%s' as primary",
                        self._settings.fast_engine_name,
                        exc,
                        self._settings.vlm_engine_name,
                    )
                    self._fast_engine = None
                else:
                    raise

        if self._settings.vlm_for_tables or self._fast_engine is None:
            if self._vlm_engine is None and self._settings.vlm_engine_name:
                ep = entry_points.get(self._settings.vlm_engine_name)
                if ep is not None:
                    cls = ep.load()
                    self._vlm_engine = cls()
                else:
                    log.warning(
                        "VLM engine '%s' not found; continuing without VLM table escalation",
                        self._settings.vlm_engine_name,
                    )
            if self._vlm_engine is not None and hasattr(self._vlm_engine, "setup"):
                if hasattr(self._vlm_engine, "settings_model") and self._vlm_engine.settings_model:
                    if (
                        self._settings.api_key
                        and "api_key" in self._vlm_engine.settings_model.model_fields
                    ):
                        vlm_settings.setdefault("api_key", self._settings.api_key)
                    vlm_cfg = (
                        self._vlm_engine.settings_model(**vlm_settings)
                        if vlm_settings
                        else self._vlm_engine.settings_model()
                    )
                else:
                    vlm_cfg = BaseModel()
                await self._vlm_engine.setup(vlm_cfg, deps)

    async def to_document(self, raw: RawDoc) -> Document:
        """Route raw document to native digital extraction, fast engine or VLM."""
        if is_office_or_text(raw.media_type):
            return extract_office_document(raw)

        if self._settings is None:
            raise ConfigError("hybrid OCR setup() was not called")

        sha = hashlib.sha256(raw.data).hexdigest()
        is_pdf = raw.media_type == "application/pdf" or raw.data[:5] == b"%PDF-"

        if is_pdf and self._settings.digital_extraction:
            try:
                digital_pages, raw_texts, annot_total = extract_digital_pdf_pages(raw.data, sha[:8])
            except PermanentError:
                raise
            except Exception:
                digital_pages, raw_texts, annot_total = [], [], 0

            count = len(digital_pages)
            if count > 0:
                healthy_flags = [
                    has_healthy_word_spacing(txt, self._settings.min_digital_chars)
                    for txt in raw_texts
                ]
                all_digital = all(healthy_flags)
                any_digital = any(healthy_flags)
                base_attrs: dict[str, str] = {"ocr": "digital"}
                if annot_total > 0:
                    base_attrs["dropped_annotations"] = str(annot_total)

                if all_digital:
                    pages: list[Page] = []
                    for idx, d_page in enumerate(digital_pages):
                        if d_page.blocks:
                            pages.append(d_page)
                        else:
                            clean_txt = normalize_pdf_text(raw_texts[idx])
                            fallback_blocks = (
                                (
                                    Block(
                                        id=f"{sha[:8]}-p{idx}-b0",
                                        type="text",
                                        text=clean_txt,
                                        bbox=BBox(
                                            x0=0.0,
                                            y0=0.0,
                                            x1=float(d_page.width),
                                            y1=float(d_page.height),
                                        ),
                                        confidence=1.0,
                                    ),
                                )
                                if clean_txt
                                else ()
                            )
                            pages.append(
                                Page(
                                    index=idx,
                                    width=d_page.width,
                                    height=d_page.height,
                                    blocks=fallback_blocks,
                                    ordered=True,
                                )
                            )
                    doc = Document(
                        id=f"{sha[:8]}-doc",
                        source=raw.uri,
                        content_hash=sha,
                        media_type=raw.media_type or "application/pdf",
                        pages=tuple(pages),
                        attrs=base_attrs,
                    )
                    return attach_tables(doc)

                if any_digital:
                    pages = []
                    prep_report = PreprocessReport()
                    for idx in range(count):
                        if healthy_flags[idx]:
                            d_page = digital_pages[idx]
                            if d_page.blocks:
                                pages.append(d_page)
                            else:
                                clean_txt = normalize_pdf_text(raw_texts[idx])
                                blocks_fb = (
                                    (
                                        Block(
                                            id=f"{sha[:8]}-p{idx}-b0",
                                            type="text",
                                            text=clean_txt,
                                            bbox=BBox(
                                                x0=0.0,
                                                y0=0.0,
                                                x1=float(d_page.width),
                                                y1=float(d_page.height),
                                            ),
                                            confidence=1.0,
                                        ),
                                    )
                                    if clean_txt
                                    else ()
                                )
                                pages.append(
                                    Page(
                                        index=idx,
                                        width=d_page.width,
                                        height=d_page.height,
                                        blocks=blocks_fb,
                                        ordered=True,
                                    )
                                )
                        else:
                            fallback_engine = (
                                self._fast_engine
                                if self._fast_engine is not None
                                else self._vlm_engine
                            )
                            if fallback_engine is None:
                                raise ConfigError("hybrid OCR engine is not available")
                            rendered = render_page(
                                raw.data,
                                media_type="application/pdf",
                                index=idx,
                                dpi=200,
                                max_side=2600,
                                adaptive_dpi_enabled=self._settings.adaptive_dpi,
                            )
                            png_bytes = rendered.png
                            if self._settings.preprocess_scans:
                                png_bytes, _, _, rep = preprocess_png_bytes(png_bytes)
                                prep_report.merge(rep)
                            page_raw = RawDoc(
                                uri=f"{raw.uri}#page={idx}",
                                data=png_bytes,
                                media_type="image/png",
                            )
                            p_doc = await fallback_engine.to_document(page_raw)
                            if (
                                fallback_engine is self._fast_engine
                                and self._settings.vlm_for_tables
                                and self._vlm_engine is not None
                                and should_route_to_vlm(p_doc)
                            ):
                                p_doc = await self._vlm_engine.to_document(page_raw)
                            p_blocks = [b for p in p_doc.pages for b in p.blocks]
                            pw = p_doc.pages[0].width if p_doc.pages else rendered.width
                            ph = p_doc.pages[0].height if p_doc.pages else rendered.height
                            ordered = p_doc.pages[0].ordered if p_doc.pages else False
                            pages.append(
                                Page(
                                    index=idx,
                                    width=pw,
                                    height=ph,
                                    blocks=tuple(p_blocks),
                                    ordered=ordered,
                                )
                            )
                    mixed_attrs = {"ocr": "hybrid"}
                    if annot_total > 0:
                        mixed_attrs["dropped_annotations"] = str(annot_total)
                    mixed_attrs.update(prep_report.to_attrs())
                    doc = Document(
                        id=f"{sha[:8]}-doc",
                        source=raw.uri,
                        content_hash=sha,
                        media_type=raw.media_type or "application/pdf",
                        pages=tuple(pages),
                        attrs=mixed_attrs,
                    )
                    doc = attach_tables(doc)
                    return _ensure_deterministic_blocks(doc, raw.uri, sha)

        fallback_engine = self._fast_engine if self._fast_engine is not None else self._vlm_engine
        if fallback_engine is None:
            raise ConfigError("hybrid OCR engine is not available")

        doc = await fallback_engine.to_document(raw)
        if (
            fallback_engine is self._fast_engine
            and self._settings.vlm_for_tables
            and self._vlm_engine is not None
            and should_route_to_vlm(doc)
        ):
            doc = await self._vlm_engine.to_document(raw)

        doc = attach_tables(doc)
        return _ensure_deterministic_blocks(doc, raw.uri, sha)

    async def aclose(self) -> None:
        """Close sub-engines cleanly."""
        if self._fast_engine is not None and hasattr(self._fast_engine, "aclose"):
            await self._fast_engine.aclose()
        if self._vlm_engine is not None and hasattr(self._vlm_engine, "aclose"):
            await self._vlm_engine.aclose()


def _ensure_deterministic_blocks(doc: Document, source_uri: str, sha: str) -> Document:
    seen_ids: set[str] = set()
    pages: list[Page] = []
    for p_idx, page in enumerate(doc.pages):
        blocks: list[Block] = []
        for b_idx, block in enumerate(page.blocks):
            b_id = block.id
            if not b_id or b_id in seen_ids:
                b_id = f"{sha[:8]}-p{p_idx}-b{b_idx}"
            seen_ids.add(b_id)
            blocks.append(
                Block(
                    id=b_id,
                    type=block.type,
                    text=block.text,
                    bbox=block.bbox,
                    confidence=block.confidence,
                    tables=block.tables,
                )
            )
        pages.append(
            Page(
                index=p_idx,
                width=page.width,
                height=page.height,
                blocks=tuple(blocks),
                ordered=page.ordered,
            )
        )
    return Document(
        id=f"{sha[:8]}-doc",
        source=source_uri,
        content_hash=sha,
        media_type=doc.media_type,
        title=doc.title,
        title_source=doc.title_source,
        pages=tuple(pages),
        attrs=dict(doc.attrs),
    )
