# GRPO для deep-политики: дизайн

План обучения второго прохода (`answerer id=deep`) после отказа primary: чем он отличается от
SFT и что может его убить. Статусы: `[К]` - проверено по коду, `[Д]` - по документации/карте
модели (ссылки в конце), `[Н]` - не проверено, нужен замер.

Состояние на 6 ноября, вечер: пул, который реально грузится, - v2 (`labs/deep_v2_rows.py`), а не
v1.1. Длины промптов измерены токенизатором LFM3 по рендеру: p50 9251, p90 16884, max 28795,
окно SFT 24576. Пилот проведён **на чистой модели** (`CLEAN=1`, без адаптера): 12 шагов, 530 с
(44 с/шаг при капе 6144), `mean_reward` 0.635 - но `refusal 37 / final 6 / tool_call 5` из 48
генераций, то есть база отказывает вместо поиска и награда это оплачивает. Пул @6144 весь
`first-search`, поэтому политику этот прогон не проверяет - только проводку награды. Боевой
промпт 16k стоит ~100 с на шаг (300 шагов ≈ 9 ч, дневная квота - 30 ч). Числа -
`docs/experiments/2026-11-06-deep-v2-dataset.md`, журнал - `docs/plans/deep-training-and-eval.md`.

## Что мы обучаем и зачем

Задача: по вопросу и показанному primary-окну решить, что делать дальше - искать другими словами,
ответить по найденному или отказаться. Метрика одна - `fact_rate` на answerable-подмножестве dev:

```
fact_rate = |{q : fact_in(answer, reference) AND cited ∩ evidence ≠ ∅}| / |answerable|
```

`evidence` - чанки, в *отребёндеренном* тексте которых лежит факт: ответ, совпавший с эталоном без
подтверждающей цитаты, метрику не двигает, и это отделяет «нашла» от «угадала» `[К]`
(`sft_build.py:fact_in`). SFT дал политику (2 шага, 1.43 поиска на трейс) `[К]`; GRPO нужен там,
где SFT имитирует, а не оптимизирует: цена поиска, отказ на границе и доля отказов из teacher-а.

## Модель: что важно из карты LFM3

- 1.73B, 24 слоя (13 gated short conv, 5 sliding-window attention, 6 global), контекст 256K,
  словарь 128k `[Д]`.
- Сэмплинг карты `0.1/50/1.1` (temp/top_k/rep) `[Д]` для RL не годится: группа не различается;
  роллауты - `temperature=1.0`, продовый сэмплинг остаётся 0.1.
- `enable_thinking=True` по умолчанию, False «inconsistent» `[Д]`; наш ответчик служит с False
  `[К]`, значит и роллауты с False. `preserve_thinking=False` вырезает reasoning прошлых ходов
  (`keep_thinking = preserve_thinking or loop.index0 > last_user_index` `[К]`), поэтому при
  `FORCED_FINAL_PROMPT` ранние ходы рендерятся иначе. Флаг - в строке датасета.
- `function.arguments` обязан быть mapping, иначе `raise_exception` `[К]`
  (`chat_template.jinja:57`); `response_template` в токенайзере разбирает
  `<tool_call><function=...>` `[К]`, на этом стоит tool-loop TRL `[Д]`.
- LoRA по карте r=32/alpha=64/dropout 0 `[Д]`, у нас SFT r=16/alpha=2r/dropout 0.05 `[К]`; берём
  r=16/alpha=32, чтобы `disable_adapter()` давал корректный reference.
- GRPO-рецепт Liquid (108 инструментов, A100): `lr=1e-5`, `beta=0.04`, `temperature=1.0`,
  `num_generations=8`, `max_completion_length=256`, batch 2 x accum 16, `constant_with_warmup`,
  `warmup_steps=5`, `max_steps=150` `[Д]`; всё, кроме `max_completion_length`, - отправная точка.
- Модель не для сложного многошагового reasoning `[Д]`: отсюда 2-3 хода и жёсткий лимит.

## Промпт-сет

Источник: `~/.cache/ocrrag/deep-trace/deep-rows.jsonl` (829 строк) плюс `hits` и `refusal_text` из
plain-строк, по которым собраны трейсы `[К]` (`deep_traces.py:deep_only`):

