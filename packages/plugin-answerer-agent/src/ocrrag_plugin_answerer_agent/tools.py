"""The only tool: search through the core's SearchFn facade.

No store access, no second index, no reranking here. The tool validates model arguments,
calls the facade and formats hits compactly so a 40-hit retrieval does not flood the
context window. Scores are deliberately omitted: after reranking they are logits, and
after fusion they are RRF constants - the order already carries the ranking.
"""

from __future__ import annotations

from collections.abc import Sequence
from copy import deepcopy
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
# No brackets: `[...]` is the citation marker and `[...обрезано]` would look like one.
TRUNCATION_MARKER = "\n... (обрезано)"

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


def search_tool(*, max_k: int) -> dict[str, Any]:
    """The tool schema with `k` capped at the configured fan-out.

    `k` is how many chunks the model is shown, not how many are reranked: the facade
    always gets the wide `search_candidates` pool. A cap keeps one search from returning
    forty blocks the model did not ask for and cannot cite usefully.
    """
    tool = deepcopy(SEARCH_TOOL)
    k = tool["function"]["parameters"]["properties"]["k"]
    k["maximum"] = max_k
    k["description"] = (
        f"Сколько чанков запросить, от 1 до {max_k}. "
        "Итоговое число может быть меньше после реранка."
    )
    return tool


def _cut_at_boundary(text: str, limit: int) -> str:
    """Truncate at a line or block boundary, so a table row and a heading stay whole."""
    if len(text) <= limit:
        return text
    budget = limit - len(TRUNCATION_MARKER)
    if budget <= 0:
        return text[:limit]
    head = text[:budget]
    floor = max(0, budget // 2)
    cut = max(head.rfind("\n"), head.rfind("</tr>"), head.rfind("</table>"))
    if cut < floor:
        cut = head.rfind(" ", floor)
    if cut < floor:
        cut = budget
    return head[:cut].rstrip() + TRUNCATION_MARKER


def format_hits(hits: Sequence[Hit], *, max_chars: int) -> str:
    """One block per hit. Stable order: the facade already ranked them.

    A long chunk is cut at a block boundary and marked `(обрезано)`: the model must know
    that it sees a prefix, not the whole fragment.
    """
    if not hits:
        return EMPTY_RESULT
    blocks = []
    for hit in hits:
        text = _cut_at_boundary(hit.chunk.text, max_chars)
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
    candidates: int | None = None,
) -> tuple[str, list[Hit]]:
    # Reranking can only reorder what dense retrieval returned: ask for a wider pool and
    # show the model only the top `k`, otherwise a chunk that dense ranks 9-40 is lost
    # before the reranker sees it.
    want = max(args.k, candidates or args.k)
    flt = StoreFilter(document_ids=args.document_ids) if args.document_ids else None
    hits = list(await search(args.query, want, flt))[: args.k]
    # Share the result budget across hits instead of letting the first blocks eat it all:
    # with k=8 and a flat 6000 chars the model saw four chunks and three empty headers.
    header_chars = 110
    per_hit = max_hit_chars
    if hits:
        per_hit = min(max_hit_chars, max(200, max_total_chars // len(hits) - header_chars))
    text = format_hits(hits, max_chars=per_hit)
    text = _cut_at_boundary(text, max_total_chars) if len(text) > max_total_chars else text
    return text, hits


__all__ = [
    "EMPTY_RESULT",
    "SEARCH_TOOL",
    "SEARCH_TOOL_NAME",
    "TRUNCATION_MARKER",
    "SearchArgs",
    "format_hits",
    "normalize_query",
    "run_search",
    "search_tool",
]
