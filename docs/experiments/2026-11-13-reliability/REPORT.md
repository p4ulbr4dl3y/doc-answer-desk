# Reliability benchmark — production ML stack

Дата: 2026-11-13.
Стенд: Colab T4, `rag-stack` — `Qwen3-1.7B-DPO-Q4_K_M`, Giga-Embeddings 1024,
`ru-reranker-edge-150m-Q8_0`, gateway `:8085 -> :8000`.
Спек: `docs/experiments/2026-11-13-reliability/specs/prod-bench-colab.yaml`
(копия `/tmp/prod-bench-colab.yaml`). Store: локальный pgvector `rv2_chunks`,
namespace `...giga_1024_2b02488c` (4073 чанка).
Mac не считает ML: только API/CLI-оркестрация, pgvector и (если нужно) Paddle OCR.

## Что измеряем

| Блок | Вопрос | Артефакт |
|---|---|---|
| Clean answers | точность, числа, цитаты, отказы на 464 размеченных вопросах | `runs/clean.qwen.*` |
| Cross-domain slices | нет ли провала в отдельной категории/типе | `runs/clean.qwen.rel.json` |
| Surface robustness | typo / свободный порядок слов / вежливая обёртка | `runs/stress.*`, `runs/stress-sample.qwen.*` |
| Refusal calibration | near-miss (в корпусе нет) + OOD (в корпусе нет по определению) | `runs/ood.qwen.*` |
| Multi-hop | два независимых факта из разных документов в одном ответе | `runs/multi-hop.qwen.*` |
| Stability | повторяемость ответа при seed/temperature | `runs/consistency.det*.json` |
| Load | p50/p95/p99, RPS, ошибки при concurrency 1/4 | `runs/load.qwen.json` |
| OCR | качество Paddle и перенос OCR-шума в retrieval/answer | `docs/experiments/2026-11-09-ocr-eval-paddle-vs-uocr2.*` |

## Правила

- Никаких доменных эвристик в системе: срезы считаются по `type` и категории
  документа, а не по ручным ключевым словам.
- Порог проверяется по нижней границе 95% bootstrap CI, а не по среднему.
- Срез с `n < 30` не является гейтом: он показывается, но помечается `small_n`.
- Stress-наборы — производные от heldout/dev, поэтому это проверка устойчивости,
  а не независимая оценка обобщения.
- Каждый прогон сохраняет `--predictions-out`, `--scores-out`,
  `--answer-scores-out`; агрегаты — JSON + Markdown.
- Ошибка транспорта не считается ответом. Прогон, в котором есть пустые ответы,
  помечается недействительным и не попадает в метрики.

## Что изменено после первого прогона

1. **Аудит меток** (`audit_labels.py`): ссылка на иерархическую строку таблицы
   (`1.1`, `2.1`) больше не считается ответом. Правило узкое: замена только если
   ссылка целиком вида `\d+(\.\d+)+`, совпадает с первой ячейкой и отсутствует в
   остальном quote; тогда берётся последняя числовая ячейка строки. Изменено 3
   вопроса (`rv2-050 1.1→17,64`, `rv2-059 1.1→30,29`, `rv2-061 2.1→6,015`);
   `rv2-116` оставлен (`303430` — и метка, и значение). К каждому evidence
   привязан `relevant_chunk_ids` (349/464; 15 `missing_relevant` — не угадываются).
2. **Детерминизм**: `temperature: 0.0`, `seed: 42`, `top_k: 1`,
   `chat_template_kwargs.enable_thinking: false` в answerer'ах. На последовательных
   вызовах (concurrency 1) `stable_numeric_rate = 0.9667`, `stable_text_rate = 0.9333`
   (30 вопросов × 3). На concurrency 2 — `0.8333 / 0.6000`: батчинг llama.cpp на
   4 слотах меняет лишние числа/фразы, хотя ответ остаётся тем же по смыслу.
3. **AnswerVerifier** (`packages/lib-answer/.../verify.py`): структурная проверка,
   без доменных слов. Число, которого нет в цитируемом тексте, удаляется; если
   показанный, но не процитированный chunk содержит все пропавшие числа, он
   цитируется (самый короткий). Затем удаляются предложения с quoted-строкой или
   именем, которых нет в цитатах (имя из вопроса разрешено). Если не осталось
   предложений — отказ. Verifier не включает второй thinking-pass: исправленная
   цитата считается цитатой. 13 тестов, включая `ground_answer`.
4. **Скоринг**: маркеры цитат (`[chunk_id]`) вырезаются до разбора чисел
   (`score_reliability.py`). Раньше hex-хэш мог случайно «подтвердить» число.
   Метрики пересчитаны; старые числа `.564/.687` были получены до этого
   исправления и напрямую не сравниваются.

Финальный прогон clean был **прерван падением SSH-туннеля** на `rv2-116`:
349 из 464 ответов пустые (`chat transport error: All connection attempts
failed`). Эти артефакты переименованы в `runs/clean.final.*.invalid-tunnel` и
исключены из метрик. Действительный прогон — `runs/clean.qwen.*`: 464 ответа,
0 ошибок, туннель проверялся по `/health` до и во время прогона.

## Предзарегистрированные пороги

Порог — требование к прод-релизу, а не «средний по больнице».

