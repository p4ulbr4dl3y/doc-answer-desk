"""Chat fitting, streaming, and repair helpers for RewriteAnswerer."""

from __future__ import annotations

import logging
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any

from ocrrag_core import (
    AnswerDelta,
    ContextOverflow,
    PermanentError,
    ProgressSink,
)
from ocrrag_lib_llm import ChatClient, Reply, accumulate_stream

from .settings import RewriteSettings

log = logging.getLogger(__name__)

REFUSAL_FALLBACK = "В найденных фрагментах нет ответа на этот вопрос."
EMPTY_ANSWER = "Не удалось сформулировать ответ по найденным фрагментам."
TRUNCATED_MARKER = "\n\n[ответ обрезан по лимиту токенов]"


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


async def chat_fitted(
    client: ChatClient | None,
    settings: RewriteSettings,
    messages: list[dict[str, Any]],
    *,
    history_count: int,
    stats: _Stats,
    progress: ProgressSink | None = None,
    on_token: Any = None,
) -> Reply:
    """Chat once; on a server-side overflow drop history and retry once.

    A provider that rejects the schema is a configuration failure, not something to work
    around: the second, schema-free call used to read a refusal marker out of the prose, and
    that is the one guess this pipeline does not make (ADR-0113).
    """
    try:
        return await chat_call(
            client, settings, messages, stats=stats, progress=progress, on_token=on_token
        )
    except ContextOverflow as exc:
        if history_count == 0:
            raise PermanentError(f"rewrite: prompt does not fit the window: {exc}") from exc
        log.warning("rewrite: context overflow, dropping dialogue history: %s", exc)
        del messages[1 : 1 + history_count]
        stats.context_overflow = True
        return await chat_call(
            client, settings, messages, stats=stats, progress=progress, on_token=on_token
        )


async def chat_call(
    client: ChatClient | None,
    settings: RewriteSettings,
    messages: Sequence[dict[str, Any]],
    *,
    stats: _Stats,
    max_tokens: int | None = None,
    progress: ProgressSink | None = None,
    on_token: Any = None,
) -> Reply:
    if client is None:
        raise PermanentError("rewrite: answer() called before setup()")
    stats.llm_calls += 1
    if on_token is not None:

        def _emit(delta_text: str) -> None:
            on_token(delta_text)
            if progress is not None and not settings.json_verdict:
                progress(AnswerDelta(text=delta_text))

        reply = await accumulate_stream(
            client.complete_stream(
                messages,
                temperature=settings.temperature,
                max_tokens=max_tokens or settings.max_tokens,
            ),
            _emit,
        )
    else:
        reply = await client.complete(
            messages,
            temperature=settings.temperature,
            max_tokens=max_tokens or settings.max_tokens,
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