```json
{"id": "...", "query": "...", "split": "train|val|test", "category": "refusal|refusal-empty",
 "reference": "38,7", "document_id": "...",
 "prompt": [{"role": "system", "content": "..."}, {"role": "user", "content": "..."}],
 "tools": [{"type": "function", "function": {"name": "search_documents", "...": "..."}}],
 "chat_template_kwargs": {"enable_thinking": false}, "index_hash": "...", "pipeline_hash": "...",
 "spec_sha256": "...", "evidence_chunk_ids": ["..."], "initial_hit_ids": ["..."]}
```

- `evidence_chunk_ids` - чанки, где `fact_in(text, reference)` истинно, причём текст взят
  **после** `format_hits(max_chars=2400)`: факт за 2400 символов модель не видит `[К]`
  (`tools.py:run_search`, `answerer.py:_render_tool`). Считается офлайн. Answerable-строка без
  evidence-чанка переводится в `refusal-empty` или выбрасывается.
- `prompt` - готовые байты тем же кодом, что и трейс (`select_hits` + `user_message` +
  recovery-блок) `[К]`: правка `format_hits` не должна тихо менять распределение.
- `index_hash`/`pipeline_hash`/`spec_sha256` - среда падает на старте, если `Pipeline.build` дал
  другой `index_hash`.

Контекст промпта: p50 4895, p90 10461, max 27378 токенов при `max_length=16384`: 2% строк дропаются
по лимиту, поэтому в RL-набор они не попадают `[К]`.

Детерминизм: сплит по `document_id` (`sft_build.split_of`, 80/10/10) `[К]`, `test` не трогаем, дедуп
по `normalize_query`, порядок по `sha256(query|turn)` `[К]`; `refusal-empty` в батче - 25% ± 5 п.п.

## Среда

Исполняет `tool_call` серв, но текст наблюдения обязан быть байт-идентичен продовому, поэтому среда
**импортирует**, а не переписывает:

| Что | Откуда | Почему именно это |
|---|---|---|
| схема инструмента | `tools.search_tool(max_k=6, max_queries=3)` | тот же dict, что уходит в серв `[К]` |
| исполнение поиска | `tools.run_search` | внутри `format_hits`, `cut_at_boundary`, `EMPTY_RESULT`, fresh/repeats `[К]` |
| retrieval | `Pipeline.build(spec)` + `build_registry(smoke=False)` | `search_many` с RRF и `exclude` живёт в core `[К]` |
| начальное окно | `lib_answer.select_hits` + `user_message` | тот же рендер, что у primary/deep `[К]` |
| системный промпт | байты из строки `prompt` | recovery-блок уже внутри |

Лимиты - из `configs/experiments/replay-giga-deep-trace.yaml`: `max_steps=4`, `max_tool_calls=6`,
`max_tool_calls_per_step=2`, `max_stalled_steps=2`, `search_k=6`, `max_initial_hits=2`,
`max_hit_chars=2400`, `max_tool_result_chars=16000`, `max_citations=5` `[К]`; менять их нельзя -
политика обучится на бюджет, которого нет в проде.

Байт-идентичность ловит конформанс-тест: на 20 трейсах teacher-forcing по `tool_calls` сравнивает
`sha256(observation)` с `messages[i]["content"]` (холодный и горячий кэш); тест в `make check`; ключи кэша - байты:

```
K_fuse  = sha256("v1" | index_hash | rerank_rev | anchor_norm | sort(normalize_query(q)) |
                 k | sort(document_ids))          -> chunk_id после RRF, до exclude
K_score = sha256("v1" | rerank_rev | upstream_host | anchor_norm | chunk_id | sha256(text)) -> float
```

`exclude` применяется **до** реранка `[К]` (`pipeline_retrieval.py:118`), поэтому один набор запросов
с разным `seen` даёт разные окна. Кэшируем `fused` (от `exclude` не зависит) и `score` (только
anchor, чанк, хост); окно воспроизводится точно: `exclude` -> сортировка по кэшированным score.
Рерэнкер сортирует `(-score, chunk_id)` `[К]`; `upstream_host` в ключе обязателен: CPU и Metal
расходятся на ~0.01 логита `[К]` (`labs/rerank_split.py`), а `sha256(query)` держит вопрос на хосте.

