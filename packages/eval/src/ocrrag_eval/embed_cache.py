"""Embedding cache: the corpus is embedded once, every later run reuses the vectors.

An eval run re-ingests the same corpus for every configuration, so without a cache each
A/B/C comparison pays the full CPU cost of the embedder again. The cache is a transparent
decorator over the built `embedder` plugin: it keeps the inner `name` and `dim`, so the
store namespace is bit-for-bit the namespace of an uncached run, and only `embed` changes.

Keyed by the embedding space (`scope`), the `kind` (`query` and `document` never share a
vector) and the exact text. SQLite, stdlib only: eval is a single-process harness, and a
file next to the snapshots is easier to inspect and delete than a service. An entry is
trusted only if its width matches `dim`; a damaged row is a miss, never a crash.
"""

from __future__ import annotations

import hashlib
import json
import sqlite3
import struct
from collections.abc import Iterable, Sequence
from pathlib import Path
from typing import Any

from ocrrag_core import (
    Capabilities,
    Embedding,
    EmbedFailed,
    EmbedKind,
    EmbedOptions,
    Registry,
    Spec,
)
from ocrrag_core.ports import PluginDeps
from pydantic import BaseModel


class EmbedCacheStats(Spec):
    """What one run did with the cache; printed, never used as a metric."""

    path: str = ""
    scope: str = ""
    texts: int = 0
    hits: int = 0
    misses: int = 0

    @property
    def hit_rate(self) -> float:
        return self.hits / self.texts if self.texts else 0.0


def cache_scope(config: BaseModel, plugin: Any) -> str:
    """Identity of the embedding space: plugin, its version, its config and its width.

    Two models with the same `dim` are still two spaces, so the model name (part of the
    stage config) has to be in the key. The scope is deliberately not the store namespace:
    the cache survives a chunker change, which is the point of reusing it.
    """
    payload = {
        "plugin": plugin.name,
        "protocol": plugin.protocol_version,
        "dim": int(getattr(plugin, "dim", 0)),
        "config": config.model_dump(mode="json"),
        "capabilities": plugin.capabilities.model_dump(mode="json"),
    }
    encoded = json.dumps(payload, sort_keys=True, ensure_ascii=False, default=str).encode()
    return hashlib.sha256(encoded).hexdigest()[:16]


def text_key(kind: EmbedKind, text: str) -> str:
    """Cache key of one text: `kind` is part of it, an asymmetric model proves why."""
    return hashlib.sha256(f"{kind}\x00{text}".encode()).hexdigest()


class EmbeddingCacheStore:
    """SQLite table `(scope, key) -> dim, vector`, opened once per run."""

    def __init__(self, path: str | Path) -> None:
        self.path = Path(path).expanduser()
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._db = sqlite3.connect(self.path)
        self._db.execute("PRAGMA journal_mode=WAL")
        self._db.execute("PRAGMA synchronous=NORMAL")
        self._db.execute(
            "CREATE TABLE IF NOT EXISTS embeddings ("
            "scope TEXT NOT NULL, key TEXT NOT NULL, dim INTEGER NOT NULL,"
            "vector BLOB NOT NULL, PRIMARY KEY (scope, key))"
        )
        self._db.commit()

    def lookup(self, scope: str, keys: Sequence[str]) -> dict[str, Embedding]:
        found: dict[str, Embedding] = {}
        unique = list(dict.fromkeys(keys))
        for start in range(0, len(unique), 500):  # stay under SQLite's variable limit
            batch = unique[start : start + 500]
            placeholders = ",".join("?" * len(batch))
            rows = self._db.execute(
                f"SELECT key, dim, vector FROM embeddings"
                f" WHERE scope = ? AND key IN ({placeholders})",
                (scope, *batch),
            )
            for key, dim, blob in rows:
                vector = _decode(blob, dim)
                if vector is not None:
                    found[key] = vector
        return found

    def store_many(self, scope: str, rows: Iterable[tuple[str, Embedding]]) -> int:
        payload = [(scope, key, len(vector), _encode(vector)) for key, vector in rows if vector]
        if not payload:
            return 0
        self._db.executemany(
            "INSERT OR REPLACE INTO embeddings (scope, key, dim, vector) VALUES (?, ?, ?, ?)",
            payload,
        )
        self._db.commit()
        return len(payload)

    def close(self) -> None:
        self._db.close()


