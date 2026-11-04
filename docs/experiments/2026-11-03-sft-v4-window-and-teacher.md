# v4: the served window, the fact gate, and a teacher that is one slow core

- **date**: 2026-11-03
- **task**: `s2-sft-v4`
- **status**: collecting the top-up; nothing trained yet

v3 proved the recipe works and lost on exactly one category: tables, number recall 0.750
against deepseek's 0.882. v4 changes one factor - the data - and this note records what was
measured before spending a single training hour, including one idea that looked obviously
right and did not survive its own measurement.

## The window had to be fixed first

`plain.yaml` served 6000 chars, picked on latency alone (`labs/lfm3_window.py`: 6k -> 5.2 s,
12k -> 9.7 s). The sweep that only looks at seconds picks 6k. The sweep that looks at whether
the answer could possibly be there does not:

| window | chars per hit | gold chunk survives | reference text present |
|---|---|---|---|
| 4000 | 3200 | 67.7% | - |
| 6000 | 1500 | 66.8% (tables) | **70.0%** |
| 8000 | 3200 | 83.0% | - |
| 10000 | 3200 | 87.0% | - |
| **12000** | **3200** | **87.6%** | **90.1%** |
| 16000 | 3200 | 89.0% | - |
| 24000 | 3200 | 90.2% | 91.2% (what v3 trained on) |

Above 12k the curve is flat and the latency is not. 12k it is, in `plain.yaml` and in
`labs/sft_spec.tmpl.yaml`. Training was 91.2% and serving is now 90.1%: the last 1.1 points
cost 12k chars per answer and do not buy a category.

## The paid rows were re-cut, not re-asked

`labs/sft_repack.py` re-windows the 1356 rows bought for v1 to the served shape without a new
teacher call: `1200 repacked, 140 need a new answer, 16 have no recorded window`. A row that
loses a citation keeps its target and is marked `usable: false` plus `needs_repair`. Cost of
the window change: zero.

## The fact gate was wrong, and it was rejecting right answers

The v4-B test-bucket run reported `fact recovered 11/17` while the teacher was right. The
gate asked "is the reference a substring of the answer", and a table reference is a cell -
`38,7 — Образование` - which is never a substring of a sentence. Nine of seventeen positives
were thrown away by a test that could not pass.

The gate now requires **the number and the label**: `_tighten` folds `106 350` into `106350`,
`_numbers_agree` demands the first number behind a digit boundary and only long-enough
siblings (a section number `9.6` or a bare `1` must not be required), and `_words_agree` asks
that half the label words travel with the number, matched on five-letter stems so Russian
inflection passes. A boilerplate set keeps self-referential words (`строка`, `столбец`,
`значение`) and **all month names** out of the label: `август` agrees in every row of a
column and once let `-24,9 — Фармацевтика` pass an answer about металлургия.

Measured on the same run: **17/17**, from 11/17. Measured on the old dataset: 885 positives,
**83 fail** the new gate, down from 132 under the substring rule. Fifteen cases pinned in
`tests/test_sft_fact_gate.py`; six of them are answers that must pass, every one of them was
rejected by the old gate.

The same single spelling of the gate now guards the export (`labs/lfm3_export.py
--keep-unverified`), so a paid row cannot slip into training by being written by a stale
builder.

## A teacher that refuses for the right reason

`positive-refused` is a new label: the window contained the fact and the teacher refused
anyway. Under the fixed gate there are 74 of those in the old data - the fact is there, the
model still says `ОТКАЗ` - and they are the most instructive rows we own, so they are kept
with `usable: false` rather than deleted.

## Batching: measured, rejected

The teacher host is one vCPU with 925 MB of RAM:

```
nproc            -> 1
load average     -> 10.85    (six or eight concurrent agy processes)
Mem 925 MB       -> 871 used
```

Eight concurrent calls took the per-call time from 28 s to 66 s and did not raise throughput
(about 3 calls a minute at concurrency 4, still about 3 at 6). The obvious answer is fewer,
bigger requests - K windows in one call. Measured on 12 table chunks whose truth is known:

