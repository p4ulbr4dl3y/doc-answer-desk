"""The doubt report and the chunker must answer the same question the same way.

`ocrrag_core.review` mirrors the chunker's rule: a page is read by geometry only when a band
separates it, and the report must not describe a threshold the chunker has stopped using.
Two implementations are unavoidable here — one drives ordering, the other a human-facing
report — so the binding is a test rather than a comment.
"""

from __future__ import annotations

from ocrrag_core.review import GAP_RATIO, finds_a_cut
from ocrrag_core.types import BBox, Block
from ocrrag_plugin_chunker_layout.reading_order import DEFAULT_GAP_RATIO, _finds_a_cut


def _block(name: str, box: tuple[float, float, float, float], kind: str = "text") -> Block:
    return Block(
        id=name,
        type=kind,
        text=f"блок {name}",
        bbox=BBox(x0=box[0], y0=box[1], x1=box[2], y1=box[3]),
    )


def _rects(blocks: list[Block]) -> list[tuple[float, float, float, float]]:
    return [(b.bbox.x0, b.bbox.y0, b.bbox.x1, b.bbox.y1) for b in blocks if b.bbox]


def _two_columns() -> list[Block]:
    return [
        _block("l1", (100, 100, 480, 300)),
        _block("l2", (100, 320, 480, 520)),
        _block("r1", (520, 100, 900, 300)),
        _block("r2", (520, 320, 900, 520)),
    ]


def _dense_column() -> list[Block]:
    """Paragraphs that touch: no band anywhere, and every line spans the same width."""
    return [_block(f"d{i}", (100, 100 + i * 190, 900, 290 + i * 190)) for i in range(4)]


def _columns_under_a_banner() -> list[Block]:
    return [*_two_columns(), _block("fig", (100, 250, 900, 360), kind="figure")]


def _rows_with_gaps() -> list[Block]:
    return [_block(f"r{i}", (100, 100 + i * 120, 900, 160 + i * 120)) for i in range(3)]


def test_the_report_uses_the_chunkers_gap() -> None:
    assert GAP_RATIO == DEFAULT_GAP_RATIO


def test_both_call_two_columns_cut() -> None:
    blocks = _two_columns()

    assert finds_a_cut(_rects(blocks)) is True
    assert _finds_a_cut(blocks, DEFAULT_GAP_RATIO) is True


def test_both_call_a_dense_single_column_uncut() -> None:
    blocks = _dense_column()

    assert finds_a_cut(_rects(blocks)) is False
    assert _finds_a_cut(blocks, DEFAULT_GAP_RATIO) is False


def test_both_call_a_banner_over_the_gutter_uncut() -> None:
    """The case the report exists for: one picture removes every band on the page."""
    blocks = _columns_under_a_banner()

    assert finds_a_cut(_rects(blocks)) is False
    assert _finds_a_cut(blocks, DEFAULT_GAP_RATIO) is False


def test_both_call_stacked_rows_cut() -> None:
    blocks = _rows_with_gaps()

    assert finds_a_cut(_rects(blocks)) is True
    assert _finds_a_cut(blocks, DEFAULT_GAP_RATIO) is True