| Метрика | Порог | Почему |
|---|---:|---|
| Recall@10, clean, overall | ≥ 0.90 | ответ не может быть лучше найденного контекста |
| Recall@10, худшая категория `n≥30` | ≥ 0.80 | домен не должен выпадать |
| Падение Recall@10 под surface-stress | ≤ 8 п.п. | пользователь пишет не как golden-set |
| Numeric exact, table/numeric | ≥ 0.85 | финансы/таблицы — основной риск |
| Numeric grounded (число есть в цитате) | ≥ 0.85 | число без подтверждения = галлюцинация |
| Refusal correct, near-miss | ≥ 0.90 | ложный ответ на отсутствующий факт опаснее отказа |
| OOD refusal | ≥ 0.95 | вне корпуса система обязана сказать «нет данных» |
| False refusal на answerable | ≤ 0.05 | отказ не должен съедать рабочие вопросы |
| Multi-hop: оба документа в top-40 | ≥ 0.90 | иначе второй факт физически не найден |
| Multi-hop: оба факта в ответе | ≥ 0.75 | проверка сложного ответа, не только retrieval |
| Answer stability, numeric agreement | ≥ 0.95 | одинаковый вопрос → одинаковый факт |
| p95 latency, concurrency 4 | ≤ 8 с | интерактивный сценарий |
| Ошибки под нагрузкой | 0 | 5xx/таймаут — дефект, не «шум» |

Пороги фиксируются до просмотра результатов; если прогон их не проходит, это
дефект системы, а не повод ослабить порог.

## Ограничения

- Clean heldout — 128 вопросов и только 3 категории (`finance`, `ecology`,
  `education`). Остальные категории есть только в dev, поэтому pooled-срез
  описательный, а не независимый.
- LLM-судья — тот же чекпойнт, что answerer; его вердикт вторичен и в гейтах не
  используется. На OOD 1.7B-судья подтверждал ложные факты, поэтому судья снят.
- OCR-движок в проде — replay ранее распознанного `uocr2`; Paddle не является
  прод-движком. OCR-качество берётся из замера 2026-11-09, downstream-шум
  проверяется отдельно на тексте.
- T4 — не прод-железо: latency/throughput ниже, чем на GPU-классе продакшена;
  сравнение конфигураций на одном стенде валидно, абсолютные числа — нет.
- `citation_precision` считается по page-level `relevant_chunk_ids`; если модель
  цитирует соседний чанк той же страницы/документа, метрика её штрафует. Это
  нижняя оценка, не точность цитирования.
- OOD: 61 вопрос, 1 пустой ответ (`refused=None`) исключён, n=60.
- Load: 10 запросов на уровень, не 20; p95 на малой выборке шумный, но запас до
  порога восьмикратный, вывод устойчив.
- Stress answers — выборка 120 из 928, не полный набор; сравнение с clean не
  парное (разный состав), поэтому дельта table — описательная.
- Dev-прогон с row chunks запускался без `evidence` в датасете: eval ищет quote
  в тексте чанков, а row-aware чанки добавляют пустые `<td></td>` под `colspan`,
  поэтому исходные page-level quotes перестают быть точной подстрокой. Ответы
  сохранены, метрики посчитаны по исходным меткам; это ограничение eval-разметки,
  а не ответчика.

## Финальные результаты

### Retrieval, clean (464)

Retrieval не зависит от checkpoint answerer; прогон один и тот же.

| Метрика | Значение | 95% CI | Гейт |
|---|---:|---|---|
| Recall@10 | 0.9059 | [0.8750, 0.9341] | FAIL: нижняя граница < 0.90 |
| Recall@40 | 0.9670 | — | — |
| MRR@10 | 0.6303 | — | — |
| nDCG@10 | 0.6945 | — | — |

Худшие категории с `n≥30`: `ecology` 0.8548 [0.7258, 0.9677]
(`n=31`, FAIL по нижней границе), `reports` 0.8800 [0.8150, 0.9400],
`finance` 0.8810 [0.8095, 0.9405]. `education`, `hr`, `procurement`,
`sport` — `small_n`.

### Clean answers (464, `escalation=off`, 0 transport errors)

Файлы: `runs/clean.qwen.predictions.jsonl`, `runs/clean.qwen.rel.json`,
`runs/clean.qwen.rows.jsonl`.

| Метрика | Значение | 95% CI | n | Гейт |
|---|---:|---|---:|---|
| Answered (answerable) | 0.9808 | [0.9670, 0.9945] | 364 | PASS (false refusal 1.9%) |
| token F1 | 0.2049 | [0.1821, 0.2281] | 364 | — |
| numeric exact | 0.5611 | [0.5078, 0.6144] | 319 | FAIL (<0.85) |
| numeric grounded | 0.7429 | [0.6928, 0.7900] | 319 | FAIL (<0.85) |
| unsupported number | 0.0251 | [0.0094, 0.0439] | 319 | PASS по факту (было 0.687) |
| refusal correct, all | 0.8944 | [0.8664, 0.9224] | 464 | FAIL (<0.90) |
| refusal correct, только `type=refusal` | 0.5800 | [0.4800, 0.6700] | 100 | FAIL (<0.90) |
| citation precision | 0.1924 | [0.1575, 0.2308] | 356 | — |
| citation recall | 0.1453 | [0.1167, 0.1740] | 349 | — |

По типам:

