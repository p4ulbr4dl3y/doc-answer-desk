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

import dataclasses
import json
import logging
import threading
import time
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path
from typing import Any

import httpx
from ocrrag_core import (
    Answer,
    AnswerDelta,
    AnswerOptions,
    Capabilities,
    ContextOverflow,
    Hit,
    HitsFound,
    LlmFailed,
    MultiSearchFn,
    OcrRagError,
    PermanentError,
    PriorAttempt,
    ProgressSink,
    SearchFn,
    StepStarted,
)
from ocrrag_core.ports import PluginDeps
from ocrrag_lib_answer import (
    JSON_INSTRUCTION,
    append_history,
    citation,
    estimate_messages,
    format_hits,
    history_citations,
    select_hits,
    truncate_chars,
    user_message,
)
from ocrrag_lib_llm import ChatClient, Reply, ToolCall, accumulate_stream
from pydantic import BaseModel, ValidationError

from .answers import (
    EMPTY_ANSWER,
    handoff_answer,
    parse_finish,
    shape_answer,
)
from .settings import AgentSettings
from .stats import Stats
from .tools import (
    FINISH_TOOL_NAME,
    SEARCH_TOOL_NAME,
    SearchArgs,
    finish_tool,
    run_search,
    search_tool,
)

log = logging.getLogger(__name__)

# Trace appends come from many turns; one lock keeps JSONL lines whole even when two
# pipelines share a file. Evaluation asks questions sequentially, so contention is nil.
_TRACE_LOCK = threading.Lock()

CHAT_PATH = "/v1/chat/completions"
REPAIR_PROMPT = "Ответ обрезан по лимиту токенов. Сформулируй его короче, сохранив факты и цитаты."
DUPLICATE_PROMPT = "Повторный запрос с теми же аргументами. Результаты уже выше; используй их."
TOO_MANY_PROMPT = "error: too many tool calls in one step; answer from what you have"
BUDGET_PROMPT = "error: tool call budget exhausted; answer from what you have"
FORCED_FINAL_PROMPT = (
    "Инструменты больше недоступны. Ответь по уже найденным фрагментам; "
    "если фактов нет, скажи, что ответа нет."
)

SearchKey = tuple[tuple[str, ...], int, tuple[str, ...]]


