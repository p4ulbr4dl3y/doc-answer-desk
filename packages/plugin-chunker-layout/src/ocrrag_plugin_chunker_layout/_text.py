"""Russian text processing: dehyphenation, sentence splitting, grapheme-safe cuts, packing."""

from __future__ import annotations

import hashlib
import re
import unicodedata
from collections.abc import Sequence

from ._counter import _Counter

WORD_RE = re.compile(r"\S+\s*")
DIGITS_RE = re.compile(r"\d+")

DEHYPHEN_RE = re.compile(r"([a-zA-Zа-яёА-ЯЁ]{2,})[-\xad]\s*\n\s*([a-zA-Zа-яёА-ЯЁ]{2,})")
SENTENCE_BOUND_RE = re.compile(r"([.!?…]+[\"»'”)]*)(\s+)")


def dehyphenate_text(text: str) -> str:
    """Merge OCR hyphenated words across line breaks without domain dictionaries."""
    return DEHYPHEN_RE.sub(r"\1\2", text)


def split_sentences(text: str) -> list[str]:
    """Universal typographical sentence splitter based on Unicode rules.

    Splits after `[.!?…]+\\s+` when followed by an uppercase letter, protecting:
    1. Single-letter initials (e.g. `A.`, `И.`, `Б.`).
    2. Acronyms/abbreviations with internal dots without spaces (e.g. `e.g.`, `т.д.`).
    3. Numbered lists or digits (e.g. `1. `, `2. `).
    """
    splits: list[int] = []
    for match in SENTENCE_BOUND_RE.finditer(text):
        bound_end = match.end(2)
        if bound_end >= len(text):
            continue

        next_ch = text[bound_end]
        if not next_ch.isupper():
            continue

        # Look back to the token before punctuation
        preceding = text[: match.start(1)]
        word_match = re.search(r"([^\s.!?…]+)$", preceding)
        if not word_match:
            continue
        token = word_match.group(1)

        # 1. Single letter initial (e.g. "А.", "A.", "x.")
        if len(token) == 1 and token.isalpha():
            continue

        # 2. Acronym or chained abbreviation with dots (e.g. "e.g.", "т.д.", "U.S.")
        if "." in token:
            continue

        # 3. Leading numbers (e.g. "1. ")
        if token.isdigit():
            continue

        splits.append(bound_end)

    if not splits:
        return [text]

    sentences: list[str] = []
    prev = 0
    for idx in splits:
        sentences.append(text[prev:idx])
        prev = idx
    if prev < len(text):
        sentences.append(text[prev:])
    return sentences
    return [s for s in sentences if s]


def _graphemes(text: str) -> list[str]:
    """Grapheme clusters: keeps combining Unicode marks attached to base characters."""
    clusters: list[str] = []
    for ch in text:
        if clusters and unicodedata.category(ch).startswith("M"):
            clusters[-1] += ch
        else:
            clusters.append(ch)
    return clusters


def _pack_pieces(
    pieces: Sequence[str], budget: int, counter: _Counter, max_chars: int = 0
) -> list[str]:
    """Linear O(N) greedy concatenation of ordered pieces.

    A piece is never broken here. Tracks character and estimated token counts to avoid
    quadratic counter.count() calls on every piece. Checks exact counter only when approaching
    the token budget.
    """
    if not pieces:
        return []
    parts: list[str] = []
    current: list[str] = []
    current_chars = 0
    estimated_tokens = 0

    for piece in pieces:
        p_len = len(piece)
        p_tokens = counter.count(piece)
        candidate_chars = current_chars + p_len

        # Fast path check for max_chars
        if current and max_chars > 0 and candidate_chars > max_chars:
            parts.append("".join(current))
            current = [piece]
            current_chars = p_len
            estimated_tokens = p_tokens
            continue

        # Check token budget
        if current:
            # If conservatively below budget, accumulate without calling counter.count()
            if estimated_tokens + p_tokens < budget - 8 and (
                max_chars <= 0 or candidate_chars <= max_chars
            ):
                current.append(piece)
                current_chars = candidate_chars
                estimated_tokens += p_tokens
                continue

            # Approaching or exceeding budget: verify exact count
            candidate = "".join(current) + piece
            if counter.count(candidate) > budget or (max_chars > 0 and len(candidate) > max_chars):
                parts.append("".join(current))
                current = [piece]
                current_chars = p_len
                estimated_tokens = p_tokens
                continue

        current.append(piece)
        current_chars = candidate_chars
        estimated_tokens += p_tokens

    if current:
        parts.append("".join(current))
    return parts


def _split_text(
    text: str, budget: int, counter: _Counter, chars_per_token: float, max_chars: int = 0
) -> list[str]:
    """Lines, then sentences, then words, then characters: structural first, never inside a word."""
    by_lines = _pack_pieces(text.splitlines(keepends=True), budget, counter, max_chars)
    if all(
        counter.count(part) <= budget and (max_chars <= 0 or len(part) <= max_chars)
        for part in by_lines
    ):
        return by_lines

    sentences = split_sentences(text)
    if len(sentences) > 1:
        by_sentences = _pack_pieces(sentences, budget, counter, max_chars)
        if all(
            counter.count(part) <= budget and (max_chars <= 0 or len(part) <= max_chars)
            for part in by_sentences
        ):
            return by_sentences

    by_words = _pack_pieces(WORD_RE.findall(text), budget, counter, max_chars)
    if all(
        counter.count(part) <= budget and (max_chars <= 0 or len(part) <= max_chars)
        for part in by_words
    ):
        return by_words

    # Pathological input: grapheme clusters, combining marks kept attached
    clusters = _graphemes(text)
    limit = max(1, int(budget * chars_per_token))
    if max_chars > 0:
        limit = min(limit, max_chars)
    while limit > 1:
        pieces: list[str] = []
        cur: list[str] = []
        cur_len = 0
        for cluster in clusters:
            if cur and cur_len + len(cluster) > limit:
                pieces.append("".join(cur))
                cur = [cluster]
                cur_len = len(cluster)
            else:
                cur.append(cluster)
                cur_len += len(cluster)
        if cur:
            pieces.append("".join(cur))
        if all(
            counter.count(piece) <= budget and (max_chars <= 0 or len(piece) <= max_chars)
            for piece in pieces
        ):
            return pieces
        limit //= 2
    return clusters


def _normalised(text: str) -> str:
    """Boilerplate identity: case, spacing and the current page number do not matter."""
    return DIGITS_RE.sub("#", " ".join(text.lower().split()))


def _chunk_id(document_id: str, order: int) -> str:
    return hashlib.sha1(f"{document_id}:{order}".encode()).hexdigest()[:16]


__all__ = [
    "DEHYPHEN_RE",
    "DIGITS_RE",
    "WORD_RE",
    "_chunk_id",
    "_graphemes",
    "_normalised",
    "_pack_pieces",
    "_split_text",
    "dehyphenate_text",
    "split_sentences",
]