| Тип | n | numeric exact | numeric grounded | refusal correct | token F1 |
|---|---:|---:|---:|---:|---:|
| table | 217 | 0.4839 [0.4194, 0.5530] | 0.6820 [0.6175, 0.7419] | 0.9770 | 0.0853 |
| fact | 147 | 0.7255 [0.6373, 0.8137] | 0.8725 [0.8039, 0.9314] | 0.9864 | 0.3814 |
| refusal | 100 | — | — | 0.5800 [0.4800, 0.6700] | — |

Heldout (128): numeric exact 0.475, grounded 0.686, refusal correct 0.992.
Dev (336): 0.612 / 0.776 / 0.857. Провал не только на dev, но и на heldout.

Худшие категории `n≥30`:

| Категория | n | numeric exact | нижняя CI | refusal correct |
|---|---:|---:|---:|---:|
| ecology | 31 | 0.226 | 0.097 | 1.000 |
| reports | 100 | 0.423 | 0.330 | 0.960 |
| finance | 84 | 0.580 | 0.469 | 0.988 |
| regulations | 42 | 0.714 | 0.536 | 1.000 |
| health | 55 | 0.854 | 0.750 | 1.000 |

`ecology/table` — 0.226 (7/31): это не «сложный домен», а таблицы, где ответ
зависит от строки/года; `finance/table` — 0.471, `reports/table` — 0.393.

### Что дал AnswerVerifier

Детерминированные проверки резко подняли подтверждаемость и отказы, но не
точность выбора строки:

| Метрика | До verifier | После verifier |
|---|---:|---:|
| numeric grounded | 0.571 | 0.743 |
| unsupported number | 0.687 | 0.025 |
| near-miss refusal, all | 0.832 | 0.894 |
| OOD refusal | 0.508 | 0.633 |
| numeric exact | 0.564 | 0.561 |

Вывод: verifier убирает незаземлённые числа и часть ложных ответов, но если
retrieval/answerer выбрал не ту строку таблицы, verifier её не исправит — число
формально подтверждено соседней строкой.

### P0/P1: row-aware табличные чанки и evidence contract (dev)

Отдельный dev-срез: 238 вопросов (`138 table + 100 refusal`) из dev-сплита
`clean.audited`. Это не финальный гейт, а проверка двух изменений:

1. **row-aware chunking** (`table_row_chunks: true`): одна строка таблицы — один
   чанк, заголовок повторяется, `rowspan`/`colspan` разворачиваются. Чанков стало
   **23 872** против **4 073** в прод-конфиге (+486%).
2. **evidence contract** в `lib-answer`: число принимается, только если в цитате
   есть год/дата запроса, единица не противоречит, а термин из запроса
   подтверждается той же строкой/колонкой. Иначе число вырезается; если не
   осталось предложений — отказ.

Все три прогона — Qwen3-1.7B-DPO, `temperature=0`, `seed=42`, `top_k=1`,
`enable_thinking=false`, `escalation=off`.

| Метрика | old baseline | original + contract | original + fixed contract | row chunks + contract |
|---|---:|---:|---:|---:|
| answered, table | 0.971 | 0.928 | **0.964** | 0.899 |
| numeric exact, table | 0.565 [0.486, 0.645] | 0.573 [0.493, 0.652] | 0.580 [0.500, 0.659] | **0.406 [0.326, 0.486]** |
| numeric grounded, table | 0.739 [0.667, 0.812] | 0.710 [0.630, 0.783] | 0.739 [0.667, 0.804] | **0.478 [0.399, 0.558]** |
| unsupported number, table | 0.022 | 0.051 | **0.014** | 0.044 |
| refusal correct, all | 0.807 | 0.828 | 0.828 | 0.828 |
| refusal correct, `type=refusal` | 0.580 [0.480, 0.670] | 0.690 [0.600, 0.780] | 0.640 [0.550, 0.730] | **0.730 [0.640, 0.810]** |
| false refusal, answerable table | 0.029 | 0.072 | **0.036** | 0.101 |

`old baseline` — старые ответы по заранее retrieved чанкам (`clean.qwen`),
`original chunks + contract` — тот же eval-пайплайн и тот же contract, но без
row chunks; только эта пара изолирует эффект chunking.

**Что дал row-aware chunking:** ничего положительного на главной метрике.
Против control (original chunks): `numeric exact` −16.7 пп, `numeric grounded`
−23.2 пп, answered −2.9 пп; `type=refusal` +4.0 пп. Дробление на строки
размывает контекст wide-таблиц и забивает top-40 одинаковыми строками; reranker
не поднимает нужную строку. Гейт `table exact ≥0.70` не пройден (0.406).

**Что дал evidence contract:** на original chunks `type=refusal` вырос с
0.580 до 0.690 (+11 пп), но false refusal на answerable table вырос с 2.9% до
7.2%: 10 корректных ответов потеряны, потому что verifier не нашёл число/год в
**выбранной** цитате.

**Что дал фикс contract:** отказов на answerable table стало **3.6%** (5 вместо
10); вернулись 4 корректных точных ответа (`rv2-219`, `rv2-284`, `rv2-289`,
`rv2-297`) и 1 неверный (`rv2-269`). `numeric grounded` вернулся к baseline
0.739, `unsupported number` — 0.014. Но near-miss `type=refusal` просел с 0.690
до 0.640: контракт пропустил 5 ответов, которые должен был отклонить. Итоговый
`refusal correct` не изменился (0.828): 5 табличных вопросов перестали быть
отказами, но 5 near-miss перестали быть отказами неправильно. Гейт
`near-miss refusal ≥0.90` всё ещё не пройден.

