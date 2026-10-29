# ADR-0003: hybrid retrieval = store lexical index + core RRF

Статус: accepted (2026-04-27)

## Контекст

BM25 нужен для запросов с аббревиатурами, номерами, точными формулировками, где dense-поиск
слабее. Неясно, делать ли BM25 отдельным сервисом, портом или частью store.

## Решение

1. **BM25 — это `LexicalIndex` порт, реализуемый тем же объектом, что и `Store`**
   (`pgvector` + `tsvector` / `sqlite-vec` + FTS5). Один `upsert` обновляет вектора, текст и
   лексический индекс в одной транзакции -> нет dual-write.
2. **Фузия — ядро** (`fusion.reciprocal_rank_fusion`), RRF: `score += w / (k + rank)`.
   Score-шкалы BM25 и cosine несравнимы, RRF этого не требует.
3. Внешний BM25 (Tantivy, ParadeDB, Elastic) допустим за тем же портом, но только когда
   доказана необходимость: синхронизация двух индексов при ingest ложится на пайплайн.
4. `RetrieveOptions.mode = dense | hybrid`, `rrf_k = 60`. Если `mode=hybrid`, а store не
   реализует `LexicalIndex` -> `CapabilityMismatch` на сборке пайплайна, не в рантайме.
5. Анализатор — ответственность плагина (для русского нужен snowball/russian config).
   `capabilities.extra["analyzer"]` описывает его для отчётов.

## Следствия

- Conformance `check_lexical` проверяет паритет: `count_lexical == count`, порядок по score desc,
  фильтры, очистку при `delete_document`.
- Фильтры ограничены `document_ids` + плоские `attrs`: иначе семантика FTS/tsvector разъедется.
- Пороги eval фиксируют, что hybrid не хуже dense: падение recall@10 > 2 п.п. -> красный CI.
