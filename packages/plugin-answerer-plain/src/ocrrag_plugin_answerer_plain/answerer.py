"""Single-shot answerer: retrieval once, one chat call, no tools.

ADR-0004 makes the mode a pipeline config, not a core branch: this plugin is the plain half
next to the agent loop. It never reads `deps["search"]`, so "one retrieval, no second
search" is a property of the code rather than a setting somebody can flip.

Grounding is strict (ADR-0010): a citation must match a block that reached the prompt by exact
id, and a refusal is only the `refusal` field of the structured reply (ADR-0113) - the prose is
never re-read to guess one. Both are read through `ocrrag_lib_answer`, the same helpers the agent
uses, so the two modes cannot drift apart on what counts as evidence. A provider that rejects the
schema is a failed turn, not a licence to read the marker out of the prose.
"""

from __future__ import annotations

import logging
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import httpx
from ocrrag_core import (
    Answer,
    AnswerDelta,
    AnswerOptions,
    Capabilities,
    Citation,
    ContextOverflow,
    Hit,
    PermanentError,
    ProgressSink,
)
from ocrrag_core.ports import PluginDeps
from ocrrag_lib_answer import (
    HitSelection,
    answer_body,
    append_history,
    citation_markers,
    history_citations,
    normalize_citations_in_text,
    parse_verdict,
    resolve_citations,
    select_hits,
    selection_attrs,
    strip_citation_markers,
    strip_tool_markup,
    user_message,
)
from ocrrag_lib_llm import ChatClient, Reply, accumulate_stream
from pydantic import BaseModel

from .settings import PlainSettings, append_trace, checked_trace_path, served_system_prompt
from .steps import announce_steps

log = logging.getLogger(__name__)

REFUSAL_FALLBACK = "В найденных фрагментах нет ответа на этот вопрос."
EMPTY_ANSWER = "Не удалось сформулировать ответ по найденным фрагментам."


@dataclass
class _Stats:
    llm_calls: int = 0
    prompt_tokens: int = 0
    completion_tokens: int = 0
    cached_tokens: int = 0
    reasoning_tokens: int = 0
    reasoning_chars: int = 0
    cost_usd: float = 0.0
    list_cost_usd: float = 0.0
    priced: bool = False
    context_overflow: bool = False


