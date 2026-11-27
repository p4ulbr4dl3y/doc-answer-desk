"""Registry decorator that wraps cached ports without teaching the pipeline about it.

Wrapping at `Registry.create` keeps `Pipeline` free of measurement hooks (`ARCH007`): the
pipeline sees a plugin that declares the same name and capabilities as the one in the spec.
The embedding and the rerank caches have independent paths, so either can be on alone.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from ocrrag_core import Registry

from .embed_cache import EmbeddingCache
from .rerank_cache import RerankCache


class CachingRegistry(Registry):
    """Registry that decorates `embedder` and `reranker`; every other port is untouched."""

    def __init__(
        self,
        base: Registry,
        embed_path: str | Path | None = None,
        rerank_path: str | Path | None = None,
    ) -> None:
        super().__init__()
        self._base = base
        self._embed_path = Path(embed_path).expanduser() if embed_path is not None else None
        self._rerank_path = Path(rerank_path).expanduser() if rerank_path is not None else None
        self.cache: EmbeddingCache | None = None
        self.rerank_cache: RerankCache | None = None

    def load(self) -> int:
        return self._base.load()

    def register(self, port: str, name: str, factory: Any) -> None:
        self._base.register(port, name, factory)

    def register_instance(self, port: str, plugin: Any) -> None:
        self._base.register_instance(port, plugin)

    def create(self, port: str, name: str) -> Any:
        plugin = self._base.create(port, name)
        if port == "embedder" and self._embed_path is not None:
            self.cache = EmbeddingCache(plugin, self._embed_path)
            return self.cache
        if port == "reranker" and self._rerank_path is not None:
            self.rerank_cache = RerankCache(plugin, self._rerank_path)
            return self.rerank_cache
        return plugin


__all__ = ["CachingRegistry"]
