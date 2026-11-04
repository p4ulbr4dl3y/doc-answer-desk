---
id: fix-t4-storage-conformance
owner: session-t4
scope:
  - packages/core/**
  - packages/lib-storage/**
  - packages/lib-layout/**
  - packages/plugin-ocr-unlimited/**
  - docs/tasks/fix-t4-storage-conformance.md
status: doing
dod: [storage-conformance, negative-tests, make-check]
---

# fix-t4-storage-conformance

Audit finding: `LayoutStore`, `BlobStorage`, `PageCacheStore` and `DocumentCache` are
protocols with several implementations, but none of them had a conformance suite. A
backend could lose a redraw, leak another document on delete or return `None` where the
contract promises an empty tuple, and no test would notice.

## Decision

Keep the protocols in the libs (ADR-0057: storage protocols are not ports, they are
constructor dependencies) and add duck-typed structural checks to
`ocrrag_core.conformance.storage`. No `PORTS` entry, no `port@2`, no ADR: the core checks
the behaviour, it does not own the protocol.

## Scope

- `check_blob_store`, `check_page_cache`, `check_layout_store`, `check_document_cache`
  in core, taking `object` and never importing a lib.
- Positive runs against `BlobStore`, `PageCache`, `FileLayoutStore` and a faithful
  in-memory `DocumentCache`; the real `PgDocumentCache` runs the same suite in its
  integration test.
- One negative test per failure mode: lost overwrite, `None` instead of an empty tuple,
  a non-idempotent delete and a delete that leaks another document.

## DoD

- Every check fails on a deliberately broken implementation (negative tests).
- `make check` is green.
