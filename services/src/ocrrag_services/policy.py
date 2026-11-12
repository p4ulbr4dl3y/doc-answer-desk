"""Wire-level policy: the bounds every adapter must enforce identically.

They live outside `service.py` because the use cases and the HTTP/CLI adapters both read
them. Keeping them in the facade made `use_cases -> service` a runtime import, which turned
the facade into a circular dependency held together by import order and `noqa: E402`.
"""

from __future__ import annotations

from typing import Final, Literal

from ocrrag_core import MAX_TITLE_LENGTH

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
CorpusSort = Literal["id", "title", "pages", "chunks", "added"]
