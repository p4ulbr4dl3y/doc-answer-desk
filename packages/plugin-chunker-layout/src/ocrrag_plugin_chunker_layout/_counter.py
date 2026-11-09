"""Token counting and tokenizer loader."""

from __future__ import annotations

import logging
import math
from pathlib import Path

from tokenizers import Tokenizer

logger = logging.getLogger(__name__)


def _load_tokenizer(path: str) -> Tokenizer | None:
    """Exact counting when the file exists, approximation otherwise.

    Safe loading: wraps Tokenizer.from_file in try/except so a malformed
    tokenizer file falls back to character approximation rather than crashing.
    """
    if not path:
        return None
    candidate = Path(path).expanduser()
    if not candidate.is_file():
        logger.info("tokenizer %s not found, counting tokens by chars_per_token", path)
        return None
    try:
        tok = Tokenizer.from_file(str(candidate))
        tok.no_truncation()
        return tok
    except Exception as exc:
        logger.warning("failed to load tokenizer %s: %s; falling back to approximation", path, exc)
        return None


class _Counter:
    def __init__(self, tokenizer: Tokenizer | None, chars_per_token: float) -> None:
        self._tokenizer = tokenizer
        self._chars_per_token = chars_per_token

    def count(self, text: str) -> int:
        if self._tokenizer is not None:
            return max(1, len(self._tokenizer.encode(text, add_special_tokens=False).ids))
        return max(1, math.ceil(len(text) / self._chars_per_token))


__all__ = ["_Counter", "_load_tokenizer"]
