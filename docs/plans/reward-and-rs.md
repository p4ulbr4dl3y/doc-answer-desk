# План: от починенной награды к модели, которая отвечает по нужной клетке

8 ноября 2026, вечер. Рабочий план, а не отчёт: держит контекст между сессиями и говорит, что
считается «готово» на каждом шаге. Числа и грабли — `docs/experiments/2026-11-09-v2-hybrid-seam.md`,
`docs/experiments/2026-11-08-searcher-stand.md`, `docs/colab-evals.md`.

## Если читаешь это после паузы

Три факта, из которых всё следует:

1. **Награда больше не платит за чужой срез.** Дефекты No18 (`answered_without_fact = −0.75`) и No19
   (`missed_slice = −1.25`, через `cited_fragment_holds_fact`) закрыты, живой пере-прогон совпал с
   офлайн-ценой до третьего знака на двух коробках.
2. **Награда видит срез, то есть искать политикой есть что.** Лучший из N на v2-фолде: 0.354 → 0.902.
   Значит RS/GRPO — не ставка вслепую, а измеренная следующая ступень, и потолок известен.
3. **Фолда под RS пока нет, и это единственный блокер.** Набор искателя собирается, но его id — от
   прошлого индекса (дефект No20), поэтому покрытие на мире v2 мерить нельзя.

Порядок работы, если возвращаешься наутро: шаг 1 → шаг 2. Всё остальное ждёт их результата.

## Базовые числа (регресс > 2 п.п. блокирует изменение)

Награда: `fact + cited` **+2.0**, `missed_slice` **−1.25**, `refusal_when_fact_shown` **−1.0**,
`invented_citation` **−1.0**, `answered_without_fact` **−0.75**, `gave_up` **−0.5**, `uncited` −0.25.

| стенд | строк | `mean_reward` | `over_decline` | `refusal_right` | ссылки | `number_recall` |
|---|---|---|---|---|---|---|
| v2-hybrid-41 (жадно) | 41 | **0.354** | 0.310 | 0.583 | 0.610 | 0.304 |
| v1-hybrid-44 (жадно) | 44 | **0.085** | 0.741 | 0.824 | 0.227 | 0.116 |
| plain-v9 val (жадно) | 351 | 1.31 | — | — | 0.988 | 0.857 |
| потолок, лучший из N | | | | | | |
| v2, 8 семплов t=0.7 | 41 | **0.902** | 0.103 | 0.583 | 0.756 | 0.482 |
| v1, 6 семплов t=0.7 | 44 | 0.455 | 0.556 | 0.941 | — | 0.209 |
| plain-val, 2 семпла | 85 общих | 1.694 | — | — | 1.000 | 0.844 |

## Шаг 1. Закрыть No20: стенд искателя против правильного мира

**Зачем.** Без покрытия окна нет фолда, без фолда нет RS. Сейчас 135 вопросов из 269 строк дают
покрытие 0/135 не потому, что искатель плох, а потому, что мета строк несёт `source_chunk_id` из
индекса `2021b1ed` (мир v1), а стенд ходил в `ba85939c` (мир v2). Все 18 666 строк трейсов в
`~/.cache/ocrrag/deep-trace/` сняты в мире v1.

**1a. Дёшево: прогнать стенд в мире v1** (полтора часа, без GPU, только Mac).

```
bash labs/metal_rig.sh                       # :9101, eval_chunks, индекс 2021b1ed
.venv/bin/python labs/deep_rollout_eval.py \
  --rows /tmp/eval-search/v2-searcher-big/val.jsonl --endpoint http://127.0.0.1:8085 \
  --mode search --max-steps 4 --max-tool-calls 6 --url http://127.0.0.1:9101 \
  --token-file ~/.cache/ocrrag/deep-trace/env.token --out /tmp/eval-search/v1-search-val.jsonl
```

