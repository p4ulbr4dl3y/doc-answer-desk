"""The only tool: search through the core's SearchFn facade.

No store access, no second index, no reranking here. The tool validates model arguments,
calls the facade and formats hits compactly so a 40-hit retrieval does not flood the
context window.
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any

from ocrrag_core import Hit, SearchFn, Spec, StoreFilter
from pydantic import Field

SEARCH_TOOL_NAME = "search_documents"

SEARCH_TOOL: dict[str, Any] = {
    "type": "function",
    "function": {
        "name": SEARCH_TOOL_NAME,
        "description": (
            "Гибридный поиск по корпусу документов. Возвращает чанки с chunk_id, "
            "страницами и текстом. Используй chunk_id для цитирования."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "query": {
                    "type": "string",
                    "description": "Поисковый запрос: вопрос или его переформулировка.",
                },
                "k": {
                    "type": "integer",
                    "minimum": 1,
                    "maximum": 40,
                    "description": "Сколько чанков вернуть.",
                },
                "document_ids": {
                    "type": "array",
                    "items": {"type": "string"},
                    "description": "Ограничить поиск этими документами.",
                },
            },
            "required": ["query"],
        },
    },
}


class SearchArgs(Spec):
    query: str = Field(min_length=1)
    k: int = Field(default=8, ge=1, le=40)
    document_ids: tuple[str, ...] = ()


def format_hits(hits: Sequence[Hit], *, max_chars: int) -> str:
    """One block per hit. Stable order: the facade already ranked them."""
    blocks = []
    for hit in hits:
        text = hit.chunk.text
        if len(text) > max_chars:
            text = text[:max_chars] + "..."
        blocks.append(
            f"[{hit.chunk.id}] document={hit.chunk.document_id} "
            f"pages={hit.chunk.page_from}-{hit.chunk.page_to} "
            f"score={hit.score:.4f} ({hit.score_kind})\n{text}"
        )
    return "\n\n".join(blocks)


async def run_search(
    search: SearchFn,
    args: SearchArgs,
    *,
    max_hit_chars: int,
) -> tuple[str, list[Hit]]:
    flt = StoreFilter(document_ids=args.document_ids) if args.document_ids else None
    hits = list(await search(args.query, args.k, flt))
    return format_hits(hits, max_chars=max_hit_chars), hits


__all__ = ["SEARCH_TOOL", "SEARCH_TOOL_NAME", "SearchArgs", "format_hits", "run_search"]
