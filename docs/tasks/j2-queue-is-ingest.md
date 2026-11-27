---
id: j2-queue-is-ingest
owner: arena
scope:
  - docs/adr/0121-the-queue-is-ingest.md
  - docs/API.md
  - docs/SECURITY.md
  - docs/plans/jobs.md
  - docs/tasks/j2-queue-is-ingest.md
  - docs/tasks/README.md
  - docs/OPEN_TASKS.md
  - apps/api/src/ocrrag_api/routes/jobs.py
  - apps/api/src/ocrrag_api/routes/job_units.py
  - apps/api/src/ocrrag_api/job_schemas.py
  - apps/api/tests/test_jobs_domain_routes.py
  - tests/security/test_jobs_domain_scope.py
  - apps/web/src/api/schema.d.ts
  - apps/web/src/api/types.ts
  - apps/web/src/lib/format.ts
  - apps/web/src/lib/format.test.ts
  - apps/web/src/lib/wire.ts
  - scripts/export_wire_vocab.py
  - services/src/ocrrag_services/jobs/registry.py
  - services/src/ocrrag_services/jobs/unit_ops.py
  - services/tests/test_jobs_turns.py
  - apps/web/src/lib/jobs.test.ts
depends_on: [j1-job-domains]
status: doing
dod: [unit, security-negative, web-typecheck, docs-check]
---

# j2: очередь отвечает за ингест

Основание: ADR-0121, `docs/plans/jobs.md` §4 (j2). Единственный шаг плана, который
виден пользователю: после него в табе «Загрузка», в секции «Очередь», не может стоять
вопрос из чата.

## Что делается

- `GET /v1/jobs` читает только домен `ingest`; необязательный `?kind=` сужает вид
  внутри домена, неизвестный вид — `400`.
- `GET /v1/jobs/{id}`, `POST /retry`, `DELETE|PATCH|POST /units/*` и `POST /cancel`
  отвечают `404` на задаче домена `turn`: остановка хода — `POST /v1/ask/stop` со
  скоупом `ask`, а не `ingest`.
- `JobStatus.kind` в DTO очереди — `IngestKind`: `ask` невыразим, утечка ловится
  генератором схемы и `tsc`, а не ревьюером.
- `GET /v1/jobs/stream` шлёт только ингест.
- Веб: `IngestKind` в метках задач; ветки `ask` не нужны, потому что значения нет в типе
  (сейчас `tsc` падает `TS2366` ×2).

## DoD

- `apps/api/tests/test_jobs_domain_routes.py`: список, `404` на ход, SSE, `?kind=`.
- `tests/security/test_jobs_domain_scope.py`: держатель `ingest` не останавливает и не
  видит ход (F-30).
- `apps/web`: `npm run typecheck` зелёный, тесты меток (`vitest`) обновлены.
- `make check` + `make ui-check` зелёные; `docs/API.md` и `docs/SECURITY.md` обновлены.