Инвалидация: `index_hash`/`pipeline_hash` меняют `K_fuse`, веса реранкера - `rerank_rev =
sha256(gguf)`, `max_hit_chars` - только `evidence_chunk_ids`. TTL нет, LRU, 200k пар score (~15 MB);
стоимость поиска (5 x 8 документов `[К]`): 4.5 с при 8.8 docs/s (Mac), 2.25 с при 17.8 (два Mac),
20 с на firebat CPU (1.8-2 docs/s) `[К]`, то есть 57k поисков на 5k вопросов при K=8 - 36 ч реранка.

## Награда

Обозначения: `a = fact_in(final_text, reference)`; `C` - цитируемые id (regex `\[([0-9a-f]{16})\]`);
`S` - всё показанное; `F` - `evidence_chunk_ids`; `N` - число поисков; `trunc` - финал обрезан по
`max_completion_length`; `refused` - по правилу `parse_verdict`.

| Компонент | Формула | Вес | Зачем |
|---|---|---|---|
| terminal, answerable | `+1.0`, если `a ∧ C∩F∩S ≠ ∅` | 1.0 | ответ подтверждён цитатой из evidence |
| terminal, answerable | `-1.0`, если `refused` | 1.0 | over-decline - дорогая ошибка |
| terminal, answerable | `0.0` иначе (неверно или «угадал без цитаты») | - | угадывание не оплачивается |
| terminal, empty | `+1.0` если `refused ∧ N≥1`; `+0.2` если `refused ∧ N=0`; `-1.0` если ответил | 1.0 | отказ требует попытки `[К]` (`refusal_without_search`) |
| evidence precision | `+0.2 · \|C∩F\| / max(1,\|C\|)`, только при `+1.0` | 0.2 | пять чужих чанков вокруг одного невыгодны |
| search shaping | `-0.05 · min(3, max(0, N-1))` | 0.05 | 1.43 поиска - норма `[К]`, 4 - уже цена |
| truncation | `-0.3`, если `trunc` | 0.3 | обрезанный финал не читается |
| invented id | `-1.0`, если `∃c∈C: c∉S` | 1.0 | id, которого модель не видела - баг |

Диапазон `[-2.45, +1.2]`. Три решения:

1. «Правильный ответ из неверной цитаты» - `0.0`, потому что `C∩F = ∅`; проверяется `fact_in` по
   тексту чанка, а не вхождение числа: `38,7` из соседней графы проходит матч и не проходит `fact_in` `[К]`.
2. `refusal-empty` требует поиска: отказ без вызова - `+0.2`, иначе политика выучит «отказаться
   сразу» как дешёвый способ закрыть вопрос.
3. Длины в награде нет: её регулируют `loss_type="dr_grpo"` и жёсткий `max_completion_length`; штраф
   за токены учит обрывать цитату. `beta=0.04` `[Д]` держит близость к SFT-политике: с LoRA
   reference - тот же адаптер с выключенным адаптером, второй копии в памяти нет.

## Роллауты и бюджет

`K=8` (`num_generations`), `max_completion_length=1024`, `temperature=1.0`, `top_p=1.0`,
`per_device_train_batch_size=8` (одна группа на устройство), `gradient_accumulation_steps=4`
(4 вопроса на шаг оптимизатора); `max_tool_calling_iterations` не используется - цикл свой.

Роллаут `[К]`: 2.43 хода (1 финал + 1.43 поиска), ~11.9k токенов префилла (каждый ход перечитывает
историю заново, KV-кэш не переиспользуется) и ~0.4k токенов генерации.

| Сценарий | Генерация | Обучение | Реранк (2 Mac) | Итого |
|---|---|---|---|---|
| 5k вопросов, K=8, 1 эпоха, T4-класс (P=3k, D=100 tok/s `[Н]`) | 40k x 7.6 с = 85 ч | 87 ч | 36 ч (параллельно) | ~172 ч |
| то же, vLLM colocate (P=20k, D=1000 `[Н]`) | 40k x 1.3 с = 15 ч | 87 ч | 36 ч | ~102 ч |
| 829 вопросов (реальный сет), K=8, 1 эпоха | 6632 x 7.6 с = 14 ч | 14 ч | 6 ч | ~28 ч |
| 829, K=8, 2 эпохи, completion cap 384 | 2 x 7 ч | 2 x 14 ч | 2 x 3 ч | ~48 ч |

