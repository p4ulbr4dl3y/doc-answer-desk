---
port: store
version: 7
status: accepted
---

# Contracts: store@7

> Superseded by `store@8` (`ports@8.md`); this page is kept for history.

Source of truth: `packages/core/src/ocrrag_core/ports.py`, `types.py` and
`conformance/store.py`. This page supersedes the `store` section of `ports@1` … `ports@6`;
every other port stays at major 1. A plugin declares `protocol_version = "store@7"`.

## What changed from store@6

A document can be renamed and tagged after ingest, without re-reading its bytes. The
listing exposes the tags it can filter by, and one port method writes the name and the
tags to the document row and to every chunk row in one transaction (ADR-0036).

```python
class DocumentStat(Spec):
    document_id: str
    chunks: int
    page_from: int  # zero-based, inclusive
    page_to: int  # zero-based, inclusive
    source: str = ""
    source_name: str = ""
    content_hash: str = ""
    title: str = ""
    title_source: TitleSource = ""
    heading: str = ""
    origin: SourceKind = ""
    attrs: dict[str, str] = {}  # new in store@7: the document's tags
```

`Document.attrs` and `Chunk.attrs` already existed; `DocumentStat` did not repeat them,
so a client could filter by a tag it could not list. No other type changes.

The port gains one method:

```python
async def update_document_meta(
    ns: str,
    document_id: str,
    *,
    title: str | None = None,
    attrs: Mapping[str, str] | None = None,
) -> DocumentStat | None: ...
```

## Semantics

- `title=None` leaves the display name alone. Any other value replaces `title` and sets
  `title_source="uploader"`. `heading` is never touched: it stays the OCR `type="title"`
  block, so a future heading index does not depend on the name a person chose
  (ADR-0033). An empty title clears the name and its provenance instead of recording a
  blank uploader title.
- `attrs=None` leaves the tags alone. Any other mapping is merged into the document's
  `attrs` **and** into every chunk's `attrs` in the same transaction. A key with an empty
  value deletes that tag. Chunk keys written by the chunker (`split`,
  `deduped_header_rows`, …) survive: only the keys named in `attrs` change.
- The chunk write is not an implementation detail: `StoreFilter(attrs=...)` filters
  chunks. A tag written only to the document row would filter the corpus listing and not
  the search, so the contract requires both views to move together.
- The method returns the fresh `DocumentStat`. An unknown document, or one the store knows
  only as chunks (no canonical metadata row with pages), yields `None`, exactly as
  `document()` reports it. A stale id is an interface situation, not a server fault.
- Calling the method with both arguments `None` changes nothing and returns the current
  `DocumentStat` (`None` when the document is unknown). It is a read, not an error.
- `document_stats` and `document_by_hash` both carry `attrs`, so a listing and the
  upload-dedupe path agree about a document's tags.

## Why a major bump

`update_document_meta` is a new method on the port. `runtime_checkable` checks for the
attribute, so a `store@6` plugin would fail the isinstance check at an arbitrary moment
instead of being rejected by the registry before `setup()`. The supported major lives in
`ocrrag_core.ports.PROTOCOL_MAJOR` (`{"store": 7}`); the registry and conformance read it
instead of hardcoding a number (ADR-0035).

`DocumentStat.attrs` is additive and defaulted, which alone would not bump the port; the
method is what forces the bump, and the field rides along with it.

## Unchanged from store@6

- Identity: `name`, `protocol_version`, `settings_model`, `capabilities`, `setup`,
  `aclose`.
- `upsert` is idempotent per `(ns, chunk_id)` and does not touch canonical pages.
- `replace_document` is one transaction and replaces the document's `attrs` wholesale; a
  later `update_document_meta` merges into whatever `replace_document` last wrote.
- `delete_document`, `count`, `chunks`, `query`, `search_lexical`, `document()`,
  `document_by_hash` and the namespace scheme behave exactly as in store@6.
- `StoreFilter(document_ids, attrs)` keeps `@>` semantics: every named pair must match.

## Conformance

`check_store` extends the canonical document section and asserts that:

- `document_stats` carries the document's `attrs`;
- `update_document_meta(title=...)` renames the document, marks the name as uploaded,
  keeps the OCR heading, leaves the tags alone and is visible through `document()` too;
- `update_document_meta(attrs=...)` merges the tag into the document and into every chunk,
  so `query(..., StoreFilter(attrs=...))` finds the chunks and the chunker's own keys
  survive;
- an empty value deletes the tag from the document and from the chunks, and the filter
  stops matching;
- an unknown id and a chunk-only document yield `None`.

The same suite runs against `FakeStore` in unit tests and against `PgVectorStore` in
integration tests (ADR-0024).

## pgvector layout

No schema migration: `<table>_documents` and `<table>` already have
`attrs jsonb NOT NULL DEFAULT '{}'`. `update_document_meta` issues one
`UPDATE … SET attrs = (attrs - %s::text[]) || %s::jsonb` on the document row and one on
the chunks, on a single `_connection()` transaction. `document_stats` and
`document_by_hash` add `d.attrs` to their `SELECT` (and to `GROUP BY`); the rest of the
queries are unchanged. A metadata row without pages (a chunk-only document) is not
renameable, matching `document()`.

## Consumers

- `services` / `apps/api`: `PATCH /documents/{id}` validates the tag pairs and calls
  `update_document_meta`; `GET /documents` carries `attrs` so the corpus can list and
  filter by them.
- `apps/web`: shows tags in the corpus, offers inline rename and tag editing, and turns a
  tag into a search filter without re-indexing.
