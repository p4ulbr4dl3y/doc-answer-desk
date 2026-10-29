"""Tool-calling answerer over a local llama.cpp `/v1/chat/completions`.

The agent loop lives here, not in the core (ADR-0004). Retrieval is not reimplemented:
the plugin calls `deps["search"]`, the same `SearchFn` facade that `Pipeline.retrieve`
exposes, so hybrid search, RRF, filters and reranking stay in one place.

Error policy mirrors the other llama.cpp plugins: transport failures, timeouts, 5xx and
429 are `LlmFailed` (transient); 4xx and malformed bodies are `PermanentError`.
"""

from __future__ import annotations

import json
import logging
import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any

import httpx
from ocrrag_core import (
    Answer,
    AnswerOptions,
    Capabilities,
    Citation,
    Hit,
    LlmFailed,
    PermanentError,
    SearchFn,
)
from ocrrag_core.ports import Answerer
from pydantic import BaseModel, ValidationError

from .settings import AgentSettings
from .tools import SEARCH_TOOL, SEARCH_TOOL_NAME, SearchArgs, format_hits, run_search

log = logging.getLogger(__name__)

CHAT_PATH = "/v1/chat/completions"
RETRYABLE_STATUS: frozenset[int] = frozenset({408, 425, 429})
CITATION_RE = re.compile(r"\[([^\[\]\s]+)\]")
SNIPPET_CHARS = 280


@dataclass(frozen=True)
class ToolCall:
    id: str
    name: str
    arguments: str


@dataclass(frozen=True)
class Reply:
    content: str
    tool_calls: list[ToolCall]


class AgentAnswerer(Answerer):
    """Bounded tool-calling loop: the model searches, the core enforces the deadline."""

    name = "agent"
    protocol_version = "answerer@1"
    settings_model = AgentSettings
    capabilities = Capabilities(
        languages=("ru", "en"),
        extra={"context_window": "32768", "agentic": "true", "tools": "1"},
    )

    def __init__(self, transport: httpx.AsyncBaseTransport | None = None) -> None:
        # `transport` is the test seam: httpx.MockTransport in unit tests, None in production.
        self._settings = AgentSettings()
        self._transport = transport
        self._client: httpx.AsyncClient | None = None
        self._search: SearchFn | None = None

    async def setup(self, config: BaseModel, deps: Mapping[str, Any]) -> None:
        self._settings = AgentSettings.model_validate(config)
        search = deps.get("search")
        if search is None:
            raise PermanentError(f"{self.name}: deps['search'] is required")
        self._search = search
        headers = {"Content-Type": "application/json"}
        if self._settings.api_key:
            headers["Authorization"] = f"Bearer {self._settings.api_key}"
        self._client = httpx.AsyncClient(
            base_url=self._settings.base_url,
            timeout=self._settings.timeout_s,
            headers=headers,
            transport=self._transport,
        )

    async def aclose(self) -> None:
        client, self._client = self._client, None
        if client is not None:
            await client.aclose()

    async def answer(self, query: str, hits: Sequence[Hit], opts: AnswerOptions) -> Answer:
        search = self._search
        if search is None:
            raise PermanentError(f"{self.name}: answer() called before setup()")

        seen: dict[str, Hit] = {hit.chunk.id: hit for hit in hits}
        messages: list[dict[str, Any]] = [
            {"role": "system", "content": self._settings.system_prompt}
        ]
        for turn in opts.history:
            messages.append({"role": turn.role, "content": turn.text})
        messages.append({"role": "user", "content": self._user_message(query, hits)})

        steps = 0
        for steps in range(1, max(1, self._settings.max_steps) + 1):
            reply = await self._chat(messages, tools=[SEARCH_TOOL])
            if not reply.tool_calls:
                return self._finish(reply.content, seen, opts, steps=steps)

            messages.append(_assistant_message(reply))
            for call in reply.tool_calls:
                content, found = await self._run_tool(search, call)
                for hit in found:
                    seen.setdefault(hit.chunk.id, hit)
                messages.append({"role": "tool", "tool_call_id": call.id, "content": content})

        # Budget spent: ask once more without tools, so the model must produce text.
        final = await self._chat(messages)
        return self._finish(final.content, seen, opts, steps=steps)

    # --- internals ---------------------------------------------------------

    def _user_message(self, query: str, hits: Sequence[Hit]) -> str:
        shown = format_hits(
            list(hits)[: self._settings.max_initial_hits],
            max_chars=self._settings.max_hit_chars,
        )
        return f"Вопрос: {query}\n\nУже найденные фрагменты:\n{shown or '(пусто)'}"

    async def _run_tool(self, search: SearchFn, call: ToolCall) -> tuple[str, list[Hit]]:
        if call.name != SEARCH_TOOL_NAME:
            return f"error: unknown tool {call.name!r}", []
        try:
            raw = json.loads(call.arguments)
        except ValueError as exc:
            return f"error: tool arguments are not JSON: {exc}", []
        if not isinstance(raw, dict):
            return "error: tool arguments must be an object", []
        raw.setdefault("k", self._settings.search_k)
        try:
            args = SearchArgs.model_validate(raw)
        except ValidationError as exc:
            return f"error: invalid tool arguments: {exc}", []
        return await run_search(search, args, max_hit_chars=self._settings.max_hit_chars)

    async def _chat(
        self,
        messages: Sequence[dict[str, Any]],
        *,
        tools: Sequence[dict[str, Any]] | None = None,
    ) -> Reply:
        client = self._client
        if client is None:
            raise PermanentError(f"{self.name}: chat() called before setup()")

        body: dict[str, Any] = {
            "model": self._settings.model,
            "messages": list(messages),
            "temperature": self._settings.temperature,
            "max_tokens": self._settings.max_tokens,
        }
        if tools:
            body["tools"] = list(tools)

        try:
            response = await client.post(CHAT_PATH, json=body)
        except httpx.TransportError as exc:
            raise LlmFailed(f"{self.name}: chat transport error: {exc}") from exc
        except httpx.HTTPError as exc:
            raise PermanentError(f"{self.name}: chat request failed: {exc}") from exc

        status = response.status_code
        if status >= 500 or status in RETRYABLE_STATUS:
            raise LlmFailed(f"{self.name}: chat HTTP {status}: {_snippet(response)}")
        if status >= 400:
            raise PermanentError(f"{self.name}: chat HTTP {status}: {_snippet(response)}")
        return self._parse(response)

    def _parse(self, response: httpx.Response) -> Reply:
        try:
            payload = response.json()
        except ValueError as exc:
            raise PermanentError(f"{self.name}: chat body is not JSON") from exc
        if not isinstance(payload, dict):
            raise PermanentError(f"{self.name}: chat body is not an object")

        choices = payload.get("choices")
        if not isinstance(choices, list) or not choices:
            raise PermanentError(f"{self.name}: chat body has no choices")
        first = choices[0]
        if not isinstance(first, dict) or not isinstance(first.get("message"), dict):
            raise PermanentError(f"{self.name}: chat choice has no message")
        message = first["message"]

        content = message.get("content")
        if content is None:
            content = ""
        if not isinstance(content, str):
            raise PermanentError(f"{self.name}: message content is not a string")

        return Reply(content=content, tool_calls=_tool_calls(message, self.name))

    def _finish(
        self,
        text: str,
        seen: Mapping[str, Hit],
        opts: AnswerOptions,
        *,
        steps: int,
    ) -> Answer:
        text = text.strip()
        cited = _cited_hits(text, seen)
        if not cited:
            cited = list(seen.values())
        citations = tuple(_citation(hit) for hit in cited[: opts.max_citations])
        if not text:
            text = "Не удалось сформулировать ответ по найденным фрагментам."
        return Answer(
            text=text,
            citations=citations,
            grounding="answerer",
            attrs={
                "steps": str(steps),
                "chunks_seen": str(len(seen)),
                "model": self._settings.model,
            },
        )


