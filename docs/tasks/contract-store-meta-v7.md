---
id: contract-store-meta-v7
owner: session-1
scope:
  - packages/core/src/ocrrag_core/ports.py
  - packages/core/src/ocrrag_core/types.py
  - packages/core/src/ocrrag_core/conformance/store.py
  - packages/core/src/ocrrag_core/testing/__init__.py
  - packages/core/tests/
  - packages/plugin-store-pgvector/src/ocrrag_plugin_store_pgvector/store.py
  - packages/plugin-store-pgvector/tests/
  - docs/contracts/ports@7.md
  - docs/adr/0036-store-meta.md
  - docs/tasks/contract-store-meta-v7.md
depends_on: [s1-api-sse]
status: done
dod:
  - port-method
  - docs-ports-7
  - adr
  - conformance-meta
  - pgvector-atomic
  - stats-attrs
---

# contract-store-meta-v7: метаданные документа без пере-OCR

## Зачем

Название задаётся один раз при загрузке (store@6, ADR-0033), а тегов нет вовсе: `attrs` документа
хранится (`store.py:839`) и фильтруется в чанках (`store.py:1118`), но `DocumentStat` его не
отдаёт (`store.py:609-625`). Переименовать скачанное «IMG_2043.pdf» или собрать коллекцию можно
только через переиндексацию.

## Границы

- Входит: `Store.update_document_meta`, `DocumentStat.attrs`, `store@7`, conformance, реализация в
  pgvector, ADR.
- Не входит: `facet_stats()` как метод порта, `table_count`/`low_confidence_blocks` (нет данных),
  удаление тегов отдельным роутом, история изменений.

## Решения

- **Один метод, документ и чанки в одной транзакции.** `StoreFilter(attrs=...)` читает `c.attrs`
  (`store.py:1118`), поэтому тег, записанный только в боковую таблицу документов, отфильтрует
  корпус и не отфильтрует поиск. Это и есть причина бампа: альтернатива - `JOIN` в каждом
  `query`, что дороже и меняет горячий путь.
- **Схема не мигрирует.** `attrs jsonb` уже есть у документов и чанков; `ALTER TABLE` не нужен.
  В `document_stats` добавляется одно поле в `SELECT`.
- **Бампится только `store`.** `PROTOCOL_MAJOR["store"] = 7`: новый метод протокола ломает
  `runtime_checkable`-проверку, поэтому плагин без реализации обязан падать до `setup()`, а не
  молча не иметь метода.
- **`None` вместо исключения для неизвестного документа**, как у `chunks`/`document`: устаревшая
  ссылка - ситуация интерфейса, а не сбой сервера.
- **Титул меняется с `title_source="uploader"`**, `heading` от OCR сохраняется для будущего
  индекса заголовков (ADR-0033).

## DoD

| DoD | Где |
|---|---|
| `port-method` | `Store.update_document_meta(ns, document_id, *, title=None, attrs=None)` |
| `docs-ports-7` | `docs/contracts/ports@7.md`, `PROTOCOL_MAJOR["store"] = 7` |
| `adr` | `docs/adr/0036-store-meta.md`: альтернатива с `JOIN`, стоимость транзакции |
| `conformance-meta` | `conformance/store.py`: титул, тег, фильтр чанков по тегу, неизвестный id → `None` |
| `pgvector-atomic` | один `UPDATE` документов + один чанков в транзакции, integration-тест |
| `stats-attrs` | `DocumentStat.attrs`, `document_stats` отдаёт их |
