---
id: s2-lexical-bm25
owner: session-2
scope:
  - packages/plugin-store-pgvector/**
  - packages/eval/**
  - configs/experiments/**
  - labs/**
  - docs/adr/**
  - docs/experiments/**
  - docs/tasks/s2-lexical-bm25.md
depends_on: [s2-store-pgvector, s1-lexical-score-kind, s1-golden-set]
status: review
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

## Что сделано

BM25 считается поверх `tsv`, который таблица уже хранит: второго токенизатора нет, анализатор -
тот же `russian`, что у индекса.

- `_LEXICAL_SQL`: IDF `ln(1 + (N - df + 0.5) / (df + 0.5))`, TF-насыщение через `k1`,
  нормализация длиной через `b`; `df` - отдельный запрос по каждому терму, частоты - `ts_stat`
  по тому же `tsv`, `N`/`avgdl` - по namespace.
- Схема: колонка `doc_len integer NOT NULL DEFAULT -1` (сумма `nentry`, то есть вхождения
  лексем, а не число разных лексем). `INSERT` пишет её подзапросом `ts_stat` по тексту чанка.
- Старые строки: `doc_len = -1`, `search_lexical` при первом запросе в namespace пересчитывает
  их одним `UPDATE` из того же `tsv`; дальше проверка `doc_len < 0` - дешёвый промах по индексу.
- Настройки: `bm25_k1 = 1.2`, `bm25_b = 0.75` (дефолты литературы, на golden-set не тюнились).
- Метка: `score_kind="bm25"`, `score_kinds="cosine,bm25"` (пункт 2 ADR-0012 отменён его
  обновлением от 2026-10-30).
- OR-семантика и `quote_literal` из `s1-lexical-or-semantics` сохранены без изменений.

## Почему не отдельный плагин / не ParadeDB

Conformance `lexical` требует паритета с `store`: `count_lexical == count`, удаление документа
чистит оба индекса, фильтры не расходятся. Отдельный процесс (Tantivy, `rank_bm25`) этот паритет
держит только через оркестрацию и вторую транзакцию, то есть вводит класс рассинхронизации,
которого сейчас нет.

`pg_search` (ParadeDB) в той же таблице выглядел следующим шагом, но отклонён по проверенным
фактам: у него нет стеммера для русского (`'заявлений'` не находит `заявление`/`заявления`),
он требует PG18 против нашего pg17, и он держит один токенизатор на таблицу - рядом с `tsv`
появился бы второй анализатор, которого conformance не видит.

`ts_rank_cd` остаётся доступен как `score_kind="lexical"`, но плагин его больше не использует.

## Замер

Отчёт: `docs/experiments/2026-10-30-lexical-bm25.md`, сырые числа рядом в `.json`.
Лаборатория: `labs/lexical_bm25.py` (та же таблица, формула в Python) - нужна, чтобы отделить
эффект формулы от эффекта ingest; `labs/paired_bootstrap.py` - парный бутстрэп.

Коротко (dev, 50 отвечаемых, `k=40`, retrieval-only): лексика `ts_rank_cd` -> BM25 дала nDCG@10
0.5713 -> 0.8739 (+30.3 п.п., CI [+21.1, +39.9]). Через сам плагин те же числа воспроизвелись
до последнего знака: формула в лаборатории и формула в SQL совпали на всех 50 вопросах.
Решение о дефолте - отдельно: планка (hybrid + rerank лучше dense + rerank с CI без нуля) на
наборе с recall@40 = 1.0 недостижима, нужен расширенный набор с ревью человеком.

## DoD

- `bm25-has-idf-and-saturation` - формула в `_LEXICAL_SQL`, тесты `test_idf_*`,
  `test_term_frequency_saturates`, `test_length_normalisation_*`.
- `conformance-lexical-green` - `check_lexical` зелёный, `score_kind` из `{lexical, bm25}`.
- `hybrid-vs-dense-paired-measurement` - отчёт с парным бутстрэпом, retrieval-only и с реранком.
- `make-check-green` - прогон в этом worktree.

## Не входит

- второй лексический плагин и синхронизация двух индексов;
- изменение порта `lexical@1`;
- смена дефолта `retrieve.mode` (это `s1-*`, планка в ADR-0014);
- multilingual-анализатор сверх `russian`.
