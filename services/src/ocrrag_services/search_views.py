"""One ranked chunk as a caller sees it: the window, not the index behind it.

It lives apart from the corpus and ingest views because it changes for one reason - what a
search row can print - and because the plain twin of each text is a decision about markup,
not about ranking.
"""

from __future__ import annotations

from typing import Self

from ocrrag_core import Hit, ScoreKind, match_window, plain_text
from ocrrag_core.snippet import has_match

from .models import ServiceModel
from .policy import SEARCH_SNIPPET_CHARS


class SearchHit(ServiceModel):
    """One ranked chunk on the wire: no index internals, only what a caller can use.

    `score_kind` travels with the score because dense, lexical, RRF and rerank scores are
    not comparable with each other (ADR-0012).
    """

    chunk_id: str
    document_id: str
    page_from: int
    page_to: int
    text: str
    score: float
    score_kind: ScoreKind
    source: str = ""
    snippet: str = ""
    text_plain: str = ""
    snippet_plain: str = ""
    matched: bool = True
    """A window of `text` around the words that matched, cut by sentence, with `…` at a cut.

    The window is a row's budget, not a passage's: a list is scanned, so the row prints the
    match and what follows it, and the whole fragment is one click away on its page. The
    panel's citation window (600) is read, not scanned, which is why it is longer.

    The chunk is what the index holds; the window is what the reader came for. A chunk runs
    to `max_hit_chars` (3200), and its head is where the previous chunk ended, so a client
    that prints `text` shows ten percent of the passage and usually not the part that
    matched the query - the same defect ADR-0045 fixed for citations. Client-side clipping
    cannot repair it: the words are past the clip.

    `snippet_plain` and `text_plain` are the same two texts as text (ADR-0031): the window
    is cut from plain text, so a table row stays a row of cells rather than a run of
    `<td>`, and a client prints the field instead of stripping markup again.
    """

    @classmethod
    def from_hit(cls, hit: Hit, *, claim: str = "") -> Self:
        snippet = match_window(
            hit.chunk.text,
            claim=claim or None,
            limit=SEARCH_SNIPPET_CHARS,
        )
        return cls(
            chunk_id=hit.chunk.id,
            document_id=hit.chunk.document_id,
            page_from=hit.chunk.page_from,
            page_to=hit.chunk.page_to,
            text=hit.chunk.text,
            score=hit.score,
            score_kind=hit.score_kind,
            source=hit.source,
            snippet=snippet,
            # A chunk of a table is markup; a row that prints it shows `<td>` where the
            # numbers were. `snippet` is already cut from plain text, so its twin is the same
            # string - a second pass would only turn the divider's non-breaking spaces into
            # ordinary ones, which is the one thing the divider is for.
            text_plain=plain_text(hit.chunk.text),
            snippet_plain=snippet,
            matched=has_match(snippet, claim) if claim else True,
        )


__all__ = ["SearchHit"]