| arm | seconds per sample | fact correct | notes |
|---|---|---|---|
| K=1, medium | **30.6** | **12/12** | baseline |
| K=4, strict schema | - | - | **502 on 3/3 groups**: `additionalProperties: false` inside `items` makes `agy` return SUCCESS with an empty `structured_output` |
| K=4, loose schema (by hand on the VPS) | 34.0 | 4/4 | works, all four citations from their own window |
| K=1, `gemini-3.8-flash-low` | 27.2 | **12/12** | 0 thinking tokens, often nested JSON, not faster |

Batching does not help, and the reason is the interesting part: `thinking_tokens: 18495` for
K=4, about 4.6k per task - the teacher thinks once per window no matter how they are packed.
Four samples cost 136 s batched against 122 s served one at a time. Thinking is per sample;
the ~7k tokens of CLI overhead that batching amortises was never the cost.

Effort does not help either. `flash-low` produces zero thinking tokens and still takes 27 s a
sample, because the wait is a single CPU core running Node, ssh and TLS, not the model. On an
idle VPS the same call was measured at 3.5 s, which is how the ceiling was found.

Consequence: the top-up is sized to the wall clock, not to an invention. 500 chunks (350
table, 150 plain) with `--negatives-share 0.3` is about 1000 teacher calls at ~5 a minute,
3.5 h, run as a soak.

## Why a table chunk is asked only half the time

`windows.jsonl` records where the source chunk sat, so a failure of retrieval can be told
apart from a failure of packing:

| where the source chunk ended up | share of 83 table-heavy windows |
|---|---|
| inside the packed window | **48** |
| retrieved but packed out by the character budget | **25** |
| never retrieved at all | 10 |

Retrieval is not the problem: the median source rank is 0 and the 80th percentile is 2. The
12 000-character budget is. Eight hits at up to 3200 characters are 25 600 characters of
candidate context against a 12 000 budget, so about four hits fit and anything at rank 5 or
below is dropped after being found. That is the served behaviour too - `plain.yaml` has the
same three numbers - so the top-up does not paper over it: the row is kept as `window-miss`,
no answer call is spent on a question production could never answer, and the refusal row is
generated from the same window, which makes those refusals honest near-misses rather than
synthetic "not in the documents" claims. Raising the budget to 16 000 buys 1.4 points of gold
survival overall and costs 30% more prefill per answer; that is a serving decision to take on
its own measurement, not a quiet fix inside a dataset build.

## What the builder does with a row it does not believe

Nothing is deleted, everything is labelled:

| label | meaning |
|---|---|
| `window-miss` | retrieval never showed the fragment: no answer call is made, the row is kept, the refusal row is still generated from the same window |
| `positive` + `usable: false` | refused with the fact in the window, or the fact is not in the answer |
| `positive-refused` | refused although the fact was there |
| `rejected-question` | the question names the table instead of the cell, or answers itself from one number |
| `ambiguous` / `duplicate` | does not carry the fact / says the same thing twice |

The refusal share is held at 30-35% by `--negatives-share`, bucketed by `chunk_id` so a
resumed run skips exactly the same refusals.

## Numbers so far

| run | chunks | records | positives | fact correct | window-miss | cost |
|---|---|---|---|---|---|---|
| pilot (30) | 30 | 60 | 30 | 21/30 (old gate) | - | flat |
| v4-B test bucket | 28 | 55 | 17 | 17/17 (new gate) | 9 | flat |
| top-up | 500 | - | - | - | - | flat |

`cost_usd` is `null` on every row the teacher answered: `agy` reports no price and the
subscription is flat, so `0` would be a lie and `sft_build.meter()` returns `None` instead.

## Next

Merge into `plain-v2`, export to TRL, train v4 from scratch with the v3 recipe, evaluate on
the same split with `labs/stand_eval.py --by-category`. The number that has to move is
`table-cell` recall: 0.750 is the whole gap.

