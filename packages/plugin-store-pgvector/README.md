# ocrrag-plugin-store-pgvector

`Store` + `LexicalIndex` на Postgres 17 + [pgvector](https://github.com/pgvector/pgvector).
Один класс (`PgVectorStore`) реализует оба порта: вектора, текст чанка и `tsvector`
лежат в одной строке, поэтому `upsert`/`replace_document` обновляют всё атомарно
(ADR-0002, ADR-0003).

`LexicalIndex` - возможность store, а не отдельная стадия: ядро не умеет держать
второй индекс в синхроне, поэтому `ocrrag.lexical` entry point не объявляется.
Гибридный режим берёт лексическую ветку у того же объекта, что и плотную.

```
"ocrrag.store" = pgvector -> ocrrag_plugin_store_pgvector.store:PgVectorStore
```

## Конфиг

| поле | дефолт | смысл |
|---|---|---|
| `dsn` | `postgresql://ocrrag:ocrrag@127.0.0.1:55432/ocrrag` | строка подключения (локальный compose) |
| `dim` | — (**обязателен**) | размерность эмбеддингов = ширина колонки `vector(N)` |
| `pool_size` | `5` | размер пула `psycopg_pool` |
| `hnsw_ef_search` | `40` | `hnsw.ef_search` для ANN-поиска (per-transaction) |
| `table` | `chunks` | имя таблицы (namespace-специфичное) |
| `bm25_k1` | `1.2` | насыщение term frequency в BM25 (ADR-0019) |
| `bm25_b` | `0.75` | нормализация длиной документа в BM25 (ADR-0019) |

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

`search_lexical` использует `to_tsvector('russian', ...)` + `ts_rank_cd`. Запрос собирается из
лексем вопроса, которые уже выдал анализатор, и склеивается через `|`: термины вопроса -
альтернативы, а не требования (`plainto_tsquery` ставил `&` и находил почти ничего, см.
`docs/experiments/2026-10-30-golden-retrieval.md`). Лексемы оборачиваются `quote_literal`,
иначе `to_tsquery` разбирает строку заново и превращает `369,9520` во фразу. Запрос из одних
стоп-слов даёт `NULL`-tsquery и ноль строк, а не ошибку.

**Это не BM25**: у Postgres нет IDF по корпусу и нет насыщения term frequency,
`ts_rank_cd` - cover-density ранг. Поэтому хиты помечаются `score_kind="lexical"`, а не
`"bm25"`: «лексический score, несравнимый с cosine». Фузия всё равно идёт через RRF
(`retrieval.mode=hybrid`), который score-шкалы не сравнивает, так что на ранжирование это
не влияет; влияет на отчёты - метка больше не выдаёт cover-density за BM25.

`"bm25"` зарезервирован за реализацией, у которой есть IDF по корпусу и насыщение TF.
Настоящий BM25 в этой архитектуре - это `pg_search` (ParadeDB) в той же таблице и той же
транзакции, а не отдельный плагин: conformance `lexical` требует паритета с `store`
(`count_lexical == count`, удаление документа чистит оба индекса), а отдельный процесс
BM25 этот паритет не держит без оркестрации. Задача: `docs/tasks/s2-lexical-bm25.md`.

## Порядок правил и `dim`

`dim` приходит только из настроек, то есть после `setup()`. Правило `rules.DimMatch` объявлено
с `phase="after_setup"` (`packages/core/src/ocrrag_core/rules.py`), поэтому расхождение
embedder/store ловится при сборке пайплайна, а не до конфигурации плагинов.
