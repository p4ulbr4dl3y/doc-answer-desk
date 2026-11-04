---
id: fix-p-delete-cleanup
owner: session-p
scope:
  - services/src/ocrrag_services/use_cases/documents.py
  - services/tests/**
  - packages/lib-storage/**
  - packages/plugin-ocr-unlimited/**
  - docs/adr/0062-delete-cleans-derived-data.md
  - docs/tasks/fix-p-delete-cleanup.md
status: doing
dod: [delete-artifacts, idempotent-delete, make-check]
---

# fix-p-delete-cleanup

Security audit F-11: `DELETE /documents/{id}` removed the store row and layout
versions, but left the upload blob, rendered pages and the OCR IR cache behind.

## Scope

- `BlobStorage.delete` and `PageCache.delete_document` in `lib-storage`; the use case
  removes both after the store row, keyed by the document's content hash.
- A missing blob/page is not an error; repeated deletion still answers the existing
  `404` from `DocumentNotFound`.
- `PgDocumentCache.delete` and `UnlimitedOcr.forget_document` give the OCR plugin a
  cleanup entry point. Wiring it into the use case needs a capability the `ocr@2` port
  does not have, so it is left to the follow-up described in ADR-0062.
- Append-only journals are not rewritten: `layout-audit.jsonl` gets a `forget` line,
  and session journals keep their recorded snippets (ADR-0062).

## DoD

- After delete, no blob and no page-cache files for that content hash remain; another
  document keeps both.
- A repeated delete raises `DocumentNotFound` (the API maps it to `404`), never `500`.
- `make check` is green.
