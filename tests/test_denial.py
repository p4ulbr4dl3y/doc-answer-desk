"""What counts as a refusal, in the one place the deployment decides it.

The deep pass learned this the hard way: a second-pass answer that opens with a denial is a
refusal even without the `ОТКАЗ:` marker, and a refusal that goes unrecognised becomes an
answer without citations downstream. So the rule is narrow (opening only, second pass only) and
it has to cover the ways Russian actually phrases it - `во фрагментах` is not a typo of
`в фрагментах`, it is what the model writes.

Known gap, deliberately not closed here: `Найти сведения о поставщике не удалось` is also a
denial in meaning, but the rule only anchors on a noun at the very start, and widening it to
"не удалось" anywhere in the opening would catch ordinary answers that hedge once.

    uv run pytest tests/test_denial.py
"""

from __future__ import annotations

import pytest
from ocrrag_lib_answer.text import REFUSAL_RE, opens_with_denial

DENIALS = [
    "В документах нет данных о классе герметичности.",
    "Во фрагментах нет сведений о классах герметичности запорной арматуры.",
    "в найденных фрагментах нет данных о классе герметичности.",
    "Ни один фрагмент не содержит искомой суммы.",
    "Не удалось найти подтверждение указанной даты.",
    "Сумму налога установить не удалось.",
    # Markdown and list bullets are what the model actually emits.
    "**В документах нет** сведений об этом.",
    "> во фрагментах нет данных.",
]


@pytest.mark.parametrize("text", DENIALS)
def test_a_denial_in_the_opening_is_recognised(text: str) -> None:
    assert opens_with_denial(text)


def test_a_denial_deep_in_the_answer_is_not_a_refusal() -> None:
    # The rule is about the opening line: elsewhere the same words are a caveat, and a real
    # answer that mentions one fragment lacks a figure is still an answer.
    text = (
        "Согласно положению, срок составляет три года. В остальных фрагментах нет данных "
        "о продлении."
    )
    assert not opens_with_denial(text)


CITED = [
    "ОТКАЗ: нет данных.",
    "*ОТКАЗ:* в найденных фрагментах этого нет.",
    "```ОТКАЗ:```",
]


@pytest.mark.parametrize("text", CITED)
def test_the_marker_is_recognised_through_markdown(text: str) -> None:
    assert REFUSAL_RE.match(text)


def test_a_plain_answer_about_refusals_is_not_a_marker() -> None:
    assert not REFUSAL_RE.match("В документах описан порядок отказа от услуги.")
