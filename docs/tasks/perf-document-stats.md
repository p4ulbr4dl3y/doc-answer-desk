---
id: perf-document-stats
owner: session-perf
scope:
  - packages/plugin-store-pgvector/**
  - packages/session-jsonl/**
  - packages/core/src/ocrrag_core/pipeline_retrieval.py
  - packages/plugin-embed-llamacpp/**
  - packages/plugin-rerank-llamacpp/**
  - packages/lib-storage/**
  - apps/api/src/ocrrag_api/{jobs,job_journal,keys}.py
  - apps/web/src/api/queries/documents.ts
  - docs/adr/0068-*
  - docs/adr/0069-*
  - docs/tasks/perf-document-stats.md
  - docs/tasks/contract-store-document-stat.md
status: done
dod: [store-conformance, session-tests, job-tests, docs-check, make-check]
---

# perf-document-stats

Performance audit follow-up: the corpus listing, per-document reads, lexical
search, session listing and job journal all paid for data they did not need
(`docs/audits/2026-11-05-performance.md`).

## Scope

- `packages/plugin-store-pgvector`: denormalise chunk counters into
  `documents` and read them from there; keep them transactionally in sync with
  the chunks; `store@9` adds `document_stat` and `documents_by_source`.
- `packages/plugin-store-pgvector/lexical.py`: corpus stats over `documents`,
  one `ts_stat` for `df`, a bounded candidate window before exact BM25.
- `packages/core` + pgvector: `document()` accepts the same page window as
  `chunks`; `DocumentStat.page_count` keeps the total for navigation.
- `packages/session-jsonl`: stop parsing every event to list a session; cache
  the summary by `(mtime, size)`.
- `packages/core` + embed/rerank plugins: overlap independent async work.
- `apps/api`: append-only job journal deltas and O(1) key lookup.
- `packages/lib-storage`: incremental page-cache total.
- `apps/web`: name documents by one page-0 lookup each, not a 200-row corpus page.
- `docs`: audit report, ADR-0068/0069, and the proposed contract task.

## DoD

- `document_stats` reads counters from `documents`, not from `chunks`.
- Counters survive `upsert`, `replace_document`, `delete_document` and an
  upgrade from the pre-counter schema.
- Job recovery merges `<id>.json` with `<id>.jsonl`; a unit costs one delta line.
- `list_sessions` does not validate every event; a warm call stats files only.
- `document(page_from, page_to)` returns only the window and `page_count` stays total.
- `useDocumentNames` fetches one page per requested id, not a fixed 200-document page.
- `make check` green.
- `docs/audits/2026-11-05-performance.md` written and referenced.

## Remaining (separate tasks)

- PERF-09: default page window plus virtualization in the web reader. This
  needs a navigation decision; the server already accepts `page_from`/`page_to`.
- PERF-14: not applicable while `RawDoc` carries the full bytes.