class EmbeddingCache:
    """`Embedder` decorator: answer from the cache, embed only what is missing.

    `name` and `dim` are the inner plugin's on purpose: `derive_namespace` builds the store
    namespace from them, and a cached run must score the very same index as a plain run.
    """

    def __init__(self, inner: Any, path: str | Path) -> None:
        self.inner = inner
        self.name: str = inner.name
        self.protocol_version: str = inner.protocol_version
        self.settings_model: type[BaseModel] = inner.settings_model
        self.capabilities: Capabilities = inner.capabilities
        self.dim: int = inner.dim
        self._path = Path(path).expanduser()
        self._store: EmbeddingCacheStore | None = None
        self._scope = ""
        self._texts = 0
        self._hits = 0
        self._misses = 0

    @property
    def stats(self) -> EmbedCacheStats:
        return EmbedCacheStats(
            path=str(self._path),
            scope=self._scope,
            texts=self._texts,
            hits=self._hits,
            misses=self._misses,
        )

    async def setup(self, config: BaseModel, deps: PluginDeps) -> None:
        """Set the inner plugin up first, then pin the cache to the space it declared."""
        await self.inner.setup(config, deps)
        self._scope = cache_scope(config, self.inner)
        self._store = EmbeddingCacheStore(self._path)

    async def embed(
        self,
        texts: Sequence[str],
        opts: EmbedOptions,
        *,
        kind: EmbedKind = "document",
    ) -> list[Embedding]:
        if not texts:
            return []
        store = self._need_store()
        keys = [text_key(kind, text) for text in texts]
        cached = store.lookup(self._scope, keys)
        missing = [(key, text) for key, text in zip(keys, texts, strict=True) if key not in cached]

        # Deduplicate inside the batch: a corpus repeats boilerplate, an API call should not.
        pending: dict[str, str] = {}
        for key, text in missing:
            pending.setdefault(key, text)
        fresh: dict[str, Embedding] = {}
        if pending:
            vectors = await self.inner.embed(list(pending.values()), opts, kind=kind)
            if len(vectors) != len(pending):
                raise EmbedFailed(
                    f"{self.inner.name} returned {len(vectors)} vectors for {len(pending)} texts"
                )
            fresh = dict(zip(pending, vectors, strict=True))
            store.store_many(self._scope, fresh.items())

        self._texts += len(texts)
        self._hits += len(texts) - len(missing)
        self._misses += len(missing)
        result: list[Embedding] = []
        for key in keys:
            vector = cached.get(key)
            if vector is None:
                vector = fresh[key]
            result.append(vector)
        return result

    async def aclose(self) -> None:
        try:
            await self.inner.aclose()
        finally:
            if self._store is not None:
                self._store.close()

    def _need_store(self) -> EmbeddingCacheStore:
        if self._store is None:
            raise EmbedFailed(f"embed cache for {self.inner.name!r} was used before setup")
        return self._store


class CachingRegistry(Registry):
    """Registry that decorates the embedder stage with a cache and leaves the rest alone.

    Wrapping at `create` keeps `Pipeline` free of measurement hooks: the pipeline sees a
    plugin that declares the same name, width and capabilities as the one in the spec.
    """

    def __init__(self, base: Registry, path: str | Path) -> None:
        super().__init__()
        self._base = base
        self._path = Path(path).expanduser()
        self.cache: EmbeddingCache | None = None

    def load(self) -> int:
        return self._base.load()

    def register(self, port: str, name: str, factory: Any) -> None:
        self._base.register(port, name, factory)

    def register_instance(self, port: str, plugin: Any) -> None:
        self._base.register_instance(port, plugin)

    def create(self, port: str, name: str) -> Any:
        plugin = self._base.create(port, name)
        if port != "embedder":
            return plugin
        self.cache = EmbeddingCache(plugin, self._path)
        return self.cache


def _encode(vector: Embedding) -> bytes:
    return struct.pack(f"<{len(vector)}f", *vector)


def _decode(blob: bytes, dim: int) -> Embedding | None:
    """`None` for a damaged row: a wrong width is a cache miss, not a crash."""
    if dim <= 0 or len(blob) != dim * 4:
        return None
    return struct.unpack(f"<{dim}f", blob)


__all__ = [
    "CachingRegistry",
    "EmbedCacheStats",
    "EmbeddingCache",
    "EmbeddingCacheStore",
    "cache_scope",
    "text_key",
]