Готово, если: `coverage` (острый тест по `source_chunk_id`) стал не ноль и в пределах прошлого
стенда на 22 строках (покрытие 15/22, слепых стопов 7, `not-found` 1). Если покрытие и в родном
мире низкое — это уже про искателя, и тогда шаг 2 идёт с честно низким фолдом.

**1b. Долговечно: снять трейсы в мире v2** (несколько часов, GPU-коробка).

```
# .venv/bin/python labs/deep_traces.py --spec ~/.cache/ocrrag/searcher/spec.yaml ... (# в v2)
.venv/bin/python labs/deep_search_rows.py build --out ~/.cache/ocrrag/sft/dataset/v2-search
```

Готово, если `report.json` сборки показывает `index_hashes: ["…ba85939c…"]`. После этого старый
путь (1a) остаётся только для сравнения с прошлыми стендами.

## Шаг 2. Фолд и RS: превратить выбор награды в модель

**Зачем.** Лучший из 8 поднимает v2-фолд с 0.354 до 0.902 — значит правильный ответ модель уже
произносит, но не всегда. RS записывает выбор награды в обучение: это дешёвая половина GRPO и
проверяет ту же гипотезу.

```
# 1. фолд: окно искателя → промпт ответчика
.venv/bin/python labs/hybrid_rows.py --search-stand /tmp/eval-search/<стенд>.jsonl \
  --rows /tmp/eval-search/v2-searcher-big/val.jsonl --out /tmp/eval-search/v2-hybrid-rs.jsonl \
  --max-fragments 5 --dsn 'postgresql://yegor@127.0.0.1:5432/ocrrag' \
  --chunks-table metal_chunks --ns doc2seek-distill_uocr2-q4km-ru-v2-20261106_giga_1024_ba85939c

# 2. пять семплов при 0.7 (Mac :8083 или T4 через labs/colab/eval.sh)
for i in 1 2 3 4 5; do echo "== семпл $i =="; .venv/bin/python labs/deep_rollout_eval.py \
  --rows /tmp/eval-search/v2-hybrid-rs.jsonl --endpoint http://127.0.0.1:8083 --mode answer \
  --max-steps 4 --max-tool-calls 6 --url http://127.0.0.1:9101 \
  --token-file ~/.cache/ocrrag/deep-trace/env.token --temperature 0.7 \
  --out /tmp/eval-search/rs-$i.jsonl; done

# 3. отбор: выбор награды → completion, отсев низа, холдаут отдельно
.venv/bin/python labs/rs_select.py --fold /tmp/eval-search/v2-hybrid-rs.jsonl \
  --runs /tmp/eval-search/rs-{1,2,3,4,5}.jsonl --out /tmp/eval-search/rs/train.jsonl \
  --holdout /tmp/eval-search/rs/holdout.jsonl --rejects /tmp/eval-search/rs/rejects.jsonl \
  --val-every 4 --min-reward 0.0

# 4. SFT (Kaggle T4x2), затем merge + GGUF + пере-стенд на холдауте
DATA=<набор> LENS=27904 EPOCHS=1 ACCUM=4 LR=2e-4 RANK=16 CARDS=2 \
  NAME=plain-rs-v1 HUB=p4ulbr4dl3y/ocrrag-lfm3-plain-rs-v1 bash labs/kaggle/sft_run.sh
.venv/bin/python labs/lfm3_gguf.py --adapter <adapter> --out ~/.cache/ocrrag/lfm3/rs-gguf
```

Готово, если на **холдауте** RS-модель против жадного прогона той же модели:

* `mean_reward` выше на ≥ 0.05 **и**
* ни одна метрика из `INFORMATIVE` не хуже более чем на 2 п.п. **и**
* `over_decline` ≤ 0.20 при `number_recall` ≥ 0.40 (середина между жадным 0.310/0.304 и
  потолком 0.103/0.482).

Если RS не двигает: разница между выбором и политикой лежит в данных, а не в награде — тогда либо
GRPO (пять запросов в один шаг), либо шаг 3 обязателен до всякой политики.

