---
port: store
version: 10
status: accepted
---

# Contracts: store@10

Source of truth: `packages/core/src/ocrrag_core/ports.py`, `types.py` and
`conformance/store.py`. This page supersedes the `store` section of `ports@1` … `ports@9`;
every other port is at `@2` (`ports@2`). A plugin declares `protocol_version = "store@10"`.

## What changed from store@9

No new method. One field and the invariant behind it (ADR-0095):

**`DocumentStat.added_at: AwareDatetime | None`** - when the document first entered the
namespace. Every method that returns a `DocumentStat` returns it: `document_stats`,
`document_stat`, `documents_by_source`, `document_by_hash`, `update_document_meta`.

| Write | Effect on `added_at` |
| --- | --- |
| first write that makes the document visible (`upsert` or `replace_document`) | set |
| repeated `upsert` of the same document | kept |
| `replace_document` with non-empty `items` (re-read, re-chunk, chunk-only, reindex) | kept |
| `update_document_meta` (rename, tag) | kept |
| `delete_document`, or `replace_document` with empty `items` | ended |

A document that returns after its arrival ended is a new document with a new arrival. The
value is always timezone-aware and the port speaks UTC. `None` exists only for a row
nobody stored (one built by hand in a test); a store never returns it.

No schema change in `PgVectorStore`: the arrival is the existing `documents.created_at`,
which `replace_document` now reads before it deletes the row and hands to the new one.
Rows written before store@10 keep whatever `created_at` they had - the time of their last
full write, not of their first.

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
async def document_stat(ns, document_id) -> DocumentStat | None
async def documents_by_source(ns, source) -> tuple[DocumentStat, ...]
async def chunks(ns, document_id, *, page_from=None, page_to=None) -> DocumentChunks
```

Semantics, unchanged from store@9 unless named:

- `document_stats` returns one row per document, ordered by `document_id`, with
  aggregates read from stored counters (ADR-0068). An empty namespace yields `()`.
  Every row carries `added_at` (store@10). The order of the listing does not change:
  ordering by arrival is the caller's business (`services`, `sort=added`).
- `replace_document` swaps the chunks of the same document. It is not a delete followed
  by an insert as far as a reader can tell: the arrival survives it (store@10).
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

`check_store` covers the whole port, including the store@10 addition:

- `document_stats` reports a timezone-aware `added_at` for every stored document;
- a repeated `upsert` and the arrival of another document do not move it, and a document
  written later has not arrived earlier;
- `replace_document` keeps it across a chunk swap, a chunk-only replace that drops the
  canonical text, and a re-read that writes the canonical document again;
- `update_document_meta` keeps it across a rename and a tag, and `document_by_hash`
  returns the same value as the listing.

That a delete ends the arrival needs a clock that moves, so it is asserted beside the
suite, not in it: `test_fake_store_ends_the_arrival_with_the_document` drives
`FakeStore(clock=...)`, and `test_a_reread_keeps_the_arrival_and_a_delete_ends_it` runs
against `PgVectorStore`. `test_store_conformance_rejects_a_store_that_forgets_the_arrival`
proves the suite fails a store that dates a swapped document anew.

The same suite runs against `FakeStore` in unit tests and `PgVectorStore` in integration
tests (ADR-0024).

## Why a major bump

No member was added, but a guarantee was: a store@9 plugin returns `DocumentStat` rows
without `added_at`, or with one that moves on every re-read, and a caller that orders the
corpus by it would silently show a re-read document as new. The major bump rejects such a
plugin before `setup()` instead of letting the list lie. The supported major lives in
`ocrrag_core.ports.PROTOCOL_MAJOR` (`{"store": 10}`, everything else `2`).
