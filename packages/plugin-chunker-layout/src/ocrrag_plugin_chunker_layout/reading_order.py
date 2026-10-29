"""Geometric reading order: XY-cut over block boxes, no domain rules.

OCR models do not guarantee that blocks arrive in reading order: on the reference corpus
about a third of the pages go back up the page at least once. Packing chunks in emission
order therefore mixes columns and sections.

XY-cut is the standard layout-independent answer: recursively split a region at the
widest empty band, first between columns, then between rows, until no band is wide
enough. The only parameter is the band width as a *share of the region*, so it does not
depend on dpi, page size or document type. When geometry is missing or boxes overlap so
that no band exists, the function falls back to a stable position sort, and when any
block has no box at all it returns the emission order untouched: guessing there would
be worse than trusting the model.
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import cast

from ocrrag_core.types import BBox, Block

DEFAULT_GAP_RATIO = 0.02

Box = tuple[float, float, float, float]


def reading_order(
    blocks: Sequence[Block], *, gap_ratio: float = DEFAULT_GAP_RATIO
) -> tuple[Block, ...]:
    """Blocks in geometric reading order, or unchanged when geometry is incomplete."""
    if len(blocks) < 2 or any(block.bbox is None for block in blocks):
        return tuple(blocks)
    return tuple(_xy_cut(list(blocks), gap_ratio))


def _box(block: Block) -> Box:
    # `reading_order` returns early unless every block has a box, so this is a type
    # narrowing, not a runtime guard: an assert here would be an ARCH005 violation.
    bbox = cast("BBox", block.bbox)
    return (bbox.x0, bbox.y0, bbox.x1, bbox.y1)


def _position(block: Block) -> tuple[float, float, str]:
    x0, y0, _, _ = _box(block)
    return (y0, x0, block.id)


def _best_cut(
    blocks: list[Block], low: int, high: int, gap_ratio: float
) -> tuple[float, list[Block], list[Block]] | None:
    """Split at the widest band that no block crosses, if it is wide enough."""
    ordered = sorted(blocks, key=lambda block: (_box(block)[low], _box(block)[high], block.id))
    reach = _box(ordered[0])[high]
    best_gap = 0.0
    best_index = -1
    for index in range(1, len(ordered)):
        gap = _box(ordered[index])[low] - reach
        if gap > best_gap:
            best_gap = gap
            best_index = index
        reach = max(reach, _box(ordered[index])[high])

    extent = max(_box(block)[high] for block in blocks) - min(_box(block)[low] for block in blocks)
    if best_index < 0 or extent <= 0 or best_gap < gap_ratio * extent:
        return None
    return best_gap / extent, ordered[:best_index], ordered[best_index:]


def _xy_cut(blocks: list[Block], gap_ratio: float) -> list[Block]:
    if len(blocks) <= 1:
        return blocks
    # Columns first: a full-height gutter is the strongest reading-order signal, and any
    # block spanning the gutter (header, banner, table) removes the cut, which then falls
    # back to rows. This is the classic XY-cut priority, not a corpus-tuned rule.
    columns = _best_cut(blocks, 0, 2, gap_ratio)
    if columns is not None:
        _, first, second = columns
        return _xy_cut(first, gap_ratio) + _xy_cut(second, gap_ratio)
    rows = _best_cut(blocks, 1, 3, gap_ratio)
    if rows is not None:
        _, first, second = rows
        return _xy_cut(first, gap_ratio) + _xy_cut(second, gap_ratio)
    return sorted(blocks, key=_position)


__all__ = ["DEFAULT_GAP_RATIO", "reading_order"]
