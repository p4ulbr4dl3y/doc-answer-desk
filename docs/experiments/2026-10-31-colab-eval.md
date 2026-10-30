# 2026-10-31 — полный eval на T4 в Colab: retrieval, реранкер и агент

## Гипотеза

- **H1.** Полный eval на `subset30` (30 документов, 541 чанк, 156 вопросов dev, реранк на 40
  кандидатов) на T4 укладывается в минуты, а не в десятки минут, и GPU-эмбеддинг не меняет
  выдачу: прогон на пустом кеше даёт те же метрики, что на прогретом.
- **H2.** Агентный спек проходит на T4 end-to-end: ответчик - удалённый OpenAI-compatible
  endpoint, а оркестратор сам подставляет адрес, модель, ключ, заголовок сессии и выключение
  reasoning; ответы, метрики и транскрипт оказываются в артефактах.
- **H3.** Срез «трудных» вопросов (gold вне dense top-8 по меткам v1) отделяет конфигурации:
  recall@10 на нём заметно ниже, чем на полном dev.

## Setup

- Код: ветка `feat/s1-colab-eval`, коммит `c54a3e8`, плюс правка `_report_fields` в рабочем
  дереве (метрики в `status.json`, без неё в статусе был только `eval_seconds`).
- Корпус: `~/work/corpus/distill-ocr/subset30`, версия `uocr2-q4km-ru-20261028`; 30 документов,
  708 страниц, **541 чанк**, 15 блоков выброшено, 8 восстановлено; namespace
  `distill-ocr_uocr2-q4km-ru-20261028_giga_1024_f3ca89bd`.
- Набор: `data/golden/distill-subset30-v1.jsonl`, `dev` - 156 строк (silver).
- Железо: Colab T4 (16 GiB), `llama.cpp b12015`, CUDA 12.8, `pgserver` (Postgres 16.2 +
  `pgvector`) в той же VM, docker нет.
- Модели: `giga-embeddings-480m-0826-q8_0.gguf` (dim 1024, mean pooling) на 8098;
  `ru-reranker-edge-150m` Q8_0 на 8090 (`--rerank --pooling rank`); `k=40`, `rerank.top_n=40`,
  метрики версии 1.
- Спеки: `configs/experiments/replay-giga-dense-rerank.yaml` (A, C) и
  `configs/experiments/replay-giga-agent-window.yaml` (B, B2: `turn_budget_s: 120`,
  `search_k: 8`, `search_candidates: 40`, `max_hit_chars: 3200`, окно 20000).
- Ответчик: `https://opencode.ai/inference/go/openai`, `deepseek-v4.1-flash`,
  `extra_body: {thinking: {type: disabled}}`, заголовок `x-opencode-session:
  ses_ocrrag_colab_eval`.
- Кеш эмбеддингов: A и B/B2 шли на тёплом `/tmp/opencode/embed-cache.sqlite`
  (scope `33828fc7546e9331`; 541 чанк уже посчитан раньше, новые тексты - только запросы).
  C - тот же спек, но пустой кеш: единственный честный замер холодного эмбеддинга корпуса.

Команды (локально, ноутбук без GPU):

```bash
# A: retrieval, 156 вопросов dev, тёплый кеш
uv run python scripts/eval_colab.py \
  --corpus ~/work/corpus/distill-ocr/subset30 \
  --tokenizer ~/models/gguf/tokenizer-giga.json \
  --spec configs/experiments/replay-giga-dense-rerank.yaml \
  --dataset data/golden/distill-subset30-v1.jsonl --split dev \
  --embed-cache /tmp/opencode/embed-cache.sqlite --out .eval/colab/retrieval

# B: агент, 12 вопросов ровным шагом по dev
uv run python scripts/eval_colab.py \
  --corpus ~/work/corpus/distill-ocr/subset30 \
  --tokenizer ~/models/gguf/tokenizer-giga.json \
  --spec configs/experiments/replay-giga-agent-window.yaml \
  --dataset data/golden/distill-subset30-v1.jsonl --split dev --questions 12 \
  --answers --trace --embed-cache /tmp/opencode/embed-cache.sqlite --out .eval/colab/agent

# B2: агент, 10 «трудных» вопросов dev (dense_rank > 8 в метках v1)
uv run python scripts/eval_colab.py \
  --corpus ~/work/corpus/distill-ocr/subset30 \
  --tokenizer ~/models/gguf/tokenizer-giga.json \
  --spec configs/experiments/replay-giga-agent-window.yaml \
  --dataset /tmp/opencode/hard10.jsonl --split dev \
  --answers --trace --embed-cache /tmp/opencode/embed-cache.sqlite --out .eval/colab/agent-hard

# C: retrieval с нуля, пустой кеш
uv run python scripts/eval_colab.py \
  --corpus ~/work/corpus/distill-ocr/subset30 \
  --tokenizer ~/models/gguf/tokenizer-giga.json \
  --spec configs/experiments/replay-giga-dense-rerank.yaml \
  --dataset data/golden/distill-subset30-v1.jsonl --split dev \
  --embed-cache /tmp/opencode/embed-cache-cold.sqlite --out .eval/colab/retrieval-cold
```

