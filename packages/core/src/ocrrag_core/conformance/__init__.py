"""Conformance suites: every plugin of a port must pass these.

A plugin that skips them is not mergeable, because the core relies on this contract and
never on a concrete implementation name.
"""

from __future__ import annotations

from .answerer import check_answerer
from .chunker import check_chunker
from .connector import check_connector
from .contextualizer import check_contextualizer
from .embedder import check_embedder
from .lexical import check_lexical
from .ocr import check_ocr
from .plugin import check_plugin_identity
from .reranker import check_reranker
from .retriever import check_retriever
from .store import check_store

__all__ = [
    "check_answerer",
    "check_chunker",
    "check_connector",
    "check_contextualizer",
    "check_embedder",
    "check_lexical",
    "check_ocr",
    "check_plugin_identity",
    "check_reranker",
    "check_retriever",
    "check_store",
]
