"""Year, row and unit consistency between a question and the row it cites.

Numeric grounding answers "does some cited chunk contain this number?". It cannot answer
"does the *row* that contains this number belong to the year and subject the reader asked
about?" A table that lists 2023 and 2027 next to each other passes the first check while the
model takes the number from the wrong row. This module makes that constraint structural:
the numbers of a sentence, the years or dates of the question, the row label and the unit
have to meet in one table row (or in one prose fragment when there is no table).

It is deliberately fail-closed and domain-free: no document names, no field names, only
the query, the cited text and the answer. A row that cannot prove the constraint is not
evidence for the sentence.
"""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass

from .verify import Verification, _cite, number_set, sentence_numbers

YEAR_RE = re.compile(r"(?<!\d)((?:19|20)\d{2})(?!\d)")
DATE_RE = re.compile(r"(?<!\d)(\d{2})[./-](\d{2})[./-](\d{4})(?!\d)")
ROW_RE = re.compile(r"<tr\b[^>]*>.*?</tr>", re.IGNORECASE | re.DOTALL)
CELL_RE = re.compile(
    r"<t(?P<tag>[dh])\b[^>]*>(?P<inner>.*?)</t(?P=tag)>",
    re.IGNORECASE | re.DOTALL,
)
WORD_RE = re.compile(r"[A-Za-zА-Яа-яЁё0-9]+")
TAG_RE = re.compile(r"<[^>]*>")
QUOTED_RE = re.compile(r"[«\"“]([^»\"”]{2,80})[»\"”]")

# Question framing, not a row label. The list is grammar: it would be the same for every
# corpus, unlike a list of document or subject names.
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
        "объём",
        "объема",
        "объёма",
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
        "сначала",
        "затем",
        "ответьте",
        "про",
        "чем",
        "как",
        "где",
        "когда",
    }
)

# Unit families: query spelling -> spellings a table may use. Only families whose value
# cannot be inferred from another column (a currency column often says "тыс. руб." while
# the question says "рублей", so currency is not a safe equality test).
UNIT_FAMILIES: tuple[tuple[tuple[str, ...], tuple[str, ...]], ...] = (
    (("гектар", "гектаров", "гектара", "га"), ("га", "гектар")),
    (("куб", "кубическ", "м3", "м³"), ("куб", "м3", "м³")),
    (("процент", "процентов", "процента", "%"), ("%", "процент")),
    (("километр", "километров", "км"), ("км", "километр")),
    (("килограмм", "килограммов", "кг"), ("кг", "килограмм")),
    (("тонн", "тонна", "тонны", "т"), ("т", "тонн")),
    (("штук", "штуки", "шт"), ("шт", "штук")),
)


@dataclass(frozen=True)
class Constraints:
    """What the question demands from the row, not from the corpus as a whole."""

    years: tuple[str, ...] = ()
    dates: tuple[str, ...] = ()
    units: tuple[str, ...] = ()
    terms: tuple[str, ...] = ()

    @property
    def empty(self) -> bool:
        return not (self.years or self.dates or self.units or self.terms)


def constraints(query: str) -> Constraints:
    """Temporal, unit and label constraints a cited row has to satisfy together."""
    prose = query or ""
    years = tuple(dict.fromkeys(match.group(1) for match in YEAR_RE.finditer(prose)))
    dates = tuple(
        dict.fromkeys(f"{m.group(1)}.{m.group(2)}.{m.group(3)}" for m in DATE_RE.finditer(prose))
    )
    lower = prose.casefold().replace("ё", "е")
    units = tuple(
        names[0]
        for names, _ in UNIT_FAMILIES
        if any(_has_unit(lower, alias) for alias in names)
    )
    terms = tuple(
        dict.fromkeys(
            re.sub(r"\s+", " ", quoted).strip().casefold()
            for quoted in QUOTED_RE.findall(prose)
            if len(quoted.strip()) >= 3
        )
    )
    return Constraints(years=years, dates=dates, units=units, terms=terms)


def _has_unit(text: str, alias: str) -> bool:
    stem = alias.casefold().replace("ё", "е")
    left = r"(?<![а-яa-z0-9])"
    if len(stem) <= 2:
        pattern = left + re.escape(stem) + r"(?![а-яa-z0-9])"
    else:
        pattern = left + re.escape(stem)
    return re.search(pattern, text) is not None


