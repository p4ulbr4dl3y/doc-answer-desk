"""PP-OCRv6 on CPU behind the `ocr@1` port; paddle itself is an optional extra."""

from __future__ import annotations

from .engine import Line, LineRecognizer, PaddleOcr
from .settings import PaddleSettings

__all__ = ["Line", "LineRecognizer", "PaddleOcr", "PaddleSettings"]
