"""Wire-level policy: the bounds every adapter must enforce identically.

They live outside `service.py` because the use cases and the HTTP/CLI adapters both read
them. Keeping them in the facade made `use_cases -> service` a runtime import, which turned
the facade into a circular dependency held together by import order and `noqa: E402`.
"""

from __future__ import annotations

import os
from collections.abc import Mapping
from typing import TYPE_CHECKING, Final, Literal

from ocrrag_core import MAX_TITLE_LENGTH, ConfigError, StoreFilter, current_tenant_owner

if TYPE_CHECKING:
    from .principal import Principal

# Search limits are policy, not a wire detail: both adapters must reject the same inputs.
# They also bound the cost of one call: embed + rerank over a wide pool is not cheap.
MIN_SEARCH_K = 1
DEFAULT_SEARCH_K = 10
MAX_SEARCH_K = 50
# Characters a search row carries: four lines at the reading measure, six on a phone. Long
# enough for the matched sentence and the one after it, short enough that a row is a glance
# rather than a page.
SEARCH_SNIPPET_CHARS = 220
MAX_SEARCH_CANDIDATES = 200
MAX_QUERY_CHARS = 2000
MAX_FEEDBACK_COMMENT_CHARS = 2000
# A filter is a list of ids, so it must be bounded like every other list on the wire:
# an unbounded one becomes an unbounded SQL parameter list downstream.
MAX_FILTER_DOCUMENTS = 200
# An ingest request names paths or sources; both are lists, so both are bounded.
MAX_INGEST_ITEMS = 100
# A cited page read is a window, not a dump of the document: the caller picks the window,
# so the server bounds how many chunks one response can carry. The bound is enforced, not
# applied silently: a truncated answer would look complete while hiding text.
MAX_READ_CHUNKS = 100
# A page is bounded for the same reason every other list is (ADR-0023): a response whose
# size the caller did not choose becomes an outage waiting for a big corpus or journal.
DEFAULT_PAGE_SIZE = 50
# The viewer asks for a long side, not a DPI: the raster only has to fit the column. The
# ceiling stops one request from rendering a poster-sized scan nobody can display.
DEFAULT_PAGE_MAX_SIDE = 1600
MAX_PAGE_MAX_SIDE = 2400
# A stored page is addressed by (hash, index, side), so the renderer's DPI is a constant
# of the cache key, not a request parameter. It must stay below the service limit (200).
MAX_PAGE_DPI = 200
MAX_PAGE_SIZE = 200
# A corpus filter is a substring typed by a person, not a query language.
MAX_CORPUS_QUERY_CHARS = 200
# Document metadata (store@7): a name is one visible line, and tags are short labels. Both
# bounds exist because an unbounded map becomes an unbounded row and an unbounded filter.
MAX_DOCUMENT_TITLE_CHARS = MAX_TITLE_LENGTH
MAX_DOCUMENT_ATTRS = 32
MAX_DOCUMENT_ATTR_CHARS = 64
# A corpus filter names origins as a list, so the list is bounded like every other one.
MAX_DOCUMENT_ORIGINS = 4
# The Quality Service's resolution: a rule, the regulation it explains, and the paragraph.
# The first is a paragraph a person writes and the other two are addresses, so the three
# bounds differ; all three exist because an unbounded field is an unbounded record.
MAX_SPECIALIST_ANSWER_CHARS = 10_000
MAX_REGULATION_REF_CHARS = 300
MAX_SECTION_REF_CHARS = 200
# The owner key is reserved by the server (ADR-0075, F-20): a caller may neither
# set it on write nor name it in a filter. It joins the provenance set so chips,
# facets and reader tags never show it, and every write path refuses it.
OWNER_ATTR: Final[str] = "owner"
PUBLIC_OWNER: Final[str] = "*"
CORPUS_ADMIN_SCOPE: Final[str] = "corpus:admin"
TENANCY_ENV: Final[str] = "OCRAG_TENANCY"
TENANCY_BACKFILL_ENV: Final[str] = "OCRAG_TENANCY_BACKFILL_OWNER"
TENANCY_RLS_ENV: Final[str] = "OCRAG_TENANCY_RLS"
# The keys OCR plugins write into `Document.attrs` as provenance: which engine ran, at what
# resolution, how many blocks the parser repaired. They describe the pipeline, not the
# document, so they are not reader tags - not a chip, not a filter, not a facet. The list
# lives here, on the server, because it is a property of the data and not of a screen
# (ADR-0065): a second client must not have to re-invent it.
PROVENANCE_ATTRS: Final[frozenset[str]] = frozenset(
    {
        "ocr",
        "extractor",
        "mode",
        "dpi",
        "size",
        "encoding",
        "delimiter",
        "frontmatter_keys",
        "code_blocks",
        "formula_cells",
        "formula_cached_missing",
        OWNER_ATTR,
        "rotated_deg",
        "deskewed",
        "contrast_stretched",
        "retried_truncated_pages",
        "recovered_blocks",
        "dropped_blocks",
        "dropped_headers",
        "dropped_footers",
        "dropped_images",
        "dropped_textboxes",
        "dropped_comments",
        "dropped_revisions",
        "dropped_charts",
        "dropped_hidden_sheets",
        "dropped_hidden_rows",
        "dropped_hidden_cols",
        "dropped_html",
        "dropped_annotations",
        "dropped_scripts",
        "extra_forks",
        "unknown_labels",
        "warnings",
    }
)
# The hybrid router's per-page diagnostics are provenance too, and there is one key per
# page per signal, so they are named by prefix. Without this a 168-page scan arrives on
# the corpus screen carrying several hundred "tags" nobody typed.
PROVENANCE_ATTR_PREFIXES: Final[tuple[str, ...]] = ("hybrid.", "ocr.confidence.")


