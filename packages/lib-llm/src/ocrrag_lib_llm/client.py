"""One chat client for every OpenAI-compatible endpoint.

The agent loop and ingest-time contextualisation talk to the same server with the same
retry rules; only the prompts differ. Transport and error mapping live here, so a plugin
never re-implements HTTP and never invents its own status-to-exception table.

Error policy: transport failures, 5xx and 408/425/429 are `LlmFailed` - retried here up to
`retry_attempts` times and again by the core if the stage allows transient retries. A 4xx,
a malformed body or a choice without a message is `PermanentError`: a second attempt
cannot fix it.

A stream may use that retry budget only until its first delta. Once a caller has seen part
of an answer, repeating the request would show a second beginning; a broken connection is
then `LlmFailed` and the caller reports the answer as incomplete instead of silently
accepting it.
"""

from __future__ import annotations

import json
import time
from collections.abc import AsyncIterator, Callable, Mapping, Sequence
from dataclasses import dataclass
from typing import Any, Self
from urllib.parse import urlsplit

import anyio
import httpx
from ocrrag_core.errors import ContextOverflow, LlmFailed, PermanentError

CHAT_PATH = "/v1/chat/completions"
RETRYABLE_STATUS: frozenset[int] = frozenset({408, 425, 429})
# Servers spell the same condition differently: OpenAI, llama.cpp, vLLM, gateways.
CONTEXT_OVERFLOW_MARKERS: tuple[str, ...] = (
    "context_length_exceeded",
    "context length",
    "available context size",
    "maximum context",
    "too many tokens",
    "prompt is too long",
    "tokens to keep",
    "n_prompt_tokens",
)


@dataclass(frozen=True)
class Usage:
    """Billed tokens for one request. Absent when the server does not report them.

    Beyond the three OpenAI counters, servers disclose money and cache behaviour in their
    own shapes, and a caller that drops them cannot audit a bill: `opencode` returns
    `cost` (0 when a subscription pays) next to `opencode.list_cost` (what it would cost)
    and `opencode.allowance`. `cached_tokens` and `reasoning_tokens` are kept because they
    are the two ways a request gets quietly expensive - a cache miss pays full price for
    every fragment, and a reasoning model bills its thinking as output.
    """

    prompt_tokens: int = 0
    completion_tokens: int = 0
    total_tokens: int = 0
    cached_tokens: int = 0
    reasoning_tokens: int = 0
    # `None` when the server names no price at all; `0.0` when it says the call was free.
    cost_usd: float | None = None
    # What the call would have cost without the subscription: the number a budget needs.
    list_cost_usd: float | None = None


@dataclass(frozen=True)
class ToolCall:
    """One function call requested by the model."""

    id: str
    name: str
    arguments: str


@dataclass(frozen=True)
class Reply:
    """A parsed `choices[0]`: text, requested tools and why generation stopped."""

    content: str
    tool_calls: tuple[ToolCall, ...] = ()
    finish_reason: str = ""
    usage: Usage | None = None
    # The model's thinking, when the server exposes it (`reasoning_content` or
    # `reasoning`). Never merged into `content`: a caller that wants to show thinking
    # must opt in, and a caller that only reads `content` must not see it.
    reasoning: str = ""


@dataclass(frozen=True)
class Delta:
    """One piece of a streamed reply.

    `text` is only the new fragment, never the accumulated answer: the caller appends.
    `finish_reason` marks the model's last token and `usage` arrives in the server's
    final chunk (sometimes a chunk of its own), so both may be empty on intermediate
    deltas.
    """

    text: str = ""
    finish_reason: str = ""
    usage: Usage | None = None
    # Streamed thinking arrives as its own delta field, interleaved with `text`.
    reasoning: str = ""


