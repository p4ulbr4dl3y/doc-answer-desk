# 2026-10-31 - plain и agent на одном retrieval и одной модели

## Гипотеза

**H1.** Один проход (`answerer: plain`) даёт то же качество ответа, что цикл с тулами
(`answerer: agent`), на том же retrieval, но заметно дешевле: меньше вызовов модели,
меньше токенов, меньше времени.

**H2.** На модели 1.7B разница между режимами видна уже на 12 вопросах: цикл тратит
раунды на поиск, который на этом наборе ничего не меняет (recall@10 = 1.0).

## Setup

- Код: ветка `feat/s1-plain-answerer`, коммит `aa7abf8` (после ребейза на `main` - тот же
  набор изменений с хешем `8123023`); плагин `plain`, общий `packages/lib-answer`, спеки
  `replay-giga-plain.yaml` и `replay-giga-agent-lfm3.yaml`.
- Корпус: `~/work/corpus/distill-ocr/subset30`, версия `uocr2-q4km-ru-20261028`; 30
  документов, 468 чанков. Прогон шёл до мержа `dba7520` (`feat(chunker): dedupe repeated
  table headers across pages`), поэтому на текущем `main` чанков будет меньше и индекс
  другой; на сравнение режимов это не влияет - оба ответчика видели одни и те же чанки.
  Оба спека дают **один и тот же** namespace
  `distill-ocr_uocr2-q4km-ru-20261028_giga_1024_024_668a8759`: чанкер, эмбеддер, store и
  реранкер совпадают, различается только стадия `answerer`.
- Набор: 12 строк dev из `data/golden/distill-subset30-v1.jsonl` (8 отвечаемых ровным
  шагом: `gs1-004, 028, 053, 078, 106, 135, 158, 231`; 4 с `must_refuse`: `gs1-167,
  181, 194, 207`). Копия среза - `2026-10-31-plain-vs-agent.dataset.jsonl`.
- Модель: `LFM3-1.7B` Q4_K_M на `llama-server` b11969, `127.0.0.1:8081`, `--reasoning on`,
  контекст 32768. Один слот: два прогона шли последовательно, не параллельно.
- В обеих спеках `extra_body: {chat_template_kwargs: {enable_thinking: false}}`. Без него
  на промпте в 20k символов модель тратит весь `max_tokens` на `reasoning_content` и
  возвращает пустой `content` с `finish_reason: length` (первый, отброшенный прогон:
  400 + 1024 токена, ноль символов ответа).
- Кеш эмбеддингов: `/tmp/opencode/plain-vs-agent.embed.sqlite` (прогрет на corpus30),
  поэтому ingest не входит в разницу между прогонами.

Команды (verbatim):

```bash
uv run python -m ocrrag_eval run \
  --spec configs/experiments/replay-giga-plain.yaml \
  --corpus ~/work/corpus/distill-ocr/subset30 \
  --dataset /tmp/opencode/plain-vs-agent.jsonl --split dev --answers \
  --embed-cache /tmp/opencode/plain-vs-agent.embed.sqlite \
  --trace-out /tmp/opencode/plain-vs-agent.plain.trace.jsonl \
  --predictions-out /tmp/opencode/plain-vs-agent.plain.predictions.jsonl \
  --out /tmp/opencode/plain-vs-agent.plain.snapshot.json

uv run python -m ocrrag_eval run \
  --spec configs/experiments/replay-giga-agent-lfm3.yaml \
  --corpus ~/work/corpus/distill-ocr/subset30 \
  --dataset /tmp/opencode/plain-vs-agent.jsonl --split dev --answers \
  --embed-cache /tmp/opencode/plain-vs-agent.embed.sqlite \
  --trace-out /tmp/opencode/plain-vs-agent.agent.trace.jsonl \
  --predictions-out /tmp/opencode/plain-vs-agent.agent.predictions.jsonl \
  --out /tmp/opencode/plain-vs-agent.agent.snapshot.json
```

## Numbers

### Качество ответа

| метрика | plain | agent | разница |
| --- | ---: | ---: | ---: |
| `citation_precision` (8 строк) | 0.3333 | 0.6500 | +0.32 у agent |
| `citation_recall` (8) | 0.6250 | 0.8125 | +0.19 у agent |
| `refusal_correct` (12) | 0.6667 | 0.6667 | 0 |
| `token_f1` (8) | 0.0854 | 0.0525 | +0.03 у plain |
| `exact_match` (8) | 0.0000 | 0.0000 | 0 |

