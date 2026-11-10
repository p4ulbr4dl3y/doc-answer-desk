"""Single-shot answerer: retrieval once, one chat call, no tools.

ADR-0004 makes the mode a pipeline config, not a core branch: this plugin is the plain half
next to the agent loop. It never reads `deps["search"]`, so "one retrieval, no second
search" is a property of the code rather than a setting somebody can flip.

Grounding is strict (ADR-0010): a citation must match a block that reached the prompt, and
a refusal must carry the `ОТКАЗ:` marker or, in `json_verdict` mode, the `refusal` field of
the structured reply. Both are read through `ocrrag_lib_answer`, the same helpers the agent
uses, so the two modes cannot drift apart on what counts as evidence.
"""

from __future__ import annotations

import json
import logging
import threading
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
    answer_body,
    append_history,
    citation_markers,
    has_denial,
    history_citations,
    normalize_citations_in_text,
    opens_with_denial,
    parse_verdict,
    refusal,
    resolve_citations,
    select_hits,
    strip_citation_markers,
    strip_tool_markup,
    user_message,
)
from ocrrag_lib_llm import ChatClient, Reply, accumulate_stream
from pydantic import BaseModel

from .settings import PlainSettings, served_system_prompt

log = logging.getLogger(__name__)

# Trace appends come from many turns; one lock keeps JSONL lines whole even when two
# pipelines share a file. Evaluation asks questions sequentially, so contention is nil.
_TRACE_LOCK = threading.Lock()