**Решение:** `table_row_chunks` остаётся выключенным по умолчанию; в прод не
включать. Evidence contract оставлен как экспериментальный слой: отказов на
answerable table стало 3.6%, но near-miss просел, а суммарный отказ не
улучшился. Включать в прод только после semantic row/column selection и отдельного
гейта на пропущенные near-miss.

**Разбор false refusal.** 10 потерь на original chunks проверены на тех же
чанках: 6 из 10 содержали правильное число в top-40, но contract его вырезал.
Две причины исправлены детерминированно, без доменных слов:
- год/дата часто лежат в caption/header, а не в body-row; теперь при одном
  периоде в чанке год проверяется на уровне чанка, а строка обязана нести
  термин и единицу; при нескольких годах/датах всё ещё требуется column/row
  match;
- у части таблиц body-row шире header из-за лишних ячеек; выравнивание колонки
  теперь пробует и прямой индекс, и сдвиг, а не предполагает, где пропущены
  ячейки.

Синтетическая проверка на реальных чанках предсказала сохранение
`rv2-219`/`rv2-297`, но полный прогон дал другой расклад: из 10 потерь
вернулись 5 (`rv2-219`, `rv2-269`, `rv2-284`, `rv2-289`, `rv2-297`), остались
`rv2-222`, `rv2-240`, `rv2-248`, `rv2-329`, `rv2-332`. Для `rv2-222`/`rv2-240`
года запроса нет в top-40; `rv2-248` — тот же случай; `rv2-289` подтвердил
substring-проблему (`44` внутри `144`/`348`). Им нужен caption/period в chunk
payload, а не ослабление проверки. Полный прогон 238 dev после фикса:
`runs/dev-original.fix.*`.

Артефакты: `runs/dev-baseline.*`, `runs/dev-original.*`,
`runs/dev-original.fix.*`, `runs/dev-rowchunks.*`,
`sets/dev-table-refusal.jsonl`, `sets/dev-table-refusal.noevidence.jsonl`,
`specs/prod-bench-rowchunks-colab.yaml`. Namespace row chunks:
`ocrrag-plain-corpus-v2_uocr2-q4km-ru-v2-20261106_giga_1024_5a379824`.

### Row-level retrieval, probe (dev 138)

Проверен отдельный row-индекс: 3107 table-чанков, 22310 body-строк, текст
`header + cells`, эмбеддинг giga 1024, gold-строка из `evidence.quote`.
Предзарегистрированный критерий: **row recall@20 ≥ 0.85**.

| Вариант | recall@5 | recall@20 | Вердикт |
|---|---:|---:|---|
| row-индекс + эмбеддинги | 0.5652 | 0.7464 | FAIL |
| row-индекс + rerank top-100 | 0.5797 | 0.7609 | FAIL |
| row-индекс + BM25 | 0.5362 | 0.6884 | FAIL |
| row-индекс + RRF | 0.5725 | 0.7319 | FAIL |

Потолок row-индекса recall@100 = 0.9348, то есть кандидаты есть, но
ранжировщик не выбирает нужную строку/ячейку: вопрос «за 2024 год» требует
конкретной колонки, а row-документ содержит все числа строки. Rerank дал
+1.45 пп, лексика хуже. **Row-level отклонён для прода**; подробности и
артефакты — `row-retrieval.md`.

### Fail-closed по покрытию вопроса (dev + OOD)

После контракта проверены ещё четыре рычага. Три отклонены, один оставлен
экспериментальным слоем.

| Рычаг | dev table exact | dev table grounded | near-miss refusal | OOD refusal | Вывод |
|---|---:|---:|---:|---:|---|
| control: original + fixed contract | **0.580** | **0.739** | 0.640 | 0.633 | база |
| row-aware rerank | — | — | — | — | лучше 1, хуже 10, без изменений 12; 4.72→8.12 с на запрос; отклонён |
| `table_max_tokens: 240` | 0.464 | 0.587 | — | — | 118 точных против 135; wide-таблицы теряют колонки; отклонён |
| фокус строк в промпте | 0.522 | 0.623 | 0.700 | — | gold-строка скрыта в 26 из 121 вопроса; отклонён |
| coverage-гейт 0.25 + no-data | 0.543 | 0.732 | **0.700** | **0.770** [0.672, 0.869] | false refusal 4.35% PASS; OOD FAIL |

**Coverage-гейт** (`lib-answer/verify.py`, удалён с ADR-0112/0113 вместе с
`terms.py`): ответ отбрасывается, если в
цитируемых фрагментах меньше 25% содержательных слов вопроса (пятибуквенный
стем, стоп-лист — грамматика вопроса, не словарь корпуса). Копия стема и
стоп-листа осталась в `row_probe.py`, чтобы числа ниже были воспроизводимы.
Отдельно ловится ответ прозой «в фрагментах не найдено / нет данных», который
модель вернула с `refused=false`: при отсутствии чисел это отказ, а не факт.
Порог 0.25, потому что табличный ответ часто совпадает только с меткой строки
и одним словом заголовка.

