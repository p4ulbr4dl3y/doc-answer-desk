---
port: store
version: 9
status: accepted
---

# Contracts: store@9

Source of truth: `packages/core/src/ocrrag_core/ports.py`, `types.py` and
`conformance/store.py`. This page supersedes the `store` section of `ports@1` … `ports@8`;
every other port is at `@2` (`ports@2`). A plugin declares `protocol_version = "store@9"`.

## What changed from store@8

Two read methods on the port, both optional in the sense that they return the same
`DocumentStat` rows as `document_stats` but without listing the whole corpus:

1. **`document_stat(ns, document_id) -> DocumentStat | None`** (ADR-0069). The
   per-document counterpart of `document_stats`: a caller that already holds an id
   (a scan page, a renamed document) must not pay the cost of listing the whole
   corpus. An unknown document yields `None`.
2. **`documents_by_source(ns, source) -> tuple[DocumentStat, ...]`** (ADR-0069).
   Documents whose connector source is `source`, ordered by `document_id`. Ingest
   uses it instead of filtering `document_stats`, so a changed connector file retires
   only its own previous versions. An unknown source yields `()`.

No type or schema changes: both methods return existing `DocumentStat` rows, and the
counters behind `document_stats` (ADR-0068) already exist in `documents`.

## The port

```python
dim: int
async def upsert(ns, items) -> None
async def query(ns, vec, k, flt=None) -> list[Hit]
async def replace_document(ns, document_id, items, *, source="", document=None) -> None
async def document(ns, document_id, *, page_from=None, page_to=None) -> Document | None

async def document_by_hash(ns, content_hash) -> DocumentStat | None
async def update_document_meta(ns, document_id, *, title=None, attrs=None) -> DocumentStat | None
async def delete_document(ns, document_id) -> int
async def count(ns) -> int
async def document_stats(ns) -> tuple[DocumentStat, ...]
async def document_stat(ns, document_id) -> DocumentStat | None          # new in store@9
async def documents_by_source(ns, source) -> tuple[DocumentStat, ...]     # new in store@9
async def chunks(ns, document_id, *, page_from=None, page_to=None) -> DocumentChunks
```

Semantics, unchanged from store@8 unless named:

- `document_stats` returns one row per document, ordered by `document_id`, with
  aggregates read from stored counters (ADR-0068). An empty namespace yields `()`.
- `document_stat` returns the same row `document_stats` would return for that id, or
  `None` when the document is unknown or has no stored chunks.
- `documents_by_source` returns the documents whose `source` equals the argument,
  ordered by `document_id`; an unknown source yields `()`.
- `document` accepts the same inclusive page window as `chunks`. Both bounds are
  optional and default to the whole document; the returned `Document.pages` is cut,
  while its metadata (source, title, hash) still describes the whole document.

`LexicalIndex` is a capability of the store, not a separate stage: `search_lexical(ns,
query, k, flt)` and `count_lexical(ns)` run over the same chunk text, and hybrid mode
requires the store object to implement both. Lexical hits report `score_kind="lexical"`;
`"bm25"` is reserved for an implementation with corpus IDF and TF saturation. Neither is
comparable with `cosine` (ADR-0012).

The namespace stays `<corpus>_<corpus_version>_<model>_<dim>_<index_hash[:8]>`, derived
from the ingest stages only (ADR-0020).

## Conformance

`check_store` covers the whole port, including the store@9 additions:

- `document_stat` returns `None` for an unknown id and matches the row from
  `document_stats` for a known one;
- `documents_by_source` returns exactly the documents written with that source,
  ordered by id, and `()` for an unknown source.

The same suite runs against `FakeStore` in unit tests and `PgVectorStore` in integration
tests (ADR-0024).

## Why a major bump

`document_stat` and `documents_by_source` are new members of the `Store` protocol, so a
plugin written for store@8 cannot be treated as implementing store@9; the major bump
rejects it before `setup()`. The supported major lives in
`ocrrag_core.ports.PROTOCOL_MAJOR` (`{"store": 9}`, everything else `2`).
