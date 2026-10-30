"""Answer text as it leaves the model: truncation, stray tool markup, refusal marker.

`ОТКАЗ:` is a structural signal, not a guess from the wording: a plain "no data" sentence
stays a normal answer, so a refusal metric never turns into a keyword list.
"""

from __future__ import annotations

import re
from typing import Final

TRUNCATION_MARKER: Final = "\n... (обрезано)"
REFUSAL_RE: Final = re.compile(r"^[\s*_`#>]*ОТКАЗ\s*[:：]", re.IGNORECASE)
# Models that lost the tool schema write the call as text; these open the markup.
TOOL_MARKUP_MARKERS: Final[tuple[str, ...]] = (
    "<tool_call",
    "<|tool_call",
    "<｜tool▁calls▁begin｜>",
    "<function=",
)


def truncate_chars(text: str, limit: int) -> str:
    """Cut at a hard character limit and say so, matching `cut_at_boundary`'s marker."""
    if len(text) <= limit:
        return text
    if limit <= len(TRUNCATION_MARKER):
        return text[:limit]
    return text[: limit - len(TRUNCATION_MARKER)].rstrip() + TRUNCATION_MARKER


def strip_tool_markup(text: str) -> tuple[str, bool]:
    """Cut a textual tool call: models put calls at the end, so prose before it survives."""
    cut = len(text)
    for marker in TOOL_MARKUP_MARKERS:
        index = text.find(marker)
        if index != -1:
            cut = min(cut, index)
    if cut == len(text):
        return text, False
    return text[:cut].strip(), True


def refusal(text: str) -> str | None:
    """The explicit refusal body after `ОТКАЗ:`, or None when the model answered."""
    match = REFUSAL_RE.match(text)
    if match is None:
        return None
    return text[match.end() :].lstrip("*_` \t")


__all__ = [
    "REFUSAL_RE",
    "TOOL_MARKUP_MARKERS",
    "TRUNCATION_MARKER",
    "refusal",
    "strip_tool_markup",
    "truncate_chars",
]
