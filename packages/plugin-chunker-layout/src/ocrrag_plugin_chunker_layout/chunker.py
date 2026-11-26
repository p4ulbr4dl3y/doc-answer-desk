"""Layout chunker: typed OCR blocks -> ordered, token-bounded chunks.

Blocks are packed whole while they fit `ChunkOptions.max_tokens` and `LayoutSettings.max_chars`.
A block that alone exceeds the budget is split by structural boundaries (table rows, then
sentences, lines, words, graphemes), so the chunk never silently overflows the embedder context;
the parts are marked in `Chunk.attrs`. Overlap is carried by whole trailing blocks.
"""

from __future__ import annotations

import logging
from collections.abc import Mapping, Sequence
from dataclasses import replace
from typing import Literal

import anyio
from ocrrag_core.ports import PluginDeps
from ocrrag_core.types import Block, Capabilities, Chunk, ChunkOptions, Document
from ocrrag_lib_layout import DEFAULT_GAP_RATIO
from ocrrag_lib_layout import reading_order as geometric_order
from pydantic import BaseModel, ConfigDict, Field

from ._counter import _Counter, _counter_for
from ._packing import (
    _apply_context_prefix,
    _doc_context_title,
    _merge_short_groups,
    _merge_short_tail,
    _page_counts,
    _split_unit,
    _tail,
    _Unit,
)
from ._tables import (
    CELL_RE,
    HEAD_RE,
    HEADER_BUDGET_DIVISOR,
    MARKUP_RE,
    MAX_REPEATED_HEADER_ROWS,
    OPEN_TABLE_RE,
    ROW_RE,
    TABLE_CLOSE,
    TR_CLOSE,
    TR_OPEN_RE,
    _as_row,
    _cell_rows,
    _close_dangling_row,
    _content,
    _header_split,
    _repeated_header,
    _row_key,
    _row_segments,
    _row_to_rows,
    _span,
    _split_markup,
    _split_table,
    count_table_columns,
    render_tables_to_html,
)
from ._text import (
    DIGITS_RE,
    WORD_RE,
    _chunk_id,
    _normalised,
    _pack_pieces,
    _split_text,
    dehyphenate_text,
    split_sentences,
)

DEFAULT_DROP_TYPES: tuple[str, ...] = ("header", "footer", "page_number")

logger = logging.getLogger(__name__)


