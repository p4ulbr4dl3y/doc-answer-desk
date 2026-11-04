"""Reranker score cache: one `(query, chunk)` pair is scored once per model.

A cross-encoder score is a function of the pair, not of the document alone, so the key is
the pair. The cache pays off where the same pair is scored twice: a second agent pass over
an overlapping pool, an A/B run over the same candidates, a repeated question. Scores are
exact - the same weights and server flags return the same logit - so a cached run ranks
bit-for-bit like an uncached one and the eval snapshot stays comparable.

The decorator keeps the inner plugin's identity (`name`, `protocol_version`, settings model,
capabilities): the pipeline and the store namespace never see the cache. Only `rerank`
changes. Ordering is reproduced locally with the same tie-break the real plugins use
(equal scores keep arrival order): sorting on the server or by `chunk.id` instead would
change ranks that the original run kept.
"""

from __future__ import annotations

import hashlib
import math
import sqlite3
from collections.abc import Iterable, Sequence
from pathlib import Path
from typing import Any, cast, get_args

from ocrrag_core import (
    Capabilities,
    Hit,
    PermanentError,
    RerankOptions,
    ScoreKind,
    Spec,
)
from ocrrag_core.ports import PluginDeps
from pydantic import BaseModel

from .embed_cache import cache_scope

SCORE_KINDS = frozenset(get_args(ScoreKind))


class RerankCacheStats(Spec):
    """What one run did with the cache; printed, never used as a metric."""

    path: str = ""
    scope: str = ""
    pairs: int = 0
    hits: int = 0
    misses: int = 0

    @property
    def hit_rate(self) -> float:
        return self.hits / self.pairs if self.pairs else 0.0


def pair_key(query: str, text: str) -> str:
    """Cache key of one scored pair: the same chunk with another query is another score."""
    return hashlib.sha256(f"{query}\x00{text}".encode()).hexdigest()


class RerankCacheStore:
    """SQLite table `(scope, key) -> score, kind`, opened once per run."""

    def __init__(self, path: str | Path) -> None:
        self.path = Path(path).expanduser()
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._db = sqlite3.connect(self.path)
        self._db.execute("PRAGMA journal_mode=WAL")
        self._db.execute("PRAGMA synchronous=NORMAL")
        self._db.execute(
            "CREATE TABLE IF NOT EXISTS rerank_scores ("
            "scope TEXT NOT NULL, key TEXT NOT NULL, score REAL NOT NULL,"
            "kind TEXT NOT NULL, PRIMARY KEY (scope, key))"
        )
        self._db.commit()

    def lookup(self, scope: str, keys: Sequence[str]) -> dict[str, tuple[float, ScoreKind]]:
        found: dict[str, tuple[float, ScoreKind]] = {}
        unique = list(dict.fromkeys(keys))
        for start in range(0, len(unique), 500):  # stay under SQLite's variable limit
            batch = unique[start : start + 500]
            placeholders = ",".join("?" * len(batch))
            rows = self._db.execute(
                f"SELECT key, score, kind FROM rerank_scores"
                f" WHERE scope = ? AND key IN ({placeholders})",
                (scope, *batch),
            )
            for key, score, kind in rows:
                parsed = _decode(score, kind)
                if parsed is not None:
                    found[key] = parsed
        return found

    def store_many(self, scope: str, rows: Iterable[tuple[str, tuple[float, ScoreKind]]]) -> int:
        payload = [(scope, key, float(score), str(kind)) for key, (score, kind) in rows]
        if not payload:
            return 0
        self._db.executemany(
            "INSERT OR REPLACE INTO rerank_scores (scope, key, score, kind) VALUES (?, ?, ?, ?)",
            payload,
        )
        self._db.commit()
        return len(payload)

    def close(self) -> None:
        self._db.close()


