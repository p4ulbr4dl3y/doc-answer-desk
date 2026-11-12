"""Routing decisions for the Hybrid OCR plugin."""

from __future__ import annotations

import math
import re
from collections.abc import Sequence

from ocrrag_core import Block, Document, Page
from ocrrag_lib_pdf import is_garbled_tounicode

_TABLE_TAG_RE = re.compile(r"<\s*/?\s*table\b", re.IGNORECASE)
_TAB_NUMERIC_ROW_RE = re.compile(r"^\s*\S+.*\t.*\d", re.MULTILINE)


def has_healthy_word_spacing(text: str, min_chars: int = 50) -> bool:
    """Check if native text is sufficiently long, clean Unicode, and has natural word spacing.

    Scans with broken synthetic text layers or `/ToUnicode` maps emit unspaced blobs,
    PUA glyphs, or replacement characters; healthy digital text has reasonable word counts
    and clean alphanumeric characters.
    """
    stripped = text.strip()
    if len(stripped) < min_chars:
        return False
    if is_garbled_tounicode(stripped):
        return False
    words = stripped.split()
    if len(words) < 2:
        return False
    avg_word_len = len(stripped) / len(words)
    if avg_word_len < 1.5 or avg_word_len > 30.0:
        return False
    alnum_count = sum(1 for c in stripped if c.isalnum())
    return alnum_count / len(stripped) >= 0.4


def has_table_markup(text: str) -> bool:
    """Detect whether block text contains table tags, markdown tables or tab-aligned rows."""
    if _TABLE_TAG_RE.search(text):
        return True
    if "| --- |" in text or "|:---" in text:
        return True
    return len(_TAB_NUMERIC_ROW_RE.findall(text)) >= 2


def is_multi_column(blocks: Sequence[Block], page_width: int) -> bool:
    """Detect multi-column layout by finding vertically overlapping blocks across columns."""
    if page_width <= 0 or len(blocks) < 4:
        return False
    valid = [b for b in blocks if b.bbox is not None and b.text.strip()]
    if len(valid) < 4:
        return False

    mid = page_width / 2.0
    margin = page_width * 0.05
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
            if y_overlap > 5.0:
                overlaps += 1
                if overlaps >= 2:
                    return True
    return False


def is_complex_layout(blocks: Sequence[Block], page_width: int = 0) -> bool:
    """Check if a sequence of blocks contains table structure, table tags or multi-column."""
    for b in blocks:
        if b.tables or b.type == "table":
            return True
        if has_table_markup(b.text):
            return True
    return bool(page_width > 0 and is_multi_column(blocks, page_width))


def should_route_to_vlm(doc: Document, *, vlm_for_tables: bool = True) -> bool:
    """Check whether a document from the fast engine warrants escalation to VLM."""
    if not vlm_for_tables:
        return False
    return any(is_complex_layout(page.blocks, page.width) for page in doc.pages)


_MIN_LAYER_RATIO = 0.9
_MIN_VERTICAL_CHARS = 12
_VERTICAL_ASPECT = 1.5
_MAX_VERTICAL_SHARE = 0.5


def _text_chars(text: str) -> int:
    """Characters a reader sees: no whitespace, no soft hyphen the layer inserts for wraps."""
    return sum(1 for char in text if not char.isspace() and char != "\u00ad")


def digital_page_defect(page: Page, full_text: str) -> str | None:
    """Why a digital page's blocks cannot be trusted, or `None` when they can.

    The text layer and the laid-out blocks come from the same PDF page but not from the
    same code: blocks are grouped from PDFium text rects. A rotated page collapses them
    into vertical strips, and any grouping loss leaves blocks holding less than the layer.
    Either way the page is not something the native path may hand downstream as read - a
    healthy `full_text` is not evidence that the geometry built from it is healthy.
    """
    layer = _text_chars(full_text)
    laid_out = _text_chars("\n".join(block.text for block in page.blocks))
    if layer and laid_out < layer * _MIN_LAYER_RATIO:
        return "text_layer_lost"
    if laid_out == 0:
        return None
    vertical = sum(
        _text_chars(block.text)
        for block in page.blocks
        if block.bbox is not None
        and _text_chars(block.text) >= _MIN_VERTICAL_CHARS
        and block.bbox.height > block.bbox.width * _VERTICAL_ASPECT
    )
    return "vertical_text" if vertical / laid_out > _MAX_VERTICAL_SHARE else None


def quality_reasons(
    doc: Document, *, min_chars: int = 5, min_confidence: float = 0.5
) -> tuple[str, ...]:
    """Basic candidate checks, not a calibrated estimate of transcription accuracy."""
    blocks = [block for page in doc.pages for block in page.blocks if block.text.strip()]
    text = " ".join(block.text for block in blocks)
    reasons: list[str] = []
    if not text.strip():
        reasons.append("empty_ocr")
    elif len(text.strip()) < min_chars:
        reasons.append("short_ocr")
    if text and is_garbled_tounicode(text):
        reasons.append("garbled_unicode")
    if blocks:
        weight = sum(len(block.text) for block in blocks)
        confidence = sum(len(block.text) * block.confidence for block in blocks) / weight
        if confidence < min_confidence:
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
        elif score < min_confidence:
            reasons.append(
                "low_numeric_confidence" if key.endswith(".numeric_min") else "low_confidence_tail"
            )
    return tuple(dict.fromkeys(reasons))


def text_size(doc: Document) -> int:
    """Count non-whitespace characters for a conservative truncation guard."""
    return sum(len("".join(b.text.split())) for p in doc.pages for b in p.blocks)
