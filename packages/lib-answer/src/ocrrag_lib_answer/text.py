"""Answer text as it leaves the model: stray tool markup and an empty completion.

Nothing here guesses whether the model meant to refuse. A refusal is the model's own
typed field (`verdict.parse_verdict`), not a phrase this module recognises, so a corpus
or a prompt that words a denial differently cannot change the verdict.
"""

from __future__ import annotations

from typing import Final

TRUNCATION_MARKER: Final = "\n... (обрезано)"
EMPTY_ANSWER: Final = "Не удалось сформулировать ответ по найденным фрагментам."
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


__all__ = [
    "EMPTY_ANSWER",
    "TOOL_MARKUP_MARKERS",
    "TRUNCATION_MARKER",
    "strip_tool_markup",
    "truncate_chars",
]
