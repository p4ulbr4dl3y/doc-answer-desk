"""Match spans and stem-overlap evidence computed once from the core stemmer.

All language-specific stopword vocabularies stay in callers (`services`), keeping this module
vocabulary-free and ASCII-clean per ARCH033 while ensuring server search, citations, and
in-document find share the exact same stemmer and `yo` folding as `snippet.py`.
"""

from __future__ import annotations

import re
from typing import Final

from .snippet import fold_yo, word_stem

_TOKEN_RE: Final = re.compile(r"[^\W_]+", re.UNICODE)
_MIN_QUERY_TOKEN: Final = 2
_MIN_EVIDENCE_TOKEN: Final = 3


def _stem_matches(word: str, stem: str) -> bool:
    """Whether `word` starts with `stem` after `yo` folding."""
    if not stem:
        return False
    folded = fold_yo(word)
    if stem.isdigit():
        return folded == stem
    return folded.startswith(stem) or word_stem(word) == stem


def match_spans(text: str, query: str) -> tuple[tuple[int, int], ...]:
    """Non-overlapping `(start, end)` whole-word spans in `text` matching `query`."""
    if not text or not query:
        return ()
    wanted = {
        word_stem(token)
        for token in _TOKEN_RE.findall(query)
        if len(token) >= _MIN_QUERY_TOKEN and len(word_stem(token)) >= _MIN_QUERY_TOKEN
    }
    if not wanted:
        return ()
    stems = sorted(wanted, key=len, reverse=True)
    spans: list[tuple[int, int]] = []
    for match in _TOKEN_RE.finditer(text):
        word = match.group()
        if len(word) < _MIN_QUERY_TOKEN:
            continue
        if any(_stem_matches(word, stem) for stem in stems):
            spans.append((match.start(), match.end()))
    return tuple(spans)


def matched_terms(text: str, query: str) -> tuple[str, ...]:
    """Unique surface words in `text` matching `query`, longest first."""
    spans = match_spans(text, query)
    if not spans:
        return ()
    seen: dict[str, None] = {}
    for start, end in spans:
        token = text[start:end].casefold()
        seen.setdefault(token, None)
    return tuple(sorted(seen, key=len, reverse=True))


def stem_overlap(
    claim: str,
    fragment: str,
    *,
    stop_stems: frozenset[str] = frozenset(),
    trivial_share: float = 0.9,
) -> tuple[tuple[tuple[int, int], ...], tuple[str, ...], bool, bool]:
    """Compute `(spans, terms, empty, trivial)` of `claim` words found in `fragment`."""
    claim_stems = {
        word_stem(token)
        for token in _TOKEN_RE.findall(claim)
        if len(token) >= _MIN_EVIDENCE_TOKEN and len(word_stem(token)) >= _MIN_EVIDENCE_TOKEN
    } - stop_stems
    if not claim_stems or not fragment:
        return (), (), True, False

    stems = sorted(claim_stems, key=len, reverse=True)
    spans: list[tuple[int, int]] = []
    terms: dict[str, None] = {}
    hit_chars = 0
    total_chars = 0
    for match in _TOKEN_RE.finditer(fragment):
        word = match.group()
        total_chars += len(word)
        if len(word) < _MIN_EVIDENCE_TOKEN:
            continue
        if any(_stem_matches(word, stem) for stem in stems):
            spans.append((match.start(), match.end()))
            terms.setdefault(word.casefold(), None)
            hit_chars += len(word)

    if not spans:
        return (), (), True, False
    trivial = total_chars > 0 and (hit_chars / total_chars) >= trivial_share
    ordered_terms = tuple(sorted(terms, key=len, reverse=True))
    return tuple(spans), ordered_terms, False, trivial


__all__ = [
    "match_spans",
    "matched_terms",
    "stem_overlap",
]
