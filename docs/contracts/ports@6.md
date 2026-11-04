---
port: store
version: 6
status: accepted
---

# Contracts: store@6

> Superseded by `store@8` (`ports@8.md`); this page is kept for history.

Source of truth: `packages/core/src/ocrrag_core/ports.py`, `types.py`, `titles.py`,
`tables.py` and `conformance/store.py`. This page supersedes the `store` section of
`ports@1` … `ports@5`; every other port stays at major 1. A plugin declares
`protocol_version = "store@6"`.

## What changed from store@5

The document now records who named it, keeps the OCR heading beside the display name, and
remembers how its bytes entered the index (ADR-0033). The store also answers "have I seen
these bytes before", which is what makes an upload idempotent without a second OCR pass.

```python
class Document(Spec):
    id: str
    source: str
    content_hash: str
    source_name: str = ""
    media_type: str = ""
    title: str = ""  # store@5
    title_source: TitleSource = ""  # new in store@6: "" | "uploader" | "ocr"
    heading: str = ""  # new in store@6: always the OCR heading
    origin: SourceKind = ""  # new in store@6: "" | "connector" | "upload" | "path"
    pages: tuple[Page, ...] = ()
    attrs: dict[str, str] = {}


class DocumentStat(Spec):
    document_id: str
    chunks: int
    page_from: int  # zero-based, inclusive
    page_to: int  # zero-based, inclusive
    source: str = ""
    source_name: str = ""
    content_hash: str = ""
    title: str = ""
    title_source: TitleSource = ""  # new in store@6
    heading: str = ""  # new in store@6
    origin: SourceKind = ""  # new in store@6
```

The port gains one method:

```python
async def document_by_hash(ns: str, content_hash: str) -> DocumentStat | None: ...
```

## Semantics

- `title_source` says who chose `title`: `"uploader"` for a name typed by a person,
  `"ocr"` for a heading the engine emitted, `""` for rows written before store@6. It is
  provenance, not presentation; a client must not compute it.
- `heading` is always the OCR `type="title"` block, even when `title` is an uploader's
  name. The two fields exist so overriding a display name never destroys what the
  document calls itself.
- `origin` is how the bytes entered the index: `"connector"` (discovered by a connector),
  `"upload"` (staged through the API), `"path"` (an explicit path on a command line), or
  `""` (rows written before store@6). A scan uses it to tell a deleted connector file from
  a document that never belonged to the connector; supersession applies only to
  `"connector"`.
- `document_by_hash` returns the document whose stored `content_hash` equals the argument,
  or `None`. An empty hash never matches. Rows written before store@6 carry no hash and are
  invisible here, which is why the field defaults to `""` instead of being required.
- All three new fields round-trip through `replace_document(..., document=...)`,
  `document()` and `document_stats()`. A store that drops them is not store@6.
- `title`, `source_name`, `content_hash`, `media_type` and the canonical page range behave
  exactly as in store@5.

## Why a major bump

`title_source`, `heading` and `origin` are new fields on two contract types, and
`document_by_hash` is a new method on the port. A `store@5` plugin cannot persist the
provenance or answer the hash lookup, so it must fail with `ProtocolMismatch` before
`setup()` instead of quietly losing the data. The supported major lives in
`ocrrag_core.ports.PROTOCOL_MAJOR` (`{"store": 6}`); the registry and conformance read it
instead of hardcoding a number.

## Unchanged from store@5

- Identity: `name`, `protocol_version`, `settings_model`, `capabilities`, `setup`,
  `aclose`.
- The canonical graph: `pages`, typed `blocks`, parsed `tables`/`cells` and their
  `rowspan`/`colspan`/`header` flags. The document, not its chunking, is the system of
  record; chunk overlap never reaches a reader.
- `replace_document` is one transaction: new chunks and canonical pages become visible
  together, or the old ones stay. Empty `items` deletes the document.
- `upsert` is idempotent per `(ns, chunk_id)` and does not touch canonical pages.
- `delete_document` returns the number of removed chunks and removes the canonical
  document as well.
- `query` returns hits ordered by score descending with `score_kind="cosine"` and honours
  `StoreFilter(document_ids, attrs)`; `chunks` still selects by page-span overlap.
- `document()` returns `None` for an unknown document, a chunk-only document and a
  document with zero canonical pages.
- The namespace remains `<corpus>_<corpus_version>_<model>_<dim>_<index_hash[:8]>`
  (ADR-0020). Canonical tables follow the chunk table's name.

## Conformance

`check_store` seeds a small `Document` (`seed_document`) with a title, two pages, typed
blocks and a table, then asserts that:

- `replace_document(..., document=doc)` round-trips the document unchanged, including
  `title`, `title_source`, `heading` and `origin`;
- `document()` returns `None` for an unknown id and for a chunk-only document;
- `document_stats` keeps `source`, `source_name`, `content_hash`, `title`,
  `title_source`, `heading`, `origin` and the canonical page range;
- `document_by_hash(ns, doc.content_hash)` returns the same document, and an unknown hash
  returns `None`;
- a chunk-only replace drops the previous canonical document;
- `delete_document` removes pages, blocks, tables and cells, not only chunks.

The same suite runs against `FakeStore` in unit tests and against `PgVectorStore` in
integration tests (ADR-0024).

## pgvector layout

`PgVectorStore` keeps `title`, `title_source`, `heading` and `origin` as
`text NOT NULL DEFAULT ''` columns in `<table>_documents`, beside `source`, `source_name`,
`content_hash`, `media_type`, `page_count` and `attrs`, with an index on
`(ns, content_hash)` for `document_by_hash`. The store@6 migration adds the columns and
backfills existing rows without a re-ingest: `title_source = 'ocr'` and `heading = title`
when the title is non-empty, `origin = ''` because the old rows do not record it. The
canonical tables `<table>_pages`, `_blocks`, `_tables`, `_cells` and the transaction rules
are unchanged from store@5.

## Consumers

- `services`: `IngestReport`, `DocumentInfo` and `DocumentPages` carry `title`,
  `title_source`, `heading` and `origin`; uploads are deduplicated through
  `document_by_hash`; `scan_sources` uses `origin` and the hash to classify entries.
- `apps/api`: the same fields in `GET /documents`, `GET /documents/{id}/pages`,
  `GET /jobs/{id}` and `POST /sources/scan`.
- `apps/web`: names a document by `title`, falls back to `source_name`, then
  `Документ <id>`; shows the OCR heading when an uploader overrode it; hides upload,
  scan and delete actions when `/me` does not grant `ingest`.
