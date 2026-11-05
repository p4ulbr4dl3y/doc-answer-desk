"""Retrieval use cases: embed, dense/hybrid search, fuse reformulations, rerank.

These are query-time knobs, so nothing here changes the stored bytes. The public methods
exist for eval and debugging; plugins reach the same path through `make_search`.
"""

# These modules are one implementation of `Pipeline`: private members are package-internal.
# pyright: reportPrivateUsage=false, reportUnusedFunction=false

from __future__ import annotations

from collections.abc import Collection, Sequence
from typing import TYPE_CHECKING

import anyio

from .errors import CapabilityMismatch, ConfigError, EmbedFailed
from .fusion import reciprocal_rank_fusion
from .ports import LexicalIndex, Reranker, Retriever
from .types import Embedding, Hit, RetrievalRequest, StageOptions, StoreFilter

if TYPE_CHECKING:
    from .pipeline import Pipeline


def _window(pipeline: Pipeline, k: int | None) -> int:
    """How many hits the caller sees when it did not name `k`.

    A reranked pipeline shows the rerank window; without a reranker there is no such
    stage, so the configured retrieval window is the answer.
    """
    if k is not None:
        return k
    opts = pipeline.spec.options
    return opts.rerank.top_n if pipeline._parts.get("reranker") is not None else opts.retrieve.k


def _pool(opts: StageOptions, wanted: int, candidates: int | None = None) -> int:
    """The candidate window the reranker sees, never the final `k`.

    `retrieve.k` is how deep the store is asked to search; `k` only cuts the ranked
    list afterwards. A caller asking for a narrow window still gets the configured
    pool, so a chunk dense retrieval ranked below `k` can be promoted. An explicit
    `candidates` replaces the configured pool; a spec that leaves `retrieve.k` at
    zero falls back to the rerank window.
    """
    if candidates is not None:
        return max(wanted, candidates)
    configured = opts.retrieve.k
    return max(wanted, configured) if configured > 0 else max(wanted, opts.rerank.top_n)


async def retrieve(
    pipeline: Pipeline,
    query: str,
    *,
    k: int | None = None,
    candidates: int | None = None,
    flt: StoreFilter | None = None,
) -> list[Hit]:
    """Embed -> dense/hybrid search -> rerank -> the requested window.

    `k` is the number of hits to return; without it the rerank window (`top_n`) is the
    answer. `candidates` overrides the pre-rerank pool; without it the store is asked
    for `retrieve.k`, so `k < retrieve.k` does not shrink what the reranker can see.
    """
    opts = pipeline.spec.options
    wanted = _window(pipeline, k)
    if wanted <= 0:
        return []
    embedder = pipeline._need("embedder")
    vectors = await pipeline._stage(
        "embedder", "embed", lambda: embedder.embed([query], opts.embed, kind="query")
    )
    if len(vectors) != 1:
        raise EmbedFailed(f"embedder returned {len(vectors)} vectors for one query")
    vec = vectors[0]
    hits = await pipeline._search_vec(query, vec, _pool(opts, wanted, candidates), flt)
    return (await pipeline._rerank(query, hits))[:wanted]


async def retrieve_many(
    pipeline: Pipeline,
    queries: Sequence[str],
    *,
    k: int | None = None,
    flt: StoreFilter | None = None,
    anchor: str | None = None,
    exclude: Collection[str] = (),
) -> list[Hit]:
    """Several reformulations, one ranked list: RRF fuses, the anchor reranks.

    Each query widens the pool on its own; fusion then merges the lists, so a chunk
    that only one paraphrase surfaces is not lost behind the others. Reranking uses
    `anchor` - the question as asked - because scoring evidence against a paraphrase
    scores it against the wrong thing. The rerank pool is capped, so three queries
    cost three embeddings and one rerank, not three reranks.

    `exclude` drops already-shown chunks before reranking: the model asked again
    because the answer was not in what it saw, so the next slice is the useful one,
    and the reranker spends its scores on fresh evidence instead of re-reading the
    window it already returned. The pool is `retrieve.k`, independent of `k`, so a
    second pass can walk down ranks below the first pass's `top_n`.
    """
    cleaned = [query.strip() for query in queries if query.strip()]
    if not cleaned:
        return []
    opts = pipeline.spec.options
    wanted = _window(pipeline, k)
    if wanted <= 0:
        return []
    pool = _pool(opts, wanted)
    vectors = await pipeline._embed_queries(cleaned)
    lists: list[list[Hit]] = []
    for query, vec in zip(cleaned, vectors, strict=True):
        lists.append(await pipeline._search_vec(query, vec, pool, flt))
    fused = (
        lists[0] if len(lists) == 1 else reciprocal_rank_fusion(lists, k=opts.retrieve.rrf_k)[:pool]
    )
    if exclude:
        shown = set(exclude)
        fused = [hit for hit in fused if hit.chunk.id not in shown]
    reranked = await pipeline._rerank(anchor or cleaned[0], fused)
    return reranked[:wanted]


