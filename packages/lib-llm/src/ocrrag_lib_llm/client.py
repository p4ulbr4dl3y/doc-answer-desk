"""One chat client for every OpenAI-compatible endpoint.

The agent loop and ingest-time contextualisation talk to the same server with the same
retry rules; only the prompts differ. Transport and error mapping live here, so a plugin
never re-implements HTTP and never invents its own status-to-exception table.

Error policy: transport failures, 5xx and 408/425/429 are `LlmFailed` - retried here up to
`retry_attempts` times and again by the core if the stage allows transient retries. A 4xx,
a malformed body or a choice without a message is `PermanentError`: a second attempt
cannot fix it.
"""

from __future__ import annotations

import json
import time
from collections.abc import Mapping, Sequence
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
    """Billed tokens for one request. Absent when the server does not report them."""

    prompt_tokens: int = 0
    completion_tokens: int = 0
    total_tokens: int = 0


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
        return self._reply(await self._post(body, timeout_s=timeout_s))

    async def aclose(self) -> None:
        await self._client.aclose()

    async def __aenter__(self) -> Self:
        return self

    async def __aexit__(self, *exc_info: object) -> None:
        await self.aclose()

    # --- internals ---------------------------------------------------------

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
        )


def _remaining(deadline: float | None) -> float | None:
    return None if deadline is None else deadline - time.monotonic()


def _count(value: object) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        return 0
    return value


def _usage(raw: object) -> Usage | None:
    """Servers report usage differently; a malformed value must not break the answer."""
    if not isinstance(raw, dict):
        return None
    prompt = _count(raw.get("prompt_tokens"))
    completion = _count(raw.get("completion_tokens"))
    total = _count(raw.get("total_tokens")) or prompt + completion
    if prompt == 0 and completion == 0:
        return None
    return Usage(prompt_tokens=prompt, completion_tokens=completion, total_tokens=total)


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


__all__ = ["CHAT_PATH", "ChatClient", "Reply", "ToolCall", "chat_path_for"]
