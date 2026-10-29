# ocrrag-plugin-store-pgvector

`Store` + `LexicalIndex` на Postgres 17 + [pgvector](https://github.com/pgvector/pgvector).
Один класс (`PgVectorStore`) реализует оба порта: вектора, текст чанка и `tsvector`
лежат в одной строке, поэтому `upsert`/`replace_document` обновляют всё атомарно
(ADR-0002, ADR-0003).

```
"ocrrag.store"   = pgvector -> ocrrag_plugin_store_pgvector.store:PgVectorStore
"ocrrag.lexical" = pgvector -> ocrrag_plugin_store_pgvector.store:PgVectorStore
```

## Конфиг

| поле | дефолт | смысл |
|---|---|---|
| `dsn` | `postgresql://ocrrag:ocrrag@127.0.0.1:55432/ocrrag` | строка подключения (локальный compose) |
| `dim` | — (**обязателен**) | размерность эмбеддингов = ширина колонки `vector(N)` |
| `pool_size` | `5` | размер пула `psycopg_pool` |
| `hnsw_ef_search` | `40` | `hnsw.ef_search` для ANN-поиска (per-transaction) |
| `table` | `chunks` | имя таблицы (namespace-специфичное) |

## Локальный Postgres

```bash
docker compose -f packages/plugin-store-pgvector/docker-compose.yml up -d --wait
docker compose -f packages/plugin-store-pgvector/docker-compose.yml down -v   # снести данные
```

Порт `55432`, пользователь/пароль/база `ocrrag` — только для локальной разработки.

## Integration-тесты

```bash
docker compose -f packages/plugin-store-pgvector/docker-compose.yml up -d --wait
uv run pytest -q -m integration packages/plugin-store-pgvector
docker compose -f packages/plugin-store-pgvector/docker-compose.yml down -v
```

Без поднятого Postgres тесты **скипаются**, а не падают (`StoreUnavailable` -> `pytest.skip`).
Гоняются штатные сьюты ядра: `check_store(store)` и `check_lexical(store)`, плюс отдельно
атомарность `replace_document` (искусственная ошибка в середине вставки), идемпотентный
`upsert`, фильтры, `k=0`, `count`/`count_lexical`.

## Схема

`setup()` выполняет идемпотентный DDL (alembic не используется):

- `CREATE EXTENSION IF NOT EXISTS vector`;
- таблица `chunks(ns, chunk_id, document_id, text, page_from, page_to, order_idx,
  block_ids text[], attrs jsonb, embedding vector(N), tsv tsvector)`,
  `PRIMARY KEY (ns, chunk_id)`;
- `GIN(tsv)` для лексики, `HNSW(embedding vector_cosine_ops)` для dense.

`dim` из настроек сверяется с фактической шириной колонки: несовпадение -> `StoreUnavailable`
с внятным текстом, а не тихая ошибка (pgvector молча игнорирует `CREATE TABLE IF NOT EXISTS`
с другой размерностью). Смена модели эмбеддингов = новый namespace + своя таблица + переиндексация.

`replace_document` — одна транзакция (`psycopg_pool` оборачивает `pool.connection()` в
транзакцию): `DELETE ... WHERE ns, document_id` + `INSERT ... ON CONFLICT DO UPDATE`.
Обрыв в середине откатывает всё, документ остаётся в прежнем виде. `items=[]` = удаление.

## Лексика: честно про BM25

`search_lexical` использует `to_tsvector('russian', ...)` + `plainto_tsquery('russian', ...)`
и `ts_rank_cd`. **Это не BM25**: у Postgres нет IDF по корпусу и нет насыщения term frequency,
`ts_rank_cd` — cover-density ранг. `score_kind="bm25"` здесь означает «лексический score,
несравнимый с cosine», а не конкретную формулу: фузия всё равно идёт через RRF
(`retrieval.mode=hybrid`), который score-шкалы не сравнивает. Нужен настоящий BM25 —
отдельный `LexicalIndex` (ParadeDB/Tantivy) за тем же портом, тогда синхронизацию двух
индексов на ingest держит оркестратор.

## Известное ограничение (вне scope пакета)

`rules.DimMatch` в ядре срабатывает **до** `setup()`, а `dim` приходит только из настроек,
т.е. `store.dim == 0` на момент проверки -> `CapabilityMismatch` при сборке полного пайплайна.
Правка — в `core` (правила после `setup` либо фабрика с конфигом); плагин это обойти не может.
