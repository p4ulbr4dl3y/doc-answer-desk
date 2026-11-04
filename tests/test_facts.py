"""What counts as a fact: the number metrics behind the adapter report.

Every rule here was wrong in an earlier version of the metric, and each was wrong in a way that made
a wrong answer look right:

* citation ids are full of digits and matched every naive pattern, so an answer that cited its
  fragments "recalled" numbers it never stated;
* `12,0%` and `12%` were different strings, so a correct answer lost recall against a gold that
  wrote the same value with a decimal;
* a PDF writes `1 200 000` with a non-breaking space, and splitting it into three numbers turned one
  fact into three that the answer could never match;
* single digits come from the question ("3 пункта"), not from the document.
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "labs"))

from facts import invented, number_recall, numbers


def test_a_citation_id_is_not_a_fact():
    text = "по строке «АВГ» указано 8,5% [340250ac01453a51]"
    assert numbers(text) == {"8.5"}


def test_the_same_value_is_one_fact_however_it_is_written():
    assert numbers("12,0%") == numbers("12 %") == numbers("12.0") == {"12"}


def test_thousands_separators_are_not_separate_numbers():
    assert numbers("1 200 000 руб") == {"1200000"}
    assert numbers("1\u00a0200\u00a0000 руб") == {"1200000"}
    assert numbers("1\u202f200\u202f000") == {"1200000"}


def test_a_single_digit_is_not_a_document_value():
    assert numbers("3 пункта, 4 рабочих места") == set()


def test_recall_is_none_when_the_gold_states_no_figure():
    # A refusal row has no figures of its own, and a recall over an empty set is not 0% - it is a
    # question that cannot be asked, and averaging it as zero drags the mean down for nothing.
    assert number_recall("во фрагментах нет сведений", "ответ 42") is None


def test_recall_counts_the_gold_figures_the_answer_carries():
    gold = "в августе 2023 года действовала ставка 12,0% [340250ac01453a51]"
    question = "какая ключевая ставка действовала в августе 2023 года?"
    # The year comes from the question, so the answer owes one figure, not two.
    assert number_recall(gold, "12% [340250ac01453a51]", question) == 1.0
    assert number_recall(gold, "15,0% [340250ac01453a51]", question) == 0.0
    # Without the question the year is counted, and a correct answer would score 0.5 - which is why
    # the question is passed in.
    assert number_recall(gold, "12% [340250ac01453a51]") == 0.5


def test_invented_is_measured_against_the_question_too():
    # The question may repeat its own figures; only figures the answer produced on its own are its
    # own. Here 2023 comes from the question, 15 does not.
    assert invented("12,0%", "ставка в августе 2023 года?", "15,0% в 2023 году") == {"15"}
    assert invented("12,0%", "ставка в августе 2023 года?", "12% в 2023 году") == set()
