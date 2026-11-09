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


async def chat_fitted(
    client: ChatClient | None,
    textual: ChatClient | None,
    settings: RewriteSettings,
    messages: list[dict[str, Any]],
    *,
    history_count: int,
    stats: _Stats,
    progress: ProgressSink | None = None,
    on_token: Any = None,
) -> Reply:
    try:
        return await chat_call(
            client, textual, settings, messages, stats=stats, progress=progress, on_token=on_token
        )
    except ContextOverflow as exc:
        if history_count == 0:
            raise PermanentError(f"rewrite: prompt does not fit the window: {exc}") from exc
        log.warning("rewrite: context overflow, dropping dialogue history: %s", exc)
        del messages[1 : 1 + history_count]
        stats.context_overflow = True
        return await chat_call(
            client, textual, settings, messages, stats=stats, progress=progress, on_token=on_token
        )
    except PermanentError as exc:
        if not (settings.json_verdict and textual is not None):
            raise
        if "response_format" not in str(exc).lower():
            raise
        log.warning("rewrite: provider rejected the JSON schema, retrying as text: %s", exc)
        stats.verdict_fallback = True
        return await chat_call(
            client,
            textual,
            settings,
            messages,
            stats=stats,
            progress=None,
            on_token=on_token,
            textual_mode=True,
        )


async def chat_call(
    client: ChatClient | None,
    textual: ChatClient | None,
    settings: RewriteSettings,
    messages: Sequence[dict[str, Any]],
    *,
    stats: _Stats,
    max_tokens: int | None = None,
    progress: ProgressSink | None = None,
    on_token: Any = None,
    textual_mode: bool = False,
) -> Reply:
    target_client = textual if textual_mode else client
    if target_client is None:
        raise PermanentError("rewrite: answer() called before setup()")
    stats.llm_calls += 1
    if on_token is not None:

        def _emit(delta_text: str) -> None:
            on_token(delta_text)
            if progress is not None and not settings.json_verdict:
                progress(AnswerDelta(text=delta_text))

        reply = await accumulate_stream(
            target_client.complete_stream(
                messages,
                temperature=settings.temperature,
                max_tokens=max_tokens or settings.max_tokens,
            ),
            _emit,
        )
    else:
        reply = await target_client.complete(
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


async def repair_answer(
    client: ChatClient | None,
    textual: ChatClient | None,
    settings: RewriteSettings,
    messages: Sequence[dict[str, Any]],
    reply: Reply,
    *,
    stats: _Stats,
) -> Reply:
    repair_tokens = min(max(settings.max_tokens, 512) * 2, 4096)
    return await chat_call(
        client,
        textual,
        settings,
        [
            *messages,
            {"role": "assistant", "content": reply.content},
            {"role": "user", "content": REPAIR_PROMPT},
        ],
        stats=stats,
        max_tokens=repair_tokens,
    )
