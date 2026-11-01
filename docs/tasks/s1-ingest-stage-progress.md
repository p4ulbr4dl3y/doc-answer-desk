---
id: s1-ingest-stage-progress
owner: session-1
scope:
  - packages/core/src/ocrrag_core/pipeline.py
  - packages/core/tests/
  - services/src/ocrrag_services/service.py
  - services/tests/
  - apps/api/src/ocrrag_api/jobs.py
  - apps/api/src/ocrrag_api/schemas.py
  - apps/api/src/ocrrag_api/app.py
  - apps/api/tests/
  - apps/web/src/routes/QueueScreen.tsx
  - apps/web/src/lib/format.ts
  - apps/web/src/lib/format.test.ts
  - apps/web/src/api/types.ts
  - apps/web/e2e/stage-progress.spec.ts
  - docs/tasks/s1-ingest-stage-progress.md
depends_on: [s1-web-batch-upload]
status: done
dod:
  - pipeline-progress-hook
  - job-stage-field
  - unit-stage-sequence
  - web-stage-label
  - e2e-stage-visible
---

# s1-ingest-stage-progress: видимые стадии, а не спиннер

## Зачем

Задание знает только `processed/total` по документам (`apps/api/src/ocrrag_api/jobs.py:76-78`).
На одном большом PDF прогресс стоит на `0/1` всё время OCR, хотя пайплайн уже прошёл несколько
стадий и мог бы об этом сказать. Постраничный прогресс здесь не обещаем: `OcrEngine.to_document`
(`packages/core/src/ocrrag_core/ports.py:59`) возвращает документ целиком, поэтому номер страницы
наблюдаем только при смене сигнатуры порта - это отдельное решение, не этот таск.

## Границы

- Входит: колбэк прогресса в `Pipeline.ingest_document`, поле `stage` в `JobStatus`, стадии
  `ocr → chunking → contextualizer → embedding → indexing`, подпись стадии в очереди.
- Не входит: `ocr@2`, постраничный счётчик, обновление стадии через SSE (фаза 3), ETA.

## Решения

- **Стадия - сигнал пайплайна, а не догадка джобы.** `_stage` уже знает имя стадии
  (`pipeline.py`); колбэк передаётся из сервиса в `ingest_document(..., progress=...)` и вызывается
  до начала работы стадии. Порт не меняется: это параметр метода, а не протокола.
- **Колбэк вызывается в том же потоке, без очередей.** Джоба пишет `job.stage` в памяти, а журнал
  получает стадию на ближайшей записи (перед следующим документом и в конце задания). Пять записей
  на документ превратили бы журнал в лог, а стадия нужна живому экрану, не восстановлению.
- **Пустая стадия - нормальное значение.** `stage: ""` для заданий, восстановленных после рестарта
  со старым журналом (`jobs.py:_restore`), клиент показывает нейтральное «в очереди».

## DoD

| DoD | Где |
|---|---|
| `pipeline-progress-hook` | `Pipeline.ingest_document(..., progress: Callable[[str], None] | None)`; `report()` перед каждой настроенной стадией |
| `job-stage-field` | `Job.stage` + `JobStatus.stage`; `jobs._ingest` передаёт колбэк в `ingest_upload`/`ingest_file`/`ingest_source` |
| `unit-stage-sequence` | `packages/core/tests/test_pipeline.py`: стадии одного документа, без contextualizer и для пачки |
| `web-stage-label` | `jobStageLabel` в `lib/format.ts`; подпись в строке очереди и в карточке задания |
| `e2e-stage-visible` | `apps/web/e2e/stage-progress.spec.ts`: «Распознавание» сменяется на «Сохранение» |
