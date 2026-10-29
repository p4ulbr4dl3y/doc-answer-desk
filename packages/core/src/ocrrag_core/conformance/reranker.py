"""Reranker conformance: subset, order, provenance, determinism."""

from __future__ import annotations

from collections.abc import Sequence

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
    out = await reranker.rerank("запрос", hits, opts)
    assert len(out) <= opts.top_n, "reranker ignored top_n"
    allowed = {hit.chunk.id for hit in hits}
    assert {hit.chunk.id for hit in out} <= allowed, "reranker invented chunks"
    assert all(hit.score_kind == "rerank" for hit in out), "reranker must set score_kind='rerank'"

    again = await reranker.rerank("запрос", hits, opts)
    assert [hit.chunk.id for hit in again] == [hit.chunk.id for hit in out], (
        "reranker must be deterministic"
    )