## v4 обучен: 366 шагов, eval 0.21198, и всё это мимо

Ночь с 3 на 4 ноября v4 прошёл целиком: 366 шагов на free T4, три смерти сессии, 80 минут
обучения после последнего подъёма. Лучший чекпоинт по eval_loss - `checkpoint-350`, 0.21198;
плато с шага 225 (0.21269 → 0.21198), вторая эпоха ничего не добавила.

| шаг | 25 | 50 | 75 | 100 | 125 | 150 | 175 | 200 | 225 | 350 |
|---|---|---|---|---|---|---|---|---|---|---|
| eval_loss | .2917 | .2515 | .2404 | .2343 | .2331 | .2208 | .2163 | .2129 | .2127 | **.2120** |

Замер на 109 строках `plain-v2` (64 отвечаемых, 45 отказных), GGUF Q8_0 и Q4_K_M, `llama-server`,
та же модель ответов, что обслуживает плагин:

| метрика | v4 Q8_0 | v4 Q4_K_M | v3 Q4_K_M (v1-сплит) |
|---|---|---|---|
| структурный вердикт | **0/109** | **0/109** | 83/83 |
| отказ словами (грубо) | 23/45 | 26/45 | 22/25 |
| отказ на отвечаемом словами (грубо) | 18/64 | 19/64 | 8/58 |
| ответы с цитатами | 37/64 | 39/64 | 50/50 |
| схожесть с эталоном | 0.50 | 0.47 | 0.66 |
| латентность p50 | 7.8 с | 9.7 с | 10.3 с |

Ноль структурных вердиктов - не поломка обучения, а поломка экспорта. `labs/lfm3_export.py`
запустили без `--json-target`, и цель обучения стала голым текстом:

```
v4 (как было):  во фрагментах нет сведений о федеральном агентстве...
v3 (как надо):  {"answer": "во фрагментах нет сведений...", "refusal": true}
```

Промпт при этом требовал объект `{"answer", "refusal"}` в каждом запросе - 1523 из 1523 строк.
Промпт и цель противоречили друг другу, и модель поверила цели: она выучила ровно то, что ей
показывали. Это третий раз, когда расхождение промпта и цели стоит прогона (первые два -
промпт билдера против промпта плагина, окно 24k против обученного 12k), и первый, когда факт был
записан в самих данных: `meta.target_json: false` в каждой строке.

Урок не в том, что надо быть внимательнее. Урок в том, что у экспорта не было права это сделать:

- `lfm3_export.py` теперь отказывается писать прозу, если системный промпт просит вердикт
  (`want_json_verdict`: и `"refusal"`, и `json` в тексте промпта) - `tests/test_lfm3_export_shape.py`
  проверяет и распознавание, и сам отказ;
- `lfm3_eval.py` берёт метку эталона из `meta.variant`, а не из разбора эталонного текста: на
  прозе разбор не находил вердикта и объявлял все 45 отказных строк отвечаемыми, после чего
  `refusal on empty` считался от неверной метки;
- `labs/lfm3_report.py` делит отчёт по `kind` - средняя по plain и table скрывала, что столбцы и
  текст ведут себя по-разному.

Отказ словами измерен грубым маркером (`нет сведений|не содержит|не указан|отсутству|не упомин`),
поэтому годится только для сравнения с самим собой; метрика контракта - `refusal` в вердикте, и
она равна нулю.

## v5: те же данные, та же цель по смыслу, правильная форма

`plain-v2-trl-json` собран из `plain-v2.jsonl` с `--json-target`; **промпты и порядок строк
побайтово совпадают** с тем, на чём учился v4 (проверено по всем трём сплитам: 1523/124/109).
Значит, единственное отличие v5 от v4 - форма цели, и разница в цифрах будет принадлежать ей.

Датасет: `p4ulbr4dl3y/ocrrag-lfm3-plain-data-v5`, обучение: `p4ulbr4dl3y/ocrrag-lfm3-plain-lora-v5`,
`EVAL_STEPS=SAVE_STEPS=25`, `MAX_LEN=6144`, две эпохи, lr 2e-4, r=16.

