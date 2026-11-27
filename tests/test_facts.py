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

from facts import figures_outside, invented, number_recall, numbers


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


def test_a_number_the_window_states_is_not_a_fabrication() -> None:
    """The window decides, not the gold: v3 quoted "+345 млрд руб., или 8,1%" verbatim."""
    window = "Кредиты от Банка России выросли более умеренно (+345 млрд руб., или 8,1%)."
    answer = "Кредиты от Банка России выросли более умеренно (+345 млрд руб., или 8,1%) [96b4ee08]."
    assert figures_outside(answer, window) == set()
    # The same answer against a window that says something else is exactly what it must catch.
    other = window.replace("345", "346").replace("8,1", "8,2")
    assert figures_outside(answer, other) == {"345", "8.1"}


def test_a_figure_the_question_stated_is_not_the_answer_s_fabrication() -> None:
    """Quoting the question's own month and year back is not inventing a figure.

    The stand counted 19 fabrications in 16 rows before this: every one was the `2025` of the
    question, restated in a refusal. `number_recall` always subtracted the question; this did not.
    """
    question = "Каково значение для Республики Калмыкия в марте 2025 года?"
    window = "Таблица: строка «Республика Калмыкия», столбцы январь и февраль."
    answer = "ОТКАЗ: в найденных фрагментах нет данных за март 2025 года."
    # The window states neither figure, so without the question this reads as a fabrication.
    assert figures_outside(answer, window) == {"2025"}
    assert figures_outside(answer, window, question) == set()


def test_a_number_derived_from_the_window_is_flagged_but_a_hex_id_is_not() -> None:
    """69,2 is 71,5 minus 2,3%: arithmetic, so it is flagged - and an id is never a figure."""
    window = "портфель в сентябре 71,5 трлн руб., рост на +2,3% [2fd4965f150e3c9a]"
    answer = "(71,5 трлн руб. против 69,2 трлн руб.) [2fd4965f150e3c9a]"
    assert figures_outside(answer, window) == {"69.2"}
    # The model also writes the id without brackets, and that is not a stated figure either.
    assert figures_outside("см. (ed4afe725313ba84) и [2fd4965f150e3c9a]", window) == set()
    # A plain long number stays a number: no id is all digits.
    assert figures_outside("1234567890123456", window) == {"1234567890123456"}


def test_thin_space_inside_a_number_does_not_split_it() -> None:
    assert numbers("1\u2009234 руб.") == {"1234"}


def test_a_mangled_id_is_not_a_figure() -> None:
    """v7's Q4_K_M wrote an id one character too long; every digit inside it became a "figure"."""
    text = "В документе f32f5c383573af183 за эти счета указаны значения [32f5c383573af183]."
    assert numbers(text) == set()
