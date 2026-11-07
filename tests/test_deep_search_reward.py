"""The searcher reward decides what "better" means, so its asymmetries are pinned here.

A wrong term does not fail loudly: it trains the model towards the cheap column. The two mistakes
worth money are a blind `found` (plain will compose an answer out of neighbours) and a `not-found`
that throws away a fact the window already held.
"""

from __future__ import annotations

import pathlib
import sys

REPO = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO / "labs"))

from deep_search_reward import SearcherRun, score  # noqa: E402


def paid(terms: dict[str, float]) -> dict[str, float]:
    """Only the terms that moved: the report keeps zero columns so a trainer can log them."""
    return {name: value for name, value in terms.items() if value}


def test_a_covered_stop_is_the_only_full_credit() -> None:
    result = score(SearcherRun(handoff="found", covered=True, answerable=True, calls=1))
    assert result.total == 1.0
    assert paid(result.terms) == {"stop_covered": 1.0}


def test_a_blind_stop_costs_as_much_as_a_covered_one_earns() -> None:
    """Otherwise a group that guesses half the time drifts positive."""
    blind = score(SearcherRun(handoff="found", covered=False, answerable=False, calls=1))
    assert blind.total == -1.0
    assert paid(blind.terms) == {"stop_blind": -1.0}


def test_giving_up_on_an_empty_corpus_is_paid() -> None:
    """Without this the cheapest move on an empty corpus is a blind `found`."""
    result = score(SearcherRun(handoff="not-found", covered=False, answerable=False, calls=3))
    assert result.terms["stop_empty_right"] == 1.0
    assert result.total == 1.0 + (-0.05 * 2)


def test_giving_up_while_holding_the_fact_is_punished_but_lightly() -> None:
    """It is the failure the escalation exists to remove, and it is at least legible."""
    result = score(SearcherRun(handoff="not-found", covered=True, answerable=True, calls=1))
    assert paid(result.terms) == {"gave_up_with_fact": -0.5}


def test_giving_up_after_never_finding_it_is_not_a_mistake() -> None:
    """`give-up` is a trained behaviour; a negative here teaches claiming a find."""
    result = score(SearcherRun(handoff="not-found", covered=False, answerable=True, calls=1))
    assert paid(result.terms) == {}
    assert result.total == 0.0
    # Searching four times before saying so costs the shaping term and nothing else.
    searched = score(SearcherRun(handoff="not-found", covered=False, answerable=True, calls=4))
    assert set(paid(searched.terms)) == {"extra_searches"}


def test_a_turn_without_a_decision_is_not_a_find() -> None:
    for handoff in ("text", "budget", "steps"):
        result = score(SearcherRun(handoff=handoff, covered=True, answerable=True, calls=2))
        assert result.terms["no_decision"] == -0.5
        assert "stop_covered" not in result.terms


def test_shaping_cannot_outweigh_a_decision() -> None:
    """Six searches cost 0.25: a wasted call is recoverable, a wrong claim is not."""
    worst = score(SearcherRun(handoff="found", covered=True, answerable=True, calls=6))
    assert worst.total == 1.0 - 0.25
    assert worst.total > 0
