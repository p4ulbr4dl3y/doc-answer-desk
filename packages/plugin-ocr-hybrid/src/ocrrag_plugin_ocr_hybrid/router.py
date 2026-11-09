"""Routing decisions for the Hybrid OCR plugin."""

from __future__ import annotations

import re
from collections.abc import Sequence

from ocrrag_core import Block, Document

_TABLE_TAG_RE = re.compile(r"<\s*/?\s*table\b", re.IGNORECASE)


def has_healthy_word_spacing(text: str, min_chars: int = 50) -> bool:
    """Check if native text is sufficiently long, alphanumeric, and has natural word spacing.

    Scans with broken synthetic text layers often emit unspaced blobs or non-printable
    garbage; healthy digital text has reasonable word counts and average word lengths.
    """
    stripped = text.strip()
    if len(stripped) < min_chars:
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
    """Detect whether block text contains table tags or markdown table markers."""
    if _TABLE_TAG_RE.search(text):
        return True
    return "| --- |" in text or "|:---" in text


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
