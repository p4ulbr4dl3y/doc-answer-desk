---
id: s1-canonical-document-store
owner: session-1
scope:
  - packages/core/src/ocrrag_core/**
  - packages/core/tests/**
  - packages/plugin-store-pgvector/**
  - packages/eval/src/ocrrag_eval/replay.py
  - packages/eval/tests/test_replay.py
  - services/src/ocrrag_services/**
  - services/tests/**
  - apps/api/**
  - apps/web/**
  - docs/contracts/ports@4.md
  - docs/adr/0031-canonical-document-store.md
  - docs/tasks/s1-canonical-document-store.md
depends_on: [s1-store-documents]
status: done
dod:
  - canonical-ir
  - tables-parser
  - store-v4-port
  - conformance
  - fake-store
  - pgvector-store
  - replay-provenance
  - pages-api
  - web-reader
  - docs
  - make-check-green
  - ui-check-green
---

# s1-canonical-document-store: канонический документ вместо чанков

## Цель
Сделать OCR-результат system of record: страницы, блоки и таблицы живут в сторе как
данные, а чанки остаются производным поисковым индексом. Читатель получает документ,
который OCR видел, без склейки перекрытий и разбора HTML на клиенте. Решение - ADR-0031.

## Границы
- `packages/core/`: `TableData`/`TableRow`/`TableCell` в IR, парсер `tables.py`, поля
  `Document.source_name`/`media_type`, `DocumentStat.source_name`/`content_hash`,
  контракт `store@4`, conformance и `FakeStore`.
- `packages/plugin-store-pgvector/`: `store@4`, таблицы `_pages`/`_blocks`/`_tables`/
  `_cells`, запись и чтение в одной транзакции.
- `packages/eval/`: `ReplayOcr` отдаёт IR (`source_name`, `content_hash`), поля датасета
  в контракт не протекают.
- `services`/`apps/api`: `document_pages`, `GET /documents/{id}/pages`,
  `source_name`/`content_hash` в `/documents`.
- `apps/web`: экран документа на страницах и структурированных таблицах, fallback на
  чанки для документов без канонических страниц.
- OCR-движки, чанкер и retrieval не меняются: их вход - прежний `Document`.

## Решения
- **Канонический документ и чанки пишутся одной транзакцией.** Иначе читатель может
  увидеть страницы, которых нет в индексе, или наоборот.
- **Замена чанков без `document` удаляет канонические страницы.** Устаревший текст хуже
  отсутствующего: он выглядит как документ, но им не является.
- **Таблицы парсятся в ядре, один раз.** `parse_tables`/`attach_tables` на stdlib;
  клиент получает ячейки со spans, а не markup.
- **`document()` возвращает `None`, а не пустой `Document`.** Пустая страница - это
  данные; отсутствие канонического текста - нет.
- **`page_count` на проводе.** Без него клиент не отличает «старый документ» от
  «пустое окно» и делает лишний запрос к чанкам.
- **`document_id` не меняется.** `content_hash` несёт хеш полученных байтов, id остаётся
  хешем контейнера, чтобы не ломать eval и существующие ссылки.

## DoD
| DoD | Где |
|---|---|
| `canonical-ir` | `ocrrag_core/types.py`: `TableData`, `Block.tables`, `Document.source_name`/`media_type` |
| `tables-parser` | `ocrrag_core/tables.py`, `tests/test_tables.py`, `pipeline.attach_tables` |
| `store-v4-port` | `ports.PROTOCOL_MAJOR["store"] = 4`, `Store.document`, `replace_document(document=...)` |
| `conformance` | `conformance/store.py`: `seed_document`, round-trip, page range, chunk-only replace |
| `fake-store` | `testing.FakeStore` хранит `_documents`, `document()` |
| `pgvector-store` | `PgVectorStore` + `_pages`/`_blocks`/`_tables`/`_cells`, integration зелёный |
| `replay-provenance` | `ReplayOcr`: `source_name` из имени PDF, `content_hash` из хеша байтов, `attrs` - только метрики парсера |
| `pages-api` | `PipelineService.document_pages`, `GET /documents/{id}/pages`, `page_count` |
| `web-reader` | `DocumentScreen`, `pageBlocks`, таблицы из `tables`, fallback на чанки |
| `docs` | `docs/contracts/ports@4.md`, ADR-0031, этот таск |
| `make-check-green` | `make check` |
| `ui-check-green` | `make ui-check` |
