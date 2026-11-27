"""The passage a citation shows: a window around the sentence that cited it.

A citation travels with a piece of text, not with a page: the reader checks one sentence of
the claim against one passage of the source. Chopping the chunk's head at a fixed count was
cheap and wrong twice over - the chunk starts where the previous one ended, so the citing
sentence is often past that count, and the panel then printed "no word matches" against a
prefix that could not contain the words. The window is chosen from the sentence that cited
the chunk, so the quote always contains what it is quoted for.

The cut stays bounded: the answerer's window is what the model saw, this is what the reader
checks, and a citation has to survive a session log, an API response and a scroll box.

Both windows are cut from plain text (`plain_text`), never from the stored markup: a chunk
of a table is `<td>` soup, and a 220-character window spent on tags shows the reader none of
the words it claims to have found. A table stays rows in that text, so a window over one
still says which number stood under which heading.
"""

from __future__ import annotations

import re
from collections.abc import Sequence
from typing import Final

from .plain import (
    CELL_DIVIDER,
    ROW_MARK,
    plain_text,
    strip_context_prefix,
    table_head,
    table_rows,
    tables_of,
)
from .types import TableData, TableRowWindow

SNIPPET_CHARS: Final = 600
# Punctuation, not a translated string; escaped so the core stays ASCII-only (ARCH033).
ELLIPSIS: Final = "\u2026"

# A sentence, a table row, a heading: a unit is short enough to be a citation's context and
# long enough that cutting between two of them never splits a word.
_UNIT_RE: Final = re.compile(r"[^.!?\u2026\n]+(?:[.!?\u2026]+|\n|$)")
_WORD_RE: Final = re.compile(r"\w+", re.UNICODE)
# A word, cut to the part two spellings of it must share to be the same word: the first
# four letters of the word with its last letter off. Russian inflects the end of a word and
# leaves the beginning alone, so dropping one letter on each side of the four is what makes
# "арендная" and "аренда" meet at "арен", and "поставками" and "поставка" at "пост".
#
# What was wrong before: four letters of the word *as typed*. A word and its own adjective
# then landed on different stems - "аренд" against "арен" - and a query for "арендная плата"
# matched a passage the screen could not mark. That is the same defect one level up from the
# one this module already fixed for quotations: the comparison must happen on the part the
# spellings share, not on the part that happens to come first.
#
# `ё` is `е`: a document typed with the wrong key is the same word, and a search that says
# «ничего не нашлось» about a page the reader is looking at is the worst answer it can give.
# These two rules are the whole of the matching policy, and `apps/web/src/lib/match.ts`
# restates them character for character - a search row that the server called a match and
# the screen could not mark was the defect that made this one place instead of two (`e/ё`,
# ADR-0097).
STEM = 4
MIN_STEM_WORD = 5


def fold_yo(text: str) -> str:
    """`ё` as `е`: one word, two keys on the keyboard."""
    return text.casefold().replace("\u0451", "\u0435")


def word_stem(word: str) -> str:
    """The part of a word two spellings of it must share: `аренда` and `арендная` -> `арен`."""
    folded = fold_yo(word)
    if len(folded) < MIN_STEM_WORD:
        return folded
    if len(folded) > STEM:
        folded = folded[:-1]
    return folded[:STEM]


def _stems(text: str) -> set[str]:
    return {word_stem(word) for word in _WORD_RE.findall(text)}


def _line_start(text: str, pos: int, floor: int = 0) -> int:
    stop = text.rfind("\n", floor, pos)
    return floor if stop < 0 else stop + 1


def _is_table_line(text: str, pos: int) -> bool:
    return text[_line_start(text, pos) :].startswith(ROW_MARK)


def _starts_table(body: str, row_start: int) -> bool:
    """Whether `row_start` is the first line of a table rather than a row mid-table."""
    if row_start <= 0:
        return True
    prev_end = row_start - 1
    prev_start = _line_start(body, prev_end)
    return not body[prev_start:prev_end].startswith(ROW_MARK)


def _units(text: str) -> list[tuple[int, int]]:
    """Sentence-ish spans that carry text; a table row stays one span."""
    spans: list[tuple[int, int]] = []
    cursor = 0
    for line in text.splitlines(keepends=True):
        if line.startswith(ROW_MARK):
            if line.strip():
                spans.append((cursor, cursor + len(line)))
        else:
            for match in _UNIT_RE.finditer(line):
                if match.group().strip():
                    spans.append((cursor + match.start(), cursor + match.end()))
        cursor += len(line)
    return spans


