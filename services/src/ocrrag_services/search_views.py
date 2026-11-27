"""One ranked chunk as a caller sees it: the window, not the index behind it.

It lives apart from the corpus and ingest views because it changes for one reason - what a
search row can print - and because the plain twin of each text is a decision about markup,
not about ranking.
"""

from __future__ import annotations

from typing import Literal, Self

from ocrrag_core import (
    Hit,
    ScoreKind,
    TableRowWindow,
    file_label,
    has_match,
    has_table_row,
    match_spans,
    match_window,
    matched_terms,
    plain_text,
    strip_context_prefix,
    table_row_window,
)
from pydantic import Field

from .evidence import analyze_table_rows
from .models import ServiceModel
from .policy import SEARCH_SNIPPET_CHARS


class TableRowView(ServiceModel):
    """Table window rows plus precomputed column/numeric/total metadata for rendering."""

    header: tuple[str, ...] = ()
    rows: tuple[tuple[str, ...], ...] = ()
    index: int = 0
    total: int = 0
    has_header: bool = False
    total_rows: tuple[int, ...] = ()
    column_aligns: tuple[Literal["left", "right"], ...] = ()
    column_kinds: tuple[Literal["hug", "flow"], ...] = ()
    slack_column: int | None = None
    numeric_cells: tuple[tuple[bool, ...], ...] = ()

    @classmethod
    def from_window(cls, window: TableRowWindow | None) -> Self | None:
        if window is None:
            return None
        matrix: list[list[tuple[str, int, int, bool]]] = []
        if window.header:
            matrix.append([(text, 1, 1, True) for text in window.header])
        for row in window.rows:
            matrix.append([(text, 1, 1, False) for text in row])
        analysis = analyze_table_rows(matrix)
        return cls(
            header=window.header,
            rows=window.rows,
            index=window.index,
            total=window.total,
            has_header=analysis.has_header or bool(window.header),
            total_rows=analysis.total_rows,
            column_aligns=analysis.column_aligns,
            column_kinds=analysis.column_kinds,
            slack_column=analysis.slack_column,
            numeric_cells=analysis.numeric_cells,
        )


class TextSpan(ServiceModel):
    """A `[start, end)` character span inside a plain-text string."""

    start: int
    end: int


class SearchHit(ServiceModel):
    """One ranked chunk on the wire: no index internals, only what a caller can use."""

    chunk_id: str
    document_id: str
    page_from: int
    page_to: int
    text: str
    score: float
    score_kind: ScoreKind
    source: str = ""
    file_label: str = ""
    snippet: str = ""
    text_plain: str = ""
    snippet_plain: str = ""
    snippet_highlights: tuple[TextSpan, ...] = ()
    highlight_terms: tuple[str, ...] = ()
    block_ids: tuple[str, ...] = ()
    matched: bool = True
    table: bool = False
    table_row: TableRowView | None = None

    @classmethod
    def from_hit(cls, hit: Hit, *, claim: str = "") -> Self:
        snippet = match_window(
            hit.chunk.text,
            claim=claim or None,
            limit=SEARCH_SNIPPET_CHARS,
        )
        plain = plain_text(strip_context_prefix(hit.chunk.text))
        matched = has_match(snippet, claim) if claim else True
        return cls(
            chunk_id=hit.chunk.id,
            document_id=hit.chunk.document_id,
            page_from=hit.chunk.page_from,
            page_to=hit.chunk.page_to,
            text=hit.chunk.text,
            score=hit.score,
            score_kind=hit.score_kind,
            source=hit.source,
            file_label=file_label(hit.source),
            block_ids=hit.chunk.block_ids,
            snippet=snippet,
            text_plain=plain,
            snippet_plain=snippet,
            snippet_highlights=tuple(
                TextSpan(start=start, end=end)
                for start, end in (match_spans(snippet, claim) if claim and matched else ())
            ),
            highlight_terms=matched_terms(plain, claim) if claim and matched else (),
            matched=matched,
            table=has_table_row(snippet),
            table_row=TableRowView.from_window(table_row_window(hit.chunk.text, window=snippet)),
        )


class SearchResult(ServiceModel):
    """The window a caller asked for, and what it was cut from."""

    hits: tuple[SearchHit, ...]
    total: int
    pool: int = 0


class DocumentFindMatch(ServiceModel):
    """One in-document search match anchored to its page, block, and optional table row."""

    page: int = Field(ge=0)
    block_id: str
    row: int | None = None
    count: int = Field(default=1, ge=1)


class DocumentFindResult(ServiceModel):
    """Server-computed in-document search hits across all pages of one document."""

    namespace: str
    document_id: str
    query: str
    total: int = 0
    terms: tuple[str, ...] = ()
    matches: tuple[DocumentFindMatch, ...] = ()


__all__ = [
    "DocumentFindMatch",
    "DocumentFindResult",
    "SearchHit",
    "SearchResult",
    "TableRowView",
    "TextSpan",
]
