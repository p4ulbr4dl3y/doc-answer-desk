"""Layout chunker: typed OCR blocks -> ordered, token-bounded chunks.

Blocks are packed whole while they fit `ChunkOptions.max_tokens`. A block that alone exceeds
the budget is split by structural boundaries (table rows, then text lines/words/chars), so the
chunk never silently overflows the embedder context; the parts are marked in `Chunk.attrs`.
Overlap is carried by whole trailing blocks, never by a fragment of a split block.
"""

from __future__ import annotations

import hashlib
import logging
import math
import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Literal

import anyio
from ocrrag_core.ports import Chunker, PluginDeps
from ocrrag_core.types import Block, Capabilities, Chunk, ChunkOptions, Document
from ocrrag_lib_layout import DEFAULT_GAP_RATIO
from ocrrag_lib_layout import reading_order as geometric_order
from pydantic import BaseModel, ConfigDict, Field
from tokenizers import Tokenizer

DEFAULT_DROP_TYPES: tuple[str, ...] = ("header", "footer", "page_number")

# HTML is the OCR contract for tables, not a guess about the document domain.
ROW_RE = re.compile(r"<tr\b[^>]*>.*?</tr>", re.IGNORECASE | re.DOTALL)
CELL_RE = re.compile(
    r"<t(?P<tag>[dh])\b(?P<attrs>[^>]*)>(?P<inner>.*?)</t(?P=tag)>",
    re.IGNORECASE | re.DOTALL,
)
TR_OPEN_RE = re.compile(r"<tr\b[^>]*>", re.IGNORECASE)
HEAD_RE = re.compile(r"<thead\b[^>]*>.*?</thead>", re.IGNORECASE | re.DOTALL)
OPEN_TABLE_RE = re.compile(r"<table\b[^>]*>", re.IGNORECASE)
WORD_RE = re.compile(r"\S+\s*")
TR_CLOSE = "</tr>"
TABLE_CLOSE = "</table>"
# A repeated header is a short prefix, not a longest-common-suffix problem: a continuation
# page repeats the top of the table, and OCR never re-emits more than a handful of rows.
MAX_REPEATED_HEADER_ROWS = 5
# A repeated header must leave room for the body: it is context, not the payload. Half the
# budget is the point where a two-row `<td rowspan>` header (the nalog tables: 275 tokens)
# still fits next to the row that carries the answer.
HEADER_BUDGET_DIVISOR = 2
# Tags and text runs: a fallback for markup the table rules cannot parse must never cut
# inside `<...>` — a fragment like `row="2"></td>` is not HTML and not quoteable text.
MARKUP_RE = re.compile(r"<[^>]*>|[^<]+")

logger = logging.getLogger(__name__)


