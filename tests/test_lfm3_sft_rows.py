"""Which rows reach the trainer, and in what order.

A cut completion is not a cheaper sample, it is a wrong target: the loss lives in the tail.
So the window decides membership, and `--longest` exists to make a probe fail on the sample
that would have killed the run at step 70.

    uv run pytest tests/test_lfm3_sft_rows.py
"""

from __future__ import annotations

import pathlib
import sys

import pytest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent / "labs"))

from lfm3_sft import select_rows

ROWS = [{"id": n} for n in ("a", "b", "c", "d")]
LENGTHS = [100, 9000, 300, 8000]


def test_over_window_rows_are_dropped_and_counted() -> None:
    kept, dropped = select_rows(ROWS, LENGTHS, max_length=4096)
    assert [row["id"] for row in kept] == ["a", "c"]
    assert dropped == 2


def test_no_window_keeps_everything() -> None:
    kept, dropped = select_rows(ROWS, LENGTHS)
    assert kept == ROWS
    assert dropped == 0


def test_longest_ranks_what_fit_and_never_exceeds_the_window() -> None:
    kept, _ = select_rows(ROWS, LENGTHS, max_length=8000, longest=1)
    # 9000 is above the window, so the worst case that fits is 8000, not the true maximum.
    assert [row["id"] for row in kept] == ["d"]


def test_limit_keeps_file_order_not_length_order() -> None:
    kept, _ = select_rows(ROWS, LENGTHS, limit=2)
    assert [row["id"] for row in kept] == ["a", "b"]


def test_lengths_and_rows_must_align() -> None:
    with pytest.raises(ValueError, match="zip"):
        select_rows(ROWS, LENGTHS[:2])
