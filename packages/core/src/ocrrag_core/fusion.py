"""Rank fusion for hybrid retrieval: pure functions, versioned in core, not a plugin.

Fusion is 20 lines of arithmetic with no I/O and no second plausible implementation,
so it stays in the core. Which lexical index to use is a plugin decision.
"""

from __future__ import annotations

from collections.abc import Sequence

from .types import Hit


def reciprocal_rank_fusion(
    rankings: Sequence[Sequence[Hit]],
    *,
    k: int,
    weights: Sequence[float] | None = None,
) -> list[Hit]:
    """Merge ranked lists by reciprocal rank: score += w / (k + rank).

    `k` is required: the damping constant is a quality knob, so the caller names it
    (`retrieve.rrf_k` in the spec) instead of inheriting a number from this module.

    Robust to incomparable score scales: a BM25 score of 12.3 and a cosine of 0.81
    never need to be normalised against each other.
    """
    if k <= 0:
        raise ValueError("rrf k must be positive")
    if weights is None:
        weights = [1.0] * len(rankings)
    if len(weights) != len(rankings):
        raise ValueError(f"{len(weights)} weights for {len(rankings)} rankings")

    scores: dict[str, float] = {}
    first_seen: dict[str, Hit] = {}
    for weight, ranking in zip(weights, rankings, strict=True):
        for rank, hit in enumerate(ranking, start=1):
            chunk_id = hit.chunk.id
            first_seen.setdefault(chunk_id, hit)
            scores[chunk_id] = scores.get(chunk_id, 0.0) + weight / (k + rank)

    ordered = sorted(scores.items(), key=lambda item: (-item[1], item[0]))
    return [
        first_seen[cid].model_copy(update={"score": score, "score_kind": "rrf"})
        for cid, score in ordered
    ]
