"""Stored text as a reader reads it: markup out, a table row still a row.

OCR writes a page as inline markup (`<table><tr><td>`, `<br/>`, `&nbsp;`) because that is
how the engine reports a layout, not because a reader wants to see it. The core parses that
once into `TableData` (ADR-0031), but the chunk text and the block text keep the original
markup, and every screen that shows a passage used to strip it again with its own regexes.

This module is the one place that turns that markup into text, for three readers: the search
row's window, the citation's quote and the page block's paragraph. All three must say the
same thing - a row of a table is three values, so it stays three values separated by a
visible divider, and a paragraph is one run of words, so a break the column produced is not
kept as a line.

Pure and standard-library only: it runs on the ingest path as well as on the wire.
"""

from __future__ import annotations

import html
import re
from typing import Final

from .tables import parse_tables
from .types import Block, Document, TableData

# What separates two cells of a row. It has to survive a copy into another window, so it is
# a visible mark with non-breaking spaces around it rather than a tab or a run of spaces: a
# line that begins with a plain ` - ` reads as a bullet, and a row welded into one string
# ("20417+20418458-45818") reads as one number.
CELL_DIVIDER: Final = "\u00a0\u00b7\u00a0"

TAG_RE: Final = re.compile(r"</?[a-z][^>]*>", re.IGNORECASE)
BR_RE: Final = re.compile(r"<br\s*/?>", re.IGNORECASE)
TABLE_RE: Final = re.compile(r"<table\b[^>]*>.*?</table\s*>", re.IGNORECASE | re.DOTALL)
# A chunk cut inside a table has no `</table>` at all: the rows are still rows, and the
# tail after the last complete table is read as one.
ROW_START_RE: Final = re.compile(r"<tr\b", re.IGNORECASE)
_TOKEN_RE: Final = re.compile(r"<\s*/?\s*(?P<name>tr|td|th|br)\b[^>]*>|<[^>]*>", re.IGNORECASE)
# Anything inside a cell that is not structure: emphasis, spans, the engine's own marks.
_INNER_TAG_RE: Final = re.compile(r"^(?!<\s*/?\s*(?:tr|td|th|br)\b)<[^>]*>$", re.IGNORECASE)
# A heading sometimes arrives with its markdown marker still attached; the marker is
# notation, not a word.
HEADING_MARK_RE: Final = re.compile(r"(?m)^#{1,6}\s+")
SPACES_RE: Final = re.compile(r"[^\S\n]+")
BLANK_LINES_RE: Final = re.compile(r"\n{3,}")
# A space before a comma is the column boundary, not the language.
LOOSE_PUNCT_RE: Final = re.compile(r"[ \t]+([,.;:!?])")


def plain_markup(text: str) -> str:
    """`text` without markup: tags out, entities decoded, spaces collapsed.

    Line breaks are kept, because `<br/>` and the engine's own newlines are the only signal
    that separates a heading from the paragraph under it. Deciding whether a break is a
    new line of a paragraph or the start of a new one is the caller's job.
    """
    flat = BR_RE.sub("\n", text)
    flat = html.unescape(TAG_RE.sub(" ", flat)).replace("\u00a0", " ")
    flat = flat.replace("\u300a", "\u00ab").replace("\u300b", "\u00bb").replace("**", "")
    flat = SPACES_RE.sub(" ", flat)
    flat = HEADING_MARK_RE.sub("", flat)
    flat = LOOSE_PUNCT_RE.sub(r"\1", flat)
    lines = [line.strip() for line in flat.split("\n")]
    return BLANK_LINES_RE.sub("\n\n", "\n".join(lines)).strip()


def parse_fenced_code(raw: str) -> str | None:
    """Extract the body of a markdown fenced code block, or ``None`` if not fenced."""
    trimmed = raw.strip()
    if not trimmed.startswith("```") or not trimmed.endswith("```") or len(trimmed) < 6:
        return None
    newline = trimmed.find("\n")
    if newline < 0:
        return None
    inner = trimmed[newline + 1 : -3]
    if inner.endswith("\n"):
        inner = inner[:-1]
    return inner or None


