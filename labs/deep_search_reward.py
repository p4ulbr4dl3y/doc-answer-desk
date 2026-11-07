"""What a searcher is paid for: a window that holds the fact, and an honest word about it.

The answer reward (`deep_reward`) scores text: a fact in the answer, a citation that resolves, a
refusal. A searcher writes no answer, so that reward would pay it for a task it is not given - the
answer-mode v2 model was measured answering instead of stopping, and three of its "answers" were
raw tool-call XML. The reward here scores the two things a searcher decides:

* whether the window it handed over contains the chunk the question was cut from (`coverage`),
  read sharply - the id that came back from a tool, never "the number appears somewhere";
* what it said about that window (`finish_search(found=...)`), read against what the corpus holds.

Both errors are asymmetric and priced that way. Saying `found` without the fact is the worst thing
a searcher can do (plain will compose an answer out of neighbouring numbers), so it costs more
than a wasted search. Saying `not found` when the window *did* hold the fact is the failure the
escalation exists to remove, but it is at least legible to the caller. Saying `not found` after
searching an answerable question and never finding it is **not** a mistake: it is the only honest
ending, the dataset trains it as `give-up`, and a reward that punishes it teaches guessing.

    from deep_search_reward import SearcherRun, score

    score(SearcherRun(handoff="found", covered=True, answerable=True, calls=1))
    # Score(total=1.0, terms={'stop_covered': 1.0})
"""

from __future__ import annotations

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
    ids a search returned), because only the caller holds the environment. `answerable` is the
    question's own field - `fact_elsewhere` - and must be passed in: a reward that infers it from
    the category pays for giving up on questions the corpus answers.
    """

    handoff: str
    covered: bool
    answerable: bool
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
        terms["stop_empty_right"] = W_STOP_EMPTY * float(not run.answerable)
        terms["gave_up_with_fact"] = W_GAVE_UP_WITH_FACT * float(run.covered and run.answerable)
        # `not-found` on an answerable question with an empty window stays at zero on purpose:
        # the searcher cannot hand over a fact it never saw, and a negative here trains the model
        # to claim a find instead - the one error this reward exists to price.
    else:
        # `text`, `budget`, `steps`: the loop ended without a decision. Production hands the window
        # over anyway, but the plain answerer then reads an unordered pile with no claim attached,
        # and the trace cannot say whether the searcher thought it had the answer.
        terms["no_decision"] = W_NO_DECISION
    if run.calls > 1:
        terms["extra_searches"] = W_PER_EXTRA_SEARCH * float(run.calls - 1)
    return Score(total=round(sum(terms.values()), 6), terms=terms)