def _head(text: str, limit: int) -> str:
    """The first `limit` characters, ending on a sentence if one is near the end."""
    if len(text) <= limit:
        return text.strip()
    head = text[:limit]
    # A sentence end reads as a passage cut; a word end reads as a word cut in half.
    # Abbreviations inside a table row (`руб.`, `К.`) are cell text, never sentence ends.
    for mark in (". ", "! ", "? ", "\u2026 ", "\n"):
        pos = len(head)
        while True:
            stop = head.rfind(mark, 0, pos)
            if stop < limit // 2:
                break
            if mark != "\n" and _is_table_line(head, stop):
                pos = stop
                continue
            if mark == "\n":
                return head[:stop].rstrip() + ELLIPSIS
            if mark == "\u2026 ":
                return head[: stop + 1].rstrip()
            return head[: stop + 1].rstrip() + ELLIPSIS
    stop = head.rfind(" ")
    if stop >= limit // 2:
        head = head[:stop]
    if _is_table_line(head, len(head)):
        return head.rstrip(" .,;:-") + ELLIPSIS
    return head.rstrip(" ,;:-") + ELLIPSIS


def _match_offset(piece: str, claim: str) -> int | None:
    """Where the first word sharing a stem with the claim starts, if any."""
    wanted = _stems(claim)
    if not wanted:
        return None
    for word in _WORD_RE.finditer(piece):
        if word_stem(word.group()) in wanted:
            return word.start()
    return None


def has_match(text: str, claim: str) -> bool:
    """Whether the displayed plain-text window shares a word stem with the query."""
    return _match_offset(text, claim) is not None


