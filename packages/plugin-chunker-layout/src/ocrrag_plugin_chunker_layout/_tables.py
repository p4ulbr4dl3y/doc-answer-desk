"""HTML table parsing, splitting, repeated headers, and TableData rendering."""

from __future__ import annotations

import re
from collections.abc import Sequence

from ._counter import _Counter
from ._render import render_tables_to_html
from ._text import _pack_pieces, _split_text

ROW_RE = re.compile(r"<tr\b[^>]*>.*?</tr>", re.IGNORECASE | re.DOTALL)
CELL_RE = re.compile(
    r"<t(?P<tag>[dh])\b(?P<attrs>[^>]*)>(?P<inner>.*?)</t(?P=tag)>",
    re.IGNORECASE | re.DOTALL,
)
TR_OPEN_RE = re.compile(r"<tr\b[^>]*>", re.IGNORECASE)
HEAD_RE = re.compile(r"<thead\b[^>]*>.*?</thead>", re.IGNORECASE | re.DOTALL)
OPEN_TABLE_RE = re.compile(r"<table\b[^>]*>", re.IGNORECASE)
TABLE_BLOCK_RE = re.compile(r"<table\b[^>]*>.*?</table\s*>", re.IGNORECASE | re.DOTALL)
CAPTION_RE = re.compile(r"<caption\b[^>]*>.*?</caption>", re.IGNORECASE | re.DOTALL)

TR_CLOSE = "</tr>"
TABLE_CLOSE = "</table>"
# A boundary, not a heuristic: the longest leading run of rows `_repeated_header` may treat as a
# repeated header. Without it a table whose rows all look alike would lose body rows as "header".
MAX_REPEATED_HEADER_ROWS = 5
# A boundary too: the repeated header never takes more than this share of the chunk budget.
HEADER_BUDGET_DIVISOR = 2

# Lossless markup splitting: matches complete HTML tags, non-< text runs, or a bare <.
# Guarantees "".join(MARKUP_RE.findall(text)) == text without losing unpaired '<'.
MARKUP_RE = re.compile(r"<[a-zA-Z/!][^>]*>|[^<]+|<")


def _content(text: str) -> str:
    """Visible text with tags and whitespace removed: the part that must never be lost."""
    return re.sub(r"<[^>]*>|\s+", "", text)


def _close_dangling_row(text: str) -> str:
    """Close the last <tr> OCR left unterminated, i.e. insert </tr> before </table>."""
    lower = text.lower()
    last_close = lower.rfind("</tr>")
    last_open = lower.rfind("<tr")
    if last_open <= last_close:
        return text
    table_close = lower.rfind("</table>")
    if table_close < last_open:
        return text
    return text[:table_close] + "</tr>" + text[table_close:]


def _span(attrs: str, attribute: str = r"(?:rowspan|colspan)") -> int:
    """Declared span of a cell (`rowspan`, `colspan`, or either), `1` when absent."""
    match = re.search(rf"\b{attribute}\s*=\s*[\"']?\s*(\d+)", attrs, re.IGNORECASE)
    return int(match.group(1)) if match is not None else 1


def count_table_columns(row_html: str) -> int:
    """Total columns in a row taking colspan into account."""
    total = 0
    matches = list(CELL_RE.finditer(row_html))
    for match in matches:
        total += _span(match.group("attrs"), "colspan")
    return total or len(matches)


def _row_key(row: str) -> str:
    """Comparable row identity: cell boundaries preserved with \\x1f, full-width folded to ASCII."""
    with_delims = re.sub(r"</t[dh]>", "\x1f", row, flags=re.IGNORECASE)
    text = re.sub(r"<[^>]+>", " ", with_delims)
    text = "".join(
        chr(ord(char) - 0xFEE0) if 0xFF01 <= ord(char) <= 0xFF5E else char for char in text
    )
    cells = ["".join(cell.split()).casefold() for cell in text.split("\x1f")]
    return "\x1f".join(cells)


