"""Unit tests for the LLM contextualizer: prompt shape, prefix, cache, error mapping.

No network: `httpx.MockTransport` is injected through the constructor.
"""

from __future__ import annotations

import json

import httpx
import pytest
from ocrrag_core import Block, Chunk, Document, LlmFailed, Page, PermanentError
from ocrrag_core.conformance import check_contextualizer
from ocrrag_plugin_contextualizer_llm import (
    DEFAULT_PROMPT,
    ContextualizerSettings,
    LlmContextualizer,
)
from ocrrag_plugin_contextualizer_llm.contextualizer import SEPARATOR

API = "http://llm.test"
DOC_TEXT = "договор аренды помещения\n\nарендодатель: ООО Ромашка\n\nштраф за просрочку платежа"


def make_doc(text: str = DOC_TEXT) -> Document:
    return Document(
        id="doc-1",
        source="договор.pdf",
        content_hash="h",
        pages=(Page(index=0, blocks=(Block(id="b0", text=text),)),),
    )


def chunk(index: int, text: str | None = None) -> Chunk:
    return Chunk(
        id=f"doc-1:{index}",
        document_id="doc-1",
        text=text or f"фрагмент {index}",
        order=index,
        page_from=0,
        page_to=0,
    )


def chat_reply(content: str = "Контекст фрагмента.") -> dict[str, object]:
    return {
        "choices": [{"message": {"role": "assistant", "content": content}, "finish_reason": "stop"}]
    }


def recording(responder=None):
    """Mock handler that records request bodies and answers with a fixed context."""
    calls: list[dict[str, object]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.path == "/v1/chat/completions"
        payload = json.loads(request.content)
        calls.append(payload)
        if responder is not None:
            return responder(request, payload)
        return httpx.Response(200, json=chat_reply())

    return handler, calls


async def make(handler, **overrides: object) -> LlmContextualizer:
    settings = ContextualizerSettings(base_url=API, retry_backoff_s=0.0, **overrides)
    plugin = LlmContextualizer(transport=httpx.MockTransport(handler))
    await plugin.setup(settings, {})
    return plugin


async def test_conformance():
    handler, _ = recording()
    plugin = await make(handler)
    try:
        await check_contextualizer(plugin, make_doc())
    finally:
        await plugin.aclose()


async def test_prefix_goes_before_the_chunk_text():
    handler, _ = recording()
    plugin = await make(handler)
    try:
        out = await plugin.contextualize(make_doc(), [chunk(0, "штраф 500")])
    finally:
        await plugin.aclose()

    assert out[0].text == f"Контекст фрагмента.{SEPARATOR}штраф 500"


async def test_ids_order_and_page_spans_survive():
    handler, _ = recording()
    plugin = await make(handler)
    source = [chunk(0), chunk(1), chunk(2)]
    try:
        out = await plugin.contextualize(make_doc(), source)
    finally:
        await plugin.aclose()

    assert [c.id for c in out] == [c.id for c in source]
    assert [c.order for c in out] == [c.order for c in source]
    assert [c.page_from for c in out] == [c.page_from for c in source]
    assert all(c.document_id == "doc-1" for c in out)


async def test_document_goes_to_the_system_message_and_chunk_to_the_user_message():
    handler, calls = recording()
    plugin = await make(handler)
    try:
        await plugin.contextualize(make_doc(), [chunk(0, "штраф 500")])
    finally:
        await plugin.aclose()

    messages = calls[0]["messages"]
    assert messages[0]["role"] == "system"
    assert DOC_TEXT in messages[0]["content"]
    assert DEFAULT_PROMPT in messages[0]["content"]
    assert messages[1]["role"] == "user"
    assert "штраф 500" in messages[1]["content"]


async def test_repeat_is_served_from_the_cache():
    handler, calls = recording()
    plugin = await make(handler)
    try:
        await plugin.contextualize(make_doc(), [chunk(0), chunk(1)])
        await plugin.contextualize(make_doc(), [chunk(0), chunk(1)])
    finally:
        await plugin.aclose()

    assert len(calls) == 2, "one request per unique chunk, the second pass is free"


async def test_empty_input_makes_no_request():
    handler, calls = recording()
    plugin = await make(handler)
    try:
        assert await plugin.contextualize(make_doc(), []) == []
    finally:
        await plugin.aclose()

    assert calls == []


async def test_document_is_clipped_to_max_doc_chars():
    handler, calls = recording()
    long_text = "я" * 5000
    plugin = await make(handler, max_doc_chars=1000)
    try:
        await plugin.contextualize(make_doc(long_text), [chunk(0, "x")])
    finally:
        await plugin.aclose()

    system = calls[0]["messages"][0]["content"]
    assert "я" * 1000 in system
    assert "я" * 1001 not in system


async def test_chunk_is_clipped_to_max_chunk_chars():
    handler, calls = recording()
    plugin = await make(handler, max_chunk_chars=100)
    try:
        await plugin.contextualize(make_doc(), [chunk(0, "x" * 500)])
    finally:
        await plugin.aclose()

    user = calls[0]["messages"][1]["content"]
    assert "x" * 100 in user
    assert "x" * 101 not in user


async def test_long_context_is_clipped():
    handler, _ = recording(
        lambda request, payload: httpx.Response(200, json=chat_reply("к" * 1000))
    )
    plugin = await make(handler, max_context_chars=50)
    try:
        out = await plugin.contextualize(make_doc(), [chunk(0, "x")])
    finally:
        await plugin.aclose()

    assert out[0].text == f"{'к' * 50}{SEPARATOR}x"


async def test_context_whitespace_is_collapsed():
    handler, _ = recording(
        lambda request, payload: httpx.Response(200, json=chat_reply("  много \n\n пробелов  "))
    )
    plugin = await make(handler)
    try:
        out = await plugin.contextualize(make_doc(), [chunk(0, "x")])
    finally:
        await plugin.aclose()

    assert out[0].text == f"много пробелов{SEPARATOR}x"


async def test_empty_model_answer_is_permanent():
    handler, _ = recording(lambda request, payload: httpx.Response(200, json=chat_reply("   ")))
    plugin = await make(handler)
    try:
        with pytest.raises(PermanentError, match="empty context"):
            await plugin.contextualize(make_doc(), [chunk(0)])
    finally:
        await plugin.aclose()


async def test_client_error_is_permanent_and_not_retried():
    calls: list[int] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(1)
        return httpx.Response(400, json={"error": {"message": "bad input"}})

    plugin = await make(handler)
    try:
        with pytest.raises(PermanentError, match="HTTP 400"):
            await plugin.contextualize(make_doc(), [chunk(0)])
    finally:
        await plugin.aclose()

    assert len(calls) == 1


async def test_server_error_is_llm_failed_after_the_retry_budget():
    calls: list[int] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(1)
        return httpx.Response(503, text="busy")

    plugin = await make(handler, retry_attempts=0)
    try:
        with pytest.raises(LlmFailed, match="HTTP 503"):
            await plugin.contextualize(make_doc(), [chunk(0)])
    finally:
        await plugin.aclose()

    assert len(calls) == 1


async def test_contextualize_before_setup_is_permanent():
    plugin = LlmContextualizer()
    with pytest.raises(PermanentError, match="before setup"):
        await plugin.contextualize(make_doc(), [chunk(0)])
