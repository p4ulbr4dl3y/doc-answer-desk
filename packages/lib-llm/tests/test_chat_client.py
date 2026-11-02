"""Transport tests: one place owns the retry table and the error types. No network."""

from __future__ import annotations

import json
from typing import Any

import httpx
import pytest
from ocrrag_core import ContextOverflow, LlmFailed, PermanentError
from ocrrag_lib_llm import ChatClient, chat_path_for


def reply(content: str = "ok", **extra: Any) -> dict[str, Any]:
    message: dict[str, Any] = {"role": "assistant", "content": content, **extra}
    return {"choices": [{"message": message, "finish_reason": "stop"}]}


def client(handler, **kwargs: Any) -> ChatClient:
    settings: dict[str, Any] = {
        "model": "test-model",
        "base_url": "http://test",
        "retry_backoff_s": 0.0,
        "transport": httpx.MockTransport(handler),
    }
    settings.update(kwargs)
    return ChatClient(**settings)


async def test_complete_returns_content_and_finish_reason():
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json=reply("ответ"))

    async with client(handler) as chat:
        result = await chat.complete([{"role": "user", "content": "вопрос"}])

    assert result.content == "ответ"
    assert result.finish_reason == "stop"
    assert result.tool_calls == ()


async def test_null_content_becomes_empty_string():
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json=reply(None))

    async with client(handler) as chat:
        result = await chat.complete([{"role": "user", "content": "x"}])

    assert result.content == ""


async def test_request_body_carries_model_temperature_and_tools():
    seen: dict[str, Any] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen.update(json.loads(request.content))
        return httpx.Response(200, json=reply())

    tools = [{"type": "function", "function": {"name": "search", "parameters": {}}}]
    async with client(handler) as chat:
        await chat.complete(
            [{"role": "user", "content": "x"}],
            tools=tools,
            temperature=0.2,
            max_tokens=64,
        )

    assert seen["model"] == "test-model"
    assert seen["temperature"] == 0.2
    assert seen["max_tokens"] == 64
    assert seen["tools"] == tools


async def test_no_tools_key_when_none_offered():
    seen: dict[str, Any] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen.update(json.loads(request.content))
        return httpx.Response(200, json=reply())

    async with client(handler) as chat:
        await chat.complete([{"role": "user", "content": "x"}], tools=[])

    assert "tools" not in seen
    assert "max_tokens" not in seen


async def test_tool_calls_are_parsed_and_dict_arguments_are_stringified():
    raw = {
        "id": "c1",
        "type": "function",
        "function": {"name": "search", "arguments": {"query": "штраф"}},
    }

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json=reply(None, tool_calls=[raw]))

    async with client(handler) as chat:
        result = await chat.complete([{"role": "user", "content": "x"}])

    assert len(result.tool_calls) == 1
    call = result.tool_calls[0]
    assert (call.id, call.name) == ("c1", "search")
    assert json.loads(call.arguments) == {"query": "штраф"}


async def test_tool_call_without_id_gets_a_stable_fallback():
    raw = {"type": "function", "function": {"name": "search", "arguments": "{}"}}

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json=reply(None, tool_calls=[raw]))

    async with client(handler) as chat:
        result = await chat.complete([{"role": "user", "content": "x"}])

    assert result.tool_calls[0].id == "call_0"


@pytest.mark.parametrize("status", [500, 502, 503, 408, 425, 429])
async def test_retryable_statuses_end_as_llm_failed_after_the_retry_budget(status: int):
    calls: list[int] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(status)
        return httpx.Response(status, text="boom")

    async with client(handler, retry_attempts=1) as chat:
        with pytest.raises(LlmFailed, match=f"HTTP {status}"):
            await chat.complete([{"role": "user", "content": "x"}])

    assert len(calls) == 2, "retry_attempts=1 means one retry after the first attempt"


async def test_retry_stops_at_the_first_success():
    calls: list[int] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(1)
        if len(calls) == 1:
            return httpx.Response(503, text="later")
        return httpx.Response(200, json=reply("ok"))

    async with client(handler) as chat:
        result = await chat.complete([{"role": "user", "content": "x"}])

    assert result.content == "ok"
    assert len(calls) == 2


