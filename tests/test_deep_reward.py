"""The reward is the experiment: a wrong term trains a policy towards the wrong column.

Every case below is a decision GRPO would learn from, written as the smallest transcript that
produces it. The point is the *shape* of the answer - is a guessed citation paid, is a refusal
before a visible fact punished, does a repeated search earn anything - because a term that is
off by a sign is invisible in a loss curve and obvious in a table like this.

    uv run pytest tests/test_deep_reward.py
"""

from __future__ import annotations

import pathlib
import sys

import pytest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent / "labs"))

from deep_reward import (
    W_ANSWERED_WITHOUT_FACT,
    Turn,
    cites,
    evidence_ids,
    is_refusal,
    score,
)

# Two chunks: one was shown to the model, one exists in the corpus but never entered the window.
SEEN = "aaaaaaaabbbbbbbb"
UNSEEN = "ccccccccdddddddd"
OBSERVATION = (
    f"Новых фрагментов: 2, уже показанных: 0.\n\n"
    f"[{SEEN}] document=doc1 pages=1-2\nГазпром нефть: текущие (эксплуатационные) "
    f"затраты на ООС составили 3 161,84 млн руб."
)
REFERENCE = "3 161,84 — Газпром нефть, текущие (эксплуатационные) затраты на ООС"
CATEGORY = "refusal"
GOOD = "Текущие (эксплуатационные) затраты Газпром нефти на ООС - 3 161,84 млн руб."
WRONG = "Текущие (эксплуатационные) затраты Газпром нефти на ООС - 13 447,64 млн руб."


def final(text: str, *, seen: frozenset[str] = frozenset({SEEN})) -> Turn:
    return Turn(kind="final", text=text, seen_ids=seen)


def refusal(text: str = "ОТКАЗ: в найденных фрагментах нет данных.") -> Turn:
    return Turn(kind="refusal", text=text, seen_ids=frozenset({SEEN}))


def run(
    turn: Turn,
    *,
    fact_visible: bool = False,
    category: str = CATEGORY,
    answerable: bool | None = None,
    cited_fact: bool | None = None,
):
    return score(
        turn,
        reference=REFERENCE,
        category=category,
        fact_visible=fact_visible,
        answerable=answerable,
        cited_fact=cited_fact,
    )


def test_answer_with_fact_and_seen_citation_earns_both_halves() -> None:
    result = run(final(f"{GOOD} [{SEEN}]."))
    assert result.total == 2.0
    assert result.terms == {"fact": 1.0, "cited": 1.0}


def test_answer_with_fact_but_no_citation_is_paid_less_than_a_cited_one() -> None:
    # The number is right, so the fact half is honest; the reader still cannot verify it.
    result = run(final(GOOD))
    assert result.terms["fact"] == 1.0
    assert result.terms["cited"] == 0.0
    assert result.total == 0.75
    assert result.total < run(final(f"{GOOD} [{SEEN}].")).total


def test_invented_citation_cancels_the_fact() -> None:
    # An id that was never shown is an id the model made up. Paying for it teaches fabrication,
    # and a correct number next to a fabricated source is exactly the shape of a lucky guess.
    result = run(final(f"{GOOD} [{UNSEEN}]."))
    assert result.terms["invented_citation"] == -1.0
    assert result.terms["cited"] == 0.0
    assert result.total == 0.0


def test_wrong_number_is_not_rescued_by_a_real_citation() -> None:
    # And it no longer costs nothing: the window never held the answer, so this is a guess wearing
    # the citation of a real chunk. Scoring it 0.0 against -0.5 for declining is what taught the
    # policy to answer anyway (docs/experiments/2026-11-09-v2-hybrid-seam.md).
    result = run(final(f"{WRONG} [{SEEN}]."))
    assert result.terms["fact"] == 0.0
    assert result.terms["cited"] == 0.0
    assert result.terms["answered_without_fact"] == W_ANSWERED_WITHOUT_FACT
    assert result.total == W_ANSWERED_WITHOUT_FACT


