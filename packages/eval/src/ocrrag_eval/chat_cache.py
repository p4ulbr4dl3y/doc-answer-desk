"""Chat-completion cache: one exact prompt is generated once per model and body.

The eval harness re-asks every question when only one scenario or one document changed,
and a live Gemma turn costs seconds. This module is a transparent `httpx` transport: the
plugin still builds the same request body, while a hit returns the recorded bytes without
touching the tunnel.

The key is the full request URL plus the canonical JSON body, so a prompt, model, sampling
parameter or schema change is a miss by construction. Only `200` replies are stored: a
`503` from a dropped tunnel must be retried, never replayed. The cache is an eval tool, not
a production layer; final reported numbers should be produced with it disabled or from an
empty directory.
"""

from __future__ import annotations

import hashlib
import json
import logging
import sqlite3
import threading
from pathlib import Path
from typing import Any

import httpx
from ocrrag_core import Spec

log = logging.getLogger(__name__)

HOP_BY_HOP = frozenset(
    {"connection", "content-encoding", "content-length", "keep-alive", "transfer-encoding"}
)


class ChatCacheStats(Spec):
    """What one run did with the cache; printed, never used as a metric."""

    path: str = ""
    calls: int = 0
    hits: int = 0
    misses: int = 0

    @property
    def hit_rate(self) -> float:
        return self.hits / self.calls if self.calls else 0.0


def chat_key(url: str, body: bytes) -> str:
    """Identity of one completion request: URL plus canonical JSON, or raw bytes."""
    try:
        payload = json.loads(body)
        canonical = json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
        raw = canonical.encode()
    except (TypeError, ValueError):
        raw = body
    return hashlib.sha256(f"POST\x00{url}\x00".encode() + raw).hexdigest()


class ChatCacheStore:
    """SQLite table `key -> status, headers, body`, opened once per run."""

    def __init__(self, path: str | Path) -> None:
        self.path = Path(path).expanduser()
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._db = sqlite3.connect(self.path, check_same_thread=False)
        self._lock = threading.Lock()
        self._db.execute("PRAGMA journal_mode=WAL")
        self._db.execute("PRAGMA synchronous=NORMAL")
        self._db.execute(
            "CREATE TABLE IF NOT EXISTS chat ("
            "key TEXT PRIMARY KEY, status INTEGER NOT NULL,"
            "headers TEXT NOT NULL, body BLOB NOT NULL)"
        )
        self._db.commit()

    def lookup(self, key: str) -> tuple[int, dict[str, str], bytes] | None:
        with self._lock:
            row = self._db.execute(
                "SELECT status, headers, body FROM chat WHERE key = ?", (key,)
            ).fetchone()
        if row is None:
            return None
        status, raw_headers, body = row
        try:
            headers = json.loads(raw_headers)
        except (TypeError, ValueError):
            return None
        if not isinstance(headers, dict) or not isinstance(body, bytes):
            return None
        return int(status), {str(k): str(v) for k, v in headers.items()}, body

    def put(self, key: str, status: int, headers: dict[str, str], body: bytes) -> None:
        with self._lock:
            self._db.execute(
                "INSERT OR REPLACE INTO chat (key, status, headers, body) VALUES (?, ?, ?, ?)",
                (key, status, json.dumps(headers, ensure_ascii=False), body),
            )
            self._db.commit()

    def close(self) -> None:
        with self._lock:
            self._db.close()


class ChatCacheTransport(httpx.AsyncBaseTransport):
    """Async transport decorator: cache exact `200` chat completions on disk."""

    def __init__(
        self,
        path: str | Path,
        *,
        inner: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self.store = ChatCacheStore(path)
        self._inner = inner or httpx.AsyncHTTPTransport()
        self._calls = 0
        self._hits = 0
        self._misses = 0
        self._closed = False

    @property
    def stats(self) -> ChatCacheStats:
        return ChatCacheStats(
            path=str(self.store.path),
            calls=self._calls,
            hits=self._hits,
            misses=self._misses,
        )

    async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
        body = await request.aread()
        key = chat_key(str(request.url), body)
        self._calls += 1
        cached = self.store.lookup(key)
        if cached is not None:
            self._hits += 1
            status, headers, payload = cached
            headers["x-eval-cache"] = "hit"
            return httpx.Response(status, headers=headers, content=payload, request=request)

        self._misses += 1
        response = await self._inner.handle_async_request(request)
        payload = await response.aread()
        status = response.status_code
        headers = {
            name: value
            for name, value in response.headers.items()
            if name.lower() not in HOP_BY_HOP
        }
        await response.aclose()
        if status == 200:
            self.store.put(key, status, headers, payload)
        headers["x-eval-cache"] = "miss"
        return httpx.Response(status, headers=headers, content=payload, request=request)

    async def aclose(self) -> None:
        if self._closed:
            return
        self._closed = True
        stats = self.stats
        log.info(
            "chat cache %s: %d calls, %d hits, %d misses (%.0f%%)",
            stats.path,
            stats.calls,
            stats.hits,
            stats.misses,
            stats.hit_rate * 100,
        )
        await self._inner.aclose()
        self.store.close()


def cache_metadata(stats: ChatCacheStats | None) -> dict[str, Any] | None:
    """JSON-friendly cache report for the eval output."""
    if stats is None:
        return None
    return {
        "path": stats.path,
        "calls": stats.calls,
        "hits": stats.hits,
        "misses": stats.misses,
        "hit_rate": round(stats.hit_rate, 4),
    }


__all__ = [
    "ChatCacheStats",
    "ChatCacheStore",
    "ChatCacheTransport",
    "cache_metadata",
    "chat_key",
]
