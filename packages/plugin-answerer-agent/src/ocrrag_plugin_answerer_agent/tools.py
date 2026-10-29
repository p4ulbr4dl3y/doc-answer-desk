"""The only tool: search through the core's SearchFn facade.

No store access, no second index, no reranking here. The tool validates model arguments,
calls the facade and formats hits compactly so a 40-hit retrieval does not flood the
context window. Scores are deliberately omitted: after reranking they are logits, and
after fusion they are RRF constants - the order already carries the ranking.
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import Annotated, Any, Final

from ocrrag_core import Hit, SearchFn, Spec, StoreFilter
from pydantic import Field

SEARCH_TOOL_NAME = "search_documents"
EMPTY_RESULT = (
    "Результатов нет. Попробуй более широкий запрос или ответь по уже показанным фрагментам."
)
MAX_QUERY_CHARS = 512
MAX_DOCUMENT_IDS = 20
MAX_DOCUMENT_ID_CHARS = 128

SEARCH_TOOL: Final[dict[str, Any]] = {
    "type": "function",
    "function": {
        "name": SEARCH_TOOL_NAME,
        "description": (
            "Гибридный поиск по корпусу документов. Возвращает чанки с chunk_id, "
            "документом, страницами и текстом. Используй chunk_id для цитирования. "
            "Не повторяй один и тот же запрос: результаты уже есть в диалоге."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "query": {
                    "type": "string",
                    "minLength": 1,
                    "maxLength": MAX_QUERY_CHARS,
                    "description": "Поисковый запрос: вопрос или его переформулировка.",
                },
                "k": {
                    "type": "integer",
                    "minimum": 1,
                    "maximum": 40,
                    "description": (
                        "Сколько чанков запросить. Итоговое число может быть меньше после реранка."
                    ),
                },
                "document_ids": {
                    "type": "array",
                    "maxItems": MAX_DOCUMENT_IDS,
                    "items": {"type": "string", "maxLength": MAX_DOCUMENT_ID_CHARS},
                    "description": "Ограничить поиск этими документами.",
                },
            },
            "required": ["query"],
        },
    },
}

DocumentId = Annotated[str, Field(min_length=1, max_length=MAX_DOCUMENT_ID_CHARS)]


class SearchArgs(Spec):
    query: str = Field(min_length=1, max_length=MAX_QUERY_CHARS)
    k: int = Field(default=8, ge=1, le=40)
    document_ids: tuple[DocumentId, ...] = Field(default=(), max_length=MAX_DOCUMENT_IDS)


def normalize_query(query: str) -> str:
    """Cache key for duplicate detection: case and whitespace do not make a new query."""
    return " ".join(query.casefold().split())


def format_hits(hits: Sequence[Hit], *, max_chars: int) -> str:
    """One block per hit. Stable order: the facade already ranked them."""
    if not hits:
        return EMPTY_RESULT
    blocks = []
    for hit in hits:
        text = hit.chunk.text
        if len(text) > max_chars:
            text = text[:max_chars] + "..."
        blocks.append(
            f"[{hit.chunk.id}] document={hit.chunk.document_id} "
            f"pages={hit.chunk.page_from}-{hit.chunk.page_to}\n{text}"
        )
    return "\n\n".join(blocks)


async def run_search(
    search: SearchFn,
    args: SearchArgs,
    *,
    max_hit_chars: int,
    max_total_chars: int,
) -> tuple[str, list[Hit]]:
    flt = StoreFilter(document_ids=args.document_ids) if args.document_ids else None
    hits = list(await search(args.query, args.k, flt))
    text = format_hits(hits, max_chars=max_hit_chars)
    if len(text) > max_total_chars:
        text = text[: max(0, max_total_chars - 20)].rstrip() + "\n... (обрезано)"
    return text, hits


__all__ = [
    "EMPTY_RESULT",
    "SEARCH_TOOL",
    "SEARCH_TOOL_NAME",
    "SearchArgs",
    "format_hits",
    "normalize_query",
    "run_search",
]