class RerankCache:
    """`Reranker` decorator: score only the pairs the cache has not seen.

    `name`, `protocol_version`, `settings_model` and `capabilities` are the inner plugin's
    on purpose: the pipeline and `derive_namespace` must not be able to tell a cached run
    from a plain one.
    """

    def __init__(self, inner: Any, path: str | Path) -> None:
        self.inner = inner
        self.name: str = inner.name
        self.protocol_version: str = inner.protocol_version
        self.settings_model: type[BaseModel] = inner.settings_model
        self.capabilities: Capabilities = inner.capabilities
        self._path = Path(path).expanduser()
        self._store: RerankCacheStore | None = None
        self._scope = ""
        self._pairs = 0
        self._hits = 0
        self._misses = 0

    @property
    def stats(self) -> RerankCacheStats:
        return RerankCacheStats(
            path=str(self._path),
            scope=self._scope,
            pairs=self._pairs,
            hits=self._hits,
            misses=self._misses,
        )

    async def setup(self, config: BaseModel, deps: PluginDeps) -> None:
        """Set the inner plugin up first, then pin the cache to the space it declared."""
        await self.inner.setup(config, deps)
        self._scope = cache_scope(config, self.inner)
        self._store = RerankCacheStore(self._path)

    async def aclose(self) -> None:
        try:
            await self.inner.aclose()
        finally:
            if self._store is not None:
                self._store.close()

    async def rerank(self, query: str, hits: Sequence[Hit], opts: RerankOptions) -> list[Hit]:
        items = list(hits)
        if not items or opts.top_n <= 0:
            return []
        store = self._need_store()
        keys = [pair_key(query, hit.chunk.text) for hit in items]
        cached = store.lookup(self._scope, keys)

        # Deduplicate inside the request: boilerplate repeats, the model should see it once.
        pending: dict[str, Hit] = {}
        for key, hit in zip(keys, items, strict=True):
            if key not in cached:
                pending.setdefault(key, hit)

        fresh: dict[str, tuple[float, ScoreKind]] = {}
        if pending:
            # `top_n` caps output only, so asking for every miss is safe and lets the cache
            # keep scores for the whole pool, not just the window the caller wanted.
            budget = opts.model_copy(update={"top_n": len(pending)})
            scored = await self.inner.rerank(query, list(pending.values()), budget)
            for hit in scored:
                fresh[pair_key(query, hit.chunk.text)] = (hit.score, hit.score_kind)
            if set(fresh) != set(pending):
                raise PermanentError(
                    f"rerank cache for {self.inner.name!r}: got {len(fresh)} scores"
                    f" for {len(pending)} pairs"
                )
            store.store_many(self._scope, fresh.items())

        missing = sum(1 for key in keys if key not in cached)
        self._pairs += len(items)
        self._hits += len(items) - missing
        self._misses += missing

        merged = [
            (cached[key] if key in cached else fresh[key], index, hit)
            for index, (key, hit) in enumerate(zip(keys, items, strict=True))
        ]
        merged.sort(key=lambda entry: (-entry[0][0], entry[1]))
        return [
            hit.model_copy(update={"score": score, "score_kind": kind})
            for (score, kind), _, hit in merged[: opts.top_n]
        ]

    def _need_store(self) -> RerankCacheStore:
        if self._store is None:
            raise PermanentError(f"rerank cache for {self.inner.name!r} was used before setup")
        return self._store


def _decode(score: object, kind: object) -> tuple[float, ScoreKind] | None:
    """`None` for a damaged row: a non-finite score or an unknown kind is a miss, not a crash."""
    if not isinstance(kind, str) or kind not in SCORE_KINDS:
        return None
    if isinstance(score, bool) or not isinstance(score, int | float):
        return None
    value = float(score)
    if not math.isfinite(value):
        return None
    return value, cast(ScoreKind, kind)


__all__ = [
    "RerankCache",
    "RerankCacheStats",
    "RerankCacheStore",
    "pair_key",
]
