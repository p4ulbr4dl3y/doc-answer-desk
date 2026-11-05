"""The eval tool is a measuring instrument, and this project has been lied to by its own report.

The plain adapter was reported as "95% refusals" on one test and 86% on another, and "16 rows of
invented numbers" that were read from the window. So the pieces that decide a number - which row
represents a question, how a group is stratified, how a rate is formed - are pinned here, not
inspected by eye after a paid run.
"""

from __future__ import annotations

import json
import pathlib
import sys

REPO = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO / "labs"))

from deep_rollout_eval import first_rows, parse_call, queries_of, summarise  # noqa: E402


def row(query: str, *, turn: str, reference: str = "38,7", extra: int = 0) -> dict:
    prompt = [
        {"role": "system", "content": "s"},
        {"role": "user", "content": "Вопрос: " + query + ("x" * extra)},
    ]
    return {
        "prompt": prompt,
        "meta": {"query": query, "reference": reference, "turn": turn, "fact_elsewhere": True},
    }


def write(tmp_path: pathlib.Path, rows: list[dict]) -> pathlib.Path:
    path = tmp_path / "rows.jsonl"
    path.write_text("".join(json.dumps(item, ensure_ascii=False) + "\n" for item in rows))
    return path


def test_one_row_per_question_and_the_shortest_wins(tmp_path: pathlib.Path) -> None:
    """A question sampled at three turns must not weigh three times, and turn 0 is the shortest."""
    path = write(
        tmp_path,
        [
            row("q1", turn="tool_call", extra=500),
            row("q1", turn="final", extra=0),
            row("q2", turn="final", extra=10),
            # No reference means it cannot be scored; it must not enter the sample at all.
            {"prompt": [{"role": "user", "content": "Вопрос: q3"}], "meta": {"query": "q3"}},
        ],
    )
    rows = first_rows(path)
    assert [item["meta"]["query"] for item in rows] == ["q1", "q2"]
    assert rows[0]["meta"]["turn"] == "final"


def test_parse_call_reads_the_xml_and_nothing_else() -> None:
    body = (
        "<tool_call><function=search_documents>"
        "<parameter=queries>ставка\nналог</parameter>"
        "</function></tool_call>"
    )
    assert queries_of(parse_call(body) or {}) == ["ставка", "налог"]
    assert parse_call("Ответ: 38,7 процента [0123456789abcdef].") is None


def test_summary_stratifies_by_what_the_corpus_allows() -> None:
    """Refusal is right on an empty corpus and wrong on a full one, so one rate cannot hold both."""
    base = {
        "citations_valid": True,
        "figures_outside": [],
        "number_recall": 1.0,
        "reward": 2.0,
        "tool_calls": 2,
        "duplicates": 0,
        "malformed": 0,
        "seconds": 5.0,
        "terms": {},
    }
    rows = [
        {**base, "fact_elsewhere": True, "found": True, "refused": False},
        {**base, "fact_elsewhere": True, "found": False, "refused": True},
        {**base, "fact_elsewhere": False, "found": False, "refused": True, "reward": 1.0},
        {**base, "fact_elsewhere": False, "found": False, "refused": False, "reward": -1.0},
    ]
    report = summarise(rows)
    assert report["found_rate"] == 0.5
    assert report["over_decline"] == 0.5
    assert report["refusal_right"] == 0.5
    assert report["questions"] == 4
    assert report["errors"] == 0
    assert report["mean_tool_calls"] == 2.0


def test_errors_are_counted_not_silently_dropped() -> None:
    """A dead server must lower the score and raise a flag, not disappear from the mean."""
    report = summarise(
        [
            {
                "query": "q",
                "error": "ReadTimeout: 600s",
                "turns": [],
            }
        ]
    )
    assert report["questions"] == 1
    assert report["errors"] == 1
    assert report["found_rate"] == 0.0
