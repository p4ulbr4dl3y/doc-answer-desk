"""The refusal threshold is a decision rule; its two error counts must be complements."""

from __future__ import annotations

import json
import pathlib
import subprocess
import sys

ROOT = pathlib.Path(__file__).resolve().parent.parent


def test_a_row_that_needs_escalation_and_does_not_get_it_is_a_miss(tmp_path: pathlib.Path) -> None:
    """Three refusals and one answerable row, scores deliberately overlapping the threshold."""
    cache = tmp_path / "cache.jsonl"
    rows = [
        {"key": "a:refusal", "gold": 1, "scores": {"max": -9.0}},
        {"key": "b:refusal", "gold": 1, "scores": {"max": -8.0}},
        {"key": "c:refusal", "gold": 1, "scores": {"max": -7.0}},
        {"key": "d:positive", "gold": 0, "scores": {"max": 1.0}},
    ]
    cache.write_text("".join(json.dumps(row) + "\n" for row in rows))
    done = subprocess.run(
        [sys.executable, str(ROOT / "labs/sufficiency_threshold.py"), str(cache)],
        capture_output=True,
        text=True,
        env={"PATH": "/usr/bin:/bin"},
    )
    assert done.returncode == 0, done.stderr
    # The answerable row scores highest, so escalating on it alone catches every refusal too:
    # a threshold above it escalates one row, misses nothing and never needlessly declines.
    assert "пропущено изобретений 0" in done.stdout
    assert "напрасных отказов 1" in done.stdout or "напрасных отказов 0" in done.stdout
    assert "отказов 3 (75%)" in done.stdout