def test_answering_without_the_fact_costs_more_than_declining() -> None:
    """The order GRPO learns: a wrong answer must not beat an honest refusal on the same row."""
    answered = run(final(f"{WRONG} [{SEEN}]."))
    declined = run(refusal(), answerable=True)
    assert declined.terms["gave_up"] == -0.5
    assert answered.total < declined.total


def test_a_fact_in_the_window_keeps_an_unmatched_answer_off_the_penalty() -> None:
    # `fact_in` is lexical, so a grounded answer phrased in its own words fails it. When the fact
    # *was* in front of the model the row keeps its old score - it is not punished twice.
    result = run(final(f"{WRONG} [{SEEN}]."), fact_visible=True)
    assert "answered_without_fact" not in result.terms
    assert result.total == 0.0


def test_an_empty_reference_is_neither_paid_nor_punished() -> None:
    result = score(
        final(f"{WRONG} [{SEEN}]."),
        reference="",
        category=CATEGORY,
        fact_visible=False,
    )
    assert "answered_without_fact" not in result.terms
    assert result.total == 0.0


def test_refusal_is_right_when_the_fact_was_never_shown() -> None:
    result = run(refusal())
    assert result.terms["refusal_right"] == 1.0
    assert result.total == 1.0


def test_refusal_after_the_fact_was_shown_is_punished_harder_than_a_wrong_answer() -> None:
    # This is the failure the whole deep pass exists to remove: the answer was in the window.
    bad = run(refusal(), fact_visible=True)
    assert bad.terms["refusal_when_fact_shown"] == -1.0
    assert bad.total == -1.0
    wrong = run(
        final(f"{WRONG} [{SEEN}]."),
        fact_visible=True,
    )
    assert bad.total < wrong.total


def test_refusal_with_a_citation_is_incoherent() -> None:
    result = run(refusal(f"ОТКАЗ: [{SEEN}] не содержит нужных данных."))
    assert result.terms["refusal_with_citation"] == -0.5
    assert result.total == 0.5


def test_refusal_on_an_answerable_question_earns_nothing() -> None:
    # The row said the fact exists somewhere in the corpus: declining is the wrong policy even
    # when this window happens to miss it, and the search is what should have fixed that.
    result = run(refusal(), category="answerable")
    assert result.terms["refusal_right"] == 0.0


def test_answerability_is_read_from_the_row_not_from_the_category() -> None:
    """The deep-v2 rows only ever carry refusal categories, so the category cannot decide.

    Every `meta.category` in that dataset is `refusal`, `refusal-empty` or `refusal-near-miss`;
    a guard written as `category != "answerable"` was therefore never false, and a give-up on a
    question whose fact two searches away was paid the full refusal reward.
    """
    paid = run(refusal(), category="refusal-empty")
    assert paid.terms["refusal_right"] == 1.0

    honest = run(refusal(), category="refusal-empty", answerable=True)
    assert honest.terms["refusal_right"] == 0.0
    # Giving up is not merely unpaid: it costs, because the search that would have found the
    # fact was still inside the budget.
    assert honest.terms["gave_up"] == -0.5


def test_the_fact_being_in_the_prompt_makes_a_refusal_wrong() -> None:
    """`fact_visible` covers what the prompt showed, not only what a search bought."""
    result = run(refusal(), category="refusal-empty", fact_visible=True)
    assert result.terms["refusal_right"] == 0.0
    assert result.terms["refusal_when_fact_shown"] == -1.0


def test_search_that_surfaces_the_fact_pays_for_itself() -> None:
    turn = Turn(kind="tool_call", text="", observation=OBSERVATION, seen_ids=frozenset())
    result = run(turn)
    assert result.terms["search_found"] == 1.0
    assert result.total == 1.0


def test_search_that_returns_nothing_new_earns_nothing_and_costs_a_little() -> None:
    turn = Turn(kind="tool_call", text="", observation=OBSERVATION, seen_ids=frozenset({SEEN}))
    result = run(turn)
    assert result.terms["search_repeated"] == -0.2
    assert result.total == -0.2


