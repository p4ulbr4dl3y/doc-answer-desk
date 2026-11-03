"""Layout-aware block chunker plugin (`ocrrag.chunker`: layout)."""

from __future__ import annotations

from ocrrag_lib_layout import DEFAULT_GAP_RATIO, reading_order

from .chunker import DEFAULT_DROP_TYPES, LayoutChunker, LayoutSettings

__all__ = [
    "DEFAULT_DROP_TYPES",
    "DEFAULT_GAP_RATIO",
    "LayoutChunker",
    "LayoutSettings",
    "reading_order",
]
