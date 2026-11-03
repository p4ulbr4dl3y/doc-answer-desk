"""Provider plumbing: request headers, chat path and error text. No network."""

from __future__ import annotations

import json
from typing import Any

import httpx
import pytest
from ocrrag_core import AnswerOptions, Hit, PermanentError, PluginDeps
from ocrrag_lib_llm import chat_path_for
from ocrrag_plugin_answerer_agent import AgentAnswerer, AgentSettings
from pydantic import ValidationError


def final_reply(content: str = "ok") -> dict[str, Any]:
    return {
        "choices": [{"message": {"role": "assistant", "content": content}, "finish_reason": "stop"}]
    }


async def empty_search(query, k=None, flt=None) -> list[Hit]:
    return []


async def run(handler, settings: AgentSettings) -> str:
    plugin = AgentAnswerer(transport=httpx.MockTransport(handler))
    await plugin.setup(settings, PluginDeps(search=empty_search))
    try:
        answer = await plugin.answer(
            "вопрос", [], AnswerOptions(max_citations=5, auto_citations=False)
        )
    finally:
        await plugin.aclose()
    return answer.text


async def test_settings_headers_reach_the_request():
    seen: dict[str, str | None] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen["header"] = request.headers.get("x-opencode-session")
        seen["path"] = request.url.path
        return httpx.Response(200, json=final_reply())

    text = await run(
        handler,
        AgentSettings(base_url="http://test", headers={"x-opencode-session": "s1"}),
    )

    assert text == "ok"
    assert seen == {"header": "s1", "path": "/v1/chat/completions"}


async def test_extra_body_reaches_the_request():
    seen: dict[str, Any] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen.update(json.loads(request.content))
        return httpx.Response(200, json=final_reply())

    text = await run(
        handler,
        AgentSettings(base_url="http://test", extra_body={"thinking": {"type": "disabled"}}),
    )

    assert text == "ok"
    assert seen["thinking"] == {"type": "disabled"}
    assert seen["model"] == "Qwen2.5-7B-Instruct"


async def test_explicit_authorization_overrides_api_key():
    seen: dict[str, str] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen["auth"] = request.headers["authorization"]
        return httpx.Response(200, json=final_reply())

    await run(
        handler,
        AgentSettings(
            base_url="http://test",
            api_key="from-settings",
            headers={"Authorization": "Bearer explicit"},
        ),
    )

    assert seen["auth"] == "Bearer explicit"


@pytest.mark.parametrize(
    ("base_url", "path"),
    [
        ("http://test", "/v1/chat/completions"),
        ("http://test/", "/v1/chat/completions"),
        ("http://test/v1", "/v1/chat/completions"),
        ("http://test/v1/", "/v1/chat/completions"),
        ("https://gateway.example/openai/v1", "/openai/v1/chat/completions"),
        ("https://opencode.ai/inference/go/openai", "/inference/go/openai/v1/chat/completions"),
    ],
)
async def test_base_url_never_doubles_v1(base_url: str, path: str):
    seen: dict[str, str] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen["path"] = request.url.path
        return httpx.Response(200, json=final_reply())

    await run(handler, AgentSettings(base_url=base_url))

    assert seen["path"] == path


def test_chat_path_ignores_query_and_trailing_slash():
    assert chat_path_for("http://test/v1/?x=1") == "/chat/completions"
    assert chat_path_for("http://test/openai") == "/v1/chat/completions"


async def test_http_error_names_the_request_url():
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(404, text="not found")

    with pytest.raises(
        PermanentError, match=r"HTTP 404 at http://test/v1/chat/completions: not found"
    ):
        await run(handler, AgentSettings(base_url="http://test"))


@pytest.mark.parametrize(
    "headers",
    [{"X-Test": "a\nb"}, {"X-Test": "a\rb"}, {"X\nBad": "value"}],
)
def test_header_line_breaks_are_rejected(headers: dict[str, str]):
    with pytest.raises(ValidationError, match="must not contain line breaks"):
        AgentSettings(base_url="http://test", headers=headers)
