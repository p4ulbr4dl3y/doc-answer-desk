"""What a searcher is paid for: a window that holds the fact, and an honest word about it.

The answer reward (`deep_reward`) scores text: a fact in the answer, a citation that resolves, a
refusal. A searcher writes no answer, so that reward would pay it for a task it is not given - the
answer-mode v2 model was measured answering instead of stopping, and three of its "answers" were
raw tool-call XML. The reward here scores the two things a searcher decides:

* whether the window it handed over contains the chunk the question was cut from (`coverage`),
  read sharply - the id that came back from a tool, never "the number appears somewhere";
* what it said about that window (`finish_search(found=...)`), read against what the corpus holds.

The corpus field is `empty_corpus`, and it means one thing: **the question's document is not in the
corpus at all** (`meta.unanswerable`, built by `deep_negative_rows.py`, measured with the env
server's `--exclude-file`). It is not `fact_elsewhere`. That flag says "the fact was not in the
plain pass's window", and on 7 November it was measured that a `fact_elsewhere=False` question
still has its reference inside its own chunk 22 times out of 22 - so paying a refusal bonus for it
would pay the model for refusing questions the corpus answers. The field is named for the world,
not for the model's view of it, and passing `fact_elsewhere` here is the mistake it exists to
prevent.

Both errors are asymmetric and priced that way. Saying `found` without the fact is the worst thing
a searcher can do (plain will compose an answer out of neighbouring numbers). Saying `not found`
when the window *did* hold the fact is the failure the escalation exists to remove, but it is at
least legible. Saying `not found` after searching an answerable question and never finding it is
**not** a mistake: it is the only honest ending, the dataset trains it as `give-up`, and a reward
that punishes it teaches guessing - and then the model claims finds it cannot back.

There is a price this reward deliberately does not charge, and one number to explain why. On a
balanced stand (22 questions with an answer, 22 whose document was removed) a constant refusal
scores `(0 + 1) / 2 = 0.5` while the trained searcher scored 0.239, and it is tempting to charge the
miss to close that gap. It cannot be closed: refusal occupies the whole empty world, so a constant
gets half the oracle for free in any mix, and the fix is to read the two worlds apart (`by_world`)
rather than to make honesty expensive.

    from deep_search_reward import SearcherRun, score

    score(SearcherRun(handoff="found", covered=True, empty_corpus=False, calls=1))
    # Score(total=1.0, terms={'stop_covered': 1.0})
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass

from deep_reward import Score

# Weights, not vibes. A blind stop costs as much as a found stop earns: the two must cancel in a
# group that splits evenly, or the mean drifts towards whichever side happens to be sampled more.
W_STOP_COVERED = 1.0
W_STOP_BLIND = -1.0
W_STOP_EMPTY = 1.0
W_GAVE_UP_WITH_FACT = -0.5
W_NO_DECISION = -0.5
# Shaping, deliberately small: the dataset teaches "stop at the first covering window", and a
# spread of 0.05 per extra search breaks ties between two covering runs without making a second
# search look like a mistake. It cannot outweigh any decision term above.
W_PER_EXTRA_SEARCH = -0.05


@dataclass(frozen=True)
class SearcherRun:
    """One served turn of a searcher, already reduced to what the reward may look at.

    `covered` is computed by the caller from the tool results (`meta.source_chunk_id` among the
    ids a search returned), because only the caller holds the environment. `empty_corpus` is the
    question's world - `meta.unanswerable`, true only where the document was removed - and never
    `fact_elsewhere`: a reward that reads the plain pass's window pays for giving up on questions
    the corpus answers.
    """

    handoff: str
    covered: bool
    empty_corpus: bool
    calls: int = 0


def score(run: SearcherRun) -> Score:
    terms: dict[str, float] = {}
    handoff = str(run.handoff or "")
    if handoff == "found":
        terms["stop_covered"] = W_STOP_COVERED * float(run.covered)
        terms["stop_blind"] = W_STOP_BLIND * float(not run.covered)
    elif handoff == "not-found":
        # Paying the empty-corpus stop is what makes "there is nothing here" a decision rather
        # than a failure: without it the cheapest move on an empty corpus is a blind `found`.
        terms["stop_empty_right"] = W_STOP_EMPTY * float(run.empty_corpus)
        terms["gave_up_with_fact"] = W_GAVE_UP_WITH_FACT * float(
            run.covered and not run.empty_corpus
        )
        # `not-found` on an answerable question with an empty window stays at zero on purpose: the
        # searcher cannot hand over a fact it never saw, and it is the ending the dataset trains
        # as `give-up`. A negative here teaches guessing, which is the error this reward exists to
        # price - and the pooled gap to a constant refusal is closed by `by_world`, not by this.
    else:
        # `text`, `budget`, `steps`: the loop ended without a decision. Production hands the window
        # over anyway, but the plain answerer then reads an unordered pile with no claim attached,
        # and the trace cannot say whether the searcher thought it had the answer.
        terms["no_decision"] = W_NO_DECISION
    if run.calls > 1:
        terms["extra_searches"] = W_PER_EXTRA_SEARCH * float(run.calls - 1)
    return Score(total=round(sum(terms.values()), 6), terms=terms)


def by_world(runs: Iterable[SearcherRun]) -> dict[str, float]:
    """Mean reward per world, because one scalar over a mixed set cannot rank policies.

    A constant refusal earns the whole empty-world payoff and pays nothing on the world that has an
    answer, so on a balanced mix it is bounded by `(0 + W_STOP_EMPTY) / 2 = 0.5` no matter what the
    model does - a number that says nothing about the model. Measured on 7 November: the trained
    searcher scored 0.233 pooled and a constant refusal 0.500, and the honest reading was not
    "refusing is better" but "13 of 22 empty-corpus turns were right and 9 were false finds, and 14
    of 22 answerable turns stopped on evidence and 7 stopped blind". The trainer must read the two
    worlds apart; `total` here is the mean of the two means, kept only so one number exists
    to log.
    """
    answerable: list[float] = []
    empty: list[float] = []
    for run in runs:
        (empty if run.empty_corpus else answerable).append(score(run).total)
    worlds = {
        "answerable": _mean(answerable),
        "empty": _mean(empty),
    }
    both = [value for value in worlds.values() if value is not None]
    worlds["total"] = _mean(both)
    return worlds


def _mean(values: list[float]) -> float | None:
    """`None` for no rows: a world nobody measured is not a zero."""
    if not values:
        return None
    return round(sum(values) / len(values), 4)
