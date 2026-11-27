"""Embedder plugin over a local llama.cpp server. No torch, no sentence-transformers."""

from __future__ import annotations

from .embedder import GigaEmbedder
from .settings import DEFAULT_QUERY_INSTRUCTION, GigaSettings

__all__ = ["DEFAULT_QUERY_INSTRUCTION", "GigaEmbedder", "GigaSettings"]
