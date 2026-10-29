---
id: s1-embed-cache
owner: session-1
scope:
  - packages/eval/**
  - docs/adr/0013-embed-cache.md
  - docs/tasks/s1-embed-cache.md
depends_on: [s1-golden-set]
status: doing
dod:
  - cached-and-plain-run-share-namespace-and-metrics
  - key-separates-space-kind-and-text
  - cli-flag-and-stats-report
  - tests-green
---

# s1-embed-cache: кэш эмбеддингов для честных A/B-прогонов

## Почему

`run_eval` ингестит корпус при каждом запуске, а эмбеддинг subset30 на CPU - это 25-30
минут. Сравнение dense / hybrid / hybrid+rerank на одном наборе вопросов требует трёх
прогонов по одному и тому же тексту. Без кэша:
- сетка конфигураций недоступна по времени;
- повторный прогон после падения - это ещё полчаса;
- разница между конфигурациями тонет в шуме «модель отработала немного иначе».

## Что сделано

- `packages/eval/src/ocrrag_eval/embed_cache.py`:
  - `EmbeddingCache` - декоратор плагина `embedder`: `name`, `dim`, `capabilities`
    делегируются внутреннему плагину, поэтому namespace store не меняется;
  - `cache_scope` - sha256 от плагина, версии протокола, `dim`, конфига стадии
    (включая имя модели) и capabilities;
  - `text_key` - sha256 от `kind` и текста;
  - `EmbeddingCacheStore` - SQLite `(scope, key) -> dim, vector`, `struct`-упаковка;
  - `CachingRegistry` - оборачивает только порт `embedder` на `Registry.create`.
- `runner.py`: параметр `embed_cache`, статистика в `EvalRun.cache`.
- `cli.py`: флаг `--embed-cache PATH`, блок `cache` в отчёте `run`.
- `docs/adr/0013-embed-cache.md`: почему декоратор плагина, а не метод в ядре.

## Проверки

- повторный прогон не вызывает модель ни разу, векторы совпадают;
- `query` и `document` не делят ключ;
- дубли текста внутри батча эмбеддятся один раз;
- строка неверной ширины - промах, не исключение;
- два `scope` не смешиваются;
- eval-прогон с кэшем и без даёт одинаковый `snapshot.namespace` и одинаковые метрики.

## Не входит

- кэш ответов/реранкера;
- общий кэш для CI: там `smoke`-эмбеддер и без кэша работает за секунды;
- инвалидация по mtime файла модели: `scope` строится из конфига, а не из файловой системы.
