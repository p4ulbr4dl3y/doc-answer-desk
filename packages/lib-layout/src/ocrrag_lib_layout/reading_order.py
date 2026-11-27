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

A page-wide band can also be *removed* by a block that has nothing to do with the text
flow: a figure, a banner, a running head stretched across both columns. `keep_out` retries
the cut over the remaining blocks and puts the excluded ones back by vertical position, so
one picture in the middle of a two-column page stops poisoning the whole page.
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import cast

from ocrrag_core import BBox, Block

DEFAULT_GAP_RATIO = 0.02

Box = tuple[float, float, float, float]


def reading_order(
    blocks: Sequence[Block],
    *,
    gap_ratio: float = DEFAULT_GAP_RATIO,
    keep_out: frozenset[str] = frozenset(),
    fallback_gap_ratio: float = 0.0,
) -> tuple[Block, ...]:
    """Blocks in geometric reading order, or unchanged when geometry is incomplete.

    `keep_out` block types do not take part in the cut; they are merged back by position
    with the order found for the rest. `fallback_gap_ratio` is a second, narrower attempt
    for pages whose gutter is thinner than `gap_ratio`; zero means one attempt.
    """
    if len(blocks) < 2:
        return tuple(blocks)
    valid_blocks = [b for b in blocks if b.bbox is not None]
    if len(valid_blocks) < 2:
        return tuple(blocks)

    if len(valid_blocks) < len(blocks):
        # Preserve relative positions of blocks without bbox relative to their preceding block
        ordered_valid = list(
            _reading_order_valid(
                valid_blocks,
                gap_ratio=gap_ratio,
                keep_out=keep_out,
                fallback_gap_ratio=fallback_gap_ratio,
            )
        )
        # Group None-bbox blocks by the id of the preceding valid block (or None if leading)
        attached_after: dict[str, list[Block]] = {}
        leading: list[Block] = []
        last_valid_id: str | None = None
        for block in blocks:
            if block.bbox is None:
                if last_valid_id is None:
                    leading.append(block)
                else:
                    attached_after.setdefault(last_valid_id, []).append(block)
            else:
                last_valid_id = block.id

        reconstructed: list[Block] = list(leading)
        for block in ordered_valid:
            reconstructed.append(block)
            if block.id in attached_after:
                reconstructed.extend(attached_after[block.id])
        return tuple(reconstructed)

    return tuple(
        _reading_order_valid(
            valid_blocks,
            gap_ratio=gap_ratio,
            keep_out=keep_out,
            fallback_gap_ratio=fallback_gap_ratio,
        )
    )


def _reading_order_valid(
    blocks: list[Block],
    *,
    gap_ratio: float,
    keep_out: frozenset[str],
    fallback_gap_ratio: float,
) -> list[Block]:
    source = list(blocks)
    floor = fallback_gap_ratio if fallback_gap_ratio > 0 else 0.0
    if _finds_a_cut(source, gap_ratio, floor):
        return _xy_cut(source, gap_ratio, floor)
    held = [block for block in source if block.type in keep_out]
    body = [block for block in source if block.type not in keep_out]
    if held and len(body) > 1 and _finds_a_cut(body, gap_ratio, floor):
        return _merge_by_position(_xy_cut(body, gap_ratio, floor), held)
    return _xy_cut(source, gap_ratio, floor)


def _finds_a_cut(blocks: list[Block], gap_ratio: float, floor: float = 0.0) -> bool:
    """Whether the top level of the cut separates anything at all."""
    return _column_cut(blocks, gap_ratio, floor) is not None or (
        _best_cut(blocks, 1, 3, gap_ratio) is not None
    )


def _column_cut(
    blocks: list[Block], gap_ratio: float, floor: float
) -> tuple[float, list[Block], list[Block]] | None:
    """The gutter, or a thinner one when a page's columns are closer than `gap_ratio`.

    Columns are tried before rows at every level, so a narrower second attempt must be
    tried here too: otherwise a page whose gutter is 1% wide is cut into rows and reads
    across both columns, which is the interleaving the cut exists to prevent.
    """
    cut = _best_cut(blocks, 0, 2, gap_ratio)
    if cut is None and floor > 0:
        cut = _best_cut(blocks, 0, 2, floor)
    return cut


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


def _xy_cut(blocks: list[Block], gap_ratio: float, floor: float = 0.0) -> list[Block]:
    if len(blocks) <= 1:
        return blocks
    # Columns first: a full-height gutter is the strongest reading-order signal, and any
    # block spanning the gutter (header, banner, table) removes the cut, which then falls
    # back to rows. This is the classic XY-cut priority, not a corpus-tuned rule.
    columns = _column_cut(blocks, gap_ratio, floor)
    if columns is not None:
        _, first, second = columns
        return _xy_cut(first, gap_ratio, floor) + _xy_cut(second, gap_ratio, floor)
    rows = _best_cut(blocks, 1, 3, gap_ratio)
    if rows is not None:
        _, first, second = rows
        return _xy_cut(first, gap_ratio, floor) + _xy_cut(second, gap_ratio, floor)
    return sorted(blocks, key=_position)


def _merge_by_position(body: list[Block], held: list[Block]) -> list[Block]:
    """Put excluded blocks back into their column or position."""
    merged = list(body)
    for block in sorted(held, key=_position):
        bx0, by0, bx1, _ = _box(block)
        # Find blocks in merged that horizontally overlap with block
        overlapping_indices: list[int] = []
        for idx, other in enumerate(merged):
            ox0, _, ox1, _ = _box(other)
            overlap = min(bx1, ox1) - max(bx0, ox0)
            if overlap > 0.05 * min(bx1 - bx0, ox1 - ox0):
                overlapping_indices.append(idx)
        if overlapping_indices and len(overlapping_indices) < len(merged):
            # Block belongs to a specific column subset: insert by y0 within that column
            target = next(
                (idx for idx in overlapping_indices if _box(merged[idx])[1] >= by0),
                overlapping_indices[-1] + 1,
            )
            merged.insert(target, block)
        else:
            # Full-width or no horizontal overlap: insert by y0 globally
            target = next(
                (pos for pos, other in enumerate(merged) if _box(other)[1] >= by0),
                len(merged),
            )
            merged.insert(target, block)
    return merged


__all__ = ["DEFAULT_GAP_RATIO", "reading_order"]
