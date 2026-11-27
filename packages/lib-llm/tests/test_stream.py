"""Streaming transport tests: recorded SSE bodies, no network."""

from __future__ import annotations

import json
from collections.abc import AsyncIterator
from typing import Any

import httpx
import pytest
from ocrrag_core import ContextOverflow, LlmFailed, PermanentError
from ocrrag_lib_llm import ChatClient, accumulate_stream

SSE_HEADERS = {"content-type": "text/event-stream"}


def event(payload: dict[str, Any]) -> bytes:
    return f"data: {json.dumps(payload, ensure_ascii=False)}\n\n".encode()


def delta(
    content: str | None = None,
    *,
    finish: str | None = None,
    usage: dict[str, Any] | None = None,
    reasoning: str | None = None,
) -> bytes:
    payload: dict[str, Any] = {} if content is None else {"content": content}
    if reasoning is not None:
        payload["reasoning_content"] = reasoning
    body: dict[str, Any] = {"choices": [{"delta": payload, "finish_reason": finish}]}
    if usage is not None:
        body["usage"] = usage
    return event(body)


DONE = b"data: [DONE]\n\n"


def client(handler, **kwargs: Any) -> ChatClient:
    settings: dict[str, Any] = {
        "model": "test-model",
        "base_url": "http://test",
        "retry_backoff_s": 0.0,
        "transport": httpx.MockTransport(handler),
    }
    settings.update(kwargs)
    return ChatClient(**settings)


def sse(body: bytes) -> httpx.Response:
    return httpx.Response(200, content=body, headers=SSE_HEADERS)


async def collect(chat: ChatClient, **kwargs: Any):
    return [
        item async for item in chat.complete_stream([{"role": "user", "content": "x"}], **kwargs)
    ]


async def test_stream_joins_text_deltas_and_keeps_usage():
    body = b"".join(
        [
            event({"choices": [{"delta": {"role": "assistant"}, "finish_reason": None}]}),
            delta("Оплата "),
            delta("30 дней"),
            delta(finish="stop"),
            event(
                {
                    "choices": [],
                    "usage": {
                        "prompt_tokens": 10,
                        "completion_tokens": 2,
                        "total_tokens": 12,
                    },
                }
            ),
            DONE,
        ]
    )

    def handler(request: httpx.Request) -> httpx.Response:
        return sse(body)

    async with client(handler) as chat:
        items = await collect(chat)

    assert "".join(item.text for item in items) == "Оплата 30 дней"
    assert items[-2].finish_reason == "stop"
    assert items[-1].text == ""
    assert items[-1].usage is not None
    assert items[-1].usage.total_tokens == 12


async def test_stream_request_asks_for_streaming_and_usage():
    seen: dict[str, Any] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen.update(json.loads(request.content))
        return sse(delta("ok") + delta(finish="stop") + DONE)

    tools = [{"type": "function", "function": {"name": "search", "parameters": {}}}]
    async with client(handler) as chat:
        await collect(chat, tools=tools, temperature=0.3, max_tokens=64)

    assert seen["stream"] is True
    assert seen["stream_options"] == {"include_usage": True}
    assert seen["tools"] == tools
    assert seen["max_tokens"] == 64
    assert seen["temperature"] == 0.3


async def test_done_stops_reading_and_ignores_trailing_bytes():
    def handler(request: httpx.Request) -> httpx.Response:
        return sse(delta("ответ") + delta(finish="stop") + DONE + b"data: not-json\n\n")

    async with client(handler) as chat:
        items = await collect(chat)

    assert "".join(item.text for item in items) == "ответ"


async def test_a_finish_reason_is_enough_without_done():
    def handler(request: httpx.Request) -> httpx.Response:
        return sse(delta("готово") + delta(finish="length"))

    async with client(handler) as chat:
        items = await collect(chat)

    assert "".join(item.text for item in items) == "готово"
    assert any(item.finish_reason == "length" for item in items)


async def test_done_is_enough_without_a_finish_reason():
    def handler(request: httpx.Request) -> httpx.Response:
        return sse(delta("готово") + DONE)

    async with client(handler) as chat:
        items = await collect(chat)

    assert "".join(item.text for item in items) == "готово"


class BrokenStream(httpx.AsyncByteStream):
    """A server that writes one delta and then drops the connection."""

    async def __aiter__(self) -> AsyncIterator[bytes]:
        yield delta("половина")
        raise httpx.ReadError("connection reset")

    async def aclose(self) -> None:
        return None


async def test_a_break_after_the_first_delta_is_llm_failed_and_not_retried():
    calls: list[int] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(1)
        return httpx.Response(200, stream=BrokenStream(), headers=SSE_HEADERS)

    seen: list[Any] = []

    async def drain() -> None:
        async for item in chat.complete_stream([{"role": "user", "content": "x"}]):
            seen.append(item)

    async with client(handler, retry_attempts=3) as chat:
        with pytest.raises(LlmFailed, match="stream failed"):
            await drain()

    assert [item.text for item in seen] == ["половина"]
    assert calls == [1], "a stream with visible text must never be replayed"