`GPU_h = R·(11.9k/P + 0.4k/D) + R·6.5k·30 GFLOP / 25 TFLOPS`; `P` и `D` - единственные
непроверенные числа в таблице, их даёт шаг 0 (20 минут на целевой карте).

- `D < 100 tok/s` и нужен 5k - K=8 не влезает в неделю: K=4 (5k - 86 ч) или вторая карта.
- Кэш ниже 35% - 36 ч реранка превращаются в 55 ч; если 8 роллаутов дают 8 разных наборов
  запросов, политика не сошлась, и шаг SFT на тех же строках дешевле GRPO с нулевым кэшем.
- `frac_reward_zero_std > 0.6` - все 8 роллаутов с одинаковой наградой, группа не даёт градиента;
  меряем на 200 вопросах до прогона.

Эпохи: 1 на 829 вопросах, eval каждые 25 шагов; максимум 2, иначе переучивание тех же групп.

## Стек

**TRL 1.17.1, штатная одноходовая генерация, промпт отрендерен в датасете; LoRA r=16/alpha=32.**

`rollout_func` на этой версии нерабочий - три расхождения по форме батча подряд, каждое
самостоятельный тупик `[К]`:

1. `_generate` строит `per_prompt_tools` длиной `len(prompts)` и индексирует по номеру
   завершения (`len(prompts) * num_generations`) - `IndexError`, `grpo_trainer.py:2334`;
2. `_calculate_rewards` заводит `zeros(len(prompts))`, а `completions` приходит по одной на
   завершение - «returned 4 rewards, but 2 were expected»;
3. `advantages` выходит по одной на промпт, а `prompt_ids` - по одной на завершение, и
   `shuffle_sequence_dict` переставляет 2 строки индексом на 4 - device-side assert без имени.

Поэтому: `apply_chat_template(..., tools=SEARCH_TOOL, add_generation_prompt=True)` делается
**один раз при сборке датасета**, в датасет кладётся строка. TRL не рендерит и не выводит схему,
`tools=` и `response_template` не участвуют, а вызов инструмента исполняется в награде - там же,
где он будет исполняться в пилоте. Промпт байт-в-байт тот, что отдаёт серв: шаблон и `tools`
берутся из тех же строк датасета.

Проверено на T4: шаг 13.9 с на 2 промптах по ~2k токенов, `G=2`, `max_completion_length=64`,
пик **6.06 ГБ** `[К]`. Свободной памяти хватает и на `G=8`: на этом пути TRL считает логиты
только по токенам завершения (`logits_to_keep`, `grpo_trainer.py:2620`), и тензора
`батч × токены × 128k` не возникает - он был побочным эффектом пути `rollout_func`.

Отклонённые альтернативы:

- `tools`/`environment_factory`: схема выводится из сигнатуры Python-функции, а серв рендерит
  `<tools>` из нашего dict `SEARCH_TOOL` `[К]` - другой системный промпт, другой эксперимент.
- `rollout_func`: см. три дефекта выше.
- Префикс-сохранность: TRL сам проверяет её и при нарушении **подменяет шаблон** `[Д]`. Рендер в
  датасете снимает вопрос: тренер видит обычную строку. Инвариант всё равно проверяется офлайн -
  `labs/deep_render_check.py` требует `full.startswith(prompt)` на всех 854 строках `[К]`.
- **verl**: multi-turn есть (`multi_turn.enable`, `format: hermes`, `tool_schema`) `[Д]`, но
  rollout только через SGLang/vLLM, `lfm3` не подтверждён `[Н]`, а delta-токенизация опирается на
  `config.json.model_type`, которого у LFM3 нет `[Д]`; для 1.7B LoRA на одной карте - Ray+FSDP ради ничего.
- **OpenRLHF**: не разбирал, признака tool-среды для custom-формата не нашёл `[Н]`. **Свой
  GRPO-loss**: переписывать клиппинг, KL-аппроксиматор и группировку - лишний риск.

## Протокол проверки

166 вопросов val (сплит по документам) и 166 test, серв тот же, сэмплинг продовый (temp 0.1,
top_k 50, rep 1.1), `max_tokens=1024`.

