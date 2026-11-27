"""Reader-facing Russian linguistics, prose normalization, and table analysis.

All language-specific vocabularies (function words, total-row keywords, Russian number/currency
scales) live here rather than in `ocrrag_core` (ARCH033), while stem/highlight mechanics
delegate to `ocrrag_core` so retrieval, citations, search, and document find share one stemmer.
"""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Final, Literal

from ocrrag_core import stem_overlap, word_stem

# Russian function words excluded from claim-evidence overlap so a citation highlights
# content words rather than "и", "в", "на", "по", "является".
FUNCTION_WORDS: Final[tuple[str, ...]] = (
    "и",
    "в",
    "во",
    "на",
    "по",
    "с",
    "со",
    "к",
    "ко",
    "о",
    "об",
    "обо",
    "от",
    "до",
    "из",
    "за",
    "для",
    "при",
    "про",
    "без",
    "над",
    "под",
    "у",
    "через",
    "после",
    "перед",
    "между",
    "а",
    "но",
    "да",
    "или",
    "либо",
    "ни",
    "не",
    "то",
    "что",
    "чтобы",
    "как",
    "когда",
    "если",
    "где",
    "чем",
    "ли",
    "бы",
    "же",
    "уже",
    "ещё",
    "тоже",
    "также",
    "только",
    "даже",
    "вот",
    "этот",
    "эта",
    "это",
    "эти",
    "тот",
    "та",
    "те",
    "такой",
    "такая",
    "такое",
    "такие",
    "весь",
    "вся",
    "всё",
    "все",
    "сам",
    "сама",
    "само",
    "сами",
    "свой",
    "своя",
    "своё",
    "свои",
    "его",
    "её",
    "их",
    "он",
    "она",
    "оно",
    "они",
    "мы",
    "вы",
    "я",
    "ты",
    "который",
    "которая",
    "которое",
    "которые",
    "был",
    "была",
    "было",
    "были",
    "быть",
    "есть",
    "является",
    "будут",
    "будет",
    "может",
    "могут",
    "должна",
    "должен",
    "должно",
    "должны",
    "причём",
    "однако",
    "поэтому",
    "потому",
    "так",
    "здесь",
    "там",
)
STOP_STEMS: Final[frozenset[str]] = frozenset(word_stem(word) for word in FUNCTION_WORDS)

_TRUNCATION_MARKER_RE: Final = re.compile(
    r"(?:\(|\[)\s*обрезано\s*(?:\)|\])", re.IGNORECASE | re.UNICODE
)
_LOOSE_PROSE_PUNCT_RE: Final = re.compile(r"\s+([.,;:!?])")
_SPACES_RE: Final = re.compile(r"[ \t]+")
_BLANK_LINES_RE: Final = re.compile(r"\n{3,}")

_NARROW_CHARS: Final = 16
_MARKS_RE: Final = re.compile(r"[\s.,%+−\-()\u00a0\u202f]+")
_SCALE_RE: Final = re.compile(
    r"(?:₽|руб|р\.|rub|usd|eur|\$|€|тыс|млн|млрд|трлн)(?:\s|\.|$)",
    re.IGNORECASE | re.UNICODE,
)
_MULTIPLIER_RE: Final = re.compile(r"млрд|трлн|млн|тыс", re.IGNORECASE | re.UNICODE)
_EMPTY_VALUE_RE: Final = re.compile(r"^(?:[—–-]|н/?д|нет)$", re.IGNORECASE | re.UNICODE)
_DIGITS_ONLY_RE: Final = re.compile(r"^\d+$")
_TOTAL_ROW_RE: Final = re.compile(
    r"^(?:итого|всего|итог|total)(?:\s+по\s+\S.*)?\s*:?$",
    re.IGNORECASE | re.UNICODE,
)


def evidence_overlap(
    claim: str, fragment: str
) -> tuple[tuple[tuple[int, int], ...], tuple[str, ...], bool, bool]:
    """Compute `(spans, terms, empty, trivial)` of `claim` words found in `fragment`."""
    return stem_overlap(claim, fragment, stop_stems=STOP_STEMS)


def clean_prose(text: str) -> str:
    """Normalize corner quotes, emphasis, and spacing on prose parts."""
    normalized = text.replace("\u300a", "\u00ab").replace("\u300b", "\u00bb").replace("**", "")
    lines = [
        _LOOSE_PROSE_PUNCT_RE.sub(r"\1", _SPACES_RE.sub(" ", line)).lstrip()
        for line in normalized.split("\n")
    ]
    return _BLANK_LINES_RE.sub("\n\n", "\n".join(lines))


def strip_truncation_marker(text: str) -> str:
    """Remove legacy `(обрезано)` / `[обрезано]` prompt markers from snippet text."""
    return _TRUNCATION_MARKER_RE.sub(" ", text).strip()


def _positive_count(raw: str | None) -> bool:
    return bool(raw and raw.isascii() and raw.isdecimal() and int(raw) > 0)


def answer_fragments_cut(text: str, attrs: Mapping[str, str]) -> bool:
    """Whether fragments sent to the model were truncated for this answer."""
    return (
        attrs.get("hits_text_truncated") == "true"
        or attrs.get("hits_truncated") == "true"
        or _positive_count(attrs.get("hits_truncated"))
        or "обрезано" in text.casefold()
    )


def table_numeric_cell(text: str) -> bool:
    """Whether a table cell holds a numeric quantity or missing-number placeholder."""
    value = text.strip()
    if not value:
        return False
    if _EMPTY_VALUE_RE.fullmatch(value):
        return True
    body = _MULTIPLIER_RE.sub(" ", value)
    body = _SCALE_RE.sub(" ", body)
    bare = _MARKS_RE.sub("", body)
    return bool(bare and _DIGITS_ONLY_RE.fullmatch(bare))