async def test_permanent_status_is_not_retried_and_names_the_url():
    calls: list[int] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(1)
        return httpx.Response(404, text="not found")

    async with client(handler) as chat:
        with pytest.raises(
            PermanentError, match=r"HTTP 404 at http://test/v1/chat/completions: not found"
        ):
            await chat.complete([{"role": "user", "content": "x"}])

    assert len(calls) == 1


async def test_transport_error_is_llm_failed():
    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("refused", request=request)

    async with client(handler, retry_attempts=0) as chat:
        with pytest.raises(LlmFailed, match="transport error"):
            await chat.complete([{"role": "user", "content": "x"}])


@pytest.mark.parametrize(
    "body",
    [
        {"choices": []},
        {"choices": [{"finish_reason": "stop"}]},
        {"choices": [{"message": {"content": 42}}]},
        {"choices": [{"message": {"content": "x", "tool_calls": "nope"}}]},
        {"choices": [{"message": {"content": "x", "tool_calls": [{"function": {}}]}}]},
    ],
)
async def test_malformed_bodies_are_permanent(body: dict[str, Any]):
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json=body)

    async with client(handler) as chat:
        with pytest.raises(PermanentError):
            await chat.complete([{"role": "user", "content": "x"}])


async def test_non_json_body_is_permanent():
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, text="<html>")

    async with client(handler) as chat:
        with pytest.raises(PermanentError, match="not JSON"):
            await chat.complete([{"role": "user", "content": "x"}])


async def test_api_key_and_explicit_headers():
    seen: dict[str, str] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen["auth"] = request.headers["authorization"]
        seen["extra"] = request.headers["x-test"]
        return httpx.Response(200, json=reply())

    async with client(handler, api_key="secret", headers={"X-Test": "1"}) as chat:
        await chat.complete([{"role": "user", "content": "x"}])

    assert seen == {"auth": "Bearer secret", "extra": "1"}


async def test_extra_body_reaches_the_request_and_loses_to_mandatory_fields():
    seen: dict[str, Any] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen.update(json.loads(request.content))
        return httpx.Response(200, json=reply())

    extra = {"thinking": {"type": "disabled"}, "model": "hijacked", "messages": []}
    async with client(handler, extra_body=extra) as chat:
        await chat.complete([{"role": "user", "content": "x"}])

    assert seen["thinking"] == {"type": "disabled"}
    assert seen["model"] == "test-model"
    assert seen["messages"] == [{"role": "user", "content": "x"}]


async def test_no_extra_keys_without_extra_body():
    seen: dict[str, Any] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen.update(json.loads(request.content))
        return httpx.Response(200, json=reply())

    async with client(handler) as chat:
        await chat.complete([{"role": "user", "content": "x"}])

    assert set(seen) == {"model", "messages", "temperature"}


async def test_explicit_authorization_overrides_api_key():
    seen: dict[str, str] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen["auth"] = request.headers["authorization"]
        return httpx.Response(200, json=reply())

    async with client(
        handler, api_key="ignored", headers={"Authorization": "Bearer explicit"}
    ) as c:
        await c.complete([{"role": "user", "content": "x"}])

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
        return httpx.Response(200, json=reply())

    async with client(handler, base_url=base_url) as chat:
        await chat.complete([{"role": "user", "content": "x"}])

    assert seen["path"] == path


def test_chat_path_ignores_query_and_trailing_slash():
    assert chat_path_for("http://test/v1/?x=1") == "/chat/completions"
    assert chat_path_for("http://test/openai") == "/v1/chat/completions"


async def test_usage_is_reported_when_the_server_sends_it():
    body = {
        **reply("ok"),
        "usage": {"prompt_tokens": 120, "completion_tokens": 8, "total_tokens": 128},
    }

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json=body)

    async with client(handler) as chat:
        result = await chat.complete([{"role": "user", "content": "x"}])

    assert result.usage is not None
    assert (result.usage.prompt_tokens, result.usage.completion_tokens) == (120, 8)
    assert result.usage.total_tokens == 128


async def test_usage_is_absent_when_the_server_does_not_report_it():
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json=reply("ok"))

    async with client(handler) as chat:
        result = await chat.complete([{"role": "user", "content": "x"}])

    assert result.usage is None


