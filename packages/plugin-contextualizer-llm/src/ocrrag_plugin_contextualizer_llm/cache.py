"""Content-addressed context cache: memory in front, an optional sqlite file behind.

The file is what makes two eval runs comparable: the model is asked once per
(document window, chunk) pair, so prefixes cannot drift between runs and a rerun after a
crash does not pay for the work again. Without a path the cache lives in memory only,
which is enough for a single ingest.
"""

from __future__ import annotations

import sqlite3
from pathlib import Path
from typing import Final

import anyio
from ocrrag_core import ConfigError

SCHEMA: Final = "CREATE TABLE IF NOT EXISTS context (key TEXT PRIMARY KEY, value TEXT NOT NULL)"


class ContextCache:
    """`dict` in front, `sqlite` behind when a path is configured.

    SQLite is blocking, so every call goes through a worker thread and a lock keeps two
    chunks from opening the same file at once.
    """

    def __init__(self, path: str = "") -> None:
        self._path = Path(path) if path else None
        self._memory: dict[str, str] = {}
        self._ready = False
        self._lock = anyio.Lock()

    async def get(self, key: str) -> str | None:
        cached = self._memory.get(key)
        if cached is not None:
            return cached
        if self._path is None:
            return None
        async with self._lock:
            value = await anyio.to_thread.run_sync(self._read, key)
        if value is not None:
            self._memory[key] = value
        return value

    async def put(self, key: str, value: str) -> None:
        self._memory[key] = value
        if self._path is None:
            return
        async with self._lock:
            await anyio.to_thread.run_sync(self._write, key, value)

    async def aclose(self) -> None:
        self._memory.clear()

    # --- blocking sqlite, always called from a worker thread ----------------

    def _connect(self) -> sqlite3.Connection:
        path = self._path
        if path is None:
            # `get`/`put` never reach here on a memory-only cache; a future refactor that
            # does must still fail with a type the core can classify, not a builtin.
            raise ConfigError("context cache has no file")
        path.parent.mkdir(parents=True, exist_ok=True)
        connection = sqlite3.connect(path, timeout=30.0)
        if not self._ready:
            connection.execute(SCHEMA)
            connection.commit()
            self._ready = True
        return connection

    def _read(self, key: str) -> str | None:
        connection = self._connect()
        try:
            row = connection.execute("SELECT value FROM context WHERE key = ?", (key,)).fetchone()
        finally:
            connection.close()
        return str(row[0]) if row else None

    def _write(self, key: str, value: str) -> None:
        connection = self._connect()
        try:
            connection.execute(
                "INSERT INTO context (key, value) VALUES (?, ?) "
                "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
                (key, value),
            )
            connection.commit()
        finally:
            connection.close()


__all__ = ["ContextCache"]
