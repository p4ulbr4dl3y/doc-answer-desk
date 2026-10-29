"""Conformance suites: every plugin of a port must pass these.

A plugin that skips them is not mergeable, because the core relies on this contract and
never on a concrete implementation name.
"""

from __future__ import annotations

from .chunker import check_chunker
from .embedder import check_embedder
from .lexical import check_lexical
from .ocr import check_ocr
from .plugin import check_plugin_identity
from .store import check_store

__all__ = [
    "check_chunker",
    "check_embedder",
    "check_lexical",
    "check_ocr",
    "check_plugin_identity",
    "check_store",
]
