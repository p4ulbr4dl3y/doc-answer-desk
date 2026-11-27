"""Relevance ranking for corpus search (`sort='relevance'`).

Mirrors the UI picker ranking rule (prefix > word-prefix > substring, primary
display name > secondary filename/heading) so server pagination and palette/picker
search share one ranking implementation.
"""

from __future__ import annotations

import re

from ocrrag_core import DocumentStat, file_label

from ..naming import corpus_name

_WORD_SPLIT_RE = re.compile(r"[\s\-_/.,;:()«»\"']+")


def _tier(text: str, needle: str) -> int:
    lower = text.casefold().strip()
    if not lower or not needle:
        return 3
    if lower.startswith(needle):
        return 0
    for token in _WORD_SPLIT_RE.split(lower):
        if token.startswith(needle):
            return 1
    if needle in lower:
        return 2
    return 3


def relevance_key(stat: DocumentStat, q: str) -> tuple[int, str, str]:
    """Sort key ordering stronger query matches first, then alphabetically by title/id."""
    needle = q.casefold().strip()
    primary = corpus_name(stat)
    if not needle:
        return (0, primary.casefold(), stat.document_id)
    primary_tier = _tier(primary, needle)
    secondary = " ".join(
        part for part in (file_label(stat.source), stat.source_name, stat.heading) if part
    )
    secondary_tier = _tier(secondary, needle)
    if primary_tier <= 2:
        rank = primary_tier * 2
    elif secondary_tier <= 2:
        rank = secondary_tier * 2 + 1
    else:
        rank = 99
    return (rank, primary.casefold(), stat.document_id)


__all__ = ["relevance_key"]