def test_search_that_misses_the_fact_earns_nothing_but_is_not_punished() -> None:
    turn = Turn(
        kind="tool_call",
        text="",
        observation=OBSERVATION.replace("3 161,84", "13 447,64"),
        seen_ids=frozenset(),
    )
    result = run(turn)
    assert result.total == 0.0


def test_evidence_ids_reads_what_the_tool_printed() -> None:
    assert evidence_ids(OBSERVATION) == frozenset({SEEN})
    assert cites(f"текст [{SEEN}] и [{UNSEEN}]") == (SEEN, UNSEEN)


@pytest.mark.parametrize(
    "text",
    [
        "ОТКАЗ: нет данных.",
        "  отказ: нет сведений.",
        "Отказ — в документах этого нет.",
        # A small model bolds the marker, and the served regex tolerates it; a local `^\s*ОТКАЗ`
        # did not, so the base model's only correct move was paid 0 on the first reward smoke.
        "**ОТКАЗ: нет данных.**",
        "**Отказ:** в документах этого нет.",
    ],
)
def test_refusal_marker_is_recognised_in_case_and_spacing(text: str) -> None:
    assert is_refusal(text)


def test_a_sentence_about_refusals_is_neither_a_marker_nor_a_denial() -> None:
    # The marker is structural; the denial is a heuristic the served second pass applies to the
    # opening line only. This used to be the counter-example that made the denial rule say
    # "refusal" for an answer, and it is why the rule now needs something denied: the location
    # phrase alone ("в документах ...") is not a denial, `В найденных фрагментах есть три
    # ответа [id]` is an answer. The deployment labels it the same way, so the reward agrees.
    text = "В документах описан порядок отказа от услуги."
    from ocrrag_lib_answer.text import REFUSAL_RE

    assert not REFUSAL_RE.match(text)
    assert not is_refusal(text)
    # ...and the phrase still refuses when something is actually absent, which is what the
    # marker was widened for in the first place.
    assert is_refusal("В документах нет сведений о порядке отказа от услуги.")


def test_phrase_reference_is_not_satisfied_by_half_of_it() -> None:
    # Recorded failure: the reference `с первым классом герметичности` matched a refusal that
    # said "нет сведений о классах герметичности", because `класс` and `герметичн` were enough.
    from sft_build import fact_in

    assert not fact_in(
        "Во фрагментах нет сведений о классах герметичности запорной арматуры.",
        "с первым классом герметичности",
    )
    assert fact_in(
        "Арматура соответствует первому классу герметичности.",
        "с первым классом герметичности",
    )


def test_an_answer_that_cites_the_neighbour_costs_more_than_declining() -> None:
    """The ten decision rows: the fact was in the window, the answer read the next cell."""
    scored = run(final(f"{WRONG} [{SEEN}]."), fact_visible=True, answerable=True, cited_fact=False)
    assert scored.terms["missed_slice"] == -1.25
    declined = run(refusal(), fact_visible=True, answerable=True)
    assert scored.total < declined.total, "врать дороже, чем признать, что не нашёл"
    assert declined.total == -1.0, "отказ при видимом факте стоит ровно столько"


def test_a_paraphrase_citing_the_right_fragment_is_left_alone() -> None:
    scored = run(
        final(f"Затраты на ООС - 3 161,84 млн руб. [{SEEN}]."), fact_visible=True, cited_fact=True
    )
    assert "missed_slice" not in scored.terms
    assert scored.total == 0.0, "лексический пересказ стоит столько же, сколько стоил"


def test_an_unknown_citation_reading_is_not_punished() -> None:
    scored = run(final(WRONG), fact_visible=True)
    assert "missed_slice" not in scored.terms
    assert scored.total == -0.25, "неизвестность не наказывается - за неё отвечает `uncited`"


def test_the_neighbour_term_needs_a_visible_fact() -> None:
    """Without the fact in the window this is the older defect, and it keeps the older price."""
    scored = run(
        final(f"{WRONG} [{SEEN}]."), fact_visible=False, answerable=False, cited_fact=False
    )
    assert "missed_slice" not in scored.terms
    assert scored.terms["answered_without_fact"] == -0.75
