"""Reranker conformance: subset, order, provenance, determinism."""

from __future__ import annotations

import math
from collections.abc import Sequence
from itertools import pairwise

from ..ports import Reranker
from ..types import Hit, RerankOptions
from .plugin import check_plugin_identity


async def check_reranker(
    reranker: Reranker,
    hits: Sequence[Hit],
    *,
    opts: RerankOptions | None = None,
) -> None:
    check_plugin_identity("reranker", reranker)
    assert hits, "need at least one hit"

    opts = opts or RerankOptions(top_n=2)
    assert await reranker.rerank("запрос", [], opts) == [], "empty hits must yield no reranked hits"
    assert await reranker.rerank("запрос", hits, opts.model_copy(update={"top_n": 0})) == [], (
        "top_n=0 must yield no reranked hits"
    )

    out = await reranker.rerank("запрос", hits, opts)
    assert len(out) <= opts.top_n, "reranker ignored top_n"
    allowed = {hit.chunk.id for hit in hits}
    assert {hit.chunk.id for hit in out} <= allowed, "reranker invented chunks"
    assert all(hit.score_kind == "rerank" for hit in out), "reranker must set score_kind='rerank'"
    scores = [hit.score for hit in out]
    assert all(math.isfinite(score) for score in scores), "reranker must return finite scores"
    assert all(previous >= current for previous, current in pairwise(scores)), (
        f"reranker must sort by descending score, got {scores!r}"
    )

    again = await reranker.rerank("запрос", hits, opts)
    assert [hit.chunk.id for hit in again] == [hit.chunk.id for hit in out], (
        "reranker must be deterministic"
    )
