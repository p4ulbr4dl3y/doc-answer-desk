---
id: j1-job-domains
owner: arena
scope:
  - docs/adr/0120-two-domains-one-ledger.md
  - docs/ADR_INDEX.md
  - docs/plans/jobs.md
  - docs/tasks/j1-job-domains.md
  - docs/tasks/README.md
  - services/src/ocrrag_services/jobs/__init__.py
  - services/src/ocrrag_services/jobs/admission.py
  - services/src/ocrrag_services/jobs/listing.py
  - services/src/ocrrag_services/jobs/model.py
  - services/src/ocrrag_services/jobs/store.py
  - services/src/ocrrag_services/jobs/pg.py
  - services/src/ocrrag_services/jobs/pg_sql.py
  - services/src/ocrrag_services/jobs/registry.py
  - services/src/ocrrag_services/jobs/turns.py
  - services/tests/jobs_conformance.py
  - services/tests/test_jobs_domains.py
  - services/tests/test_jobs_turns.py
depends_on: []
status: doing
dod: [unit, conformance, arch, size]
---

# j1: домен в леджере и реестре

Основание: ADR-0120, `docs/plans/jobs.md` §4 (j1). Симптом на экране лечится в j2, но
без этого шага фильтровать нечего: леджер не умеет отвечать «по домену».

## Что сделано

- `Job.domain` (`ingest` | `turn`), `MAX_INGEST_JOBS`/`MAX_TURN_JOBS` в `jobs/model.py`.
- `Job.targets` у хода пуст: вопрос читается из `turn.query`, а не выдаётся за имя файла.
- `JobLedger.list_for`, `pending_count`, `forget_overflow` принимают `domain`; в Postgres
  домен — это `payload->>'turn' IS NULL/NOT NULL` (колонка появится в j4).
- `JobRegistry.list(principal, *, domain=ingest, kinds=None)`: очередь по умолчанию —
  ингест, `kinds` сужает внутри домена.
- Бюджет приёма считается по домену: вопрос в работе больше не съедает место документа,
  и наоборот.
- Прунинг окна — по домену: 100 закрытых вопросов не вытесняют историю загрузок.
- `TurnQueue.turn_for_session` читает только домен `turn` и `MAX_TURN_JOBS`.

## DoD

- `services/tests/test_jobs_domains.py`: `targets` у хода пуст, список — один домен,
  ожидающий ответ не занимает ингест-бюджет.
- `services/tests/jobs_conformance.py`: окно и прунинг по домену на обоих леджерах.
- `make check` зелёный; `make arch`, `make size` — без новых нарушений.
