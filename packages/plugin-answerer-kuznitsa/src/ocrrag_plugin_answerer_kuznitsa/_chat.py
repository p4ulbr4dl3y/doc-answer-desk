"""Chat fitting and token accounting helpers for `KuznitsaAnswerer`."""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any

from ocrrag_core import AnswerDelta, ContextOverflow, PermanentError, ProgressSink
from ocrrag_lib_llm import ChatClient, Reply, accumulate_stream

from .settings import KuznitsaSettings

log = logging.getLogger(__name__)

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
    settings: KuznitsaSettings,
    messages: list[dict[str, Any]],
    *,
    history_count: int,
    stats: _Stats,
    progress: ProgressSink | None = None,
    on_token: Any = None,
) -> Reply:
    """Send chat completion; on context overflow drop history once and retry."""
    try:
        return await chat_call(
            client, settings, messages, stats=stats, progress=progress, on_token=on_token
        )
    except ContextOverflow as exc:
        if history_count == 0:
            raise PermanentError(f"kuznitsa: prompt does not fit the window: {exc}") from exc
        log.warning("kuznitsa: context overflow, dropping dialogue history: %s", exc)
        del messages[1 : 1 + history_count]
        stats.context_overflow = True
        return await chat_call(
            client, settings, messages, stats=stats, progress=progress, on_token=on_token
        )


def _word_chunks(text: str, size: int) -> list[str]:
    """Split text into pieces of at most `size` characters, joining back exactly.

    Word boundaries are preferred, so the screen never shows a half-word longer
    than it must; a word longer than `size` is cut by characters. Spaces travel
    with the pieces, so `"".join(chunks) == text` always holds.
    """
    import re

    tokens = re.findall(r"\S+|\s+", text)
    chunks: list[str] = []
    current = ""
    for token in tokens:
        while len(token) > size:
            if current:
                chunks.append(current)
                current = ""
            chunks.append(token[:size])
            token = token[size:]
        if not token:
            continue
        if current and len(current) + len(token) > size:
            chunks.append(current)
            current = token
        else:
            current += token
    if current:
        chunks.append(current)
    return chunks


async def emit_typewriter(progress: ProgressSink | None, text: str, cps: float) -> None:
    """Replay the finished answer as small paced deltas; a no-op when disabled.

    `KuznitsaAnswerer` decides in JSON (`json_verdict`), so its token stream never
    reaches the screen: the verdict must not leak. The finished text is what the
    reader should see typed. Paced pieces carry text only and join back to `text`
    exactly; a disabled `cps` emits nothing and the answer still arrives whole in
    `AnswerCompleted`.
    """
    if progress is None or cps <= 0 or not text:
        return
    tick_s = 0.05
    per_tick = max(1, round(cps * tick_s))
    for piece in _word_chunks(text, per_tick):
        progress(AnswerDelta(text=piece))
        await asyncio.sleep(tick_s)


async def chat_call(
    client: ChatClient | None,
    settings: KuznitsaSettings,
    messages: Sequence[dict[str, Any]],
    *,
    stats: _Stats,
    max_tokens: int | None = None,
    progress: ProgressSink | None = None,
    on_token: Any = None,
) -> Reply:
    if client is None:
        raise PermanentError("kuznitsa: answer() called before setup()")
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
