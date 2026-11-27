"""What a plain turn tells a live listener before it starts writing.

The core does the retrieval and hands the fragments over, so this plugin cannot watch the
search. What it can say is what the search produced and that the model is now writing:
without those frames a plain turn reported nothing at all, and a slow answer was
indistinguishable from a dead one. `json_verdict` mode cannot stream text deltas - they are
raw JSON - so these steps are the only sign of life it has.
"""

from __future__ import annotations

from collections.abc import Sequence

from ocrrag_core import Hit, HitsFound, ProgressSink, StepStarted
from ocrrag_lib_answer.citations import citation as make_citation


def announce_steps(progress: ProgressSink | None, query: str, hits: Sequence[Hit]) -> None:
    """Report the fragments this turn was given, then the generation it is waiting on."""
    if progress is None:
        return
    progress(StepStarted(step=1, kind="retrieve", query=query))
    progress(
        HitsFound(
            step=1,
            kind="retrieve",
            query=query,
            hits=tuple(make_citation(hit) for hit in hits),
        )
    )
    progress(StepStarted(step=2, kind="generate"))


__all__ = ["announce_steps"]
