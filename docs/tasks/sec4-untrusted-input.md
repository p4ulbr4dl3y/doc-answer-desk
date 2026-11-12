---
id: sec4-untrusted-input
owner: arena
scope:
  - apps/api/src/ocrrag_api/routes/documents.py
  - apps/api/src/ocrrag_api/private_fs.py
  - apps/api/src/ocrrag_api/app.py
  - apps/api/src/ocrrag_api/auth.py  # public_paths переехал из app.py (size-gate)
  - services/src/ocrrag_services/jobs/registry.py
  - scripts/size_baseline.json  # 867->855: answerer shrink after trace-sink split
  - apps/api/tests/
  - apps/worker/
  - packages/lib-storage/src/ocrrag_lib_storage/uploads.py
  - packages/lib-pdf/src/ocrrag_lib_pdf/render.py
  - packages/plugin-answerer-plain/src/ocrrag_plugin_answerer_plain/
  - packages/plugin-answerer-agent/src/ocrrag_plugin_answerer_agent/
  - packages/plugin-ocr-unlimited/
  - docker-compose.yml
  - compose.multi.yaml
  - Dockerfile
  - .env.example
  - tests/security/
  - docs/multi-node.md
  - docs/SECURITY.md
  - docs/plans/security.md
  - docs/tasks/sec4-untrusted-input.md
  - docs/tasks/README.md
  - docs/OPEN_TASKS.md  # regen via make docs-index
  - uv.lock  # worker + lib-fsutil deps
depends_on: [sec0-hardening-zeros, sec3-db-boundary]
review_notes: "e2e ingest через воркер в compose проверен только статикой (yaml валиден, образ тот же, лимиты на месте): Docker/PG в стенде нет. Runtime-проверка compose остаётся за стендом с Docker."
status: review
dod:
  - upload-streams-to-disk
  - concurrency-semaphore-with-503
  - parse-worker-container-with-limits
  - traces-private-0600
  - negative-tests-21-22
---

# sec4-untrusted-input: загрузка потоком, воркер разбора, приватные трейсы

## Зачем

F-09, F-11, F-12: тело загрузки целиком буферизуется в памяти (до 64 МиБ на запрос, без
лимита конкурентности), недоверенные PDF/PNG разбираются нативными библиотеками в процессе
API, у контейнера нет лимитов, а трейсы answerer'ов с промптами и ответами пишутся мимо
`private_fs`.

Решение: `docs/adr/0074-security-hardening.md` §6.

## Границы

- Входит: чтение multipart чанками в `private_fs` (0600) с обрывом на
  `MAX_UPLOAD_BYTES + 1`; глобальный семафор `OCRAG_MAX_CONCURRENT_UPLOADS` и 503 при
  исчерпании; воркер разбора `ocrrag-worker` — тот же образ, отдельный контейнер, задания
  через существующую очередь Postgres (`SKIP LOCKED` + lease, ADR-0073 §4); лимиты
  контейнера (`mem_limit`, `pids_limit`, `cap_drop: [ALL]`, `no-new-privileges`,
  `read_only` + tmpfs); трейсы — только через приватную ФС с проверкой пути на старте.
- Не входит: граница пикселей (`sec0-hardening-zeros`), песочница уровня ядра
  (инфраструктурная строка плана, §4.3), RLS (`sec6-tenancy-acl`).

## Решения по ходу

- Новый брокер не появляется: очередь заданий уже в Postgres (B4), воркер — её потребитель.
- Профиль A может остаться in-process (`OCRAG_PARSE_WORKER=off`): требование ADR-0074 §6
  для одного доверенного оператора выполняется лимитами контейнера.
- Трейс — диагностика, а не артефакт пользователя: права 0600, отказ запуска плагина при
  пути в общем каталоге.
- Лимит конкурентности — на процесс (ADR-0018: один воркер на контейнер); глобальный
  предел задаёт число реплик и `limit_conn` края (`sec1-transport-headers`).

## DoD

- Тесты 21–22 из плана; e2e ingest проходит через воркер в compose.
- `JobRegistry.open(consume=False)`: минимальный флаг без смены семантики (дефолт True); нужен, чтобы API в compose только сабмитил в pg-очередь.
- `make check`, `make test-integration` зелёные; локальный CLI-режим не требует воркера.
- Статусы F-09, F-11, F-12 обновлены в `docs/SECURITY.md`.