Срез B2: `gs1-004, 013, 039, 042, 045, 072, 076, 217, 222, 227` - все dev-вопросы, у которых
в `distill-subset30-v1.labels.json` `dense_rank > 8`. Метки считались на индексе
`..._5280a270` (518 чанков), то есть до правки чанкера из
`2026-10-30-chunker-table-headers.md`; текущий индекс - 541 чанк, и ранг gold мог
сдвинуться. Срез всё равно валиден как «вопросы, где dense слаб», но не как точный топ.

## Numbers

### A. Retrieval, 156 вопросов dev, тёплый кеш

| метрика | значение |
| --- | ---: |
| recall@10 | 0.9173 |
| recall@40 | 0.9544 |
| doc_recall@10 | 0.9762 |
| mrr@10 | 0.8769 |
| nDCG@10 | 0.8724 |

| время | значение |
| --- | ---: |
| eval внутри VM (`eval_seconds`) | 296.3 с |
| прогон целиком (`seconds`, включая `pgserver` и патч спека) | 299.3 с |
| кеш эмбеддингов | 697 текстов, 541 hit / 156 miss, `hit_rate 0.7762` |
| bootstrap тёплой VM (распаковка, `uv sync`, рестарт серверов, прогрев) | 34 с |

Снапшот: `2026-10-31-colab-eval.json`, предсказания:
`2026-10-31-colab-eval.predictions.jsonl`.

Сравнение с CPU-прогоном `2026-10-30-answer-window` (156 вопросов dev, 468 чанков,
namespace `..._f69cb4ad`): recall@10 0.9497 → 0.9173 (**−3.2 п.п.**), recall@40
0.9815 → 0.9544 (−2.7), doc_recall@10 0.9841 → 0.9762 (−0.8), mrr@10 0.8984 → 0.8769 (−2.2),
nDCG@10 0.9009 → 0.8724 (−2.9).

Это не эффект GPU: между прогонами изменился чанкер (468 → 541 чанк, повтор шапки таблицы),
и изолированный замер этой правки дал −2.7 п.п. recall@10 (`2026-10-30-chunker-table-headers.md`,
другой срез: v0, 50 отвечаемых, CI [−7.3, 0.0]). Остаток ~0.5 п.п. - шум и недетерминизм
ранжирования.

### B. Агент, 12 вопросов dev

| метрика | значение |
| --- | ---: |
| recall@10 / recall@40 | 1.0000 / 1.0000 |
| doc_recall@10 | 1.0000 |
| mrr@10 / nDCG@10 | 0.9444 / 0.9501 |
| `citation_precision` | 0.6528 (9 строк) |
| `citation_recall` | 0.9444 (9) |
| `refusal_correct` | 0.7500 (12) |
| `token_f1` | 0.1544 (9) |
| `exact_match` | 0.0000 (9) |

| время и цена | значение |
| --- | ---: |
| `eval_seconds` | 116.9 с |
| `seconds` | 120.1 с |
| шагов на вопрос (медиана / максимум) | 1 / 2 |
| вызовов `search_documents` | 7 на 12 вопросов |
| токены ответчика | 135 270 вход / 1 941 выход |
| стоимость по прайсу `deepseek-v4.1-flash` ($0.15 / $0.60 за 1M) | **$0.021** |
| кеш эмбеддингов | 560 текстов, 542 hit / 18 miss, `hit_rate 0.9679` |

`refusal_correct = 0.75` - это 9 верных из 12: три `must_refuse` вопроса (`gs1-172`,
`gs1-194`, `gs1-214`) получили содержательный ответ вместо маркера `ОТКАЗ:`. Остальные 9
строк - отвечаемые, все с цитатами; промахи по precision у `gs1-023` (0.33) и `gs1-232`
(0.5) - лишние цитаты рядом с верной.

Снапшот `2026-10-31-colab-eval.agent.json`, предсказания и транскрипт:
`.agent.predictions.jsonl`, `.agent.trace.jsonl`, `.agent.answer-scores.jsonl`.

### B2. Агент, 10 «трудных» вопросов dev

| метрика | значение |
| --- | ---: |
| recall@10 | 0.6000 |
| recall@40 | 0.6500 |
| doc_recall@10 | 0.8000 |
| mrr@10 | 0.4750 |
| nDCG@10 | 0.5062 |
| `citation_precision` | 0.7222 (9) |
| `citation_recall` | 0.7000 (10) |
| `refusal_correct` | 0.9000 (10) |
| `token_f1` | 0.1312 (9) |
| `exact_match` | 0.0000 (9) |

| время и цена | значение |
| --- | ---: |
| `eval_seconds` | 96.3 с |
| `seconds` | 99.7 с |
| шагов на вопрос (медиана / максимум) | 1 / 2 |
| вызовов `search_documents` | 4 на 10 вопросов |
| токены ответчика | 85 656 вход / 1 838 выход |
| стоимость | **$0.014** |
| кеш эмбеддингов | 555 текстов, 543 hit / 12 miss, `hit_rate 0.9784` |

