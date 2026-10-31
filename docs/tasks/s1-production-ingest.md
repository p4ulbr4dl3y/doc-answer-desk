---
id: s1-production-ingest
owner: session-1
scope:
  - packages/core/src/ocrrag_core/**
  - packages/core/tests/**
  - packages/plugin-store-pgvector/**
  - services/src/ocrrag_services/**
  - services/tests/**
  - apps/api/**
  - apps/web/**
  - docs/contracts/ports@6.md
  - docs/adr/0033-production-ingest.md
  - docs/tasks/s1-production-ingest.md
  - docs/API.md
depends_on: [s1-document-titles]
status: done
dod:
  - upload-api
  - title-provenance
  - durable-jobs
  - delete-document
  - source-scan
  - store-v6-port
  - conformance
  - pgvector-migration
  - web-upload-and-delete
  - docs
  - make-check-green
  - ui-check-green
---

# s1-production-ingest: документ попадает в базу из API, а не с диска оператора

## Цель
Сделать загрузку документов обычным пользовательским сценарием: файл приходит через
`POST /documents`, байты сохраняются неизменяемо, задание переживает рестарт, документ
можно удалить, а заголовок имеет провенанс (загрузчик или OCR). Решение - ADR-0033,
контракт - `store@6`.

## Границы
- `packages/core/`: `title_source`, `heading`, `origin` в `Document`/`DocumentStat`;
  `Store.document_by_hash`; `Pipeline.ingest_document(..., title, origin)`,
  `delete_document`, `source_hash`; conformance и `FakeStore`.
- `services/`: `uploads.py` (sniffing по сигнатуре, лимит, content-addressed blob),
  `stage_upload`, `ingest_upload`, `delete_document`, `scan_sources`, вытеснение старой
  версии источника.
- `apps/api/`: multipart `POST /documents`, `DELETE /documents/{id}`,
  `POST /sources/scan`, файловый журнал заданий с восстановлением после рестарта.
- `apps/web/`: форма загрузки, проверка изменений источника, удаление документа.
- `plugin-store-pgvector`: колонки `title_source`, `heading`, `origin`, поиск по хешу,
  backfill-миграция.
- Документация: ADR-0033, `ports@6`, API.

## Вне scope
Поколения индекса и стабильный namespace коллекции - отдельный таск
`s1-index-generations`: смена модели эмбеддингов заливается в новый namespace и
переключается указателем, а не переиндексацией на месте.

## DoD
- Загрузка PDF/PNG/JPEG с телефона создаёт задание и документ; повторная загрузка тех же
  байтов не запускает OCR.
- Заголовок: загрузчик > OCR `type="title"` > `source_name` > `Документ <id>`; провенанс
  хранится, клиент ничего не выводит.
- Задание, прерванное рестартом, продолжается; завершённые задания видны после рестарта.
- Удаление убирает документ из поиска и чтения; старые цитаты сохраняют свой сниппет.
- `POST /sources/scan` различает added/changed/unchanged/missing без эвристик.
- `make check` и `make ui-check` зелёные.
