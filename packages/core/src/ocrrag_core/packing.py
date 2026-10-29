"""Context assembly: deterministic policy over ranked hits. No I/O, no models.

Everything here is a pure function so it can be unit-tested, versioned and compared
across eval runs. Tuning knobs live in `ContextOptions`.
"""

from __future__ import annotations

from collections.abc import Sequence

from .types import Hit

CHARS_PER_TOKEN = 4


def estimate_tokens(text: str) -> int:
    """Cheap, provider-agnostic estimate. Replace only with a versioned tokenizer."""
    return max(1, (len(text) + CHARS_PER_TOKEN - 1) // CHARS_PER_TOKEN)


def dedupe_by_document(hits: Sequence[Hit], max_per_document: int) -> list[Hit]:
    """Keep at most N chunks per document, preserving rank order."""
    if max_per_document <= 0:
        return list(hits)
    seen: dict[str, int] = {}
    kept: list[Hit] = []
    for hit in hits:
        doc_id = hit.chunk.document_id
        count = seen.get(doc_id, 0)
        if count >= max_per_document:
            continue
        seen[doc_id] = count + 1
        kept.append(hit)
    return kept


def reorder_for_context(hits: Sequence[Hit]) -> list[Hit]:
    """Put strongest hits at the edges, weakest in the middle ("lost in the middle").

    rank 0 -> first, rank 1 -> last, rank 2 -> second, ...
    """
    front: list[Hit] = []
    back: list[Hit] = []
    for index, hit in enumerate(hits):
        (front if index % 2 == 0 else back).append(hit)
    return front + back[::-1]


def pack(hits: Sequence[Hit], *, max_per_document: int, reorder: bool) -> list[Hit]:
    packed = dedupe_by_document(hits, max_per_document)
    return reorder_for_context(packed) if reorder and len(packed) > 2 else packed
