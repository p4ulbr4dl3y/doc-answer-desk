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

The transport is `ocrrag_lib_llm.ChatClient`: retries and status-to-error mapping are the
same for every chat plugin, so this module only owns the loop. Transport failures, 5xx and
429 arrive as `LlmFailed`; 4xx and malformed bodies as `PermanentError`.
"""

from __future__ import annotations

import json
import logging
import re
import threading
import time
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import httpx
from ocrrag_core import (
    Answer,
    AnswerOptions,
    Capabilities,
    Citation,
    ContextOverflow,
    Hit,
    LlmFailed,
    OcrRagError,
    PermanentError,
    SearchFn,
    Turn,
    estimate_tokens,
)
from ocrrag_core.ports import Answerer
from ocrrag_lib_llm import ChatClient, Reply, ToolCall
from pydantic import BaseModel, ValidationError

from .settings import AgentSettings
from .tools import (
    SEARCH_TOOL_NAME,
    SearchArgs,
    format_hits,
    normalize_query,
    run_search,
    search_tool,
)

log = logging.getLogger(__name__)

# Trace appends come from many turns; one lock keeps JSONL lines whole even when two
# pipelines share a file. Evaluation asks questions sequentially, so contention is nil.
_TRACE_LOCK = threading.Lock()

CHAT_PATH = "/v1/chat/completions"
CITATION_RE = re.compile(r"\[([^\[\]\s]+)\]")
FENCE_RE = re.compile(r"```.*?```", re.DOTALL)
MD_LINK_RE = re.compile(r"\[([^\[\]]*)\]\([^)]*\)")
# The refusal signal is a structural marker, not a guess from the wording: the prompt
# requires the model to open a refusal with `ОТКАЗ:`. A plain "no data" sentence stays a
# normal answer (`refused=false`), so the metric never measures a keyword list.
REFUSAL_RE = re.compile(r"^[\s*_`#>]*ОТКАЗ\s*[:：]", re.IGNORECASE)
REFUSAL_FALLBACK = "В найденных фрагментах нет ответа на этот вопрос."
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


@dataclass
class _Stats:
    llm_calls: int = 0
    tool_calls: int = 0
    tool_calls_rejected: int = 0
    searches: int = 0
    duplicate_searches: int = 0
    prompt_tokens: int = 0
    completion_tokens: int = 0
    token_scale: float = 1.0
    deadline_hit: bool = False


class AgentAnswerer(Answerer):
    """Bounded tool-calling loop: the model searches, the core enforces the deadline."""

    name = "agent"
    protocol_version = "answerer@1"
    settings_model = AgentSettings
    capabilities = Capabilities(
        languages=("ru", "en"),
        extra={"context_window": "32768", "agentic": "true", "tools": "1"},
    )

    def __init__(
        self,
        transport: httpx.AsyncBaseTransport | None = None,
        *,
        clock: Callable[[], float] | None = None,
    ) -> None:
        # `transport` and `clock` are the test seams: httpx.MockTransport and a fake clock
        # in unit tests, None in production.
        self._settings = AgentSettings()
        self._transport = transport
        self._clock = clock or time.monotonic
        self._client: ChatClient | None = None
        self._search: SearchFn | None = None

    async def setup(self, config: BaseModel, deps: Mapping[str, Any]) -> None:
        self._settings = AgentSettings.model_validate(config)
        search = deps.get("search")
        if search is None:
            raise PermanentError(f"{self.name}: deps['search'] is required")
        self._search = search
        self._client = ChatClient(
            self._settings.base_url,
            model=self._settings.model,
            api_key=self._settings.api_key,
            headers=self._settings.headers,
            extra_body=self._settings.extra_body,
            timeout_s=self._settings.timeout_s,
            retry_attempts=self._settings.retry_attempts,
            retry_backoff_s=self._settings.retry_backoff_s,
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
        tool_hits: dict[str, list[Hit]] = {}
        deadline = self._clock() + self._settings.turn_budget_s
        stats = _Stats()
        stalled = 0
        steps = 0
        final: Reply | None = None

        for steps in range(1, self._settings.max_steps + 1):
            if self._time_left(deadline) <= self._settings.final_reserve_s:
                stats.deadline_hit = True
                log.debug("%s: turn budget spent, forcing final answer", self.name)
                final, history_count = await self._final_answer(
                    messages,
                    stats=stats,
                    history_count=history_count,
                    tool_hits=tool_hits,
                    deadline=deadline,
                )
                break
            reply, history_count = await self._chat_fitted(
                messages,
                stats=stats,
                history_count=history_count,
                tool_hits=tool_hits,
                tools=[search_tool(max_k=self._settings.search_k)],
                deadline=deadline,
                reserve_s=self._settings.final_reserve_s,
            )
            log.debug(
                "%s: step %d finish=%s tool_calls=%d",
                self.name,
                steps,
                reply.finish_reason or "-",
                len(reply.tool_calls),
            )
            if not reply.tool_calls:
                final, history_count = await self._final_answer(
                    messages,
                    stats=stats,
                    history_count=history_count,
                    tool_hits=tool_hits,
                    deadline=deadline,
                    reply=reply,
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
                if found:
                    tool_hits[call.id] = found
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
                        messages,
                        stats=stats,
                        history_count=history_count,
                        tool_hits=tool_hits,
                        deadline=deadline,
                    )
                    break
            else:
                stalled = 0

        if final is None:
            final, history_count = await self._final_answer(
                messages,
                stats=stats,
                history_count=history_count,
                tool_hits=tool_hits,
                deadline=deadline,
            )
        answer = self._finish(final, seen, history_citations, opts, stats, steps=steps)
        self._trace(query, messages, final, answer, seen)
        return answer

    # --- internals ---------------------------------------------------------

    def _initial_context(self, hits: Sequence[Hit]) -> tuple[str, list[Hit]]:
        """Format only the initial hits that actually fit; `seen` must match them.

        A chunk counts as seen only if its block reached the prompt, otherwise the model
        could cite an id it never saw and the citation would look grounded.

        Hits arrive already packed for a reader: the core keeps `max_per_document` and
        puts odd ranks at the end ("lost in the middle"). That order is only safe when the
        whole list is shown. Here a six-block window clips the tail, and the second-best
        chunk - the one the packing moved to the end - would silently disappear. So rank
        by score again before clipping; ties keep the incoming order.
        """
        budget = self._settings.max_initial_chars
        blocks: list[str] = []
        shown: list[Hit] = []
        used = 0
        ranked = sorted(hits, key=lambda hit: hit.score, reverse=True)
        for hit in ranked[: self._settings.max_initial_hits]:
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

        # The schema advertises the cap, but a model can still ask for more: showing it
        # forty blocks when the initial context already holds six costs context and
        # attention, and the extra hits are not what it asked about.
        if args.k > self._settings.search_k:
            args = args.model_copy(update={"k": self._settings.search_k})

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
                candidates=self._settings.search_candidates,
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
        history_count: int,
        tool_hits: Mapping[str, list[Hit]],
        deadline: float,
        reply: Reply | None = None,
    ) -> tuple[Reply, int]:
        if reply is None and self._time_left(deadline) > 0.5:
            messages.append({"role": "user", "content": FORCED_FINAL_PROMPT})
            try:
                reply, history_count = await self._chat_fitted(
                    messages,
                    stats=stats,
                    history_count=history_count,
                    tool_hits=tool_hits,
                    deadline=deadline,
                )
            except LlmFailed as exc:
                # The final reserve is small and the provider can still be slower than it.
                # A recorded empty answer is a failed question; a raised error would abort
                # the whole eval run over one slow turn.
                log.warning("%s: no time left for the final answer: %s", self.name, exc)
                reply = None
        if reply is None:
            # No time left for even one final call: say so instead of overshooting.
            stats.deadline_hit = True
            return Reply(content=EMPTY_ANSWER), history_count
        if reply.finish_reason != "length" or not self._settings.repair_truncated:
            return reply, history_count
        repair_tokens = min(max(self._settings.max_tokens, 1024) * 2, 8192)
        repair_messages = [
            *messages,
            {"role": "assistant", "content": reply.content},
            {"role": "user", "content": REPAIR_PROMPT},
        ]
        repaired, _ = await self._chat_fitted(
            repair_messages,
            stats=stats,
            history_count=history_count,
            tool_hits=tool_hits,
            max_tokens=repair_tokens,
            deadline=deadline,
        )
        return (repaired if repaired.content.strip() else reply), history_count

    async def _chat_fitted(
        self,
        messages: list[dict[str, Any]],
        *,
        stats: _Stats,
        history_count: int,
        tool_hits: Mapping[str, Sequence[Hit]],
        deadline: float,
        tools: Sequence[dict[str, Any]] | None = None,
        max_tokens: int | None = None,
        reserve_s: float = 0.0,
    ) -> tuple[Reply, int]:
        """Fit, chat, and on a server-side overflow shrink once and try again."""
        for attempt in (1, 2):
            history_count = self._fit_messages(
                messages,
                history_count=history_count,
                tool_hits=tool_hits,
                scale=stats.token_scale,
            )
            try:
                reply = await self._chat(
                    messages,
                    stats=stats,
                    tools=tools,
                    max_tokens=max_tokens,
                    deadline=deadline,
                    reserve_s=reserve_s,
                )
                return reply, history_count
            except ContextOverflow as exc:
                if attempt == 2:
                    raise PermanentError(
                        f"{self.name}: prompt does not fit the window after shrinking: {exc}"
                    ) from exc
                log.warning("%s: context overflow, shrinking harder: %s", self.name, exc)
                history_count = self._shrink_hard(messages, history_count, tool_hits)
        raise AssertionError("unreachable")

    def _time_left(self, deadline: float) -> float:
        return deadline - self._clock()

    def _call_timeout(self, deadline: float, *, reserve_s: float = 0.0) -> float:
        """Seconds this call may take, keeping `reserve_s` for the forced final answer.

        Without the reserve the last tool step can spend the whole turn budget and leave
        the final call a fraction of a second; `complete` then fails on backoff even though
        the transport would still answer.
        """
        budget = self._time_left(deadline) - reserve_s
        return max(0.1, min(self._settings.timeout_s, budget))

    async def _chat(
        self,
        messages: Sequence[dict[str, Any]],
        *,
        stats: _Stats,
        deadline: float,
        tools: Sequence[dict[str, Any]] | None = None,
        max_tokens: int | None = None,
        reserve_s: float = 0.0,
    ) -> Reply:
        client = self._client
        if client is None:
            raise PermanentError(f"{self.name}: chat() called before setup()")
        stats.llm_calls += 1
        reply = await client.complete(
            messages,
            tools=tools,
            temperature=self._settings.temperature,
            max_tokens=max_tokens or self._settings.max_tokens,
            timeout_s=self._call_timeout(deadline, reserve_s=reserve_s),
        )
        if reply.usage is not None:
            stats.prompt_tokens += reply.usage.prompt_tokens
            stats.completion_tokens += reply.usage.completion_tokens
            # The provider just measured the prompt: use the fact to correct the estimate
            # for the rest of the turn. Chat templates add overhead, so the ratio is >= 1.
            estimated = _estimate_messages(messages)
            if estimated > 0 and reply.usage.prompt_tokens > 0:
                ratio = reply.usage.prompt_tokens / estimated
                stats.token_scale = max(stats.token_scale, min(4.0, ratio))
        return reply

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
        refusal = _refusal(text)
        # A body with resolving citations is an answer, not a refusal: models sometimes
        # open with `ОТКАЗ:` and then cite the very chunk that answers the question.
        markers = _citation_markers(refusal if refusal is not None else text)
        citations = _resolve_citations(markers, seen, history_citations)[: opts.max_citations]
        refused = refusal is not None and not citations
        if refusal is not None:
            text = refusal or REFUSAL_FALLBACK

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
                "refused": "true" if refused else "false",
                "prompt_tokens": str(stats.prompt_tokens),
                "completion_tokens": str(stats.completion_tokens),
                "deadline": "hit" if stats.deadline_hit else "none",
                "model": self._settings.model,
            },
        )

    def _trace(
        self,
        query: str,
        messages: Sequence[dict[str, Any]],
        final: Reply,
        answer: Answer,
        seen: Mapping[str, Hit],
    ) -> None:
        """Append one JSONL record: the transcript plus the answer and loop counters.

        The messages are the ones the last request carried; `_fit_messages` may have
        shrunk older tool results in place, so this is what the model actually saw, not a
        pristine history. Tracing never fails a turn: a broken sink is a warning.
        """
        path = self._settings.trace_path
        if not path:
            return
        record = {
            "query": query,
            "model": self._settings.model,
            "limits": {
                "max_steps": self._settings.max_steps,
                "max_tool_calls": self._settings.max_tool_calls,
                "max_tool_calls_per_step": self._settings.max_tool_calls_per_step,
                "max_stalled_steps": self._settings.max_stalled_steps,
                "search_k": self._settings.search_k,
            },
            "messages": list(messages),
            "final": {"content": final.content, "finish_reason": final.finish_reason},
            "answer": {
                "text": answer.text,
                "citations": [citation.chunk_id for citation in answer.citations],
                "attrs": dict(answer.attrs),
            },
            "seen_chunk_ids": list(seen),
        }
        try:
            _append_trace(Path(path).expanduser(), record)
        except OSError as exc:
            log.warning("%s: cannot write trace to %s: %s", self.name, path, exc)

    def _fit_messages(
        self,
        messages: list[dict[str, Any]],
        *,
        history_count: int = 0,
        tool_hits: Mapping[str, Sequence[Hit]] | None = None,
        scale: float = 1.0,
    ) -> int:
        """Shrink tool results, then history, then the current question, under the window.

        History messages are the ones `_append_history` inserted right after the system
        prompt. Only they may be dropped: deleting an arbitrary message would break the
        assistant `tool_calls` / `tool` pairing that the chat API requires.

        `scale` is the correction learned from the provider's `usage`: when it reports
        more prompt tokens than estimated, the budget shrinks by that ratio.

        Returns how many history messages are still in the list.
        """
        budget = self._settings.context_window - self._settings.reserve_tokens
        while _estimate_messages(messages) * scale > budget:
            if self._shrink_tool(messages, tool_hits):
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

    def _shrink_tool(
        self,
        messages: list[dict[str, Any]],
        tool_hits: Mapping[str, Sequence[Hit]] | None,
    ) -> bool:
        """Re-render the largest tool result from its hits instead of halving a string."""
        tool = _largest_message(messages, role="tool", min_chars=400)
        if tool is None:
            return False
        content = tool.get("content")
        if not isinstance(content, str):
            return False
        limit = max(200, len(content) // 2)
        hits = (tool_hits or {}).get(str(tool.get("tool_call_id")))
        rendered = self._render_tool(hits, limit=limit) if hits else _truncate_chars(content, limit)
        if len(rendered) >= len(content):
            # The per-hit floor (200 chars) can make a re-render no smaller than the old text.
            rendered = _truncate_chars(content, limit)
        tool["content"] = rendered
        return True

    def _shrink_hard(
        self,
        messages: list[dict[str, Any]],
        history_count: int,
        tool_hits: Mapping[str, Sequence[Hit]],
    ) -> int:
        """Last resort after a server-side overflow: the estimate was too optimistic."""
        for message in messages:
            if message.get("role") != "tool":
                continue
            content = message.get("content")
            if not isinstance(content, str):
                continue
            hits = tool_hits.get(str(message.get("tool_call_id")))
            rendered = self._render_tool(hits, limit=300) if hits else content
            message["content"] = _truncate_chars(rendered, 300)

        keep = 2
        if history_count > keep:
            del messages[1 : 1 + history_count - keep]
            history_count = keep
        return history_count

    def _render_tool(self, hits: Sequence[Hit], *, limit: int) -> str:
        per_hit = max(200, limit // max(1, len(hits)) - 80)
        return format_hits(hits, max_chars=per_hit)


def _append_trace(path: Path, record: Mapping[str, Any]) -> None:
    """One line per turn, written whole; `OSError` is the caller's to report."""
    line = json.dumps(record, ensure_ascii=False) + "\n"
    path.parent.mkdir(parents=True, exist_ok=True)
    with _TRACE_LOCK, path.open("a", encoding="utf-8") as file:
        file.write(line)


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


def _history_citations(history: Sequence[Turn]) -> dict[str, Citation]:
    citations: dict[str, Citation] = {}
    for turn in history:
        for citation in turn.citations:
            citations.setdefault(citation.chunk_id, citation)
    return citations


def _citation_markers(text: str) -> list[str]:
    """Chunk markers from prose only: code samples and markdown links are not citations."""
    prose = FENCE_RE.sub(" ", text)
    prose = MD_LINK_RE.sub(r"\1", prose)
    return CITATION_RE.findall(prose)


def _resolve_citations(
    markers: Sequence[str],
    seen: Mapping[str, Hit],
    history: Mapping[str, Citation],
) -> list[Citation]:
    result: list[Citation] = []
    used: set[str] = set()
    for chunk_id in markers:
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


def _refusal(text: str) -> str | None:
    """The explicit refusal body after `ОТКАЗ:`, or None when the model answered.

    Only the marker counts: a sentence like "в документах нет ответа" without it is a
    regular answer, so `refused` never becomes a keyword guess.
    """
    match = REFUSAL_RE.match(text)
    if match is None:
        return None
    return text[match.end() :].lstrip("*_` \t")


__all__ = ["CHAT_PATH", "AgentAnswerer", "Reply"]