| Метрика | База | Порог |
|---|---|---|
| `fact_rate` (главная) | SFT deep-v1 | `Δ ≥ +3 п.п.` на val, `Δ ≥ 0` на test, парный bootstrap |
| over-decline (отказ на answerable) | SFT | `≤ +2 п.п.` |
| silent answer (ответ на empty) | SFT | `≤ +1 п.п.`, рост - блокер |
| `citation_validity` (все id из `S`) | 1.000 | `= 1.000`, иначе баг |
| `tool_parse_rate` (`parse_response` не пуст) | 0.99+ | `≥ 0.995` |
| поисков на вопрос | 1.43 | `≤ 2.0` |

n=166 даёт 95% ДИ ±7 п.п.: решение - по парному бутстрапу или после расширения val до ≥300.

GGUF Q4_K_M:

- Ветки A - merged fp16/BF16, B - Q4_K_M, один build llama.cpp с LFM3, `--jinja`, `n_ctx 16384`,
  одинаковый сэмплинг и seed; sha256 шаблона из GGUF обязан совпасть с `chat_template.jinja` `[К]`.
- Смоук: двухходовой запрос с assistant-`tool_calls` обязан вернуть `200`,
  `finish_reason="tool"` и `<parameter=queries>`. Ловушка: llama.cpp пробует шаблон с `arguments`
  как JSON-строкой, LFM3 на строку делает `raise_exception` `[К]`, и вызов уезжает в `content` `[Д]`.
- B блокируется, если `tool_parse_rate < 0.99`, `fact_rate` падает на 2 п.п. или `silent answer`
  вырос хоть на п.п.

## Проверено на T4 и на живых данных

Мелочи, которые стоят часа отладки, потому что выглядят как разные ошибки.

| Что | Факт | Как проверено |
|---|---|---|
| батч и группа | `per_device_train_batch_size` должен делиться на `num_generations`: TRL 1.17 считает `generation_batch_size` из него и падает с `generation_batch_size (2) must be divisible by num_generations (4)` | запуск smoke, `grpo_config.py:1149` `[К]` |
| torchao | образ Colab несёт torchao 0.10, peft 0.21 требует >0.16 и падает в `dispatch_torchao` при создании LoRA; лечится `pip uninstall -y torchao`, тогда `is_torchao_available()` возвращает `False` | smoke на T4 `[К]` |
| цели LoRA | все девять (`q/k/v/o_proj`, `in_proj`, `out_proj`, `w1..w3`) в LFM3-1.7B - `nn.Linear`, 154 линейных слоя в модели | обход `named_modules()` на T4 `[К]` |
| длина deep-сэмплов | p50 2764, p90 8570, max 27 052 токена; **13 строк (1.6%) больше 16384** | токенайзер LFM3 на 814 train-строках `[К]` |
| гейт под окно | 15 из 307 трейсов собраны с `search_k=8` и отброшены как `config_drift`: учить окно, которого серв не отдаёт, нельзя | `deep_sft.py:judge` `[К]` |
| награда | tool_call 269/401 находит факт (67%), final mean 1.66 при 12% нулей, 13 отказов при видимом факте | `deep_reward_check.py` на 307 трейсах `[К]` |
| `fact_in` на фразах | доля 0.5 пропускала отказ «нет сведений о классах герметичности» на ссылку «с первым классом герметичности»; для ссылок без чисел доля 0.8 и стем 4 буквы | 17 новых тестов `[К]` |

Строки длиннее `max_length` тренер **отбрасывает**, а не обрезает (`lfm3_sft.py:length_report` →
фильтр), поэтому окно 16384 стоит 1.6% датасета, а не молчаливой потери системного промпта.


### Память и форма тензоров на T4

Группа упирается не в активации, а в логиты: форвард материализует их по всем токенам
последовательности, а словарь LFM3 - 128k, то есть `батч × токены × 128000 × 4 байта`.
16 завершений по 3.4k токена просят 28.24 ГиБ одним тензором - это ровно тот OOM, который
случился первым. Отсюда потолок: на 15 ГБ при загруженной модели свободно ~7 ГБ, значит в
форварде должно быть не больше ~13k токенов, а p50 промпта - 2764, p90 - 8570:

- `G=8` на T4 не поднимается даже на медиане (22k токенов), `G=4` живёт на коротких промптах
  и падает на длинных;
