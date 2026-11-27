"""Unit tests for the giga embedder: request shape, batching, dim guard, error mapping.

No network: `httpx.MockTransport` is injected through the constructor.
"""

from __future__ import annotations

import hashlib
import json
import math

import httpx
import pytest
from ocrrag_core import EmbedFailed, EmbedOptions, Registry, TransientError
from ocrrag_core.conformance import check_embedder
from ocrrag_core.ports import Embedder
from ocrrag_plugin_embed_llamacpp import GigaEmbedder, GigaSettings

DIM = 8
API = "http://giga.test"


def vector(text: str) -> list[float]:
    """Deterministic pseudo-vector derived from the text, so determinism is testable."""
    digest = hashlib.sha256(text.encode("utf-8")).digest()
    return [(digest[i % len(digest)] / 255.0) - 0.5 for i in range(DIM)]


def unit(values: list[float]) -> tuple[float, ...]:
    norm = math.sqrt(sum(v * v for v in values))
    return tuple(v / norm for v in values)


def payload(items: list[tuple[int, list[float]]]) -> dict[str, object]:
    return {
        "object": "list",
        "data": [{"object": "embedding", "index": index, "embedding": vec} for index, vec in items],
        "usage": {"prompt_tokens": 0, "total_tokens": 0},
    }


