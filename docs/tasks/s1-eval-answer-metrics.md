---
id: s1-eval-answer-metrics
owner: session-1
scope:
  - packages/eval/**
  - packages/core/**
  - packages/plugin-answerer-agent/**
  - configs/experiments/replay-giga-agent.yaml
  - docs/experiments/**
  - docs/tasks/s1-eval-answer-metrics.md
depends_on: [s1-eval-harness, s1-agent-loop-hardening]
status: done
dod:
  - answer-record-schema
  - answer-metrics
  - refusal-and-citation-semantics
  - retrieval-baseline-untouched
  - turn-log-trace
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

## Что сделано

- `AnswerRecord` живёт в `dataset.py` рядом с `Prediction`; `predictions.jsonl` пишется и
  читается тем же кодом (`write_predictions`/`load_predictions`), поэтому записанный прогон
  не надо пересобирать руками. `exclude_none` держит retrieval-only строку байт-в-байт
  прежней: поля `answer` у неё просто нет.
- `ANSWER_METRICS` - отдельный реестр с теми же `Metric(name, version, fn)`. Имена не
  пересекаются с `METRICS`, поэтому `evaluate(..., names=["token_f1"])` и
  `evaluate_answers(..., names=["recall@10"])` одинаково падают на неизвестной метрике.
- `refused` берётся только из явного `Answer.attrs["refused"]` (`"true"`/`"false"`).
  Текстовой эвристики нет: если ответчик флаг не выставил, `refusal_correct` остаётся без
  знаменателя. Живой прогон как раз такой, поэтому метрика в нём не считается - это
  зафиксировано в отчёте, а не замазано нулём.
- `applicable_answer_metrics` отделяет «метрику нельзя посчитать» от «метрика равна нулю»:
  `evaluate_answers` по явному списку падает на пустом знаменателе (`ConfigError`), а
  раннер/`score` берут только те метрики, у которых есть хотя бы одна строка, и печатают
  `answer_metrics_missing` - список невычислимых.
- Снапшот получил `answer_scores`; `compare` сравнивает два семейства раздельно, так что
  retrieval-baseline не трогается, а появление нового answer-семейства требует своего
  baseline (`answer metric sets differ`). `write_snapshot` не пишет пустой `answer_scores`,
  чтобы файл retrieval-прогона не менялся.
- `predict_answers` делает retrieval отдельно от `ask`: `chunk_ids` описывают поиск, а не
  выбор модели, иначе смена цитат выглядела бы как смена retrieval. Найденные хиты при этом
  передаются в `Pipeline.ask(hits=...)`, поэтому реранк не выполняется второй раз: живой
  прогон платил за один и тот же поиск дважды (для `chunk_ids` и внутри `ask`). `run --answers` пишет
  `--predictions-out`, `--answer-scores-out` и `--dataset-out` (уже разрешённый набор), а
  `score` пересчитывает снапшот по записанным файлам без модели и без БД.
- Конфиг живого прогона - `configs/experiments/replay-giga-agent.yaml`: тот же ingest и
  dense+rerank, что у retrieval-baseline, плюс answerer. Answerer входит в `hash_spec`,
  поэтому у прогона свой namespace и он не пишет в индекс baseline.
- `--trace-out` пишет JSONL ходов агента: транскрипт, который видела модель (`system`,
  история, вопрос с начальными хитами, `assistant.tool_calls`, `tool`-результаты),
  финальный ответ и счётчики `Answer.attrs` (`steps`, `llm_calls`, `tool_calls`,
  `duplicate_searches`, `chunks_seen`, `deadline`, `truncated`). Строки идут в порядке
  вопросов, поэтому сшиваются с `predictions.jsonl` по `query`.
  - `trace_path` - настройка answerer, но `hash_spec` её выкидывает: трассировка не меняет
    namespace, иначе диагностический прогон переиндексировал бы корпус и перестал быть
    сравнимым с нетрассированным. Это тот же приём, что с `answer.history`.
  - Сбой записи - warning, а не ошибка хода; путь создаётся вместе с родителем.
- Живой прогон на 156 вопросах (30 документов, 708 страниц, 468 чанков, 195 минут) записан и
  заскорен: `docs/experiments/2026-10-30-answer-metrics.{json,md,predictions.jsonl,dataset.jsonl,scores.jsonl}`.
  `citation_precision = 0.5063`, `citation_recall = 0.6997`, `token_f1 = 0.1221`,
  `exact_match = 0`, `refusal_correct` невычислима (плагин не выставляет `refused`).
- Разбор прогона разделил потери: из 126 отвечаемых вопросов gold найден и процитирован в 98,
  найден но не процитирован в 26, провал поиска - в 2. Главная причина промахов оказалась не в
  retrieval: 97% чанков длиннее `max_hit_chars = 1200`, а эталон в первых 1200 символах даёт
  ответ в 92% случаев против 28% за этой границей. Дефект вынесен в отдельную задачу
  `s1-answerer-context-budget`, чтобы не менять дефолты без парного замера.
- Трассированный прогон 15 вопросов (21 минута, `--trace-out`, артефакты
  `2026-10-30-answer-metrics.trace.{json,jsonl}`) подтвердил механизм на транскриптах: в
  `gs1-136` gold-чанк стоит первым в контексте, содержит ответ и всё равно обрезан на 1200
  символах, а три повторных поиска возвращают тот же усечённый блок. Цикл при этом здоров:
  1-3 шага, ноль повторных поисков, ноль отклонённых вызовов, ноль упоров в `max_steps`.

## Не входит
- подключение живого предиктора к `make eval` (нужен поднятый giga/agent-конфиг);
- золотой набор с человеческой разметкой;
- гейт латентности (это `bench`).

## DoD
- `AnswerRecord` в `Prediction`, retrieval-only прогон и его baseline не меняются.
- Метрики проверены на известных значениях, включая отказ с ложной цитатой (`0`, не `1`).
- `refused=None` и пустые знаменатели дают `ConfigError`, а не скрытый ноль.
- `--trace-out` сохраняет транскрипт и счётчики хода, не меняя namespace и метрики.
- Живой прогон агента записан и заскорен; снапшот в `docs/experiments`.
- `make eval` и `make check` зелёные.
