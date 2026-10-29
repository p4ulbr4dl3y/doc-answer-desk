---
id: s2-lexical-bm25
owner: session-2
scope:
  - packages/plugin-store-pgvector/**
  - packages/eval/**
  - configs/experiments/**
  - docs/adr/**
  - docs/tasks/s2-lexical-bm25.md
depends_on: [s2-store-pgvector, s1-lexical-score-kind, s1-golden-set]
status: planned
dod:
  - bm25-has-idf-and-saturation
  - conformance-lexical-green
  - hybrid-vs-dense-paired-measurement
  - make-check-green
---

# s2-lexical-bm25: настоящий BM25 в той же таблице

## Цель
Лексическая ветка гибрида должна иметь IDF по корпусу и насыщение term frequency, иначе
сравнение hybrid против dense измеряет не «BM25 + вектор», а «cover-density + вектор».

## Почему не отдельный плагин

Conformance `lexical` требует паритета с `store`: `count_lexical == count`, удаление документа
чистит оба индекса, фильтры не расходятся. Отдельный процесс (Tantivy, `rank_bm25`) этот паритет
держит только через оркестрацию и вторую транзакцию, то есть вводит класс рассинхронизации,
которого сейчас нет. Реалистичный путь - расширение `pg_search` (ParadeDB) в той же таблице:
`CREATE INDEX ... USING bm25 (chunk_id, text)` рядом с `tsv`/HNSW, обновление в том же `INSERT`.

## План
1. Образ: `paradedb/paradedb` (pg_search + pgvector) вместо `pgvector/pgvector` в
   `docker-compose.yml`; проверить, что `CREATE EXTENSION vector` и `pg_search` живут вместе.
2. Схема: BM25-индекс по `chunk_id, text` с `key_field='chunk_id'`, `ns`/`document_id`
   как фильтруемые колонки; `search_lexical` через `paradedb.search_with_query` и
   `score_bm25`; `score_kind="bm25"` (ADR-0012 уже оставил для этого значение).
3. Анализатор: язык из настроек (`russian`/`english`/`simple`), а не хардкод - это заодно
   снимает ограничение для англоязычных документов.
4. Мотивация, а не галочка: сначала замер на `s1-golden-set` (dense против hybrid с текущим
   `ts_rank_cd`), затем тот же замер после BM25. Бэкенд оправдан, только если прирост
   nDCG@10/citation precision больше доверительного интервала парного бутстрэпа.
5. Если выигрыша нет - оставить `ts_rank_cd` и записать это в ADR как решение о цене,
   а не о качестве. Тогда задача закрывается отказом от реализации.

## Не входит
- второй лексический плагин и синхронизация двух индексов;
- изменение порта `lexical@1`;
- multilingual-анализатор сверх ru/en/simple.
