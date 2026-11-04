"""Retrieval use cases: embed, dense/hybrid search, fuse reformulations, rerank.

These are query-time knobs, so nothing here changes the stored bytes. The public methods
exist for eval and debugging; plugins reach the same path through `make_search`.
"""

# These modules are one implementation of `Pipeline`: private members are package-internal.
# pyright: reportPrivateUsage=false, reportUnusedFunction=false

from __future__ import annotations

from collections.abc import Collection, Sequence
from typing import TYPE_CHECKING

from .errors import CapabilityMismatch, ConfigError, EmbedFailed
from .fusion import reciprocal_rank_fusion
from .ports import LexicalIndex, Reranker, Retriever
from .types import Embedding, Hit, RetrievalRequest, StoreFilter

if TYPE_CHECKING:
    from .pipeline import Pipeline


async def retrieve(
    pipeline: Pipeline,
    query: str,
    *,
    k: int | None = None,
    flt: StoreFilter | None = None,
) -> list[Hit]:
    """Embed -> dense/hybrid search -> optional rerank. Public for eval and debugging."""
    opts = pipeline.spec.options
    embedder = pipeline._need("embedder")
    vectors = await pipeline._stage(
        "embedder", "embed", lambda: embedder.embed([query], opts.embed, kind="query")
    )
    if len(vectors) != 1:
        raise EmbedFailed(f"embedder returned {len(vectors)} vectors for one query")
    vec = vectors[0]
    wanted = k or opts.retrieve.k
    hits = await pipeline._search_vec(query, vec, wanted, flt)
    return await pipeline._rerank(query, hits)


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

    `exclude` drops already-shown chunks after reranking: the model asked again
    because the answer was not in what it saw, so the next slice is the useful one.
    """
    cleaned = [query.strip() for query in queries if query.strip()]
    if not cleaned:
        return []
    opts = pipeline.spec.options
    wanted = k or opts.retrieve.k
    pool = max(wanted, opts.rerank.top_n)
    vectors = await pipeline._embed_queries(cleaned)
    lists: list[list[Hit]] = []
    for query, vec in zip(cleaned, vectors, strict=True):
        lists.append(await pipeline._search_vec(query, vec, pool, flt))
    fused = (
        lists[0] if len(lists) == 1 else reciprocal_rank_fusion(lists, k=opts.retrieve.rrf_k)[:pool]
    )
    reranked = await pipeline._rerank(anchor or cleaned[0], fused)
    if exclude:
        shown = set(exclude)
        reranked = [hit for hit in reranked if hit.chunk.id not in shown]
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
        dense = await pipeline._stage(
            "store", "query", lambda: store.query(pipeline.namespace, vec, wanted, flt)
        )
        lexical = await pipeline._stage(
            "store",
            "search_lexical",
            lambda: store.search_lexical(pipeline.namespace, query, wanted, flt),
        )
        return reciprocal_rank_fusion([dense, lexical], k=opts.retrieve.rrf_k)[:wanted]
    store = pipeline._need("store")
    return list(
        await pipeline._stage(
            "store", "query", lambda: store.query(pipeline.namespace, vec, wanted, flt)
        )
    )


async def _rerank(pipeline: Pipeline, query: str, hits: list[Hit]) -> list[Hit]:
    reranker = pipeline._parts.get("reranker")
    if reranker is None:
        return hits
    if not isinstance(reranker, Reranker):
        raise ConfigError("reranker stage does not implement Reranker")
    return list(
        await pipeline._stage(
            "reranker", "rerank", lambda: reranker.rerank(query, hits, pipeline.spec.options.rerank)
        )
    )
