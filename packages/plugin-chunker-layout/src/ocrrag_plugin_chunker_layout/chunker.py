"""Layout chunker: typed OCR blocks -> ordered, token-bounded chunks.

Blocks are atomic: a block never gets split, so `block_ids` always maps back to whole
IR blocks. Overlap is therefore carried by whole trailing blocks, not by a mid-block cut.
"""

from __future__ import annotations

import hashlib
import logging
import math
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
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


@dataclass(frozen=True, slots=True)
class _Unit:
    """One surviving block, ready for packing."""

    page: int
    block_id: str
    text: str
    tokens: int
    kind: str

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


def _tail(units: Sequence[_Unit], overlap: int) -> list[_Unit]:
    """Trailing whole blocks that fit into `overlap` tokens: the seed of the next chunk.

    A table never seeds overlap: duplicating a whole table into the next chunk buys no
    context and doubles its tokens in the index.
    """
    if overlap <= 0:
        return []
    tail: list[_Unit] = []
    total = 0
    for unit in reversed(units):
        if unit.is_table or total + unit.tokens > overlap:
            break
        tail.append(unit)
        total += unit.tokens
    tail.reverse()
    return tail


def _merge_short_tail(groups: list[list[_Unit]], min_tokens: int) -> list[list[_Unit]]:
    """A too-short tail is glued to the previous chunk instead of standing alone."""
    if min_tokens <= 0 or len(groups) < 2:
        return groups
    tail = groups[-1]
    if sum(unit.tokens for unit in tail) >= min_tokens:
        return groups
    previous = groups[-2]
    seen = {unit.block_id for unit in previous}
    previous.extend(unit for unit in tail if unit.block_id not in seen)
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
        units = self._units(doc)
        if not units:
            return []
        groups = _merge_short_tail(self._pack(units, opts), opts.min_tokens)
        return self._chunks(doc.id, groups)

    # --- internals ---------------------------------------------------------

    def _units(self, doc: Document) -> list[_Unit]:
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
                units.append(
                    _Unit(
                        page=page.index,
                        block_id=block.id,
                        text=text,
                        tokens=self._counter.count(text),
                        kind=block.type,
                    )
                )
        return units

    def _pack(self, units: Sequence[_Unit], opts: ChunkOptions) -> list[list[_Unit]]:
        max_tokens = max(1, opts.max_tokens)
        overlap = min(max(0, opts.overlap), max_tokens - 1)
        groups: list[list[_Unit]] = []
        current: list[_Unit] = []
        tokens = 0
        for unit in units:
            if current and tokens + unit.tokens > max_tokens:
                groups.append(current)
                # Tables start a fresh chunk: overlap is dropped until the block fits whole.
                current = _tail(current, overlap)
                tokens = sum(seed.tokens for seed in current)
                while current and tokens + unit.tokens > max_tokens:
                    tokens -= current.pop(0).tokens
            current.append(unit)
            tokens += unit.tokens
        if current:
            groups.append(current)
        return groups

    def _chunks(self, document_id: str, groups: Sequence[Sequence[_Unit]]) -> list[Chunk]:
        return [
            Chunk(
                id=_chunk_id(document_id, order),
                document_id=document_id,
                text="\n".join(unit.text for unit in group),
                order=order,
                page_from=min(unit.page for unit in group),
                page_to=max(unit.page for unit in group),
                block_ids=tuple(unit.block_id for unit in group),
            )
            for order, group in enumerate(groups)
        ]


__all__ = ["DEFAULT_DROP_TYPES", "LayoutChunker", "LayoutSettings"]
