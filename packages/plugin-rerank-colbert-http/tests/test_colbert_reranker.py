"""Unit tests for the HTTP ColBERT reranker: request shape, batching, order, error mapping.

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
from ocrrag_plugin_rerank_colbert_http import ColbertHttpReranker, ColbertHttpRerankSettings

API = "http://colbert.test"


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


def body(scores: list[float], *, key: str = "score") -> dict[str, object]:
    return {
        "results": [{"index": index, key: value} for index, value in enumerate(scores)],
    }


async def make(handler, **overrides: object) -> ColbertHttpReranker:
    settings = ColbertHttpRerankSettings(base_url=API, **overrides)
    reranker = ColbertHttpReranker(transport=httpx.MockTransport(handler))
    await reranker.setup(settings, {})
    return reranker


async def test_sends_query_documents_and_model():
    calls: list[dict[str, object]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.path == "/v1/rerank"
        payload = json.loads(request.content)
        calls.append(payload)
        return httpx.Response(200, json=body([0.1, 0.9]))

    reranker = await make(handler)
    try:
        await reranker.rerank("арендная плата", [hit(0), hit(1)], RerankOptions(top_n=2))
    finally:
        await reranker.aclose()
    assert calls == [
        {
            "query": "арендная плата",
            "documents": ["фрагмент 0", "фрагмент 1"],
            "model": "jonghwi/ColBERT-XLMR-Mixed-Distill-enru-ru",
        }
    ]


async def test_uses_configured_path():
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.path == "/rerank"
        payload = json.loads(request.content)
        return httpx.Response(200, json=body([float(i) for i in range(len(payload["documents"]))]))

    reranker = await make(handler, path="/rerank")
    try:
        await reranker.rerank("q", [hit(0)], RerankOptions(top_n=1))
    finally:
        await reranker.aclose()


async def test_batches_documents_by_settings():
    calls: list[dict[str, object]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        payload = json.loads(request.content)
        calls.append(payload)
        return httpx.Response(200, json=body([float(i) for i in range(len(payload["documents"]))]))

    reranker = await make(handler, batch=2)
    try:
        await reranker.rerank("q", [hit(i) for i in range(5)], RerankOptions(top_n=5))
    finally:
        await reranker.aclose()
    assert [len(call["documents"]) for call in calls] == [2, 2, 1]


async def test_sorts_descending_and_truncates_to_top_n():
    def handler(request: httpx.Request) -> httpx.Response:
        json.loads(request.content)
        return httpx.Response(200, json=body([0.1, 0.9, 0.5]))

    reranker = await make(handler)
    try:
        out = await reranker.rerank("q", [hit(0), hit(1), hit(2)], RerankOptions(top_n=2))
    finally:
        await reranker.aclose()
    assert [h.chunk.id for h in out] == ["c1", "c2"]
    assert [h.score for h in out] == [0.9, 0.5]


async def test_marks_score_kind_and_keeps_document_source():
    def handler(request: httpx.Request) -> httpx.Response:
        json.loads(request.content)
        return httpx.Response(200, json=body([0.4]))

    reranker = await make(handler)
    try:
        out = await reranker.rerank("q", [hit(0)], RerankOptions(top_n=1))
    finally:
        await reranker.aclose()
    assert out[0].score_kind == "rerank"
    assert out[0].source == "pgvector"
    assert out[0].chunk == hit(0).chunk


async def test_accepts_compact_scores_form():
    def handler(request: httpx.Request) -> httpx.Response:
        json.loads(request.content)
        return httpx.Response(200, json={"scores": [0.2, 0.8]})

    reranker = await make(handler)
    try:
        out = await reranker.rerank("q", [hit(0), hit(1)], RerankOptions(top_n=2))
    finally:
        await reranker.aclose()
    assert [h.chunk.id for h in out] == ["c1", "c0"]


async def test_empty_hits_make_no_request():
    calls: list[object] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request)
        return httpx.Response(200, json=body([]))

    reranker = await make(handler)
    try:
        assert await reranker.rerank("q", [], RerankOptions()) == []
    finally:
        await reranker.aclose()
    assert calls == []


async def test_top_n_zero_makes_no_request():
    calls: list[object] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request)
        return httpx.Response(200, json=body([1.0]))

    reranker = await make(handler)
    try:
        assert await reranker.rerank("q", [hit(0)], RerankOptions(top_n=0)) == []
    finally:
        await reranker.aclose()
    assert calls == []


async def test_calling_before_setup_is_permanent():
    reranker = ColbertHttpReranker()
    with pytest.raises(PermanentError, match="before setup"):
        await reranker.rerank("q", [hit(0)], RerankOptions())


async def test_server_error_is_transient():
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(503, text="loading")

    reranker = await make(handler)
    try:
        with pytest.raises(TransientError, match="HTTP 503"):
            await reranker.rerank("q", [hit(0)], RerankOptions())
    finally:
        await reranker.aclose()


async def test_client_error_is_permanent():
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(400, text="bad request")

    reranker = await make(handler)
    try:
        with pytest.raises(PermanentError, match="HTTP 400"):
            await reranker.rerank("q", [hit(0)], RerankOptions())
    finally:
        await reranker.aclose()


async def test_conformance():
    hits = [hit(0), hit(1), hit(2)]

    def handler(request: httpx.Request) -> httpx.Response:
        json.loads(request.content)
        return httpx.Response(200, json=body([0.3, 0.9, 0.6]))

    reranker = await make(handler)
    try:
        await check_reranker(reranker, hits, opts=RerankOptions(top_n=2))
    finally:
        await reranker.aclose()
