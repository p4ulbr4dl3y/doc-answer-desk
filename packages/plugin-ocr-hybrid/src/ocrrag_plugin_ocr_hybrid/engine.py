"""Hybrid OCR engine: routes between digital PDF extraction, fast OCR and VLM OCR."""

from __future__ import annotations

import hashlib
import importlib.metadata
import logging
from asyncio import to_thread
from typing import TYPE_CHECKING

from ocrrag_core import (
    BBox,
    Block,
    Capabilities,
    ConfigError,
    DeadlineExceeded,
    Document,
    OcrFailed,
    Page,
    PermanentError,
    RawDoc,
    TransientError,
)
from ocrrag_core.ports import PluginDeps
from ocrrag_lib_office import extract_office_document, is_office_or_text
from ocrrag_lib_pdf import (
    extract_digital_pdf_pages,
    normalize_pdf_text,
    page_count,
    pdf_raster_fractions,
    raster_coverage_reason,
    render_page,
)
from ocrrag_lib_uocr_format import attach_tables
from pydantic import BaseModel, ValidationError

from .router import (
    VlmRoute,
    candidate_failures,
    digital_page_defect,
    quality_reasons,
    spacing_defect,
    vlm_routes,
)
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

        if self._settings.vlm_engine_name or self._vlm_engine is not None:
            if self._vlm_engine is None and self._settings.vlm_engine_name:
                ep = entry_points.get(self._settings.vlm_engine_name)
                if ep is not None:
                    cls = ep.load()
                    self._vlm_engine = cls()
                else:
                    log.warning(
                        "VLM engine '%s' not found; continuing without VLM escalation",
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
        # A thorough reading exists only when there is a cheaper one to skip (ADR-0094):
        # with the VLM as the only engine every reading already is the thorough one.
        self.capabilities = type(self).capabilities.model_copy(
            update={"thorough": self._fast_engine is not None and self._vlm_engine is not None}
        )

    async def to_document(self, raw: RawDoc) -> Document:
        """Route raw document to native digital extraction, fast engine or VLM."""
        if is_office_or_text(raw.media_type):
            return extract_office_document(raw)

        if self._settings is None:
            raise ConfigError("hybrid OCR setup() was not called")

        sha = hashlib.sha256(raw.data).hexdigest()
        is_pdf = raw.media_type == "application/pdf" or raw.data[:5] == b"%PDF-"

        if is_pdf:
            return await self._paged_document(raw, sha, is_pdf=True)
        if (
            raw.media_type.startswith("image/")
            and await to_thread(page_count, raw.data, raw.media_type) > 1
        ):
            return await self._paged_document(raw, sha, is_pdf=False)

        doc, decision = await self._recognize(raw)
        if decision:
            doc = doc.model_copy(update={"attrs": {**doc.attrs, **decision}})
        return _ensure_deterministic_blocks(attach_tables(doc), raw.uri, sha)

    async def _recognize(self, raw: RawDoc) -> tuple[Document, dict[str, str]]:
        """Recognize one page, retaining the original candidate on failed escalation."""
        settings = self._settings
        if settings is None:
            raise ConfigError("hybrid OCR setup() was not called")
        primary = self._fast_engine or self._vlm_engine
        if primary is None:
            raise ConfigError("hybrid OCR engine is not available")
        if raw.effort == "thorough" and self._vlm_engine is not None:
            return await self._thorough(raw, self._vlm_engine, settings)
        primary_error = ""
        try:
            doc = await primary.to_document(raw)
        except (PermanentError, TransientError, DeadlineExceeded) as exc:
            if primary is not self._fast_engine or self._vlm_engine is None:
                raise
            primary_error = type(exc).__name__
            doc = Document(
                id="", source=raw.uri, content_hash=hashlib.sha256(raw.data).hexdigest(), pages=()
            )
        diagnostics: dict[str, str] = {}
        if primary_error:
            diagnostics["hybrid.primary.error"] = primary_error
        reasons = list(quality_reasons(doc, settings))
        coverage = await _coverage(raw, doc, settings)
        if coverage:
            reasons.append(coverage)
        if primary_error:
            reasons.append("primary_engine_error")
        if len(doc.pages) != 1:
            reasons.append("unexpected_page_count")
        routes: tuple[VlmRoute, ...] = ()
        if primary is self._fast_engine and settings.vlm_for_tables:
            routes = vlm_routes(doc, settings)
            for route in routes:
                log.info("hybrid: page %d needs the VLM (%s)", route.page_index, route.reason)
            if routes:
                reasons.append("complex_layout")
        if not reasons:
            return doc, {
                **diagnostics,
                "hybrid.route": "fast" if primary is self._fast_engine else "vlm",
                "hybrid.status": "accepted",
            }
        decision = {
            **{
                key.replace("ocr.confidence.", "hybrid.primary.confidence.", 1): value
                for key, value in doc.attrs.items()
                if key.startswith("ocr.confidence.")
            },
            **diagnostics,
            "hybrid.reasons": ",".join(reasons),
            "hybrid.route": "fast" if primary is self._fast_engine else "vlm",
            "hybrid.status": "needs_review",
        }
        if routes:
            decision["hybrid.layout_reason"] = ",".join(dict.fromkeys(r.reason for r in routes))
        if primary is not self._fast_engine or self._vlm_engine is None:
            decision["hybrid.validation"] = (
                "vlm_unavailable" if primary is self._fast_engine else "invalid_primary"
            )
            return doc, decision
        try:
            candidate = await self._vlm_engine.to_document(raw)
        except (PermanentError, TransientError, DeadlineExceeded) as exc:
            # No exception message or document content in diagnostics.
            decision["hybrid.validation"] = "vlm_error:" + type(exc).__name__
            return doc, decision
        candidate = attach_tables(candidate)
        failures = list(candidate_failures(doc, candidate, settings))
        coverage = await _coverage(raw, candidate, settings)
        if coverage:
            failures.append(coverage)
        if failures:
            decision["hybrid.validation"] = ",".join(failures)
            return doc, decision
        decision.update({"hybrid.route": "vlm", "hybrid.status": "accepted"})
        return candidate, decision

    async def _thorough(
        self, raw: RawDoc, vlm: OcrEngine, settings: HybridSettings
    ) -> tuple[Document, dict[str, str]]:
        """Read one page with the VLM because a person asked, not because a signal fired.

        The router's doubts are skipped, the reading's own checks are not: an empty or
        incomplete answer is still `needs_review`, and an engine error is the caller's.
        """
        doc = attach_tables(await vlm.to_document(raw))
        failures = list(quality_reasons(doc, settings))
        coverage = await _coverage(raw, doc, settings)
        if coverage:
            failures.append(coverage)
        if len(doc.pages) != 1:
            failures.append("unexpected_page_count")
        decision = {"hybrid.route": "vlm", "hybrid.reasons": "requested"}
        if failures:
            return doc, {
                **decision,
                "hybrid.status": "needs_review",
                "hybrid.validation": ",".join(failures),
            }
        return doc, {**decision, "hybrid.status": "accepted"}

    async def _paged_document(self, raw: RawDoc, sha: str, *, is_pdf: bool) -> Document:
        settings = self._settings
        if settings is None:
            raise ConfigError("hybrid OCR setup() was not called")
        digital_pages: list[Page] = []
        texts: list[str] = []
        annotations = 0
        digital_enabled = is_pdf and settings.digital_extraction
        if digital_enabled:
            digital_pages, texts, annotations = await to_thread(
                extract_digital_pdf_pages, raw.data, sha[:8]
            )
            count = len(digital_pages)
        else:
            count = await to_thread(page_count, raw.data, raw.media_type)
        if count == 0:
            raise OcrFailed("document contains no pages")
        raster_fractions = (
            await to_thread(pdf_raster_fractions, raw.data)
            if digital_enabled and settings.check_completeness
            else ()
        )
        pages: list[Page] = []
        attrs: dict[str, str] = {}
        routes: list[str] = []
        for index in range(count):
            prefix = f"hybrid.page.{index}."
            large_raster = bool(
                raster_fractions and raster_fractions[index] >= settings.min_raster_area_fraction
            )
            spacing_reject = (
                spacing_defect(texts[index], settings)
                if digital_enabled and not large_raster
                else None
            )
            natively_readable = digital_enabled and not large_raster and spacing_reject is None
            defect = (
                digital_page_defect(digital_pages[index], texts[index], settings)
                if natively_readable
                else None
            )
            if natively_readable and defect is None:
                page = digital_pages[index]
                if not page.blocks:
                    page = page.model_copy(
                        update={
                            "blocks": (
                                Block(
                                    id=f"{sha[:8]}-p{index}-b0",
                                    text=normalize_pdf_text(texts[index]),
                                    bbox=BBox(x0=0, y0=0, x1=page.width, y1=page.height),
                                ),
                            )
                        }
                    )
                routes.append("digital")
                attrs[prefix + "route"] = "digital"
                attrs[prefix + "status"] = "accepted"
            else:
                rendered = await to_thread(
                    render_page,
                    raw.data,
                    media_type=raw.media_type,
                    index=index,
                    dpi=200,
                    max_side=2600,
                    adaptive_dpi_enabled=settings.adaptive_dpi,
                    adaptive_dpi_compact_pt=settings.adaptive_dpi_compact_pt,
                    adaptive_dpi_full_pt=settings.adaptive_dpi_full_pt,
                )
                png = rendered.png
                page_raw = RawDoc(
                    uri=f"{raw.uri}#page={index}",
                    data=png,
                    media_type="image/png",
                    effort=raw.effort,
                )
                recognized, decision = await self._recognize(page_raw)
                if large_raster:
                    attrs[prefix + "native_bypass_rejected"] = "large_raster_or_form"
                elif spacing_reject is not None:
                    # The layer was there but its text was not something a reader wrote.
                    attrs[prefix + "native_bypass_rejected"] = spacing_reject
                elif defect is not None:
                    # The text layer was healthy but its layout was not: a rotated page or
                    # a grouping loss. Read the page instead of trusting the geometry.
                    attrs[prefix + "native_bypass_rejected"] = defect
                route = decision.get("hybrid.route", "fast" if self._fast_engine else "vlm")
                routes.append(route)
                for key, value in recognized.attrs.items():
                    if key.startswith("ocr.confidence.page.0."):
                        attrs[
                            key.replace(
                                "ocr.confidence.page.0.", f"ocr.confidence.page.{index}.", 1
                            )
                        ] = value
                attrs[prefix + "route"] = route
                attrs[prefix + "status"] = decision.get("hybrid.status", "accepted")
                for key, value in decision.items():
                    attrs[prefix + key.removeprefix("hybrid.")] = value
                first = recognized.pages[0] if recognized.pages else None
                page = Page(
                    index=index,
                    width=first.width if first else rendered.width,
                    height=first.height if first else rendered.height,
                    blocks=tuple(b for p in recognized.pages for b in p.blocks),
                    ordered=first.ordered if first else False,
                )
            pages.append(page.model_copy(update={"index": index}))
        attrs["ocr"] = "digital" if routes and all(r == "digital" for r in routes) else "hybrid"
        attrs["hybrid.status"] = (
            "needs_review" if any(v == "needs_review" for v in attrs.values()) else "accepted"
        )
        if annotations:
            attrs["dropped_annotations"] = str(annotations)
        doc = Document(
            id=f"{sha[:8]}-doc",
            source=raw.uri,
            content_hash=sha,
            media_type=raw.media_type or "application/pdf",
            pages=tuple(pages),
            attrs=attrs,
        )
        return _ensure_deterministic_blocks(attach_tables(doc), raw.uri, sha)

    async def aclose(self) -> None:
        """Close sub-engines cleanly."""
        if self._fast_engine is not None and hasattr(self._fast_engine, "aclose"):
            await self._fast_engine.aclose()
        if self._vlm_engine is not None and hasattr(self._vlm_engine, "aclose"):
            await self._vlm_engine.aclose()


async def _coverage(raw: RawDoc, doc: Document, settings: HybridSettings) -> str:
    """Coverage verdict for one reading, with the spec's limits deciding it."""
    if not settings.check_completeness:
        return ""
    return await to_thread(
        raster_coverage_reason,
        raw.data,
        doc,
        max_uncovered=settings.max_uncovered_ink_fraction,
        min_ink_pixels=settings.min_coverage_ink_pixels,
    )


def _ensure_deterministic_blocks(doc: Document, source_uri: str, sha: str) -> Document:
    seen_ids: set[str] = set()
    pages: list[Page] = []
    for p_idx, page in enumerate(doc.pages):
        blocks: list[Block] = []
        for b_idx, block in enumerate(page.blocks):
            b_id = block.id
            if not b_id or b_id in seen_ids:
                base_id = f"{sha[:8]}-p{p_idx}-b{b_idx}"
                b_id = base_id
                suffix = 0
                while b_id in seen_ids:
                    suffix += 1
                    b_id = f"{base_id}-{suffix}"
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
    return doc.model_copy(
        update={
            "id": f"{sha[:8]}-doc",
            "source": source_uri,
            "content_hash": sha,
            "pages": tuple(pages),
            "attrs": dict(doc.attrs),
        }
    )
