"""Per-turn counters: what the loop spent, so the answer can carry it out.

Owned by the loop, read by `answers`. It is a plain mutable dataclass on purpose: a turn
accumulates these across dozens of calls and builds an immutable `Answer` once at the end.
"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass
class Stats:
    llm_calls: int = 0
    tool_calls: int = 0
    tool_calls_rejected: int = 0
    searches: int = 0
    duplicate_searches: int = 0
    prompt_tokens: int = 0
    completion_tokens: int = 0
    cached_tokens: int = 0
    reasoning_tokens: int = 0
    reasoning_chars: int = 0
    cost_usd: float = 0.0
    list_cost_usd: float = 0.0
    priced: bool = False
    token_scale: float = 1.0
    deadline_hit: bool = False
    # How many chat rounds ran: only a searcher reports it, because only a searcher's answer is
    # read as "the window was ready after N rounds".
    steps_taken: int = 0


__all__ = ["Stats"]
