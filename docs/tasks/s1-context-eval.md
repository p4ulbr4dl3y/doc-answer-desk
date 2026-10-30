---
id: s1-context-eval
owner: session-1
scope:
  - configs/experiments/**
  - docs/experiments/**
  - docs/tasks/s1-context-eval.md
depends_on: [s1-contextualizer, s1-golden-set]
status: doing
dod:
  - spec-pair-differs-only-by-the-contextualizer-stage
  - dev-both-sides-scored-with-per-question-jsonl
  - paired-bootstrap-ci-reported
  - decision-on-the-default-pipeline-recorded
---

# s1-context-eval: A/B контекстуализации на dev

## Почему
Порт `contextualizer` и плагин `llm` сделаны, `make check` зелёный, но «стало лучше» -
вера в статью Anthropic. Нужен замер на том же golden-set, что и остальные решения о
retrieval: одна переменная, парный бутстрэп по вопросам, CI.

## Что сделано
- `configs/experiments/replay-giga-dense-rerank-context.yaml`: копия
  `replay-giga-dense-rerank.yaml` (production default: dense + rerank, k 40, overlap 120)
  плюс одна стадия `contextualizer` между `chunker` и `embedder`. Больше ничего не меняется.
- Контекстуализатор - `deepseek-v4.1-flash` через шлюз OpenCode Go
  (`https://opencode.ai/inference/go/openai/v1`) за локальным прокси: ключ не попадает в
  репозиторий, прокси же гасит reasoning (`thinking: disabled`) и считает стоимость.
  Окно документа 8000 символов + голова 1000, `max_tokens` 80, `concurrency` 8,
  кэш префиксов в sqlite.
- Обе стороны прогнаны на dev (`--split dev`, `--scores-out`), сравнение -
  `labs/paired_bootstrap.py`, 10 000 перевыборок, seed `20261029`, единица - вопрос.

## Результат
`nDCG@10` 0.9365 -> 0.9220 (-1.4 п.п., CI [-7.3, +3.9]), `mrr@10` 0.9212 -> 0.9165
(-0.5 п.п., CI [-7.3, +6.0]), `recall@10` 1.00 -> 0.97 (два вопроса, ни один не приобрёл).
Ноль внутри интервала, точечная оценка отрицательная по всем метрикам.

Префикс помогает ровно там, где голый чанк неоднозначен (строка таблицы, повторяющаяся
формулировка, число), и вредит там, где чанк короткий, а запрос общий. При включённом
реранке это не перевешивает: +3/+4 вопроса против -5/-7.

Стадия в `configs/pipeline/*.yaml` не включается: измеренного выигрыша нет.

Отдельно проверено, может ли префикс заменить реранкер (CPU-only деплой): нет. `dense + ctx`
хуже `dense` (`nDCG@10` −1.8 п.п., CI [−6.1, +2.6]), а реранк поверх префикса даёт +18.7 п.п.
mrr - разрыв не закрывается, а остаётся. Спек `replay-giga-dense-context.yaml`, прогон стоил
$0 (кэш префиксов) и 10 минут.

Подробности, стоимость и разбор ошибок: `docs/experiments/2026-10-30-contextual-retrieval.md`.

## Что осталось
- Перемерить, когда изменится хотя бы одно из трёх: реранкер (сейчас потолок 0.92),
  длина префикса относительно чанка (сейчас ~270 символов на ~1500), окно документа
  (сейчас 8000 символов, а не весь документ).
- `extra_body` в `ChatClient` вместо прокси, который подмешивает `thinking: disabled`:
  сейчас выключение reasoning живёт в инфраструктуре эксперимента, а не в библиотеке.