Retrieval у обоих прогонов одинаков по построению: `recall@10 = recall@40 =
doc_recall@10 = mrr@10 = nDCG@10 = 1.0` на 12 вопросах. Это не заслуга ответчика, а
свойство среза: gold попадает в top-10 в обоих спеке.

Снапшоты: `2026-10-31-plain-vs-agent.plain.json`, `...agent.json`; предсказания и
транскрипты - `.plain.predictions.jsonl`, `.agent.predictions.jsonl`,
`.plain.trace.jsonl`, `.agent.trace.jsonl`.

### Время и токены

| показатель | plain | agent |
| --- | ---: | ---: |
| wall, весь прогон | 1063.3 с | 1586.6 с |
| вызовов модели | 16 | 19 |
| вызовов `search_documents` | 0 | 5 |
| prompt-токены | 141 788 | 191 311 |
| completion-токены | 3 976 | 8 442 |
| ответов, обрезанных по лимиту | 0 | 0 |

Весь прогон включает ingest и реранк, но они одинаковы: кеш эмбеддингов прогрет, чанки
те же. Разница 523 с - это собственно ответы: ~89 с на вопрос у plain против ~132 с у
agent в пересчёте на весь прогон. Причина не в числе раундов (их всего 5 на 12 вопросов),
а в размере промпта: plain отправляет 11.8k prompt-токенов на вопрос, agent - 15.9k,
потому что стартовое окно плюс результаты поиска.

### Что видно по вопросам

- plain цитирует много и часто мимо: 3 ответа из 12 без единой цитаты, ещё в нескольких
  3-5 маркеров при 1-2 верных. agent в 8 ответах из 12 ставит ровно одну цитату, поэтому
  precision выше, а recall ниже 1 только там, где gold состоял из нескольких чанков.
- Оба режима не отказываются на `must_refuse`: 0 из 4 ответов начинаются с `ОТКАЗ:` и не
  имеют цитат. В 3 случаях из 4 маркер есть, но рядом стоят цитаты, и по ADR-0010 такой
  ответ считается ответом, а не отказом. Итог `refusal_correct = 0.667` одинаков - это
  поведение модели, а не разница режимов.
- plain в двух ответах начинает текст с `(обрезано)` - модель копирует маркер обрезки
  фрагмента из промпта. Артефакт 1.7B, на метрики не влияет, но в проде такой префикс
  стоит вычищать.
- agent иногда добавляет служебную болтовню («Привет! Ищу в документах...»), plain этого
  не делает: у него нет раундов, в которых можно «думать вслух».

## Verdict

- **H1 - отклонена в части качества, принята в части цены.** На одном индексе agent
  цитирует точнее (precision 0.65 против 0.33) и полнее (recall 0.81 против 0.63), а
  plain дешевле: 1.5 раза по wall-clock, 2.1 раза по completion-токенам, на 5 раундов
  поиска меньше. `token_f1` у plain выше (0.085 против 0.053), но обе величины ниже
  порога полезности - модель 1.7B формулирует длинно и не по-русски чисто.
- **H2 - принята.** Уже 12 вопросов показывают: при recall@10 = 1.0 повторный поиск
  агенту ничего не добавляет, вся разница - в дисциплине цитирования и в цене.
- **Что изменилось в коде:** добавлен плагин `plain` и общий `lib-answer`; в
  `configs/pipeline/plain.yaml` и обоих спеках зафиксирован
  `chat_template_kwargs.enable_thinking: false` - без него одношаговый режим на этом
  сервере возвращает пустой ответ. Дефолты существующих пайплайнов не тронуты.
- **Ограничения.** n = 12 (8 отвечаемых + 4 отказа), метки silver, одна модель (LFM3-1.7B
  Q4_K_M), один слот сервера, `temperature: 0` на llama.cpp не детерминирован. Разница в
  precision 0.32 на 8 строках - это 2-3 цитаты; для вывода «agent цитирует лучше» нужен
  прогон на полном dev (156 вопросов) или на модели сильнее 1.7B.
