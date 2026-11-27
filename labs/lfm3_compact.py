"""Shrink a retrieval window without losing the evidence the answer stands on.

The dataset prompt is 22.3k characters, of which 21.8k is the window: p50 7492 tokens, max
13374. A T4 with QLoRA fits 6144 - so the window has to come down, and the question is only
how to cut it without teaching the model to answer from half the evidence.

Cutting every fragment to the same length is wrong: measured on plain-v1, capping all blocks
at 1200 characters keeps just 65% of the references the full window had. Cutting by rank is
right: the block holding the reference is the first one in 87.8% of samples and within the
first three in 99.0%. So the top blocks stay whole and only the tail is trimmed - that alone
takes 21101 -> 12160 characters (-42%) with 99% of references intact.

Table markup is the second saving: OCR chunks carry raw `<table><tr><td>` soup (~11% of the
characters) that no reader needs. It is rewritten as ` | ` separated rows - the cell values,
which are what gets quoted, survive verbatim.

Every block is checked before and after: if a reference was literally present and would stop
being present, the block is left untouched. Compaction may not cost evidence.
"""

from __future__ import annotations

import re
from typing import Any

HEADER = re.compile(r"(?m)^\[[0-9a-f]{6,}\] document=\S+ pages=\S+$")
# Only tags, never bare `<` from text: OCR output has `<` in formulas and comparisons.
TAG = re.compile(r"</?(?:table|tbody|thead|tfoot|tr|td|th)[^>\n]{0,120}>")
CUT_MARK = "\n(обрезано)"


def split_blocks(window: str) -> list[str]:
    """One element per fragment block; the header line that starts it is kept."""
    starts = [m.start() for m in HEADER.finditer(window)]
    if not starts:
        return [window]
    return [window[a:b] for a, b in zip(starts, [*starts[1:], len(window)], strict=True)]


def compact_markup(text: str) -> str:
    """Render a table chunk as text: cells separated, rows on their own lines."""
    out = re.sub(r"</t[dh]\s*>", " | ", text)
    out = re.sub(r"</tr\s*>", "\n", out)
    out = TAG.sub("", out)
    out = re.sub(r"[ \t]{2,}", " ", out)
    out = re.sub(r"(?m)^ ", "", out)
    out = re.sub(r"(\s*\|\s*)+", " | ", out)
    out = re.sub(r"(?m)^(?: \| )+|[ |]+$", "", out)
    out = re.sub(r"\n{3,}", "\n\n", out)
    return out.strip()


BUDGETS = [(3, 800), (3, 600), (2, 600), (2, 400), (1, 400)]


def compact_to_budget(
    window: str, *, reference: str, chars: int, markup: bool = True
) -> tuple[str, dict[str, Any]]:
    """Tighten the tail until the window fits a character budget.

    One global budget either wastes room on short windows or throws away long ones. The
    budget is per sample: keep the top blocks whole, shrink the tail, and stop at the first
    setting that fits. The report says which budget was used, so nothing is silent.
    """
    best: tuple[str, dict[str, Any]] | None = None
    for full_hits, tail in BUDGETS:
        text, report = compact_window(
            window, reference=reference, full_hits=full_hits, tail_chars=tail, markup=markup
        )
        report["budget"] = f"full={full_hits},tail={tail}"
        best = (text, report)
        if len(text) <= chars or report["fallback"]:
            break
    assert best is not None
    return best


def cut(text: str, limit: int) -> str:
    """Cut at a whitespace/line boundary; a mid-word cut reads like a corrupted document."""
    if len(text) <= limit:
        return text
    head = text[:limit]
    for mark in ("\n", " ", " | "):
        at = head.rfind(mark)
        if at > limit * 0.6:
            return head[:at].rstrip() + CUT_MARK
    return head + CUT_MARK


def compact_window(
    window: str,
    *,
    reference: str = "",
    full_hits: int = 3,
    tail_chars: int = 800,
    markup: bool = True,
) -> tuple[str, dict[str, Any]]:
    """Top blocks whole, the tail trimmed, markup rendered as text.

    Returns the window and a report so a caller can refuse a lossy compaction.
    """
    blocks = split_blocks(window)
    kept_reference = bool(reference) and reference in window
    out: list[str] = []
    for index, block in enumerate(blocks):
        trimmed = compact_markup(block) if markup else block
        if kept_reference and reference in block and reference not in trimmed:
            # Normalisation broke the quote (likely split across cells): keep the raw block.
            trimmed = block
        if index >= full_hits:
            trimmed = cut(trimmed, tail_chars)
        out.append(trimmed)
    result = "\n\n".join(out)
    lost = kept_reference and reference not in result
    if lost:
        # Never trade evidence for length: fall back to the untouched window.
        return window, {"blocks": len(blocks), "fallback": "reference lost", "ratio": 1.0}
    return result, {
        "blocks": len(blocks),
        "fallback": None,
        "ratio": round(len(result) / max(len(window), 1), 3),
        "reference_kept": (reference in result) if reference else None,
    }
