---
port: store
version: 2
status: accepted
---

# Contracts: store@2

Source of truth: `packages/core/src/ocrrag_core/ports.py`, `types.py` and
`conformance/store.py`. This page supersedes the `store` section of `ports@1`; every other
port stays at major 1. A plugin declares `protocol_version = "store@2"`.

## What changed from store@1

One method was added:

```python
async def document_stats(ns: str) -> tuple[DocumentStat, ...]
```

`DocumentStat` is a frozen pydantic model:

```python
document_id: str
chunks: int
page_from: int  # zero-based, inclusive
page_to: int  # zero-based, inclusive
```

The returned tuple is ordered by `document_id` and contains exactly one entry per document
that has at least one stored chunk in `ns`. An empty or unknown namespace returns `()`, not
an error.

## Why a major bump

`Store` is a port, so adding a member is a contract change: a `store@1` plugin does not
implement `document_stats` and must not be silently accepted. The core's supported major
lives in `ocrrag_core.ports.PROTOCOL_MAJOR`; the registry and the conformance suite read it
instead of hardcoding `1`. A plugin that still declares `store@1` fails with
`ProtocolMismatch` before `setup()`, not at the first call.

## Unchanged

- Identity: `name`, `protocol_version`, `settings_model`, `capabilities`, `setup`, `aclose`.
- `upsert` is idempotent per `(ns, chunk_id)`; `replace_document` swaps atomically;
  `delete_document` returns the number of removed chunks; `count` counts chunks.
- `query` returns hits ordered by score descending with `score_kind="cosine"`, and honours
  `StoreFilter(document_ids, attrs)`.
- The namespace remains `<corpus>_<corpus_version>_<model>_<dim>_<index_hash[:8]>` (ADR-0020).

## Conformance

`check_store` asserts that:

- a fresh namespace has no documents;
- `document_stats` groups chunks by document, counts them and keeps the page range;
- documents appear in ascending `document_id` order;
- `replace_document` lowers the chunk count without leaving a stale row;
- `delete_document` removes the document from the listing.

The same suite runs against `FakeStore` in unit tests and against `PgVectorStore` in
integration tests (ADR-0024).
