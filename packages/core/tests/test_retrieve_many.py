"""Multi-query retrieval: every reformulation widens the pool, one anchor reranks."""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any

from helpers import default_options, make_registry
from ocrrag_core import (
    Capabilities,
    Hit,
    Pipeline,
    PluginDeps,
    RerankOptions,
    RetrievalRequest,
    RetrieveOptions,
    StageOptions,
    StageRef,
)
from ocrrag_core.testing import FakeRetriever, FakeSettings
from ocrrag_core.types import Chunk


def _hit(chunk_id: str) -> Hit:
    return Hit(
        chunk=Chunk(
            id=chunk_id,
            document_id="d",
            text=f"текст {chunk_id}",
            order=0,
            page_from=0,
            page_to=0,
        ),
        score=1.0,
        score_kind="cosine",
    )


class _PerQueryRetriever(FakeRetriever):
    """One chunk per query word, so fusion is observable."""

    def __init__(self) -> None:
        super().__init__()
        self.requests: list[str] = []

    async def retrieve(self, request: RetrievalRequest) -> Sequence[Hit]:  # type: ignore[override]
        self.requests.append(request.query)
        return [_hit(f"c-{request.query}")]


class _PoolRetriever(FakeRetriever):
    """Returns a ranked pool of `request.k` chunks, like a real store."""

    def __init__(self, size: int = 40) -> None:
        super().__init__()
        self.size = size

    async def retrieve(self, request: RetrievalRequest) -> Sequence[Hit]:  # type: ignore[override]
        return [_hit(f"c{index}") for index in range(min(request.k, self.size))]


class _AnchorReranker:
    name = "anchor"
    protocol_version = "reranker@2"
    settings_model = FakeSettings
    capabilities = Capabilities()

    def __init__(self) -> None:
        self.anchors: list[str] = []
        self.sizes: list[int] = []

    async def setup(self, config: Any, deps: PluginDeps) -> None:
        return None

    async def aclose(self) -> None:
        return None

    async def rerank(self, query: str, hits: Sequence[Hit], opts: RerankOptions) -> list[Hit]:
        self.anchors.append(query)
        self.sizes.append(len(hits))
        return list(hits)[: opts.top_n]


def _wide_options() -> StageOptions:
    """The production split: 40 candidates retrieved, 8 shown by the rerank window."""

    return default_options().model_copy(
        update={"retrieve": RetrieveOptions(k=40, rrf_k=60), "rerank": RerankOptions(top_n=8)}
    )


async def _pipeline(
    retriever: _PerQueryRetriever | _PoolRetriever,
    reranker: _AnchorReranker,
    *,
    options: StageOptions | None = None,
) -> Pipeline:
    spec = options or default_options()
    stages = (
        StageRef(port="embedder", plugin="fake"),
        StageRef(port="retriever", plugin="fake"),
        StageRef(port="reranker", plugin="fake"),
    )
    from ocrrag_core import PipelineSpec

    registry = make_registry(
        retriever={"fake": lambda: retriever}, reranker={"fake": lambda: reranker}
    )
    return await Pipeline.build(
        PipelineSpec(corpus="test", corpus_version="v1", options=spec, stages=stages),
        registry,
    )


async def test_every_reformulation_is_searched_and_reranked_once() -> None:
    retriever = _PerQueryRetriever()
    reranker = _AnchorReranker()
    pipeline = await _pipeline(retriever, reranker)
    try:
        hits = await pipeline.retrieve_many(["пени", "неустойка", "аренда"], anchor="вопрос")
    finally:
        await pipeline.aclose()

    assert retriever.requests == ["пени", "неустойка", "аренда"]
    assert {hit.chunk.id for hit in hits} == {"c-пени", "c-неустойка", "c-аренда"}
    assert reranker.anchors == ["вопрос"], "the rerank scores evidence against the question"


async def test_a_single_query_keeps_the_simple_path() -> None:
    retriever = _PerQueryRetriever()
    reranker = _AnchorReranker()
    pipeline = await _pipeline(retriever, reranker)
    try:
        hits = await pipeline.retrieve_many(["пени"], anchor="вопрос")
    finally:
        await pipeline.aclose()

    assert [hit.chunk.id for hit in hits] == ["c-пени"]
    assert reranker.anchors == ["вопрос"]


async def test_blank_reformulations_are_ignored() -> None:
    retriever = _PerQueryRetriever()
    reranker = _AnchorReranker()
    pipeline = await _pipeline(retriever, reranker)
    try:
        assert await pipeline.retrieve_many(["  ", ""]) == []
    finally:
        await pipeline.aclose()
    assert retriever.requests == []


async def test_excluded_chunks_are_dropped_before_truncation() -> None:
    """A second pass must walk down the ranking, not re-read the same slice."""
    retriever = _PerQueryRetriever()
    reranker = _AnchorReranker()
    pipeline = await _pipeline(retriever, reranker)
    try:
        hits = await pipeline.retrieve_many(
            ["пени", "неустойка"], anchor="вопрос", exclude=("c-пени",)
        )
    finally:
        await pipeline.aclose()

    assert [hit.chunk.id for hit in hits] == ["c-неустойка"]
    assert retriever.requests == ["пени", "неустойка"], "exclusion is not a filter pushed down"


async def test_a_deep_pass_can_run_out_of_fresh_chunks() -> None:
    retriever = _PerQueryRetriever()
    reranker = _AnchorReranker()
    pipeline = await _pipeline(retriever, reranker)
    try:
        hits = await pipeline.retrieve_many(["пени"], anchor="вопрос", exclude=("c-пени",))
    finally:
        await pipeline.aclose()

    assert hits == [], "the answerer gets an empty result, not a repeat dressed as new"


async def test_a_second_pass_reaches_ranks_below_the_rerank_window() -> None:
    """Excluding the first 8 must return ranks 9..16, not an empty list."""
    retriever = _PoolRetriever()
    reranker = _AnchorReranker()
    pipeline = await _pipeline(retriever, reranker, options=_wide_options())
    first = tuple(f"c{index}" for index in range(8))
    try:
        hits = await pipeline.retrieve_many(["пени"], k=8, anchor="вопрос", exclude=first)
    finally:
        await pipeline.aclose()

    assert [hit.chunk.id for hit in hits] == [f"c{index}" for index in range(8, 16)]
    assert reranker.sizes == [32], "the reranker saw the pool minus the shown chunks"


async def test_a_narrow_k_does_not_shrink_the_candidate_pool() -> None:
    """`k=3` cuts the answer, not the 40 candidates the reranker scores."""
    retriever = _PoolRetriever()
    reranker = _AnchorReranker()
    pipeline = await _pipeline(retriever, reranker, options=_wide_options())
    try:
        hits = await pipeline.retrieve("пени", k=3)
        many = await pipeline.retrieve_many(["пени"], k=3, anchor="вопрос")
    finally:
        await pipeline.aclose()

    assert [hit.chunk.id for hit in hits] == ["c0", "c1", "c2"]
    assert [hit.chunk.id for hit in many] == ["c0", "c1", "c2"]
    assert reranker.sizes == [40, 40], "both facades asked the store for retrieve.k"
