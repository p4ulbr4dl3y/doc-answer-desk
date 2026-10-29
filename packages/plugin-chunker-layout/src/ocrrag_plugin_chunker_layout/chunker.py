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
from typing import Any, Literal

import anyio
from ocrrag_core.ports import Chunker
from ocrrag_core.types import Capabilities, Chunk, ChunkOptions, Document
from pydantic import BaseModel, ConfigDict, Field
from tokenizers import Tokenizer

from .reading_order import DEFAULT_GAP_RATIO
from .reading_order import reading_order as geometric_order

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
# Tags and text runs: a fallback for markup the table rules cannot parse must never cut
# inside `<...>` — a fragment like `row="2"></td>` is not HTML and not quoteable text.
MARKUP_RE = re.compile(r"<[^>]*>|[^<]+")

logger = logging.getLogger(__name__)


class LayoutSettings(BaseModel):
    """Stage config. `max_tokens`/`overlap`/`min_tokens` come from `ChunkOptions`."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    drop_types: tuple[str, ...] = DEFAULT_DROP_TYPES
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
        candidate = opening + "".join(current) + cell.group(0) + "</tr>"
        if current and counter.count(wrapper + candidate + suffix) > budget:
            rows.append(opening + "".join(current) + "</tr>")
            current = []
            candidate = opening + cell.group(0) + "</tr>"
        if not current and counter.count(wrapper + candidate + suffix) > budget:
            tag = f"<t{cell['tag']}{cell['attrs']}>"
            close = f"</t{cell['tag']}>"
            overhead = counter.count(wrapper + opening + tag + close + "</tr>" + suffix)
            inner_budget = budget - overhead
            if inner_budget <= 0:
                return None
            pieces = (
                _split_markup(cell["inner"], inner_budget, counter, chars_per_token)
                if "<" in cell["inner"]
                else _split_text(cell["inner"], inner_budget, counter, chars_per_token)
            )
            rows.extend(opening + tag + piece + close + "</tr>" for piece in pieces)
            continue
        current.append(cell.group(0))
    if current:
        rows.append(opening + "".join(current) + "</tr>")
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
    Only an explicit `<thead>` or a `<th>` first row counts as a header: repeating a data row
    would duplicate content, which is worse than losing column names. If the header itself is
    too big to keep next to a row, it is dropped and the rows are still split structurally.
    """
    rows = [match.group(0) for match in ROW_RE.finditer(text)]
    if len(rows) < 2:
        return None
    if _content("".join(rows)) != _content(text):
        return None  # something lives outside rows (caption, stray text): keep it lossless
    head = HEAD_RE.search(text)
    if head is not None:
        header = head.group(0)
        body = [match.group(0) for match in ROW_RE.finditer(text[head.end() :])]
    elif "<th" in rows[0].lower():
        header = rows[0]
        body = rows[1:]
    else:
        header = ""
        body = rows
    if not body:
        return None

    open_tag = OPEN_TABLE_RE.match(text)
    prefix = open_tag.group(0) if open_tag else "<table>"
    parts = _table_parts(prefix, header, body, budget, counter, chars_per_token)
    if parts is None and header:
        parts = _table_parts(prefix, "", body, budget, counter, chars_per_token)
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


def _split_markup(text: str, budget: int, counter: _Counter, chars_per_token: float) -> list[str]:
    """Tag-safe split for markup the structural rules refused (truncated or broken by OCR).

    Every tag stays whole and only the text between tags goes through the line/word/char
    rules, so no part starts inside `<...>`. Concatenating the parts gives the input back.
    A single tag longer than the whole budget is still cut by characters: the hard budget
    wins over markup, as everywhere else (ADR-0007).
    """
    pieces: list[str] = []
    for unit in MARKUP_RE.findall(text):
        if counter.count(unit) <= budget:
            pieces.append(unit)
        else:
            pieces.extend(_split_text(unit, budget, counter, chars_per_token))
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
        elif "<" in unit.text:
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


class LayoutChunker(Chunker):
    """Packs consecutive blocks up to `max_tokens`, drops boilerplate by type."""

    name = "layout"
    protocol_version = "chunker@1"
    settings_model = LayoutSettings
    capabilities = Capabilities(layout=True, tables=True)

    def __init__(self) -> None:
        self._settings = LayoutSettings()
        self._counter = _Counter(None, LayoutSettings().chars_per_token)

    async def setup(self, config: BaseModel, deps: Mapping[str, Any]) -> None:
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
        return self._chunks(doc.id, groups)

    # --- internals ---------------------------------------------------------

    def _units(self, doc: Document, max_tokens: int) -> list[_Unit]:
        blocked = set(self._settings.drop_types)
        units: list[_Unit] = []
        for page in doc.pages:
            blocks = page.blocks
            if self._settings.reading_order == "geometry":
                blocks = geometric_order(blocks, gap_ratio=self._settings.gap_ratio)
            for block in blocks:
                text = block.text.strip()
                if not text or block.type in blocked:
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

    def _chunks(self, document_id: str, groups: Sequence[Sequence[_Unit]]) -> list[Chunk]:
        chunks: list[Chunk] = []
        for order, group in enumerate(groups):
            labels = [
                f"{unit.block_id}:{unit.part}/{unit.parts}" for unit in group if unit.parts > 1
            ]
            chunks.append(
                Chunk(
                    id=_chunk_id(document_id, order),
                    document_id=document_id,
                    text="\n".join(unit.text for unit in group),
                    order=order,
                    page_from=min(unit.page for unit in group),
                    page_to=max(unit.page for unit in group),
                    block_ids=tuple(unit.block_id for unit in group),
                    attrs={"split": ",".join(labels)} if labels else {},
                )
            )
        return chunks


__all__ = ["DEFAULT_DROP_TYPES", "LayoutChunker", "LayoutSettings"]
