"""The reward a deep rollout is scored by, written once and checked against recorded traces.

A GRPO step is only as good as this function: it decides what "better" means, and a wrong
term does not fail loudly - it trains the model towards the wrong column, the wrong refusal or
a citation that was never shown. So the terms here are the same checks the SFT builder gates
on (`labs/deep_sft.py`), not a second opinion, and `labs/deep_reward_check.py` runs them over
recorded traces to show what each turn would have earned.

Three shapes of a turn, three rewards:

* `tool_call` - the model asked for a new window. The fact of the question either appears in
  the observation its query returned or it does not; that is the whole reward. It teaches
  reformulation without teaching imitation: any query that surfaces the fact is right.
* `final` - an answer. It must carry the reference fact *and* cite a chunk that was actually
  in the window. Half-credit for the fact alone would pay for guessing, and the citation is
  the only thing separating "found it" from "knew it".
* `refusal` - the honest "not in the documents". Right when no observation ever contained the
  fact, wrong when one did, because that is the failure the deep pass exists to remove.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Literal

from deep_fact import fact_in
from ocrrag_lib_answer.text import REFUSAL_RE, opens_with_denial

# Every citation in a served answer is exactly this: the tool prints `[chunk_id]` and the
# answerer only accepts markers it can resolve, so anything else is noise or invention.
CITATION = re.compile(r"\[([0-9a-f]{16})\]")


Kind = Literal["tool_call", "final", "refusal"]

# Weights are deliberately not all 1: a lost fact costs more than a search that found nothing,
# because a wasted search is recoverable inside the same turn budget and a wrong answer is not.
W_FACT = 1.0
W_CITED = 1.0
W_REFUSAL_RIGHT = 1.0
W_SEARCH_FOUND = 1.0
W_INVENTED_CITATION = -1.0
W_GAVE_UP = -0.5
# Below `W_GAVE_UP` on purpose: a refusal that gives up when the fact was one search away costs
# -0.5, and an answer whose window never held the fact has to cost *more* than that, or the policy
# learns to answer anyway. It did: on the v2 fold five confident answers took a neighbouring cell
# and were scored 0.0 against -0.5 for declining, while the reader cannot tell them from a right
# answer (docs/experiments/2026-11-09-v2-hybrid-seam.md).
W_ANSWERED_WITHOUT_FACT = -0.75
# Worse than declining with the fact in hand (-1.0), and worse than answering with no fact in the
# window at all (-0.75): the model had the cell it needed and cited a neighbour instead, which the
# reader cannot tell from a right answer (docs/experiments/2026-11-09-v2-hybrid-seam.md, defect 19).
W_MISSED_SLICE = -1.25


@dataclass(frozen=True)
class Turn:
    """One assistant decision, scored on its own.

    `observation` is the text the tool returned for this turn (empty for a final answer):
    the reward never looks at a window the model did not see in this very turn.
    """

    kind: Kind
    text: str
    observation: str = ""
    seen_ids: frozenset[str] = frozenset()


@dataclass(frozen=True)
class Score:
    total: float
    terms: dict[str, float] = field(default_factory=dict)

    def __float__(self) -> float:
        return self.total


def evidence_ids(text: str) -> frozenset[str]:
    """Chunk ids a model could have read: the headers of the blocks it was shown."""
    return frozenset(CITATION.findall(text or ""))


def cites(text: str) -> tuple[str, ...]:
    return tuple(CITATION.findall(text or ""))


def is_refusal(text: str) -> bool:
    """The same rule the served stack applies, not a second opinion about it.

    `answerer.py` calls a turn a refusal on the `ОТКАЗ` marker *or* on a denied opening, and it
    does so before any reward sees the text. A reward that only knows the marker pays a real
    refusal as an answer without a fact - the model writes "во фрагментах нет сведений" far more
    often than it writes the marker.
    """
    body = text or ""
    # The served regex, not a local copy: it already tolerates the markdown a small model wraps
    # around the marker (`**ОТКАЗ:**`), and a local `^\s*ОТКАЗ` reads that as an answer - the
    # base model did exactly this on the first reward smoke and was paid 0 instead of 1.
    return bool(REFUSAL_RE.match(body)) or opens_with_denial(body)


def score(
    turn: Turn,
    *,
    reference: str,
    category: str,
    fact_visible: bool,
    answerable: bool | None = None,
    cited_fact: bool | None = None,
) -> Score:
    """`fact_visible` says whether any observation in this conversation carried the fact.

    It is passed in rather than recomputed because the transcript is the record of what the
    model saw; `deep_reward_check.py` derives it from the trace the same way the trainer does.

    `cited_fact` says whether the fragments the answer cited carried the fact - `False` is an
    answer that read the neighbouring cell while the right one was in the window, `None` is
    "cannot tell" (no citation, no headers) and must stay unpunished. `deep_fact` computes it
    from the same text `fact_visible` comes from.

    `answerable` says whether the corpus holds the fact for this question at all. It has to be
    said out loud: the only row field that carries it is `meta.fact_elsewhere`, while
    `meta.category` in the deep-v2 rows is always a *refusal* category - so the previous
    `category != "answerable"` guard was never true on real data, and every give-up on a
    question whose fact was two searches away was paid the full refusal reward. A reward that
    pays for giving up trains giving up. Left as `None` it falls back to the old string test so
    the recorded traces keep scoring the way they did.
    """
    answerable = (category == "answerable") if answerable is None else bool(answerable)
    terms: dict[str, float] = {}
    text = turn.text or ""

    if turn.kind == "tool_call":
        # The observation is what the query bought. A search that shows the fact is the only
        # thing that matters; repeating a query the model already ran earns nothing, which is
        # also what the served loop tells the model in words.
        repeated = bool(turn.seen_ids) and evidence_ids(turn.observation) <= turn.seen_ids
        # Exclusive on purpose: a repeated query that re-shows the same window must not also be
        # paid for "finding" a fact that was already in front of the model.
        found = (
            bool(turn.observation)
            and fact_in(turn.observation, reference)
            and not fact_visible
            and not repeated
        )
        terms["search_found"] = W_SEARCH_FOUND * float(found)
        terms["search_repeated"] = -0.2 * float(repeated)
        return Score(total=sum(terms.values()), terms=terms)

    refused = is_refusal(text) or turn.kind == "refusal"
    if refused:
        # Citing while refusing is incoherent: the served answerer resolves markers into
        # citations, and a refusal with a citation claims both "I found it" and "there is
        # nothing". The SFT gates reject it for the same reason.
        clean = not CITATION.search(text)
        terms["refusal_right"] = W_REFUSAL_RIGHT * float(not fact_visible and not answerable)
        terms["refusal_when_fact_shown"] = -W_REFUSAL_RIGHT * float(fact_visible)
        terms["gave_up"] = W_GAVE_UP * float(answerable and not fact_visible)
        terms["refusal_with_citation"] = -0.5 * float(not clean)
        return Score(total=sum(terms.values()), terms=terms)

    cited = cites(text)
    invented = [chunk for chunk in cited if chunk not in turn.seen_ids]
    has_fact = fact_in(text, reference)
    # A citation only counts if it points at a chunk the model was shown *and* the fact is in
    # the answer: an invented id next to a correct number is a lucky guess, not a retrieval.
    good_citation = bool(cited) and not invented and has_fact
    terms["fact"] = W_FACT * float(has_fact)
    terms["cited"] = W_CITED * float(good_citation)
    if invented:
        # Only present when it bites: a zero-weight term in every row makes the offline report
        # read as if fabrication were common.
        terms["invented_citation"] = W_INVENTED_CITATION
    if not cited:
        # An uncited answer is unverifiable by the reader, so it earns the fact but not the
        # citation half. It is not negative: the number may well be right.
        terms["uncited"] = -0.25
    if reference and not has_fact and fact_visible and cited_fact is False:
        # The window held the fact and the answer cited a fragment anyway - a neighbour cell.
        # Paying 0.0 for that against -1.0 for declining teaches the lie, which is exactly what
        # the ten decision rows of the v2 fold did. `None` means the caller could not tell
        # (an uncited answer, no fragment headers) and is left unpunished on purpose.
        terms["missed_slice"] = W_MISSED_SLICE
    if reference and not has_fact and not fact_visible:
        # Nothing put the answer in front of the model and the answer does not contain it: that is
        # a guess, not a retrieval, and it reads exactly like a citation of the right cell. An
        # empty reference is left alone - there is nothing to have missed.
        terms["answered_without_fact"] = W_ANSWERED_WITHOUT_FACT
    return Score(total=sum(terms.values()), terms=terms)
