"""The prompt-regression cases stay derived from the rows that justify them.

Each case is a real quote with a real answer, so the file is only as good as the derivation:
if `distill-subset30-v1.jsonl` is edited, the cases keep their old quotes and the corpus no
longer resolves them - `resolve_evidence` raises on the first ingest, long after the change
looked harmless. The test rebuilds the cases and compares, the same way the committed file is
produced, so the drift is caught here.

It also pins the two properties that make the cases worth running at all: every answerable
case carries evidence, and the one refusal carries none - a near-miss with a quote would be a
question the corpus answers.

    uv run pytest tests/test_prompt_regression.py
"""

from __future__ import annotations

import json
import pathlib
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent / "labs"))

import prompt_regression

TARGET = pathlib.Path(__file__).resolve().parent.parent / "data/golden/prompt-regression-v1.jsonl"
SOURCE = pathlib.Path(__file__).resolve().parent.parent / "data/golden/distill-subset30-v1.jsonl"


def cases() -> list[dict]:
    return prompt_regression.build(prompt_regression.load_source(SOURCE))


def test_committed_file_matches_the_source_rows() -> None:
    on_disk = [json.loads(line) for line in TARGET.read_text(encoding="utf-8").splitlines() if line]
    assert on_disk == cases()


def test_every_case_is_validated_by_the_golden_schema() -> None:
    prompt_regression.validate(cases())


def test_answerable_cases_quote_and_the_refusal_does_not() -> None:
    for case in cases():
        if case["must_refuse"]:
            assert not case["evidence"], f"{case['id']}: a refusal cannot carry evidence"
            assert not case["reference_answer"], f"{case['id']}: a refusal has no gold answer"
        else:
            assert case["evidence"], f"{case['id']}: an answer needs the quote that proves it"
            assert case["reference_answer"], f"{case['id']}: an answer needs a gold"


def test_the_five_gaps_are_all_covered() -> None:
    categories = {case["category"] for case in cases()}
    assert categories == {"partial", "composite", "near-miss", "id-lure", "verbatim"}


def test_composite_keeps_three_parts_and_their_quotes() -> None:
    """Three facts, three blocks, two documents.

    Parts one and two come from the same act - one from its prose, one from its total row - so
    the case exercises a table and a sentence inside one document. Requiring three documents
    would have meant inventing a third source rather than deriving one.
    """
    composite = next(case for case in cases() if case["id"] == "pr-002-composite")
    parts = [part.strip() for part in composite["reference_answer"].split(";")]
    assert len(parts) == 3
    assert len(composite["evidence"]) >= 3
    assert len({item["document_id"] for item in composite["evidence"]}) >= 2


def test_near_miss_moves_the_period_and_keeps_the_subject() -> None:
    near = next(case for case in cases() if case["id"] == "pr-003-near-miss")
    origin = prompt_regression.load_source(SOURCE)["gs1-147"]
    assert prompt_regression.NEAR_MISS_TO in near["query"]
    assert prompt_regression.NEAR_MISS_FROM not in near["query"]
    # Same subject: only the year differs from the row that the corpus does answer.
    stripped = near["query"].replace(
        prompt_regression.NEAR_MISS_TO, prompt_regression.NEAR_MISS_FROM
    )
    assert stripped == origin["query"]


def test_rows_carry_the_question_and_the_label_the_stand_reads() -> None:
    for case in cases():
        row = prompt_regression.as_row(case)
        assert row["meta"]["id"] == case["id"]
        assert row["meta"]["variant"] == ("refusal" if case["must_refuse"] else "answer")
        assert row["meta"]["reference"] == case["reference_answer"]
        assert case["query"] in row["prompt"][0]["content"]
