"""The fact gate: does an answer really carry the cell it was asked about?

Every case here is a failure that already happened. The gate is the only thing standing
between a paid teacher call and a training target, and a false "yes" teaches the model to
read the neighbouring column - the exact defect v4 exists to fix. A false "no" merely costs
one paid row, so the gate is deliberately tilted towards rejecting.

    uv run pytest tests/test_sft_fact_gate.py
"""

from __future__ import annotations

import pathlib
import sys

import pytest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent / "labs"))

from sft_build import _label_words, _numbers_agree, _tighten, fact_in

ACCEPTED = [
    # The same cell, written with the space the document uses and none that it does not.
    # The row label is inflected in the answer and the number is spaced differently: both
    # halves have to survive, or the gate rejects a correct table answer.
    (
        "Объём входящих платежей в первом семестре 2025 года составил 106 350 млн рублей.",
        "106350 — строка «1 семестр»",
    ),
    (
        "Число родившихся в 2023 году — 1 264 354 человека.",
        "1264354 — строка «Всего, человек»",
    ),
    # A cell that names its row in prose instead of copying the row label.
    (
        "По строке «Образование» доля составила 38,7 процента.",
        "38,7 — Образование",
    ),
    # Russian inflects the label: постановление / постановлением.
    (
        "Принято постановлений за год: 24, оформлено постановлением администрации.",
        "24 — постановление",
    ),
    # A section number in the cell must not be demanded of the answer.
    (
        "Просроченная задолженность составила 1 961 млн рублей.",
        "1 961 — строка «9.6. Проценты просроченные»",
    ),
    # A bare `1` in the row label is not a value anybody repeats.
    (
        "В первом семестре выплата достигла 106 350 рублей.",
        "106 350 — строка «1 семестр»",
    ),
    # A date is one fact: the answer writes it with a space the document does not use, and
    # the year must not be demanded separately from the dots that carry it.
    (
        "Технический паспорт на жилой дом был составлен 04.02.2010.",
        "технический паспорт составлен 04.02.2010",
    ),
    (
        "Переход к промышленной эксплуатации начинается с 01.01.2027",
        "Переход к промышленной эксплуатации описанного решения с 01.01.2027.",
    ),
]

REJECTED = [
    # Same number, wrong label: the answer read the neighbouring row.
    (
        "В августе 2023 года объём составил -24,9 процента по фармацевтике.",
        "-24,9 — Металлургия",
    ),
    # The value is a prefix of a bigger number in the answer.
    (
        "Выручка составила 1387 млн рублей.",
        "387 — Выручка",
    ),
    # The label never appears, only the number, and the number is ambiguous.
    (
        "Показатель равен 12,0 процента.",
        "12,0 — Ключевая ставка, % годовых",
    ),
    # Month name only: it is in every row of the column, so it proves nothing.
    (
        "В августе показатель вырос.",
        "-24,9 — Металлургия",
    ),
    # Nothing at all in common.
    (
        "Сведений в документах нет.",
        "38,7 — Образование",
    ),
    # The right shape, the wrong day: a date is checked whole, not by its parts.
    (
        "Технический паспорт составлен 05.02.2010.",
        "технический паспорт составлен 04.02.2010",
    ),
    # `ввести` and `вводится` are different verbs, not two forms of one: a sentence reference
    # paraphrased this far stays a miss, and that is the strict side the gate is tuned for.
    (
        "Положение вводится в действие с 01.09.2024 г.",
        "Ввести в действие с 01.09.2024г.",
    ),
]


@pytest.mark.parametrize(("answer", "reference"), ACCEPTED)
def test_a_right_answer_passes_the_gate(answer: str, reference: str) -> None:
    assert fact_in(answer, reference) is True


@pytest.mark.parametrize(("answer", "reference"), REJECTED)
def test_a_wrong_answer_does_not_pass_the_gate(answer: str, reference: str) -> None:
    assert fact_in(answer, reference) is False


def test_an_empty_reference_is_never_found() -> None:
    assert fact_in("что угодно", "") is False
    assert fact_in("что угодно", "   ") is False


def test_spaces_inside_numbers_are_not_a_difference() -> None:
    assert _tighten("1 264 354 и 38,7") == "1264354 и 38,7"
    assert _numbers_agree("всего 1264354 человека", "1 264 354 — Всего, человек")


def test_only_the_first_number_is_demanded_in_full() -> None:
    # The section `9.6` is short enough to be noise, the year `2025` is not.
    assert _numbers_agree("в 2025 году 1 961 млн", "1 961 — строка «9.6»") is True
    assert _numbers_agree("в 2024 году 1 961 млн", "1 961 — строка «в 2025 году»") is False


def test_the_boilerplate_is_not_a_label() -> None:
    # Words that point at the cell instead of naming it say nothing about which cell it is.
    assert _label_words("строка в таблице: значение за август месяц") == []
    assert _label_words("38,7 — Образование") == ["образование"]
