# ADR-0069: точечные чтения документа и по источнику

- Статус: accepted
- Дата: 2026-11-05
- Касается: `store@9`, `packages/plugin-store-pgvector`, `services`

## Контекст

После ADR-0068 `document_stats()` дешёвый, но всё ещё возвращает весь корпус.
Два вызывающих места нуждаются в одной строке:

- `page_image`/`document_raw`/`page_text` через `_source_bytes` → `_document_stat`:
  на каждый скан страницы шёл полный список и линейный поиск (PERF-02).
- ingest через `_previous_meta(source)` и `_retire_superseded(source)`:
  два полных агрегата на документ, O(N²) на корпусе (PERF-03).

Изобретать метод вне порта запрещено конвенцией.

## Решение

Добавить в `Store` (store@9):

- `document_stat(ns, document_id) -> DocumentStat | None` — один indexed read.
- `documents_by_source(ns, source) -> tuple[DocumentStat, ...]` — indexed read по source.

Оба возвращают те же `DocumentStat`, что и `document_stats`, поэтому конформанс
переиспользует существующие проверки. Реализация в pgvector читает `documents`
по индексу; FakeStore делегирует к `document_stats` с фильтром.

Services переведены на новые методы: `_document_stat` и `_retire_superseded`/`_previous_meta`.

## Последствия

- `page_image` перестаёт зависеть от числа документов в namespace.
- Ingest перестаёт быть O(N²) по числу документов.
- `sources()` по-прежнему использует полный `document_stats` — это список
  всего корпуса, оправданный на странице ingest'а.