async def _embed_queries(pipeline: Pipeline, queries: Sequence[str]) -> list[Embedding]:
    embedder = pipeline._need("embedder")
    opts = pipeline.spec.options
    vectors = await pipeline._stage(
        "embedder", "embed", lambda: embedder.embed(list(queries), opts.embed, kind="query")
    )
    if len(vectors) != len(queries):
        raise EmbedFailed(f"embedder returned {len(vectors)} vectors for {len(queries)} queries")
    return list(vectors)


async def _search_vec(
    pipeline: Pipeline, query: str, vec: Embedding, wanted: int, flt: StoreFilter | None
) -> list[Hit]:
    """One query against one embedding: dense, or dense + lexical through RRF."""
    opts = pipeline.spec.options
    retriever = pipeline._parts.get("retriever")
    if retriever is not None:
        if not isinstance(retriever, Retriever):
            raise ConfigError("retriever stage does not implement Retriever")
        request = RetrievalRequest(
            query=query,
            embedding=vec,
            k=wanted,
            ns=pipeline.namespace,
            mode=opts.retrieve.mode,
            filter=flt,
        )
        return list(
            await pipeline._stage("retriever", "retrieve", lambda: retriever.retrieve(request))
        )
    if opts.retrieve.mode == "hybrid":
        store = pipeline._need("store")
        if not isinstance(store, LexicalIndex):
            raise CapabilityMismatch(
                f"store:{store.name}: retrieve.mode=hybrid needs a LexicalIndex implementation"
            )
        # Dense and lexical are independent reads: overlap them instead of paying both
        # latencies in sequence (PERF-07). The task group keeps the pair honest if one
        # side fails.
        dense: list[Hit] = []
        lexical: list[Hit] = []

        async def run_dense() -> None:
            dense.extend(
                await pipeline._stage(
                    "store", "query", lambda: store.query(pipeline.namespace, vec, wanted, flt)
                )
            )

        async def run_lexical() -> None:
            lexical.extend(
                await pipeline._stage(
                    "store",
                    "search_lexical",
                    lambda: store.search_lexical(pipeline.namespace, query, wanted, flt),
                )
            )

        async with anyio.create_task_group() as group:
            group.start_soon(run_dense)
            group.start_soon(run_lexical)
        return reciprocal_rank_fusion([dense, lexical], k=opts.retrieve.rrf_k)[:wanted]
    store = pipeline._need("store")
    return list(
        await pipeline._stage(
            "store", "query", lambda: store.query(pipeline.namespace, vec, wanted, flt)
        )
    )


async def _rerank(pipeline: Pipeline, query: str, hits: list[Hit]) -> list[Hit]:
    """Score every candidate and let the caller cut the window.

    `rerank.top_n` is the stage's own output cap, but the caller's `k` and the
    `exclude` list decide what is useful: asking the plugin for the whole pool keeps
    ranks below `top_n` available to a second pass. The plugin still sorts and
    honours `top_n`, so conformance is unchanged.
    """
    reranker = pipeline._parts.get("reranker")
    if reranker is None:
        return hits
    if not isinstance(reranker, Reranker):
        raise ConfigError("reranker stage does not implement Reranker")
    if not hits:
        return []
    opts = pipeline.spec.options.rerank.model_copy(update={"top_n": len(hits)})
    return list(
        await pipeline._stage("reranker", "rerank", lambda: reranker.rerank(query, hits, opts))
    )