Что дал гейт на dev: near-miss refusal 0.640→0.700 (+6 пп), overall refusal
0.828→0.849 (+2.1 пп), `unsupported_number` 0.0145→0.0072. Цена: 6 корректных
табличных ответов стали отказами, table exact 0.580→0.543; false refusal на
answerable table 3.6%→4.35% — ещё проходит гейт ≤5%, но запас исчез. Поэтому
гейт не включён в прод по умолчанию: он улучшает отказ, но режет точность
таблиц и не закрывает OOD до целевых 0.95.

На OOD гейт поймал 10 из 23 ложных ответов (0.633→0.770). Оставшиеся 14
цитируют фрагменты, где все слова вопроса есть, но ответ относится к другому
предмету: «кислород в атмосфере» цитирует отчёт о гудвиле, «минимальная оплата
труда в Германии» — российскую таблицу. Лексического покрытия для этого мало;
нужен semantic verifier (NLI/кросс-энкодер вопрос-ответ) или проверка
поддержки на уровне строки, а не чанка. Порог не ослаблен.

Артефакты: `runs/dev-gate.*`, `runs/ood.gate2.*`; `specs/prod-bench-colab.yaml`.

### OOD (61, вне корпуса; 60 в метрике)

| Метрика | Значение | 95% CI | Гейт |
|---|---:|---|---|
| refusal correct, baseline | 0.633 | [0.517, 0.750] | FAIL (<0.95) |
| refusal correct, coverage + no-data | **0.770** | [0.672, 0.869] | FAIL (<0.95) |
| refusal correct, coverage + semantic `support` | **0.902** | [0.802, 0.954] | FAIL (<0.95) |
| refusal correct, coverage + reverse `combined_mean` | **0.984** | [0.913, 0.997] | FAIL (dev false refusal 5.8%) |
| refusal correct, coverage + NLI `nli_max` | 0.787 | [0.669, 0.871] | FAIL (<0.95) |

В baseline 22 из 60 — ложные ответы. Часть ловится entity-check (`Сидней`,
`Франция`, `кислород`), часть проходит, потому что модель цитирует случайный
фрагмент и verifier видит в нём число/имя. Параметрическая память всё ещё
сильнее контекста: «азот — элемент 47», «15 миль = 24 км».

Coverage-гейт снизил ложные ответы до 14 из 61, но не закрыл OOD: оставшиеся
ответы лексически покрывают вопрос и цитируют реальный фрагмент, просто не тот,
который нужен. Это дефект проверки смысла, а не порога.

### Semantic verifier, probe (OOD)

Отдельный offline probe: reranker `ru-reranker-edge-150m` на паре
«вопрос ↔ цитируемый чанк», порог выбран только на dev (false refusal ≤5%),
OOD в настройке не участвовал. Подробности — `semantic-verifier.md`.

| Сигнал | OOD AUC (vs clean) | dev AUC |
|---|---:|---:|
| текст ответа | 0.699 | 0.813 |
| `support = min(answer, cite_max)` | **0.945** | 0.704 |
| `answer + cite_max` | 0.958 | 0.811 |

Сигнал цитат реален: `support` ловит **8 из 14** OOD-ложных ответов, OOD
refusal 0.902, clean false refusal 10/357 = 2.8%. Но этого мало для прода:
OOD 0.902 < 0.95, dev false refusal на answerable table становится 8/138 =
5.8% (добавляются 2 отказа), near-miss ловится только 5/30 (0.75). Порог не
подкручиваю. Zero-shot NLI проверен ниже и отклонён; следующий рычаг —
обученный на evidence verifier или column selector, а не ещё один
rerank-порог.

### Reverse entailment, probe (OOD)

Проверено обратное направление того же reranker: `answer -> cited chunk`.
Вопрос — поддерживает ли фрагмент именно утверждение ответа, а не только
вопрос. Подробности — `reverse-entailment.md`.

| Сигнал | OOD AUC | dev AUC | dev caught | dev FP | OOD caught | clean FP |
|---|---:|---:|---:|---:|---:|---:|
| `reverse_min` (primary) | 0.802 | 0.571 | 5/30 | 6 | 8/14 | 18/357 |
| `combined_max` | 0.944 | 0.696 | 6/30 | 6 | 13/14 | 24/357 |
| `combined_mean` | 0.941 | 0.697 | 7/30 | 2 | 13/14 | 11/357 |

`reverse_min` проходит AUC 0.80 впритык, но на рабочем пороге даёт 12/138 =
8.7% false refusal. `combined_mean` ловит 13/14 OOD (refusal 0.984), но
добавляет 2 отказа: 8/138 = 5.8%, near-miss 77/100 = 0.77. При нуле
дополнительных false refusal тот же сигнал ловит только 5/14 (OOD 0.852).
Точки, где OOD ≥0.95 и false refusal ≤5%, нет. **Отклонено как отдельный
прод-гейт.**

### NLI entailment, probe (OOD)

Проверен zero-shot multilingual NLI (`mDeBERTa-v3-base-mnli-xnli`):
`premise = цитата`, `hypothesis = ответ`. Два режима: целый чанк и
row/sentence-сегменты (7052 пары). Подробности — `nli-entailment.md`.

| Режим | сигнал | OOD AUC | dev AUC | dev caught | OOD refusal | dev false refusal | near-miss |
|---|---|---|---:|---:|---:|---:|---:|
| whole chunk | `nli_mean` | 0.634 | 0.634 | 1/30 | 0.803 | 0.080 | 0.710 |
| row/sentence | `nli_max` | 0.675 | 0.545 | 1/30 | 0.787 | 0.065 | 0.710 |

