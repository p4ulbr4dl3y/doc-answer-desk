"""Context assembly: deterministic policy over ranked hits. No I/O, no models.

Everything here is a pure function so it can be unit-tested, versioned and compared
across eval runs. Tuning knobs live in `ContextOptions`.
"""

from __future__ import annotations

import math
from collections.abc import Sequence

from .types import Hit

CHARS_PER_TOKEN = 4
# Cyrillic is denser under BPE tokenizers used by chat models: roughly 2-2.6 chars per
# token against 4 for English. A single constant silently under-counts every Russian
# prompt, which is exactly the corpus this project indexes.
CYRILLIC_CHARS_PER_TOKEN = 2.5


def estimate_tokens(text: str) -> int:
    """Conservative, provider-agnostic estimate. Replace only with a versioned tokenizer.

    Mixed text is weighted per script, so a Russian prompt is not treated as if it were
    English of the same length. The floor stays `len(text) / 4`: the estimate never gets
    smaller than the old Latin-only value, so callers tuned for English keep working.
    """
    if not text:
        return 1
    cyrillic = sum(1 for char in text if "\u0400" <= char <= "\u04ff")
    approximate = (len(text) - cyrillic) / CHARS_PER_TOKEN + cyrillic / CYRILLIC_CHARS_PER_TOKEN
    return max(1, math.ceil(approximate))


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
