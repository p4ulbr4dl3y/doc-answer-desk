---
id: s1-ingest-signals
owner: session-1
scope:
  - services/src/ocrrag_services/service.py
  - services/src/ocrrag_services/__init__.py
  - services/tests/test_service.py
  - apps/api/src/ocrrag_api/app.py
  - apps/api/src/ocrrag_api/jobs.py
  - apps/api/src/ocrrag_api/schemas.py
  - apps/api/tests/test_api.py
  - apps/web/src/api/schema.d.ts
  - apps/web/src/lib/format.ts
  - apps/web/src/lib/format.test.ts
  - apps/web/src/routes/QueueScreen.tsx
  - docs/API.md
  - docs/tasks/s1-ingest-signals.md
depends_on: [s1-production-ingest]
status: done
dod:
  - source-metadata-in-list
  - connector-identity
  - scan-timestamp
  - job-target-and-current
  - cancel-job
  - docs
  - make-check-green
  - ui-check-green
---

# s1-ingest-signals: карточка источника говорит правду и умеет отменять работу

## Цель
Дать клиенту данные, которых ему не хватает для рабочего экрана индексации, не заставляя
его угадывать: человеческое имя и размер источника, адрес коннектора, время сверки, цель
и текущий файл задания, отмену длинного OCR.

Это продолжение ADR-0033: новых сущностей нет, уточняется то, что уже есть.

## Границы
- `services/`: `SourceInfo` получает `title`, `pages`, `chunks`, `size`; `sources()`
  возвращает `SourcesView` с `connector` и `location`; `ScanReport` получает `scanned_at`.
- `apps/api/`: `Job` получает `kind`, `targets`, `current`, `cancel_requested`;
  `JobState.cancelled`; `POST /jobs/{id}/cancel`; те же поля в `JobStatus`.
- `apps/web/`: только сгенерированный `schema.d.ts` и метка состояния `cancelled`.
- Документация: `docs/API.md`.

## Решения
- `size` - атрибут discovery (`SourceRef.attrs["size"]`), `0` значит «коннектор не сказал».
  Клиент не лезет в файл и не вычисляет размер по uri.
- `title` - сохранённый заголовок документа (`DocumentStat.title`), пустой для
  неиндексированного источника. Имя файла остаётся адресом, а не названием.
- `connector`/`location` - имя плагина и его конфигурационный корень, если он задан.
  Это адрес списка, а не догадка клиента.
- `scanned_at` ставит сервер в момент сверки: время - факт, а не состояние React.
- `kind` + `targets` описывают цель задания данными; русские формулировки остаются в UI.
- Отмена: `cancel_requested` в журнале, `CancelScope` вокруг ingest. Отмена queued
  задания терминальна сразу; running реагирует на следующем await. Внешняя остановка
  процесса не считается отменой и по-прежнему возобновляется после рестарта.
- `POST /jobs/{id}/cancel` идемпотентен для уже отменённого задания; завершённое
  задание даёт `409 Conflict`.

## DoD
- `GET /sources` отдаёт имя, размер, страницы/фрагменты для индексированных строк и
  адрес коннектора; неиндексированная строка не притворяется документом.
- `POST /sources/scan` возвращает `scanned_at`.
- `GET /jobs/{id}` называет цель (`kind`, `targets`) и текущий файл (`current`).
- `POST /jobs/{id}/cancel` переводит задание в `cancelled`, прерывая текущий OCR;
  после рестарта отменённое задание не возобновляется.
- `make check` и `make ui-check` зелёные.