def _repeated_header(text: str, previous: str) -> tuple[str, int] | None:
    """`text` without the leading rows that repeat `previous`'s header, plus their count."""
    rows = list(ROW_RE.finditer(text))
    previous_rows = list(ROW_RE.finditer(previous))
    if not rows or not previous_rows:
        return None
    first = rows[0].group(0)
    if "<th" not in first.lower() and len(CELL_RE.findall(first)) < 2:
        return None
    limit = min(len(rows) - 1, len(previous_rows), MAX_REPEATED_HEADER_ROWS)
    matched = 0
    for index in range(limit):
        if _row_key(rows[index].group(0)) != _row_key(previous_rows[index].group(0)):
            break
        matched = index + 1
    if matched == 0:
        return None

    prefix = text[: rows[0].start()]
    suffix = text[rows[matched].start() :]
    cut_region = text[rows[0].start() : rows[matched].start()]

    # Preserve </thead> and <tbody> if they were cut out between the rows
    thead_close_match = re.search(r"</thead\s*>", cut_region, re.IGNORECASE)
    tbody_open_match = re.search(r"<tbody\b[^>]*>", cut_region, re.IGNORECASE)

    mid = ""
    if re.search(r"<thead\b[^>]*>", prefix, re.IGNORECASE) and not re.search(
        r"</thead\s*>", prefix, re.IGNORECASE
    ):
        if thead_close_match:
            mid += thead_close_match.group(0)
        else:
            mid += "</thead>"
    if tbody_open_match and not re.search(r"<tbody\b[^>]*>", suffix, re.IGNORECASE):
        mid += tbody_open_match.group(0)

    return prefix + mid + suffix, matched


