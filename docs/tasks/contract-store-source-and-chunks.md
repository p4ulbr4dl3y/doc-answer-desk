---
id: contract-store-source-and-chunks
owner: session-1
scope:
  - packages/core/**
  - packages/plugin-store-pgvector/**
  - services/**
  - apps/api/**
  - tests/e2e/**
  - docs/contracts/ports@3.md
  - docs/adr/0029-store-source-and-chunks.md
  - docs/tasks/contract-store-source-and-chunks.md
depends_on: [s1-store-documents, s1-api-ui-surface]
status: done
dod:
  - adr-store-v3
  - ports-v3-doc
  - documentstat-source
  - store-chunk-read
  - conformance-store-v3
  - pgvector-implementation
  - wire-endpoints
  - ui-gap-closed
---

# contract-store-source-and-chunks: имя документа и чтение цитаты

## Зачем
UI-инспектору (ADR-0028) не хватало двух вещей, и обе упирались в контракт `Store`:

1. **Читаемое имя документа.** `DocumentStat` нёс только `document_id` (хеш), `chunks`,
   `page_from`, `page_to`. Список корпуса был списком хешей, а пользователь ищет по
   имени файла. `Document.source` в ядре есть, но стор его не сохранял, а `Hit.source` -
   это имя движка (`"pgvector"`), не документа.
2. **Чтение цитаты.** `Citation` несёт `snippet`, `/search` - полный текст чанка, но
   «клик по цитате → исходная страница» требует чтения по `document_id` и диапазону
   страниц: `Store` умел только `query`/`document_stats`/`count`.

## Что сделано (store@3)
- `DocumentStat.source: str = ""` - uri, который коннектор дал документу. Пустая строка
  для записей, проиндексированных до v3, и для сторов, которые source не хранят.
- `DocumentChunks(document_id, source, chunks)` - окно одного документа.
- `Store.replace_document(..., *, source: str = "")` - ingest передаёт `doc.source`;
  пустой `items` удаляет документ вместе с источником.
- `Store.chunks(ns, document_id, *, page_from=None, page_to=None)` - чанки в порядке
  `Chunk.order`; отбор по **пересечению** страничных span'ов, а не по равенству.
  Неизвестный документ - пустое окно, не ошибка.
- `Pipeline.document_chunks` - тонкая обёртка под `_stage`, чтобы каждое чтение шло
  через бюджеты и трейсинг, как `document_stats`.
- `PgVectorStore`: `store@3`, боковая таблица `<table>_documents` с PK
  `(ns, document_id)`, `LEFT JOIN` в `document_stats`, чтение окна двумя запросами
  (источник нужен даже когда окно пустое).
- `services`: `DocumentInfo.source`, `DocumentChunk`/`DocumentChunks`,
  `PipelineService.document_chunks` под scope `search`, `MAX_READ_CHUNKS = 100` с
  отказом (не обрезкой) для слишком широкого окна.
- `apps/api`: `source` в `GET /documents`,
  `GET /documents/{document_id}/chunks?page_from=&page_to=`.
- `FakeStore` и conformance: `store@3`, источник, окно, удаление.

## Решения
- **Окно, не точечное чтение.** Цитата несёт документ и страницы, а инспектору нужна
  страница целиком, включая чанки, начавшиеся раньше. `Store.read(refs)` отвергнут:
  он отвечает на «дай эти чанки», а не на «что на этой странице». ADR-0029.
- **Источник - метаданные документа.** В pgvector он лежит в `<table>_documents`, а не в
  каждой строке: переименование не должно переписывать документ, а `document_stats` -
  угадывать по произвольной строке.
- **Пустое окно вместо `404`.** Устаревшая цитата - нормальная ситуация интерфейса;
  `404` заставлял бы клиент обрабатывать «нормальную» ошибку в каждом месте.
- **Лимит окна - отказ.** `MAX_READ_CHUNKS` защищает от выгрузки документа целиком, но
  молчаливая обрезка выглядела бы как полный ответ. Ошибка называет лимит и подсказывает
  сузить страницы.
- **Major bump.** Порт изменился (метод + keyword-параметр): `store@2`-плагин обязан
  падать на `ProtocolMismatch` до `setup()`. Правило репозитория: контракт = код +
  fixture + conformance + `docs/contracts/ports@N.md` + ADR.
- **Не входит:** изображения страниц (IR в OCR-кэше, ADR-0008), фильтр по `source`,
  удаление документа через HTTP.

## DoD
| DoD | Где |
|---|---|
| `adr-store-v3` | `docs/adr/0029-store-source-and-chunks.md` |
| `ports-v3-doc` | `docs/contracts/ports@3.md`, `PROTOCOL_MAJOR["store"] = 3` |
| `documentstat-source` | `DocumentStat.source`, `Pipeline.ingest` → `replace_document(source=...)`, `DocumentInfo.source` |
| `store-chunk-read` | `Store.chunks`, `DocumentChunks`, `Pipeline.document_chunks`, `FakeStore.chunks` |
| `conformance-store-v3` | `conformance/store.py`: источник, порядок окна, пересечение span'ов, пустой документ, удаление источника |
| `pgvector-implementation` | `<table>_documents`, `store@3`, integration-тесты зелёные против docker Postgres |
| `wire-endpoints` | `GET /documents/{document_id}/chunks`, `source` в `/documents`, `ChunksResponse`, `test_chunks_expose_the_text_behind_a_citation` |
| `ui-gap-closed` | e2e: цитата → `GET /documents/{id}/chunks` отдаёт её текст и имя документа |
