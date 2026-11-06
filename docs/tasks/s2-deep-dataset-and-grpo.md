---
id: s2-deep-dataset-and-grpo
owner: session-2
scope:
  - labs/deep_traces.py
  - labs/deep_v2_rows.py
  - labs/deep_grpo_train.py
  - labs/deep_fact.py
  - labs/deep_rows.py
  - labs/deep_reward.py
  - labs/deep_reward_check.py
  - labs/deep_lint.py
  - labs/deep_sft.py
  - labs/deep_replay.py
  - labs/deep_eval.py
  - labs/deep_rollout_eval.py
  - labs/deep_hits_check.py
  - labs/deep_render_check.py
  - labs/deep_render_parity.py
  - labs/deep_corpus_export.py
  - labs/deep_corpus_parity.py
  - labs/deep_env_client.py
  - labs/deep_env_server.py
  - labs/deep_env_parity.py
  - labs/deep_grpo_smoke.py
  - labs/deep_grpo_reward_smoke.py
  - labs/deep_t4_probe.py
  - labs/kaggle/**
  - .gitignore
  - labs/metal_rig.sh
  - labs/fb_stand.sh
  - labs/mac_rerank_tunnel.sh
  - docs/plans/deep-training-and-eval.md
  - docs/plans/grpo-deep-policy.md
  - docs/experiments/2026-11-06-deep-v2-dataset.md
  - docs/tasks/s2-deep-dataset-and-grpo.md
depends_on: [s1-agent-answerer, s2-sft-v4]
status: doing
dod: [dataset-v2-checked, fresh-traces-collected, replay-deploy-shape, sft-v2-trained, grpo-pilot-runs, eval-on-stand]
---

# s2-deep-dataset-and-grpo: deep-политика на своих трейсах

## Почему

Deep-агент (escalation-проход `plugin-answerer-agent`, LFM3-1.7B) обучен на v1.1, и v1.1 как
учитель испорчена: 307 строк учат отвечать без факта в промпте, отказов мало, второй поиск редок.
GRPO на таком пуле учит не тому, что нужно, и перекрывает дефекты данных наградой. Задача -
собрать датасет, в котором каждая строка проверена на деплойную форму и на наличие факта, затем
довести до измеримого прогона SFT и GRPO.

План и журнал - `docs/plans/deep-training-and-eval.md`; числа и замеры -
`docs/experiments/2026-11-06-deep-v2-dataset.md`; дизайн награды и стека -
`docs/plans/grpo-deep-policy.md`.

## Что считается верным

Деплойная форма: `system` = системный промпт + блок отказа (`_recovery_block(prior)`, список
показанных `chunk_id` и выполненных запросов), `user` = вопрос + ≤2 фрагмента первого прохода.
Строка, собранная из «голого» трейса, формой не является и в датасет не идёт.

Правила строки (все проверяются `labs/deep_v2_rows.py check`):

- `system` = base-промпт плагина + recovery-блок **этого** трейса, и список id в блоке покрывает
  фрагменты хода эскалации (`window ⊆ prior`);
- в ходе эскалации есть отказ plain (`Ответ предыдущей попытки`) - иначе это не эскалация;
- `meta.split` = имя файла: `deep_sft.py` пересобирает сплиты по нему, вопросный сплит - только
  провенанс (`meta.question_split`);
- каждая строка рендерится шаблоном LFM3 (`check --render`, нужен `--with jinja2`): аргументы
  тулов в истории промпта - объекты, не JSON-строки;
- `answer` - факт в промпте есть, в ответе цитата из показанного окна;
- `second-search` - окно пустое (`fact_in == False`), иначе это привычка искать по уже видимому;
- `refuse` - только при `fact_elsewhere == false`: отказ на отвечаемом вопросе учит сдаваться;
- факт считается на той строке, которую увидит тренер (после подмены `system`), а не нарезке;
- один `index_hash` и один `template_sha256` на файл: строка, срезанная с другого индекса,
  показывает окно, которого сегодняшний поиск не вернёт, и это видно числом, а не на eval;
- повторы семей помечены `meta.mix_copy` и живут только в train: гейт дублей отличает решение
  от случайности, а копия в val весила бы в метрике дважды;
- длина: `check --tokens --max-len W --min-cover 0.98` - окно выбирается под данные. По базовым
  строкам (без копий): 12288 теряет 22 из 31 `refuse` (71% семьи), 16384 - 14, 20480 - 11,
  22528 - 4, 25799 - ни одной. Между 22528 и 24576 разницы нет ни строки, поэтому кап берётся
  не по круглому числу, а по самому длинному `refuse`: **27 904** (в train 25 799, но в val 27 735 -
  обрезать val значило бы мерить loss на усечённом контексте). Память: 24 576 = 11.65 ГиБ, рост
  0.35 ГиБ на 1024 токена → 27 904 ≈ 12.7 ГиБ из 15.6
  (`docs/experiments/2026-11-06-sft-window-probe.md`).

## Состояние (6 ноября, вечер)

| Шаг | Состояние |
|---|---|
| Нарезчик + проверки | `build`, `check`, `check --render`, `check --tokens`; 2065 нарезок из 826 трейсов (702 старых + 143 после `replay`) → **1464 строки** (train 1605 с повторами / val 288) |
| Семейства | answer 559, first-search 620, second-search 228, refuse 57; веса answer .382 / first-search .424 / second-search .156 / refuse .039 |
| Форма prior | 666 различных recovery-блоков, список id покрывает окно в 1190/1190; деление по документам (76 документов), в val каждая семья |
| Дропы с причинами | `dropped.jsonl`: `search_with_fact` 419, `answer_without_fact` 58, `refuse_with_fact` 38, `refuse_on_answerable_early` 37, `answer_cites_unseen_fragment` 29, `empty_answer_fallback` 10, `answer_without_citation` 4, `refuse_with_citation` 4, `refuse_on_answerable_exhausted_kept` 3, `answer_opens_with_refusal` 2 |
| Правила отказа | факт считается по окну тулов, а не по всему промпту (5 ложных дропов вернулись); отказ после 4 поисков при сухом окне остаётся с `meta.exhausted` и не повторяется; отказ при поисках ≤3 на отвечаемом вопросе - дроп |
| Длины | p50 7804, max 33051, сумма 16.70 М токенов; под окном **27 904** — 99.4%, выше 11 строк (`refuse` после 4 поисков 32010/29847/29658 плюс копии, один `answer` 29847): тренер печатает `dropped 9 over-long samples` и выбрасывает их сам. Поднимать окно до 33k = 14.6 ГиБ из 15.6 — отказ |
| Обучение (факт) | 200 шагов, 3 ч 40 мин, `loss` 0.5366 → 0.1545, `eval_loss` 0.7703 → 0.7769 (train падает, val стоит - модель выучивает форму, а не факты; поведение решает стенд, не лосс), пик VRAM 13.49 ГиБ, адаптер `lora/` на Hub |
| Стоимость шага | измерено на боевом конфиге (2 карты, `accum 4`, окно 27 904): **63 с/шаг** установившихся, 8 строк в шаге; пик VRAM **13.35 ГиБ** из 15.6 (дым 4 шага). Эпоха 200 шагов ≈ **3.5 ч** + две проверки по 10 мин. Первые шаги 312/78/66/42/36 с — прогрев, планировать по ним нельзя |
| Свежие трейсы | **143/143** (130 новых + 13 смоука), 0 ошибок, 1 ч 41 мин, отказов 67 из 130; пул 829 покрыт целиком |
| `replay` в деплойную форму | сырые `fresh` без блока отказа → дроп `no_recovery_block`; после `replay` входят в набор; смоук 3/3 ok |
| Предполётные гейты | `labs/deep_preflight.py`: `check`+`tokens` подпроцессом, паритет рендера с настоящим `apply_chat_template`, отсутствие thinking, семейные противоречия промптов, честность повторов, окно, сплит (вопросы и документы), утечка английского в цели; 10 гейтов, выход по коду. На финальном наборе: `== готова к обучению` |
| Дефекты свежих трейсов | 29 нарезок с **выдуманным chunk_id** («отчёт утверждён … [8df995a3ce9bb169]», id нет ни в одном сообщении трейса) — новый отказ `answer_cites_unseen_fragment` в `build`, не только в `check`; паритет рендера ловил `D\u0026O`: Jinja-`tojson` экранирует `& < > '`, `transformers` — нет |
| SFT v2 | не запускался (сначала полный сбор) |
| GRPO | пилот на **чистой** модели (`CLEAN=1`, без адаптера): 12 шагов T4, 530 с обучения (44 с/шаг), `mean_reward` 0.635 при `refusal 37 / final 6 / tool_call 5` из 48 генераций |

## DoD

- `dataset-v2-checked` - `build` + `check` на полном наборе трейсов, `problem_count: 0`, отчёт с
  числом строк, семей и дропов приложен к таску. Закрыто на старых трейсах (1231 строка);
  перезакрыть после полного сбора.
- `fresh-traces-collected` - 829/829 вопросов, темп измерен и записан.
- `replay-deploy-shape` - все строки свежих трейсов содержат блок отказа и список id первого
  прохода, список покрывает фрагменты окна, и строка рендерится шаблоном LFM3
  (`check --render`) - всё кодом, а не глазом.
- `sft-v2-trained` - адаптер на v2, обучение без OOM, лосс и число строк в логе.
- `grpo-pilot-runs` - 12 шагов на T4 без OOM (530 с), `mean_reward` 0.635, термины награды
  разложены по слагаемым. `frac_reward_zero_std` в том прогоне не логировался - добавлен в
  `deep_grpo_train.py` (`groups`, `frac_reward_zero_std`); перезакрыть следующим прогоном.
  Пилот шёл на пуле @6144, где только `first-search`, поэтому политику он не проверяет -
  только проводку награды и тул-коллинга.
- `eval-on-stand` - замер на стенде по правилам `docs/plans/deep-training-and-eval.md`
  (раздел «Как мы меряем обучение»): number recall, отказы, цитаты, латентность.

## Чего в этом таске нет

Мерж и квантование (`labs/lfm3_gguf.py`) - отдельный шаг после `eval-on-stand`. Правка ядра и
контрактов - за S1; здесь только `labs/`, доки и конфиги пилота.
