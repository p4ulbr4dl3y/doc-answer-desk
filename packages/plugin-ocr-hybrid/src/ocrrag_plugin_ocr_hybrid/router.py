"""Routing decisions for the Hybrid OCR plugin.

Every threshold these functions compare against comes from `HybridSettings`: nothing is
decided by a number in this module's body. Escalation to the VLM is a decision about one
page, returned as a `VlmRoute` naming the page and the reason, so a document's other pages
are not paid for.
"""

from __future__ import annotations

import math
import re
from collections import Counter
from collections.abc import Sequence

from ocrrag_core import Block, Document, Page, Spec
from ocrrag_lib_pdf import is_garbled_tounicode
from pydantic import Field

from .settings import HybridSettings

_TABLE_TAG_RE = re.compile(r"<\s*/?\s*table\b", re.IGNORECASE)
_TAB_NUMERIC_ROW_RE = re.compile(r"^\s*\S+.*\t.*\d", re.MULTILINE)
_MARKDOWN_RULE_MARKERS = ("| --- |", "|:---")


class VlmRoute(Spec):
    """One page the fast engine's reading is not trusted for, and why in the router's words."""

    page_index: int = Field(ge=0)
    reason: str = Field(min_length=1)


def spacing_defect(text: str, settings: HybridSettings) -> str | None:
    """Why a native text layer's word spacing cannot be trusted, or `None` when it can.

    Scans with broken synthetic text layers or `/ToUnicode` maps emit unspaced blobs, PUA
    glyphs or replacement characters; healthy digital text has reasonable word counts and
    clean alphanumeric characters. The reason is returned, not just a verdict, so a page
    that was read by an engine says which check sent it there.
    """
    stripped = text.strip()
    if len(stripped) < settings.min_digital_chars:
        return "short_text_layer"
    if is_garbled_tounicode(stripped, max_ratio=settings.max_garbled_ratio):
        return "garbled_tounicode"
    words = stripped.split()
    if len(words) < settings.min_layer_words:
        return "single_word_layer"
    avg_word_len = len(stripped) / len(words)
    if not settings.min_avg_word_length <= avg_word_len <= settings.max_avg_word_length:
        return "word_length_out_of_range"
    alnum_count = sum(1 for c in stripped if c.isalnum())
    if alnum_count / len(stripped) < settings.min_alnum_share:
        return "low_alnum_share"
    return None


def has_healthy_word_spacing(text: str, settings: HybridSettings) -> bool:
    """Boolean view of `spacing_defect` for callers that only branch."""
    return spacing_defect(text, settings) is None


def has_table_markup(text: str, settings: HybridSettings) -> bool:
    """Detect whether block text contains table tags, markdown tables or tab-aligned rows."""
    if _TABLE_TAG_RE.search(text):
        return True
    if any(marker in text for marker in _MARKDOWN_RULE_MARKERS):
        return True
    return len(_TAB_NUMERIC_ROW_RE.findall(text)) >= settings.min_tab_numeric_rows


def is_multi_column(blocks: Sequence[Block], page_width: int, settings: HybridSettings) -> bool:
    """Detect multi-column layout by finding vertically overlapping blocks across columns."""
    if page_width <= 0 or len(blocks) < settings.min_column_blocks:
        return False
    valid = [b for b in blocks if b.bbox is not None and b.text.strip()]
    if len(valid) < settings.min_column_blocks:
        return False

    mid = page_width / 2.0
    margin = page_width * settings.column_margin_ratio
    left_col = [b for b in valid if b.bbox is not None and b.bbox.x1 <= mid + margin]
    right_col = [b for b in valid if b.bbox is not None and b.bbox.x0 >= mid - margin]

    if not left_col or not right_col:
        return False

    overlaps = 0
    for lb in left_col:
        lb_box = lb.bbox
        if lb_box is None:
            continue
        for rb in right_col:
            rb_box = rb.bbox
            if rb_box is None:
                continue
            y_overlap = min(lb_box.y1, rb_box.y1) - max(lb_box.y0, rb_box.y0)
            if y_overlap > settings.min_column_y_overlap:
                overlaps += 1
                if overlaps >= settings.min_column_overlaps:
                    return True
    return False


