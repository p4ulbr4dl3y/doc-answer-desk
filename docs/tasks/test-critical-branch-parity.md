---
id: test-critical-branch-parity
owner: arena
scope:
  - packages/core/tests/**
  - apps/api/tests/**
  - services/tests/**
  - packages/plugin-store-pgvector/tests/**
  - packages/plugin-ocr-paddle/tests/**
status: done
dod:
  - core-rules-covered
  - job-errors-covered
  - vector-literal-covered
  - paddle-backend-covered
  - make-check
---

# test-critical-branch-parity

`make check` gate 3 says every typed error class has a test that raises it, and
`CONVENTIONS.md` §2 measures coverage as "every port method under conformance plus the
critical pipeline branches", not as a percentage. This task closes the branches where the
code had no test at all, so that measurement is honest.

A full statement-coverage run (`pytest -m "not integration and not bench and not e2e"`,
Python 3.12 tree with editable installs) gave 91.0% overall. The number is not the point;
the four areas below were read line by line and each gap is a branch a user can reach.

## Scope

- **`core/rules.py`** — eight `CapabilityMismatch` branches had no test that raises them, and
  no test named the rules at all: query completeness without a store or retriever, `dim-match`
  on a non-plugin part, four `ocr-options-supported` claims (bbox, tables, languages,
  `respect_layout` without a layout), and a non-answerer in the escalation chain. The rules
  docstring already says "adding a check = appending here plus one test"; this restores that.
- **`services/src/ocrrag_services/`** (jobs backend; the API entry point is
  `apps/api/src/ocrrag_api/routes/jobs.py`) — the error and journaling branches: submission that mixes an
  upload with paths, a re-read that names something else, the "nothing left to retry" 422,
  an unreadable journal entry, an unknown journal version, and the cancel of a job whose
  worker has not started.
- **`plugin-store-pgvector/mapping.py`** — `vector_literal` guards a dim mismatch and a
  non-finite embedding. Both are pure functions and were never executed: only the
  integration suite reached them.
- **`plugin-ocr-paddle/backend.py`** — the result-mapping layer. The tests replaced
  `PaddleRecognizer`, `PaddleLayout` and `PaddleTableParser` with fakes, so the code that
  turns a model dict into `Line`/`Region`/table markup never ran. Fake pipelines only: no
  weights, no network, no `paddle` extra.

## Not in scope

- Statement percentage as a gate. `arch-ideal-v2` excludes it and `CONVENTIONS.md` records
  why; nothing here adds a coverage threshold or a coverage dependency.
- `make e2e`-level flows and the Postgres integration suite, which already own the store
  contract and are a separate CI job.

## DoD

- `make check` is green.
- Each of the branches above is exercised by a test that fails when the branch is removed.
- No new dependency, no new marker, no production code changed.
