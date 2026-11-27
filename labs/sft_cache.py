"""Disk cache for chat completions: a re-run must cost nothing and repeat itself.

The provider's prefix cache is server-side and out of our control: it pays only when the
prompt starts with bytes it has already seen, and it expires on their clock. This cache is
local, keyed by the whole request, and never expires - which is what a dataset builder
needs when the same 750 questions are regenerated three times because a filter changed.

A hit returns the stored content with zero billed tokens: the money was already spent on
the run that filled the cache. `calls.jsonl` records the `would_cost` separately, so the
price of a full build stays visible even when the build itself is free.
"""

from __future__ import annotations

import hashlib
import json
import logging
import sqlite3
import time
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

import sft_runs
from ocrrag_lib_llm import ChatClient, Reply, Usage

log = logging.getLogger(__name__)

PATH = Path("~/.cache/ocrrag/sft/llm_cache.sqlite").expanduser()
_stats: dict[str, float] = {
    "hit": 0,
    "miss": 0,
    "saved_prompt": 0,
    "saved_completion": 0,
    "billed_usd": 0.0,
    "list_usd": 0.0,
}
_sink: Any = None

_COLUMNS = (
    ("reasoning", "text not null default ''"),
    ("cached_tokens", "integer not null default 0"),
    ("reasoning_tokens", "integer not null default 0"),
    ("cost_usd", "real"),
    ("list_cost_usd", "real"),
)


def _log(payload: dict[str, Any]) -> None:
    if _sink is not None:
        _sink(payload)


def stats() -> dict[str, float]:
    return dict(_stats)


class Cache:
    """One SQLite file. Old files are widened in place: their rows were paid for."""

    def __init__(self, path: Path = PATH) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        self._db = sqlite3.connect(path)
        self._db.execute(
            "create table if not exists reply ("
            "key text primary key, content text not null, "
            "prompt_tokens integer not null, completion_tokens integer not null, "
            "created real not null)"
        )
        columns = {row[1] for row in self._db.execute("pragma table_info(reply)")}
        for name, ddl in _COLUMNS:
            if name not in columns:
                self._db.execute(f"alter table reply add column {name} {ddl}")
        self._db.commit()

    def get(self, key: str) -> dict[str, Any] | None:
        row = self._db.execute(
            "select content, reasoning, prompt_tokens, completion_tokens, cached_tokens, "
            "reasoning_tokens, cost_usd, list_cost_usd from reply where key = ?",
            (key,),
        ).fetchone()
        if row is None:
            return None
        return {
            "content": row[0],
            "reasoning": row[1],
            "prompt_tokens": row[2],
            "completion_tokens": row[3],
            "cached_tokens": row[4],
            "reasoning_tokens": row[5],
            "cost_usd": row[6],
            "list_cost_usd": row[7],
        }

    def put(self, key: str, reply: Reply) -> None:
        usage = reply.usage
        self._db.execute(
            "insert or replace into reply (key, content, reasoning, prompt_tokens, "
            "completion_tokens, cached_tokens, reasoning_tokens, cost_usd, list_cost_usd, "
            "created) values (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                key,
                reply.content,
                reply.reasoning,
                usage.prompt_tokens if usage else 0,
                usage.completion_tokens if usage else 0,
                usage.cached_tokens if usage else 0,
                usage.reasoning_tokens if usage else 0,
                usage.cost_usd if usage else None,
                usage.list_cost_usd if usage else None,
                time.time(),
            ),
        )
        self._db.commit()


def set_sink(sink: Any) -> None:
    """Every call goes to the run log: latency, usage, cache flag, prompt shape."""
    global _sink
    _sink = sink