def _around(piece: str, claim: str, limit: int) -> str:
    """A unit larger than the budget, cut around the words that matched it.

    A table row or a wall of OCR can be longer than a whole window. Cutting its head is
    the same mistake one level down - the head of a row is a column of numbers, and the
    match is at its other end.
    """
    offset = _match_offset(piece, claim) if claim else None
    if offset is None or offset < limit // 4:
        return _head(piece, limit)
    start = max(0, offset - limit // 5)
    while start > 0 and not piece[start - 1].isspace():
        start -= 1
    return ELLIPSIS + _head(piece[start:], limit)


def _best_unit(text: str, spans: Sequence[tuple[int, int]], claim: str) -> int | None:
    """The span sharing the most stems with the claim; ties go to the earliest."""
    wanted = _stems(claim)
    if not wanted:
        return None
    best: int | None = None
    best_score = 0
    for index, (start, end) in enumerate(spans):
        score = len(wanted & _stems(text[start:end]))
        if score > best_score:
            best, best_score = index, score
    return best


def citation_snippet(
    text: str,
    *,
    claim: str | None = None,
    limit: int = SNIPPET_CHARS,
) -> str:
    """A bounded window of `text` around the sentence that best matches `claim`.

    Without a claim - the core's auto-citations, where no sentence asked for the chunk -
    the head of the chunk is the window, cut at a word rather than mid-word.
    """
    body = plain_text(strip_context_prefix(text))
    if not body:
        return ""
    if len(body) <= limit:
        return body

    spans = _units(body)
    anchor = _best_unit(body, spans, claim) if claim else None
    if anchor is None:
        return _head(body, limit)

    first = last = anchor
    # Forward first: the sentence and what follows it is a passage; a window that only
    # reached backwards would show the reader the end of an argument they cannot finish.
    while last + 1 < len(spans) and spans[last + 1][1] - spans[first][0] <= limit:
        last += 1
    while first > 0 and spans[last][1] - spans[first - 1][0] <= limit:
        first -= 1

    if first == anchor and last == anchor and spans[anchor][1] - spans[anchor][0] > limit:
        # One unit larger than the whole budget: a table row, a wall of OCR. Cut inside it,
        # and cut around the words that matched when they are inside.
        piece = _around(body[spans[anchor][0] : spans[anchor][1]], claim or "", limit)
        return (ELLIPSIS if first > 0 and not piece.startswith(ELLIPSIS) else "") + piece

    quote = body[spans[first][0] : spans[last][1]].strip()
    if first > 0:
        quote = ELLIPSIS + quote
    if last < len(spans) - 1:
        quote = quote + ELLIPSIS
    return quote


# How much of the run-up a matched window keeps: enough for the half-sentence the words
# stand in, short enough that a four-line row cannot clip the words themselves.
LEAD_CHARS: Final = 120


def _table_window_cut(body: str, start: int, limit: int, row_limit: int) -> str | None:
    """Keep whole table rows when `limit` lands mid-row, completing a wide header or row."""
    end = start + limit
    if end >= len(body):
        return None
    line_start = _line_start(body, end, start)
    if not body[line_start:].startswith(ROW_MARK):
        return None
    complete = 0
    first_row_start: int | None = None
    pos = start
    while pos < line_start:
        nl = body.find("\n", pos, line_start)
        next_pos = line_start if nl < 0 else nl + 1
        if body[pos:].startswith(ROW_MARK):
            if first_row_start is None:
                first_row_start = pos
            complete += 1
        pos = next_pos
    anchor_row = first_row_start if first_row_start is not None else line_start
    min_rows = 2 if _starts_table(body, anchor_row) else 1
    if complete >= min_rows and line_start > start:
        return body[start : line_start - 1].rstrip() + ELLIPSIS
    cursor = line_start
    count = complete
    cap = min(len(body), start + row_limit)
    last_row_end: int | None = None
    while cursor < cap and count < min_rows:
        if not body[cursor:].startswith(ROW_MARK):
            break
        nl = body.find("\n", cursor)
        next_end = len(body) if nl < 0 else nl
        if next_end > cap:
            break
        count += 1
        last_row_end = next_end
        cursor = len(body) if nl < 0 else nl + 1
    if last_row_end is None:
        return None
    suffix = ELLIPSIS if last_row_end < len(body) else ""
    return body[start:last_row_end].rstrip() + suffix


def match_window(
    text: str,
    *,
    claim: str | None = None,
    limit: int = SNIPPET_CHARS,
) -> str:
    """A bounded window of `text` starting shortly before the first word that matched.

    The panel asks "which passage is this claim about" and gets a sentence window
    (`citation_snippet`). A search row asks a smaller question - "where are my words" - and
    has a smaller budget: four lines. A sentence window answers it badly, because a row
    cannot show a whole sentence and the words can sit at its far end, so the row would
    mark a match it clipped away. This window begins `LEAD_CHARS` before the first matched
    word (snapped back to a sentence start when one is right there), so the words are in
    the first two lines of anything that renders it, and `…` says the text continues.

    Without a word in common - dense retrieval answers whether or not the words are there -
    the window is the head of the chunk, which is the honest thing to show: nothing matched
    and the row belongs under "ближайшее по смыслу".
    """
    body = plain_text(strip_context_prefix(text))
    if not body:
        return ""
    if len(body) <= limit:
        return body

    row_limit = max(limit, SNIPPET_CHARS)
    offset = _match_offset(body, claim) if claim else None
    if offset is None:
        return _table_window_cut(body, 0, limit, row_limit) or _head(body, limit)

    start = max(0, offset - LEAD_CHARS)
    # Prefer a sentence start nearby: a window that opens mid-sentence reads as a mistake,
    # a window that opens after a full stop reads as a cut.
    if start > 0:
        # Only inside the lead: a sentence start further back would push the words down the
        # window, which is the defect this function exists to avoid.
        for mark in (". ", "! ", "? ", "\u2026 ", "\n"):
            pos = offset
            while True:
                stop = body.rfind(mark, start, pos)
                if stop < start:
                    break
                if mark != "\n" and _is_table_line(body, stop):
                    pos = stop
                    continue
                start = stop + len(mark)
                break
            else:
                continue
            break
    row_start = _line_start(body, offset)
    if body[row_start:].startswith(ROW_MARK) and offset - row_start <= row_limit // 2:
        start = min(start, row_start)
    # Never split a word on the way in.
    while 0 < start < len(body) and not body[start - 1].isspace():
        start -= 1
    tail = body[start:]
    if len(tail) <= limit:
        piece = tail.strip()
    else:
        piece = _table_window_cut(body, start, limit, row_limit) or _head(tail, limit)
    if start == 0:
        return piece
    if body[start - 1] == "\n" and piece.startswith(ROW_MARK):
        return ELLIPSIS + "\n" + piece
    return ELLIPSIS + piece


def _body_rows(table: TableData) -> tuple[tuple[str, ...], list[tuple[str, ...]]]:
    """The header of `table` and its body rows, each row printed the way the text prints it.

    Header and body are split by one rule (`plain.table_head`), and each row is printed by
    the same function that prints the whole table (`plain.table_rows`), so a row of the
    window is character for character the line the text shows - the client can print either
    and the reader cannot tell.
    """
    header = table_head(table)
    lines = table_rows_in_order(table)
    if header:
        return header, lines[1:]
    return (), lines


def table_rows_in_order(table: TableData) -> list[tuple[str, ...]]:
    """Every row of `table` as its cells, in the order and the shape the text prints them."""
    rows: list[tuple[str, ...]] = []
    for line in table_rows(table, marked=False):
        rows.append(tuple(line.split(CELL_DIVIDER)))
    return rows


def _spans(body: str, table: TableData) -> list[tuple[int, int]] | None:
    """Where each row of `table` sits in `body`, or `None` when a row is not in it.

    The rows of one table follow each other in the printed text, so each is found from the
    end of the one before it: an identical row earlier in the same chunk cannot claim a
    later position, and a caret is not needed to know where one row ended.
    """
    spans: list[tuple[int, int]] = []
    cursor = 0
    for cells in table_rows_in_order(table):
        line = ROW_MARK + CELL_DIVIDER.join(cells)
        start = body.find(line, cursor)
        if start < 0:
            return None
        spans.append((start, start + len(line)))
        cursor = start + len(line)
    return spans


def _window_lines(window: str) -> list[str]:
    """The whole lines of a printed window: a cut line at either end is not a row."""
    lines = window.split("\n")
    if not lines:
        return []
    first, last = lines[0], lines[-1]
    # The window is cut and then an ellipsis is put on it; a cut is a partial line and is
    # dropped, a whole line is a row and is kept.
    if first.startswith(ELLIPSIS):
        first = first[len(ELLIPSIS) :]
    if last.endswith(ELLIPSIS):
        last = last[: -len(ELLIPSIS)]
    if first and not lines[0].startswith(ROW_MARK):
        lines = lines[1:]
    elif lines:
        lines[0] = first
    if last and not last.startswith(ROW_MARK):
        lines = lines[:-1]
    elif lines:
        lines[-1] = last
    return [line for line in lines if line.startswith(ROW_MARK)]


def table_row_window(text: str, *, window: str) -> TableRowWindow | None:
    """The table rows the printed `window` shows, with their headings (ADR-0118).

    A fragment prints a window of plain text around the words that matched; when those words
    are in a table, the window shows several rows of it, and each row without its headings
    is a number under nothing - "307" under `Сумма` and "307" under `Пеня` are the same four
    characters. The structure is already in the chunk, so the rows the window shows can
    travel with it: no second retrieval, no second parse, no new index.

    `window` is what was printed (`match_window` or `citation_snippet`), so this function
    never guesses what the reader sees: the window is cut into lines, and a line that opens
    with the row mark and is printed in full is a row of the answer. A cut row is left out -
    half a record drawn as a grid row would invent values it does not have - and the text
    stays what the client prints when nothing is wholly inside the window.

    `None` when there is no honest window to send: the window did not come from this text,
    its lines are prose rather than rows, or no row of any table is wholly inside it.
    """
    body = plain_text(text)
    if not body or not window:
        return None
    shown = _window_lines(window)
    if not shown or shown[0] != shown[0].strip():
        return None
    if body.find("\n".join(shown)) < 0:
        return None
    for table in tables_of(text):
        spans = _spans(body, table)
        if spans is None:
            return None
        header, rows = _body_rows(table)
        lines = table_rows_in_order(table)
        offset = 1 if header else 0
        found: list[int] = []
        for line in shown:
            for index, cells in enumerate(lines[offset:], start=offset):
                if ROW_MARK + CELL_DIVIDER.join(cells) != line:
                    continue
                # A repeated row (a merged cell over two records) names its own position:
                # the search runs from the end of the row already claimed.
                if found and index <= found[-1]:
                    continue
                found.append(index)
                break
        covered = [index - offset for index in found]
        if not covered:
            continue
        return TableRowWindow(
            header=header,
            rows=tuple(rows[index] for index in covered),
            index=covered[0],
            total=len(rows),
        )
    return None


def has_table_row(text: str) -> bool:
    """Whether the text carries a table row, so a window of it can say so.

    A row prints as values divided by a mark (`plain.table_rows`), and a window cut across
    one reads as a sentence made of nouns and numbers. The caller needs to know which of the
    two it is before it prints the row as prose (ADR-0098).

    A row is a line that starts with the mark: the document prefix the pipeline prepends
    (`[Документ: X | Раздел: Y]`) carries the same mark mid-line, and reading it as a
    table row labels prose as «Строка таблицы».
    """
    return any(line.startswith(ROW_MARK) for line in text.splitlines())


__all__ = [
    "ELLIPSIS",
    "LEAD_CHARS",
    "SNIPPET_CHARS",
    "citation_snippet",
    "has_match",
    "has_table_row",
    "match_window",
    "table_row_window",
    "table_rows_in_order",
    "word_stem",
]
