"""Bounded, geometry-preserving scan retry; never modify the original candidate."""

from __future__ import annotations

import re
from asyncio import to_thread
from collections import Counter

from ocrrag_core import DeadlineExceeded, Document, PermanentError, RawDoc, TransientError
from ocrrag_core.ports import OcrEngine
from ocrrag_lib_pdf import preprocess_png_bytes
from ocrrag_lib_uocr_format import attach_tables

from .router import quality_reasons, text_size
from .settings import HybridSettings


async def retry_scan(
    raw: RawDoc, original: Document, engine: OcrEngine, settings: HybridSettings
) -> tuple[Document, dict[str, str]]:
    """Try one photometric candidate, only when OCR has already failed basic checks."""
    if not settings.preprocess_scans or not quality_reasons(
        original, min_chars=settings.min_ocr_chars, min_confidence=settings.min_ocr_confidence
    ):
        return original, {}
    attrs = {"hybrid.preprocess": "no_change"}
    try:
        png, _, _, report = await to_thread(
            preprocess_png_bytes,
            raw.data,
            auto_orient=False,
            deskew=False,
            enhance_contrast=True,
        )
    except (OSError, ValueError):
        return original, {"hybrid.preprocess": "decode_failed"}
    if not report.contrast_stretched:
        return original, attrs
    attrs = {"hybrid.preprocess": "contrast_retry", "hybrid.preprocess.selected": "original"}
    try:
        candidate = attach_tables(
            await engine.to_document(
                RawDoc(
                    uri=raw.uri,
                    data=png,
                    media_type="image/png",
                )
            )
        )
    except (PermanentError, TransientError, DeadlineExceeded) as exc:
        attrs["hybrid.preprocess.validation"] = "retry_error:" + type(exc).__name__
        return original, attrs
    failures = candidate_failures(original, candidate, settings)
    if failures:
        attrs["hybrid.preprocess.validation"] = ",".join(failures)
        return original, attrs
    attrs["hybrid.preprocess.selected"] = "contrast"
    return candidate, attrs


def candidate_failures(
    original: Document, candidate: Document, settings: HybridSettings
) -> tuple[str, ...]:
    """Shared rejection rules for preprocessing and VLM replacement candidates."""
    failures = list(
        quality_reasons(
            candidate,
            min_chars=settings.min_ocr_chars,
            min_confidence=settings.min_ocr_confidence,
        )
    )
    if len(candidate.pages) != 1:
        failures.append("unexpected_page_count")
    if text_size(candidate) < text_size(original) * settings.min_vlm_text_ratio:
        failures.append("possible_truncation")
    if any(b.tables for p in original.pages for b in p.blocks) and not any(
        b.tables for p in candidate.pages for b in p.blocks
    ):
        failures.append("lost_table_structure")
    if numeric_tokens(original) - numeric_tokens(candidate):
        failures.append("numeric_conflict")
    return tuple(failures)


def numeric_tokens(doc: Document) -> Counter[str]:
    """Conservative token preservation, not arithmetic or semantic verification.

    Ignore HTML attributes and count structured cells instead of counting both a table's
    serialized text and its cells. Do not equate decimal commas/points automatically.
    """
    texts = [
        table.text() if table is not None else re.sub(r"<[^>]*>", " ", block.text)
        for page in doc.pages
        for block in page.blocks
        for table in (block.tables or (None,))
    ]
    return Counter(re.findall(r"(?<!\w)[+−-]?\d+(?:[.,]\d+)*(?!\w)", " ".join(texts)))