def _header_split(rows: Sequence[str], budget: int, counter: _Counter) -> tuple[str, list[str]]:
    """Leading rows that name the columns, and the body after them."""
    depth = 0
    while depth < len(rows) and "<th" in rows[depth].lower():
        depth += 1
    if not depth:
        cells = list(CELL_RE.finditer(rows[0]))
        spans = [_span(cell["attrs"]) for cell in cells]
        rowspans = [_span(cell["attrs"], "rowspan") for cell in cells]
        if (
            len(cells) < 2
            or len([span for span in spans if span > 1]) < 2
            or not all(_content(cell.group(0)) for cell in cells)
        ):
            return "", list(rows)
        depth = min(len(rows) - 1, max(rowspans))
    if depth >= len(rows):
        depth = len(rows) - 1
    limit = max(1, budget // HEADER_BUDGET_DIVISOR)
    header = list(rows[:1])
    for row in rows[1:depth]:
        if counter.count("".join([*header, row])) > limit:
            break
        header.append(row)
    return "".join(header), list(rows[len(header) :])


def _cell_rows(
    opening: str,
    cell: re.Match[str],
    wrapper: str,
    suffix: str,
    budget: int,
    counter: _Counter,
    chars_per_token: float | None,
    max_chars: int = 0,
) -> list[str] | None:
    """One over-budget cell -> rows that each still fit the budget."""
    tag = f"<t{cell['tag']}{cell['attrs']}>"
    close = f"</t{cell['tag']}>"
    inner = cell["inner"]
    overhead = counter.count(wrapper + opening + tag + close + TR_CLOSE + suffix)
    inner_budget = budget - overhead
    rows: list[str] = []
    for _ in range(8):
        if inner_budget <= 0:
            return None
        pieces = (
            _split_markup(inner, inner_budget, counter, chars_per_token, max_chars=max_chars)
            if "<" in inner
            else _split_text(inner, inner_budget, counter, chars_per_token, max_chars=max_chars)
        )
        rows = [opening + tag + piece + close + TR_CLOSE for piece in pieces]
        over = max(counter.count(wrapper + row + suffix) for row in rows) - budget
        if over <= 0 and (
            max_chars <= 0 or all(len(wrapper + row + suffix) <= max_chars for row in rows)
        ):
            return rows
        inner_budget -= max(1, over)
    return None


def _row_to_rows(
    row: str,
    wrapper: str,
    suffix: str,
    budget: int,
    counter: _Counter,
    chars_per_token: float | None,
    max_chars: int = 0,
) -> list[str] | None:
    """A row that does not fit -> one or more balanced <tr> rows."""
    open_tag = TR_OPEN_RE.match(row)
    cells = list(CELL_RE.finditer(row))
    if open_tag is None or not cells:
        return None
    if _content("".join(cell.group(0) for cell in cells)) != _content(row):
        return None
    opening = open_tag.group(0)
    rows: list[str] = []
    current: list[str] = []
    for cell in cells:
        candidate = opening + "".join(current) + cell.group(0) + TR_CLOSE
        over_budget = counter.count(wrapper + candidate + suffix) > budget or (
            max_chars > 0 and len(wrapper + candidate + suffix) > max_chars
        )
        if current and over_budget:
            rows.append(opening + "".join(current) + TR_CLOSE)
            current = []
            candidate = opening + cell.group(0) + TR_CLOSE
            over_budget = counter.count(wrapper + candidate + suffix) > budget or (
                max_chars > 0 and len(wrapper + candidate + suffix) > max_chars
            )
        if not current and over_budget:
            pieces = _cell_rows(
                opening,
                cell,
                wrapper,
                suffix,
                budget,
                counter,
                chars_per_token,
                max_chars=max_chars,
            )
            if pieces is None:
                return None
            rows.extend(pieces)
            continue
        current.append(cell.group(0))
    if current:
        rows.append(opening + "".join(current) + TR_CLOSE)
    if _content("".join(rows)) != _content(row):
        return None
    if any(
        counter.count(wrapper + row_text + suffix) > budget
        or (max_chars > 0 and len(wrapper + row_text + suffix) > max_chars)
        for row_text in rows
    ):
        return None
    return rows


def _table_parts(
    prefix: str,
    header: str,
    body: Sequence[str],
    budget: int,
    counter: _Counter,
    chars_per_token: float | None,
    max_chars: int = 0,
) -> list[str] | None:
    wrapper = prefix + header
    rows: list[str] = []
    for row in body:
        fits = counter.count(wrapper + row + "</table>") <= budget and (
            max_chars <= 0 or len(wrapper + row + "</table>") <= max_chars
        )
        if fits:
            rows.append(row)
            continue
        pieces = _row_to_rows(
            row, wrapper, "</table>", budget, counter, chars_per_token, max_chars=max_chars
        )
        if pieces is None:
            return None
        rows.extend(pieces)

    parts: list[str] = []
    current: list[str] = []
    for row in rows:
        candidate = wrapper + "".join(current) + row + "</table>"
        over_budget = counter.count(candidate) > budget or (
            max_chars > 0 and len(candidate) > max_chars
        )
        if current and over_budget:
            parts.append(wrapper + "".join(current) + "</table>")
            current = []
        current.append(row)
    if current:
        parts.append(wrapper + "".join(current) + "</table>")
    if any(
        counter.count(part) > budget or (max_chars > 0 and len(part) > max_chars) for part in parts
    ):
        return None
    return parts


def _split_table(
    text: str,
    budget: int,
    counter: _Counter,
    chars_per_token: float | None,
    max_chars: int = 0,
    *,
    one_row: bool = False,
) -> list[str] | None:
    """Rows stay whole; a declared header repeats in every part, captions preserved."""
    if one_row:
        from ._rows import _table_row_parts

        return _table_row_parts(text, budget, counter, max_chars=max_chars)
    text = _close_dangling_row(text)
    rows = [match.group(0) for match in ROW_RE.finditer(text)]
    if len(rows) < 2:
        return None

    caption_match = CAPTION_RE.search(text)
    caption = caption_match.group(0) if caption_match else ""
    if _content(caption + "".join(rows)) != _content(text) and _content(
        "".join(rows) + caption
    ) != _content(text):
        return None

    head = HEAD_RE.search(text)
    if head is not None:
        header = head.group(0)
        body = [match.group(0) for match in ROW_RE.finditer(text[head.end() :])]
    else:
        header, body = _header_split(rows, budget, counter)
    if not body:
        return None

    open_tag = OPEN_TABLE_RE.match(text)
    open_table = open_tag.group(0) if open_tag else "<table>"

    # Repeat caption with header if it fits in header budget
    header_budget = max(1, budget // HEADER_BUDGET_DIVISOR)
    if caption and counter.count(open_table + caption + header) <= header_budget:
        prefix = open_table + caption
        parts = _table_parts(
            prefix, header, body, budget, counter, chars_per_token, max_chars=max_chars
        )
    else:
        prefix = open_table
        parts = _table_parts(
            prefix, header, body, budget, counter, chars_per_token, max_chars=max_chars
        )
        if parts and caption:
            # Add caption to the first part
            parts[0] = parts[0][: len(open_table)] + caption + parts[0][len(open_table) :]

    if parts is None and header:
        parts = _table_parts(
            open_table, "", rows, budget, counter, chars_per_token, max_chars=max_chars
        )
        if parts and caption:
            parts[0] = parts[0][: len(open_table)] + caption + parts[0][len(open_table) :]
    return parts


def _row_segments(text: str) -> list[tuple[bool, str]]:
    """Markup units grouped into (is_row, segment); <tr>...</tr> is never broken."""
    segments: list[tuple[bool, str]] = []
    current: list[str] = []
    in_row = False
    for unit in MARKUP_RE.findall(text):
        if not in_row and TR_OPEN_RE.fullmatch(unit):
            if current:
                segments.append((False, "".join(current)))
                current = []
            in_row = True
        current.append(unit)
        if in_row and unit.lower() == TR_CLOSE:
            segments.append((True, "".join(current)))
            current = []
            in_row = False
    if current:
        segments.append((in_row, "".join(current)))
    return segments


def _as_row(piece: str, *, complete: bool) -> str:
    """Re-open a fragment of a broken table row so it cannot start with </td>."""
    if not complete:
        return piece
    suffix = ""
    body = piece
    lower = body.lower()
    if lower.endswith(TABLE_CLOSE):
        body = body[: -len(TABLE_CLOSE)]
        suffix = TABLE_CLOSE
    if not body.lstrip().lower().startswith(("<tr", "<table")):
        body = "<tr>" + body
    if not body.rstrip().lower().endswith(TR_CLOSE):
        body += TR_CLOSE
    return body + suffix


def _split_markup(
    text: str,
    budget: int,
    counter: _Counter,
    chars_per_token: float | None,
    *,
    rows_atomic: bool = True,
    max_chars: int = 0,
) -> list[str]:
    """Tag-safe split for markup the structural rules refused."""
    if rows_atomic:
        segments = _row_segments(text)
    else:
        segments = [(False, unit) for unit in MARKUP_RE.findall(text)]
    pieces: list[str] = []
    for is_row, segment in segments:
        fits = counter.count(segment) <= budget and (max_chars <= 0 or len(segment) <= max_chars)
        if fits:
            pieces.append(segment)
            continue
        if not is_row:
            pieces.extend(
                _split_text(segment, budget, counter, chars_per_token, max_chars=max_chars)
            )
            continue
        row = segment
        suffix = ""
        if row.lower().endswith(TABLE_CLOSE):
            row = row[: -len(TABLE_CLOSE)]
            suffix = TABLE_CLOSE
        rows = _row_to_rows(row, "", suffix, budget, counter, chars_per_token, max_chars=max_chars)
        if rows is not None:
            rows[-1] += suffix
            pieces.extend(rows)
            continue

        complete = TABLE_CLOSE in text.lower()
        reserve = (
            counter.count("<tr>" + TR_CLOSE) + (counter.count(TABLE_CLOSE) if suffix else 0)
            if complete
            else 0
        )
        inner_budget = max(1, budget - reserve)
        raw = _split_markup(
            row, inner_budget, counter, chars_per_token, rows_atomic=False, max_chars=max_chars
        )
        wrapped = [_as_row(p, complete=complete) for p in raw]
        if suffix:
            wrapped[-1] += suffix
        for _ in range(8):
            over = max(counter.count(p) for p in wrapped) - budget
            if (
                over <= 0 and (max_chars <= 0 or all(len(p) <= max_chars for p in wrapped))
            ) or inner_budget <= 1:
                break
            inner_budget = max(1, inner_budget - max(1, over))
            raw = _split_markup(
                row, inner_budget, counter, chars_per_token, rows_atomic=False, max_chars=max_chars
            )
            wrapped = [_as_row(p, complete=complete) for p in raw]
            if suffix:
                wrapped[-1] += suffix
        if max(counter.count(p) for p in wrapped) > budget or (
            max_chars > 0 and any(len(p) > max_chars for p in wrapped)
        ):
            pieces.extend(raw)
        else:
            pieces.extend(wrapped)
    return _pack_pieces(pieces, budget, counter, max_chars=max_chars)


__all__ = [
    "CAPTION_RE",
    "CELL_RE",
    "HEADER_BUDGET_DIVISOR",
    "HEAD_RE",
    "MARKUP_RE",
    "MAX_REPEATED_HEADER_ROWS",
    "OPEN_TABLE_RE",
    "ROW_RE",
    "TABLE_CLOSE",
    "TR_CLOSE",
    "TR_OPEN_RE",
    "_as_row",
    "_cell_rows",
    "_close_dangling_row",
    "_content",
    "_header_split",
    "_repeated_header",
    "_row_key",
    "_row_segments",
    "_row_to_rows",
    "_span",
    "_split_markup",
    "_split_table",
    "_table_parts",
    "count_table_columns",
    "render_tables_to_html",
]
