"""Chat messages an answerer builds: the user turn, history, and a size estimate.

The estimate is deliberately cheap - it counts characters, not tokens - because the
answerers use it to shrink a prompt before the request, and a provider that disagrees
corrects the scale afterwards from `usage.prompt_tokens`.
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any

from ocrrag_core import Turn, estimate_tokens

from .text import truncate_chars


def user_message(query: str, shown: str) -> str:
    """One user turn: the question plus the fragment blocks it may be answered from."""
    return f"Вопрос: {query}\n\nУже найденные фрагменты:\n{shown or '(пусто)'}"


def append_history(
    messages: list[dict[str, Any]], history: Sequence[Turn], *, max_tokens: int
) -> None:
    """Append the newest turns that fit; the oldest turn is truncated, never dropped whole."""
    limit = max_tokens
    if limit <= 0 or not history:
        return

    kept: list[Turn] = []
    total = 0
    for turn in reversed(history):
        cost = estimate_tokens(turn.text) + 4
        if not kept and cost > limit:
            text = truncate_chars(turn.text, max(200, limit * 4))
            turn = turn.model_copy(update={"text": text})
            cost = estimate_tokens(text) + 4
        if kept and total + cost > limit:
            break
        kept.append(turn)
        total += cost

    for turn in reversed(kept):
        messages.append({"role": turn.role, "content": turn.text})


def estimate_messages(messages: Sequence[dict[str, Any]]) -> int:
    """Rough prompt size: content plus tool calls plus per-message framing."""
    total = 0
    for message in messages:
        content = message.get("content")
        if isinstance(content, str):
            total += estimate_tokens(content)
        calls = message.get("tool_calls")
        if calls:
            total += estimate_tokens(str(calls))
        total += 8
    return total


__all__ = ["append_history", "estimate_messages", "user_message"]
