---
port: store
version: 5
status: accepted
---

# Contracts: store@5

> Superseded by `store@8` (`ports@8.md`); this page is kept for history.

Source of truth: `packages/core/src/ocrrag_core/ports.py`, `types.py`, `titles.py`,
`tables.py` and `conformance/store.py`. This page supersedes the `store` section of
`ports@1` … `ports@4`; every other port stays at major 1. A plugin declares
`protocol_version = "store@5"`.

## What changed from store@4

The document carries its own name. `title` is extracted once at ingest from the OCR
`type="title"` block and stored beside the canonical pages (ADR-0032); a client no longer
invents a name from a file name, a slug or the first line of text.

```python
class Document(Spec):
    id: str
    source: str
    content_hash: str
    source_name: str = ""
    media_type: str = ""
    title: str = ""  # new in store@5
    pages: tuple[Page, ...] = ()
    attrs: dict[str, str] = {}


class DocumentStat(Spec):
    document_id: str
    chunks: int
    page_from: int  # zero-based, inclusive
    page_to: int  # zero-based, inclusive
    source: str = ""  # connector uri
    source_name: str = ""  # human file name, e.g. the original PDF
    content_hash: str = ""  # hash of the source bytes
    title: str = ""  # new in store@5
```

The `Store` port itself is unchanged from store@4:

```python
async def replace_document(
    ns: str,
    document_id: str,
    items: Sequence[ChunkVec],
    *,
    source: str = "",
    document: Document | None = None,
) -> None: ...


async def document(ns: str, document_id: str) -> Document | None: ...
```

## Semantics

- `title` is data, not presentation. The core computes it with
  `ocrrag_core.titles.document_title`: the first `type="title"` block in reading order,
  normalized (NFC, control characters removed, whitespace collapsed, case preserved).
  `header`/`footer` never win. A value without letters, containing `<`/`>`, or longer than
  300 characters is skipped.
- `title == ""` means the OCR found no usable heading. That is honest and expected: a
  reader shows `source_name`, then the file name from `source`, then `Документ <id>`.
  Nothing may derive a title from a slug, a hash, a category prefix or body text.
- The store keeps `title` with the metadata row and returns it from both `document()` and
  `document_stats()`. `replace_document(..., document=...)` writes it in the same
  transaction as pages and chunks; a chunk-only replace drops it with the document.
- `DocumentStat.page_from`/`page_to` come from the canonical pages when they exist and
  from the chunks otherwise. `source_name`, `content_hash` and `media_type` behave as in
  store@4.

## Why a major bump

`title` is a new field on two contract types. A `store@4` plugin returns a `Document`
without it and cannot persist it, so it must fail with `ProtocolMismatch` before `setup()`
rather than quietly losing the name. The supported major lives in
`ocrrag_core.ports.PROTOCOL_MAJOR` (`{"store": 5}`); the registry and conformance read it
instead of hardcoding a number.

## Unchanged from store@4

- Identity: `name`, `protocol_version`, `settings_model`, `capabilities`, `setup`,
  `aclose`.
- The canonical graph: `pages`, typed `blocks`, parsed `tables`/`cells` and their
  `rowspan`/`colspan`/`header` flags. The document, not its chunking, is the system of
  record; chunk overlap never reaches a reader.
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
  `title`;
- `document()` returns `None` for an unknown id and for a chunk-only document;
- `document_stats` keeps `source`, `source_name`, `content_hash`, `title` and the
  canonical page range;
- a chunk-only replace drops the previous canonical document;
- `delete_document` removes pages, blocks, tables and cells, not only chunks.

The same suite runs against `FakeStore` in unit tests and against `PgVectorStore` in
integration tests (ADR-0024).

## pgvector layout

`PgVectorStore` keeps `title` as a `text NOT NULL DEFAULT ''` column in
`<table>_documents`, beside `source`, `source_name`, `content_hash`, `media_type`,
`page_count` and `attrs`. The migration that adds the column backfills existing rows from
the first `kind = 'title'` block in `<table>_blocks`, so a store@4 corpus gains names
without a re-ingest. The canonical tables `<table>_pages`, `_blocks`, `_tables`, `_cells`
and the transaction rules are unchanged from store@4.

## Consumers

- `services`: `DocumentInfo.title` in `document_page`, `DocumentPages.title` in
  `document_pages`.
- `apps/api`: `title` in `GET /documents` and `GET /documents/{id}/pages`.
- `apps/web`: the corpus list and the reader name a document by `title`, fall back to
  `source_name`, and show `Документ <id>` when neither exists. No client-side extraction.