def _describe(client: ChatClient, messages: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    return {
        "model": client._model,
        "reasoning_effort": client._extra_body.get("reasoning_effort"),
        "prompt_chars": sum(len(str(m.get("content", ""))) for m in messages),
        "prompt_head": str(messages[0].get("content", ""))[:200] if messages else "",
        "prompt_tail": str(messages[-1].get("content", ""))[-300:] if messages else "",
    }


def install(path: Path = PATH) -> Cache:
    """Wrap `ChatClient.complete` once; a cached reply skips the network entirely."""
    cache = Cache(path)
    original = ChatClient.complete
    if getattr(original, "_cached", False):
        return cache

    async def complete(
        self: ChatClient, messages: Sequence[Mapping[str, Any]], **kwargs: Any
    ) -> Reply:
        payload = {
            "model": self._model,
            "extra": self._extra_body,
            "messages": list(messages),
            "tools": kwargs.get("tools"),
            "temperature": kwargs.get("temperature"),
            "max_tokens": kwargs.get("max_tokens"),
        }
        key = hashlib.sha256(json.dumps(payload, sort_keys=True, default=str).encode()).hexdigest()
        started = time.time()
        hit = cache.get(key)
        if hit is not None:
            _stats["hit"] += 1
            _stats["saved_prompt"] += hit["prompt_tokens"]
            _stats["saved_completion"] += hit["completion_tokens"]
            _stats["list_usd"] += hit["list_cost_usd"] or 0.0
            _log(
                {
                    "tag": sft_runs.current_tag(),
                    "cached": True,
                    "latency_s": round(time.time() - started, 3),
                    "prompt_sha": key[:16],
                    **_describe(self, messages),
                    "prompt_tokens": 0,
                    "completion_tokens": 0,
                    "cost_usd": hit["cost_usd"],
                    "list_cost_usd": hit["list_cost_usd"],
                    "response": hit["content"],
                    "reasoning": hit["reasoning"],
                    "would_cost": {
                        "prompt_tokens": hit["prompt_tokens"],
                        "completion_tokens": hit["completion_tokens"],
                        "cached_tokens": hit["cached_tokens"],
                        "reasoning_tokens": hit["reasoning_tokens"],
                        "cost_usd": hit["cost_usd"],
                        "list_cost_usd": hit["list_cost_usd"],
                    },
                }
            )
            # A hit bills nothing, but it is not free: the tokens were paid on the run that filled
            # the cache. Reporting 0 across the board put `cost_usd: ""` on all 1356 dataset rows
            # while $6.25 had been spent - the spend existed only in this sqlite file. So the
            # provider's numbers ride along in the cost fields, while prompt/completion stay 0 so
            # a build total still means "spent by this build".
            usage = (
                Usage(
                    prompt_tokens=0,
                    completion_tokens=0,
                    cached_tokens=hit["cached_tokens"],
                    reasoning_tokens=hit["reasoning_tokens"],
                    cost_usd=hit["cost_usd"],
                    list_cost_usd=hit["list_cost_usd"],
                ),
            )

        reply = await original(self, messages, **kwargs)
        usage = reply.usage
        _stats["miss"] += 1
        _stats["billed_usd"] += (usage.cost_usd or 0.0) if usage else 0.0
        _stats["list_usd"] += (usage.list_cost_usd or 0.0) if usage else 0.0
        cache.put(key, reply)
        _log(
            {
                "tag": sft_runs.current_tag(),
                "cached": False,
                "latency_s": round(time.time() - started, 3),
                "prompt_sha": key[:16],
                **_describe(self, messages),
                "prompt_tokens": usage.prompt_tokens if usage else 0,
                "completion_tokens": usage.completion_tokens if usage else 0,
                "cached_tokens": usage.cached_tokens if usage else 0,
                "reasoning_tokens": usage.reasoning_tokens if usage else 0,
                "cost_usd": usage.cost_usd if usage else None,
                "list_cost_usd": usage.list_cost_usd if usage else None,
                "response": reply.content,
                "reasoning": reply.reasoning,
                "finish_reason": reply.finish_reason,
            }
        )
        return reply

    complete._cached = True  # type: ignore[attr-defined]
    ChatClient.complete = complete  # type: ignore[method-assign]
    log.info("cache installed at %s", path)
    return cache


__all__ = ["Cache", "install", "set_sink", "stats"]