# A row of a table is not a sentence, and a citation that prints one without saying so
# reads as one: "Наименование · Сумма · Арендная плата · 120 000" is four values of two
# columns, and nothing in that line says where one cell ended. Every row carries the same
# mark, so a reader - and a screen reader, and a copy into another window - can tell a row
# of a table from a line of prose (ADR-0098).
ROW_MARK: Final = "| "


def table_grid(table: TableData) -> list[list[str]]:
    """The table as a rectangle, each merged cell's value repeated over the area it covers.

    `rowspan`/`colspan` are stored as declared, so the rows of the data are not the rows of
    the table: the second reader-row of a two-row merge has no cell of its own. A grid is
    the only shape in which every row is a whole record.
    """
    covered: dict[tuple[int, int], str] = {}
    for row_index, row in enumerate(table.rows):
        column = 0
        for cell in row.cells:
            while (row_index, column) in covered:
                column += 1
            value = cell.text.strip().replace("\n", " ")
            for down in range(max(1, cell.rowspan)):
                for across in range(max(1, cell.colspan)):
                    covered[(row_index + down, column + across)] = value
            column += max(1, cell.colspan)
    width = max((column for _, column in covered), default=-1) + 1
    # A `rowspan` that reaches past the stored rows (a table continued on the next page)
    # covers rows this table does not have; the cells it does have are still its rows.
    return [
        [covered.get((row_index, column), "") for column in range(width)]
        for row_index in range(len(table.rows))
    ]


# What stands in a cell of the printed row. It is a non-breaking space, not a dash: a dash
# is the document's assertion that there was no number ("—", "н/д" are read as empties on
# the way in and are the adapter's vocabulary, ADR-0100), and a cell that merely says
# nothing must not borrow that assertion. A space would keep the column and vanish on the
# eye; NBSP keeps the column and is visibly a hole.
EMPTY_CELL: Final = "\u00a0"


def table_lines(table: TableData) -> list[list[str]]:
    """The table as rows of cells: an empty cell keeps its place, a trailing hole goes.

    The defect this holds shut: the cells of a row were joined with the empty ones dropped,
    so a date under «Срок оплаты» slid left into «Пеня» the moment the penalty of that month
    was blank - four headings over three values, and every one of them under the wrong
    name. An empty cell is a cell of its row, so it holds its place.

    The holes at the *end* of a row are dropped: a table narrower than its widest row has
    no last columns, and a row of holes where the table simply ended is not a record.
    """
    lines: list[list[str]] = []
    for values in table_grid(table):
        cells = list(values)
        while cells and not cells[-1]:
            cells.pop()
        if not cells:
            continue
        lines.append([value if value else EMPTY_CELL for value in cells])
    return lines


def table_rows(table: TableData, *, marked: bool = True) -> list[str]:
    """Every row of `table` as a line: its cells, divided, an empty cell holding its place.

    A merged cell repeats its value over the area it covers rather than leaving the rest
    blank: a fragment shows rows of one table, and a row whose heading was a `rowspan` above
    it read as a number under nothing. An empty cell stays for the same reason from the
    other side (ADR-0118, rule 3).
    """
    rows: list[str] = []
    for cells in table_lines(table):
        line = CELL_DIVIDER.join(cells)
        if line:
            rows.append(f"{ROW_MARK}{line}" if marked else line)
    return rows