async def test_malformed_usage_does_not_break_the_reply():
    body = {**reply("ok"), "usage": {"prompt_tokens": "many", "completion_tokens": True}}

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json=body)

    async with client(handler) as chat:
        result = await chat.complete([{"role": "user", "content": "x"}])

    assert result.content == "ok"
    assert result.usage is None


@pytest.mark.parametrize(
    "message",
    [
        "the request exceeds the available context size",
        "This model's maximum context length is 32768 tokens",
        "n_prompt_tokens > n_ctx",
    ],
)
async def test_context_overflow_is_typed_and_not_retried(message: str):
    calls: list[int] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(1)
        return httpx.Response(400, json={"error": {"message": message}})

    async with client(handler) as chat:
        with pytest.raises(ContextOverflow):
            await chat.complete([{"role": "user", "content": "x"}])

    assert len(calls) == 1


async def test_generic_400_stays_permanent():
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(400, text="bad request")

    async with client(handler) as chat:
        with pytest.raises(PermanentError) as caught:
            await chat.complete([{"role": "user", "content": "x"}])

    assert not isinstance(caught.value, ContextOverflow)


async def test_time_budget_stops_retries_instead_of_sleeping():
    calls: list[int] = []

    def handler(request: httpx.Request) -> httpx.Response:
        calls.append(1)
        raise httpx.ReadTimeout("slow", request=request)

    async with client(handler, retry_attempts=5, retry_backoff_s=10.0) as chat:
        with pytest.raises(LlmFailed):
            await chat.complete([{"role": "user", "content": "x"}], timeout_s=0.001)

    assert len(calls) == 1, "a 10s backoff cannot fit a 1ms budget"


async def test_reasoning_is_kept_out_of_content():
    """Thinking must be reachable for a log and invisible to a caller that reads text.

    DeepSeek-compatible servers put it in `reasoning_content`, gateways in `reasoning`;
    both are the same fact and neither may leak into `content`.
    """

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json=reply("ответ", reasoning_content="думал так"))

    async with client(handler) as chat:
        result = await chat.complete([{"role": "user", "content": "x"}])

    assert result.content == "ответ"
    assert result.reasoning == "думал так"


async def test_reasoning_falls_back_to_the_gateway_field_name():
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json=reply("ответ", reasoning="размышление"))

    async with client(handler) as chat:
        result = await chat.complete([{"role": "user", "content": "x"}])

    assert (result.content, result.reasoning) == ("ответ", "размышление")


@pytest.mark.parametrize("thinking", [None, 42, ["x"]])
async def test_non_string_reasoning_is_ignored(thinking: Any):
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json=reply("ответ", reasoning_content=thinking))

    async with client(handler) as chat:
        result = await chat.complete([{"role": "user", "content": "x"}])

    assert (result.content, result.reasoning) == ("ответ", "")


async def test_usage_keeps_cache_reasoning_and_money():
    """A bill cannot be audited from three counters: cache and thinking are the two ways
    a request gets quietly expensive, and the provider names its own price."""

    body = {
        **reply("ok"),
        "usage": {
            "prompt_tokens": 8015,
            "completion_tokens": 120,
            "total_tokens": 8135,
            "prompt_tokens_details": {"cached_tokens": 7936},
            "completion_tokens_details": {"reasoning_tokens": 100},
            "cost": 0,
            "opencode": {"billing_source": "go", "list_cost": 0.00042},
        },
    }

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json=body)

    async with client(handler) as chat:
        result = await chat.complete([{"role": "user", "content": "x"}])

    assert result.usage is not None
    assert result.usage.cached_tokens == 7936
    assert result.usage.reasoning_tokens == 100
    assert result.usage.cost_usd == 0.0
    assert result.usage.list_cost_usd == pytest.approx(0.00042)


async def test_usage_without_price_reports_no_money():
    body = {**reply("ok"), "usage": {"prompt_tokens": 10, "completion_tokens": 2}}

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json=body)

    async with client(handler) as chat:
        result = await chat.complete([{"role": "user", "content": "x"}])

    assert result.usage is not None
    assert (result.usage.cost_usd, result.usage.list_cost_usd) == (None, None)
    assert (result.usage.cached_tokens, result.usage.reasoning_tokens) == (0, 0)