def _unit_ok(row: str, unit: str) -> bool:
    """A row without a unit cell cannot contradict the question; a different unit can."""
    lower = row.casefold().replace("ё", "е")
    for names, aliases in UNIT_FAMILIES:
        if names[0] != unit:
            continue
        if not any(_has_unit(lower, alias) for _, family in UNIT_FAMILIES for alias in family):
            return True
        return any(_has_unit(lower, alias) for alias in aliases)
    return True


def _date_set(text: str) -> set[str]:
    return {
        f"{m.group(1)}.{m.group(2)}.{m.group(3)}" for m in DATE_RE.finditer(text or "")
    }


def _plain_row(row: str) -> str:
    return TAG_RE.sub(" ", row)


def _term_hits(row: str, terms: Sequence[str]) -> int:
    lower = _plain_row(row).casefold().replace("ё", "е")
    return sum(
        1
        for term in terms
        if re.sub(r"\s+", " ", term).strip() in lower
    )


def _required_terms(terms: Sequence[str]) -> int:
    return len(terms)


def _rows(texts: Sequence[str]) -> list[str]:
    """Table rows, or whole fragments when there is no table."""
    out: list[str] = []
    for text in texts:
        rows = ROW_RE.findall(text)
        if rows:
            out.extend(rows)
        elif text.strip():
            out.append(text)
    return out


def _candidate_rows(candidates: Mapping[str, str]) -> list[tuple[str, str]]:
    return [
        (chunk_id, row)
        for chunk_id, text in candidates.items()
        if text
        for row in _rows([text])
    ]


def _row_supports(row: str, numbers: set[str], query: Constraints) -> bool:
    row_numbers = number_set(row)
    if not numbers <= row_numbers:
        return False
    if query.dates:
        have_dates = _date_set(row)
        if not all(day in have_dates for day in query.dates):
            return False
    if query.years:
        have_years = {match.group(1) for match in YEAR_RE.finditer(row)}
        if not have_years & set(query.years):
            return False
    if query.units and not all(_unit_ok(row, unit) for unit in query.units):
        return False
    return not (
        query.terms and _term_hits(row, query.terms) < _required_terms(query.terms)
    )


def _cells(row: str) -> list[tuple[str, str, str]]:
    """(tag, attrs, visible text) of every cell in a row."""
    return [
        (match.group("tag").lower(), match.group("inner"), TAG_RE.sub(" ", match.group("inner")))
        for match in CELL_RE.finditer(row)
    ]


def _header_labels(cells: Sequence[tuple[str, str, str]]) -> list[str]:
    labels: list[str] = []
    for _, attrs, cell_text in cells:
        span = re.search(r'colspan\s*=\s*"?\s*(\d+)', attrs, re.IGNORECASE)
        labels.extend([cell_text] * (int(span.group(1)) if span else 1))
    return labels


def _column_supports(number: str, query: Constraints, text: str) -> bool:
    """A value under a year/date column of a wide table, not necessarily in its row."""
    rows = ROW_RE.findall(text)
    if not rows:
        return False
    headers: list[list[str]] = []
    body: list[str] = []
    for row in rows:
        cells = _cells(row)
        if not cells:
            continue
        temporal = all(
            YEAR_RE.search(cell_text)
            or DATE_RE.search(cell_text)
            or cell_text.strip().casefold() in {"всего", "итого"}
            for _, _, cell_text in cells
        )
        if all(tag == "h" for tag, _, _ in cells) or temporal or not headers:
            headers.append(_header_labels(cells))
        body.append(row)
    if not headers or not body:
        return False
    for row in body:
        cells = _cells(row)
        if not any(number in number_set(cell_text) for _, _, cell_text in cells):
            continue
        width = len(cells)
        for header in headers:
            values = header * width if len(header) == 1 else header
            offset = max(0, width - len(values))
            for index, (_, _, cell_text) in enumerate(cells):
                if number not in number_set(cell_text):
                    continue
                # A malformed row can have more cells than its header. Try both the
                # direct column and the shifted one instead of assuming where the
                # missing cells are.
                for column in {index, index - offset}:
                    label = values[column] if 0 <= column < len(values) else ""
                    if query.dates and not (_date_set(label) & set(query.dates)):
                        continue
                    if query.years and not (
                        {match.group(1) for match in YEAR_RE.finditer(label)}
                        & set(query.years)
                    ):
                        continue
                    if any(
                        not _unit_ok(label + " " + row, unit) for unit in query.units
                    ):
                        continue
                    if query.terms and _term_hits(
                        label + " " + row, query.terms
                    ) < len(query.terms):
                        continue
                    return True
    return False


