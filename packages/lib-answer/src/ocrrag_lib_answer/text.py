"""Answer text as it leaves the model: truncation, stray tool markup, refusal marker.

`ОТКАЗ:` is a structural signal, not a guess from the wording: a plain "no data" sentence
stays a normal answer, so a refusal metric never turns into a keyword list.
"""

from __future__ import annotations

import re
from typing import Final

TRUNCATION_MARKER: Final = "\n... (обрезано)"
EMPTY_ANSWER: Final = "Не удалось сформулировать ответ по найденным фрагментам."
# `Отказ:` allows any case, but `ОТКАЗ —` / `ОТКАЗ.` requires all-caps so words like
# `Отказ — это правовой институт` are not mistaken for a refusal marker.
REFUSAL_RE: Final = re.compile(
    r"^[\s*_`#>]*"
    r"(?:"
    r"(?i:отказ)[\s*_`#>]*[:：]"
    r"|ОТКАЗ[\s*_`#>]*[—–.\-]"
    r")"
)
# A second-pass answer is told to open its refusal with the marker. Models still write the
# denial as prose ("в документах нет ...") and then quote the chunk they are denying, which
# used to arrive as `refused=False`. This only recognises a denial in the *opening* line of
# such a pass: elsewhere "no data in this fragment" is a caveat inside a real answer.
DENIAL_RE: Final = re.compile(
    r"^[\s*_`#>*]*(?:"
    r"(?:(?i:отказ)[\s*_`#>]*[—–.\-]\s*)?"
    r"(?:(?:к\s+сожалению|увы)[,:\s]+)*(?:исходя\s+из\s+(?:предоставленных\s+|найденных\s+)?(?:фрагментов|материалов|документов)[,:\s]+)*"
    r"(?:"
    r"в(?:о)?\s+(?:документ(?:ах|е)?|найденны[хм]\s+фрагмент(?:ах|е)?|фрагмент(?:ах|е)?|"
    r"предоставленны[хм]\s+материал(?:ах|е)?|материал(?:ах|е)?|текст(?:е|ах)?|выдаче)"
    r"[^.!?\n]{0,60}?(?:\bнет\b|\bни\s+одного\b|\bне\s+(?:содерж|указан|привод|приведён|нашл|"
    r"найд|упомянут|обнаруж|уда(?:лось|ётся))|\bотсутству)"
    r"|ни\s+один\s+фрагмент"
    r"|(?:найти|найдено|обнаружить)\s+не\s+удалось"
    r"|(?:строку|строки|сумму|суммы|данные|сведени[яй]|факт)\b[^.!?\n]{0,80}не\s+удалось"
    r"|не\s+удалось\s+(?:найти|обнаружить|подтвердить|установить)"
    r")"
    r")",
    re.IGNORECASE,
)
MISSING_INFO_RE: Final = re.compile(
    r"(?:"
    r"\bнет\s+(?:сведений|данных|информации|ответа)\b"
    r"|\bне\s+(?:указан[оаы]?|содержит(?:ся)?|приведен[оаы]?|приведён[оаы]?|найден[оаы]?|обнаружен[оаы]?)\b"
    r"|\bотсутству(?:ет|ют|ющая|ющие)?\s+(?:информация|сведения|данные)\b"
    r"|\bневозможно\s+определить\b"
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


def has_denial(text: str) -> bool:
    """Does the text deny information presence (opens with denial or states missing info)?"""
    return opens_with_denial(text) or bool(MISSING_INFO_RE.search(text))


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
    "DENIAL_RE",
    "EMPTY_ANSWER",
    "MISSING_INFO_RE",
    "REFUSAL_RE",
    "TOOL_MARKUP_MARKERS",
    "TRUNCATION_MARKER",
    "has_denial",
    "opens_with_denial",
    "refusal",
    "strip_tool_markup",
    "truncate_chars",
]
