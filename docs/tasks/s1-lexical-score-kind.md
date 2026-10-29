---
id: s1-lexical-score-kind
owner: session-1
scope:
  - packages/core/**
  - packages/plugin-store-pgvector/**
  - docs/contracts/**
  - docs/adr/0012-lexical-score-kind.md
  - docs/tasks/s1-lexical-score-kind.md
depends_on: [s1-core, s2-store-pgvector]
status: done
dod:
  - lexical-score-kind-added
  - pgvector-reports-lexical
  - conformance-rejects-vector-score
  - make-check-green
---

# s1-lexical-score-kind: лексический скор больше не называется BM25

## Цель
`search_lexical` в `pgvector` ранжирует через `ts_rank_cd` - cover-density ранг без IDF
и без насыщения TF. Помечать такой хит `score_kind="bm25"` значит утверждать в машинно-читаемом
поле то, чего нет: `score_kind` существует именно для того, чтобы несравнимые шкалы нельзя было
перепутать, и `bm25` обещает конкретную формулу.

## Решение (ADR-0012)
- `ScoreKind` получает `lexical`; `bm25` остаётся зарезервированным за реализацией с IDF
  и TF-насыщением.
- `PgVectorStore.search_lexical` отдаёт `lexical`, `Capabilities.extra["score_kinds"]`
  становится `cosine,lexical`.
- Conformance `lexical` требует `lexical` или `bm25` в хитах: плагин, отдавший векторный скор
  через лексический порт, теперь падает на сьюте, а не тихо ломает гибридную фузию.
- `port@1` не поднимается: порт не менялся, литерал расширен аддитивно, `bm25` не удалён,
  `score_kind` не персистится.

## Замечания
- Правка в `packages/plugin-store-pgvector/**` (пакет S2) сделана по прямому запросу владельца
  проекта; поведение не меняется, меняется только метка и README.
- В том же README убран устаревший раздел про `DimMatch` до `setup()`: правило объявлено
  `phase="after_setup"` ещё в `s1-dim-match-after-setup`, то есть текст врал.
- Настоящий BM25 - отдельная задача `s2-lexical-bm25` (pg_search в той же таблице), с гейтом
  «сначала измеренный выигрыш гибрида, потом бэкенд».

## DoD
`make check` зелёный, интеграционные тесты стора на живом pgvector зелёные, отчёты eval не
изменились (ни одна метрика не читает `score_kind`).
