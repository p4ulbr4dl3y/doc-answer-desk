"""The tools a searcher calls: retrieval, and the decision to stop.

No store access, no second index, no reranking here. `search_documents` validates model
arguments, calls the facade and formats hits compactly so a 40-hit retrieval does not
flood the context window. Scores are deliberately omitted: after reranking they are
logits, and after fusion they are RRF constants - the order already carries the ranking.

`search_documents` takes one to three queries in one call. The core fuses them
(`MultiSearchFn`), so the model gets one ranked list instead of three lists it would merge
badly, and the rerank stays anchored on the question as asked.

`finish_search` exists only in `mode: search` (ADR-0070). It carries one boolean and no
text: an agent that only finds fragments must be able to say "the window is ready", and a
stop that also answers would put the answer back inside the agent, which is the part the
deep pass measured as broken.
"""

from __future__ import annotations

from collections.abc import Collection
from copy import deepcopy
from typing import Annotated, Any, Final

from ocrrag_core import Hit, MultiSearchFn, SearchFn, Spec, StoreFilter
from ocrrag_lib_answer import EMPTY_RESULT, cut_at_boundary, format_hits
from pydantic import Field

SEARCH_TOOL_NAME = "search_documents"
FINISH_TOOL_NAME = "finish_search"
MAX_QUERY_CHARS = 512
MAX_QUERIES = 3
MAX_DOCUMENT_IDS = 20
MAX_DOCUMENT_ID_CHARS = 128

SEARCH_TOOL: Final[dict[str, Any]] = {
    "type": "function",
    "function": {
        "name": SEARCH_TOOL_NAME,
        "description": (
            "Гибридный поиск по корпусу документов. Возвращает чанки с chunk_id, "
            "документом, страницами и текстом; используй chunk_id для цитирования. "
            "Передай 1-3 разных запроса за вызов: они сливаются в один ранжированный "
            "список. Не повторяй запросы, результаты которых уже есть в диалоге."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "queries": {
                    "type": "array",
                    "minItems": 1,
                    "maxItems": MAX_QUERIES,
                    "items": {
                        "type": "string",
                        "minLength": 1,
                        "maxLength": MAX_QUERY_CHARS,
                    },
                    "description": (
                        "1-3 разных поисковых запроса: сам вопрос, синоним, "
                        "аббревиатура и полное название, часть вопроса или точный факт "
                        "(число, номер, дата, фамилия). Перефразировки одного и того же "
                        "не нужны: они дают те же фрагменты."
                    ),
                },
                "k": {
                    "type": "integer",
                    "minimum": 1,
                    "maximum": 40,
                    "description": (
                        "Сколько чанков показать. Итоговое число может быть меньше после реранка."
                    ),
                },
                "document_ids": {
                    "type": "array",
                    "maxItems": MAX_DOCUMENT_IDS,
                    "items": {"type": "string", "maxLength": MAX_DOCUMENT_ID_CHARS},
                    "description": "Ограничить поиск этими документами.",
                },
            },
            "required": ["queries"],
        },
    },
}

FINISH_TOOL: Final[dict[str, Any]] = {
    "type": "function",
    "function": {
        "name": FINISH_TOOL_NAME,
        "description": (
            "Закончить поиск и передать найденные фрагменты ответчику. found=true, если в "
            "показанных фрагментах есть прямой ответ на вопрос; found=false, если бюджета "
            "не хватило и ответа в них нет."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "found": {
                    "type": "boolean",
                    "description": "Есть ли в показанных фрагментах прямой ответ на вопрос.",
                }
            },
            "required": ["found"],
        },
    },
}

DocumentId = Annotated[str, Field(min_length=1, max_length=MAX_DOCUMENT_ID_CHARS)]
Query = Annotated[str, Field(min_length=1, max_length=MAX_QUERY_CHARS)]


class FinishArgs(Spec):
    """The searcher's stop: whether the window holds the answer, nothing else.

    No `reason` field on purpose. A free-text reason is the model's own account of what it
    found, and the whole point of the split is that this account is written by the answerer
    over the window, not by the searcher over its own summary.
    """

    found: bool


class SearchArgs(Spec):
    queries: tuple[Query, ...] = Field(min_length=1, max_length=MAX_QUERIES)
    k: int = Field(default=8, ge=1, le=40)
    document_ids: tuple[DocumentId, ...] = Field(default=(), max_length=MAX_DOCUMENT_IDS)

    def key(self) -> tuple[tuple[str, ...], int, tuple[str, ...]]:
        """Cache key: a reformulation set and the window, not the call order."""
        normalized = tuple(sorted(normalize_query(query) for query in self.queries))
        return (normalized, self.k, self.document_ids)


def finish_tool() -> dict[str, Any]:
    """The stop tool, deep-copied so a caller can never mutate the module-level schema."""
    return deepcopy(FINISH_TOOL)


def normalize_query(query: str) -> str:
    """Cache key for duplicate detection: case and whitespace do not make a new query."""
    return " ".join(query.casefold().split())


