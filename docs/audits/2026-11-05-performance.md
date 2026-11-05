# Аудит производительности ocrrag

- Дата: 2026-11-05
- Область: backend (core, services, plugins, API), ingest/jobs, sessions, web.
- Метод: статический анализ + синтетические SQL-замеры и микробенчмарки Python.
- Ограничение: реальных данных нет; числа ниже — нижняя оценка. Синтетические
  таблицы уже настоящих, а диск в контейнере быстрый.

## Резюме

Четыре места дают почти всю деградацию на объёме:

1. `document_stats()` — полный `GROUP BY` по всем чанкам namespace на каждый
   запрос одной сущности. 215 мс на 200k чанков, 367 мс на 500k, против
   0.16 мс на выборку одного документа (~1400-2400x).
2. Просмотр скана умножает это на число страниц: каждый `page_image` идёт через
   `_source_bytes → _document_stat → document_stats()` до проверки кэша.
   168 страниц = ~36 с при 5k документов.
3. Ingest корпуса — O(N^2) по `document_stats`: два полных агрегата на
   документ. 10k документов — ~1-1.5 часа только на статистику.
4. Журнал job переписывается целиком на каждый шаг: 1000 units → 423 KiB на
   запись, 2 записи на unit → ~590 MiB и ~9 с накладных расходов; `_dump`
   блокирует event loop.

Плюс два P1: лексический поиск делает два полных скана и N+1 `ts_stat`,
а `/sessions` читает и парсит всю историю всех сессий (1000 сессий × 200
событий = 1.5 с и 109 MiB чтения на один запрос).

## Находки

| ID | Sev | Область | Где | Эффект | Направление |
|---|---|---|---|---|---|
| PERF-01 | P0 | store | `plugin-store-pgvector/.../documents.py:216` | 215 мс/200k чанков, 367 мс/500k | Денормализовать счётчики в `documents` (ADR-0068) |
| PERF-02 | P0 | services | `use_cases/documents.py:254-269`, `pages.py:419` | 168 стр. → ~36 с при 5k docs | Предложенный `store@9`: `document_stat(ns, id)` |
| PERF-03 | P0 | ingest | `use_cases/ingest.py:172,182,206,238` | O(N^2), часы на 10k | Предложенный `store@9`: `documents_by_source` |
| PERF-04 | P1 | API jobs | `apps/api/.../jobs.py:466-490,566-587` | 423 KiB/запись, ~590 MiB на job | Append-only журнал + компакция |
| PERF-05 | P1 | lexical | `plugin-store-pgvector/.../lexical.py:46-79` | 133 мс avg(doc_len); 688 мс/5k строк N+1 | Кэш corpus stats, ограничить matched, отказ от ts_stat |
| PERF-06 | P1 | sessions | `session-jsonl/.../log.py:330-382` | 1.48 с, 109 MiB на /sessions | Сайдкар-индекс заголовков |
| PERF-07 | P2 | retrieval | `core/.../pipeline_retrieval.py:162-170` | +30-150 мс на запрос | `asyncio.gather` |
| PERF-08 | P2 | plugins | `embed-llamacpp/.../embedder.py:88-94`, `rerank-llamacpp/.../reranker.py:92-102` | 19 HTTP-вызовов на пул | Параллельные батчи |
| PERF-09 | P2 | web | `api/queries/pages.ts:9-15`, `DocumentScreen.tsx:65`, `ReadingList.tsx:56` | Весь документ без окна | Окно + виртуализация |
| PERF-10 | P2 | web | `api/queries/documents.ts:108-133` | 200 документов ради имён | Пакетный endpoint имён |
| PERF-11 | P2 | storage | `lib-storage/.../uploads.py:265-268,331-352` | O(index) на каждую страницу | Инкрементальный счётчик |
| PERF-12 | P2 | services | `use_cases/retrieval.py:85-112` | Весь документ в память | Окно в SQL |
| PERF-13 | P3 | auth | `apps/api/.../auth.py:142`, `keys.py:230` | Линейный перебор ключей | Не критично |
| PERF-14 | P3 | ingest | `services/documents.py:86-96` | Файл целиком в память | Потоковый хэш |

## Что сделано по результатам

- ADR-0068: счётчики чанков в `documents`, `document_stats` читает их индексом;
  миграция с бэкфиллом; `update_document_meta` и `document_by_hash` тоже
  перешли на точечные чтения.
- Двойной парсинг строк сессий убран (`session-jsonl/.../log.py`).
- Замеры оформлены как `docs/bench`-заметки в этом файле.

## Что в порядке

- Маршруты веб-приложения ленивые, начальный JS 82 KiB gzip.
- Индексы: `(ns, document_id)`, `(ns, content_hash)`, GIN по `tsv`, HNSW по
  эмбеддингам.
- Кэш страниц адресуется content hash.
- Rerank-скоры уже кэшируются (ADR-0067).
- Keyset-пагинация в API корректная.

## Регрессионные гейты (предложение)

- `document_stats` на 10k документов / 400k чанков — бюджет 50 мс.
- `page_image` на кэш-хите: число SQL-запросов не растёт с числом страниц.
- Ingest 1000 документов: число вызовов `document_stats` — константа, не O(N).
- Журнал: байты за job из 1000 units — O(units), не O(units^2).
- `list_sessions` на 1000x200 — бюджет 100 мс.

## Ссылки

- ADR-0068: `docs/adr/0068-document-stats-counters.md`
- Предложенный контракт: `docs/tasks/contract-store-document-stat.md`
- Задача: `docs/tasks/perf-document-stats.md`
