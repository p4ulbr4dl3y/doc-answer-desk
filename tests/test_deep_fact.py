"""Which fragment an answer cited, and why "cannot tell" must stay unpunished.

`fact_visible` answers "was the fact anywhere in front of the model", which is not the question
the reward needs when the model answers and the reference is absent from the answer text: a
paraphrase and a neighbour cell look exactly the same. The fragment the answer cited separates
them, and this file pins the three readings - `True`, `False`, and `None` for an answer that
cannot be judged that way (nothing cited, no headers, only invented ids).

    uv run pytest tests/test_deep_fact.py
"""

from __future__ import annotations

import pathlib
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent / "labs"))

from deep_fact import cited_fragment_holds_fact, fragments

FACT = "Объём составил 12,5 млрд рублей"
RIGHT = "6f1a2c3d4e5f6071"
NEIGHBOUR = "0b1c2d3e4f506172"
WORLD = "\n".join(
    [
        f"[{RIGHT}] {FACT}, темп прироста на 2025 год",
        f"[{NEIGHBOUR}] Объём составил 99,9 млрд рублей, соседняя клетка",
        "хвост без заголовка",
    ]
)


def test_a_fragment_is_its_header_and_the_text_up_to_the_next_one() -> None:
    shown = fragments(WORLD)
    assert set(shown) == {RIGHT, NEIGHBOUR}
    assert shown[RIGHT].startswith(f" {FACT}")
    assert shown[NEIGHBOUR].endswith("соседняя клетка\nхвост без заголовка")


def test_citing_the_right_fragment_reads_true_even_if_the_answer_paraphrases() -> None:
    answer = f"Объём в 2025 году составил 12 500 000 000 рублей [{RIGHT}]."
    assert cited_fragment_holds_fact(WORLD, answer, FACT) is True


def test_citing_the_neighbour_reads_false() -> None:
    answer = f"Объём составил 99,9 млрд рублей [{NEIGHBOUR}]."
    assert cited_fragment_holds_fact(WORLD, answer, FACT) is False


def test_an_uncited_or_unreadable_answer_reads_none() -> None:
    assert cited_fragment_holds_fact(WORLD, "Объём составил 12,5 млрд рублей.", FACT) is None
    assert cited_fragment_holds_fact(WORLD, f"Объём [{'a' * 16}].", FACT) is None
    assert cited_fragment_holds_fact("голый текст", f"Ответ [{RIGHT}].", FACT) is None
