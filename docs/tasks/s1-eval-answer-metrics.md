---
id: s1-eval-answer-metrics
owner: session-1
scope:
  - packages/eval/**
  - docs/tasks/s1-eval-answer-metrics.md
depends_on: [s1-eval-harness, s1-agent-loop-hardening]
status: planned
dod:
  - answer-record-schema
  - answer-metrics
  - refusal-and-citation-semantics
  - retrieval-baseline-untouched
  - live-run-recorded
  - make-check-green
---

# s1-eval-answer-metrics: метрики ответа поверх готового харнесса

## Цель
Измерять не только то, что нашлось, но и то, что ответчик сделал с найденным:
цитаты, отказ и текст. Сейчас `s1-eval-harness` считает только retrieval
(`recall@10`, `recall@40`, `doc_recall@10`, `mrr@10`, `ndcg@10`), потому что
`Prediction` несёт лишь `chunk_ids`/`document_ids`.

## Контекст
Живой прогон агента (`deepseek-v4.1-flash`, 2026-10-29) на вопросе без ответа в корпусе
вернул отказ и прицепил `[d:4]` - цитату из увиденного, но не подтверждающую тезис.
Ни одна метрика харнесса этого не видит. Сам `s1-eval-harness` оставил answer-метрики
за рамками: «нужен ответчик».

Ответчик уже есть (`plugin-answerer-agent`), поэтому слой можно добавлять.

## Решение
- `AnswerRecord` (frozen `Spec`): `text`, `citations: tuple[str, ...]`,
  `refused: bool | None`. `Prediction.answer: AnswerRecord | None = None` - retrieval-only
  прогоны остаются валидными, baseline не меняется.
- Отдельный реестр `ANSWER_METRICS`, а не расширение `METRICS`: `make eval` на
  retrieval-смоуке не должен требовать ответов и не должен перегенерировать baseline.
  `evaluate_answers(predictions, questions)` оценивает только предсказания с `answer`.
- Метрики: `citation_precision`, `citation_recall`, `refusal_correct`, `token_f1`,
  `exact_match`.
  - `must_refuse` вопросы не несут релевантности; любая цитата в отказе - ложная:
    `citation_precision = 0`, если цитаты есть.
  - `refused is None` не угадывается по тексту и выпадает из `refusal_correct`.
  - нет знаменателя (нет цитат/эталона/ответов) - `ConfigError`, как в retrieval-метриках,
    а не тихий ноль.
- Гейт: снапшот получает `answer_scores` только для прогонов с ответами; сравнение
  answer-метрик - отдельный baseline на живой прогон, retrieval-baseline не трогается.
- Запись: предиктор агента пишет `Prediction` с `answer`, поэтому живой прогон
  воспроизводим без модели и гейтится как артефакт.

## Не входит
- подключение живого предиктора к `make eval` (нужен поднятый giga/agent-конфиг);
- золотой набор с человеческой разметкой;
- гейт латентности (это `bench`).

## DoD
- `AnswerRecord` в `Prediction`, retrieval-only прогон и его baseline не меняются.
- Метрики проверены на известных значениях, включая отказ с ложной цитатой (`0`, не `1`).
- `refused=None` и пустые знаменатели дают `ConfigError`, а не скрытый ноль.
- Живой прогон агента записан и заскорен; снапшот в `docs/experiments`.
- `make eval` и `make check` зелёные.
