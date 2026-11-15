"""Token counting: exact by the embedder's vocabulary, or characters when the spec says so.

There is no third mode. `max_tokens` is a contract with the embedder, so a chunker that cannot
count cannot know whether a chunk fits, and refusing to start is the only honest answer.
"""

from __future__ import annotations

import logging
import math
from pathlib import Path

from ocrrag_core.errors import PermanentError
from tokenizers import Tokenizer

logger = logging.getLogger(__name__)


def _load_tokenizer(path: str) -> Tokenizer:
    """The embedder's own tokenizer, or a refusal that names the path.

    A missing or malformed file is a configuration error, not a reason to approximate: the old
    `len(text)/chars_per_token` fallback made a Cyrillic chunk roughly twice the budget
    (BPE gives ~2 chars/token there) while the accompanying log line stayed invisible in
    production. A spec that genuinely wants character counting leaves `tokenizer_path` empty
    and sets `chars_per_token`; that explicit choice is honoured by `_counter_for`.
    """
    candidate = Path(path).expanduser()
    if not candidate.is_file():
        raise PermanentError(
            f"chunker: tokenizer file not found: {candidate} (tokenizer_path={path!r}). "
            "Point tokenizer_path at the embedder's tokenizer.json; to count by characters "
            "instead, clear tokenizer_path and set chars_per_token"
        )
    try:
        tokenizer = Tokenizer.from_file(str(candidate))
    except Exception as exc:
        raise PermanentError(
            f"chunker: cannot load tokenizer {candidate} (tokenizer_path={path!r}): {exc}. "
            "Counting without it would silently break the token budget"
        ) from exc
    tokenizer.no_truncation()
    return tokenizer


class _Counter:
    """Counts tokens exactly when a tokenizer is set, by characters when the spec asked for it."""

    def __init__(self, tokenizer: Tokenizer | None, chars_per_token: float | None) -> None:
        self._tokenizer = tokenizer
        self._chars_per_token = chars_per_token

    @property
    def chars_per_token(self) -> float | None:
        """The declared character ratio, `None` when the count comes from the tokenizer."""
        return self._chars_per_token

    def count(self, text: str) -> int:
        if self._tokenizer is not None:
            return max(1, len(self._tokenizer.encode(text, add_special_tokens=False).ids))
        if self._chars_per_token is not None:
            return max(1, math.ceil(len(text) / self._chars_per_token))
        raise PermanentError(
            "chunker: token counter is not configured: the spec named neither a tokenizer nor "
            "chars_per_token, and counting by guess is refused. Call setup() with a spec that "
            "sets one of them"
        )


def _counter_for(tokenizer_path: str, chars_per_token: float | None) -> _Counter:
    """The counter this spec asked for, or a refusal. Never a silent fallback.

    Precedence is by presence, not by luck: a named tokenizer must load (a stale path is a
    configuration error, not a reason to switch modes), and characters are counted only when the
    spec leaves `tokenizer_path` empty and sets `chars_per_token`.
    """
    if tokenizer_path:
        return _Counter(_load_tokenizer(tokenizer_path), chars_per_token)
    if chars_per_token is not None:
        logger.info(
            "chunker: tokenizer_path is empty, counting characters at chars_per_token=%s "
            "(an explicit choice in the spec)",
            chars_per_token,
        )
        return _Counter(None, chars_per_token)
    raise PermanentError(
        "chunker: the spec sets neither tokenizer_path nor chars_per_token, and the token "
        "budget is a contract with the embedder, so counting by guess is refused. Set "
        "tokenizer_path to the embedder's tokenizer.json, or set chars_per_token explicitly "
        "to count by characters"
    )


__all__ = ["_Counter", "_counter_for", "_load_tokenizer"]
