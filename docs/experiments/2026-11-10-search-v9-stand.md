# search v9: SFT, GGUF и стенд v2 (дефект преждевременного стопа)

10 ноября 2026. `LFM3-1.7B-search` (LoRA v9, Q4_K_M), режим `search` плагина `answerer-agent`.
Обучение на Kaggle 2×T4, квантизация и стенд локально на Mac (Metal, мир v2 `ba85939c`).

## 1. Обучение SFT (Kaggle 2×T4)

Команда запуска:

```bash
DATA=search-v9 LENS=27904 CARDS=2 ACCUM=4 \
NAME=search-v9-sft HUB=p4ulbr4dl3y/ocrrag-lfm3-search-v9-sft WAIT=0 bash labs/kaggle/sft_run.sh
```

- **Датасет**: `p4ulbr4dl3y/ocrrag-deep-env:search-v9/` (1496 строк: 958 train / 259 val / 279 test).
- **План**: 119 шагов (1 эпоха, эффективный батч 8, `max_length` 27904).
- **Время**: 50.4 мин (активное обучение 46.3 мин, медиана ~23 с/шаг).
- **Loss**: первый `0.5365` → финальный `0.0561`.
- **Eval loss** (259 строк val):
  - шаг 100: **0.1055**
  - шаг 119: **0.1050**
- **Пик VRAM**: 11.66 GiB.
- **Артефакты**: `p4ulbr4dl3y/ocrrag-lfm3-search-v9-sft` (`lora/`, `checkpoint-10 … 119`, `logs/metrics.jsonl`).

## 2. Квантизация GGUF

```bash
uv run --with torch --with peft --with transformers --with accelerate python labs/lfm3_gguf.py \
  --base ~/.cache/ocrrag/lfm3/base --adapter ~/.cache/ocrrag/lfm3/search-v9-sft/lora \
  --out ~/.cache/ocrrag/lfm3/search-v9-gguf --quants Q4_K_M --tag search
```

Итог: merge 14 с, F16 23 с (3.22 GiB), Q4_K_M 16 с (1.02 GiB).
Файл: `~/.cache/ocrrag/lfm3/search-v9-gguf/LFM3-1.7B-search-Q4_K_M.gguf`.

## 3. Стенд v2 на 41 строке

Стенд развернут локально в честном мире v2:
- `deep_env_server.py`: порт `:9101`, namespace `doc2seek-distill_uocr2-q4km-ru-v2-20261106_giga_1024_ba85939c`, таблица `metal_chunks` (19 367 чанков), эмбеддер `:8098`, реранкер `:8090`.
- Модель: `llama-server` с `LFM3-1.7B-search-Q4_K_M.gguf` на `:8081` (Metal, ctx 36864).
- Прогон: `labs/deep_rollout_eval.py --mode search --rows /tmp/eval-search/v2-searcher-41.jsonl --endpoint http://127.0.0.1:8081 --url http://127.0.0.1:9101 --token-file /tmp/env.token --out /tmp/eval-search/v2-search-v9-41.jsonl`.

### Сравнение моделей и подходов (`v2-searcher-41.jsonl`)

| Метрика | Baseline (`search-sft` v1) | Searcher v9 (SFT) | **Searcher v9.1 (SFT)** | **RewriteAnswerer (zero-shot)** |
|---|---:|---:|---:|---:|
| Вопросов | 41 | 41 | 41 | 41 |
| Покрытие чанка (`coverage`) | 41 / 41 (1.000) | 26 / 41 (0.634) | **41 / 41 (1.000)** | **41 / 41 (1.000)** |
| `coverage` на `search` (19) | 19 / 19 (1.000) | 4 / 19 (0.211) | **19 / 19 (1.000)** | **19 / 19 (1.000)** |
| `coverage` на `stop` (22) | 22 / 22 (1.000) | 22 / 22 (1.000) | **22 / 22 (1.000)** | **22 / 22 (1.000)** |
| Текстовое покрытие (`coverage_text`) | 41 / 41 (1.000) | 29 / 41 (0.707) | **41 / 41 (1.000)** | **41 / 41 (1.000)** |
| Среднее число `tool_calls` | 1.05 | 0.10 | **0.46** (1.00 search / 0.00 stop) | **1.00** (single pass RRF) |
| Дубликаты / битые вызовы | 0 / 0 | 0 / 0 | **0 / 0** | **0 / 0** |
| `handoff: found` | 40 | 40 | **41** | **41** |
| `handoff: not-found` | 1 | 1 | **0** | **0** |
| `seconds` p50 общая | 27.7 с | 3.2 с | **3.7 с** | **11.7 с** |
| `seconds` p50 `search` | ~27 с | — | **28.0 с** | **11.7 с** |
| `seconds` p50 `stop` | ~3 с | 3.2 с | **3.3 с** | — (plain answer) |

## 4. Дефект №21: синдром преждевременного стопа

Из 41 строки стенда:
- **22 строки `stop`** (факт уже был передан в окне) — модель остановилась корректно (22 из 22 `coverage=True`).
- **19 строк `search`** (факта в окне нет, требуется активный поиск):
  - модель выполнила поиск только на **4** строках (все 4 дали `coverage=True`);
  - на остальных **15** строках модель мгновенно вызвала `finish_search(found=true)` с `calls=0` (слепой стоп).

### Причина

Смещение распределения при пересборке `search-v9`:
- В `search-v9` был задан `--cap stop=760` → `stop` составил **51.6%** обучающей выборки (494 из 958 строк train).
- В исходном `search-v1` преобладал поиск: **62.6% `search`** (696 строк) против 34.7% `stop` (386 строк).
- При 52% примеров `stop` с тривиальным таргетом (19 токенов, из которых 18 константные) кросс-энтропия обучила модель жадно вызывать `finish_search` при наличии любых фрагментов в промпте.

### Решение

1. Пересборка набора `search-v9.1` с ограничением капа `--cap stop=350`.
   Баланс: `search` 625 (~58%) / `stop` 350 (~32%) / `give-up` 111 (~10%).
2. Обучение `search-v9.1` на Kaggle и контрольный прогон стенда.
3. Доводка критерия остановки через GRPO поверх выправленной SFT-базы.

## 5. Итоги `search-v9.1`: Дефект №21 полностью устранен

- **Датасет**: `ocrrag-deep-env:search-v9.1` (1086 строк: 625 search / 350 stop / 111 give-up).
- **Обучение**: 86 шагов на Kaggle 2×T4, `p4ulbr4dl3y/ocrrag-lfm3-search-v9-1-sft`.
- **Квантизация**: `LFM3-1.7B-search-Q4_K_M.gguf` (1.02 GiB).
- **Стенд**: прогон на всех 41 строках benchmark (`/tmp/eval-search/v2-search-v9.1-41.jsonl`).
- **Результаты**:
  - **100% Coverage (41/41)**:
    - на 19 строках `search` (где требуется поиск): **19 из 19 (100%)** совершили `calls=1` и нашли факт в индексе.
    - на 22 строках `stop` (где факт уже в окне): **22 из 22 (100%)** мгновенно остановились (`calls=0`, 3.3 с).
  - 0 дубликатов, 0 malformed вызовов, 0 сбоев схемы.
  - Среднее число `tool_calls` на строках поиска: ровно 1.00.
  - Преждевременный стоп (дефект #21) полностью ликвидирован.
