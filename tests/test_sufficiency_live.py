"""The live-window judge probe: which rows it may count, and how it ranks them."""

from __future__ import annotations

import json
import pathlib
import sys

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "labs"))

from sufficiency_live import auc, live_label, load_labels  # noqa: E402


def test_only_labelled_rows_of_the_requested_split_are_counted(tmp_path: pathlib.Path) -> None:
    """An `ambiguous` row has no defensible label, and counting one either way poisons the set."""
    rows = [
        {"question": "a", "meta": {"id": "1", "variant": "refusal", "split": "test"}},
        {"question": "b", "meta": {"id": "2", "variant": "positive", "split": "test"}},
        {"question": "c", "meta": {"id": "3", "variant": "ambiguous", "split": "test"}},
        {"question": "d", "meta": {"id": "4", "variant": "refusal", "split": "val"}},
        {"question": "e", "meta": {"variant": "refusal", "split": "test"}, "id": "5"},
    ]
    path = tmp_path / "rows.jsonl"
    path.write_text("".join(json.dumps(row) + "\n" for row in rows))

    got = load_labels(path, "test")

    assert [row["key"] for row in got] == ["1:refusal", "2:positive", "5:refusal"]
    assert [row["gold"] for row in got] == [1, 0, 1]


def test_auc_counts_a_tie_as_half_and_survives_one_class() -> None:
    assert auc([(2.0, 1), (1.0, 0)]) == 1.0
    assert auc([(1.0, 1), (2.0, 0)]) == 0.0
    assert auc([(1.0, 1), (1.0, 0)]) == 0.5
    assert auc([(1.0, 1), (0.5, 1)]) != auc([(1.0, 1), (0.5, 1)])  # NaN is not equal to itself


def test_a_live_label_is_the_window_and_short_references_prove_nothing() -> None:
    """The dataset's refusal label describes an engineered window; production has no such window."""
    window = "Ключевая ставка с 15 августа 2023 года — 12,0% годовых. [9c1f2a3b4d5e6f70]"
    # The reference is in the window: refusing this row would have been wrong.
    assert live_label(window, "12,0 — Ключевая ставка, % годовых (АВГ 2023)") == 0
    # Absent: this is a refusal the product may honestly make.
    assert live_label(window, "26,9 — добыча угля за август 2025") == 1
    # A four-character reference matches any window of that year and cannot label anything.
    assert live_label(window, "2019") is None
    assert live_label(window, "") is None
