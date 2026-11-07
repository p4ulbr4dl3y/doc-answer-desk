"""Answer text as it leaves the model: truncation, stray tool markup, refusal marker.

`ОТКАЗ:` is a structural signal, not a guess from the wording: a plain "no data" sentence
stays a normal answer, so a refusal metric never turns into a keyword list.
"""

from __future__ import annotations

import re
from typing import Final

TRUNCATION_MARKER: Final = "\n... (обрезано)"
EMPTY_ANSWER: Final = "Не удалось сформулировать ответ по найденным фрагментам."
# `Отказ — ...` is as much a marker as `Отказ: ...`: the dash form is what a small model writes
# when it has no colon habit, and a detector that only knows the colon reads the one correct move
# as an answer. The dash must follow immediately, so `Отказ от услуги` stays a sentence.
REFUSAL_RE: Final = re.compile(r"^[\s*_`#>]*ОТКАЗ\s*[:：—–-]", re.IGNORECASE)
# A second-pass answer is told to open its refusal with the marker. Models still write the
# denial as prose ("в документах нет ...") and then quote the chunk they are denying, which
# used to arrive as `refused=False`. This only recognises a denial in the *opening* line of
# such a pass: elsewhere "no data in this fragment" is a caveat inside a real answer.
DENIAL_RE: Final = re.compile(
    r"^[\s*_`#>*]*(?:"
    # The location phrase is not the denial: `В найденных фрагментах есть три ответа [id]`
    # is an answer, and matching the phrase alone turned grounded answers into refusals with
    # their citations dropped. What follows the phrase has to deny something.
    r"в(?:о)?\s+(?:документах|найденных\s+фрагментах|фрагментах|предоставленных\s+материалах|выдаче)"
    r"[^.!?\n]{0,60}?(?:\bнет\b|\bни\s+одного\b|\bне\s+(?:содерж|указан|привод|приведён|нашл|"
    r"найд|упомянут|обнаруж|уда(?:лось|ётся))|\bотсутству)"
    # `во фрагментах` is how the preposition is written before a consonant cluster, and a
    # refusal phrased that way was read as an answer without citations: the model then gets
    # no credit for the only correct move it made.
    r"|ни\s+один\s+фрагмент"
    r"|(?:найти|найдено|обнаружить)\s+не\s+удалось"
    r"|(?:строку|строки|сумму|суммы|данные|сведени[яй]|факт)\b[^.!?\n]{0,80}не\s+удалось"
    r"|не\s+удалось\s+(?:найти|обнаружить|подтвердить|установить)"
    r")",
    re.IGNORECASE,
)
# Models that lost the tool schema write the call as text; these open the markup.
TOOL_MARKUP_MARKERS: Final[tuple[str, ...]] = (
    "<tool_call",
    "<|tool_call",
    "<｜tool▁calls▁begin｜>",
    "<function=",
)


def opens_with_denial(text: str) -> bool:
    """Does the answer start by saying the data is absent? Only the first 200 chars count."""
    return bool(DENIAL_RE.match(text.lstrip()[:200]))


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
    "EMPTY_ANSWER",
    "REFUSAL_RE",
    "TOOL_MARKUP_MARKERS",
    "TRUNCATION_MARKER",
    "refusal",
    "strip_tool_markup",
    "truncate_chars",
]