NLI ловит **1 из 14** OOD-ложных ответов и добавляет 3–4 ложных отказа.
Row-level разбиение не помогает: модель считает entailment высоким для
похожей, но неверной строки. **Отклонено.** Следующий шаг — структурный
column selector, а не ещё один NLI.

### Multi-hop (48; 47 в numeric)

| Метрика | Значение | 95% CI | Гейт |
|---|---:|---|---|
| оба документа в top-40 | 1.000 | — | PASS |
| numeric exact (оба факта) | 0.170 | [0.064, 0.277] | FAIL (<0.75) |
| numeric grounded | 0.340 | [0.213, 0.489] | FAIL |
| answered | 1.000 | — | — |
| token F1 | 0.167 | [0.124, 0.213] | — |

Retrieval находит оба документа, но answerer почти никогда не выдаёт оба числа:
отвечает на первую половину вопроса, смешивает строки или повторяет вопрос.
Планировщика декомпозиции в пайплайне нет.

### Stress (поверхностные искажения)

Retrieval, 928 искажённых вопросов (464 `-typo`, 464 `-order`), метрика по
728 вопросам с evidence:

| Срез | Recall@10 | CI |
|---|---:|---|
| typo + order | 0.8984 | [0.876, 0.920] |
| typo, table | −2.2 пп к clean | — |
| typo, fact | −1.4 пп | — |
| order, table | +0.6 пп | — |
| order, fact | 0.0 пп | — |

Падение recall в пределах 8 пп, но абсолютный гейт 0.90 не проходит так же,
как clean.

Ответы на стратифицированной выборке 120 (60 typo + 60 order):

| Метрика | Значение | 95% CI | Гейт |
|---|---:|---|---|
| Answered | 0.988 | [0.963, 1.000] | PASS |
| numeric exact | 0.472 | [0.361, 0.597] | FAIL |
| numeric grounded | 0.681 | [0.569, 0.778] | FAIL |
| refusal correct | 0.808 | [0.733, 0.875] | FAIL |
| token F1 | 0.139 | [0.104, 0.177] | — |
| numeric exact, table | 0.340 (clean table 0.484; −14.4 пп) | — | FAIL (>8 пп) |
| numeric exact, fact | 0.773 (clean fact 0.725; +4.8 пп) | — | PASS (drop) |

Поверхностный шум ломает числовые ответы сильнее, чем retrieval: таблицы
теряют 14 пп exact при падении recall на 2 пп. Сравнение не парное, но
направление совпадает с прошлым прогоном.

### Consistency (30 числовых вопросов × 3 повтора, temp 0)

| Режим | stable numeric | stable text | Гейт |
|---|---:|---:|---|
| concurrency 1 | 0.9667 | 0.9333 | PASS по numeric (0.95) |
| concurrency 2 | 0.8333 | 0.6000 | FAIL |

Причина — батчинг llama.cpp: `n_slots=4`, при одновременных запросах меняется
порядок/дробление контекста, и модель добавляет другие числа. Для прод-режима
нужен либо один слот на числовой запрос, либо детерминированная очередь.

### Load (`/ask`, Colab T4, Qwen3-1.7B-DPO, 10 запросов на уровень)

| concurrency | p50, s | p95, s | p99, s | RPS | errors |
|---:|---:|---:|---:|---:|---:|
| 1 | 9.61 | 12.65 | 12.65 | 0.101 | 0 |
| 4 | 22.49 | 47.18 | 47.18 | 0.144 | 0 |

Гейт `p95 c=4 ≤ 8 s` провален в 5.9 раза. Ошибок нет, но пропускная
способность упирается в последовательный rerank и 4 слота LLM; concurrency
почти не поднимает RPS (0.101 → 0.144). Прошлый замер на большем прогоне дал
p95 59.6 s, вывод тот же.

### OCR, 9 канонических страниц

| Движок | CER (prose) | WER | Amount recall | Table cell recall | s/page |
|---|---:|---:|---:|---:|---:|
| Unlimited-OCR 2 Q4_K_M, Colab T4 | 0.0293 | 0.0165 | 0.9872 | 0.9707 | 6.99 |
| Paddle PP-OCRv6 tiny + Cyrillic, Mac CPU | 0.2458 | 0.2682 | 0.1795 | не мерялся | 5.82 |

Paddle на двух деградированных страницах (`rotated_contract`, `scan_noise`)
даёт CER 0.81, тогда как Unlimited — 0.051/0.033. Это подтверждает выбор
`uocr2` как прод-движка. Paddle-замер сделан с выброшенными table-блоками:
полный текст с таблицами даёт CER 0.517, но эта цифра несравнима с reference
(в `text` таблиц нет). MPS для Paddle на этой сборке недоступен, поэтому CPU.

### Ablation retrieval (clean 464)

| Конфигурация | Recall@10 | Recall@40 | MRR@10 | nDCG@10 |
|---|---:|---:|---:|---:|
| hybrid + rerank, top_n=15 (prod) | 0.9059 | 0.9670 | 0.6303 | 0.6945 |
| hybrid + rerank, top_n=8 | 0.9059 | 0.9698 | 0.6303 | 0.6945 |
| hybrid + rerank, top_n=20 | 0.9059 | 0.9698 | 0.6303 | 0.6945 |
| hybrid без rerank | 0.8674 | 0.9698 | 0.6039 | 0.6632 |

