"""The join between the searcher and the answerer is a prompt, and a prompt built wrong is silent.

The two halves were measured separately, and the seam was nobody's: a window handed over in the
wrong order, a tool header read as evidence, or a fold that drops the fragment holding the fact
all look like "plain refuses" in the report. So the folding is pinned here.
"""

from __future__ import annotations

import pathlib
import sys

REPO = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO / "labs"))

from hybrid_rows import build, fragments, window  # noqa: E402

FIRST = "0123456789abcdef"
SECOND = "fedcba9876543210"
THIRD = "aaaabbbbccccdddd"


def observation() -> str:
    return (
        "Новых фрагментов: 2.\n"
        f"[{FIRST}] document=annual pages=3-4\nставка выросла до 38,7 процента\n\n"
        f"[{SECOND}] document=other pages=7-7\nдругой год, другая ставка\n"
    )


def test_the_tool_header_is_not_evidence() -> None:
    blocks = fragments(observation())
    assert [chunk_id for chunk_id, _ in blocks] == [FIRST, SECOND]
    assert not any("Новых фрагментов" in block for _, block in blocks)


def test_the_fold_follows_the_order_the_searcher_found() -> None:
    row = {"window_text": observation(), "window_ids": [SECOND, FIRST]}
    kept, text = window(row, max_fragments=1)
    assert kept == [SECOND]
    assert "other pages" in text
    assert "38,7" not in text


def test_a_block_the_list_forgot_still_reaches_plain() -> None:
    """`window_ids` and the text can disagree; the text is what the model read."""
    row = {"window_text": observation(), "window_ids": [SECOND]}
    kept, _ = window(row, max_fragments=5)
    assert kept == [SECOND, FIRST]


def test_the_cap_is_the_products_cap() -> None:
    text = observation() + (f"\n[{THIRD}] document=third pages=1-1\nтретий фрагмент\n")
    row = {"window_text": text, "window_ids": [FIRST, SECOND, THIRD]}
    kept, rendered = window(row, max_fragments=2)
    assert kept == [FIRST, SECOND]
    assert THIRD not in rendered


def test_build_files_one_row_per_run_and_says_what_it_skipped() -> None:
    stand = [
        {"query": "q1", "window_text": observation(), "window_ids": [FIRST, SECOND]},
        {"query": "q1", "window_text": observation(), "window_ids": [FIRST, SECOND]},
        # A run that found nothing hands over no fragments: plain cannot be asked to answer it.
        {"query": "q2", "window_text": "", "window_ids": []},
        {"query": "q3", "window_text": observation(), "window_ids": [FIRST]},
        {"query": "q4", "error": "HTTPError: boom"},
    ]
    rows = {
        "q1": {
            "meta": {
                "query": "q1",
                "reference": "38,7",
                "fact_elsewhere": True,
                "source_chunk_id": FIRST,
                "id": "doc:stop:abc",
            }
        },
        "q2": {"meta": {"query": "q2", "reference": "", "fact_elsewhere": False}},
    }
    built, skipped = build(stand, rows, max_fragments=5)
    assert len(built) == 3
    assert skipped == {"no_row": 1, "empty_window": 1}
    first = built[0]
    second = next(row for row in built if row["meta"]["query"] == "q2")
    assert first["meta"]["variant"] == "positive"
    assert first["meta"]["window_ids"] == [FIRST, SECOND]
    assert first["completion"][0]["content"] == "38,7"
    assert first["prompt"][1]["content"].startswith("Вопрос: q1")
    # The empty window is still a row: "plain refuses on an empty window" is half the measurement.
    assert second["meta"]["variant"] == "refusal"
    assert second["meta"]["source_chunk_id"] == ""
    assert second["meta"]["window_ids"] == []
    assert second["prompt"][1]["content"].startswith("Вопрос: q2")
