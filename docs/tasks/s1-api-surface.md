---
id: s1-api-surface
owner: session-1
scope:
  - apps/api/**
  - services/**
  - packages/core/src/ocrrag_core/pipeline.py
  - tests/e2e/**
  - docs/tasks/s1-api-surface.md
  - docs/adr/0025-documents-and-ingest-inputs.md
depends_on: [s1-store-documents, s1-api-hygiene]
status: done
dod:
  - documents-endpoint
  - ingest-inputs
  - ingest-bounds
  - job-report
  - job-list
  - job-privacy
  - e2e-coverage
  - make-check-green
---

# s1-api-surface: документы и входы ingest

## Цель
Закрыть два разрыва, из-за которых HTTP-клиент не мог пройти цикл ingest -> фильтр ->
поиск без доступа к файловой системе и без угадывания: опубликовать список
проиндексированных документов и научить `POST /ingest` принимать пути и конкретные
источники. Заодно задание начинает отчитываться о результате и времени, а список
заданий переживает перезапуск клиента. Решение - ADR-0025.

## Границы
- `packages/core/`: `Pipeline.document_stats()` - тонкая обёртка над `store@2` под
  tracer, без нового порта и без доступа адаптера к `_parts`.
- `services/`: `DocumentInfo`, `PipelineService.documents` (scope `search`),
  `ingest_file`, `ingest_sources`, `MAX_INGEST_ITEMS`, `_check_ingest_items`.
- `apps/api/`: роуты `GET /documents`, `GET /jobs`, необязательное тело `/ingest`,
  расширенный `JobStatus`, `paths`/`sources` в `JobRegistry`.
- Содержимое сессий и пагинация - T2; `k`/`candidates` для `/ask` - T4.

## Решения
- **Источник правды - стор.** `/documents` вызывает `Pipeline.document_stats()`, а не
  читает манифест приложения: список не может разойтись с индексом (ADR-0024).
- **`search` читает корпус.** Перечисление документов раскрывает состав корпуса так же,
  как выдача, поэтому требует тот же scope; `ask` его не подразумевает.
- **Тело `/ingest` выбирает режим.** Нет тела - корпус коннектора; `paths` - файлы
  хоста; `sources` - записи коннектора; вместе - `400`, потому что порядок двух потоков
  стал бы контрактом.
- **Границы ingest - в `services`.** `MAX_INGEST_ITEMS = 100` проверяется в use case и
  дублируется в схеме, как `document_ids` (ADR-0023): HTTP получает `ValidationError`,
  CLI - `ConfigError`.
- **Задание - журнал.** `documents` фиксирует то, что было проиндексировано в момент
  выполнения; `/documents` показывает текущее состояние. Это разные вопросы.
- **Приватность заданий как у сессий.** Свои - по `sees_every_session`; чужой id -
  `404`, а не `403`: существование чужого задания - тоже информация.
- **Без пагинации сейчас.** `/jobs` ограничен `MAX_JOBS`, `/documents` отражает размер
  корпуса; курсоры - отдельная задача T2.

## DoD
| DoD | Где |
|---|---|
| `documents-endpoint` | `documents` в `apps/api/src/ocrrag_api/app.py`, `PipelineService.documents`, `test_documents_lists_what_ingest_indexed`, `test_documents_describes_what_the_store_holds` |
| `ingest-inputs` | `IngestRequest`, `JobRegistry.submit`, `test_ingest_accepts_paths`, `test_ingest_accepts_named_sources`, `test_ingest_inputs_are_mutually_exclusive`, `test_ingest_sources_ingests_named_connector_entries` |
| `ingest-bounds` | `MAX_INGEST_ITEMS`, `_check_ingest_items`, `test_ingest_inputs_are_bounded`, `test_ingest_paths_are_bounded` |
| `job-report` | `JobStatus.documents`/`created_at`/`started_at`/`finished_at`, `test_a_job_reports_its_documents_and_timestamps` |
| `job-list` | `JobRegistry.list`, `jobs` в `app.py`, `test_a_job_reports_its_documents_and_timestamps` |
| `job-privacy` | `list`/`job_status`, `test_a_job_is_private_to_its_owner`, `test_missing_scope_is_403_not_401` |
| `e2e-coverage` | `tests/e2e/test_api_skeleton.py` (документы и список заданий после ingest) |
| `make-check-green` | `make check`, `make e2e` |
