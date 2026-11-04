"""The adapter report must say whether the numbers are right, not only whether the wording is close.

On the v5 test rows v3 answered 8,5% and v4 answered 15,0 against a gold of 12,0%; `sim` preferred
v4 (0.699 against 0.574) because its sentence was shaped like the teacher's. So the report carries a
facts block, and these tests pin what it counts:

* answerable rows are the only ones where recall means anything;
* a refusal that states a figure is counted separately, because the prompt forbids exactly that;
* a figure in neither the gold nor the question is called invented.
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "labs"))

from lfm3_report import numbers_block


def row(kind, gold_answer, answer, variant="positive", question="вопрос"):
    return {
        "kind": kind,
        "gold_answer": gold_answer,
        "answer": answer,
        "text": '{"answer": "' + answer + '", "refusal": false}',
        "question": question,
        "variant": variant,
        "gold_refused": variant == "refusal",
    }


def test_recall_is_measured_only_where_the_gold_states_a_figure():
    subset = {
        "a:positive": row("plain", "12,0%", "12%"),
        "b:positive": row("plain", "действовала ставка 12,0%", "15,0%"),
        "c:positive": row("plain", "без числовых данных", "нет чисел"),
    }
    stats = numbers_block(subset)
    assert stats["answerable"] == 3
    assert stats["with_numbers"] == 2  # the third gold has no figures to recall
    assert stats["recall_mean"] == 0.5
    assert stats["exact"] == 1


def test_a_refusal_that_states_a_figure_is_counted_apart():
    subset = {
        "a:refusal": row("table", "", "в 2019 году таких сведений нет", variant="refusal"),
        "b:refusal": row("table", "", "во фрагментах нет сведений", variant="refusal"),
    }
    stats = numbers_block(subset)
    assert stats["refusals"] == 2
    assert stats["refusals_with_numbers"] == 1


def test_a_figure_from_the_question_is_not_invented():
    subset = {
        "a:positive": row(
            "plain", "12,0%", "15,0% за 2023 год", question="какая ставка была в 2023 году?"
        )
    }
    stats = numbers_block(subset)
    assert stats["invented_rows"] == 1
    assert stats["invented_values"] == 1  # only 15; 2023 is the question's own figure