class LayoutSettings(BaseModel):
    """Stage config. `max_tokens`/`overlap`/`min_tokens` come from `ChunkOptions`."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    drop_types: tuple[str, ...] = DEFAULT_DROP_TYPES
    drop_once_only: bool = False
    dropped_max_chars: int = Field(default=120, ge=0)
    cut_without_boilerplate: bool = False
    fallback_gap_ratio: float = Field(default=0.0, ge=0, lt=1)
    tokenizer_path: str = ""
    # Explicit character counting: set it and leave `tokenizer_path` empty to count
    # `len(text)/chars_per_token`. `None` (default) means the tokenizer is mandatory, because a
    # guessed ratio silently breaks the embedder's budget on Cyrillic BPE (~2 chars/token).
    chars_per_token: float | None = Field(default=None, gt=0)
    reading_order: Literal["geometry", "emission"] = "geometry"
    gap_ratio: float = Field(default=DEFAULT_GAP_RATIO, gt=0, lt=1)
    split_oversize: bool = True
    table_row_chunks: bool = False
    dehyphenate: bool = False
    max_chars: int = Field(default=0, ge=0)
    prepend_context: bool = False


class LayoutChunker:
    """Packs consecutive blocks up to `max_tokens` and `max_chars`, drops boilerplate."""

    name = "layout"
    protocol_version = "chunker@2"
    settings_model = LayoutSettings
    capabilities = Capabilities(layout=True, tables=True)

    def __init__(self) -> None:
        self._settings = LayoutSettings()
        # Unconfigured on purpose: `count()` raises until `setup` names a tokenizer or a ratio.
        self._counter = _Counter(None, None)

    async def setup(self, config: BaseModel, deps: PluginDeps) -> None:
        settings = LayoutSettings.model_validate(config)
        counter = await anyio.to_thread.run_sync(
            _counter_for, settings.tokenizer_path, settings.chars_per_token
        )
        self._settings = settings
        self._counter = counter

    async def aclose(self) -> None:
        """Stateless after setup: nothing to release."""

    async def chunk(self, doc: Document, opts: ChunkOptions) -> list[Chunk]:
        max_tokens = max(1, opts.max_tokens)
        max_chars = self._settings.max_chars
        doc_title = _doc_context_title(doc) if self._settings.prepend_context else ""
        reserve_tokens = min(max_tokens // 3, 96) if self._settings.prepend_context else 0
        pack_tokens = max(1, max_tokens - reserve_tokens)
        pack_chars = (
            max(1, max_chars - 200)
            if (self._settings.prepend_context and max_chars > 200)
            else max_chars
        )
        units = self._units(
            doc, pack_tokens, pack_chars, respect_layout=opts.respect_layout, doc_title=doc_title
        )
        if not units:
            return []
        pack_opts = opts.model_copy(update={"max_tokens": pack_tokens}) if reserve_tokens else opts
        groups, short_overlap = self._pack(units, pack_opts, pack_chars)
        if short_overlap:
            logger.warning(
                "layout: overlap is short of %d tokens at %d of %d chunk boundaries (document %s): "
                "only whole trailing blocks are carried, and a table or an already-split block is "
                "never cut for overlap",
                opts.overlap,
                short_overlap,
                len(groups),
                doc.id,
            )
        groups = _merge_short_groups(
            groups,
            opts.min_tokens,
            pack_tokens,
            self._counter,
            max_chars=pack_chars,
        )
        self._dedup_repeated_headers(groups)
        return self._chunks(
            doc.id, groups, doc_title=doc_title, max_tokens=max_tokens, max_chars=max_chars
        )

    # --- internals ---------------------------------------------------------

    def _units(
        self,
        doc: Document,
        max_tokens: int,
        max_chars: int = 0,
        *,
        respect_layout: bool = True,
        doc_title: str = "",
    ) -> list[_Unit]:
        blocked = set(self._settings.drop_types)
        repeats = _page_counts(doc, blocked) if self._settings.drop_once_only else None
        keep_out = (
            frozenset(blocked | {"figure"})
            if self._settings.cut_without_boilerplate
            else frozenset()
        )
        units: list[_Unit] = []
        last_table_header: tuple[int, str, int] | None = None  # (page, header_html, n_cols)
        active_section = ""

        for page in doc.pages:
            blocks = page.blocks
            use_geometry = self._settings.reading_order == "geometry" and respect_layout
            if use_geometry and not page.ordered:
                blocks = geometric_order(
                    blocks,
                    gap_ratio=self._settings.gap_ratio,
                    keep_out=keep_out,
                    fallback_gap_ratio=self._settings.fallback_gap_ratio,
                )

            for block in blocks:
                text = block.text.strip()
                kind = block.type
                # Render Block.tables to canonical HTML if no HTML table in text
                if block.tables and ("<table" not in text.lower() or not text):
                    rendered = render_tables_to_html(block.tables)
                    if rendered:
                        text = rendered
                        kind = "table"

                if self._settings.dehyphenate and text:
                    text = dehyphenate_text(text)

                if not text or self._drops(block, blocked, repeats):
                    continue

                if kind == "title" and text.lower() != doc_title.lower():
                    active_section = text

                # Cross-page header carry-over for continuation tables
                if kind == "table" or "<table" in text.lower():
                    text, last_table_header = self._handle_cross_page_table(
                        page.index, text, max_tokens, last_table_header
                    )

                unit = _Unit(
                    page=page.index,
                    block_id=block.id,
                    text=text,
                    tokens=self._counter.count(text),
                    kind=kind,
                    section=active_section,
                )
                row_table = self._settings.table_row_chunks and (
                    kind == "table" or "<table" in text.lower()
                )
                oversize = (self._settings.split_oversize and unit.tokens > max_tokens) or (
                    max_chars > 0 and len(text) > max_chars
                )
                if oversize or row_table:
                    units.extend(
                        _split_unit(
                            unit,
                            max_tokens,
                            self._counter,
                            self._settings.chars_per_token,
                            max_chars=max_chars,
                            one_row=row_table,
                        )
                    )
                else:
                    units.append(unit)
        return units

    def _handle_cross_page_table(
        self,
        page_index: int,
        text: str,
        max_tokens: int,
        last_table_header: tuple[int, str, int] | None,
    ) -> tuple[str, tuple[int, str, int] | None]:
        rows = [m.group(0) for m in ROW_RE.finditer(text)]
        if not rows:
            return text, last_table_header

        first_row = rows[0]
        n_cols = count_table_columns(first_row)
        has_head = HEAD_RE.search(text) is not None
        has_th = "<th" in first_row.lower()

        # If this table has its own recognized header, record it
        if has_head:
            head_match = HEAD_RE.search(text)
            header_html = head_match.group(0) if head_match else ""
            return text, (page_index, header_html, n_cols)

        header_split, _ = _header_split(rows, max_tokens, self._counter)
        if header_split:
            return text, (page_index, header_split, n_cols)

        # Continuation table: no header of its own, only <td> rows
        if last_table_header is not None and not has_th:
            prev_page, prev_header, prev_cols = last_table_header
            header_budget = max(1, max_tokens // HEADER_BUDGET_DIVISOR)
            if (
                page_index == prev_page + 1
                and n_cols == prev_cols
                and self._counter.count(prev_header) <= header_budget
            ):
                open_tag = OPEN_TABLE_RE.match(text)
                if open_tag:
                    prefix_len = open_tag.end()
                    text = text[:prefix_len] + prev_header + text[prefix_len:]
                else:
                    text = f"<table>{prev_header}" + text
                return text, (page_index, prev_header, prev_cols)

        return text, last_table_header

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

    def _pack(
        self, units: Sequence[_Unit], opts: ChunkOptions, max_chars: int = 0
    ) -> tuple[list[list[_Unit]], int]:
        """Chunk groups, plus the number of boundaries whose overlap came out short."""
        max_tokens = max(1, opts.max_tokens)
        overlap = min(max(0, opts.overlap), max_tokens - 1)
        groups: list[list[_Unit]] = []
        current: list[_Unit] = []
        accumulated_tokens = 0
        accumulated_chars = 0
        short_overlap = 0

        for unit in units:
            unit_chars = len(unit.text)
            sep_chars = 1 if current else 0
            candidate_chars = accumulated_chars + sep_chars + unit_chars

            overflow_chars = max_chars > 0 and candidate_chars > max_chars
            # Quick check: if accumulated tokens conservatively exceed budget
            overflow_tokens = (accumulated_tokens + 1 + unit.tokens > max_tokens) and (
                self._size([*current, unit]) > max_tokens
            )

            boundary = current and (unit.standalone or current[-1].standalone)
            if current and (overflow_chars or overflow_tokens or boundary):
                groups.append(current)
                if boundary:
                    current = []
                    trimmed = False
                else:
                    current, left_out = _tail(current, overlap)
                    trimmed = bool(left_out)
                # Trim overlap from start if candidate still overflows
                while current and (
                    (
                        max_chars > 0
                        and sum(len(u.text) for u in current) + len(current) + unit_chars
                        > max_chars
                    )
                    or self._size([*current, unit]) > max_tokens
                ):
                    current = current[1:]
                    trimmed = True
                if trimmed:
                    short_overlap += 1
                accumulated_tokens = sum(u.tokens for u in current) + max(0, len(current) - 1)
                accumulated_chars = sum(len(u.text) for u in current) + max(0, len(current) - 1)

            current.append(unit)
            accumulated_tokens += unit.tokens + (1 if len(current) > 1 else 0)
            accumulated_chars += len(unit.text) + (1 if len(current) > 1 else 0)

        if current:
            groups.append(current)
        return groups, short_overlap

    def _dedup_repeated_headers(self, groups: list[list[_Unit]]) -> None:
        """Drop the header a table repeats when it continues the table from the last page."""
        for group in groups:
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

    def _chunks(
        self,
        document_id: str,
        groups: Sequence[Sequence[_Unit]],
        *,
        doc_title: str = "",
        max_tokens: int = 0,
        max_chars: int = 0,
    ) -> list[Chunk]:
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
            body = "\n".join(unit.text for unit in group)
            if self._settings.prepend_context:
                body = _apply_context_prefix(
                    body,
                    group,
                    doc_title=doc_title,
                    counter=self._counter,
                    max_tokens=max_tokens,
                    max_chars=max_chars,
                    attrs=attrs,
                )
            chunks.append(
                Chunk(
                    id=_chunk_id(document_id, order),
                    document_id=document_id,
                    text=body,
                    order=order,
                    page_from=min(unit.page for unit in group),
                    page_to=max(unit.page for unit in group),
                    block_ids=tuple(unit.block_id for unit in group),
                    attrs=attrs,
                )
            )
        return chunks


__all__ = [
    "CELL_RE",
    "DEFAULT_DROP_TYPES",
    "DIGITS_RE",
    "HEADER_BUDGET_DIVISOR",
    "HEAD_RE",
    "MARKUP_RE",
    "MAX_REPEATED_HEADER_ROWS",
    "OPEN_TABLE_RE",
    "ROW_RE",
    "TABLE_CLOSE",
    "TR_CLOSE",
    "TR_OPEN_RE",
    "WORD_RE",
    "LayoutChunker",
    "LayoutSettings",
    "_Counter",
    "_Unit",
    "_as_row",
    "_cell_rows",
    "_chunk_id",
    "_close_dangling_row",
    "_content",
    "_counter_for",
    "_header_split",
    "_merge_short_groups",
    "_merge_short_tail",
    "_normalised",
    "_pack_pieces",
    "_page_counts",
    "_repeated_header",
    "_row_key",
    "_row_segments",
    "_row_to_rows",
    "_span",
    "_split_markup",
    "_split_table",
    "_split_text",
    "_split_unit",
    "_tail",
    "count_table_columns",
    "dehyphenate_text",
    "render_tables_to_html",
    "split_sentences",
]
