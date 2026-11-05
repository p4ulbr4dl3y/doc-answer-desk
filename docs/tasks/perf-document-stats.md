---
id: perf-document-stats
owner: session-perf
scope:
  - packages/plugin-store-pgvector/**
  - packages/session-jsonl/**
  - docs/adr/0068-*
  - docs/tasks/perf-document-stats.md
  - docs/tasks/contract-store-document-stat.md
status: done
dod: [store-conformance, session-tests, docs-check, make-check]
---

# perf-document-stats

Performance audit follow-up: the corpus listing and the per-document read paths
aggregated every chunk row on each request (PERF-01, PERF-02, PERF-06 in
`docs/audits/2026-11-05-performance.md`).

## Scope

- `packages/plugin-store-pgvector`: denormalise the chunk counters into the
  `documents` table and read them from there; keep them transactionally in sync
  with the chunks.
- `packages/session-jsonl`: stop parsing each journal line twice.
- `docs`: audit report, ADR-0068, and a proposed contract task for the per-id
  and per-source document lookups that are still needed (PERF-02, PERF-03).

## DoD

- `document_stats` reads counters from `documents`, not from `chunks`.
- Counters survive `upsert`, `replace_document`, `delete_document` and an
  upgrade from the pre-counter schema.
- `make check` green.
- `docs/audits/2026-11-05-performance.md` written and referenced.
