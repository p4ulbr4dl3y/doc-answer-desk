"""Citations: `[chunk_id]` markers in prose, resolved against what the model actually saw.

Evidence is resolved in two places: the hits of this turn and the citations of earlier
turns. A marker that matches neither is dropped - the model cannot cite a chunk it was
never shown, or an id it invented.
"""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from typing import Final

from ocrrag_core import Citation, Hit, Turn

CITATION_RE: Final = re.compile(r"\[([^\[\]\s]+)\]")
FENCE_RE: Final = re.compile(r"```.*?```", re.DOTALL)
MD_LINK_RE: Final = re.compile(r"\[([^\[\]]*)\]\([^)]*\)")
SNIPPET_CHARS: Final = 280


def citation_markers(text: str) -> list[str]:
    """Chunk markers from prose only: code samples and markdown links are not citations."""
    prose = FENCE_RE.sub(" ", text)
    prose = MD_LINK_RE.sub(r"\1", prose)
    return CITATION_RE.findall(prose)


def citation(hit: Hit) -> Citation:
    chunk = hit.chunk
    return Citation(
        document_id=chunk.document_id,
        chunk_id=chunk.id,
        page_from=chunk.page_from,
        page_to=chunk.page_to,
        snippet=chunk.text[:SNIPPET_CHARS],
        source=hit.source,
        block_ids=chunk.block_ids,
    )


def history_citations(history: Sequence[Turn]) -> dict[str, Citation]:
    """Earlier evidence by chunk id, first occurrence wins."""
    citations: dict[str, Citation] = {}
    for turn in history:
        for item in turn.citations:
            citations.setdefault(item.chunk_id, item)
    return citations


def resolve_citations(
    markers: Sequence[str],
    seen: Mapping[str, Hit],
    history: Mapping[str, Citation] | None = None,
) -> list[Citation]:
    """Markers in prose order, deduplicated, only for chunks the model saw."""
    history = history or {}
    result: list[Citation] = []
    used: set[str] = set()
    for chunk_id in markers:
        if chunk_id in used:
            continue
        hit = seen.get(chunk_id)
        if hit is not None:
            result.append(citation(hit))
            used.add(chunk_id)
        elif chunk_id in history:
            result.append(history[chunk_id])
            used.add(chunk_id)
    return result


__all__ = [
    "CITATION_RE",
    "SNIPPET_CHARS",
    "citation",
    "citation_markers",
    "history_citations",
    "resolve_citations",
]