def is_provenance_attr(key: str) -> bool:
    """Whether an `attrs` key is the pipeline's own, not a tag a reader set."""
    return key in PROVENANCE_ATTRS or key.startswith(PROVENANCE_ATTR_PREFIXES)


# The origin tokens a filter may name, in display order. Empty means "the pipeline did not
# record provenance"; the wire spells it `unknown`, like the reader-facing bucket.
ORIGIN_TOKENS: Final[tuple[str, ...]] = ("upload", "connector", "path", "unknown")
# `added` is newest first: the one order a search box and a tag cannot reproduce (ADR-0095).
# `relevance` puts prefix/title matches ahead of secondary/substring matches (when `q` is set).
CorpusSort = Literal["id", "title", "pages", "chunks", "added", "relevance"]


# --- tenancy (ADR-0075) --------------------------------------------------------
#
# The document owner is data, not an entity: `attrs["owner"]` is stamped by the
# server on write and merged into every search filter. In `single` mode (the default)
# every helper below is a no-op and the corpus behaves exactly as before.


def tenancy_mode() -> str:
    """Which corpus boundary the operator chose: `single` (default) or `multi`."""
    mode = os.environ.get(TENANCY_ENV, "single").strip().lower()
    if mode not in ("single", "multi"):
        raise ConfigError(f"{TENANCY_ENV} must be single|multi, got {mode!r}")
    return mode


def tenancy_enabled() -> bool:
    """True only when the operator fenced the corpus per owner (ADR-0075)."""
    return tenancy_mode() == "multi"


def tenancy_rls() -> bool:
    """The Postgres second layer, on by default once tenancy is on."""
    return tenancy_enabled() and os.environ.get(TENANCY_RLS_ENV, "on").strip().lower() != "off"


def backfill_owner() -> str | None:
    """Who owns the rows written before tenancy, or None when the operator said nothing."""
    raw = os.environ.get(TENANCY_BACKFILL_ENV, "").strip()
    return raw or None


def tenant_scope_owner(principal: Principal) -> str | None:
    """The owner this request is fenced into, and the RLS seat for this task.

    Returns None in `single` mode (no fence) — and records the fence for the
    Postgres second layer in `multi` mode. One call per use case, before the first
    store access; the value lives on the task, like the request itself."""
    if not tenancy_enabled():
        return None
    owner = PUBLIC_OWNER if principal.is_corpus_admin() else principal.subject
    current_tenant_owner.set(owner)
    return None if principal.is_corpus_admin() else owner


def can_see(principal: Principal, owner: str | None) -> bool:
    """Whether this caller may observe a document carrying `owner` (ADR-0075).

    In `single` mode everything is visible: the fence does not exist. A public
    document (`*`) is readable by every searcher; anything else needs its subject
    or `corpus:admin`. A row without an owner predates tenancy and stays invisible
    until the backfill names it."""
    if not tenancy_enabled():
        return True
    if principal.is_corpus_admin():
        return True
    return owner == PUBLIC_OWNER or (bool(owner) and owner == principal.subject)


def merge_owner_filter(principal: Principal, flt: StoreFilter | None) -> StoreFilter | None:
    """The caller filter narrowed to what this request may observe (ADR-0075).

    An intersection: `document_ids` pass through (a foreign id then matches nothing,
    because every chunk carries its writer's owner), `attrs` gain the server's owner
    and a caller-given `owner` loses to it. `single` mode and `corpus:admin` pass
    the caller filter untouched."""
    owner = tenant_scope_owner(principal)
    if owner is None:
        return flt
    merged = dict(flt.attrs) if flt is not None else {}
    merged[OWNER_ATTR] = owner
    return StoreFilter(
        document_ids=flt.document_ids if flt is not None else (),
        attrs=merged,
    )


def stamp_owner_attrs(
    principal: Principal,
    previous: Mapping[str, str] | None,
    *,
    public: bool = False,
) -> dict[str, str]:
    """The attrs a write stores: the old tags kept, the owner set by the server.

    A fresh document belongs to its writer. A re-read keeps the previous owner —
    re-OCRing a public document must not fence it, and re-reading someone else's
    (only `corpus:admin` reaches this) must not steal it. System-authored public
    documents (e.g. Quality Service rulings) pass `public=True` so they receive
    `PUBLIC_OWNER` (`*`) and are readable across tenants.
    """
    tenant_scope_owner(principal)
    attrs = dict(previous) if previous else {}
    if not tenancy_enabled():
        return attrs
    if public:
        attrs[OWNER_ATTR] = PUBLIC_OWNER
    elif not attrs.get(OWNER_ATTR):
        attrs[OWNER_ATTR] = principal.subject
    return attrs