## Шаг 3. Остаток в данных: жёсткие негативы

**Зачем.** Фуния отказов разложена: v2 — 16 отказов, из них **11** при эталоне в промпте; plain-val —
75 отказов, 42 с эталоном. Плюс ~10 строк, где эталона в окне нет вовсе: их не вылечит ни награда,
ни семплинг. И 3 честно ложных ответа на hybrid-22: механизм один — взята соседняя клетка.

Делать: добрать строки, где в окне лежит **правильная клетка рядом с соседней** и целевой ответ —
именно она (`missed_slice` такие уже штрафует, но штраф ≠ пример). Источник — отсев `rs_select.py`
(`--rejects`) и `deep_reward_check.py`.

Готово, если на фолде `over_decline` ≤ 0.31 **и** `number_recall` ≥ 0.40 одновременно.

## Шаг 4. Гейты: что красное и чьё

`make check` (deps → lint → arch → arch-scope → size → typecheck → test → docs-check) сейчас красный
на четырёх чужих гейтах, все старше этой работы:

| гейт | что говорит |
|---|---|
| arch / arch-scope | ARCH005/ARCH016 в `jobs_conformance/jobs_pg/jobs_store/keys_pg.py`, `session-pg/log.py:169`, `services/blobs.py:114` |
| size | `apps/api/src/ocrrag_api/keys.py: 537 lines, over 500 and not in the baseline` |
| typecheck | 17 ошибок |
| docs-check | дубли номеров ADR `0070`/`0071` |

Правило прежнее: чинить код, не линтер; baseline трогать только когда рост — это цель. Пока ни один
из них не про `labs/`, работу по награде они не блокируют.

## Шаг 5. Прод

Прод-plain сейчас на **v9 Q4_K_M** (промпт 2437 символов, sha `36a0d43a601f8318`), переключается
`TAG`-ом в `labs/fetch_prod.sh`; v7 остаётся для отката. Новая модель меняет прод только после шага 2
и только при выполненных DoD; откат — тем же `TAG`.

## Шаг 6. Гигиена, которая уже один раз стоила прогона

* `:9102` — токен теперь в файле `~/.cache/ocrrag/searcher/env.token`, а не строкой в команде.
  Стенды без него падают `HTTP 401 no token`.
* `/tmp/eval-search` не переживёт перезагрузку: ключевые `*.jsonl` (стенды, семплы, фолды) кладём в
  `p4ulbr4dl3y/ocrrag-deep-env/stand/`.
* T4 поднимать `colabx -a extra -s main-t4 up --gpu T4`, watcher — `labs/colab/watch.sh` (он же
  keepalive, второй поллер не ставить). Лимит задачи — 8 ч, `:9101` уже так и погас.
* `enable_thinking: False` в каждом экспорте, иначе модель молчит (`max-new` съедается думанием).

## Порядок и цена

| шаг | на чём | время | что разблокирует |
|---|---|---|---|
| 1a | Mac | ~1.5 ч | покрытие окна, значит фолд |
| 2 | Mac + Kaggle | ~2 ч + ночь | ответ на главный вопрос: даёт ли RS модель |
| 3 | Mac + Kaggle | сутки | остаток данных, если RS не двигает |
| 1b | T4 + Mac | ~4 ч | набор с id мира v2, сравнимый с прод-миром |
| 4, 5, 6 | — | по мере | прод и гейты |

## Чего не делать

* не семплировать дальше на plain-val: там нечего добавлять (жадно 0.857, лучший из двух 0.844);
* не лечить награду текстом промпта: добавка в системный промпт дала 9/10 ответов байт в байт;
* не трогать дубли ADR-номеров — они старше этой работы;
* не расширять окно ради отказа: cap 5/8/13 дал одинаковый `over_decline` 0.741;
* не гонять два поллера и не запускать второй SSH-мост — `HTTP 429 Already-active SSH session`.