def search_tool(*, max_k: int, max_queries: int = MAX_QUERIES) -> dict[str, Any]:
    """The tool schema with `k` and the reformulation count capped by the settings.

    `k` is how many chunks the model is shown, not how many are reranked: the facade
    always gets the wide `search_candidates` pool. A cap keeps one search from returning
    forty blocks the model did not ask for and cannot cite usefully.
    """
    tool = deepcopy(SEARCH_TOOL)
    params = tool["function"]["parameters"]["properties"]
    k = params["k"]
    k["maximum"] = max_k
    k["description"] = (
        f"Сколько чанков показать, от 1 до {max_k}. Итоговое число может быть меньше после реранка."
    )
    queries = params["queries"]
    queries["maxItems"] = max_queries
    queries["description"] = (
        f"1-{max_queries} разных поисковых запроса: сам вопрос, синоним, аббревиатура и "
        "полное название, часть вопроса или точный факт (число, номер, дата, фамилия). "
        "Перефразировки одного и того же не нужны: они дают те же фрагменты."
    )
    return tool


def _tool_filter(args: SearchArgs, flt: StoreFilter | None) -> StoreFilter | None:
    """Narrow the caller's filter by the model's `document_ids`; `None` = nothing visible.

    The model may only intersect, never replace: naming a document outside the turn's
    filter must not fall back to the whole corpus. A caller filter without document ids
    still carries its attrs, which the tool has no way to express and must preserve.
    """
    requested = StoreFilter(document_ids=args.document_ids) if args.document_ids else None
    if flt is None:
        return requested
    if requested is None:
        return flt
    if not flt.document_ids:
        return StoreFilter(document_ids=requested.document_ids, attrs=dict(flt.attrs))
    ids = tuple(doc for doc in requested.document_ids if doc in flt.document_ids)
    if not ids:
        return None
    return StoreFilter(document_ids=ids, attrs=dict(flt.attrs))


async def run_search(
    search: SearchFn,
    search_many: MultiSearchFn | None,
    args: SearchArgs,
    *,
    max_hit_chars: int,
    max_total_chars: int,
    candidates: int | None = None,
    seen_ids: Collection[str] = (),
    anchor: str = "",
    flt: StoreFilter | None = None,
) -> tuple[str, list[Hit]]:
    # Reranking can only reorder what retrieval returned: ask for a wider pool and show
    # the model only the top `k`, otherwise a chunk that dense ranks 9-40 is lost before
    # the reranker sees it.
    want = max(args.k, candidates or args.k)
    tool_filter = _tool_filter(args, flt)
    if tool_filter is None and (flt is not None or args.document_ids):
        # The model asked for documents the caller's filter excludes: an empty result is
        # the honest answer, not a search of the whole corpus.
        return EMPTY_RESULT, []
    queries = [query for query in args.queries if query.strip()]
    if not queries:
        return EMPTY_RESULT, []
    if search_many is not None:
        # `exclude` makes a repeat query a page turn: the chunks already shown are dropped
        # before truncation, so the model walks down the ranking instead of re-reading it.
        hits = list(
            await search_many(
                queries, want, tool_filter, anchor=anchor or queries[0], exclude=tuple(seen_ids)
            )
        )[: args.k]
    else:
        # No fused facade (a hand-built pipeline in a test): ask one query at a time and
        # keep the first list's order, so behaviour degrades instead of breaking.
        merged = await search(queries[0], want, tool_filter)
        for query in queries[1:]:
            merged = [*merged, *(await search(query, want, tool_filter))]
        unique: dict[str, Hit] = {}
        for hit in merged:
            unique.setdefault(hit.chunk.id, hit)
        hits = list(unique.values())[: args.k]
    if not hits:
        return EMPTY_RESULT, []
    # A deep search starts from what the first pass already read. Repeats are shown, not
    # dropped - a model that gets an empty result believes search is broken - but they are
    # separated and counted, so "no new chunks" is a fact the loop can act on instead of
    # a feeling. Without this the second pass spends its budget re-reading the same table.
    already = set(seen_ids)
    fresh = [hit for hit in hits if hit.chunk.id not in already]
    repeats = [hit for hit in hits if hit.chunk.id in already]
    ordered = [*fresh, *repeats]
    header_chars = 110
    per_hit = max_hit_chars
    if ordered:
        per_hit = min(max_hit_chars, max(200, max_total_chars // len(ordered) - header_chars))
    parts: list[str] = []
    if fresh:
        parts.append(format_hits(fresh, max_chars=per_hit))
    if repeats:
        parts.append(
            "Повторы: эти фрагменты уже были показаны в первом проходе, "
            "они не считаются находкой.\n\n" + format_hits(repeats, max_chars=per_hit)
        )
    text = f"Новых фрагментов: {len(fresh)}, уже показанных: {len(repeats)}."
    if parts:
        text = f"{text}\n\n" + "\n\n".join(parts)
    text = cut_at_boundary(text, max_total_chars) if len(text) > max_total_chars else text
    return text, ordered


__all__ = [
    "FINISH_TOOL",
    "FINISH_TOOL_NAME",
    "SEARCH_TOOL",
    "SEARCH_TOOL_NAME",
    "FinishArgs",
    "SearchArgs",
    "finish_tool",
    "normalize_query",
    "run_search",
    "search_tool",
]