Реранкер даёт +3.9 пп Recall@10 и +2.6 пп MRR@10; `top_n` на retrieval-метриках
не сказывается, потому что eval считает recall по 40 кандидатам, а `top_n`
ограничивает только контекст answerer.

## Сводка гейтов

| Гейт | Порог | Факт | Итог |
|---|---:|---:|---|
| Recall@10 clean, lower CI | ≥0.90 | 0.875 | FAIL |
| Худшая категория n≥30, lower CI | ≥0.80 | ecology 0.726 | FAIL |
| Stress drop recall | ≤8 пп | 2.2 пп | PASS |
| Stress drop numeric exact table | ≤8 пп | 14.4 пп | FAIL |
| numeric exact clean | ≥0.85 | 0.561 | FAIL |
| numeric grounded clean | ≥0.85 | 0.743 | FAIL |
| near-miss refusal | ≥0.90 | 0.580 (type refusal; all 0.894) | FAIL |
| dev table exact, row chunks | ≥0.70 | 0.406 | FAIL |
| dev near-miss refusal, row chunks | ≥0.90 | 0.730 | FAIL |
| dev отказано на answerable table, fixed contract | ≤0.05 | 0.036 | PASS |
| dev near-miss refusal, fixed contract | ≥0.90 | 0.640 | FAIL |
| dev table exact, coverage gate | ≥0.70 | 0.543 | FAIL |
| dev near-miss refusal, coverage gate | ≥0.90 | 0.700 | FAIL |
| dev false refusal answerable table, coverage gate | ≤0.05 | 0.0435 | PASS |
| OOD refusal | ≥0.95 | 0.633 | FAIL |
| OOD refusal, coverage gate | ≥0.95 | 0.770 | FAIL |
| OOD refusal, coverage + semantic support | ≥0.95 | 0.902 | FAIL |
| OOD refusal, coverage + reverse combined_mean | ≥0.95 | 0.984 | FAIL (dev false refusal 0.058) |
| OOD refusal, coverage + NLI | ≥0.95 | 0.787 | FAIL |
| dev false refusal answerable, coverage + NLI | ≤0.05 | 0.065 | FAIL |
| dev near-miss refusal, coverage + NLI | ≥0.90 | 0.710 | FAIL |
| dev false refusal answerable, coverage + reverse combined_mean | ≤0.05 | 0.058 | FAIL |
| dev near-miss refusal, coverage + reverse combined_mean | ≥0.90 | 0.770 | FAIL |
| dev false refusal answerable, coverage + semantic support | ≤0.05 | 0.058 | FAIL |
| dev near-miss refusal, coverage + semantic support | ≥0.90 | 0.750 | FAIL |
| false refusal answerable | ≤0.05 | 0.019 | PASS |
| multi-hop both docs top-40 | ≥0.90 | 1.000 | PASS |
| multi-hop both facts | ≥0.75 | 0.170 | FAIL |
| stability numeric, c=1 | ≥0.95 | 0.967 | PASS |
| stability numeric, c=2 | ≥0.95 | 0.833 | FAIL |
| p95 latency c=4 | ≤8 s | 47.2 s | FAIL |
| errors under load | 0 | 0 | PASS |
| OCR uocr2 CER prose | — | 0.029 | PASS (референс) |
| OCR uocr2 amount recall | — | 0.987 | PASS |

**Вердикт: NOT PRODUCTION-READY.** Retrieval близок к порогу, OCR-движок
силён, verifier резко улучшил заземление чисел: near-miss 0.640→0.700, OOD
0.633→0.902 (semantic) и 0.984 (reverse) ценой false refusal 5.8% на dev;
NLI — 0.787 и 1/14, отклонён. Admissible-точки нет. Answerer не выбирает нужную
строку таблицы (table exact 0.543 после гейта), не решает multi-hop (0.170), не
проходит near-miss/OOD (0.700/0.902 против 0.90/0.95), а
latency в 6 раз выше интерактивного порога. Это дефекты контракта ответа и
retrieval-представления таблиц, а не повод ослабить пороги.

## Что нужно для продакшена

Порядок — по ожидаемому эффекту на гейты, не по трудоёмкости.

1. **Выбор строки и колонки после найденного чанка, не row-индекс.** Row-level
   retrieval проверен отдельно: recall@20 0.746 (rerank 0.761) при цели 0.85 —
   **отклонён**, см. `row-retrieval.md`. Row-aware chunking без row-level отбора
   уже дал −16.7 пп (`table exact` 0.573→0.406). Нужен детерминированный выбор
   ячейки по `period`/`column_key`/`unit` внутри чанка, а не ещё один глобальный
   индекс строк.
2. **Контракт ответа: сначала доказательство, потом текст.** Для числового
   вопроса разрешать ответ только если число стоит в той же строке, что
   `row_key`/год/единица из запроса; иначе отказ. Проверка года/периода и
   row-label — детерминированная, в `lib-answer`, не промптом. Проверено:
   `type=refusal` 0.580→0.640 (+6 пп), отказов на answerable table 2.9%→3.6%;
   near-miss всё ещё 0.640, поэтому без semantic row/column selection контракт
   не годится для прода. Coverage-гейт поднял near-miss до 0.700 и overall refusal
   до 0.849, но table exact упал до 0.543, а OOD — только 0.770.