def recording(responder=None):
    """Mock handler that records request bodies and answers with per-text vectors."""
    bodies: list[list[str]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.path == "/v1/embeddings"
        texts = json.loads(request.content)["input"]
        bodies.append(texts)
        if responder is not None:
            return responder(request, texts)
        return httpx.Response(200, json=payload([(i, vector(t)) for i, t in enumerate(texts)]))

    return handler, bodies


async def make(handler, **overrides: object) -> GigaEmbedder:
    settings = GigaSettings(dim=DIM, base_url=API, **overrides)
    embedder = GigaEmbedder(transport=httpx.MockTransport(handler))
    await embedder.setup(settings, {})
    return embedder


async def test_document_kind_sends_text_verbatim():
    handler, bodies = recording()
    embedder = await make(handler)
    try:
        await embedder.embed(["оплата до пятого числа"], EmbedOptions(), kind="document")
    finally:
        await embedder.aclose()
    assert bodies == [["оплата до пятого числа"]]


async def test_query_kind_sends_instruction_prefix():
    handler, bodies = recording()
    embedder = await make(handler)
    try:
        await embedder.embed(["когда платить аренду"], EmbedOptions(), kind="query")
    finally:
        await embedder.aclose()
    instruction = GigaSettings().query_instruction
    assert bodies == [[f"{instruction}когда платить аренду"]]
    assert bodies[0][0].startswith("Instruct: ")
    assert "\nQuery: " in bodies[0][0]


async def test_custom_instruction_is_used_and_documents_stay_clean():
    handler, bodies = recording()
    embedder = await make(handler, query_instruction="Instruct: найди ответ\nQuery: ")
    try:
        await embedder.embed(["вопрос"], EmbedOptions(), kind="query")
        await embedder.embed(["вопрос"], EmbedOptions(), kind="document")
    finally:
        await embedder.aclose()
    assert bodies == [["Instruct: найди ответ\nQuery: вопрос"], ["вопрос"]]


async def test_model_field_is_absent_unless_configured():
    """llama-server ignores `model`; the MLX one demands it. Absent, not empty, when unset."""
    bodies: list[dict[str, object]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        bodies.append(body)
        texts = body["input"]
        return httpx.Response(200, json=payload([(i, vector(t)) for i, t in enumerate(texts)]))

    embedder = await make(handler)
    try:
        await embedder.embed(["оплата"], EmbedOptions(), kind="document")
    finally:
        await embedder.aclose()

    assert bodies == [{"input": ["оплата"]}]


async def test_configured_model_is_sent_with_the_batch():
    bodies: list[dict[str, object]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        bodies.append(body)
        texts = body["input"]
        return httpx.Response(200, json=payload([(i, vector(t)) for i, t in enumerate(texts)]))

    embedder = await make(handler, model="Giga-Embeddings-instruct-480M-0826", batch=1)
    try:
        await embedder.embed(["оплата", "приёмка"], EmbedOptions(), kind="document")
    finally:
        await embedder.aclose()

    assert [body["model"] for body in bodies] == ["Giga-Embeddings-instruct-480M-0826"] * 2
    assert [body["input"] for body in bodies] == [["оплата"], ["приёмка"]]


async def test_batches_follow_settings_and_keep_input_order():
    def shuffled(request: httpx.Request, texts: list[str]) -> httpx.Response:
        # server answers out of order on purpose: the client must re-sort by index
        items = [(i, vector(t)) for i, t in enumerate(texts)]
        return httpx.Response(200, json=payload(list(reversed(items))))

    handler, bodies = recording(shuffled)
    embedder = await make(handler, batch=2)
    texts = ["a", "b", "c", "d", "e"]
    try:
        vectors = await embedder.embed(texts, EmbedOptions(batch=16), kind="document")
    finally:
        await embedder.aclose()

    assert [len(body) for body in bodies] == [2, 2, 1]
    assert [t for body in bodies for t in body] == texts
    assert len(vectors) == len(texts)
    for actual, text in zip(vectors, texts, strict=True):
        # Python 3.12 changed float summation; compare values, not rounding artefacts.
        assert actual == pytest.approx(unit(vector(text)), rel=1e-12, abs=1e-12)


async def test_vectors_are_l2_normalised():
    handler, _ = recording()
    embedder = await make(handler)
    try:
        vectors = await embedder.embed(["раз", "два"], EmbedOptions())
    finally:
        await embedder.aclose()
    for vec in vectors:
        assert isinstance(vec, tuple)
        assert len(vec) == DIM
        assert math.isclose(math.sqrt(sum(v * v for v in vec)), 1.0, rel_tol=1e-9)


async def test_empty_input_does_not_touch_the_server():
    handler, bodies = recording()
    embedder = await make(handler)
    try:
        assert await embedder.embed([], EmbedOptions(), kind="query") == []
    finally:
        await embedder.aclose()
    assert bodies == []


async def test_embed_before_setup_is_a_permanent_embed_failure():
    embedder = GigaEmbedder()
    with pytest.raises(EmbedFailed, match="before setup"):
        await embedder.embed(["x"], EmbedOptions())


async def test_unknown_kind_is_rejected():
    handler, _ = recording()
    embedder = await make(handler)
    try:
        with pytest.raises(EmbedFailed, match="unknown embedding kind"):
            await embedder.embed(["x"], EmbedOptions(), kind="passage")  # type: ignore[arg-type]
    finally:
        await embedder.aclose()


@pytest.mark.parametrize("status", [500, 503, 429])
async def test_retryable_statuses_raise_transient_error(status: int):
    def responder(request: httpx.Request, texts: list[str]) -> httpx.Response:
        return httpx.Response(status, json={"error": {"message": "later"}})

    handler, _ = recording(responder)
    embedder = await make(handler)
    try:
        with pytest.raises(TransientError):
            await embedder.embed(["x"], EmbedOptions())
    finally:
        await embedder.aclose()


async def test_transport_failure_raises_transient_error():
    def responder(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("connection refused", request=request)

    embedder = GigaEmbedder(transport=httpx.MockTransport(responder))
    await embedder.setup(GigaSettings(dim=DIM, base_url=API), {})
    try:
        with pytest.raises(TransientError):
            await embedder.embed(["x"], EmbedOptions())
    finally:
        await embedder.aclose()


async def test_timeout_raises_transient_error():
    def responder(request: httpx.Request) -> httpx.Response:
        raise httpx.ReadTimeout("too slow", request=request)

    embedder = GigaEmbedder(transport=httpx.MockTransport(responder))
    await embedder.setup(GigaSettings(dim=DIM, base_url=API), {})
    try:
        with pytest.raises(TransientError):
            await embedder.embed(["x"], EmbedOptions())
    finally:
        await embedder.aclose()


async def test_client_error_raises_embed_failed():
    def responder(request: httpx.Request, texts: list[str]) -> httpx.Response:
        return httpx.Response(400, json={"error": {"message": "bad input"}})

    handler, _ = recording(responder)
    embedder = await make(handler)
    try:
        with pytest.raises(EmbedFailed):
            await embedder.embed(["x"], EmbedOptions())
    finally:
        await embedder.aclose()


async def test_broken_json_raises_embed_failed():
    def responder(request: httpx.Request, texts: list[str]) -> httpx.Response:
        return httpx.Response(200, text="<html>not json</html>")

    handler, _ = recording(responder)
    embedder = await make(handler)
    try:
        with pytest.raises(EmbedFailed, match="not JSON"):
            await embedder.embed(["x"], EmbedOptions())
    finally:
        await embedder.aclose()


async def test_dim_mismatch_is_not_silently_truncated():
    def responder(request: httpx.Request, texts: list[str]) -> httpx.Response:
        return httpx.Response(
            200, json=payload([(i, [1.0] * (DIM + 1)) for i, _ in enumerate(texts)])
        )

    handler, _ = recording(responder)
    embedder = await make(handler)
    try:
        with pytest.raises(EmbedFailed, match="dim 9, declared 8"):
            await embedder.embed(["x"], EmbedOptions())
    finally:
        await embedder.aclose()


async def test_vector_count_mismatch_raises_embed_failed():
    def responder(request: httpx.Request, texts: list[str]) -> httpx.Response:
        return httpx.Response(200, json=payload([(0, vector("only one"))]))

    handler, _ = recording(responder)
    embedder = await make(handler)
    try:
        with pytest.raises(EmbedFailed, match="1 vectors for 2 texts"):
            await embedder.embed(["a", "b"], EmbedOptions())
    finally:
        await embedder.aclose()


async def test_api_key_is_sent_as_bearer():
    seen: list[str] = []

    def responder(request: httpx.Request, texts: list[str]) -> httpx.Response:
        seen.append(request.headers.get("authorization", ""))
        return httpx.Response(200, json=payload([(i, vector(t)) for i, t in enumerate(texts)]))

    handler, _ = recording(responder)
    embedder = await make(handler, api_key="secret")
    try:
        await embedder.embed(["x"], EmbedOptions())
    finally:
        await embedder.aclose()
    assert seen == ["Bearer secret"]


async def test_ubatch_overflow_error_names_the_server_flag():
    def responder(request: httpx.Request, texts: list[str]) -> httpx.Response:
        return httpx.Response(
            500,
            json={
                "error": {
                    "code": 500,
                    "message": "input (520 tokens) is too large to process. increase the"
                    " physical batch size (current batch size: 512)",
                }
            },
        )

    handler, _ = recording(responder)
    embedder = await make(handler)
    try:
        with pytest.raises(EmbedFailed, match="ubatch"):
            await embedder.embed(["x"], EmbedOptions())
    finally:
        await embedder.aclose()


def test_plugin_is_discoverable_as_entry_point_giga():
    registry = Registry()
    registry.load()
    assert "giga" in registry.names("embedder")
    plugin = registry.create("embedder", "giga")
    assert isinstance(plugin, GigaEmbedder)
    assert plugin.settings_model is GigaSettings
    assert plugin.dim == 1024


def test_port_is_structural():
    assert isinstance(GigaEmbedder(), Embedder)
    assert not isinstance(object(), Embedder)


async def test_passes_embedder_conformance_on_fake_transport():
    handler, _ = recording()
    embedder = await make(handler)
    try:
        await check_embedder(embedder, ("hello world", "привет мир", "a" * 4000))
    finally:
        await embedder.aclose()
