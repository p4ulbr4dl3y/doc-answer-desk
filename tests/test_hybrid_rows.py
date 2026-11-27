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

from hybrid_rows import build, chunk_query, fragments, window  # noqa: E402
from ocrrag_core.types import Chunk  # noqa: E402

FIRST = "0123456789abcdef"
SECOND = "fedcba9876543210"
THIRD = "aaaabbbbccccdddd"


def observation() -> str:
    return (
        "Новых фрагментов: 2.\n"
        f"[{FIRST}] document=annual pages=3-4\nставка выросла до 38,7 процента\n\n"
        f"[{SECOND}] document=other pages=7-7\nдругой год, другая ставка\n"
    )


def test_the_fold_reads_the_corpus_the_stand_ran_against() -> None:
    """v2 lives in one table for every namespace: an id without its namespace is not one row."""
    query, extra = chunk_query("eval_chunks", None)
    assert "from eval_chunks" in query
    assert extra == ()

    query, extra = chunk_query("metal_chunks", "doc2seek-distill_v2_giga_1024_ba85939c")
    assert "from metal_chunks" in query
    assert "ns = %s" in query
    assert extra == ("doc2seek-distill_v2_giga_1024_ba85939c",)


def test_an_ambiguous_table_is_refused_not_guessed() -> None:
    import pytest

    with pytest.raises(ValueError, match="--ns is required"):
        chunk_query("metal_chunks", None)
    with pytest.raises(ValueError, match="unknown chunk table"):
        chunk_query("chunks", None)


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
    assert skipped == {"no_row": 1, "empty_window": 1, "text_from_corpus": 0, "text_from_tool": 0}
    first = built[0]
    second = next(row for row in built if row["meta"]["query"] == "q2")
    assert first["meta"]["variant"] == "positive"
    assert first["meta"]["window_ids"] == [FIRST, SECOND]
    assert first["completion"][0]["content"] == "38,7"
    # The served shape puts the question last (ADR-0116); the dataset is built by the same
    # function, so a row whose question opened the turn would mean training and serving split.
    assert first["prompt"][1]["content"].endswith("Вопрос: q1")
    # The empty window is still a row: "plain refuses on an empty window" is half the measurement.
    assert second["meta"]["variant"] == "refusal"
    assert second["meta"]["source_chunk_id"] == ""
    assert second["meta"]["window_ids"] == []
    assert second["prompt"][1]["content"].endswith("Вопрос: q2")


def chunk(chunk_id: str, text: str, *, order: int = 0) -> Chunk:
    return Chunk(id=chunk_id, document_id="annual", text=text, order=order, page_from=3, page_to=4)


def test_the_corpus_wins_over_a_truncated_observation() -> None:
    """The tool cut the fragment at 2400 chars; production gives plain 3200 of the chunk."""
    stub = f"[{FIRST}] document=annual pages=3-4\nставка выросла до 38,7 процента"
    full = "ставка выросла до 38,7 процента\n\nТаблица 9а. Ключевые показатели\nипотека 12,4"
    row = {"query": "q", "window_text": stub, "window_ids": [FIRST]}
    chunks = {FIRST: chunk(FIRST, full)}
    kept, text = window(row, max_fragments=5, chunks=chunks)
    assert kept == [FIRST]
    assert "ипотека 12,4" in text
    assert "pages=3-4" in text


def test_a_chunk_missing_from_the_corpus_falls_back_to_the_observation() -> None:
    stand = [{"query": "q1", "window_text": observation(), "window_ids": [FIRST, SECOND]}]
    rows = {"q1": {"meta": {"query": "q1", "reference": "38,7", "fact_elsewhere": True}}}
    built, counts = build(
        stand, rows, max_fragments=5, chunks={FIRST: chunk(FIRST, "полный текст")}
    )
    assert counts["text_from_corpus"] == 1
    assert counts["text_from_tool"] == 1
    text = built[0]["prompt"][1]["content"]
    assert "полный текст" in text
    assert "другой год" in text


def test_normalized_tables_remove_the_markup_before_the_cap() -> None:
    html = "<table><tr><td>Омская область</td><td>5,4</td></tr></table>"
    row = {"window_text": observation(), "window_ids": [FIRST]}
    chunks = {FIRST: chunk(FIRST, html)}
    _, raw = window(row, max_fragments=5, chunks=chunks)
    _, clean = window(row, max_fragments=5, chunks=chunks, tables=True)
    assert "<td" in raw
    assert "<td" not in clean
    assert "Омская область | 5,4" in clean


def test_a_row_whose_fact_was_handed_over_is_not_a_refusal_row() -> None:
    """A `stop` row has `fact_elsewhere=False` and the answer already in the window it holds.

    The fold labelled it a refusal row, so the stand's `refusal_right` called the refusals on it
    correct and the grounded answers on it false - 22 control rows in the v2 fold, 15 in the v1
    one, every one of them with five fragments in the window.
    """
    stand = [{"query": "q1", "window_text": observation(), "window_ids": [FIRST, SECOND]}]
    rows = {
        "q1": {
            "meta": {
                "query": "q1",
                "reference": "38,7",
                "fact_elsewhere": False,
                "fact_in_prompt": True,
                "variant": "stop",
                "id": "doc:stop:abc",
            }
        }
    }
    built, _ = build(stand, rows, max_fragments=5)
    meta = built[0]["meta"]
    assert meta["variant"] == "positive"
    assert meta["fact_in_prompt"] is True
    assert meta["answerable_source"] == "stop"
    assert built[0]["completion"][0]["content"] == "38,7"


def test_a_corpus_without_the_document_stays_a_refusal_row() -> None:
    """`unanswerable` outranks the rest: a row built without the document is refused."""
    stand = [{"query": "q1", "window_text": observation(), "window_ids": [FIRST, SECOND]}]
    rows = {
        "q1": {
            "meta": {
                "query": "q1",
                "reference": "38,7",
                "fact_elsewhere": False,
                "fact_in_prompt": True,
                "unanswerable": True,
                "variant": "give-up",
                "id": "doc:give-up:abc",
            }
        }
    }
    built, _ = build(stand, rows, max_fragments=5)
    assert built[0]["meta"]["variant"] == "refusal"
    assert built[0]["completion"][0]["content"] == "ОТКАЗ"