3. **OOD fail-closed.** Coverage-гейт (0.25 + no-data) дал 0.633→0.770.
   Semantic reranker — 0.902 (AUC 0.945), reverse entailment — 0.984, но только
   ценой dev false refusal 5.8%; при 0 дополнительных отказов — 0.852. NLI
   (zero-shot, whole chunk и row-level) дал OOD 0.787 и поймал 1/14; отклонён.
   Ни одна точка не проходит OOD 0.95 и false refusal 5% одновременно. Нужен
   обученный на evidence verifier или column selector, а не ещё один zero-shot
   NLI/reranker-порог. Negative tests на «Сидней/Франция/кислород/азот-47»
   остаются.
4. **Multi-hop planner.** Декомпозиция на подвопросы (temp 0), отдельный
   retrieval на каждый, проверка покрытия обоих evidence; ответ только при
   покрытии. Сейчас top-40 находит оба документа (1.000), но answerer отвечает
   на один.
5. **Модель.** Qwen3-1.7B-DPO на таблицах даёт 0.484; до продакшена сравнить
   LFM3/v10 и 4B/8B на одном dev, выбрать по numeric exact + grounded, не по
   красивым ответам. 1.7B без row-context не тянет таблицы.
6. **Latency.** Rerank батчить/кэшировать, `max_hits 8→6`,
   `max_context_chars 24000→12000`, `max_tokens 400→250`, thinking-second-pass
   только после провала verifier. Цель p95 c=4 ≤8 s; сейчас 47 s.
7. **Стабильность.** Для числовых запросов один слот/очередь либо
   `n_slots=1`; concurrency 2 ломает numeric agreement (0.833).
8. **Наблюдаемость и CI.** Логировать модель, retrieval scope, verifier drops,
   номер попытки; полный прогон с watchdog туннеля; пустой ответ = FAIL
   прогона, а не пропуск. Иначе снова получится «464 ответа», из которых 349
   пустые.

## Как поднять метрики

| Метрика | Сейчас | Реалистичная цель | Рычаг |
|---|---:|---:|---|
| table numeric exact | 0.484 | 0.75–0.85 | semantic row/column selection + evidence check; row-level индекс отклонён (recall@20 0.746) |
| fact numeric exact | 0.725 | 0.85 | 4B/8B или SFT на grounded ответах; citation-first промпт |
| numeric grounded | 0.743 | 0.90 | verifier + row context; цитировать только подтверждающий чанк |
| near-miss refusal | 0.700 | 0.90 | year/row/unit consistency 0.640 + coverage 0.700; нужен row selection и semantic fail-closed |
| OOD refusal | 0.984 | 0.95 | reverse 0.984, но dev false refusal 5.8%; semantic 0.902; NLI 0.787 отклонён |
| multi-hop facts | 0.170 | 0.75 | planner + per-subquestion retrieval + coverage gate |
| Recall@10 lower CI | 0.875 | 0.90 | fusion и rerank на уровне колонки; row-index отклонён (recall@20 0.746) |
| p95 c=4 | 47.2 s | ≤8 s | batch rerank, context/hits down, streaming, more slots |

Порядок эффекта: semantic row/column selection → контракт отказа → planner →
модель → latency. Row-level retrieval/rerank и row-aware chunking без отбора —
измеренные тупики. Менять пороги под текущие числа нельзя: это скрывает дефект, а не
лечит.

## Артефакты

Финальные:

- `sets/clean.audited.jsonl` — 464 вопроса, 364 с reference, 349 с
  `relevant_chunk_ids`;
- `runs/clean.qwen.predictions.jsonl` — 464 ответа, 0 ошибок;
- `runs/clean.qwen.rel.json`, `runs/clean.qwen.rows.jsonl` — метрики и строки;
- `runs/ood.qwen.*` — 61 ответ, 1 пустой исключён, n=60;
- `runs/multi-hop.qwen.*` — 48 ответов, n=47 в numeric;
- `runs/stress-sample.qwen.*` — 120 ответов;
- `runs/consistency.det3.json` — c=1; `runs/consistency.det2.json` — c=2;
- `runs/load.qwen.json` — c=1/4;
- `runs/dev-baseline.*`, `runs/dev-original.*`, `runs/dev-original.fix.*`,
  `runs/dev-rowchunks.*` — dev-срез row chunks и evidence contract (238 вопросов);
- `runs/dev-gate.*` — dev с coverage/no-data гейтом (238 вопросов);
- `runs/ood.gate2.*` — OOD с coverage/no-data гейтом (61 вопрос);
- `runs/row-recall.*`, `runs/row-rerank.*`, `runs/row-lexical.json` —
  row-level probe (138 table-вопросов), подробности в `row-retrieval.md`;
- `runs/semantic-probe.*` — semantic verifier (OOD/dev/clean), подробности в
  `semantic-verifier.md`;
- `runs/reverse-probe.*` — reverse entailment, подробности в
  `reverse-entailment.md`;
- `runs/nli-*` — NLI whole chunk/row-level, подробности в
  `nli-entailment.md`;
- `sets/dev-table-refusal.jsonl`, `sets/dev-table-refusal.noevidence.jsonl`,
  `specs/prod-bench-rowchunks-colab.yaml` — входные данные и спека P0/P1.

Недействительные (не использовать): `runs/clean.final.*.invalid-tunnel` —
349 пустых ответов из-за падения SSH-туннеля.
