---
id: contract-store-document-stat
owner: session-perf
scope:
  - packages/core/src/ocrrag_core/ports.py
  - packages/core/src/ocrrag_core/types.py
  - packages/core/src/ocrrag_core/conformance/store.py
  - packages/core/tests/
  - packages/plugin-store-pgvector/src/ocrrag_plugin_store_pgvector/store.py
  - packages/plugin-store-pgvector/src/ocrrag_plugin_store_pgvector/documents.py
  - packages/plugin-store-pgvector/tests/
  - docs/contracts/ports@9.md
  - docs/adr/0068-*
status: proposed
dod: [store-conformance, perf-gates, make-check]
---

# contract-store-document-stat

Proposed: `store@9` additions that the denormalised counters (ADR-0068) cannot
deliver on their own.

## Motivation

`document_stats(ns)` returns the whole corpus. PERF-01 makes that cheap, but the
listing is still O(N) in Python and O(N) in payload, and two callers still need a
single document's metadata:

- `page_image` (and `document_raw`, `page_text`) call `_source_bytes`, which
  needs `source`, `content_hash` and `origin` for one id (PERF-02). Today they
  pay the whole listing and then scan it in Python.
- ingest calls `_previous_meta(source)` and `_retire_superseded(source)`, which
  need documents by source (PERF-03). Today each call pays the whole listing, so
  ingest is O(N^2) even though the aggregate itself is now O(1).

Neither is solvable inside the plugin without changing the `Store` protocol, and
inventing a method not in the port is forbidden by convention.

## Proposed port additions (`store@9`)

- `document_stat(ns, document_id) -> DocumentStat | None` — one indexed read by id.
- `documents_by_source(ns, source) -> tuple[DocumentStat, ...]` — indexed read by source.

Both return the same `DocumentStat` rows as `document_stats`, so the port docstring
and conformance can reuse the existing assertions.

## Conformance

- `check_store` gains cases: `document_stat` returns `None` for an unknown id and
  matches the row from `document_stats` for a known one; `documents_by_source`
  returns exactly the documents written with that source, ordered by id.
- `document_stat` must not read the `chunks` table (assertion on statement count or
  a dedicated integration probe).

## DoD

- ADR accepted, `docs/contracts/ports@9.md` added.
- `make check` green.
- PERF-02 / PERF-03 closed in the audit report.
