---
id: s1-rerank-cache
owner: session-1
scope:
  - packages/eval/**
  - docs/adr/0067-rerank-score-cache.md
  - docs/tasks/s1-rerank-cache.md
depends_on: [s1-embed-cache, s1-rerank-llamacpp]
status: doing
dod:
  - cached-and-plain-run-share-namespace-and-scores
  - key-separates-query-and-model
  - duplicate-texts-scored-once
  - cli-flag-and-stats-report
  - tests-green
---

# s1-rerank-cache: кэш скоров реранкера для повторных прогонов

## Почему

Реранк — самая дорогая стадия retrieval: 40 чанков это ~37k токенов и 8–20 s на запрос
(`docs/experiments/2026-11-02-plain-sft-dataset.md`). Одна и та же пара `(query, chunk)`
считается заново в трёх случаях:

- A/B dense / hybrid / fused гоняет один пул кандидатов через один и тот же реранкер
  (`2026-10-30-lexical-bm25.md`: три конфигурации дали 0/0/50 по каждому вопросу);
- второй проход агента видит пересекающийся пул;
- повторный вопрос и повторный eval-прогон после падения.

Скор кросс-энкодера детерминирован при фиксированных весах и флагах сервера, поэтому его
можно кэшировать точно, не меняя ранжирование.

## Что сделать

- `packages/eval/src/ocrrag_eval/rerank_cache.py`:
  - `RerankCache` — декоратор плагина `reranker`: `name`, `protocol_version`,
    `settings_model`, `capabilities` делегируются внутреннему плагину, меняется только
    `rerank`, поэтому namespace и пайплайн кэш не видят;
  - `pair_key` — sha256 от `query` и текста чанка: скор зависит от пары, не от документа;
  - `RerankCacheStore` — SQLite `(scope, key) -> score, score_kind`;
  - порядок восстанавливается локально тем же tie-break, что у плагина: равные скоры
    сохраняют порядок входа;
  - дубли текста внутри запроса скорится один раз.
- `CachingRegistry` учится оборачивать и `reranker`, не только `embedder`; пути кэшей
  независимы.
- `runner.py`: параметр `rerank_cache`, статистика в `EvalRun.rerank_cache`.
- `cli.py`: флаг `--rerank-cache PATH`, блок `rerank_cache` в отчёте `run`.
- `docs/adr/0067-rerank-score-cache.md`: почему декоратор в eval, а не кэш в плагине/ядре.
- В smoke-режиме регистрируется `FakeReranker`, чтобы eval-тест мог собрать спеку с
  реранкером без модели.

## Проверки

- повторный прогон не вызывает модель ни разу, скоры совпадают;
- `query` входит в ключ: тот же чанк с другим вопросом — промах;
- дубли текста внутри запроса скорятся один раз;
- повреждённая строка (NaN, пустой `score_kind`) — промах, не исключение;
- два `scope` (разные `model`/`base_url`) не смешиваются;
- `source` и `score_kind` переживают кэш, `top_n` режет уже отсортированный список;
- eval-прогон с кэшем и без даёт одинаковый `snapshot.namespace` и одинаковые скоры.

## Не входит

- кэш в продакшен-сервисе: там другой профиль повторов и нужна инвалидация по весам;
- кэш целого ранжированного списка: пул меняется между проходами;
- инвалидация по хэшу GGUF: `scope` строится из конфига, как у ADR-0013.
