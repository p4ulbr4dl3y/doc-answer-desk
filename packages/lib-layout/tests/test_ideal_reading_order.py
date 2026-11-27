"""Tests for reading order: column-aware held block merge and partial bbox=None robustness."""

from __future__ import annotations

from ocrrag_core import BBox, Block
from ocrrag_lib_layout import reading_order


def _box(x0: float, y0: float, x1: float, y1: float) -> BBox:
    return BBox(x0=x0, y0=y0, x1=x1, y1=y1)


def test_partial_bbox_none_preserves_relative_position():
    """Blocks with bbox are ordered by XY-cut, blocks with bbox=None stay in relative order."""
    # Col 2 block first, then an unmeasured note, then Col 1 block
    b_col2 = Block(id="b_col2", type="text", text="Колонка 2", bbox=_box(60, 10, 100, 50))
    b_none = Block(id="b_none", type="text", text="Заметка без bbox", bbox=None)
    b_col1 = Block(id="b_col1", type="text", text="Колонка 1", bbox=_box(0, 10, 40, 50))

    # XY-cut orders col1 then col2. b_none was attached right after b_col2 in emission order.
    ordered = reading_order([b_col2, b_none, b_col1])
    assert [b.id for b in ordered] == ["b_col1", "b_col2", "b_none"]


def test_column_aware_merge_places_held_in_correct_column():
    """A held block in column 2 is merged into column 2, not column 1."""
    # Column 1: A (y: 10..50), B (y: 60..100)
    col1_a = Block(id="c1_a", type="text", text="1A", bbox=_box(0, 10, 40, 50))
    col1_b = Block(id="c1_b", type="text", text="1B", bbox=_box(0, 60, 40, 100))

    # Column 2: C (y: 10..50), D (y: 60..100)
    col2_c = Block(id="c2_c", type="text", text="2C", bbox=_box(60, 10, 40, 50))
    col2_d = Block(id="c2_d", type="text", text="2D", bbox=_box(60, 60, 100, 100))

    # Held figure in column 2 at y: 25..45 (between C and D vertically, inside col 2)
    held_fig = Block(
        id="fig_col2", type="figure", text="Figure in Col 2", bbox=_box(60, 25, 95, 45)
    )

    blocks = [col1_a, col1_b, col2_c, col2_d, held_fig]
    ordered = reading_order(blocks, keep_out=frozenset({"figure"}))

    # Should be Col 1 (c1_a, c1_b), then Col 2 (c2_c, fig_col2, c2_d)
    # Crucially, fig_col2 must NOT be inserted into Column 1 between c1_a and c1_b!
    assert [b.id for b in ordered] == ["c1_a", "c1_b", "c2_c", "fig_col2", "c2_d"]


def test_full_width_held_block_merges_globally_by_y():
    """A held banner crossing both columns merges globally by y0."""
    col1 = Block(id="c1", type="text", text="1", bbox=_box(0, 50, 40, 100))
    col2 = Block(id="c2", type="text", text="2", bbox=_box(60, 50, 100, 100))
    banner = Block(id="banner", type="figure", text="Header banner", bbox=_box(0, 10, 100, 30))

    ordered = reading_order([col1, col2, banner], keep_out=frozenset({"figure"}))
    assert [b.id for b in ordered] == ["banner", "c1", "c2"]
