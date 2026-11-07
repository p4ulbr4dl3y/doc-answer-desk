"""Is this fact really in that text? One rule, shared by the builder, the reward and the eval.

Written apart from `sft_build` because the reward runs on a box that has no Postgres and no
pipeline: importing the builder for one string comparison dragged in `psycopg`, `ocrrag_core`
and the answerer plugin, so the reward could only run where the whole stack was installed.
Nothing here reaches beyond `re`, which is the same reason it is testable in one gulp.
"""

from __future__ import annotations

import re


def norm(text: str) -> str:
    return re.sub(
        r"\s+", " ", re.sub(r"[«»\"'`*_]", "", text.casefold().replace("\u00a0", " "))
    ).strip()


def digits(text: str) -> str:
    return re.sub(r"[^0-9a-zа-я]+", "", text)


NUMBERS = re.compile(r"\d[\d \u00a0]*(?:[.,]\d+)?")
# A date is one fact, not a number followed by a year: `04.02.2010`. `_numbers_agree` splits
# it into `04.02` and `2010`, and its boundary check rejects the year because the dot in front
# of it is not a word boundary - so every date answer read as a miss, both in the report and
# in the `refusal_where_fact_was_shown` gate, which is the direction that keeps a wrong refusal.
DATE = re.compile(r"\b\d{1,2}\.\d{1,2}\.\d{2,4}\b")


def _tighten(text: str) -> str:
    """Drop the spaces inside numbers: `106 350` and `106350` are the same cell."""
    return re.sub(r"(?<=\d)[ \u00a0](?=\d)", "", text or "")


def _numbers_agree(haystack: str, needle: str) -> bool:
    """The value is the first number of a cell reference; the rest only if they are not noise.

    `1 961 — строка «9.6. Проценты просроченные»` carries a section number that no answer
    repeats, and `106 350 — строка «1 семестр»` carries a bare `1`. Requiring every digit
    would call a correct answer wrong, so the value is checked strictly and the others only
    when they are long enough to be a year or a sum.
    """
    hay = _tighten(haystack)
    tightened = _tighten(needle)
    for date in DATE.findall(tightened):
        if date not in hay:
            return False
    for index, raw in enumerate(NUMBERS.findall(DATE.sub(" ", tightened))):
        number = re.sub(r"[^\d.,]", "", raw).strip(".,")
        digits_here = re.sub(r"\D", "", number)
        if not digits_here or (index > 0 and len(digits_here) < 3):
            continue
        # A boundary, not a substring: `387` must not be found inside `1387`.
        if not re.search(rf"(?<![\d.,]){re.escape(number)}(?![\d])", hay):
            return False
    return True


# The words a cell reference uses to point at itself, not to say what the value is.
# Months are here on purpose: an answer repeats the period it was asked about, so `август`
# agrees with itself in every row of the column and proves nothing about the row.
BOILERPLATE = {
    "строка",
    "строке",
    "строки",
    "столбец",
    "столбце",
    "столбца",
    "таблица",
    "таблице",
    "графа",
    "графе",
    "значение",
    "период",
    "периоде",
    "данные",
    "ячейка",
    "ячейке",
    "январь",
    "январе",
    "февраль",
    "феврале",
    "март",
    "марте",
    "апрель",
    "апреле",
    "июнь",
    "июне",
    "июль",
    "июле",
    "август",
    "августе",
    "сентябрь",
    "сентябре",
    "октябрь",
    "октябре",
    "ноябрь",
    "ноябре",
    "декабрь",
    "декабре",
    "годовых",
    "месяц",
    "месяце",
}


def _label_words(reference: str) -> list[str]:
    words = []
    for token in norm(reference).split():
        word = re.sub(r"[^a-zа-яё]", "", token)
        if len(word) > 3 and not word.isdigit() and word not in BOILERPLATE:
            words.append(word)
    return words


def _words_agree(haystack: str, needle: str, share: float = 0.5) -> bool:
    """Half of the label has to travel with the number, or a neighbouring cell passes.

    Deliberately strict: a rejected row costs one paid answer, an accepted wrong cell teaches
    the model to read the wrong column - which is the failure this whole top-up exists for.
    """
    words = _label_words(needle)
    if not words:
        return True
    # Russian inflects: the reference says `постановление`, the answer says `постановлением`.
    # A five-letter stem is the cheapest thing that survives case endings and still separates
    # `фармацевтика` from `металлургия`.
    hay_words = [re.sub(r"[^a-zа-яё]", "", token) for token in norm(haystack).split()]
    hay_words = [word for word in hay_words if word]

    def matched(word: str) -> bool:
        # Four letters, not five: a five-letter stem already fails on the case endings it
        # exists to survive (`первым` and `первому` share four letters, not five), and the
        # stricter phrase share below makes that failure reject a correct paraphrase.
        stem = word[:4]
        return any(other.startswith(stem) or stem.startswith(other[:4]) for other in hay_words)

    return sum(1 for word in words if matched(word)) / len(words) >= share


def fact_in(haystack: str, needle: str) -> bool:
    """Is the fact really there: the same numbers, and the words around them.

    The reference for a table is a cell, not a sentence - `38,7 — Образование` - so a literal
    substring test answers "no" for every correct answer and made `fact_in_answer` read 21/30
    when the teacher was right. Numbers are the fact for a table; the label words say which
    cell, and both have to hold or a number from the neighbouring column passes.
    """
    if not (needle or "").strip():
        return False
    if norm(needle) in norm(haystack):
        return True
    if not _numbers_agree(haystack, needle):
        return False
    # A reference without a number is a phrase, and half of a phrase is not the fact: the
    # label `с первым классом герметичности` matches the refusal "нет сведений о классах
    # герметичности" at the 0.5 share, because `класс` and `герметичн` are enough. With a
    # number the number is the anchor and the words only pick the cell, so half is right
    # there; with nothing to anchor on, the words are the whole claim.
    share = 0.5 if NUMBERS.search(needle) else 0.8
    return _words_agree(haystack, needle, share=share)
