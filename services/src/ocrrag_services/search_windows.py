"""Drop redundant displayed windows while preserving retrieval order."""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Sequence

from ocrrag_core import Hit

from .search_views import SearchHit


def window_count(hits: Sequence[Hit], query: str, *, max_per_document: int | None) -> int:
    """How many distinct windows the pool held, before it was cut to `limit`.

    A full list is a list that may have been cut, and a screen that says so without a
    number leaves the reader guessing whether «Показать ещё» is worth the click. The count
    is the same walk the cut performs, over the whole pool.
    """
    return len(
        distinct_windows(hits, query, limit=len(hits) or 0, max_per_document=max_per_document)
    )


def _same_window(left: str, right: str) -> bool:
    """Match identical/contained windows or a substantial shared boundary.

    OCR chunks overlap without stable character offsets. Require a long shared boundary
    rather than treating a common heading as proof that two passages are the same.
    """
    left = " ".join(left.casefold().strip("… ").split())
    right = " ".join(right.casefold().strip("… ").split())
    if not left or not right:
        return left == right
    if left == right:
        return True
    minimum = 80
    if min(len(left), len(right)) >= minimum and (left in right or right in left):
        return True
    return any(
        left.endswith(right[:size]) or right.endswith(left[:size])
        for size in range(minimum, min(len(left), len(right)) + 1)
    )


def distinct_windows(
    hits: Sequence[Hit], query: str, *, limit: int, max_per_document: int | None
) -> tuple[SearchHit, ...]:
    """Return the first distinct windows, up to the requested limit, in rank order."""
    seen: dict[str, list[SearchHit]] = defaultdict(list)
    result: list[SearchHit] = []
    for hit in hits:
        view = SearchHit.from_hit(hit, claim=query)
        previous = seen[view.document_id]
        if max_per_document is not None and len(previous) >= max_per_document:
            continue
        if any(
            view.page_from <= other.page_to
            and other.page_from <= view.page_to
            and _same_window(view.snippet_plain, other.snippet_plain)
            for other in previous
        ):
            continue
        previous.append(view)
        result.append(view)
        if len(result) == limit:
            break
    return tuple(result)