def layout_reason(blocks: Sequence[Block], page_width: int, settings: HybridSettings) -> str | None:
    """Why this page's layout needs the VLM, or `None` when the fast reading stands."""
    if any(b.tables or b.type == "table" for b in blocks):
        return "table"
    if any(has_table_markup(b.text, settings) for b in blocks):
        return "table_markup"
    if is_multi_column(blocks, page_width, settings):
        return "multi_column"
    return None


def vlm_routes(doc: Document, settings: HybridSettings) -> tuple[VlmRoute, ...]:
    """Pages of a fast-engine reading that warrant the VLM, each with its reason.

    The decision is per page: a table in the middle of a scan is evidence about that page
    only. The whole document is not escalated for it, because the other pages were read
    without doubt and the VLM reads one page per call anyway.
    """
    routes: list[VlmRoute] = []
    for page in doc.pages:
        reason = layout_reason(page.blocks, page.width, settings)
        if reason is not None:
            routes.append(VlmRoute(page_index=page.index, reason=reason))
    return tuple(routes)


def _text_chars(text: str) -> int:
    """Characters a reader sees: no whitespace, no soft hyphen the layer inserts for wraps."""
    return sum(1 for char in text if not char.isspace() and char != "\u00ad")


def digital_page_defect(page: Page, full_text: str, settings: HybridSettings) -> str | None:
    """Why a digital page's blocks cannot be trusted, or `None` when they can.

    The text layer and the laid-out blocks come from the same PDF page but not from the
    same code: blocks are grouped from PDFium text rects. A rotated page collapses them
    into vertical strips, and any grouping loss leaves blocks holding less than the layer.
    Either way the page is not something the native path may hand downstream as read - a
    healthy `full_text` is not evidence that the geometry built from it is healthy.
    """
    layer = _text_chars(full_text)
    laid_out = _text_chars("\n".join(block.text for block in page.blocks))
    if layer and laid_out < layer * settings.min_layer_ratio:
        return "text_layer_lost"
    if laid_out == 0:
        return None
    vertical = sum(
        _text_chars(block.text)
        for block in page.blocks
        if block.bbox is not None
        and _text_chars(block.text) >= settings.min_vertical_chars
        and block.bbox.height > block.bbox.width * settings.vertical_aspect_ratio
    )
    return "vertical_text" if vertical / laid_out > settings.max_vertical_share else None


def quality_reasons(doc: Document, settings: HybridSettings) -> tuple[str, ...]:
    """Basic candidate checks, not a calibrated estimate of transcription accuracy."""
    blocks = [block for page in doc.pages for block in page.blocks if block.text.strip()]
    text = " ".join(block.text for block in blocks)
    reasons: list[str] = []
    if not text.strip():
        reasons.append("empty_ocr")
    elif len(text.strip()) < settings.min_ocr_chars:
        reasons.append("short_ocr")
    if text and is_garbled_tounicode(text, max_ratio=settings.max_garbled_ratio):
        reasons.append("garbled_unicode")
    if blocks:
        weight = sum(len(block.text) for block in blocks)
        confidence = sum(len(block.text) * block.confidence for block in blocks) / weight
        if confidence < settings.min_ocr_confidence:
            reasons.append("low_confidence")
    for key, value in doc.attrs.items():
        if not key.startswith("ocr.confidence.page."):
            continue
        if not key.endswith((".p10", ".numeric_min")):
            continue
        try:
            score = float(value)
        except ValueError:
            reasons.append("invalid_confidence_evidence")
            continue
        if not math.isfinite(score) or not 0 <= score <= 1:
            reasons.append("invalid_confidence_evidence")
        elif score < settings.min_ocr_confidence:
            reasons.append(
                "low_numeric_confidence" if key.endswith(".numeric_min") else "low_confidence_tail"
            )
    return tuple(dict.fromkeys(reasons))


def text_size(doc: Document) -> int:
    """Count non-whitespace characters for a conservative truncation guard."""
    return sum(len("".join(b.text.split())) for p in doc.pages for b in p.blocks)


def candidate_failures(
    original: Document, candidate: Document, settings: HybridSettings
) -> tuple[str, ...]:
    """Rejection rules for a VLM replacement candidate; the original always survives."""
    failures = list(quality_reasons(candidate, settings))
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