- пилот на `G=8` требует карту на 24 ГБ (`L4`) или короче окно;
- `beta>0` удваивает форвард (референс), поэтому в смоуке `beta=0`, а форма смоука - короткие
  строки, а не первые попавшиеся.

Вторая дырка в TRL 1.17.1, после `per_prompt_tools`: на пути `rollout_func` тренер не
размножает `prompts` по группе, а `_calculate_rewards` (`grpo_trainer.py:1662`) заводит
`zeros(len(prompts))` - на 2 промпта и 4 завершения приходит «returned 4 rewards, but 2 were
expected». Лечится подклассом на десять строк: повторить `prompts` до `len(completions)`,
награда остаётся по одной на завершение.

Убивать зависшую джобу по `pid` из `/content/.colabx/jobs/<name>/pid` нельзя: файл указывает не
на тот процесс, и следующая джоба падает с OOM уже **на загрузке модели**, потому что прошлая
держит 12.3 ГБ. Правильно - `pgrep -f "script[.]py"`, `kill -9`, и убедиться, что
`nvidia-smi` показывает 0 МиБ, прежде чем запускать следующую.

## Риски и что их ловит

| Риск | Признак | Ловушка |
|---|---|---|
| reward hacking «цитируй всё» | среднее `\|C\|` на верный ответ растёт >1.5x | precision-бонус при `max_citations=5` |
| reward hacking «ищи пока не найдёшь» | `N` растёт, `fact_rate` нет | shaping `-0.05/поиск`, лимит 6 |
| коллапс отказов | over-decline +5 п.п. три eval подряд | 25% empty в батче, `-1.0` за отказ на answerable |
| дрейф длины | `completions/mean_length` +30% | `dr_grpo`, cap 1024, alarm |
| дрейф формата tool-call | `tool_parse_rate` < 1.0 | prefix-инвариант на каждом ходе, eval каждые 25 шагов |
| недетерминизм реранка | разные окна на повторе | `upstream_host` в ключе score, роутинг по `sha256(query)` |
| стоимость реранка | hit rate < 35% | K=4 или пауза до SFT-догрева |

## Открытые вопросы

1. Пройдёт ли LFM3 XML через `parse_response` на 200 генерациях: regex параметра нежадный до
   следующего `<parameter=`, а `queries` содержат переводы строк `[Н]`.
2. Обслуживает ли llama.cpp deep-политику с историей `tool_calls` `[Н]`. Блокер деплоя.
3. Реальный hit rate кэша: насколько 8 роллаутов повторяют формулировки; замер на 200 вопросах `[Н]`.
4. Насколько Q4_K_M сохраняет формат: числа в параметрах и устойчивость XML `[Н]`.
5. Есть ли сигнал в группе: `frac_reward_zero_std` на пилоте; если > 0.6, GRPO не начнётся.
6. Ложные отрицания `fact_in` на обрезанных окнах: доля верных ответов без evidence, меряется на
   132 SFT-сэмплах `[Н]`.
7. `P` и `D` на целевой карте: без них бюджет - арифметика, а не план `[Н]`.

## Источники

1. `[Д]` Карта LFM3-1.7B: huggingface.co/LiquidAI/LFM3-1.7B (сэмплинг, шаблон, tool calling;
   README проверен целиком).
2. `[Д]` Liquid: docs.liquid.ai/lfm/fine-tuning/trl; cookbook `lfm3_grpo_with_trl.ipynb`.
3. `[Д]` TRL: huggingface.co/docs/trl/grpo_trainer; `trl/trainer/grpo_trainer.py` (main, v1.16.0):
   `rollout_func`, `environment_factory`, `tool_mask`, `is_chat_template_prefix_preserving`.
4. `[Д]` verl: verl.readthedocs.io/en/latest/sglang_multiturn/multiturn.html.
5. `[Д]` llama.cpp: github.com/ggml-org/llama.cpp/blob/master/docs/function-calling.md; коммит
   `unsloth/GLM-5.3@05cd131` о пробе шаблона с `arguments` как JSON-строкой.
6. `[К]` `answerer_agent/{answerer,tools,settings}.py`, `lib-answer/.../messages.py`,
   `core/.../pipeline_retrieval.py`, `labs/{deep_traces,deep_sft,lfm3_sft,rerank_split}.py`,
   `configs/experiments/replay-giga-deep-trace.yaml`, `chat_template.jinja`.