class PlainAnswerer:
    """One retrieval, one answer: no tool loop, no second search by construction."""

    name = "plain"
    protocol_version = "answerer@2"
    settings_model = PlainSettings
    capabilities = Capabilities(
        languages=("ru", "en"),
        extra={"context_window": "32768", "agentic": "false", "tools": "0"},
    )

    def __init__(
        self,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        # `transport` is the test seam: httpx.MockTransport in unit tests, None in production.
        self._settings = PlainSettings()
        self._transport = transport
        self._client: ChatClient | None = None
        self._thinking_client: ChatClient | None = None

    def _create_client(self, extra_body: dict[str, Any]) -> ChatClient:
        s = self._settings
        return ChatClient(
            s.base_url,
            model=s.model,
            api_key=s.api_key,
            headers=s.headers,
            extra_body=extra_body,
            timeout_s=s.timeout_s,
            retry_attempts=s.retry_attempts,
            retry_backoff_s=s.retry_backoff_s,
            transport=self._transport,
        )

    async def setup(self, config: BaseModel, deps: PluginDeps) -> None:
        # `deps` is deliberately unread: the plain mode has nothing to search with, so a
        # spec that wires one retrieval cannot turn it into a loop.
        self._settings = PlainSettings.model_validate(config)
        checked_trace_path(self._settings.trace_path)
        fast_format = self._settings.get_response_format(thinking=False)
        thinking_format = self._settings.get_response_format(thinking=True)

        if self._settings.thinking == "on":
            self._client = self._thinking_client = self._create_client(
                {**self._settings.extra_body, **thinking_format}
            )
        elif self._settings.thinking == "auto":
            self._client = self._create_client({**self._settings.extra_body, **fast_format})
            self._thinking_client = self._create_client(
                {**self._settings.extra_body, **thinking_format}
            )
        else:
            self._client = self._create_client({**self._settings.extra_body, **fast_format})
            self._thinking_client = None

    async def aclose(self) -> None:
        client, self._client = self._client, None
        thinking_client, self._thinking_client = self._thinking_client, None
        for open_client in {client, thinking_client}:
            if open_client is not None:
                await open_client.aclose()

    async def answer(self, query: str, hits: Sequence[Hit], opts: AnswerOptions) -> Answer:
        if self._client is None:
            raise PermanentError(f"{self.name}: answer() called before setup()")
        if opts.auto_citations:
            log.warning(
                "%s: answer.auto_citations=true; the core may attach fallback citations. "
                "Set answer.auto_citations=false for strict grounding.",
                self.name,
            )

        if self._settings.thinking == "auto":
            stats = _Stats()
            announce_steps(opts.progress, query, hits)
            first = await self._generate_answer(
                query, hits, opts, thinking=False, stats=stats, thinking_status="auto:direct"
            )
            first.attrs["thinking_pass"] = "direct"
            if first.refused or (not first.citations and hits):
                tok = max(self._settings.max_tokens * 2, 800)
                second = await self._generate_answer(
                    query,
                    hits,
                    opts,
                    thinking=True,
                    stats=stats,
                    max_tokens=tok,
                    thinking_status="auto:escalated",
                )
                second.attrs["thinking_pass"] = "escalated"
                if second.refused and not first.refused:
                    # The second pass is always asked when the first answer arrived without a
                    # citation, and a careful re-read can end in a refusal. Returning it would
                    # turn a grounded answer into "no data" on the strength of the escalation
                    # trigger alone, so the direct answer stays and the trace says why.
                    first.attrs["thinking_pass"] = "direct:kept"
                    first.attrs["thinking_escalated"] = "refused"
                    first.attrs["llm_calls"] = str(stats.llm_calls)
                    first.attrs["prompt_tokens"] = str(stats.prompt_tokens)
                    first.attrs["completion_tokens"] = str(stats.completion_tokens)
                    return first
                return second
            return first

        is_on = self._settings.thinking == "on"
        announce_steps(opts.progress, query, hits)
        return await self._generate_answer(
            query, hits, opts, thinking=is_on, thinking_status="on" if is_on else "off"
        )

    async def _generate_answer(
        self,
        query: str,
        hits: Sequence[Hit],
        opts: AnswerOptions,
        thinking: bool = False,
        *,
        stats: _Stats | None = None,
        max_tokens: int | None = None,
        thinking_status: str | None = None,
    ) -> Answer:
        if self._client is None:
            raise PermanentError(f"{self.name}: answer() called before setup()")

        s = self._settings
        selection = select_hits(
            hits, max_hits=s.max_hits, max_hit_chars=s.max_hit_chars, max_chars=s.max_context_chars
        )
        seen = {hit.chunk.id: hit for hit in selection.hits}
        earlier = history_citations(opts.history)
        system = served_system_prompt(s, thinking=thinking)
        messages: list[dict[str, Any]] = [{"role": "system", "content": system}]
        append_history(messages, opts.history, max_tokens=s.max_history_tokens)
        history_count = len(messages) - 1
        messages.append({"role": "user", "content": user_message(query, selection.text)})

        if stats is None:
            stats = _Stats()
        progress = None if (s.json_verdict or s.thinking != "off") else opts.progress
        reply = await self._chat_fitted(
            messages,
            history_count=history_count,
            stats=stats,
            progress=progress,
            thinking=thinking,
            max_tokens=max_tokens,
        )
        if reply.finish_reason == "length":
            log.warning("%s: answer cut at the token limit", self.name)

        status = thinking_status or ("on" if thinking else "off")
        answer = self._finish(reply, seen, earlier, opts, stats, selection, thinking_status=status)
        self._trace(query, messages, reply, answer, seen)
        return answer

    # --- internals ---------------------------------------------------------

    async def _chat_fitted(
        self,
        messages: list[dict[str, Any]],
        *,
        history_count: int,
        stats: _Stats,
        progress: ProgressSink | None = None,
        thinking: bool = False,
        max_tokens: int | None = None,
    ) -> Reply:
        """Chat once; on a server-side overflow drop history and retry once.

        Fragments are already bounded by `max_context_chars`, so dialogue history is the
        only part that can be cut without losing the evidence the answer must cite.
        """
        try:
            return await self._chat(
                messages, stats=stats, progress=progress, thinking=thinking, max_tokens=max_tokens
            )
        except ContextOverflow as exc:
            if history_count == 0:
                raise PermanentError(f"{self.name}: prompt does not fit the window: {exc}") from exc
            log.warning("%s: context overflow, dropping dialogue history: %s", self.name, exc)
            del messages[1 : 1 + history_count]
            stats.context_overflow = True
            return await self._chat(
                messages, stats=stats, progress=progress, thinking=thinking, max_tokens=max_tokens
            )
        except PermanentError as exc:
            if not self._expects_schema() or "response_format" not in str(exc).lower():
                raise
            # A provider that does not implement `response_format` used to be retried without
            # the schema, and the answer was then read out of the prose marker - the guess this
            # mode no longer makes. The schema is the contract: without it `refused` would be a
            # heuristic over wording, so a rejected schema is a failed turn with the reason.
            raise PermanentError(
                f"{self.name}: provider rejected the JSON schema (response_format): {exc}. "
                "Answering without it would mean guessing the refusal from prose; turn off "
                "json_verdict/thinking or point the plugin at a provider that implements it."
            ) from exc

    def _expects_schema(self) -> bool:
        """Whether this turn asked the provider for a structured reply."""
        return self._settings.json_verdict or self._settings.thinking != "off"

    async def _chat(
        self,
        messages: Sequence[dict[str, Any]],
        *,
        stats: _Stats,
        max_tokens: int | None = None,
        progress: ProgressSink | None = None,
        thinking: bool = False,
    ) -> Reply:
        client = (
            self._thinking_client
            if (thinking and self._thinking_client is not None)
            else self._client
        )
        if client is None:
            raise PermanentError(f"{self.name}: answer() called before setup()")
        stats.llm_calls += 1
        effective_max_tokens = max_tokens or self._settings.max_tokens
        if progress is None:
            reply = await client.complete(
                messages, temperature=self._settings.temperature, max_tokens=effective_max_tokens
            )
        else:
            # Only the first call streams: a second pass after a cut answer would append
            # a beginning to text the listener has already shown.
            stream = client.complete_stream(
                messages, temperature=self._settings.temperature, max_tokens=effective_max_tokens
            )
            reply = await accumulate_stream(stream, lambda text: progress(AnswerDelta(text=text)))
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
        return reply

    def _finish(
        self,
        reply: Reply,
        seen: Mapping[str, Hit],
        earlier: Mapping[str, Citation],
        opts: AnswerOptions,
        stats: _Stats,
        selection: HitSelection,
        thinking_status: str = "off",
    ) -> Answer:
        text, stripped_markup = strip_tool_markup(reply.content.strip())
        if stripped_markup:
            log.warning("%s: dropped a textual tool call from the answer", self.name)
        refused: bool | None = None
        if (
            self._settings.json_verdict
            or self._settings.json_thinking
            or self._settings.native_thinking
            or self._settings.thinking != "off"
        ):
            parsed = parse_verdict(text)
            if parsed is None:
                # The only source of `refused` is the verdict field. A provider that ignored the
                # schema leaves `refused=None` and the text as written: reading a refusal out of
                # the prose is the guess this mode does not make.
                log.warning("%s: json verdict missing, reading the text as an answer", self.name)
            else:
                text, refused = parsed

        markers = citation_markers(text)
        citations = resolve_citations(markers, seen, earlier, text=text)[: opts.max_citations]
        if refused:
            citations = []
            text = strip_citation_markers(text).strip() or REFUSAL_FALLBACK
        else:
            text = normalize_citations_in_text(text, citations)

        text = text or EMPTY_ANSWER

        # The reader's copy is laid out where markers resolved (ADR-0078); `text` stays the log.
        return Answer(
            text=text,
            citations=tuple(citations),
            body=answer_body(text, citations),
            grounding="answerer",
            refused=refused,
            attrs={
                "llm_calls": str(stats.llm_calls),
                "history_citations": str(len(earlier)),
                "citations": "model" if citations else "none",
                "tool_markup": "stripped" if stripped_markup else "none",
                "context_overflow": "true" if stats.context_overflow else "false",
                "thinking": thinking_status,
                "verdict": (
                    "json"
                    if (self._settings.json_verdict or self._settings.thinking != "off")
                    else "marker"
                ),
                "prompt_tokens": str(stats.prompt_tokens),
                "completion_tokens": str(stats.completion_tokens),
                "cached_tokens": str(stats.cached_tokens),
                "reasoning_tokens": str(stats.reasoning_tokens),
                "reasoning_chars": str(stats.reasoning_chars),
                "cost_usd": f"{stats.cost_usd:.8f}" if stats.priced else "",
                "list_cost_usd": f"{stats.list_cost_usd:.8f}" if stats.priced else "",
                "model": self._settings.model,
                **selection_attrs(selection),
            },
        )

    def _trace(
        self,
        query: str,
        messages: Sequence[dict[str, Any]],
        reply: Reply,
        answer: Answer,
        seen: Mapping[str, Hit],
    ) -> None:
        """Append one JSONL record in the agent's shape, so runs compare line by line."""
        path = self._settings.trace_path
        if not path:
            return
        record = {
            "query": query,
            "model": self._settings.model,
            "limits": {
                "max_hits": self._settings.max_hits,
                "max_hit_chars": self._settings.max_hit_chars,
                "max_context_chars": self._settings.max_context_chars,
                "max_history_tokens": self._settings.max_history_tokens,
                "max_tokens": self._settings.max_tokens,
            },
            "messages": list(messages),
            "final": {"content": reply.content, "finish_reason": reply.finish_reason},
            "answer": {
                "text": answer.text,
                "citations": [citation.chunk_id for citation in answer.citations],
                "refused": answer.refused,
                "attrs": dict(answer.attrs),
            },
            "seen_chunk_ids": list(seen),
        }
        try:
            append_trace(Path(path).expanduser(), record)
        except OSError as exc:
            log.warning("%s: cannot write trace to %s: %s", self.name, path, exc)


__all__ = ["PlainAnswerer", "parse_verdict"]
