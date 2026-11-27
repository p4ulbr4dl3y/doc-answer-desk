---
id: s2-bm25-golden-v1
owner: session-2
scope:
  - packages/plugin-store-pgvector/**
  - packages/eval/**
  - configs/experiments/**
  - labs/**
  - data/golden/**
  - docs/adr/**
  - docs/experiments/**
  - docs/tasks/**
depends_on: [s2-lexical-bm25, s1-golden-set-v1, s1-lexical-score-kind]
status: done
dod:
  - bm25-lifted-onto-main
  - golden-v1-lifted-onto-main
  - candidate-set-measured-on-v1
  - rerank-delta-measured-on-divergent-candidates
  - make-check-green
  - docs-check-green
---

# s2-bm25-golden-v1: BM25 и golden-set v1 на `main`, замер candidate-set

## Зачем

BM25 и v1 жили на ветках, отставших от `main` на 48 коммитов. На v0 лексическая ветка не
могла изменить исход: `recall@40` у dense был 1.0, то есть все gold-чанки уже лежали в
кандидатах, и реранк переставлял один и тот же набор. У v1 `recall@40` меньше единицы, и
4 из 7 `hard`-строк находятся BM25 вне dense top-40. Это первый набор, на котором первая
ступень вообще может что-то изменить.

## Scope

1. Перенести BM25 с `feat/s2-lexical-bm25` на актуальный `main`: `store.py`, `settings.py`,
   тесты, лабораторию, ADR (перенумерован в 0018 - в `main` 0015 занят транспортом LLM).
2. Перенести golden-set v1 с `feat/s1-golden-set-v1` без правок содержимого: файл набора,
   sidecar, `labs/golden_*.py`, отчёт, задачу.
3. Измерить на v1 (dev + heldout, `k=40`, pre-rerank): dense / bm25 / fused - `recall@40`,
   `nDCG@10`, `mrr@10`, парный бутстрэп.
4. Отдельно: сколько `hard`-строк находит BM25, сколько из найденных dense теряет BM25.
5. Реранк только там, где наборы кандидатов различаются; проверить, переживает ли выигрыш
   candidate-set реранк.

## DoD

- `bm25-lifted-onto-main` - `store.py` совпадает с веткой BM25 по смыслу, OR-семантика и
  `score_kind` из `main` не потеряны, `test_lexical.py` зелёный.
- `golden-v1-lifted-onto-main` - `sha256` файла набора и sidecar совпадают с веткой v1;
  `golden_verify.py` даёт 0 проблем.
- `candidate-set-measured-on-v1` - отчёт `docs/experiments/2026-10-30-bm25-v1.md` + `.json`
  с парным бутстрэпом (10 000 перевыборок, seed `20261029`, единица - вопрос).
- `rerank-delta-measured-on-divergent-candidates` - замер на строках, где наборы разные,
  с явным ответом: меняет ли реранк вывод о первой ступени.
- `make-check-green`, `docs-check-green` - прогон в этом worktree.

## Что сделано

- BM25 перенесён с `feat/s2-lexical-bm25` тремя коммитами (`store.py`, настройки `bm25_k1` /
  `bm25_b`, тесты, лаборатория); конфликт README разрешён в пользу BM25-версии, где OR-текст
  из `main` уже учтён. ADR перенумерован в **0019** (0018 в `main` - HTTP API).
- v1 перенесён без правок содержимого (sha256 файла и sidecar совпадают с веткой), плюс
  скрипты `labs/golden_*.py`, отчёт и задача.
- Найден и исправлен дефект v1: sidecar `bm25_rank` снимался на `ts_rank_cd`, а не на BM25
  (ветка v1 не содержала BM25). Ключ переименован в `lexical_rank`, в v1-отчёте и README
  добавлено, что это снимок старой лексической ветки.
- Замер на v1 (`2026-10-30-bm25-v1.md`):
  - pre-rerank, dev: bm25 nDCG@10 0.8392 против 0.7525 у dense (+8.7 п.п., CI [+3.0, +14.5]);
    fused `recall@40` 0.9940 против 0.9623 (+3.2 п.п., CI [+0.8, +6.4], 5/0/121);
  - `ts_rank_cd` → bm25 на том же ingest: +26.8 п.п. nDCG@10 (dev), +28.0 (heldout);
  - hard-срез: BM25 находит 6 из 7 строк против 4 у `ts_rank_cd`;
  - реранк (dev): fused+rerank 0.9040 nDCG@10 против 0.8772 у dense+rerank (+2.7 п.п.,
    CI [+0.3, +5.8], 4/1/121) - планка ADR-0014 формально взята;
  - **дефолт не меняется**: v1 без человеческого ревью, а на heldout `recall@40` у dense и
    fused не различается. Поправка записана в ADR-0014.

## Не входит

- человеческое ревью v1 (отдельная работа; до него v1 не идёт в CI-гейт);
- смена дефолта `retrieve.mode` без планки ADR-0014;
- тюнинг `k1`/`b` на golden-set;
- повторная контекстуализация (на `main` уже измерена, ADR-0016).
