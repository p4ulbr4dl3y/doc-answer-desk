---
id: s1-colab-quality-suite
owner: session-1
scope:
  - labs/hard_slice.py
  - labs/answer_subset.py
  - data/golden/distill-subset30-hard-v2.jsonl
  - data/golden/distill-subset30-hard-v2.labels.json
  - data/golden/distill-subset30-v1-dev60.jsonl
  - data/golden/baselines/**
  - configs/experiments/smoke-replay.yaml
  - configs/experiments/quality-suite.yaml
  - scripts/eval_colab_suite.py
  - scripts/colab_eval_remote.py
  - docs/bench/colab-eval.md
  - docs/experiments/2026-11-01-colab-quality-suite.md
  - docs/tasks/s1-colab-quality-suite.md
status: review
dod:
  - hard-v2-rows-resolve-to-one-chunk-of-the-production-ingest
  - every-quote-verbatim-and-answer-inside-it
  - hard-v2-does-not-relabel-v1-chunks
  - one-colab-session-runs-all-jobs-with-a-shared-embed-cache
  - per-job-artifacts-and-progress-visible-during-the-run
  - retrieval-baselines-committed-for-dev-and-heldout
  - dense-vs-hybrid-on-hard-v2-with-a-paired-bootstrap
  - answer-metrics-measured-on-a-fixed-60-question-dev-slice
---

# s1-colab-quality-suite: измеримый eval-прогон, а не проверка сантехники

## Почему

Отчёт `docs/experiments/2026-10-31-colab-eval.md` даёт числа, но не даёт гейта:

- `recall@40 = 1.0` не потому, что пайплайн идеален, а потому что `k=40` больше 33 чанков
  CI-корпуса; `doc_recall@10 = 1.0` - потому что документов 7. Метрика, которая не может
  упасть, ничего не измеряет.
- Ответные метрики (`citation_precision`, `token_f1`, `exact_match`) считаются, но нигде не
  гейтятся, а `exact_match` на длинных цитатах равен нулю по построению.
- Срез «трудных» вопросов v1 содержит 3.5% строк, у которых gold вне dense top-40. То есть
  вопросы черновика оказались легче, чем задумано, и `dense` vs `hybrid` на них не
  различается.
- Числа из отчёта не воспроизводимы из репозитория: корпус лежит вне git, baseline не
  закоммичен, per-question scores не сохранены.

Расширять silver-набор в количестве бессмысленно: 250 строк уже есть, а узкое место - не
размер, а отсутствие структурно трудных случаев и отсутствие answer-гейта.

## Что сделано

### hard-v2: срез, собранный по структуре, а не по вкусу

`labs/hard_slice.py` собирает 30 строк из четырёх структурных источников и одного списка
near-miss отказов:

| kind | что это | строк |
| --- | --- | ---: |
| `table_row` | ячейка финансирования в плане информатизации ФНС (таблица разбита на 7 чанков) | 11 |
| `coordinate` | строка долготы в приложении по лесовосстановлению (40 чанков, одинаковые шапки) | 8 |
| `prof_standard` | профессия -> номер приказа Минтруда в длинном перечне | 1 |
| `near_miss` | отказ: тема в документе есть, запрошенного факта нет | 10 |

Правила, которые скрипт проверяет сам:

- цитата берётся из разобранного блока, не перепечатывается;
- цитата резолвится ровно в один чанк продового ingest (541 чанк, реальный токенизатор);
- одна строка на gold-чанк: два вопроса про один чанк - одно наблюдение, и бутстрэп по ним
  был бы враньём;
- ни одна строка не переиспользует чанк, уже размеченный v1;
- для отказа `entity` обязан встречаться в документе, а `absent` - нет; иначе скрипт
  падает, потому что это не трудный вопрос, а неверная разметка.

### answer-baseline: фиксированный срез dev

`labs/answer_subset.py` пишет `data/golden/distill-subset30-v1-dev60.jsonl`: 40 отвечаемых и
20 отказов из dev, взятых ровным шагом по id. Правило позиционное и закоммичено вместе с
файлом; срез, выбранный после просмотра скоров, - это результат, а не baseline.

### Одна сессия на весь прогон

`configs/experiments/quality-suite.yaml` описывает 7 задач, `scripts/eval_colab_suite.py`
поднимает VM один раз и гоняет их подряд:

| job | спека | данные | что решает |
| --- | --- | --- | --- |
| `a-dev-dense` | `replay-giga-dense-rerank` | v1 dev, 156 | baseline ретрива |
| `b-heldout-dense` | то же | v1 heldout, 94 | baseline на отложенной стороне |
| `c-hard-v2-dense` | то же | hard-v2, 30 | работает ли срез вообще |
| `d-hard-v2-hybrid` | `replay-giga-hybrid-rerank` | hard-v2, 30 | ADR-0014 на трудных строках |
| `e-hard-v2-agent` | `replay-giga-agent-window` | hard-v2, 30 | near-miss отказы |
| `f-dev60-agent` | то же | dev60, 60 | answer-baseline |
| `g-hard-v2-plain` | `replay-giga-plain` | hard-v2, 30 | plain vs agent (опционально) |

`scripts/colab_eval_remote.py` получил режим `--jobs`: один Postgres, одна пара
`llama-server`, у каждой задачи своя таблица в store и свой `results/<name>/`. `status.json`
переписывается после каждой задачи, поэтому прогресс виден в середине прогона, а падение по
квоте GPU оставляет завершённые задачи читаемыми.

## Проверено

- hard-v2: 30 строк, 20 отвечаемых + 10 отказов, `gold_chunks = 1` у всех, `golden_check`
  принимает 30/30 (цитата найдена, ответ внутри цитаты, дублей с v1 нет).
- Smoke-прогон харнесса на hard-v2: 30 вопросов, 541 чанк, ingest без падений.
- `labs/answer_subset.py`: 60 вопросов, 5 типов, 18 документов с цитатами.

## Результат прогона

Числа, разбор и честный список того, что не вышло - `docs/experiments/2026-11-01-colab-quality-suite.md`.

| job | вопросов | главное число |
| --- | ---: | --- |
| `a-dev-dense` | 156 | recall@10 0.9173, mrr@10 0.8770 |
| `b-heldout-dense` | 94 | recall@10 0.8198, mrr@10 0.7685 |
| `c-hard-v2-dense` | 30 | recall@10 1.0000, mrr@10 0.6863 |
| `d-hard-v2-hybrid` | 30 | идентичен `c` по всем метрикам |
| `e-hard-v2-agent` | 30 | citation_precision 0.3173, refusal_correct 0.7333 |
| `f-dev60-agent` | 60 | citation_precision 0.7246, refusal_correct 0.9000 |
| `g-hard-v2-plain` | 30 | citation_precision 0.2989, refusal_correct 0.7000 |

По DoD:

- `hard-v2-rows-resolve-to-one-chunk-of-the-production-ingest` - да, 30/30, и это же
  подтвердили разрешённые датасеты кусков `e`.
- `every-quote-verbatim-and-answer-inside-it` - да, `labs/golden_check.py` 30/30.
- `hard-v2-does-not-relabel-v1-chunks` - да, чанки v1 исключены при сборке.
- `one-colab-session-runs-all-jobs-with-a-shared-embed-cache` - **нет**. Набор как единица
  работы готов (`--only` в нужном порядке, общий кеш, один Postgres), но сессия на этом
  тарифе живёт 15-30 минут, и 9 задач в неё не влезают. Появились `slices`/`--merge`;
  прогон шёл несколькими сессиями подряд, каждая продолжает с того, что уже лежит в
  `results/`.
- `per-job-artifacts-and-progress-visible-during-the-run` - да, `status.json` и
  `results.tar.gz` после каждой задачи.
- `retrieval-baselines-committed-for-dev-and-heldout` - да,
  `data/golden/baselines/{a-dev-dense,b-heldout-dense}.json`, проверено `gate`.
- `dense-vs-hybrid-on-hard-v2-with-a-paired-bootstrap` - бутстрэп есть, но вырожденный:
  разница нулевая на каждом вопросе. Срез не ставит задачу, где ветки расходятся.
- `answer-metrics-measured-on-a-fixed-60-question-dev-slice` - да, `f-dev60-agent`.
  Гейтить их пока нельзя: `refusal_correct` меряет префикс `ОТКАЗ:`, `exact_match = 0`,
  а `citation_precision` смешивает отвечаемые строки с отказами, которые цитируют найденные
  фрагменты (на `e` таких 7 из 10 near-miss строк).

## Что осталось

- Срез, где gold действительно вне top-40 у dense: собирать по фактическим промахам
  пайплайна, а не по структуре таблиц. Без него ADR-0014 не проверить.
- Структурированный флаг отказа в ответе: прозаический отказ («в найденных фрагментах нет
  данных...») сейчас не считается отказом. Это правка плагина ответчика и порта, не eval.