def _query_numbers(query: Constraints) -> set[str]:
    """Numbers that are constraints, not values: the year and the parts of a date."""
    out = set(query.years)
    for date in query.dates:
        out |= number_set(date.replace(".", " ").replace("/", " ").replace("-", " "))
    return out


def _chunk_supports(
    numbers: set[str], query: Constraints, rows: Sequence[str], text: str
) -> bool:
    """Every value needs a row of this chunk that also carries the query constraints.

    A period is often in a caption or a header row, not in the body row that holds the
    value. When the chunk has one year/date, the period constraint is satisfied at the
    chunk level and the body row only has to carry the term and the unit. With several
    years/dates the column or the row itself must resolve which period the number
    belongs to; otherwise a neighbouring year would pass.
    """
    if query.years and not (set(query.years) & number_set(text)):
        return False
    if query.dates and not all(date in _date_set(text) or date in text for date in query.dates):
        return False
    multi_period = len(set(YEAR_RE.findall(text))) > 1 or len(_date_set(text)) > 1
    row_demand = (
        query
        if multi_period
        else Constraints(units=query.units, terms=query.terms)
    )
    required = numbers - _query_numbers(query)
    for number in required:
        if any(
            number in number_set(row) and _row_supports(row, {number}, row_demand)
            for row in rows
        ):
            continue
        if _column_supports(number, query, text):
            continue
        return False
    return True


def _supporting_chunk(
    numbers: set[str], query: Constraints, candidates: Sequence[tuple[str, str]]
) -> tuple[str, str] | None:
    best: tuple[str, str] | None = None
    by_chunk: dict[str, str] = {}
    for chunk_id, row in candidates:
        by_chunk.setdefault(chunk_id, "")
        by_chunk[chunk_id] += "\n" + row
    for chunk_id, text in by_chunk.items():
        rows = _rows([text])
        if _chunk_supports(numbers, query, rows, text) and (
            best is None or len(text) < len(best[1])
        ):
            best = (chunk_id, text)
    return best


def verify_evidence(
    text: str,
    cited_texts: Sequence[str],
    *,
    query: str,
    candidates: Mapping[str, str] | None = None,
) -> Verification:
    """Drop sentences whose numbers and query constraints do not meet in one row."""
    demand = constraints(query)
    if demand.empty:
        return Verification(text=text)
    cited_rows = [("", row) for row in _rows(cited_texts)]
    shown_rows = _candidate_rows(candidates or {})
    kept: list[str] = []
    unsupported: list[str] = []
    added: list[str] = []
    dropped = 0
    for sentence in re.split(r"(?<=[.!?…])\s+(?=[А-ЯЁA-Z0-9«\"“])|\n{2,}", text):
        sentence = sentence.strip()
        if not sentence:
            continue
        numbers = sentence_numbers(sentence)
        values = {number for number in numbers if number not in set(demand.years)}
        if len(values) > 1:
            # A comparison sentence can legitimately span two years. The row contract is
            # for the one-value answer that a table question asks for.
            kept.append(sentence)
            continue
        if not numbers or _chunk_supports(
            numbers, demand, [row for _, row in cited_rows], "\n".join(cited_texts)
        ):
            kept.append(sentence)
            continue
        chosen = _supporting_chunk(numbers, demand, shown_rows)
        if chosen is None:
            dropped += 1
            unsupported.append(" ".join(sorted(numbers)))
            continue
        chunk_id, _ = chosen
        kept.append(_cite(sentence, chunk_id))
        if chunk_id not in added:
            added.append(chunk_id)
    return Verification(
        text=" ".join(kept).strip(),
        unsupported=tuple(unsupported),
        dropped_sentences=dropped,
        added_citations=tuple(added),
    )


__all__ = ["Constraints", "constraints", "verify_evidence"]
