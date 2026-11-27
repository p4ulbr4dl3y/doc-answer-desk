---
port: store
version: 4
status: accepted
---

# Contracts: store@4

> Superseded by `store@8` (`ports@8.md`); this page is kept for history.

Source of truth: `packages/core/src/ocrrag_core/ports.py`, `types.py`,
`tables.py` and `conformance/store.py`. This page supersedes the `store` section of
`ports@1`, `ports@2` and `ports@3`; every other port stays at major 1. A plugin declares
`protocol_version = "store@4"`.

## What changed from store@3

The store stops being an index with a name and becomes the canonical record of the OCR
result; chunks remain a derived search index (ADR-0031).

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

The IR gains the canonical types and two document fields:

```python
class Document(Spec):
    id: str
    source: str = ""
    source_name: str = ""
    content_hash: str = ""
    media_type: str = ""
    pages: tuple[Page, ...] = ()
    attrs: dict[str, str] = {}


class Page(Spec):
    index: int  # zero-based
    width: int = 0
    height: int = 0
    blocks: tuple[Block, ...] = ()


class Block(Spec):
    id: str
    type: str  # title | text | header | footer | page_number | caption | figure | ...
    text: str
    bbox: BBox | None = None
    confidence: float = 1.0
    tables: tuple[TableData, ...] = ()


class TableData(Spec):
    rows: tuple[TableRow, ...] = ()


class TableRow(Spec):
    cells: tuple[TableCell, ...] = ()


class TableCell(Spec):
    text: str
    rowspan: int = 1
    colspan: int = 1
    header: bool = False


class DocumentStat(Spec):
    document_id: str
    chunks: int
    page_from: int  # zero-based, inclusive
    page_to: int  # zero-based, inclusive
    source: str = ""  # connector uri
    source_name: str = ""  # human file name, e.g. the original PDF
    content_hash: str = ""  # hash of the source bytes
```

Semantics:

- `document` is the OCR result, not a retrieval artefact: pages, blocks and parsed tables
  as the engine produced them. Chunk overlap, cutting a table across boundaries and
  merging blocks are chunker decisions and have no place here.
- `replace_document(..., document=...)` writes chunks and the canonical document in **one
  transaction**. Either both are visible or neither is: a reader must never see pages the
  index does not cover, and a failed ingest must not leave a half-written page.
- A replace **without** `document` deletes the previous canonical document. The chunks are
  authoritative for what is indexed; keeping pages that no longer match the chunks would
  be stale text presented as the document.
- `document()` returns `None` for an unknown document, for a chunk-only document (one
  written by `upsert` or by a pre-store@4 plugin) and for a document whose `page_count` is
  zero. `None` is "there is no canonical text", not an error; the caller falls back to
  chunks.
- `DocumentStat.page_from`/`page_to` come from the canonical pages when the store has
  them (`0 .. page_count - 1`) and from the chunks otherwise. A document read as pages
  must not claim a narrower range because its last chunk ended early.
- `source_name`, `content_hash` and `media_type` are document metadata. They are additive
  for consumers but mandatory for plugins, so the major version moves.
- Tables are data. `ocrrag_core.tables.parse_tables` parses the OCR markup once, in the
  core, into rows and cells with `rowspan`/`colspan`/`header`; `attach_tables` puts them on
  the block that carried the markup. No adapter parses HTML.

## Why a major bump

`Store` is a port: a new member and a new keyword argument are contract changes. A
`store@3` plugin does not implement `document()` and does not accept `document=`, so it
must fail with `ProtocolMismatch` before `setup()` rather than at the first read. The
supported major lives in `ocrrag_core.ports.PROTOCOL_MAJOR` (`{"store": 4}`); the registry
and the conformance suite read it instead of hardcoding a number.

## Unchanged

- Identity: `name`, `protocol_version`, `settings_model`, `capabilities`, `setup`,
  `aclose`.
- `upsert` is idempotent per `(ns, chunk_id)` and does not touch canonical pages.
- `delete_document` returns the number of removed chunks and removes the canonical
  document as well.
- `query` returns hits ordered by score descending with `score_kind="cosine"` and honours
  `StoreFilter(document_ids, attrs)`; `chunks` still selects by page-span overlap.
- `document_stats` returns one row per document, ordered by `document_id`.
- The namespace remains `<corpus>_<corpus_version>_<model>_<dim>_<index_hash[:8]>`
  (ADR-0020). Canonical tables follow the chunk table's name, so one namespace still owns
  one set of tables.

## Conformance

`check_store` seeds a small `Document` (`seed_document`) with two pages, typed blocks and
a table, then asserts that:

- `replace_document(..., document=doc)` round-trips the document unchanged: page indices
  and geometry, block order and types, table spans and header flags;
- `document()` returns `None` for an unknown id and for a chunk-only document;
- `document_stats` keeps `source`, `source_name`, `content_hash` and the canonical page
  range;
- a chunk-only replace drops the previous canonical document;
- `delete_document` removes pages, blocks, tables and cells, not only chunks.

The same suite runs against `FakeStore` in unit tests and against `PgVectorStore` in
integration tests (ADR-0024).

## pgvector layout

`PgVectorStore` keeps the canonical graph in four tables beside the chunk table:
`<table>_pages`, `<table>_blocks`, `<table>_tables`, `<table>_cells`. Metadata
(`source`, `source_name`, `content_hash`, `media_type`, `page_count`, `attrs`) lives in
`<table>_documents`, keyed by `(ns, document_id)`. Tables and cells are keyed by
`table_id = "<block_id>#<n>"`, so one block may legally carry more than one table.

All five tables are written and deleted in the caller's transaction. `document()` issues
one query per level rather than a join: a join across blocks and cells would multiply rows
and lose the block order the page implies.

## Consumers

- `services`: `PipelineService.document_pages` under the `search` scope, returning
  `DocumentPages` (`page_count`, `pages`, `blocks`, `tables`, `source_name`,
  `content_hash`, `media_type`). An unknown document is an empty page list.
- `apps/api`: `GET /documents/{document_id}/pages?page_from=&page_to=` and
  `source_name`/`content_hash` in `GET /documents`.
- `apps/web`: the reader renders pages and structured tables; chunks are only a fallback
  for documents ingested before `store@4`.
