"""The searcher reward decides what "better" means, so its asymmetries are pinned here.

A wrong term does not fail loudly: it trains the model towards the cheap column. The two mistakes
worth money are a blind `found` (plain will compose an answer out of neighbours) and a `not-found`
that throws away a fact the window already held.

The numbers in `STAND` are not invented for the test. They are the served stand of the trained
searcher on 7 November: 22 questions whose document the corpus holds, 22 whose document was
excluded, measured turn by turn. A test written against a real measurement fails when the reward
drifts away from the behaviour that measurement described.
"""

from __future__ import annotations

import pathlib
import sys

import pytest

REPO = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO / "labs"))

from deep_search_reward import SearcherRun, by_world, score  # noqa: E402

# (handoff, covered, empty_corpus, calls) - one row per served turn of `search-sft` on the stand.
STAND = (
    # The world that has an answer: 14 covered stops, 7 blind stops, and 1 `not-found` said with
    # the source chunk already in the window (coverage was 15; the fifteenth turn refused it).
    *[SearcherRun("found", covered=True, empty_corpus=False, calls=1) for _ in range(14)],
    *[SearcherRun("found", covered=False, empty_corpus=False, calls=1) for _ in range(7)],
    SearcherRun("not-found", covered=True, empty_corpus=False, calls=1),
    # The world whose document was removed: 13 correct refusals, 9 false finds.
    *[SearcherRun("not-found", covered=False, empty_corpus=True, calls=1) for _ in range(13)],
    *[SearcherRun("found", covered=False, empty_corpus=True, calls=1) for _ in range(9)],
)

CONSTANTS = {
    "found": SearcherRun("found", covered=False, empty_corpus=False, calls=0),
    "not-found": SearcherRun("not-found", covered=False, empty_corpus=False, calls=0),
    "silence": SearcherRun("text", covered=False, empty_corpus=False, calls=0),
}


def paid(terms: dict[str, float]) -> dict[str, float]:
    """Only the terms that moved: the report keeps zero columns so a trainer can log them."""
    return {name: value for name, value in terms.items() if value}


def test_a_covered_stop_is_the_only_full_credit() -> None:
    result = score(SearcherRun(handoff="found", covered=True, empty_corpus=False, calls=1))
    assert result.total == 1.0
    assert paid(result.terms) == {"stop_covered": 1.0}


def test_a_blind_stop_costs_as_much_as_a_covered_one_earns() -> None:
    """Otherwise a group that guesses half the time drifts positive."""
    blind = score(SearcherRun(handoff="found", covered=False, empty_corpus=True, calls=1))
    assert blind.total == -1.0
    assert paid(blind.terms) == {"stop_blind": -1.0}


def test_giving_up_on_an_empty_corpus_is_paid() -> None:
    """Without this the cheapest move on an empty corpus is a blind `found`."""
    result = score(SearcherRun(handoff="not-found", covered=False, empty_corpus=True, calls=3))
    assert result.terms["stop_empty_right"] == 1.0
    assert result.total == 1.0 + (-0.05 * 2)


def test_the_refusal_bonus_reads_the_world_not_the_plain_window() -> None:
    """`fact_elsewhere` is not an empty corpus: 22 of 22 such questions had the fact in the corpus.

    The field was called `answerable` and was passed `fact_elsewhere`, which paid +1 for refusing
    a question the corpus answers. The name now says "the document is not here", so passing the
    plain pass's window would read as a lie rather than a nuance.
    """
    same_window = score(
        SearcherRun(handoff="not-found", covered=False, empty_corpus=False, calls=3)
    )
    assert "stop_empty_right" not in paid(same_window.terms)
    assert same_window.total == -0.05 * 2


def test_giving_up_while_holding_the_fact_is_punished_but_lightly() -> None:
    """It is the failure the escalation exists to remove, and it is at least legible."""
    result = score(SearcherRun(handoff="not-found", covered=True, empty_corpus=False, calls=1))
    assert paid(result.terms) == {"gave_up_with_fact": -0.5}


def test_giving_up_after_never_finding_it_is_not_a_mistake() -> None:
    """`give-up` is a trained ending; a negative here teaches claiming a find instead.

    Measured temptation, and why it is resisted: on a balanced stand a constant refusal scores
    `(0 + 1) / 2 = 0.5` against the trained model's 0.239, because refusal owns the empty world. The
    gap cannot be closed by charging honesty - only by reading the worlds apart (`by_world`).
    """
    miss = score(SearcherRun(handoff="not-found", covered=False, empty_corpus=False, calls=1))
    assert paid(miss.terms) == {}
    assert miss.total == 0.0
    searched = score(SearcherRun(handoff="not-found", covered=False, empty_corpus=False, calls=4))
    assert set(paid(searched.terms)) == {"extra_searches"}
    guess = score(SearcherRun(handoff="found", covered=False, empty_corpus=False, calls=1))
    with_fact = score(SearcherRun(handoff="not-found", covered=True, empty_corpus=False, calls=1))
    assert guess.total < with_fact.total < miss.total


def test_a_turn_without_a_decision_is_not_a_find() -> None:
    for handoff in ("text", "budget", "steps"):
        result = score(SearcherRun(handoff=handoff, covered=True, empty_corpus=False, calls=2))
        assert result.terms["no_decision"] == -0.5
        assert "stop_covered" not in result.terms


def test_shaping_cannot_outweigh_a_decision() -> None:
    """Six searches cost 0.25: a wasted call is recoverable, a wrong claim is not."""
    worst = score(SearcherRun(handoff="found", covered=True, empty_corpus=False, calls=6))
    assert worst.total == 1.0 - 0.25
    assert worst.total > 0


def test_no_constant_decision_beats_the_evidence_in_the_world_that_has_an_answer() -> None:
    """The invariant that makes the reward optimisable: on the half with an answer, the only way
    to earn is to stop on evidence.

    A constant cannot win here - and that is the whole point of pricing the honest miss. Note this
    is a per-world claim: over a balanced mix a constant refusal is bounded by
    `(1 + (-0.25)) / 2 = 0.375` and says nothing about the model, which is why `by_world` exists.
    """
    answerable = [run for run in STAND if not run.empty_corpus]
    earned = sum(score(run).total for run in answerable) / len(answerable)
    for name, run in CONSTANTS.items():
        constant = score(run).total
        assert constant < earned, f"constant {name} pays {constant}, the earned policy {earned}"


def test_in_the_empty_world_refusing_is_the_only_way_to_earn() -> None:
    """There the constant *is* the right answer, which is why the two worlds are never pooled."""
    empty = [run for run in STAND if run.empty_corpus]
    assert by_world(empty)["empty"] == pytest.approx(round((13 - 9) / 22, 4))
    assert score(SearcherRun("not-found", covered=False, empty_corpus=True, calls=1)).total == 1.0
    assert score(SearcherRun("found", covered=False, empty_corpus=True, calls=1)).total == -1.0


def test_the_two_worlds_are_reported_apart() -> None:
    worlds = by_world(STAND)
    assert worlds["answerable"] == pytest.approx(round((14 - 7 - 0.5) / 22, 4))
    assert worlds["empty"] == pytest.approx(round(4 / 22, 4))
    assert worlds["total"] == pytest.approx(round((worlds["answerable"] + worlds["empty"]) / 2, 4))
    assert by_world([]) == {"answerable": None, "empty": None, "total": None}
