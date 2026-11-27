"""Refusal wording used by the offline labelling scripts, kept out of the served stack.

The pipeline no longer guesses a refusal from prose: an answerer reports one in its typed
verdict field, and a text that merely denies something is an answer. These patterns survive
here because a dataset built in 2026 was labelled with them, and reproducing that run means
reading its targets the same way it did. Nothing under `packages/` or `apps/` imports this
module; a script that wants today's rule asks the answerer for its verdict.
"""

from __future__ import annotations

import re
from typing import Final

REFUSAL_RE: Final = re.compile(
    r"^[\s*_`#>]*"
    r"(?:"
    r"(?i:отказ)[\s*_`#>]*[:：]"
    r"|ОТКАЗ[\s*_`#>]*[—–.\-]"
    r")"
)
DENIAL_RE: Final = re.compile(
    r"^[\s*_`#>*]*(?:"
    r"(?:(?i:отказ)[\s*_`#>]*[—–.\-]\s*)?"
    r"(?:(?:к\s+сожалению|увы)[,:\s]+)*(?:исходя\s+из\s+(?:предоставленных\s+|найденных\s+)?"
    r"(?:фрагментов|материалов|документов)[,:\s]+)*"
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


def refusal(text: str) -> str | None:
    """The explicit refusal body after `ОТКАЗ:`, or None when the model answered."""
    match = REFUSAL_RE.match(text)
    if match is None:
        return None
    return text[match.end() :].lstrip("*_` \t")


def opens_with_denial(text: str) -> bool:
    """Does the text start by saying the data is absent? Only the first 200 chars count."""
    return bool(DENIAL_RE.match(text.lstrip()[:200]))


def has_denial(text: str) -> bool:
    """Does the text deny information presence (opens with denial or states missing info)?"""
    return opens_with_denial(text) or bool(MISSING_INFO_RE.search(text))


__all__ = [
    "DENIAL_RE",
    "MISSING_INFO_RE",
    "REFUSAL_RE",
    "has_denial",
    "opens_with_denial",
    "refusal",
]