def _assistant_message(reply: Reply) -> dict[str, Any]:
    return {
        "role": "assistant",
        "content": reply.content or None,
        "tool_calls": [
            {
                "id": call.id,
                "type": "function",
                "function": {"name": call.name, "arguments": call.arguments},
            }
            for call in reply.tool_calls
        ],
    }


def _tool_calls(message: dict[str, Any], plugin: str) -> list[ToolCall]:
    raw = message.get("tool_calls")
    if raw is None:
        return []
    if not isinstance(raw, list):
        raise PermanentError(f"{plugin}: 'tool_calls' is not a list")

    calls: list[ToolCall] = []
    for index, item in enumerate(raw):
        if not isinstance(item, dict) or not isinstance(item.get("function"), dict):
            raise PermanentError(f"{plugin}: tool call is not an object with a function")
        function = item["function"]
        name = function.get("name")
        if not isinstance(name, str) or not name:
            raise PermanentError(f"{plugin}: tool call has no name")
        arguments = function.get("arguments", "{}")
        if isinstance(arguments, dict):
            arguments = json.dumps(arguments, ensure_ascii=False)
        if not isinstance(arguments, str):
            raise PermanentError(f"{plugin}: tool call arguments are not a JSON string")
        call_id = item.get("id")
        calls.append(
            ToolCall(
                id=call_id if isinstance(call_id, str) and call_id else f"call_{index}",
                name=name,
                arguments=arguments,
            )
        )
    return calls


def _cited_hits(text: str, seen: Mapping[str, Hit]) -> list[Hit]:
    result: list[Hit] = []
    used: set[str] = set()
    for chunk_id in CITATION_RE.findall(text):
        hit = seen.get(chunk_id)
        if hit is not None and chunk_id not in used:
            used.add(chunk_id)
            result.append(hit)
    return result


def _citation(hit: Hit) -> Citation:
    chunk = hit.chunk
    return Citation(
        document_id=chunk.document_id,
        chunk_id=chunk.id,
        page_from=chunk.page_from,
        page_to=chunk.page_to,
        snippet=chunk.text[:SNIPPET_CHARS],
        source=hit.source,
    )


def _snippet(response: httpx.Response) -> str:
    return response.text[:200].replace("\n", " ")


__all__ = ["CHAT_PATH", "AgentAnswerer", "Reply", "ToolCall"]