def _split_tables(text: str) -> list[tuple[str, tuple[TableData, ...]]]:
    """`text` cut into prose and tables, in reading order.

    One walk, so that the words a reader sees and the tables a screen draws come from the
    same reading: a table closed in the source, a table still running where the chunk was
    cut, and the prose between them. `plain_text` and `tables_of` both read this walk, which
    is why a row of a fragment cannot land in one and be missing from the other.
    """
    parts: list[tuple[str, tuple[TableData, ...]]] = []
    position = 0
    for match in TABLE_RE.finditer(text):
        parts.append((plain_markup(text[position : match.start()]), ()))
        parts.append(("", parse_tables(match.group(0))))
        position = match.end()
    tail = text[position:]
    opening = ROW_START_RE.search(tail)
    if opening is None:
        parts.append((plain_markup(tail), ()))
        return parts
    parts.append((plain_markup(tail[: opening.start()]), ()))
    parts.append(("", parse_tables(_closed_table(tail[opening.start() :]))))
    return parts


def tables_of(text: str) -> list[TableData]:
    """Every table `text` carries, in reading order, whole or cut by the chunk budget.

    The same walk `plain_text` makes: a caller that needs the structure of the rows it
    prints does not parse the markup a second time and reach a different answer.
    """
    return [table for _, tables in _split_tables(text) for table in tables]


# A cell that says a value rather than a name, for the header rule below.
#
# `apps/web/src/lib/number.ts` answers this on screen with `readNumber`, which knows the
# units and the scale a document writes a number in. The core asks a smaller question -
# could this cell be the name of a column? - and it answers it without a vocabulary: a cell
# that carries no word carries a value. "307", "12,5 %", "(12 000)", a dash and the row of
# dots under a bar are all values; "Сумма", "Показатель", "шт." are names. Which words a
# document writes where a number would have stood is the document's business and the
# adapter's vocabulary, not the core's (ADR-0056, ARCH033).
#
# What that costs: a table whose body writes a unit in every cell ("120 000 руб.") reads as
# a table of names, gets no header row, and prints exactly as it printed before this rule
# existed. Nothing regresses; the tables whose numbers are bare get the headings they lacked.
_LETTER_RE: Final = re.compile(r"[^\W\d_]", re.UNICODE)


def _says_value(cell: str) -> bool:
    """Whether `cell` could stand in a column of values rather than name one."""
    text = cell.strip()
    return bool(text) and not _LETTER_RE.search(text)


def table_head(table: TableData) -> tuple[str, ...]:
    """The row that names the columns of `table`, or `()` when the table has no header.

    Two rules, in the order the screen applies them (`apps/web/src/lib/page-table.ts`): the
    engine's own flags on the first row decide first, because OCR reads a bold row as `<th>`
    and that is the best evidence there is; failing that, the first row names the columns
    when every cell of it that says anything says a word and at least one column under it
    says only values. "Продукт | Цена" over rows of numbers is a header; "Сыр | 228" over
    "Яблоки | 43" is the first row of a table of words and numbers and has no header -
    nothing above the numbers names them, and calling "Сыр" a column name is worse than
    saying there is none.

    The first row alone is the header: a two-level header (`2025` over `I | II | III | IV`)
    keeps its second level as body, the same way the screen draws it.
    """
    grid = table_grid(table)
    if len(grid) < 2:
        return ()
    first = grid[0]
    named = {at for at, value in enumerate(first) if value}
    if not named:
        return ()
    if any(cell.header for cell in table.rows[0].cells):
        return tuple(value for value in first if value)
    if any(_says_value(first[at]) for at in named):
        return ()
    for column in named:
        below = [row[column] for row in grid[1:] if column < len(row) and row[column]]
        if below and all(_says_value(value) for value in below):
            return tuple(value for value in first if value)
    return ()


# The breadcrumb a chunker writes on a chunk's first line (`[Документ: X | Раздел: Y]`) so
# that the embedder and the model see where the passage sits. It is for them, not for the
# reader: a search row or a citation that starts with it spends its four lines on a title the
# row already prints and cuts the passage itself to «21.1.1…».
#
# The core does not name the chunker's words (ARCH033); it knows the line by its shape: a
# whole first line in brackets made of `Key: value` fields separated by ` | `.
_CONTEXT_PREFIX = re.compile(
    r"\A[ \t]*\[[^\[\]\n:|]+: [^\[\]\n|]*(?: \| [^\[\]\n:|]+: [^\[\]\n|]*)*\][ \t]*(?:\n|\Z)"
)


