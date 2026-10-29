"""Reading order: geometry decides, emission order is only a fallback."""

from __future__ import annotations

import pytest
from ocrrag_core.types import BBox, Block, ChunkOptions, Document, Page
from ocrrag_plugin_chunker_layout import LayoutChunker, LayoutSettings, reading_order
from pydantic import ValidationError


def _block(block_id: str, box: tuple[float, float, float, float], text: str = "") -> Block:
    x0, y0, x1, y1 = box
    return Block(
        id=block_id, type="text", text=text or block_id, bbox=BBox(x0=x0, y0=y0, x1=x1, y1=y1)
    )


def _two_columns() -> list[Block]:
    """Two columns of four lines, emitted interleaved left/right as a model may do."""
    left = [_block(f"L{row}", (100, 100 + row * 100, 480, 160 + row * 100)) for row in range(4)]
    right = [_block(f"R{row}", (520, 100 + row * 100, 900, 160 + row * 100)) for row in range(4)]
    interleaved: list[Block] = []
    for pair in zip(left, right, strict=True):
        interleaved.extend(pair)
    return interleaved


def test_two_columns_read_column_by_column() -> None:
    ordered = reading_order(_two_columns())
    assert [block.id for block in ordered] == ["L0", "L1", "L2", "L3", "R0", "R1", "R2", "R3"]


def test_spanning_header_reads_before_columns() -> None:
    header = _block("H", (100, 20, 900, 60))
    ordered = reading_order([*_two_columns(), header])
    assert [block.id for block in ordered][:2] == ["H", "L0"]


def test_missing_geometry_keeps_emission_order() -> None:
    blocks = [_block("b", (100, 100, 200, 150)), Block(id="a", type="text", text="a")]
    assert [block.id for block in reading_order(blocks)] == ["b", "a"]


def test_single_column_is_sorted_by_position() -> None:
    shuffled = [
        _block("third", (100, 300, 900, 350)),
        _block("first", (100, 100, 900, 150)),
        _block("second", (100, 200, 900, 250)),
    ]
    assert [block.id for block in reading_order(shuffled)] == ["first", "second", "third"]


def test_reading_order_is_deterministic() -> None:
    blocks = _two_columns()
    assert reading_order(blocks) == reading_order(blocks)
    assert reading_order(list(reversed(blocks))) == reading_order(blocks)


def test_overlapping_boxes_fall_back_to_position() -> None:
    overlapping = [
        _block("lower", (100, 200, 900, 300)),
        _block("upper", (100, 100, 900, 250)),
    ]
    assert [block.id for block in reading_order(overlapping)] == ["upper", "lower"]


def _document(blocks: list[Block]) -> Document:
    return Document(
        id="doc",
        source="synthetic",
        content_hash="0",
        pages=(Page(index=0, width=1000, height=1000, blocks=tuple(blocks)),),
    )


async def test_chunker_packs_in_reading_order() -> None:
    chunker = LayoutChunker()
    await chunker.setup(LayoutSettings(), {})
    chunks = await chunker.chunk(
        _document(_two_columns()), ChunkOptions(max_tokens=10_000, overlap=0)
    )

    assert len(chunks) == 1
    assert chunks[0].text.split() == ["L0", "L1", "L2", "L3", "R0", "R1", "R2", "R3"]


async def test_chunker_can_keep_emission_order() -> None:
    chunker = LayoutChunker()
    await chunker.setup(LayoutSettings(reading_order="emission"), {})
    chunks = await chunker.chunk(
        _document(_two_columns()), ChunkOptions(max_tokens=10_000, overlap=0)
    )

    assert chunks[0].text.split() == ["L0", "R0", "L1", "R1", "L2", "R2", "L3", "R3"]


def test_gap_ratio_is_a_share_of_the_region() -> None:
    with pytest.raises(ValidationError):
        LayoutSettings(gap_ratio=0)
    with pytest.raises(ValidationError):
        LayoutSettings(gap_ratio=1)
