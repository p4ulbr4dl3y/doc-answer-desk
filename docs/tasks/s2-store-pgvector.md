---
id: s2-store-pgvector
owner: session-2
scope:
  - packages/plugin-store-pgvector/**
depends_on: [s1-core]
status: doing
dod:
  - conformance-store
  - conformance-lexical
  - replace-document-atomicity
  - make-check-green
---

# s2-store-pgvector: Postgres + pgvector backend

## Цель
Первый реальный бэкенд `Store` + `LexicalIndex` (ADR-0002, ADR-0003): вектора, метаданные чанков
и `tsvector` в одной таблице и одной транзакции, без ORM и dual-write.

## Scope
- `packages/plugin-store-pgvector/**` — код, тесты, `docker-compose.yml`, README.

## Сделано
- `PgVectorStore` реализует оба порта (`ocrrag.store`, `ocrrag.lexical` — один класс).
- Идемпотентный DDL в `setup()`: `CREATE EXTENSION IF NOT EXISTS vector`, таблица `chunks`,
  `GIN(tsv)`, `HNSW(embedding vector_cosine_ops)`; сверка `dim` с фактической шириной колонки.
- `replace_document` — одна транзакция; `upsert` идемпотентен по `(ns, chunk_id)`.
- `query` -> cosine (`score_kind="cosine"`), `search_lexical` -> `to_tsvector('russian')` +
  `ts_rank_cd` (`score_kind="bm25"`, честная оговорка в README: это не BM25).
- Тесты: `@pytest.mark.integration`, skip без Postgres, conformance-сьюты ядра + атомарность
  `replace_document` через инъекцию ошибки в середине вставки.

## Не входит
Партиционирование по ns, RLS, внешние BM25 (ParadeDB/Tantivy), alembic-миграции,
правка core-правила `DimMatch` (срабатывает до `setup()` — отдельный таск S1).
