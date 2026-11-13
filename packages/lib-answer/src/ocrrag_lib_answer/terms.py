"""Question-side terms: content words stripped to a stable prefix.

Russian inflection makes an exact token match too brittle (`кресла` vs `кресло`), while a
five-letter prefix is stable enough to compare a question with a cited fragment without a
morphological dictionary. The stop list is question grammar, not document vocabulary, so a
new corpus does not need a new list.
"""

from __future__ import annotations

import re

WORD_RE = re.compile(r"[A-Za-zА-Яа-яЁё0-9]+")
STOP = frozenset(
    {
        "каков",
        "какова",
        "каково",
        "каковы",
        "какой",
        "какая",
        "какое",
        "какие",
        "каком",
        "какому",
        "каким",
        "сколько",
        "величина",
        "величины",
        "объем",
        "объема",
        "размер",
        "размера",
        "показатель",
        "показателя",
        "значение",
        "значения",
        "составил",
        "составила",
        "составило",
        "составит",
        "было",
        "был",
        "была",
        "были",
        "будет",
        "нужно",
        "нужен",
        "нужна",
        "требуется",
        "указан",
        "указана",
        "указано",
        "указать",
        "пожалуйста",
        "год",
        "года",
        "году",
        "годов",
        "годы",
        "месяц",
        "месяца",
        "месяцев",
        "дата",
        "даты",
        "число",
        "количество",
        "всего",
        "итого",
        "за",
        "на",
        "по",
        "в",
        "во",
        "с",
        "до",
        "из",
        "от",
        "для",
        "и",
        "или",
        "а",
        "но",
        "что",
        "это",
        "при",
        "после",
        "перед",
        "более",
        "менее",
        "около",
        "также",
        "про",
        "чем",
        "как",
        "где",
        "когда",
        "который",
        "которая",
        "которое",
        "которые",
        "указанный",
        "указанная",
    }
)


def _stem(word: str) -> str:
    return word[:5]


def query_terms(text: str) -> list[str]:
    """Content words of a question, folded to a five-letter prefix."""
    return [
        _stem(token.casefold().replace("ё", "е"))
        for token in WORD_RE.findall(text)
        if len(token) >= 3 and token.casefold().replace("ё", "е") not in STOP
    ]


__all__ = ["query_terms"]