## Базовая линия на тех же 109 строках

Чтобы у v5 было с чем сравниваться, v3 прогнан на том же сплите `plain-v2-trl-json/test.jsonl`
(109 строк: 64 отвечаемых, 45 отказных), GGUF Q8_0, `llama-server` на Metal:

| метрика | v3 Q8_0 | v3 plain | v3 table | v4 Q8_0 |
|---|---|---|---|---|
| структурный вердикт | **109/109** | 55/55 | 54/54 | 0/109 |
| over-decline | 0/64 | 0/34 | 0/30 | 0/64 (нет вердиктов) |
| отказ на пустом окне | 17/45 (38%) | **1/21 (5%)** | **16/24 (67%)** | 0/45 |
| ответы с цитатами | 64/64 | 34/34 | 30/30 | 37/64 |
| схожесть с эталоном | 0.60 | 0.70 | 0.49 | 0.50 |
| латентность p50 | 8.9 с | 6.3 с | 10.3 с | 7.8 с |

Дисциплина отказа у v3 держится на таблицах и почти отсутствует на тексте: 16 из 24 пустых
табличных окон получают отказ, 1 из 21 пустого текстового. v4 не получает ничего, потому что не
выдаёт вердикта - но и словами он отказывает на таблицах чаще, чем на тексте. Похоже, разница не
в адаптере, а в том, чему учит отказной вариант: пустое табличное окно выглядит пустым (в нём нет
цифр, о которых спрашивают), а пустое текстовое выглядит как обычный текст про ту же тему.

## Что на самом деле с числами: `sim` награждает формулировку

Схожесть с эталоном не различает два неверных ответа и предпочитает тот, который звучит ближе к
учителю. На строке про ключевую ставку эталон говорит 12,0%, v3 отвечает 8,5%, v4 - 15,0%, и
схожесть ставит v4 выше: 0.699 против 0.574. Ни в одном из этих чисел нет документа.

Поэтому в отчёт добавлен блок фактов (`labs/facts.py` + `labs/lfm3_report.py`): доля чисел эталона,
которые реально есть в ответе, и числа, которых нет ни в эталоне, ни в вопросе.

| метрика | v3 plain | v3 table | v4 plain | v4 table |
|---|---|---|---|---|
| строк с числом в эталоне | 17/34 | 27/30 | 17/34 | 27/30 |
| полнота чисел (среднее) | **0.78** | **0.43** | 0.51 | 0.42 |
| все числа на месте | 11/17 | 6/27 | 8/17 | 7/27 |
| выдуманные числа (строк) | 3 | 14 | 0 | 12 |
| отказы, называющие число | 9/21 | 8/24 | 4/21 | 6/24 |

Три вещи, которых не было видно в среднем:

1. **Слабость v3 на таблицах - это факты, а не формулировка.** 0.78 на тексте против 0.43 на
   таблицах, и в таблицах у него 25 выдуманных чисел в 14 строках: он читает не ту строку и не
   тот столбец. Схожесть 0.49 и 0.70 показывала разницу, но не говорила, что именно сломано.
2. **v4 на тексте не выдумывает, но и не попадает**: 0.51 против 0.78 при нуле выдуманных. Он
   отвечает общими словами там, где эталон требует конкретной цифры.
3. **17 отказов из 45 у v3 называют число.** Отказ, в котором есть цифра, - это ответ, который
   притворяется отказом; промпт это прямо запрещает. На таблицах - 8 из 24.

Правила метрики зафиксированы тестами (`tests/test_facts.py`), потому что каждая из них была
сломана в предыдущей версии: id цитаты `[340250ac01453a51]` полон цифр и засчитывался как факт;
`12,0%` и `12%` считались разными числами; `1 200 000` с неразрывными пробелами делилось на три
числа; год из вопроса входил в обязательства ответа и ронял правильный ответ до 0.5.