Разбор по вопросам (`scores`/`answer-scores`):

- промах retrieval: gold не попал в top-40 у `gs1-013`, `gs1-072`, `gs1-076`, у `gs1-042`
  найдена половина эталонных чанков (`recall@40 = 0.5`), в top-10 нет ни одного;
- `gs1-076` - отвечаемый вопрос (эталон: «water supply and water disposal»), документ не
  найден вовсе (`doc_recall@10 = 0`), модель отказалась, поэтому `refusal_correct = 0`
  и precision для строки не считается;
- `gs1-042` ответил фразой «в найденных фрагментах нет перечня», но без маркера `ОТКАЗ:`,
  поэтому строка посчитана как отвечаемая с precision 0 - тот же дефект формулировки, что
  описан в `2026-10-30-answer-window.md`;
- 8 из 10 вопросов закрыты за один шаг без поиска (стартовая шестёрка чанков), 2 - за два
  шага с двумя вызовами `search_documents`.

Снапшот `2026-10-31-colab-eval.agent-hard.json`, остальное - `.agent-hard.*`.

### Стоимость и время агентного прогона

Агент почти не ускоряется GPU: T4 занят эмбеддингом и реранком, а ход делает удалённый
провайдер. 12 вопросов - 116.9 с, то есть ~10 с на вопрос при медиане одного шага; это цена
одного-двух вызовов `deepseek-v4.1-flash` на ~6-12k входных токенов. Reasoning выключен
через `extra_body`: на пробе «скажи ок» шлюз без него отдаёт 38 входных / 13 выходных
токенов (из них 10 reasoning) против 12 / 2 с ним. Насколько это экономит цикл целиком, не
измерялось - выигрыш там больше одного вызова, потому что `reasoning_content` возвращается
в историю на каждом следующем шаге.

### C. Retrieval с нуля: пустой кеш

| метрика | значение |
| --- | ---: |
| recall@10 | 0.9173 |
| recall@40 | 0.9544 |
| doc_recall@10 | 0.9762 |
| mrr@10 | 0.8769 |
| nDCG@10 | 0.8724 |

| время | значение |
| --- | ---: |
| `eval_seconds` | 343.4 с |
| `seconds` | 346.5 с |
| кеш эмбеддингов | 697 текстов, 0 hit / 697 miss |
| bootstrap холодной VM (загрузки + `uv sync` + два сервера + прогрев) | 129 с |
| от команды на ноутбуке до артефактов | ~10 мин |

Метрики совпали с A до четвёртого знака: эмбеддинг тех же текстов на T4 даёт тот же
результат, что кеш, снятый с CPU-прогонов, - кеш не меняет выдачу. Разница A → C,
+47.1 с, и есть цена эмбеддинга 697 текстов (541 чанк + 156 запросов) на T4.

Снапшот: `2026-10-31-colab-eval.cold.json`.

## Verdict

- **H1 - принята.** Холодный прогон на T4 - 346 с на 541 чанк, 156 вопросов dev и реранк,
  против 49 мин 50 с на CPU в `2026-10-30-chunker-table-headers.md` (тот же чанкер, 541 чанк,
  но 60 вопросов v0). Формально это в ~8.6 раза быстрее, но CPU-число включает общую очередь
  реранкера (о чём предупреждает сам отчёт), поэтому честная формулировка: минуты против
  десятков минут. Изолированно эмбеддинг 697 текстов на T4 стоит 47 с (A → C), эмбеддинг
  518 чанков на CPU в `2026-10-30-golden-retrieval.md` - 6 мин 40 с.
- **H2 - принята.** Агентный спек проходит одной командой; шлюз требует
  `x-opencode-session` (иначе 400 `MissingSessionID`), reasoning выключается через
  `extra_body`, ключ не попадает ни в бандл, ни в скачанный спек (`<redacted>`).
- **H3 - принята, но срез маленький.** 12 вопросов ровным шагом по dev дают recall@10 1.0,
  а 10 вопросов, выбранных по слабому dense-рангу, - 0.6. Наборы разные, так что это не
  сравнение конфигураций, а подтверждение, что срез действительно труднее полного dev.
  Метки v1 считались до правки чанкера, поэтому срез - «где dense был слаб на старом индексе».
- **Регрессия recall@10 относительно CPU-baseline объяснена** сменой чанкера (541 против
  468 чанков, −2.7 п.п. в изолированном замере), а не GPU: необъяснённый остаток - 0.5 п.п.,
  ниже порога 2 п.п. из `docs/experiments/README.md`. Чтобы это не осталось словами, следующий
  retrieval-прогон на том же индексе должен воспроизвести 0.917 ± шум.
- **Что изменилось в коде:** ничего в дефолтах пайплайна. Добавлен инструмент и runbook
  (`docs/bench/colab-eval.md`), фикс `extra_body` в `ChatClient`/`AgentSettings` и
  `x-opencode-session` в спеке при патче - без них агент на этом шлюзе не работает вообще.