def is_total_row(cells: Sequence[tuple[str, int, int, bool]]) -> bool:
    """Whether any cell in a row labels a total/summary row."""
    return any(_TOTAL_ROW_RE.fullmatch(cell_text.strip()) for cell_text, _, _, _ in cells)


@dataclass(frozen=True)
class TableAnalysis:
    """Server-computed table layout, alignment, total-row, and cell-numeric metadata."""

    has_header: bool
    total_rows: tuple[int, ...]
    column_aligns: tuple[Literal["left", "right"], ...]
    column_kinds: tuple[Literal["hug", "flow"], ...]
    slack_column: int | None
    numeric_cells: tuple[tuple[bool, ...], ...]


def _cell_starts(
    rows: Sequence[Sequence[tuple[str, int, int, bool]]],
) -> tuple[list[list[int]], int]:
    occupied: set[tuple[int, int]] = set()
    starts: list[list[int]] = []
    width = 0
    for row_idx, row in enumerate(rows):
        row_starts: list[int] = []
        col = 0
        for _, colspan, rowspan, _ in row:
            while (row_idx, col) in occupied:
                col += 1
            cs = max(1, colspan)
            rs = max(1, rowspan)
            for dr in range(rs):
                for dc in range(cs):
                    occupied.add((row_idx + dr, col + dc))
            row_starts.append(col)
            width = max(width, col + cs)
            col += cs
        starts.append(row_starts)
    return starts, width


def _has_header(
    rows: Sequence[Sequence[tuple[str, int, int, bool]]], starts: list[list[int]]
) -> bool:
    if len(rows) < 2:
        return False
    first = rows[0]
    if any(header for _, _, _, header in first):
        return True
    non_empty = [cell_text.strip() for cell_text, _, _, _ in first if cell_text.strip()]
    if not non_empty or any(table_numeric_cell(cell_text) for cell_text in non_empty):
        return False
    named_cols: set[int] = set()
    for at, (cell_text, colspan, _, _) in enumerate(first):
        if not cell_text.strip():
            continue
        col = starts[0][at]
        for dc in range(max(1, colspan)):
            named_cols.add(col + dc)
    col_values: dict[int, bool] = {}
    for row_idx in range(1, len(rows)):
        for at, (cell_text, colspan, _, _) in enumerate(rows[row_idx]):
            if not cell_text.strip():
                continue
            is_num = table_numeric_cell(cell_text)
            col = starts[row_idx][at]
            for dc in range(max(1, colspan)):
                target = col + dc
                col_values[target] = col_values.get(target, True) and is_num
    return any(col_values.get(col) is True for col in named_cols)


def analyze_table_rows(rows: Sequence[Sequence[tuple[str, int, int, bool]]]) -> TableAnalysis:
    """Compute header, total rows, alignments, widths, slack column, and per-cell numeric flags."""
    if not rows:
        return TableAnalysis(
            has_header=False,
            total_rows=(),
            column_aligns=(),
            column_kinds=(),
            slack_column=None,
            numeric_cells=(),
        )
    starts, width = _cell_starts(rows)
    has_header = _has_header(rows, starts)
    total_rows = tuple(idx for idx, row in enumerate(rows) if is_total_row(row))
    total_set = set(total_rows)
    head_count = 1 if has_header else 0

    col_texts: list[list[str]] = [[] for _ in range(width)]
    align_votes: list[list[bool]] = [[] for _ in range(width)]
    word_counts = [0] * width
    numeric_cells: list[tuple[bool, ...]] = []

    for row_idx, row in enumerate(rows):
        row_nums: list[bool] = []
        for at, (cell_text, colspan, _, is_header) in enumerate(row):
            is_num = table_numeric_cell(cell_text)
            row_nums.append(is_num)
            if colspan > 1:
                continue
            col = starts[row_idx][at]
            stripped = cell_text.strip()
            col_texts[col].append(cell_text)
            if stripped:
                if not is_num:
                    word_counts[col] += 1
                if row_idx >= head_count and row_idx not in total_set and not is_header:
                    align_votes[col].append(is_num)
        numeric_cells.append(tuple(row_nums))

    column_kinds: tuple[Literal["hug", "flow"], ...] = tuple(
        "hug"
        if not (says := [t.strip() for t in texts if t.strip()])
        or all(len(t) <= _NARROW_CHARS for t in says)
        else "flow"
        for texts in col_texts
    )
    column_aligns: tuple[Literal["left", "right"], ...] = tuple(
        "right" if votes and all(votes) else "left" for votes in align_votes
    )
    slack_column: int | None = None
    for col in range(width):
        if word_counts[col] == 0:
            continue
        longest_col = max((len(t.strip()) for t in col_texts[col]), default=0)
        if slack_column is None:
            slack_column = col
            continue
        longest_best = max((len(t.strip()) for t in col_texts[slack_column]), default=0)
        if word_counts[col] > word_counts[slack_column] or (
            word_counts[col] == word_counts[slack_column] and longest_col > longest_best
        ):
            slack_column = col

    return TableAnalysis(
        has_header=has_header,
        total_rows=total_rows,
        column_aligns=column_aligns,
        column_kinds=column_kinds,
        slack_column=slack_column,
        numeric_cells=tuple(numeric_cells),
    )


__all__ = [
    "FUNCTION_WORDS",
    "STOP_STEMS",
    "TableAnalysis",
    "analyze_table_rows",
    "answer_fragments_cut",
    "clean_prose",
    "evidence_overlap",
    "is_total_row",
    "strip_truncation_marker",
    "table_numeric_cell",
]
