"""Unit tests for the llama.cpp reranker: request shape, batching, order, error mapping.

No network: `httpx.MockTransport` is injected through the constructor.
"""

from __future__ import annotations

import json

import httpx
import pytest
from ocrrag_core import (
    Chunk,
    Hit,
    PermanentError,
    RerankOptions,
    TransientError,
)
from ocrrag_core.conformance import check_reranker
from ocrrag_core.ports import Reranker
from ocrrag_plugin_rerank_llamacpp import LlamaCppReranker, LlamaCppRerankSettings

API = "http://rerank.test"


def hit(index: int, text: str | None = None) -> Hit:
    return Hit(
        chunk=Chunk(
            id=f"c{index}",
            document_id="doc",
            text=text or f"фрагмент {index}",
            order=index,
            page_from=1,
            page_to=1,
        ),
        score=0.5,
        score_kind="cosine",
        source="pgvector",
    )


def body(scores: list[float], *, key: str = "relevance_score") -> dict[str, object]:
    return {
        "object": "list",
        "model": "edge150m-Q8_0.gguf",
        "results": [{"index": index, key: value} for index, value in enumerate(scores)],
        "usage": {"prompt_tokens": 0, "total_tokens": 0},
    }


def recording(responder=None):
    """Mock handler that records request bodies and answers with ascending scores."""
    calls: list[dict[str, object]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.path == "/v1/rerank"
        payload = json.loads(request.content)
        calls.append(payload)
        if responder is not None:
            return responder(request, payload)
        return httpx.Response(200, json=body([float(i) for i in range(len(payload["documents"]))]))

    return handler, calls


async def make(handler, **overrides: object) -> LlamaCppReranker:
    settings = LlamaCppRerankSettings(base_url=API, **overrides)
    reranker = LlamaCppReranker(transport=httpx.MockTransport(handler))
    await reranker.setup(settings, {})
    return reranker


async def test_sends_query_and_documents_in_order():
    handler, calls = recording()
    reranker = await make(handler)
    try:
        await reranker.rerank("арендная плата", [hit(0), hit(1)], RerankOptions(top_n=2))
    finally:
        await reranker.aclose()
    assert calls == [{"query": "арендная плата", "documents": ["фрагмент 0", "фрагмент 1"]}]


async def test_does_not_reuse_keepalive_sockets():
    # The server answers the first request on a reused socket and then leaves the second one
    # hanging. Keep-alive must stay disabled even if httpx changes its defaults.
    reranker = LlamaCppReranker()
    await reranker.setup(LlamaCppRerankSettings(base_url=API), {})
    try:
        assert reranker._client is not None
        assert reranker._client._transport._pool._max_keepalive_connections == 0
    finally:
        await reranker.aclose()


async def test_batches_documents_by_settings():
    handler, calls = recording()
    reranker = await make(handler, batch=2)
    try:
        await reranker.rerank("q", [hit(i) for i in range(5)], RerankOptions(top_n=5))
    finally:
        await reranker.aclose()
    assert [len(call["documents"]) for call in calls] == [2, 2, 1]
    assert calls[0]["documents"] == ["фрагмент 0", "фрагмент 1"]
    assert calls[2]["documents"] == ["фрагмент 4"]


async def test_sorts_descending_and_truncates_to_top_n():
    handler, _ = recording(lambda request, payload: httpx.Response(200, json=body([0.1, 0.9, 0.5])))
    reranker = await make(handler)
    try:
        out = await reranker.rerank("q", [hit(0), hit(1), hit(2)], RerankOptions(top_n=2))
    finally:
        await reranker.aclose()
    assert [h.chunk.id for h in out] == ["c1", "c2"]
    assert [h.score for h in out] == [0.9, 0.5]


async def test_marks_score_kind_and_keeps_the_document_source():
    handler, _ = recording()
    reranker = await make(handler, model="edge150m-Q8_0.gguf")
    try:
        out = await reranker.rerank("q", [hit(0)], RerankOptions(top_n=1))
    finally:
        await reranker.aclose()
    assert out[0].score_kind == "rerank"
    assert out[0].source == "pgvector", "a reranker scores a chunk, it does not own its uri"
    assert out[0].chunk == hit(0).chunk


async def test_equal_scores_keep_input_order():
    handler, _ = recording(lambda request, payload: httpx.Response(200, json=body([0.7, 0.7, 0.7])))
    reranker = await make(handler)
    try:
        out = await reranker.rerank("q", [hit(0), hit(1), hit(2)], RerankOptions(top_n=3))
    finally:
        await reranker.aclose()
    assert [h.chunk.id for h in out] == ["c0", "c1", "c2"]


async def test_empty_hits_make_no_request():
    handler, calls = recording()
    reranker = await make(handler)
    try:
        assert await reranker.rerank("q", [], RerankOptions(top_n=8)) == []
    finally:
        await reranker.aclose()
    assert calls == []


async def test_top_n_zero_makes_no_request():
    handler, calls = recording()
    reranker = await make(handler)
    try:
        assert await reranker.rerank("q", [hit(0)], RerankOptions(top_n=0)) == []
    finally:
        await reranker.aclose()
    assert calls == []


async def test_calling_before_setup_is_permanent():
    reranker = LlamaCppReranker()
    with pytest.raises(PermanentError, match="before setup"):
        await reranker.rerank("q", [hit(0)], RerankOptions(top_n=8))


async def test_server_error_is_transient():
    handler, _ = recording(lambda request, payload: httpx.Response(503, text="loading"))
    reranker = await make(handler)
    try:
        with pytest.raises(TransientError, match="HTTP 503"):
            await reranker.rerank("q", [hit(0)], RerankOptions(top_n=8))
    finally:
        await reranker.aclose()


async def test_rate_limit_is_transient():
    handler, _ = recording(lambda request, payload: httpx.Response(429, text="slow down"))
    reranker = await make(handler)
    try:
        with pytest.raises(TransientError, match="HTTP 429"):
            await reranker.rerank("q", [hit(0)], RerankOptions(top_n=8))
    finally:
        await reranker.aclose()


async def test_client_error_is_permanent():
    handler, _ = recording(lambda request, payload: httpx.Response(400, text="bad request"))
    reranker = await make(handler)
    try:
        with pytest.raises(PermanentError, match="HTTP 400"):
            await reranker.rerank("q", [hit(0)], RerankOptions(top_n=8))
    finally:
        await reranker.aclose()


async def test_ubatch_overflow_is_permanent_with_hint():
    text = "input (2253 tokens) is too large to process. increase the physical batch size"
    handler, _ = recording(lambda request, payload: httpx.Response(500, text=text))
    reranker = await make(handler)
    try:
        with pytest.raises(PermanentError, match="-b/-ub"):
            await reranker.rerank("q", [hit(0)], RerankOptions(top_n=8))
    finally:
        await reranker.aclose()


async def test_transport_error_is_transient():
    def boom(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("connection refused", request=request)

    reranker = await make(boom)
    try:
        with pytest.raises(TransientError, match="transport error"):
            await reranker.rerank("q", [hit(0)], RerankOptions(top_n=8))
    finally:
        await reranker.aclose()


async def test_non_json_body_is_permanent():
    handler, _ = recording(
        lambda request, payload: httpx.Response(
            200, text="<html>oops</html>", headers={"Content-Type": "application/json"}
        )
    )
    reranker = await make(handler)
    try:
        with pytest.raises(PermanentError, match="not JSON"):
            await reranker.rerank("q", [hit(0)], RerankOptions(top_n=8))
    finally:
        await reranker.aclose()


async def test_missing_results_is_permanent():
    handler, _ = recording(lambda request, payload: httpx.Response(200, json={"ok": True}))
    reranker = await make(handler)
    try:
        with pytest.raises(PermanentError, match="no 'results'"):
            await reranker.rerank("q", [hit(0)], RerankOptions(top_n=8))
    finally:
        await reranker.aclose()


async def test_wrong_result_count_is_permanent():
    handler, _ = recording(lambda request, payload: httpx.Response(200, json=body([0.1, 0.2])))
    reranker = await make(handler)
    try:
        with pytest.raises(PermanentError, match="2 scores for 1 documents"):
            await reranker.rerank("q", [hit(0)], RerankOptions(top_n=8))
    finally:
        await reranker.aclose()


async def test_duplicate_index_is_permanent():
    payload = {"results": [{"index": 0, "relevance_score": 0.1}] * 2}
    handler, _ = recording(lambda request, p: httpx.Response(200, json=payload))
    reranker = await make(handler)
    try:
        with pytest.raises(PermanentError, match="duplicate rerank index 0"):
            await reranker.rerank("q", [hit(0), hit(1)], RerankOptions(top_n=8))
    finally:
        await reranker.aclose()


async def test_index_out_of_range_is_permanent():
    payload = {"results": [{"index": 7, "relevance_score": 0.1}]}
    handler, _ = recording(lambda request, p: httpx.Response(200, json=payload))
    reranker = await make(handler)
    try:
        with pytest.raises(PermanentError, match="out of range"):
            await reranker.rerank("q", [hit(0)], RerankOptions(top_n=8))
    finally:
        await reranker.aclose()


async def test_non_numeric_score_is_permanent():
    payload = {"results": [{"index": 0, "relevance_score": "high"}]}
    handler, _ = recording(lambda request, p: httpx.Response(200, json=payload))
    reranker = await make(handler)
    try:
        with pytest.raises(PermanentError, match="not a number"):
            await reranker.rerank("q", [hit(0)], RerankOptions(top_n=8))
    finally:
        await reranker.aclose()


async def test_non_finite_score_is_permanent():
    response = httpx.Response(200, content=b'{"results": [{"index": 0, "relevance_score": NaN}]}')
    handler, _ = recording(lambda request, p: response)
    reranker = await make(handler)
    try:
        with pytest.raises(PermanentError, match="not finite"):
            await reranker.rerank("q", [hit(0)], RerankOptions(top_n=8))
    finally:
        await reranker.aclose()


async def test_missing_score_key_is_permanent():
    payload = {"results": [{"index": 0}]}
    handler, _ = recording(lambda request, p: httpx.Response(200, json=payload))
    reranker = await make(handler)
    try:
        with pytest.raises(PermanentError, match="has none of"):
            await reranker.rerank("q", [hit(0)], RerankOptions(top_n=8))
    finally:
        await reranker.aclose()


async def test_accepts_tei_score_key():
    handler, _ = recording(
        lambda request, p: httpx.Response(200, json={"results": [{"index": 0, "score": 1.5}]})
    )
    reranker = await make(handler)
    try:
        out = await reranker.rerank("q", [hit(0)], RerankOptions(top_n=8))
    finally:
        await reranker.aclose()
    assert out[0].score == 1.5


def test_port_is_structural():
    assert isinstance(LlamaCppReranker(), Reranker)
    assert not isinstance(object(), Reranker)


async def test_passes_conformance():
    handler, _ = recording(lambda request, p: httpx.Response(200, json=body([1.0, 2.0, 3.0])))
    reranker = await make(handler)
    try:
        await check_reranker(reranker, [hit(0), hit(1), hit(2)])
    finally:
        await reranker.aclose()