def strip_context_prefix(text: str) -> str:
    """`text` without the chunker's leading `[Key: value | Key: value]` line, if it has one."""
    return _CONTEXT_PREFIX.sub("", text, count=1)


def plain_text(text: str) -> str:
    """Stored markup as a reader reads it, with the tables of it still rows.

    A table is replaced by its rows before the tags come out of the rest, because stripping
    the tags first welds the cells of a row into one string and nothing in the text says
    where one value ended.
    """
    parts: list[str] = []
    for prose, tables in _split_tables(text):
        if prose:
            parts.append(prose)
        if tables:
            parts.append("\n".join(row for table in tables for row in table_rows(table)))
    return "\n".join(part for part in parts if part)


def _closed_table(tail: str) -> str:
    """`tail` as a table the parser accepts: the tags a cut or a sloppy engine left out.

    Only closing tags are invented - the cells are the source's own - so a row cut in the
    middle of its last cell still reads as the values that made it into the chunk. OCR drops
    closing tags often enough that they are the normal case: `<tr><td>A<td>B` is one row of
    two cells, not one cell holding `AB`.

    A closing tag the source did write is written on once: it is not the walk's business to
    repeat it, and a repeated `</td>` ends the cell before the text that followed it, which
    is how a row came back with a hole in the middle and every value after it one column to
    the right.
    """
    out: list[str] = []
    in_row = False
    in_cell = False
    position = 0
    for match in _TOKEN_RE.finditer(tail):
        out.append(tail[position : match.start()])
        position = match.end()
        token = match.group(0)
        name = (match.group(1) or "").lower()
        if token.startswith("</"):
            # A close the walk already wrote is not written twice; a stray one that closes
            # nothing is dropped rather than trusted.
            if name in {"td", "th"} and in_cell:
                out.append("</td>")
                in_cell = False
            elif name == "tr" and in_row:
                out.append("</tr>")
                in_row, in_cell = False, False
        elif name == "tr":
            if in_cell:
                out.append("</td>")
            if in_row:
                out.append("</tr>")
            out.append("<tr>")
            in_row, in_cell = True, False
        elif name in {"td", "th"}:
            if in_cell:
                out.append("</td>")
            if not in_row:
                out.append("<tr>")
                in_row = True
            out.append(f"<{name}>")
            in_cell = True
        elif name == "br":
            out.append("<br/>")
        else:
            out.append(_INNER_TAG_RE.sub("", token))
    rest = tail[position:]
    # Text after the last tag is the body of the cell that tag opened. It used to be kept
    # outside the invented `</td>`, which left a hole in the row and pushed every value
    # after the cut one column to the right.
    out.append(rest)
    if in_cell:
        out.append("</td>")
    if in_row:
        out.append("</tr>")
    return f"<table>{''.join(out)}</table>"


def plain_block(block: Block) -> str:
    """A block as a reader reads it: its rows where it has tables, its text otherwise.

    A block that carries parsed tables is rendered from them, because the markup is a
    transport format and the cells are the data (ADR-0031): the same block must not read
    differently depending on whether the engine filled `tables`.
    """
    if not block.tables:
        return plain_text(block.text)
    rows = [row for table in block.tables for row in table_rows(table)]
    if not rows:
        return plain_text(block.text)
    surrounding = plain_markup(TABLE_RE.sub(" ", block.text))
    return "\n".join([surrounding, *rows] if surrounding else rows)


def plain_document(doc: Document) -> str:
    """Every block of `doc`, page after page, as the text a reader would see."""
    return "\n".join(
        text for page in doc.pages for block in page.blocks if (text := plain_block(block))
    )


__all__ = [
    "CELL_DIVIDER",
    "ROW_MARK",
    "parse_fenced_code",
    "plain_block",
    "plain_document",
    "plain_markup",
    "plain_text",
    "strip_context_prefix",
    "table_rows",
]
