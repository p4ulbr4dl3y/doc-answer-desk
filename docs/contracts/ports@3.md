---
port: store
version: 3
status: accepted
---

# Contracts: store@3

> Superseded by `store@8` (`ports@8.md`); this page is kept for history.

Source of truth: `packages/core/src/ocrrag_core/ports.py`, `types.py` and
`conformance/store.py`. This page supersedes the `store` section of `ports@1` and
`ports@2`; every other port stays at major 1. A plugin declares
`protocol_version = "store@3"`.

## What changed from store@2

Two additions, both driven by the UI inspector (ADR-0028, ADR-0029):

```python
async def replace_document(
    ns: str,
    document_id: str,
    items: Sequence[ChunkVec],
    *,
    source: str = "",
) -> None: ...


async def chunks(
    ns: str,
    document_id: str,
    *,
    page_from: int | None = None,
    page_to: int | None = None,
) -> DocumentChunks: ...
```

`DocumentStat` gains one field, and `DocumentChunks` is new:

```python
class DocumentStat(Spec):
    document_id: str
    chunks: int
    page_from: int  # zero-based, inclusive
    page_to: int  # zero-based, inclusive
    source: str = ""  # connector uri; empty for pre-store@3 rows


class DocumentChunks(Spec):
    document_id: str
    source: str = ""
    chunks: tuple[Chunk, ...] = ()
```

Semantics:

- `source` is the uri the connector gave the document, passed by `Pipeline.ingest` and
  stored beside the chunks. It is metadata of the document, not of a chunk: renaming a
  document must not rewrite every row.
- `replace_document(..., source=...)` also stores the source; `items=()` deletes the
  document **and** its source. `delete_document` removes both as well.
- `chunks` returns stored chunks ordered by `Chunk.order`, with the document's source. A
  chunk is selected when its page span **overlaps** the window, so a citation on page 7
  shows the whole page, not only chunks that start there.
- An unknown document or namespace yields an empty `DocumentChunks` (empty tuple, empty
  source), not an error: a stale citation is not a server fault.
- `DocumentStat.source` defaults to `""`, so a store may legitimately not know the source
  of a row written before its own upgrade.

## Why a major bump

`Store` is a port: adding a member and changing a signature is a contract change. A
`store@2` plugin does not implement `chunks` and does not accept `source`, so it must fail
with `ProtocolMismatch` before `setup()` rather than at the first read. The supported
major lives in `ocrrag_core.ports.PROTOCOL_MAJOR` (`{"store": 3}`, everything else `@1`);
the registry and the conformance suite read it instead of hardcoding a number.

`source` is a keyword-only argument with a default, so a caller that does not care about
names still works - but a plugin must accept it, which is why the version moves anyway.

## Unchanged

- Identity: `name`, `protocol_version`, `settings_model`, `capabilities`, `setup`, `aclose`.
- `upsert` is idempotent per `(ns, chunk_id)`.
- `delete_document` returns the number of removed chunks; `count` counts chunks.
- `query` returns hits ordered by score descending with `score_kind="cosine"`, and honours
  `StoreFilter(document_ids, attrs)`.
- `document_stats` returns one row per document, ordered by `document_id`, aggregating the
  stored chunks (never a separate manifest).
- The namespace remains `<corpus>_<corpus_version>_<model>_<dim>_<index_hash[:8]>`
  (ADR-0020).

## Conformance

`check_store` asserts that:

- a fresh namespace has no documents and no chunks;
- `document_stats` groups chunks by document, counts them and keeps the page range;
- documents appear in ascending `document_id` order;
- `replace_document` with `source=` is reflected by `document_stats`;
- `chunks` returns the stored chunks in order, with that source;
- an unknown document yields an empty `DocumentChunks`, not an error;
- a page window selects chunks whose span overlaps it;
- `delete_document` removes the document, its chunks and its source (the listing and the
  window are both empty afterwards);
- `replace_document` lowers the chunk count without leaving a stale row.

The same suite runs against `FakeStore` in unit tests and against `PgVectorStore` in
integration tests (ADR-0024). The pgvector implementation keeps the source in a side table
`<table>_documents`, keyed by `(ns, document_id)`, joined into `document_stats`; chunks
stay in one searchable table.

## Consumers

- `services`: `DocumentInfo.source`, `DocumentChunks`/`DocumentChunk` DTOs, and
  `PipelineService.document_chunks` under the `search` scope, refusing a window wider than
  `MAX_READ_CHUNKS` instead of truncating it.
- `apps/api`: `source` in `GET /documents`, and
  `GET /documents/{document_id}/chunks?page_from=&page_to=` for citation inspection.