class LayoutSettings(BaseModel):
    """Stage config. `max_tokens`/`overlap`/`min_tokens` come from `ChunkOptions`."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    drop_types: tuple[str, ...] = DEFAULT_DROP_TYPES
    # A type is a guess about a block, and a guess can be wrong: OCR types a ministry
    # letterhead as `header` and the chunker then hides 350 characters of the document. With
    # `drop_once_only` a dropped type survives unless the same text repeats on another page,
    # which is what boilerplate actually is. Off by default: it changes what search sees.
    drop_once_only: bool = False
    # Boilerplate is short. Above this length a repeated block is a real block that happens to
    # repeat (a letterhead on every page), and hiding it loses content on every page.
    dropped_max_chars: int = Field(default=120, ge=0)
    # Keep dropped types and figures out of the gutter search: a banner or a picture crossing
    # both columns removes the cut and the whole page falls back to a y-sort.
    cut_without_boilerplate: bool = False
    # Second attempt for pages whose gutter is thinner than `gap_ratio`; 0 disables it.
    fallback_gap_ratio: float = Field(default=0.0, ge=0, lt=1)
    tokenizer_path: str = ""
    chars_per_token: float = Field(default=4.0, gt=0)
    # OCR emission order is not guaranteed to be reading order; geometry is the only
    # evidence the IR carries. `emission` exists for engines that already sort.
    reading_order: Literal["geometry", "emission"] = "geometry"
    gap_ratio: float = Field(default=DEFAULT_GAP_RATIO, gt=0, lt=1)
    # A block that alone exceeds `max_tokens` cannot be packed. Leaving it whole breaks the
    # budget (server error or silent truncation); cutting it loses structure only. Set to
    # False only for engines/stores where an oversize chunk is genuinely allowed.
    split_oversize: bool = True


@dataclass(frozen=True, slots=True)
class _Unit:
    """One surviving block, ready for packing. `part` marks a piece of a split block."""

    page: int
    block_id: str
    text: str
    tokens: int
    kind: str
    part: int = 0
    parts: int = 1
    deduped_rows: int = 0

    @property
    def is_table(self) -> bool:
        return self.kind == "table"


def _load_tokenizer(path: str) -> Tokenizer | None:
    """Exact counting when the file exists, approximation otherwise."""
    if not path:
        return None
    candidate = Path(path).expanduser()
    if not candidate.is_file():
        logger.info("tokenizer %s not found, counting tokens by chars_per_token", path)
        return None
    return Tokenizer.from_file(str(candidate))


class _Counter:
    def __init__(self, tokenizer: Tokenizer | None, chars_per_token: float) -> None:
        self._tokenizer = tokenizer
        self._chars_per_token = chars_per_token

    def count(self, text: str) -> int:
        if self._tokenizer is not None:
            return max(1, len(self._tokenizer.encode(text, add_special_tokens=False).ids))
        return max(1, math.ceil(len(text) / self._chars_per_token))


DIGITS_RE = re.compile(r"\d+")


def _normalised(text: str) -> str:
    """Boilerplate identity: case, spacing and the current page number do not matter."""
    return DIGITS_RE.sub("#", " ".join(text.lower().split()))


def _chunk_id(document_id: str, order: int) -> str:
    return hashlib.sha1(f"{document_id}:{order}".encode()).hexdigest()[:16]


def _pack_pieces(pieces: Sequence[str], budget: int, counter: _Counter) -> list[str]:
    """Greedy concatenation of ordered pieces; a piece is never broken here.

    The candidate is measured after joining, not by summing piece counts: the join itself
    costs tokens with an exact tokenizer, and the budget must hold for the text that ships.
    """
    parts: list[str] = []
    current: list[str] = []
    for piece in pieces:
        candidate = "".join(current) + piece
        if current and counter.count(candidate) > budget:
            parts.append("".join(current))
            current = [piece]
        else:
            current.append(piece)
    if current:
        parts.append("".join(current))
    return parts


def _content(text: str) -> str:
    """Visible text with tags and whitespace removed: the part that must never be lost."""
    return re.sub(r"<[^>]*>|\s+", "", text)


def _close_dangling_row(text: str) -> str:
    """Close the last `<tr>` OCR left unterminated, i.e. insert `</tr>` before `</table>`.

    `ROW_RE` needs both tags. Without the repair a table whose final row lost its closing
    tag looks unparseable, the structural splitter refuses the whole table, and the tag-safe
    fallback cuts between tags inside a row — the chunk that starts with a bare `</td>`.
    """
    last_close = text.rfind(TR_CLOSE)
    last_open = text.rfind("<tr")
    if last_open <= last_close:
        return text
    table_close = text.rfind(TABLE_CLOSE)
    if table_close < last_open:
        return text  # truncated table: there is no close to anchor the row against
    return text[:table_close] + TR_CLOSE + text[table_close:]


def _span(attrs: str, attribute: str = r"(?:rowspan|colspan)") -> int:
    """Declared span of a cell (`rowspan`, `colspan`, or either), `1` when absent."""
    match = re.search(rf"\b{attribute}\s*=\s*[\"']?\s*(\d+)", attrs, re.IGNORECASE)
    return int(match.group(1)) if match is not None else 1


def _row_key(row: str) -> str:
    """Comparable row identity: tags and spacing gone, full-width forms folded to ASCII."""
    text = re.sub(r"<[^>]+>", " ", row)
    text = "".join(
        chr(ord(char) - 0xFEE0) if 0xFF01 <= ord(char) <= 0xFF5E else char for char in text
    )
    return "".join(text.split()).casefold()


def _repeated_header(text: str, previous: str) -> tuple[str, int] | None:
    """`text` without the leading rows that repeat `previous`'s header, plus their count.

    Only a prefix of both tables is compared, at most `MAX_REPEATED_HEADER_ROWS`: a table
    split across pages repeats its header, and keeping both copies inside one chunk spends
    the embedder budget on markup the reader already has. The first row must carry two cells
    or a `<th>`; a single repeated cell is not evidence of a header. At least one row always
    stays, so a table fragment can never become an empty table.
    """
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
    # Keep the opening markup before the first row and everything from the first row that
    # survives: `<table>`, a caption and `</table>` stay, only duplicate rows go.
    return text[: rows[0].start()] + text[rows[matched].start() :], matched


def _header_split(rows: Sequence[str], budget: int, counter: _Counter) -> tuple[str, list[str]]:
    """Leading rows that name the columns, and the body after them.

    `<thead>` and `<th>` are the explicit markers. OCR also emits multi-level headers as a
    `<td rowspan="2">` block without a single `<th>`: two or more non-empty cells declaring
    a span are the evidence, and `rowspan` says how many rows the header covers (`colspan`
    only says how many columns a label spans, so it never deepens the header).
    A lone span cell is not enough — in the vcot lists it is a data row with a merged cell.
    """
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
    # Repeat at most half the budget: the rest is the rows the question is about.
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
    chars_per_token: float,
) -> list[str] | None:
    """One over-budget cell -> rows that each still fit the budget.

    The inner budget is an estimate: BPE counts are not additive, so a piece that fits on
    its own can overflow once the cell and row tags are joined to it. The assembled row is
    therefore measured, and the split is retried narrower until every row fits.
    """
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
            _split_markup(inner, inner_budget, counter, chars_per_token)
            if "<" in inner
            else _split_text(inner, inner_budget, counter, chars_per_token)
        )
        rows = [opening + tag + piece + close + TR_CLOSE for piece in pieces]
        over = max(counter.count(wrapper + row + suffix) for row in rows) - budget
        if over <= 0:
            return rows
        inner_budget -= over
    return None


def _row_to_rows(
    row: str,
    wrapper: str,
    suffix: str,
    budget: int,
    counter: _Counter,
    chars_per_token: float,
) -> list[str] | None:
    """A row that does not fit -> one or more balanced `<tr>` rows.

    Cells stay whole while they fit; a single over-budget cell is split by the text rule and
    keeps its tag around each piece, so every emitted row is still valid HTML. Anything the
    cell regex cannot account for makes the function refuse: the text splitter is lossless,
    this one is only allowed to be structural.
    """
    open_tag = TR_OPEN_RE.match(row)
    cells = list(CELL_RE.finditer(row))
    if open_tag is None or not cells:
        return None
    if _content("".join(cell.group(0) for cell in cells)) != _content(row):
        # A tag the cell regex cannot read (`<tdrowspan=1>` without a space): splitting by
        # the matched cells would silently drop the rest of the row.
        return None
    opening = open_tag.group(0)
    rows: list[str] = []
    current: list[str] = []
    for cell in cells:
        candidate = opening + "".join(current) + cell.group(0) + TR_CLOSE
        if current and counter.count(wrapper + candidate + suffix) > budget:
            rows.append(opening + "".join(current) + TR_CLOSE)
            current = []
            candidate = opening + cell.group(0) + TR_CLOSE
        if not current and counter.count(wrapper + candidate + suffix) > budget:
            pieces = _cell_rows(opening, cell, wrapper, suffix, budget, counter, chars_per_token)
            if pieces is None:
                return None
            rows.extend(pieces)
            continue
        current.append(cell.group(0))
    if current:
        rows.append(opening + "".join(current) + TR_CLOSE)
    if _content("".join(rows)) != _content(row):
        return None
    if any(counter.count(wrapper + row_text + suffix) > budget for row_text in rows):
        return None
    return rows


def _table_parts(
    prefix: str,
    header: str,
    body: Sequence[str],
    budget: int,
    counter: _Counter,
    chars_per_token: float,
) -> list[str] | None:
    wrapper = prefix + header
    rows: list[str] = []
    for row in body:
        if counter.count(wrapper + row + "</table>") <= budget:
            rows.append(row)
            continue
        pieces = _row_to_rows(row, wrapper, "</table>", budget, counter, chars_per_token)
        if pieces is None:
            return None
        rows.extend(pieces)

    parts: list[str] = []
    current: list[str] = []
    for row in rows:
        candidate = wrapper + "".join(current) + row + "</table>"
        if current and counter.count(candidate) > budget:
            parts.append(wrapper + "".join(current) + "</table>")
            current = []
        current.append(row)
    if current:
        parts.append(wrapper + "".join(current) + "</table>")
    if any(counter.count(part) > budget for part in parts):
        return None
    return parts


def _split_table(
    text: str, budget: int, counter: _Counter, chars_per_token: float
) -> list[str] | None:
    """Rows stay whole; a declared header repeats in every part.

    Repeated markup is the OCR contract for tables, not a guess about the document domain.
    The header is a `<thead>` block or the leading header rows (`<th>`, or a `<td>` block
    whose cells declare row spans). Repeating a data row would duplicate content, which is
    worse than losing column names, so the span rule needs more than one spanned cell. If
    the header itself is too big to keep next to a row, it is dropped and the rows are still
    split structurally.
    """
    text = _close_dangling_row(text)
    rows = [match.group(0) for match in ROW_RE.finditer(text)]
    if len(rows) < 2:
        return None
    if _content("".join(rows)) != _content(text):
        return None  # something lives outside rows (caption, stray text): keep it lossless
    head = HEAD_RE.search(text)
    if head is not None:
        header = head.group(0)
        body = [match.group(0) for match in ROW_RE.finditer(text[head.end() :])]
    else:
        header, body = _header_split(rows, budget, counter)
    if not body:
        return None

    open_tag = OPEN_TABLE_RE.match(text)
    prefix = open_tag.group(0) if open_tag else "<table>"
    parts = _table_parts(prefix, header, body, budget, counter, chars_per_token)
    if parts is None and header:
        # The header does not fit next to a row: put it back into the body instead of
        # dropping it, otherwise the first rows of the table would disappear.
        parts = _table_parts(prefix, "", rows, budget, counter, chars_per_token)
    return parts


def _split_text(text: str, budget: int, counter: _Counter, chars_per_token: float) -> list[str]:
    """Lines, then words, then characters: structural first, never inside a word if avoidable."""
    by_lines = _pack_pieces(text.splitlines(keepends=True), budget, counter)
    if all(counter.count(part) <= budget for part in by_lines):
        return by_lines

    by_words = _pack_pieces(WORD_RE.findall(text), budget, counter)
    if all(counter.count(part) <= budget for part in by_words):
        return by_words

    # Pathological input: one token-dense run with no separators. Cut by characters using
    # the same chars_per_token estimate the fallback counter uses, and keep every character.
    # The estimate is only a starting point: with an exact tokenizer density varies inside the
    # text, so the slices themselves are measured and the width halves until every slice fits.
    limit = max(1, int(budget * chars_per_token))
    while limit > 1:
        pieces = [text[offset : offset + limit] for offset in range(0, len(text), limit)]
        if all(counter.count(piece) <= budget for piece in pieces):
            return pieces
        limit //= 2
    return [character for character in text]


def _row_segments(text: str) -> list[tuple[bool, str]]:
    """Markup units grouped into `(is_row, segment)`; a `<tr>...</tr>` is never broken.

    Rows are the atoms of a table. Grouping them before packing means a part boundary can
    only fall between rows, never inside a cell, even when the rows cannot be parsed by
    `CELL_RE` and the structural splitter has already refused the table.
    """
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
    """Re-open a fragment of a broken table row so it cannot start with `</td>`.

    A truncated table (the model stopped mid-table, no `</table>`) keeps the old lossless
    contract: there is no row to close against, and inventing tags would misrepresent it.
    """
    if not complete:
        return piece
    suffix = ""
    body = piece
    if body.endswith(TABLE_CLOSE):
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
    chars_per_token: float,
    *,
    rows_atomic: bool = True,
) -> list[str]:
    """Tag-safe split for markup the structural rules refused (truncated or broken by OCR).

    Every tag stays whole and only the text between tags goes through the line/word/char
    rules, so no part starts inside `<...>`. Concatenating the parts gives the input back.
    A single tag longer than the whole budget is still cut by characters: the hard budget
    wins over markup, as everywhere else (ADR-0007).

    A table row is also atomic: it is packed as one piece. Only when the row alone exceeds
    the budget is it cut, between cells when the cells parse, and any fragment is re-opened
    as a `<tr>` so the part never begins with a dangling cell tag.
    """
    if rows_atomic:
        segments = _row_segments(text)
    else:
        segments = [(False, unit) for unit in MARKUP_RE.findall(text)]
    pieces: list[str] = []
    for is_row, segment in segments:
        if counter.count(segment) <= budget:
            pieces.append(segment)
            continue
        if not is_row:
            pieces.extend(_split_text(segment, budget, counter, chars_per_token))
            continue
        row = segment
        suffix = ""
        if row.endswith(TABLE_CLOSE):
            row = row[: -len(TABLE_CLOSE)]
            suffix = TABLE_CLOSE
        rows = _row_to_rows(row, "", suffix, budget, counter, chars_per_token)
        if rows is not None:
            rows[-1] += suffix
            pieces.extend(rows)
            continue
        # The cell regex cannot read this row: split it tag-safe, then reopen every fragment
        # as a row. The split budget is narrowed until the added `<tr></tr>` also fits.
        complete = TABLE_CLOSE in text
        reserve = (
            counter.count("<tr>" + TR_CLOSE) + (counter.count(TABLE_CLOSE) if suffix else 0)
            if complete
            else 0
        )
        inner_budget = max(1, budget - reserve)
        raw = _split_markup(row, inner_budget, counter, chars_per_token, rows_atomic=False)
        wrapped = [_as_row(piece, complete=complete) for piece in raw]
        if suffix:
            wrapped[-1] += suffix
        for _ in range(8):
            over = max(counter.count(piece) for piece in wrapped) - budget
            if over <= 0 or inner_budget <= 1:
                break
            inner_budget = max(1, inner_budget - over)
            raw = _split_markup(row, inner_budget, counter, chars_per_token, rows_atomic=False)
            wrapped = [_as_row(piece, complete=complete) for piece in raw]
            if suffix:
                wrapped[-1] += suffix
        if max(counter.count(piece) for piece in wrapped) > budget:
            # The wrapper cannot be paid for without cutting text, and the hard budget wins.
            pieces.extend(raw)
        else:
            pieces.extend(wrapped)
    return _pack_pieces(pieces, budget, counter)


def _split_unit(unit: _Unit, budget: int, counter: _Counter, chars_per_token: float) -> list[_Unit]:
    """Parts of an over-budget block, or the unit itself when nothing had to be cut.

    A strategy that returns one part did not split anything, so it must not be trusted:
    the table rules can drop a header to make the rows fit, which would turn an oversize
    block into a single part that is *smaller* than the source. Such a result is skipped
    and the next strategy (tag-safe markup, then text) runs on the whole block.
    """
    parts: list[str] = []
    if unit.is_table:
        structural = _split_table(unit.text, budget, counter, chars_per_token)
        if structural and len(structural) > 1:
            parts = structural
    if not parts and "<" in unit.text:
        # Markup can arrive under any block type (a table OCR labelled as text); splitting it
        # by words cuts `<td colspan="3">` in half.
        markup = _split_markup(unit.text, budget, counter, chars_per_token)
        if len(markup) > 1:
            parts = markup
    if not parts:
        split = _split_text(unit.text, budget, counter, chars_per_token)
        if len(split) > 1:
            parts = split
    if not parts:
        return [unit]
    return [
        replace(unit, text=part, tokens=counter.count(part), part=index + 1, parts=len(parts))
        for index, part in enumerate(parts)
    ]


def _tail(units: Sequence[_Unit], overlap: int) -> list[_Unit]:
    """Trailing whole blocks that fit into `overlap` tokens: the seed of the next chunk.

    A table never seeds overlap: duplicating a whole table into the next chunk buys no
    context and doubles its tokens in the index. A part of a split block never does
    either: it is a fragment, and repeating it would duplicate text mid-block.
    """
    if overlap <= 0:
        return []
    tail: list[_Unit] = []
    total = 0
    for unit in reversed(units):
        if unit.is_table or unit.parts > 1 or total + unit.tokens > overlap:
            break
        tail.append(unit)
        total += unit.tokens
    tail.reverse()
    return tail


def _merge_short_tail(
    groups: list[list[_Unit]], min_tokens: int, max_tokens: int, counter: _Counter
) -> list[list[_Unit]]:
    """A too-short tail is glued to the previous chunk if the hard budget still holds."""
    if min_tokens <= 0 or len(groups) < 2:
        return groups
    tail = groups[-1]
    if sum(unit.tokens for unit in tail) >= min_tokens:
        return groups
    previous = groups[-2]
    seen = {(unit.block_id, unit.part) for unit in previous}
    fresh = [unit for unit in tail if (unit.block_id, unit.part) not in seen]
    if counter.count("\n".join(unit.text for unit in [*previous, *fresh])) > max_tokens:
        return groups  # a short chunk beats an over-budget one
    previous.extend(fresh)
    groups.pop()
    return groups


def _page_counts(doc: Document, blocked: set[str]) -> dict[str, int]:
    """On how many pages each boilerplate text appears: the evidence for `drop_once_only`."""
    seen: dict[str, set[int]] = {}
    for page in doc.pages:
        for block in page.blocks:
            if block.type in blocked:
                text = _normalised(block.text)
                if text:
                    seen.setdefault(text, set()).add(page.index)
    return {text: len(pages) for text, pages in seen.items()}


class LayoutChunker(Chunker):
    """Packs consecutive blocks up to `max_tokens`, drops boilerplate by type."""

    name = "layout"
    protocol_version = "chunker@2"
    settings_model = LayoutSettings
    capabilities = Capabilities(layout=True, tables=True)

    def __init__(self) -> None:
        self._settings = LayoutSettings()
        self._counter = _Counter(None, LayoutSettings().chars_per_token)

    async def setup(self, config: BaseModel, deps: PluginDeps) -> None:
        settings = LayoutSettings.model_validate(config)
        tokenizer = await anyio.to_thread.run_sync(_load_tokenizer, settings.tokenizer_path)
        self._settings = settings
        self._counter = _Counter(tokenizer, settings.chars_per_token)

    async def aclose(self) -> None:
        """Stateless after setup: nothing to release."""

    async def chunk(self, doc: Document, opts: ChunkOptions) -> list[Chunk]:
        max_tokens = max(1, opts.max_tokens)
        units = self._units(doc, max_tokens)
        if not units:
            return []
        groups = _merge_short_tail(
            self._pack(units, opts), opts.min_tokens, max(1, opts.max_tokens), self._counter
        )
        self._dedup_repeated_headers(groups)
        return self._chunks(doc.id, groups)

    # --- internals ---------------------------------------------------------

    def _units(self, doc: Document, max_tokens: int) -> list[_Unit]:
        blocked = set(self._settings.drop_types)
        repeats = _page_counts(doc, blocked) if self._settings.drop_once_only else None
        keep_out = (
            frozenset(blocked | {"figure"})
            if self._settings.cut_without_boilerplate
            else frozenset()
        )
        units: list[_Unit] = []
        for page in doc.pages:
            blocks = page.blocks
            # A page a person reordered says so: sorting it by geometry would undo the edit
            # that put it in this order (ADR-0044).
            if self._settings.reading_order == "geometry" and not page.ordered:
                blocks = geometric_order(
                    blocks,
                    gap_ratio=self._settings.gap_ratio,
                    keep_out=keep_out,
                    fallback_gap_ratio=self._settings.fallback_gap_ratio,
                )
            for block in blocks:
                text = block.text.strip()
                if not text or self._drops(block, blocked, repeats):
                    continue
                unit = _Unit(
                    page=page.index,
                    block_id=block.id,
                    text=text,
                    tokens=self._counter.count(text),
                    kind=block.type,
                )
                if self._settings.split_oversize and unit.tokens > max_tokens:
                    units.extend(
                        _split_unit(unit, max_tokens, self._counter, self._settings.chars_per_token)
                    )
                else:
                    units.append(unit)
        return units

    def _drops(self, block: Block, blocked: set[str], repeats: Mapping[str, int] | None) -> bool:
        """Whether this block never reaches the index."""
        if block.type not in blocked:
            return False
        if repeats is None:
            return True
        text = _normalised(block.text)
        if not text:
            return True
        repeats_on_other_pages = repeats.get(text, 0) >= 2
        short = len(block.text.strip()) <= self._settings.dropped_max_chars
        return repeats_on_other_pages and short

    def _size(self, units: Sequence[_Unit]) -> int:
        """Tokens of the chunk as it will be rendered, separators included."""
        return self._counter.count("\n".join(unit.text for unit in units))

    def _pack(self, units: Sequence[_Unit], opts: ChunkOptions) -> list[list[_Unit]]:
        max_tokens = max(1, opts.max_tokens)
        overlap = min(max(0, opts.overlap), max_tokens - 1)
        groups: list[list[_Unit]] = []
        current: list[_Unit] = []
        for unit in units:
            if current and self._size([*current, unit]) > max_tokens:
                groups.append(current)
                # Tables and split fragments never seed overlap: see `_tail`.
                current = _tail(current, overlap)
                while current and self._size([*current, unit]) > max_tokens:
                    current.pop(0)
            current.append(unit)
        if current:
            groups.append(current)
        return groups

    def _dedup_repeated_headers(self, groups: list[list[_Unit]]) -> None:
        """Drop the header a table repeats when it continues the table from the last page.

        In separate chunks the repeated header is context the reader needs; in the same
        chunk a header identical to the one immediately above is duplicate markup. Only
        adjacent tables from different pages qualify (text between them breaks the chain),
        and a split fragment is skipped: its header was placed there on purpose.
        """
        for group in groups:
            # The visible header above the next table. After a duplicate is dropped the
            # previous unit no longer starts with a header, but the header above it still
            # applies, so the baseline must survive the whole chain.
            baseline: str | None = None
            for index in range(1, len(group)):
                previous, current = group[index - 1], group[index]
                if not (previous.is_table and current.is_table):
                    baseline = None
                    continue
                if previous.parts > 1 or current.parts > 1 or previous.page == current.page:
                    baseline = None
                    continue
                header = baseline if baseline is not None else previous.text
                deduped = _repeated_header(current.text, header)
                if deduped is None:
                    baseline = None
                    continue
                text, rows = deduped
                group[index] = replace(
                    current,
                    text=text,
                    tokens=self._counter.count(text),
                    deduped_rows=current.deduped_rows + rows,
                )
                baseline = header

    def _chunks(self, document_id: str, groups: Sequence[Sequence[_Unit]]) -> list[Chunk]:
        chunks: list[Chunk] = []
        for order, group in enumerate(groups):
            labels = [
                f"{unit.block_id}:{unit.part}/{unit.parts}" for unit in group if unit.parts > 1
            ]
            attrs: dict[str, str] = {}
            if labels:
                attrs["split"] = ",".join(labels)
            deduped = sum(unit.deduped_rows for unit in group)
            if deduped:
                attrs["deduped_header_rows"] = str(deduped)
            chunks.append(
                Chunk(
                    id=_chunk_id(document_id, order),
                    document_id=document_id,
                    text="\n".join(unit.text for unit in group),
                    order=order,
                    page_from=min(unit.page for unit in group),
                    page_to=max(unit.page for unit in group),
                    block_ids=tuple(unit.block_id for unit in group),
                    attrs=attrs,
                )
            )
        return chunks


__all__ = ["DEFAULT_DROP_TYPES", "LayoutChunker", "LayoutSettings"]