async def test_a_truncated_stream_is_llm_failed_instead_of_a_short_answer():
    def handler(request: httpx.Request) -> httpx.Response:
        return sse(delta("обрыв"))

    async with client(handler) as chat:
        with pytest.raises(LlmFailed, match="before the answer was complete"):
            await collect(chat)


async def test_a_broken_connection_before_the_first_delta_is_retried():
    calls: list[int] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(1)
        if len(calls) == 1:
            raise httpx.ConnectError("refused", request=request)
        return sse(delta("ok") + delta(finish="stop") + DONE)

    async with client(handler, retry_attempts=1) as chat:
        items = await collect(chat)

    assert "".join(item.text for item in items) == "ok"
    assert len(calls) == 2


async def test_a_retryable_status_before_the_first_delta_is_retried():
    calls: list[int] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(1)
        if len(calls) == 1:
            return httpx.Response(503, text="later")
        return sse(delta("ok") + delta(finish="stop") + DONE)

    async with client(handler, retry_attempts=1) as chat:
        items = await collect(chat)

    assert "".join(item.text for item in items) == "ok"
    assert len(calls) == 2


async def test_a_retryable_status_ends_as_llm_failed_after_the_budget():
    calls: list[int] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(1)
        return httpx.Response(429, text="slow down")

    async with client(handler, retry_attempts=1) as chat:
        with pytest.raises(LlmFailed, match="HTTP 429"):
            await collect(chat)

    assert len(calls) == 2


async def test_a_client_error_is_permanent():
    calls: list[int] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(1)
        return httpx.Response(404, text="not found")

    async with client(handler) as chat:
        with pytest.raises(PermanentError, match=r"HTTP 404 at http://test/v1/chat/completions"):
            await collect(chat)

    assert len(calls) == 1


async def test_context_overflow_is_typed_on_a_stream():
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            400, json={"error": {"message": "This model's maximum context length is 4096"}}
        )

    async with client(handler) as chat:
        with pytest.raises(ContextOverflow):
            await collect(chat)


async def test_malformed_chunk_is_llm_failed():
    def handler(request: httpx.Request) -> httpx.Response:
        return sse(b"data: {oops\n\n" + DONE)

    async with client(handler) as chat:
        with pytest.raises(LlmFailed, match="not JSON"):
            await collect(chat)


async def test_a_spent_deadline_never_opens_a_stream():
    calls: list[int] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(1)
        return sse(delta("ok") + DONE)

    async with client(handler) as chat:
        with pytest.raises(LlmFailed, match="deadline exhausted"):
            await collect(chat, deadline=0.0)

    assert calls == []


async def test_a_deadline_beyond_the_call_does_not_stop_it():
    import time

    def handler(request: httpx.Request) -> httpx.Response:
        return sse(delta("ok") + delta(finish="stop") + DONE)

    async with client(handler) as chat:
        items = await collect(chat, deadline=time.monotonic() + 30)

    assert "".join(item.text for item in items) == "ok"


async def test_accumulate_stream_rebuilds_the_reply_and_reports_each_fragment():
    """The fold is the only difference between a streamed and a blocking call."""
    body = b"".join(
        [
            delta("Оплата "),
            delta("30 дней"),
            delta(finish="stop"),
            event(
                {
                    "choices": [],
                    "usage": {"prompt_tokens": 7, "completion_tokens": 3, "total_tokens": 10},
                }
            ),
            DONE,
        ]
    )

    def handler(request: httpx.Request) -> httpx.Response:
        return sse(body)

    seen: list[str] = []
    async with client(handler) as chat:
        reply = await accumulate_stream(
            chat.complete_stream([{"role": "user", "content": "x"}]),
            seen.append,
        )

    assert reply.content == "Оплата 30 дней"
    assert reply.finish_reason == "stop"
    assert reply.usage is not None
    assert reply.usage.total_tokens == 10
    assert seen == ["Оплата ", "30 дней"]


async def test_streamed_reasoning_is_folded_apart_from_the_answer():
    """A thinking model streams its thoughts in the same deltas; the answer is `content`.

    The fold must keep both: a caller that shows only `content` gets the answer, and a
    caller that audits cost gets the thinking it paid for.
    """
    body = b"".join(
        [
            delta(reasoning="сначала посчитаю"),
            delta(reasoning="; потом проверю"),
            delta("Ответ: 42"),
            delta(finish="stop"),
            event({"choices": [], "usage": {"prompt_tokens": 5, "completion_tokens": 9}}),
            DONE,
        ]
    )

    def handler(request: httpx.Request) -> httpx.Response:
        return sse(body)

    async with client(handler) as chat:
        items = await collect(chat)

    assert "".join(item.text for item in items) == "Ответ: 42"
    assert "".join(item.reasoning for item in items) == "сначала посчитаю; потом проверю"