async def accumulate_stream(
    deltas: AsyncIterator[Delta],
    on_text: Callable[[str], None] | None = None,
) -> Reply:
    """Fold a stream into the `Reply` a blocking call would have returned.

    `on_text` sees each fragment exactly once, before the reply exists: a live screen
    appends it, while retries and error mapping stay inside `complete_stream`.
    """
    parts: list[str] = []
    thoughts: list[str] = []
    finish_reason = ""
    usage: Usage | None = None
    async for delta in deltas:
        if delta.text:
            parts.append(delta.text)
            if on_text is not None:
                on_text(delta.text)
        if delta.reasoning:
            thoughts.append(delta.reasoning)
        if delta.finish_reason:
            finish_reason = delta.finish_reason
        if delta.usage is not None:
            usage = delta.usage
    return Reply(
        content="".join(parts),
        finish_reason=finish_reason,
        usage=usage,
        reasoning="".join(thoughts),
    )


def chat_path_for(base_url: str) -> str:
    """Path to chat completions, tolerating `base_url` with or without a trailing `/v1`."""
    path = urlsplit(base_url).path.rstrip("/")
    return "/chat/completions" if path.endswith("/v1") else CHAT_PATH


class ChatClient:
    """Async chat client bound to one `base_url`, one model and one retry policy."""

    def __init__(
        self,
        base_url: str,
        *,
        model: str,
        api_key: str = "",
        headers: Mapping[str, str] | None = None,
        extra_body: Mapping[str, Any] | None = None,
        timeout_s: float = 120.0,
        retry_attempts: int = 2,
        retry_backoff_s: float = 0.5,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        merged: dict[str, str] = {"Content-Type": "application/json"}
        if api_key:
            merged["Authorization"] = f"Bearer {api_key}"
        merged.update(headers or {})
        self._model = model
        # Provider-specific switches the OpenAI schema has no field for (`thinking`,
        # `reasoning_effort`, vendor flags). Mandatory fields overwrite them, so a caller
        # cannot smuggle a different model or a broken message list through this dict.
        self._extra_body = dict(extra_body or {})
        self._chat_path = chat_path_for(base_url)
        self._retry_attempts = retry_attempts
        self._retry_backoff_s = retry_backoff_s
        # `transport` is the test seam: httpx.MockTransport in unit tests, None in production.
        self._client = httpx.AsyncClient(
            base_url=base_url,
            timeout=timeout_s,
            headers=merged,
            transport=transport,
        )

    async def complete(
        self,
        messages: Sequence[Mapping[str, Any]],
        *,
        tools: Sequence[Mapping[str, Any]] | None = None,
        temperature: float = 0.0,
        max_tokens: int | None = None,
        timeout_s: float | None = None,
    ) -> Reply:
        """One chat round. `tools` is offered only when non-empty.

        `timeout_s` bounds the whole call, retries and backoff included: a caller with a
        turn budget must not have its retries outlive the budget.
        """
        body = self._body(messages, tools=tools, temperature=temperature, max_tokens=max_tokens)
        return self._reply(await self._post(body, timeout_s=timeout_s))

    async def complete_stream(
        self,
        messages: Sequence[Mapping[str, Any]],
        *,
        tools: Sequence[Mapping[str, Any]] | None = None,
        temperature: float = 0.0,
        max_tokens: int | None = None,
        deadline: float | None = None,
    ) -> AsyncIterator[Delta]:
        """Yield a reply as it is written, chunk by chunk.

        `deadline` is an absolute `time.monotonic()` value, shared with the rest of a
        turn: the agent's loop already runs against one budget, and a stream must not
        outlive it. Retries and backoff are allowed only before the first delta; after
        that a broken connection raises `LlmFailed`.

        Tool calls are not streamed: the agent loop needs a complete call before it can
        run the tool, so this path carries the final text only.
        """
        body = self._body(messages, tools=tools, temperature=temperature, max_tokens=max_tokens)
        body["stream"] = True
        # OpenAI only reports billed tokens for a stream when asked; servers that stream
        # usage by default (llama.cpp, vLLM) accept the flag or ignore it.
        body.setdefault("stream_options", {"include_usage": True})

        attempt = 0
        while True:
            attempt += 1
            remaining = _remaining(deadline)
            if remaining is not None and remaining <= 0:
                raise LlmFailed("chat deadline exhausted before the stream")

            yielded = False
            retry = False
            try:
                stream = (
                    self._client.stream("POST", self._chat_path, json=body)
                    if remaining is None
                    else self._client.stream(
                        "POST",
                        self._chat_path,
                        json=body,
                        timeout=max(remaining, 0.001),
                    )
                )
                async with stream as response:
                    status = response.status_code
                    if status >= 500 or status in RETRYABLE_STATUS:
                        await response.aread()
                        if attempt > self._retry_attempts:
                            raise LlmFailed(
                                f"chat HTTP {status} at {_where(response)}: {_snippet(response)}"
                            )
                        retry = True
                    elif status >= 400:
                        await response.aread()
                        reason = f"chat HTTP {status} at {_where(response)}: {_snippet(response)}"
                        if _is_context_overflow(response):
                            raise ContextOverflow(reason)
                        raise PermanentError(reason)
                    else:
                        async for delta in _stream_deltas(response, deadline):
                            yielded = True
                            yield delta
                        return
            except httpx.TransportError as exc:
                if not yielded and attempt <= self._retry_attempts:
                    await self._backoff(attempt, deadline)
                    continue
                raise LlmFailed(f"chat stream failed: {exc}") from exc
            except httpx.HTTPError as exc:
                raise PermanentError(f"chat request failed: {exc}") from exc

            if retry:
                await self._backoff(attempt, deadline)

    async def aclose(self) -> None:
        await self._client.aclose()

    async def __aenter__(self) -> Self:
        return self

    async def __aexit__(self, *exc_info: object) -> None:
        await self.aclose()

    # --- internals ---------------------------------------------------------

    def _body(
        self,
        messages: Sequence[Mapping[str, Any]],
        *,
        tools: Sequence[Mapping[str, Any]] | None,
        temperature: float,
        max_tokens: int | None,
    ) -> dict[str, Any]:
        """A request body where provider extras lose to the fields we own."""
        body: dict[str, Any] = {
            **self._extra_body,
            "model": self._model,
            "messages": [dict(message) for message in messages],
            "temperature": temperature,
        }
        if max_tokens is not None:
            body["max_tokens"] = max_tokens
        if tools:
            body["tools"] = [dict(tool) for tool in tools]
        return body

    async def _post(
        self, body: Mapping[str, Any], *, timeout_s: float | None = None
    ) -> dict[str, Any]:
        deadline = None if timeout_s is None else time.monotonic() + timeout_s
        attempt = 0
        while True:
            attempt += 1
            remaining = _remaining(deadline)
            if remaining is not None and remaining <= 0:
                raise LlmFailed("chat deadline exhausted before the request")
            try:
                if remaining is None:
                    response = await self._client.post(self._chat_path, json=body)
                else:
                    response = await self._client.post(
                        self._chat_path, json=body, timeout=max(remaining, 0.001)
                    )
            except httpx.TransportError as exc:
                if attempt > self._retry_attempts:
                    raise LlmFailed(f"chat transport error: {exc}") from exc
                await self._backoff(attempt, deadline)
                continue
            except httpx.HTTPError as exc:
                raise PermanentError(f"chat request failed: {exc}") from exc

            status = response.status_code
            if status >= 500 or status in RETRYABLE_STATUS:
                if attempt > self._retry_attempts:
                    raise LlmFailed(
                        f"chat HTTP {status} at {_where(response)}: {_snippet(response)}"
                    )
                await self._backoff(attempt, deadline)
                continue
            if status >= 400:
                reason = f"chat HTTP {status} at {_where(response)}: {_snippet(response)}"
                if _is_context_overflow(response):
                    raise ContextOverflow(reason)
                raise PermanentError(reason)
            return _payload(response)

    async def _backoff(self, attempt: int, deadline: float | None = None) -> None:
        delay = self._retry_backoff_s * 2 ** (attempt - 1)
        remaining = _remaining(deadline)
        if remaining is not None:
            if remaining <= 0:
                raise LlmFailed("chat deadline exhausted while backing off")
            delay = min(delay, remaining)
        if delay > 0:
            await anyio.sleep(delay)

    def _reply(self, payload: Mapping[str, Any]) -> Reply:
        choices = payload.get("choices")
        if not isinstance(choices, list) or not choices:
            raise PermanentError("chat body has no choices")
        first = choices[0]
        if not isinstance(first, dict) or not isinstance(first.get("message"), dict):
            raise PermanentError("chat choice has no message")
        message = first["message"]

        content = message.get("content")
        if content is None:
            content = ""
        if not isinstance(content, str):
            raise PermanentError("message content is not a string")

        finish = first.get("finish_reason")
        return Reply(
            content=content,
            tool_calls=_tool_calls(message),
            finish_reason=finish if isinstance(finish, str) else "",
            usage=_usage(payload.get("usage")),
            reasoning=_reasoning(message),
        )


def _remaining(deadline: float | None) -> float | None:
    return None if deadline is None else deadline - time.monotonic()


async def _sse_events(response: httpx.Response) -> AsyncIterator[str]:
    """The `data` payload of each server-sent event, joined per the SSE spec."""
    data: list[str] = []
    async for line in response.aiter_lines():
        if line == "":
            if data:
                yield "\n".join(data)
                data.clear()
            continue
        if line.startswith(":"):
            continue
        field, _, value = line.partition(":")
        if field != "data":
            continue
        data.append(value[1:] if value.startswith(" ") else value)
    if data:
        yield "\n".join(data)


async def _stream_deltas(response: httpx.Response, deadline: float | None) -> AsyncIterator[Delta]:
    """Parse one OpenAI-compatible stream.

    A chunk is skipped when it carries neither text nor metadata: servers open with a
    role-only delta and some close with an empty one. The stream succeeds only after
    `[DONE]` or a `finish_reason`; a clean socket close before either is a truncated
    answer, not a short one.
    """
    done = False
    finished = False
    async for event in _sse_events(response):
        remaining = _remaining(deadline)
        if remaining is not None and remaining <= 0:
            raise LlmFailed("chat stream exceeded the deadline")
        if event == "[DONE]":
            done = True
            break

        try:
            payload = json.loads(event)
        except ValueError as exc:
            raise LlmFailed("chat stream chunk is not JSON") from exc
        if not isinstance(payload, dict):
            raise LlmFailed("chat stream chunk is not an object")

        usage = _usage(payload.get("usage"))
        choices = payload.get("choices")
        if choices is None:
            choices = []
        if not isinstance(choices, list):
            raise LlmFailed("chat stream chunk has no choices")
        if not choices:
            # OpenAI's `include_usage` chunk has an empty `choices` list.
            if usage is not None:
                yield Delta(usage=usage)
            continue

        first = choices[0]
        if not isinstance(first, dict):
            raise LlmFailed("chat stream choice is not an object")
        delta = first.get("delta")
        if delta is None:
            delta = {}
        if not isinstance(delta, dict):
            raise LlmFailed("chat stream delta is not an object")

        content = delta.get("content")
        if content is None:
            content = ""
        if not isinstance(content, str):
            raise LlmFailed("chat stream delta content is not a string")

        thinking = delta.get("reasoning_content", delta.get("reasoning"))
        reasoning = thinking if isinstance(thinking, str) else ""

        finish = first.get("finish_reason")
        finish_reason = finish if isinstance(finish, str) else ""
        if finish_reason:
            finished = True
        if content or reasoning or finish_reason or usage is not None:
            yield Delta(text=content, finish_reason=finish_reason, usage=usage, reasoning=reasoning)

    if not done and not finished:
        raise LlmFailed("chat stream ended before the answer was complete")


def _count(value: object) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        return 0
    return value


def _money(value: object) -> float | None:
    """A price, or `None` when the server reports none. `0` is a real answer: free."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    if value < 0:
        return None
    return float(value)


def _detail(raw: object, key: str, field: str) -> int:
    """`prompt_tokens_details.cached_tokens` and friends; absent or odd values count as 0."""
    if not isinstance(raw, dict):
        return 0
    details = raw.get(key)
    if not isinstance(details, dict):
        return 0
    return _count(details.get(field))


def _reasoning(message: Mapping[str, Any]) -> str:
    """The thinking, under either of the two field names providers use.

    vLLM, llama.cpp and DeepSeek put it in `reasoning_content`; OpenRouter-style gateways
    in `reasoning`. A server may send both or neither, so the first non-empty string wins
    and a non-string is ignored instead of failing the answer.
    """
    for key in ("reasoning_content", "reasoning"):
        value = message.get(key)
        if isinstance(value, str) and value:
            return value
    return ""


def _usage(raw: object) -> Usage | None:
    """Servers report usage differently; a malformed value must not break the answer."""
    if not isinstance(raw, dict):
        return None
    prompt = _count(raw.get("prompt_tokens"))
    completion = _count(raw.get("completion_tokens"))
    total = _count(raw.get("total_tokens")) or prompt + completion
    if prompt == 0 and completion == 0:
        return None
    billing = raw.get("opencode")
    billing = billing if isinstance(billing, dict) else {}
    return Usage(
        prompt_tokens=prompt,
        completion_tokens=completion,
        total_tokens=total,
        cached_tokens=_detail(raw, "prompt_tokens_details", "cached_tokens"),
        reasoning_tokens=_detail(raw, "completion_tokens_details", "reasoning_tokens"),
        cost_usd=_money(raw.get("cost")),
        list_cost_usd=_money(billing.get("list_cost")) or _money(raw.get("cost")),
    )


def _is_context_overflow(response: httpx.Response) -> bool:
    if response.status_code not in (400, 413, 422):
        return False
    body = response.text.lower()
    return any(marker in body for marker in CONTEXT_OVERFLOW_MARKERS)


def _payload(response: httpx.Response) -> dict[str, Any]:
    try:
        payload = response.json()
    except ValueError as exc:
        raise PermanentError("chat body is not JSON") from exc
    if not isinstance(payload, dict):
        raise PermanentError("chat body is not an object")
    return payload


def _tool_calls(message: Mapping[str, Any]) -> tuple[ToolCall, ...]:
    raw = message.get("tool_calls")
    if raw is None:
        return ()
    if not isinstance(raw, list):
        raise PermanentError("'tool_calls' is not a list")

    calls: list[ToolCall] = []
    for index, item in enumerate(raw):
        if not isinstance(item, dict) or not isinstance(item.get("function"), dict):
            raise PermanentError("tool call is not an object with a function")
        function = item["function"]
        name = function.get("name")
        if not isinstance(name, str) or not name:
            raise PermanentError("tool call has no name")
        arguments = function.get("arguments", "{}")
        if isinstance(arguments, dict):
            arguments = json.dumps(arguments, ensure_ascii=False)
        if not isinstance(arguments, str):
            raise PermanentError("tool call arguments are not a JSON string")
        call_id = item.get("id")
        calls.append(
            ToolCall(
                id=call_id if isinstance(call_id, str) and call_id else f"call_{index}",
                name=name,
                arguments=arguments,
            )
        )
    return tuple(calls)


def _snippet(response: httpx.Response) -> str:
    return response.text[:200].replace("\n", " ")


def _where(response: httpx.Response) -> str:
    request = response.request
    return str(request.url) if request is not None else "unknown url"


__all__ = ["CHAT_PATH", "ChatClient", "Delta", "Reply", "ToolCall", "chat_path_for"]
