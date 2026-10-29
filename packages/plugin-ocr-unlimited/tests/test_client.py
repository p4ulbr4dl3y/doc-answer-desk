"""Transport behaviour of the HTTP client, driven by `httpx.MockTransport` (no socket)."""

from __future__ import annotations

import json

import httpx
import pytest
from ocrrag_core import OcrFailed, TransientError
from ocrrag_plugin_ocr_unlimited import LlamaServerClient
from ocrrag_plugin_ocr_unlimited.client import PROMPT_TAIL

IMAGES = [b"\x89PNG-page-1", b"\x89PNG-page-2"]


def _client(handler) -> LlamaServerClient:
    return LlamaServerClient("http://ocr.test", transport=httpx.MockTransport(handler))


def _reply(content: object, *, finish_reason: str = "stop") -> httpx.Response:
    return httpx.Response(
        200,
        json={"choices": [{"message": {"content": content}, "finish_reason": finish_reason}]},
    )


async def test_successful_parse() -> None:
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return _reply("<PAGE>ok", finish_reason="stop")

    client = _client(handler)
    result = await client.parse(IMAGES, gundam=True, max_tokens=1234)
    await client.aclose()

    assert result.text == "<PAGE>ok"
    assert result.finish_reason == "stop"
    payload = json.loads(seen[0].content)
    assert payload["max_tokens"] == 1234
    assert payload["temperature"] == 0
    assert payload["top_k"] == 1
    # Reusing the KV prefix makes the decoder continue the previous page.
    assert payload["cache_prompt"] is False
    assert payload["no_repeat_ngram_size"] == 24
    assert payload["no_repeat_ngram_window"] == 1024
    content = payload["messages"][0]["content"]
    assert [part["type"] for part in content] == [
        "text",
        "image_url",
        "text",
        "image_url",
        "text",
    ]
    assert content[0]["text"] == "<PAGE>"
    assert content[-1]["text"] == PROMPT_TAIL


@pytest.mark.parametrize("status", [500, 502, 503, 429])
async def test_retryable_statuses(status: int) -> None:
    client = _client(lambda request: httpx.Response(status, text="busy"))

    with pytest.raises(TransientError, match=str(status)):
        await client.parse(IMAGES, gundam=False, max_tokens=10)


@pytest.mark.parametrize("status", [400, 401, 404, 413])
async def test_permanent_statuses(status: int) -> None:
    client = _client(lambda request: httpx.Response(status, text="nope"))

    with pytest.raises(OcrFailed, match=str(status)):
        await client.parse(IMAGES, gundam=False, max_tokens=10)


async def test_connection_error_is_transient() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("connection refused", request=request)

    client = _client(handler)

    with pytest.raises(TransientError, match="unreachable"):
        await client.parse(IMAGES, gundam=False, max_tokens=10)


async def test_timeout_is_transient() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ReadTimeout("too slow", request=request)

    client = LlamaServerClient(
        "http://ocr.test", timeout_s=7, transport=httpx.MockTransport(handler)
    )

    with pytest.raises(TransientError, match="7"):
        await client.parse(IMAGES, gundam=False, max_tokens=10)


@pytest.mark.parametrize(
    "body",
    [
        pytest.param(b"not json", id="html-error-page"),
        pytest.param(b"{}", id="no-choices"),
        pytest.param(b'{"choices": []}', id="empty-choices"),
        pytest.param(b'{"choices": [{"message": {}}]}', id="no-content"),
        pytest.param(b'{"choices": [{"message": {"content": null}}]}', id="null-content"),
        pytest.param(b'{"choices": [{"message": {"content": ["a"]}}]}', id="list-content"),
    ],
)
async def test_broken_payload_is_permanent(body: bytes) -> None:
    client = _client(lambda request: httpx.Response(200, content=body))

    with pytest.raises(OcrFailed):
        await client.parse(IMAGES, gundam=False, max_tokens=10)


async def test_missing_finish_reason_is_reported_not_guessed() -> None:
    client = _client(
        lambda request: httpx.Response(200, json={"choices": [{"message": {"content": "x"}}]})
    )

    result = await client.parse(IMAGES, gundam=False, max_tokens=10)

    assert result.text == "x"
    assert result.finish_reason == "unknown"
