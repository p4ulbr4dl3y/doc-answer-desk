"""Wire-level policy shared by every use case and adapter.

Queries, filters, windows and numeric bounds must be rejected identically everywhere;
putting them in one module is what keeps a second adapter from inventing its own limit.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence

from ocrrag_core import ConfigError, StoreFilter

from ..policy import (
    MAX_DOCUMENT_ATTR_CHARS,
    MAX_DOCUMENT_ATTRS,
    MAX_FILTER_DOCUMENTS,
    MAX_INGEST_ITEMS,
    MAX_QUERY_CHARS,
    MAX_SEARCH_CANDIDATES,
    MAX_SEARCH_K,
    MIN_SEARCH_K,
)


def check_query(query: str) -> None:
    """One policy for every adapter: blank and oversized queries fail before any work."""
    if not query.strip():
        raise ConfigError("query is empty")
    if len(query) > MAX_QUERY_CHARS:
        raise ConfigError(f"query is longer than {MAX_QUERY_CHARS} characters")


def check_filter(flt: StoreFilter | None) -> None:
    if flt is not None and len(flt.document_ids) > MAX_FILTER_DOCUMENTS:
        raise ConfigError(f"at most {MAX_FILTER_DOCUMENTS} document ids per filter")


def check_window(k: int | None, candidates: int | None) -> None:
    """Retrieval knobs are policy: adapters and use cases must reject the same numbers."""
    if k is not None:
        _check_range("k", k, MIN_SEARCH_K, MAX_SEARCH_K)
    if candidates is not None:
        _check_range("candidates", candidates, MIN_SEARCH_K, MAX_SEARCH_CANDIDATES)


def _check_ingest_items(name: str, items: Sequence[object]) -> None:
    if len(items) > MAX_INGEST_ITEMS:
        raise ConfigError(f"at most {MAX_INGEST_ITEMS} {name} per ingest")


def _check_document_attrs(attrs: Mapping[str, str]) -> None:
    """Tags are a short label set, not a document store: bound the count and each string."""
    if len(attrs) > MAX_DOCUMENT_ATTRS:
        raise ConfigError(f"at most {MAX_DOCUMENT_ATTRS} tags per document")
    for key, value in attrs.items():
        if not key.strip():
            raise ConfigError("a tag key must not be blank")
        if len(key) > MAX_DOCUMENT_ATTR_CHARS or len(value) > MAX_DOCUMENT_ATTR_CHARS:
            raise ConfigError(
                f"a tag key and value must be at most {MAX_DOCUMENT_ATTR_CHARS} characters"
            )


def _check_range(name: str, value: int, low: int, high: int) -> None:
    if not low <= value <= high:
        raise ConfigError(f"{name} must be {low}..{high}")


def _check_page(name: str, value: int | None) -> None:
    """Pages are zero-based; a huge number is harmless (it selects nothing), a negative one
    is a caller bug, not an empty window."""
    if value is not None and value < 0:
        raise ConfigError(f"{name} must be >= 0")
