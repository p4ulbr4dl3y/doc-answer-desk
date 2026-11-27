"""PP-OCRv6 on CPU behind the `ocr@1` port; paddle itself is an optional extra."""

from __future__ import annotations

from .engine import (
    LayoutAnalyzer,
    Line,
    LineRecognizer,
    PaddleOcr,
    Region,
    TableParser,
)
from .settings import PaddleSettings

__all__ = [
    "LayoutAnalyzer",
    "Line",
    "LineRecognizer",
    "PaddleOcr",
    "PaddleSettings",
    "Region",
    "TableParser",
]