REFUSAL_FALLBACK = "В найденных фрагментах нет ответа на этот вопрос."
EMPTY_ANSWER = "Не удалось сформулировать ответ по найденным фрагментам."
REPAIR_PROMPT = "Ответ обрезан по лимиту токенов. Сформулируй его короче, сохранив факты и цитаты."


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
    verdict_fallback: bool = False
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
        self._textual: ChatClient | None = None

    async def setup(self, config: BaseModel, deps: PluginDeps) -> None:
        # `deps` is deliberately unread: the plain mode has nothing to search with, so a
        # spec that wires one retrieval cannot turn it into a loop.
        self._settings = PlainSettings.model_validate(config)
        # The grammar travels in the body like any other provider switch, so nothing below needs
        # to know whether the shape is enforced or merely requested.
        body = {**self._settings.extra_body, **self._settings.response_format}
        self._client = ChatClient(
            self._settings.base_url,
            model=self._settings.model,
            api_key=self._settings.api_key,
            headers=self._settings.headers,
            extra_body=body,
            timeout_s=self._settings.timeout_s,
            retry_attempts=self._settings.retry_attempts,
            retry_backoff_s=self._settings.retry_backoff_s,
            transport=self._transport,
        )
        # The provider can withdraw `response_format` mid-flight ("this response_format
        # type is unavailable now"), and the schema travels in `extra_body`, so the way
        # back to a text marker is a second client without it.
        textual_body = dict(body)
        if self._settings.json_verdict and "response_format" in textual_body:
            textual_body.pop("response_format")
            self._textual = ChatClient(
                self._settings.base_url,
                model=self._settings.model,
                api_key=self._settings.api_key,
                headers=self._settings.headers,
                extra_body=textual_body,
                timeout_s=self._settings.timeout_s,
                retry_attempts=self._settings.retry_attempts,
                retry_backoff_s=self._settings.retry_backoff_s,
                transport=self._transport,
            )

    async def aclose(self) -> None:
        client, self._client = self._client, None
        textual, self._textual = self._textual, None
        for open_client in (client, textual):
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

        shown_text, shown = select_hits(
            hits,
            max_hits=self._settings.max_hits,
            max_hit_chars=self._settings.max_hit_chars,
            max_chars=self._settings.max_context_chars,
        )
        seen = {hit.chunk.id: hit for hit in shown}
        earlier = history_citations(opts.history)
        system = served_system_prompt(self._settings)
        messages: list[dict[str, Any]] = [{"role": "system", "content": system}]
        append_history(messages, opts.history, max_tokens=self._settings.max_history_tokens)
        history_count = len(messages) - 1
        messages.append({"role": "user", "content": user_message(query, shown_text)})

        stats = _Stats()
        # Structured output is one JSON object: streaming its deltas would show the listener
        # braces and field names, so the answer arrives whole in `AnswerCompleted`.
        progress = None if self._settings.json_verdict else opts.progress
        reply = await self._chat_fitted(
            messages, history_count=history_count, stats=stats, progress=progress
        )
        if reply.finish_reason == "length" and self._settings.repair_truncated:
            repaired = await self._repair(messages, reply, stats=stats)
            if repaired.content.strip():
                reply = repaired

        answer = self._finish(reply, seen, earlier, opts, stats, hits=hits)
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
    ) -> Reply:
        """Chat once; on a server-side overflow drop history and retry once.

        Fragments are already bounded by `max_context_chars`, so dialogue history is the
        only part that can be cut without losing the evidence the answer must cite.
        """
        try:
            return await self._chat(messages, stats=stats, progress=progress)
        except ContextOverflow as exc:
            if history_count == 0:
                raise PermanentError(f"{self.name}: prompt does not fit the window: {exc}") from exc
            log.warning("%s: context overflow, dropping dialogue history: %s", self.name, exc)
            del messages[1 : 1 + history_count]
            stats.context_overflow = True
            return await self._chat(messages, stats=stats, progress=progress)
        except PermanentError as exc:
            if not (self._settings.json_verdict and self._textual is not None):
                raise
            if "response_format" not in str(exc).lower():
                raise
            # Measured on the provider: about one answer in thirty hit this 400, and every
            # one of them would have been a failed request. The marker path is already the
            # fallback for a provider that ignores the schema; here it is the fallback for
            # a provider that rejects it. Streaming stays off: the client is the textual one,
            # and `parse_verdict` turns the marker into `refused`.
            log.warning(
                "%s: provider rejected the JSON schema, retrying as text: %s", self.name, exc
            )
            stats.verdict_fallback = True
            return await self._chat(messages, stats=stats, progress=None, textual=True)

    async def _chat(
        self,
        messages: Sequence[dict[str, Any]],
        *,
        stats: _Stats,
        max_tokens: int | None = None,
        progress: ProgressSink | None = None,
        textual: bool = False,
    ) -> Reply:
        client = self._textual if textual else self._client
        if client is None:
            raise PermanentError(f"{self.name}: answer() called before setup()")
        stats.llm_calls += 1
        if progress is None:
            reply = await client.complete(
                messages,
                temperature=self._settings.temperature,
                max_tokens=max_tokens or self._settings.max_tokens,
            )
        else:
            # Only the first call streams: a repair after a truncated answer would append
            # a second beginning to text the listener has already shown. The final
            # `AnswerCompleted` carries the repaired answer as a whole.
            reply = await accumulate_stream(
                client.complete_stream(
                    messages,
                    temperature=self._settings.temperature,
                    max_tokens=max_tokens or self._settings.max_tokens,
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
        return reply

    async def _repair(
        self,
        messages: Sequence[dict[str, Any]],
        reply: Reply,
        *,
        stats: _Stats,
    ) -> Reply:
        """One retry with more room, mirroring the agent: a cut answer needs space, not less."""
        repair_tokens = min(max(self._settings.max_tokens, 512) * 2, 4096)
        return await self._chat(
            [
                *messages,
                {"role": "assistant", "content": reply.content},
                {"role": "user", "content": REPAIR_PROMPT},
            ],
            stats=stats,
            max_tokens=repair_tokens,
        )

    def _finish(
        self,
        reply: Reply,
        seen: Mapping[str, Hit],
        earlier: Mapping[str, Citation],
        opts: AnswerOptions,
        stats: _Stats,
        hits: Sequence[Hit] = (),
    ) -> Answer:
        text, stripped_markup = strip_tool_markup(reply.content.strip())
        if stripped_markup:
            log.warning("%s: dropped a textual tool call from the answer", self.name)
        truncated = reply.finish_reason == "length"
        verdict: bool | None = None
        if (
            self._settings.json_verdict
            or self._settings.json_thinking
            or self._settings.native_thinking
        ):
            parsed = parse_verdict(text)
            if parsed is None:
                # A provider can ignore `response_format`; the marker path still works.
                log.warning("%s: json verdict missing, falling back to the text marker", self.name)
            else:
                text, verdict = parsed
        denied = refusal(text)
        # A body with resolving citations is an answer, not a refusal: models sometimes
        # open with `ОТКАЗ:` and then cite the very chunk that answers the question. The
        # structured verdict outranks that guess in both directions: a chunk quoted next to
        # "no data here" must not turn the refusal into a grounded answer.
        markers = citation_markers(denied if denied is not None else text)
        citations = resolve_citations(markers, seen, earlier, text=denied or text)[
            : opts.max_citations
        ]
        if denied is not None:
            if has_denial(denied) or not citations:
                refused = True
                citations = []
                text = strip_citation_markers(denied).strip() or REFUSAL_FALLBACK
            else:
                refused = False
                text = normalize_citations_in_text(denied, seen, citations)
        elif not citations and (opens_with_denial(text) or not hits):
            refused = True
            citations = []
            text = strip_citation_markers(text).strip() or REFUSAL_FALLBACK
        else:
            refused = False
            text = normalize_citations_in_text(text, seen, citations)

        if verdict:
            refused = True
            citations = []
            # A refusal cannot cite, and a marker left in the text points at a citation the
            # reader will never be shown (`citations` is dropped above).
            body = strip_citation_markers(text)
            text = body.removeprefix("ОТКАЗ:").removeprefix("ОТКАЗ：").strip() or REFUSAL_FALLBACK

        if not text:
            text = EMPTY_ANSWER

        # The reader's copy is laid out where the markers were resolved (ADR-0078): a number
        # instead of a hash, invented markers dropped. `text` stays the log.
        return Answer(
            text=text,
            citations=tuple(citations),
            body=answer_body(text, citations),
            grounding="answerer",
            refused=refused,
            truncated=truncated,
            attrs={
                "llm_calls": str(stats.llm_calls),
                "history_citations": str(len(earlier)),
                "citations": "model" if citations else "none",
                # Truncation is the typed flag; the fact is recorded for the log, not glued
                # into the sentence a person is reading.
                "truncation": "marker" if truncated else "none",
                "tool_markup": "stripped" if stripped_markup else "none",
                "context_overflow": "true" if stats.context_overflow else "false",
                "verdict": (
                    "text-fallback"
                    if stats.verdict_fallback
                    else "json"
                    if self._settings.json_verdict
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
                "truncated": answer.truncated,
                "attrs": dict(answer.attrs),
            },
            "seen_chunk_ids": list(seen),
        }
        try:
            _append_trace(Path(path).expanduser(), record)
        except OSError as exc:
            log.warning("%s: cannot write trace to %s: %s", self.name, path, exc)


def _append_trace(path: Path, record: Mapping[str, Any]) -> None:
    """One line per turn, written whole; `OSError` is the caller's to report."""
    line = json.dumps(record, ensure_ascii=False) + "\n"
    path.parent.mkdir(parents=True, exist_ok=True)
    with _TRACE_LOCK, path.open("a", encoding="utf-8") as file:
        file.write(line)


__all__ = ["PlainAnswerer", "parse_verdict"]