class AgentAnswerer:
    """Bounded tool-calling loop: the model searches, the core enforces the deadline."""

    name = "agent"
    protocol_version = "answerer@2"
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
        # Test seams: httpx.MockTransport and a fake clock in unit tests, None in production.
        self._settings = AgentSettings()
        self._transport = transport
        self._clock = clock or time.monotonic
        self._client: ChatClient | None = None
        self._search: SearchFn | None = None
        self._search_many: MultiSearchFn | None = None

    async def setup(self, config: BaseModel, deps: PluginDeps) -> None:
        self._settings = AgentSettings.model_validate(config)
        search = deps.search
        if search is None:
            raise PermanentError(f"{self.name}: deps['search'] is required")
        self._search = search
        self._search_many = deps.search_many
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

    def with_trace_meta(self, meta: Mapping[str, Any]) -> None:
        """Attach provenance to every trace this plugin writes.

        A trace is training material, and training material without its origin
        cannot be reproduced: the collector knows the spec, the revision, the
        namespace and the shard, and the plugin is the only place that can put
        them into the record. The settings are frozen, so they are replaced.
        """
        self._settings = self._settings.model_copy(update={"trace_meta": dict(meta)})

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

        search_mode = self._settings.mode == "search"
        seen: dict[str, Hit] = {}
        earlier = history_citations(opts.history)
        # A prior attempt means this is the deep-search pass: the fragments the first
        # answerer read are checked, not evidence, and the loop is told so instead of
        # rediscovering the same table by re-running the same query.
        prior = opts.prior
        checked: frozenset[str] = frozenset(prior.chunk_ids) if prior is not None else frozenset()
        initial_text, initial_hits = select_hits(
            hits,
            max_hits=self._settings.max_initial_hits,
            max_hit_chars=self._settings.max_hit_chars,
            max_chars=self._settings.max_initial_chars,
        )
        for hit in initial_hits:
            seen[hit.chunk.id] = hit
        system = self._settings.search_prompt if search_mode else self._settings.system_prompt
        if prior is not None:
            recovery = (
                self._settings.search_recovery_prompt
                if search_mode
                else self._settings.recovery_prompt
            )
            system = f"{system}\n\n{self._recovery_block(prior, checked, recovery=recovery)}"
        if self._settings.json_verdict and not search_mode:
            system += JSON_INSTRUCTION
        messages: list[dict[str, Any]] = [{"role": "system", "content": system}]
        append_history(messages, opts.history, max_tokens=self._settings.max_history_tokens)
        history_count = len(messages) - 1
        messages.append({"role": "user", "content": user_message(query, initial_text, prior)})

        # `finish_search` is offered only to a searcher: in answer mode the same turn ends by
        # writing the answer, and adding a stop tool there would change the prompt of a model
        # trained without it.
        tools = [search_tool(max_k=self._settings.search_k, max_queries=self._settings.max_queries)]
        if search_mode:
            tools.append(finish_tool())

        cache: dict[SearchKey, list[Hit]] = {}
        tool_hits: dict[str, list[Hit]] = {}
        deadline = self._clock() + self._settings.turn_budget_s
        stats = Stats()
        stalled = 0
        steps = 0
        trace_step = 0
        # The trace is training material: a turn that was paid for and not written
        # down cannot be learned from later. So every turn keeps its thinking, its
        # timing, its usage, and every search keeps its queries and its hits.
        step_reasonings: list[str] = []
        step_log: list[dict[str, Any]] = []
        search_log: list[dict[str, Any]] = []
        final: Reply | None = None
        # Why the loop ended, in one word: it is the difference between "the searcher said the
        # window is ready" and "the searcher ran out of steps", and only the trace keeps it.
        reason = "steps"

        for steps in range(1, self._settings.max_steps + 1):
            if self._time_left(deadline) <= self._settings.final_reserve_s:
                stats.deadline_hit = True
                reason = "deadline"
                log.debug("%s: turn budget spent, forcing final answer", self.name)
                break
            started = self._clock()
            reply, history_count = await self._chat_fitted(
                messages,
                stats=stats,
                history_count=history_count,
                tool_hits=tool_hits,
                tools=tools,
                deadline=deadline,
                reserve_s=self._settings.final_reserve_s,
            )
            step_log.append(
                {
                    "step": steps,
                    "seconds": round(self._clock() - started, 2),
                    "finish_reason": reply.finish_reason or "",
                    "tool_calls": len(reply.tool_calls),
                    "reasoning_chars": len(reply.reasoning),
                    "usage": dataclasses.asdict(reply.usage) if reply.usage else {},
                }
            )
            log.debug(
                "%s: step %d finish=%s tool_calls=%d",
                self.name,
                steps,
                reply.finish_reason or "-",
                len(reply.tool_calls),
            )
            if not reply.tool_calls:
                reason = "text" if search_mode else "reply"
                if search_mode:
                    # A searcher that writes text instead of calling a tool has nothing to
                    # repair: the window is what it hands over.
                    final = reply
                else:
                    final, history_count = await self._final_answer(
                        messages,
                        stats=stats,
                        history_count=history_count,
                        tool_hits=tool_hits,
                        deadline=deadline,
                        reply=reply,
                        progress=opts.progress,
                    )
                break

            messages.append(_assistant_message(reply))
            step_reasonings.append(reply.reasoning)
            step_new = False
            step_calls = 0
            handoff: str | None = None
            for call in reply.tool_calls:
                if search_mode and call.name == FINISH_TOOL_NAME:
                    content, found = parse_finish(call)
                    messages.append(_tool_message(call.id, content))
                    if found is None:
                        stats.tool_calls_rejected += 1
                        continue
                    stats.tool_calls += 1
                    trace_step += 1
                    handoff = "found" if found else "not-found"
                    break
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
                trace_step += 1
                search_started = self._clock()
                content, found, duplicate, queries = await self._run_tool(
                    search,
                    call,
                    cache,
                    step=trace_step,
                    anchor=query,
                    checked=checked,
                    opts=opts,
                )
                search_log.append(
                    {
                        "call_id": call.id,
                        "queries": list(queries),
                        "seconds": round(self._clock() - search_started, 2),
                        "duplicate": duplicate,
                        "hits": [{"id": hit.chunk.id, "score": hit.score} for hit in found],
                    }
                )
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

            if handoff is not None:
                reason = handoff
                break
            if not step_new:
                stalled += 1
                if self._settings.max_stalled_steps and stalled >= self._settings.max_stalled_steps:
                    log.debug(
                        "%s: no new chunks for %d round(s), forcing final answer",
                        self.name,
                        stalled,
                    )
                    reason = "stalled"
                    break
            else:
                stalled = 0

        if search_mode:
            # A searcher never writes the answer, so the forced-final call is not made: the
            # window is handed over as it stands, and the trace says why the loop stopped.
            if final is not None:
                answer = shape_answer(self._settings, final, seen, earlier, opts, stats)
            else:
                stats.steps_taken = steps
                answer = handoff_answer(
                    self._settings, seen, earlier, opts, reason=reason, stats=stats
                )
        else:
            if final is None:
                final, history_count = await self._final_answer(
                    messages,
                    stats=stats,
                    history_count=history_count,
                    tool_hits=tool_hits,
                    deadline=deadline,
                    progress=opts.progress,
                )
            answer = shape_answer(self._settings, final, seen, earlier, opts, stats)
        self._trace(
            query,
            messages,
            final,
            answer,
            seen,
            step_reasonings,
            step_log,
            search_log,
            reason=reason,
        )
        return answer

    # --- internals ---------------------------------------------------------

    def _recovery_block(
        self, prior: PriorAttempt, checked: frozenset[str], *, recovery: str | None = None
    ) -> str:
        """The deep-search instructions plus the concrete list of checked fragments.

        A model told only "search again" repeats the first query; a model told which ids
        are already read searches differently. Only structured facts go into the system
        prompt: `prior.refusal_text` is model output over untrusted chunks and is passed
        to the user turn as data, not as an instruction.
        """
        lines = [(recovery or self._settings.recovery_prompt).strip()]
        if checked:
            listed = ", ".join(sorted(checked))
            lines.append(f"Уже показанные chunk_id ({len(checked)}): {listed}")
        if prior.queries:
            lines.append("Уже выполненные запросы: " + "; ".join(prior.queries))
        return "\n".join(lines)

    async def _run_tool(
        self,
        search: SearchFn,
        call: ToolCall,
        cache: dict[SearchKey, list[Hit]],
        *,
        step: int,
        anchor: str = "",
        checked: frozenset[str] = frozenset(),
        opts: AnswerOptions,
    ) -> tuple[str, list[Hit], bool, tuple[str, ...]]:
        if call.name != SEARCH_TOOL_NAME:  # only the search tool reaches run_search
            return f"error: unknown tool {call.name!r}", [], False, ()
        try:
            raw = json.loads(call.arguments)
        except ValueError as exc:
            return f"error: tool arguments are not JSON: {_short(exc)}", [], False, ()
        if not isinstance(raw, dict):
            return "error: tool arguments must be an object", [], False, ()

        raw.setdefault("k", self._settings.search_k)
        try:
            args = SearchArgs.model_validate(raw)
        except ValidationError as exc:
            return f"error: invalid tool arguments: {_short(exc)}", [], False, ()

        # The schema advertises the cap, but a model can still ask for more: showing it
        # forty blocks when the initial context already holds six costs context and
        # attention, and the extra hits are not what it asked about.
        if args.k > self._settings.search_k:
            args = args.model_copy(update={"k": self._settings.search_k})

        shown = " | ".join(args.queries)
        if opts.progress is not None:
            opts.progress(StepStarted(step=step, kind="tool_search", query=shown))
        started = time.monotonic()

        def report(found: Sequence[Hit]) -> None:
            if opts.progress is None:
                return
            opts.progress(
                HitsFound(
                    step=step,
                    kind="tool_search",
                    query=shown,
                    hits=tuple(citation(hit) for hit in found),
                    duration_ms=int((time.monotonic() - started) * 1000),
                )
            )

        key = args.key()
        if key in cache:
            log.debug("%s: duplicate search %r", self.name, shown)
            found = cache[key]
            report(found)
            return DUPLICATE_PROMPT, found, True, tuple(args.queries)

        try:
            text, found = await run_search(
                search,
                self._search_many,
                args,
                max_hit_chars=self._settings.max_hit_chars,
                max_total_chars=self._settings.max_tool_result_chars,
                candidates=self._settings.search_candidates,
                seen_ids=checked,
                anchor=anchor,
                flt=opts.flt,
            )
        except OcrRagError as exc:
            log.warning("%s: search failed: %s", self.name, exc)
            report([])
            return f"error: search failed: {_short(exc)}", [], False, tuple(args.queries)
        log.debug("%s: search %r k=%d -> %d hit(s)", self.name, shown, args.k, len(found))
        cache[key] = found
        report(found)
        return text, found, False, tuple(args.queries)

    async def _final_answer(
        self,
        messages: list[dict[str, Any]],
        *,
        stats: Stats,
        history_count: int,
        tool_hits: Mapping[str, list[Hit]],
        deadline: float,
        reply: Reply | None = None,
        progress: ProgressSink | None = None,
    ) -> tuple[Reply, int]:
        streamed = False
        if reply is None and self._time_left(deadline) > 0.5:
            messages.append({"role": "user", "content": FORCED_FINAL_PROMPT})
            try:
                reply, history_count = await self._chat_fitted(
                    messages,
                    stats=stats,
                    history_count=history_count,
                    tool_hits=tool_hits,
                    deadline=deadline,
                    progress=progress,
                )
                streamed = progress is not None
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
            # A repair after streamed text would append a second beginning; when the
            # natural final was a blocking call the repair is the first live text.
            progress=None if streamed else progress,
        )
        return (repaired if repaired.content.strip() else reply), history_count

    async def _chat_fitted(
        self,
        messages: list[dict[str, Any]],
        *,
        stats: Stats,
        history_count: int,
        tool_hits: Mapping[str, Sequence[Hit]],
        deadline: float,
        tools: Sequence[dict[str, Any]] | None = None,
        max_tokens: int | None = None,
        reserve_s: float = 0.0,
        progress: ProgressSink | None = None,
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
                    progress=progress,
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
        stats: Stats,
        deadline: float,
        tools: Sequence[dict[str, Any]] | None = None,
        max_tokens: int | None = None,
        reserve_s: float = 0.0,
        progress: ProgressSink | None = None,
    ) -> Reply:
        client = self._client
        if client is None:
            raise PermanentError(f"{self.name}: chat() called before setup()")
        stats.llm_calls += 1
        timeout_s = self._call_timeout(deadline, reserve_s=reserve_s)
        if progress is None:
            reply = await client.complete(
                messages,
                tools=tools,
                temperature=self._settings.temperature,
                max_tokens=max_tokens or self._settings.max_tokens,
                timeout_s=timeout_s,
            )
        else:
            # The turn budget is measured by `self._clock` (a fake clock in tests), while
            # the transport deadline is absolute `time.monotonic()`: convert the remaining
            # seconds here so the fake never leaks into httpx.
            reply = await accumulate_stream(
                client.complete_stream(
                    messages,
                    tools=tools,
                    temperature=self._settings.temperature,
                    max_tokens=max_tokens or self._settings.max_tokens,
                    deadline=time.monotonic() + timeout_s,
                ),
                lambda text: progress(AnswerDelta(text=text)),
            )
        if reply.usage is not None:
            stats.prompt_tokens += reply.usage.prompt_tokens
            stats.completion_tokens += reply.usage.completion_tokens
            stats.cached_tokens += reply.usage.cached_tokens
            stats.reasoning_tokens += reply.usage.reasoning_tokens
            stats.reasoning_chars += len(reply.reasoning)
            if reply.usage.list_cost_usd is not None:
                stats.priced = True
                stats.cost_usd += reply.usage.cost_usd or 0.0
                stats.list_cost_usd += reply.usage.list_cost_usd
            # The provider just measured the prompt: use the fact to correct the estimate
            # for the rest of the turn. Chat templates add overhead, so the ratio is >= 1.
            estimated = estimate_messages(messages)
            if estimated > 0 and reply.usage.prompt_tokens > 0:
                ratio = reply.usage.prompt_tokens / estimated
                stats.token_scale = max(stats.token_scale, min(4.0, ratio))
        return reply

    def _trace(
        self,
        query: str,
        messages: Sequence[dict[str, Any]],
        final: Reply | None,
        answer: Answer,
        seen: Mapping[str, Hit],
        step_reasonings: Sequence[str] = (),
        step_log: Sequence[Mapping[str, Any]] = (),
        search_log: Sequence[Mapping[str, Any]] = (),
        *,
        reason: str = "",
    ) -> None:
        """Append one JSONL record: the transcript plus the answer and loop counters.

        The messages are the ones the last request carried; `_fit_messages` may have
        shrunk older tool results in place, so this is what the model actually saw, not a
        pristine history. Tracing never fails a turn: a broken sink is a warning.

        The record keeps everything the turn produced: the thinking behind every step,
        the timing and the usage of every call, and the hits of every search with their
        scores. A dataset built from traces cannot be rebuilt from a thinner trace.
        """
        path = self._settings.trace_path
        if not path:
            return
        record = {
            "ts": round(time.time(), 3),
            "query": query,
            "model": self._settings.model,
            "meta": dict(self._settings.trace_meta),
            "limits": {
                "max_steps": self._settings.max_steps,
                "max_tool_calls": self._settings.max_tool_calls,
                "max_tool_calls_per_step": self._settings.max_tool_calls_per_step,
                "max_stalled_steps": self._settings.max_stalled_steps,
                "search_k": self._settings.search_k,
            },
            "mode": self._settings.mode,
            # Why the loop stopped: `found`/`not-found` is the searcher's own word, the rest are
            # the budget running out. A searcher writes no answer, so `final` can be absent.
            "reason": reason,
            "messages": list(messages),
            "final": (
                {"content": final.content, "finish_reason": final.finish_reason}
                if final is not None
                else None
            ),
            "answer": {
                "text": answer.text,
                "citations": [citation.chunk_id for citation in answer.citations],
                "refused": answer.refused,
                "truncated": answer.truncated,
                "attrs": dict(answer.attrs),
            },
            "seen_chunk_ids": list(seen),
            # The thinking behind each turn, in the order the turns happened.
            "reasonings": {
                "steps": list(step_reasonings),
                "final": final.reasoning if final is not None else "",
            },
            # One entry per chat round: how long it took, why it stopped, what it cost.
            "steps": [dict(step) for step in step_log],
            # One entry per search: the queries it asked, the hits it got and their scores.
            "searches": [dict(search) for search in search_log],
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
        while estimate_messages(messages) * scale > budget:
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
                user["content"] = truncate_chars(content, max(400, len(content) // 2))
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
        rendered = self._render_tool(hits, limit=limit) if hits else truncate_chars(content, limit)
        if len(rendered) >= len(content):
            # The per-hit floor (200 chars) can make a re-render no smaller than the old text.
            rendered = truncate_chars(content, limit)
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
            message["content"] = truncate_chars(rendered, 300)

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


def _short(exc: BaseException) -> str:
    return str(exc).replace("\n", " ")[:200]


__all__ = ["CHAT_PATH", "AgentAnswerer", "Reply"]
