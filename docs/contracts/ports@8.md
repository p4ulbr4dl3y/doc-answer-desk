---
port: store
version: 8
status: accepted
---

# Contracts: store@8

Source of truth: `packages/core/src/ocrrag_core/ports.py`, `types.py` and
`conformance/store.py`. This page supersedes the `store` section of `ports@1` … `ports@7`;
every other port is at `@2` (`ports@2`). A plugin declares `protocol_version = "store@8"`.

## What changed from store@7

Two changes, one of them shared with every port:

1. **`Plugin.setup(config: BaseModel, deps: PluginDeps)`** (ADR-0055). The
   `Mapping[str, Any]` bag is gone. `PluginDeps` is a frozen dataclass with `search`,
   `search_many` and `store`, and only the fields named in `STAGE_KINDS[port].injects` are
   populated. A store declares no injection, so all three are `None`. This is a member of
   `Plugin`, so every port moved to `@2`; `store` moved to `@8` because it was already at
   `@7`.
2. **`Page.ordered`** (ADR-0044). A canonical page says whether `blocks` is already the
   reading order. `False` is the machine's order, which a chunker may rebuild from
   geometry; `True` means a person read the page, and the order is not a guess. A store
   that drops the flag hands an edited page to a geometry sort and silently undoes the
   edit.

```python
class Page(Spec):
    index: int
    width: int = 0
    height: int = 0
    blocks: tuple[Block, ...] = ()
    ordered: bool = False  # new in store@8
```

No other type changes. IR defaults a store must round-trip unchanged: `Block.type =
"text"`, `TableCell.text = ""`, `Document.attrs = {}`, `Chunk.attrs = {}`,
`Chunk.block_ids = ()`.

## The port

```python
dim: int
async def upsert(ns, items) -> None
async def query(ns, vec, k, flt=None) -> list[Hit]
async def replace_document(ns, document_id, items, *, source="", document=None) -> None
async def document(ns, document_id) -> Document | None
async def document_by_hash(ns, content_hash) -> DocumentStat | None
async def update_document_meta(ns, document_id, *, title=None, attrs=None) -> DocumentStat | None
async def delete_document(ns, document_id) -> int
async def count(ns) -> int
async def document_stats(ns) -> tuple[DocumentStat, ...]
async def chunks(ns, document_id, *, page_from=None, page_to=None) -> DocumentChunks
```

Semantics, unchanged from store@7 unless named:

- `upsert` is idempotent per `(ns, chunk.id)` and does not touch canonical pages.
- `query` returns hits sorted by score descending with `score_kind="cosine"`; `k=0`
  returns `[]`. `StoreFilter(document_ids, attrs)` keeps `@>` semantics: every named pair
  must match.
- `replace_document` is one transaction: either the new chunks are visible or the old ones
  stay. Empty `items` deletes the chunks and the canonical document. `source` is the
  connector uri stored beside the chunks; `document` is the canonical OCR result kept as
  the system of record, so `document()` can return text untouched by chunk boundaries.
- `document` reassembles pages ordered by `Page.index` and blocks by `Page.blocks` order,
  and returns `Page.ordered` as stored. An unknown document, or one ingested before the
  store kept canonical pages, yields `None`.
- `document_by_hash` finds the document whose bytes hash to `content_hash`; an empty hash
  never matches, and rows written before store@6 are invisible here.
- `update_document_meta` renames and tags without re-reading bytes. `title=None` leaves the
  name alone; any other value replaces it and sets `title_source="uploader"` while
  `heading` keeps the OCR heading. An empty title clears the name and its provenance.
  `attrs=None` leaves tags alone; otherwise the mapping is merged into the document's
  `attrs` **and** every chunk's `attrs` in one transaction. A key with an empty value
  deletes that tag. Chunker-owned keys survive the merge. An unknown or chunk-only document
  yields `None`.
- `delete_document` returns the number of removed chunks; `count` counts chunks.
- `document_stats` returns one row per document, ordered by `document_id`, with aggregates
  read from stored chunks. An empty namespace yields `()`.
- `chunks` returns one document's chunks ordered by `Chunk.order`; `page_from`/`page_to`
  are inclusive, zero-based, and select a chunk when its span overlaps the window. An
  unknown document yields an empty `DocumentChunks`, not an error.

`LexicalIndex` is a capability of the store, not a separate stage: `search_lexical(ns,
query, k, flt)` and `count_lexical(ns)` run over the same chunk text, and hybrid mode
requires the store object to implement both. Lexical hits report `score_kind="lexical"`;
`"bm25"` is reserved for an implementation with corpus IDF and TF saturation. Neither is
comparable with `cosine` (ADR-0012).

The namespace stays `<corpus>_<corpus_version>_<model>_<dim>_<index_hash[:8]>`, derived
from the ingest stages only (ADR-0020).

## Why a major bump

`setup` is part of `Plugin`, so changing its signature is a contract change under
ADR-0035: a plugin written for the old mapping would keep loading and fail at an arbitrary
moment instead of being rejected before `setup()`. `Page.ordered` is additive and defaulted
and would not bump the port alone; it rides along with the signature change. The supported
major lives in `ocrrag_core.ports.PROTOCOL_MAJOR` (`{"store": 8}`, everything else `2`).

## Conformance

`check_store` covers the whole port, including the two store@8 changes:

- the seeded canonical document has a page with `ordered=True`; `document()` must return
  it unchanged, so a store that drops the flag fails before an edit is lost;
- `document_stats` carries the document's `attrs`;
- `update_document_meta(title=...)` renames, marks the name as uploaded, keeps the OCR
  heading and leaves tags alone, and `document()` agrees with the fresh stat;
- `update_document_meta(attrs=...)` merges a tag into the document and every chunk, so
  `query(..., StoreFilter(attrs=...))` finds the chunks and chunker keys survive;
- an empty value deletes the tag from the document and the chunks, and the filter stops
  matching;
- an unknown id and a chunk-only document yield `None`;
- hash lookup, page windows, filters, idempotent upsert and atomic replacement behave as in
  store@7.

The same suite runs against `FakeStore` in unit tests and `PgVectorStore` in integration
tests (ADR-0024).

## pgvector layout

`<table>_pages` gains `ordered boolean NOT NULL DEFAULT false`. `install_schema` adds the
column when it is absent; pages written before the column have no reading-order claim, so
`false` is the honest default rather than a guess. `canonical.py` selects and inserts the
column with the rest of the page. No other schema change.

## Consumers

- `services` / `apps/api`: `GET /documents/{id}/pages` and the layout routes carry
  `Page.ordered` through the reader and the correction write path; `PATCH /documents/{id}`
  calls `update_document_meta`.
- `apps/web`: keeps a human page's order when it saves a correction and offers
  re-indexing, so search catches up with the page a reader already sees.
