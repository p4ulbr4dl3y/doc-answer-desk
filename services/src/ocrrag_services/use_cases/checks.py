"""Wire-level policy shared by every use case and adapter.

Queries, filters, windows and numeric bounds must be rejected identically everywhere;
putting them in one module is what keeps a second adapter from inventing its own limit.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import TypeGuard

from ocrrag_core import ConfigError, Document, StoreFilter

from ..policy import (
    MAX_DOCUMENT_ATTR_CHARS,
    MAX_DOCUMENT_ATTRS,
    MAX_FILTER_DOCUMENTS,
    MAX_INGEST_ITEMS,
    MAX_QUERY_CHARS,
    MAX_SEARCH_CANDIDATES,
    MAX_SEARCH_K,
    MIN_SEARCH_K,
    OWNER_ATTR,
    PUBLIC_OWNER,
    can_see,
    tenancy_enabled,
)
from ..principal import Principal
from ..views import DocumentNotFound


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


def _is_visible(document: Document | None, principal: Principal) -> TypeGuard[Document]:
    """Whether this caller may observe the document: present and not another's."""
    return document is not None and can_see(principal, document.attrs.get(OWNER_ATTR))


def _visible_document(
    principal: Principal, document: Document | None, document_id: str
) -> Document:
    """The document this caller may observe, or a 404 with no oracle for the owner."""
    if not _is_visible(document, principal):
        raise DocumentNotFound(document_id)
    return document


def _require_owner_or_admin(principal: Principal, owner: str | None) -> None:
    """`ingest` without `corpus:admin` governs only its own documents (ADR-0075)."""
    if not tenancy_enabled():
        return
    if principal.is_corpus_admin():
        return
    if owner != principal.subject:
        # Indistinguishable from a missing document: no 403 oracle for the owner.
        raise DocumentNotFound("document not found")


def _check_owner_write(principal: Principal, attrs: Mapping[str, str]) -> None:
    """`owner` is stamped by the server: only `corpus:admin` may mark public (F-20)."""
    if OWNER_ATTR not in attrs:
        return
    if not principal.is_corpus_admin() or attrs[OWNER_ATTR] != PUBLIC_OWNER:
        raise ConfigError(f"{OWNER_ATTR!r} is reserved and cannot be set")
