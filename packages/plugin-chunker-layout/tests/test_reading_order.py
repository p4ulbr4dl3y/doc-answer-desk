"""Reading order: geometry decides, emission order is only a fallback."""

from __future__ import annotations

import pytest
from ocrrag_core.types import BBox, Block, BlockType, ChunkOptions, Document, Page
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
    await chunker.setup(LayoutSettings(chars_per_token=4.0), {})
    chunks = await chunker.chunk(
        _document(_two_columns()), ChunkOptions(max_tokens=10_000, overlap=0)
    )

    assert len(chunks) == 1
    assert chunks[0].text.split() == ["L0", "L1", "L2", "L3", "R0", "R1", "R2", "R3"]


async def test_chunker_can_keep_emission_order() -> None:
    chunker = LayoutChunker()
    await chunker.setup(LayoutSettings(reading_order="emission", chars_per_token=4.0), {})
    chunks = await chunker.chunk(
        _document(_two_columns()), ChunkOptions(max_tokens=10_000, overlap=0)
    )

    assert chunks[0].text.split() == ["L0", "R0", "L1", "R1", "L2", "R2", "L3", "R3"]


def test_gap_ratio_is_a_share_of_the_region() -> None:
    with pytest.raises(ValidationError):
        LayoutSettings(gap_ratio=0)
    with pytest.raises(ValidationError):
        LayoutSettings(gap_ratio=1)


# --- a narrower gutter, and blocks that do not belong to the flow ------------


def _typed(
    block_id: str, box: tuple[float, float, float, float], kind: BlockType = "text"
) -> Block:
    x0, y0, x1, y1 = box
    return Block(id=block_id, type=kind, text=block_id, bbox=BBox(x0=x0, y0=y0, x1=x1, y1=y1))


def _tight_columns() -> list[Block]:
    """Two columns with a 1.2% gutter: below `gap_ratio`, so rows win and the order interleaves."""
    return [
        _typed("A0", (100, 100, 490, 300)),
        _typed("B0", (500, 120, 900, 320)),
        _typed("A1", (100, 340, 490, 540)),
        _typed("B1", (500, 360, 900, 560)),
    ]


def test_a_narrower_gutter_is_tried_before_rows() -> None:
    assert [block.id for block in reading_order(_tight_columns())] == ["A0", "B0", "A1", "B1"]
    ordered = reading_order(_tight_columns(), fallback_gap_ratio=0.005)
    assert [block.id for block in ordered] == ["A0", "A1", "B0", "B1"]


def test_a_figure_crossing_the_gutter_does_not_mix_the_columns() -> None:
    """A picture over both columns kills every band, so the page falls back to a y-sort."""
    page = [
        _typed("L0", (100, 100, 480, 300)),
        _typed("R0", (520, 120, 900, 320)),
        _typed("L1", (100, 320, 480, 520)),
        _typed("R1", (520, 340, 900, 540)),
        _typed("F", (100, 250, 900, 360), "figure"),
    ]
    assert [block.id for block in reading_order(page)] == ["L0", "R0", "F", "L1", "R1"]

    ordered = reading_order(page, keep_out=frozenset({"figure"}))
    assert [block.id for block in ordered] == ["L0", "F", "L1", "R0", "R1"]


def test_excluded_blocks_keep_their_vertical_place() -> None:
    columns = _two_columns()
    head = _typed("H", (100, 20, 900, 60), "header")
    foot = _typed("T", (100, 1000, 900, 1040), "footer")
    ordered = reading_order([head, *columns, foot], keep_out=frozenset({"header", "footer"}))
    assert [block.id for block in ordered] == [
        "H",
        "L0",
        "L1",
        "L2",
        "L3",
        "R0",
        "R1",
        "R2",
        "R3",
        "T",
    ]


def test_keep_out_does_not_disturb_a_page_that_already_cuts() -> None:
    columns = _two_columns()
    head = _typed("H", (100, 20, 900, 60), "header")
    with_kept = reading_order([head, *columns], keep_out=frozenset({"header"}))
    without = reading_order([head, *columns])
    assert [block.id for block in with_kept] == [block.id for block in without]
