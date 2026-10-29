"""Tool-calling answerer over a local llama.cpp `/v1/chat/completions`.

The agent loop lives here, not in the core (ADR-0004). Retrieval is not reimplemented:
the plugin calls `deps["search"]`, the same `SearchFn` facade that `Pipeline.retrieve`
exposes, so hybrid search, RRF, filters and reranking stay in one place.

Policy (ADR-0010):

- citations are strict: only chunks the model actually saw are cited, and a model that
  cites nothing gets no citations - no "first N hits" fallback;
- evidence from earlier turns is resolved through `Turn.citations`;
- duplicate searches are answered from the turn cache, empty results and search failures
  are explained to the model instead of aborting the turn;
- the loop stops after `max_stalled_steps` rounds without new chunks, and the whole
  message list is kept under the context window;
- transient HTTP failures are retried with backoff; a `length` finish gets one repair call.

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
from urllib.parse import urlsplit

import anyio
import httpx
from ocrrag_core import (
    Answer,
    AnswerOptions,
    Capabilities,
    Citation,
    Hit,
    LlmFailed,
    OcrRagError,
    PermanentError,
    SearchFn,
    Turn,
    estimate_tokens,
)
from ocrrag_core.ports import Answerer
from pydantic import BaseModel, ValidationError

from .settings import AgentSettings
from .tools import (
    SEARCH_TOOL,
    SEARCH_TOOL_NAME,
    SearchArgs,
    format_hits,
    normalize_query,
    run_search,
)

log = logging.getLogger(__name__)

CHAT_PATH = "/v1/chat/completions"
RETRYABLE_STATUS: frozenset[int] = frozenset({408, 425, 429})
CITATION_RE = re.compile(r"\[([^\[\]\s]+)\]")
SNIPPET_CHARS = 280
EMPTY_ANSWER = "Не удалось сформулировать ответ по найденным фрагментам."
TRUNCATED_MARKER = "\n\n[ответ обрезан по лимиту токенов]"
REPAIR_PROMPT = "Ответ обрезан по лимиту токенов. Сформулируй его короче, сохранив факты и цитаты."
DUPLICATE_PROMPT = "Повторный запрос с теми же аргументами. Результаты уже выше; используй их."
TOO_MANY_PROMPT = "error: too many tool calls in one step; answer from what you have"
BUDGET_PROMPT = "error: tool call budget exhausted; answer from what you have"
FORCED_FINAL_PROMPT = (
    "Инструменты больше недоступны. Ответь по уже найденным фрагментам; "
    "если фактов нет, скажи, что ответа нет."
)
# Models that lost the tool schema sometimes write the call as text; these open the markup.
TOOL_MARKUP_MARKERS: tuple[str, ...] = (
    "<tool_call",
    "<|tool_call",
    "<｜tool▁calls▁begin｜>",
    "<function=",
)

SearchKey = tuple[str, int, tuple[str, ...]]


def chat_path_for(base_url: str) -> str:
    """Path to chat completions, tolerating `base_url` with or without a trailing `/v1`."""
    path = urlsplit(base_url).path.rstrip("/")
    return "/chat/completions" if path.endswith("/v1") else CHAT_PATH


@dataclass(frozen=True)
class ToolCall:
    id: str
    name: str
    arguments: str


@dataclass(frozen=True)
class Reply:
    content: str
    tool_calls: list[ToolCall]
    finish_reason: str = ""


@dataclass
class _Stats:
    llm_calls: int = 0
    tool_calls: int = 0
    tool_calls_rejected: int = 0
    searches: int = 0
    duplicate_searches: int = 0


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
        self._chat_path = CHAT_PATH

    async def setup(self, config: BaseModel, deps: Mapping[str, Any]) -> None:
        self._settings = AgentSettings.model_validate(config)
        search = deps.get("search")
        if search is None:
            raise PermanentError(f"{self.name}: deps['search'] is required")
        self._search = search
        headers = {"Content-Type": "application/json"}
        if self._settings.api_key:
            headers["Authorization"] = f"Bearer {self._settings.api_key}"
        headers.update(self._settings.headers)
        self._chat_path = chat_path_for(self._settings.base_url)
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
        if opts.auto_citations:
            log.warning(
                "%s: answer.auto_citations=true; the core may attach fallback citations. "
                "Set answer.auto_citations=false for strict grounding.",
                self.name,
            )

        seen: dict[str, Hit] = {}
        history_citations = _history_citations(opts.history)
        initial_text, initial_hits = self._initial_context(hits)
        for hit in initial_hits:
            seen[hit.chunk.id] = hit
        messages: list[dict[str, Any]] = [
            {"role": "system", "content": self._settings.system_prompt}
        ]
        self._append_history(messages, opts.history)
        history_count = len(messages) - 1
        messages.append({"role": "user", "content": self._user_message(query, initial_text)})

        cache: dict[SearchKey, list[Hit]] = {}
        stats = _Stats()
        stalled = 0
        steps = 0
        final: Reply | None = None

        for steps in range(1, self._settings.max_steps + 1):
            history_count = self._fit_messages(messages, history_count=history_count)
            reply = await self._chat(messages, stats=stats, step=steps, tools=[SEARCH_TOOL])
            log.debug(
                "%s: step %d finish=%s tool_calls=%d",
                self.name,
                steps,
                reply.finish_reason or "-",
                len(reply.tool_calls),
            )
            if not reply.tool_calls:
                final, history_count = await self._final_answer(
                    messages, stats=stats, step=steps, history_count=history_count, reply=reply
                )
                break

            messages.append(_assistant_message(reply))
            step_new = False
            step_calls = 0
            for call in reply.tool_calls:
                if stats.tool_calls >= self._settings.max_tool_calls:
                    messages.append(_tool_message(call.id, BUDGET_PROMPT))
                    stats.tool_calls_rejected += 1
                    continue
                if step_calls >= self._settings.max_tool_calls_per_step:
                    messages.append(_tool_message(call.id, TOO_MANY_PROMPT))
                    stats.tool_calls_rejected += 1
                    continue

                step_calls += 1
                stats.tool_calls += 1
                content, found, duplicate = await self._run_tool(search, call, cache)
                if duplicate:
                    stats.duplicate_searches += 1
                else:
                    stats.searches += 1
                for hit in found:
                    if hit.chunk.id not in seen:
                        seen[hit.chunk.id] = hit
                        step_new = True
                messages.append(_tool_message(call.id, content))

            if not step_new:
                stalled += 1
                if self._settings.max_stalled_steps and stalled >= self._settings.max_stalled_steps:
                    log.debug(
                        "%s: no new chunks for %d round(s), forcing final answer",
                        self.name,
                        stalled,
                    )
                    final, history_count = await self._final_answer(
                        messages, stats=stats, step=steps, history_count=history_count
                    )
                    break
            else:
                stalled = 0

        if final is None:
            final, history_count = await self._final_answer(
                messages, stats=stats, step=max(1, steps), history_count=history_count
            )
        return self._finish(final, seen, history_citations, opts, stats, steps=steps)

    # --- internals ---------------------------------------------------------

    def _initial_context(self, hits: Sequence[Hit]) -> tuple[str, list[Hit]]:
        """Format only the initial hits that actually fit; `seen` must match them.

        A chunk counts as seen only if its block reached the prompt, otherwise the model
        could cite an id it never saw and the citation would look grounded.
        """
        budget = self._settings.max_initial_chars
        blocks: list[str] = []
        shown: list[Hit] = []
        used = 0
        for hit in list(hits)[: self._settings.max_initial_hits]:
            block = format_hits([hit], max_chars=self._settings.max_hit_chars)
            cost = len(block) + (2 if blocks else 0)
            if blocks and used + cost > budget:
                break
            blocks.append(block)
            shown.append(hit)
            used += cost
        text = "\n\n".join(blocks)
        if len(text) > budget:
            text = _truncate_chars(text, budget)
        return text, shown

    def _user_message(self, query: str, shown: str) -> str:
        return f"Вопрос: {query}\n\nУже найденные фрагменты:\n{shown or '(пусто)'}"

    def _append_history(self, messages: list[dict[str, Any]], history: Sequence[Turn]) -> None:
        limit = self._settings.max_history_tokens
        if limit <= 0 or not history:
            return

        kept: list[Turn] = []
        total = 0
        for turn in reversed(history):
            cost = estimate_tokens(turn.text) + 4
            if not kept and cost > limit:
                text = _truncate_chars(turn.text, max(200, limit * 4))
                turn = turn.model_copy(update={"text": text})
                cost = estimate_tokens(text) + 4
            if kept and total + cost > limit:
                break
            kept.append(turn)
            total += cost

        for turn in reversed(kept):
            messages.append({"role": turn.role, "content": turn.text})

    async def _run_tool(
        self,
        search: SearchFn,
        call: ToolCall,
        cache: dict[SearchKey, list[Hit]],
    ) -> tuple[str, list[Hit], bool]:
        if call.name != SEARCH_TOOL_NAME:
            return f"error: unknown tool {call.name!r}", [], False
        try:
            raw = json.loads(call.arguments)
        except ValueError as exc:
            return f"error: tool arguments are not JSON: {_short(exc)}", [], False
        if not isinstance(raw, dict):
            return "error: tool arguments must be an object", [], False

        raw.setdefault("k", self._settings.search_k)
        try:
            args = SearchArgs.model_validate(raw)
        except ValidationError as exc:
            return f"error: invalid tool arguments: {_short(exc)}", [], False

        key: SearchKey = (normalize_query(args.query), args.k, args.document_ids)
        if key in cache:
            log.debug("%s: duplicate search %r", self.name, args.query)
            return DUPLICATE_PROMPT, cache[key], True

        try:
            text, found = await run_search(
                search,
                args,
                max_hit_chars=self._settings.max_hit_chars,
                max_total_chars=self._settings.max_tool_result_chars,
            )
        except OcrRagError as exc:
            log.warning("%s: search failed: %s", self.name, exc)
            return f"error: search failed: {_short(exc)}", [], False
        log.debug("%s: search %r k=%d -> %d hit(s)", self.name, args.query, args.k, len(found))
        cache[key] = found
        return text, found, False

    async def _final_answer(
        self,
        messages: list[dict[str, Any]],
        *,
        stats: _Stats,
        step: int,
        history_count: int,
        reply: Reply | None = None,
    ) -> tuple[Reply, int]:
        history_count = self._fit_messages(messages, history_count=history_count)
        if reply is None:
            messages.append({"role": "user", "content": FORCED_FINAL_PROMPT})
            reply = await self._chat(messages, stats=stats, step=step)
        if reply.finish_reason != "length" or not self._settings.repair_truncated:
            return reply, history_count
        repair_tokens = min(max(self._settings.max_tokens, 1024) * 2, 8192)
        repaired = await self._chat(
            [
                *messages,
                {"role": "assistant", "content": reply.content},
                {"role": "user", "content": REPAIR_PROMPT},
            ],
            stats=stats,
            step=step,
            max_tokens=repair_tokens,
        )
        return (repaired if repaired.content.strip() else reply), history_count

    async def _chat(
        self,
        messages: Sequence[dict[str, Any]],
        *,
        stats: _Stats,
        step: int,
        tools: Sequence[dict[str, Any]] | None = None,
        max_tokens: int | None = None,
    ) -> Reply:
        client = self._client
        if client is None:
            raise PermanentError(f"{self.name}: chat() called before setup()")

        body: dict[str, Any] = {
            "model": self._settings.model,
            "messages": list(messages),
            "temperature": self._settings.temperature,
            "max_tokens": max_tokens or self._settings.max_tokens,
        }
        if tools:
            body["tools"] = list(tools)

        attempt = 0
        while True:
            attempt += 1
            stats.llm_calls += 1
            try:
                response = await client.post(self._chat_path, json=body)
            except httpx.TransportError as exc:
                if attempt > self._settings.retry_attempts:
                    raise LlmFailed(f"{self.name}: chat transport error: {exc}") from exc
                await self._backoff(attempt)
                continue
            except httpx.HTTPError as exc:
                raise PermanentError(f"{self.name}: chat request failed: {exc}") from exc

            status = response.status_code
            if status >= 500 or status in RETRYABLE_STATUS:
                if attempt > self._settings.retry_attempts:
                    raise LlmFailed(
                        f"{self.name}: chat HTTP {status} at "
                        f"{_where(response)}: {_snippet(response)}"
                    )
                await self._backoff(attempt)
                continue
            if status >= 400:
                raise PermanentError(
                    f"{self.name}: chat HTTP {status} at {_where(response)}: {_snippet(response)}"
                )
            return self._parse(response, step=step)

    async def _backoff(self, attempt: int) -> None:
        delay = self._settings.retry_backoff_s * 2 ** (attempt - 1)
        if delay > 0:
            await anyio.sleep(delay)

    def _parse(self, response: httpx.Response, *, step: int) -> Reply:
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

        finish = first.get("finish_reason")
        return Reply(
            content=content,
            tool_calls=_tool_calls(message, self.name, prefix=f"s{step}"),
            finish_reason=finish if isinstance(finish, str) else "",
        )

    def _finish(
        self,
        reply: Reply,
        seen: Mapping[str, Hit],
        history_citations: Mapping[str, Citation],
        opts: AnswerOptions,
        stats: _Stats,
        *,
        steps: int,
    ) -> Answer:
        text, stripped_markup = _strip_tool_markup(reply.content.strip())
        if stripped_markup:
            log.warning("%s: dropped a textual tool call from the final answer", self.name)
        truncated = reply.finish_reason == "length"
        citations = _resolve_citations(text, seen, history_citations)[: opts.max_citations]

        if not text:
            text = EMPTY_ANSWER
        elif truncated:
            text += TRUNCATED_MARKER

        return Answer(
            text=text,
            citations=tuple(citations),
            grounding="answerer",
            attrs={
                "steps": str(steps),
                "llm_calls": str(stats.llm_calls),
                "tool_calls": str(stats.tool_calls),
                "tool_calls_rejected": str(stats.tool_calls_rejected),
                "searches": str(stats.searches),
                "duplicate_searches": str(stats.duplicate_searches),
                "chunks_seen": str(len(seen)),
                "history_citations": str(len(history_citations)),
                "citations": "model" if citations else "none",
                "tool_markup": "stripped" if stripped_markup else "none",
                "truncated": "true" if truncated else "false",
                "model": self._settings.model,
            },
        )

    def _fit_messages(self, messages: list[dict[str, Any]], *, history_count: int = 0) -> int:
        """Shrink tool results, then history, then the current question, under the window.

        History messages are the ones `_append_history` inserted right after the system
        prompt. Only they may be dropped: deleting an arbitrary message would break the
        assistant `tool_calls` / `tool` pairing that the chat API requires.

        Returns how many history messages are still in the list.
        """
        budget = self._settings.context_window - self._settings.reserve_tokens
        while _estimate_messages(messages) > budget:
            tool = _largest_message(messages, role="tool", min_chars=400)
            if tool is not None:
                content = tool.get("content")
                if isinstance(content, str):
                    tool["content"] = _truncate_chars(content, max(200, len(content) // 2))
                    continue

            if history_count > 0:
                del messages[1]
                history_count -= 1
                continue

            current = _current_user_index(messages)
            user = messages[current] if current is not None else None
            content = user.get("content") if user is not None else None
            if user is not None and isinstance(content, str) and len(content) > 500:
                user["content"] = _truncate_chars(content, max(400, len(content) // 2))
                continue

            raise PermanentError(
                f"{self.name}: prompt exceeds context window {self._settings.context_window} tokens"
            )
        return history_count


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


def _tool_message(call_id: str, content: str) -> dict[str, Any]:
    return {"role": "tool", "tool_call_id": call_id, "content": content}


def _tool_calls(message: dict[str, Any], plugin: str, *, prefix: str) -> list[ToolCall]:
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
                id=call_id if isinstance(call_id, str) and call_id else f"call_{prefix}_{index}",
                name=name,
                arguments=arguments,
            )
        )
    return calls


def _history_citations(history: Sequence[Turn]) -> dict[str, Citation]:
    citations: dict[str, Citation] = {}
    for turn in history:
        for citation in turn.citations:
            citations.setdefault(citation.chunk_id, citation)
    return citations


def _resolve_citations(
    text: str,
    seen: Mapping[str, Hit],
    history: Mapping[str, Citation],
) -> list[Citation]:
    result: list[Citation] = []
    used: set[str] = set()
    for chunk_id in CITATION_RE.findall(text):
        if chunk_id in used:
            continue
        hit = seen.get(chunk_id)
        if hit is not None:
            result.append(_citation(hit))
            used.add(chunk_id)
        elif chunk_id in history:
            result.append(history[chunk_id])
            used.add(chunk_id)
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


def _estimate_messages(messages: Sequence[dict[str, Any]]) -> int:
    total = 0
    for message in messages:
        content = message.get("content")
        if isinstance(content, str):
            total += estimate_tokens(content)
        calls = message.get("tool_calls")
        if calls:
            total += estimate_tokens(json.dumps(calls, ensure_ascii=False))
        total += 8
    return total


def _largest_message(
    messages: Sequence[dict[str, Any]],
    *,
    role: str,
    min_chars: int,
) -> dict[str, Any] | None:
    candidates = [
        message
        for message in messages
        if message.get("role") == role
        and isinstance(message.get("content"), str)
        and len(message["content"]) >= min_chars
    ]
    return max(candidates, key=lambda message: len(message["content"]), default=None)


def _current_user_index(messages: Sequence[dict[str, Any]]) -> int | None:
    for index in range(len(messages) - 1, -1, -1):
        if messages[index].get("role") == "user":
            return index
    return None


def _truncate_chars(text: str, limit: int) -> str:
    if len(text) <= limit:
        return text
    marker = "\n... (обрезано)"
    if limit <= len(marker):
        return text[:limit]
    return text[: limit - len(marker)].rstrip() + marker


def _short(exc: BaseException) -> str:
    return str(exc).replace("\n", " ")[:200]


def _snippet(response: httpx.Response) -> str:
    return response.text[:200].replace("\n", " ")


def _strip_tool_markup(text: str) -> tuple[str, bool]:
    """Cut a textual tool call: models put calls at the end, so prose before it survives."""
    cut = len(text)
    for marker in TOOL_MARKUP_MARKERS:
        index = text.find(marker)
        if index != -1:
            cut = min(cut, index)
    if cut == len(text):
        return text, False
    return text[:cut].strip(), True


def _where(response: httpx.Response) -> str:
    request = response.request
    return str(request.url) if request is not None else "unknown url"


__all__ = ["CHAT_PATH", "AgentAnswerer", "Reply", "ToolCall", "chat_path_for"]
