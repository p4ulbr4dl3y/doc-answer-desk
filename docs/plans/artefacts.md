# Артефакты: что где лежит, что можно удалить, как пересобрать

Карта на 7 ноября 2026. Правило простое: **на маке не должно быть ничего, что нельзя пересобрать
из репозитория и HF за разумное время.** Всё, что этому не удовлетворяло, либо уехало на HF, либо
удалено — с командой восстановления в этом файле.

## HF: единственное место, где что-то живёт вечно

| репозиторий | тип | что внутри | зачем |
|---|---|---|---|
| `ocrrag-deep-env` | dataset | `data/{train,val}.jsonl` (deep-v2), `search-v1/` (deep-search-v1), `plain-v2-deep-window[-bal30]/`, `plain-v2-flat/plain-v2-merged-final-fixed.jsonl`, `rft/search-v1/`, `stand/*.jsonl`, `notes/*.md`, `code.tgz`, `gguf/` (риг), `pg/eval_chunks.csv.gz` | вход и выход всех обучающих прогонов; `code.tgz` собран `git archive HEAD` |
| `ocrrag-deep-stand` | dataset | GGUF трёх моделей, redacted спека, данные стенда, README с рецептом | переносной стенд (Colab/Kaggle/другая машина) |
| `ocrrag-searcher` | dataset | `refusals/*` (все отказы, разложенные по корзинам), `traces/`, `scripts/` | текущая работа по набору искателя из отказов |
| `ocrrag-lfm3-deep-search-sft` | model | все чекпойнты искателя, включая `checkpoint-140` | обученный искатель |
| `ocrrag-lfm3-deep-sft-v2` | model | все чекпойнты v1.1 (8.97 GB) | ответчик v1.1 |
| `ocrrag-lfm3-deep-lora-v2`, `-v1` | model | чекпойнты v2 и v1 | ответчики |
| `ocrrag-lfm3-plain-lora-v7`, `-plain-gguf-v7` | model | прод-plain адаптер и его GGUF (F16/Q8/Q4) | прод-ответчик |
| `ocrrag-lfm3-deep-grpo-pilot` | model | пилот GRPO | история |

Токен: `HF_TOKEN` из `~/.zshrc`, владелец `p4ulbr4dl3y`, все репозитории приватные. Забрать
каталог целиком:

```
.venv/bin/python - <<'PY'
from huggingface_hub import snapshot_download
snapshot_download("p4ulbr4dl3y/ocrrag-deep-env", repo_type="dataset", local_dir="~/deep-env")
PY
```

## Локально: только то, что нужно прямо сейчас

| путь | размер | что это | если удалить |
|---|---|---|---|
| `~/.cache/ocrrag/gguf/deep-eval/{search,v2,v11}/*-Q4_K_M.gguf` | 1.1 GB каждый | кванти для стенда (прод-артефакт) | пересобрать из адаптера за ~2 мин |
| `~/.cache/ocrrag/gguf/deep-eval/LFM3-1.7B-Q4_K_M.gguf` | 1.1 GB | база для парных сравнений | пересобрать из `LiquidAI/LFM3-1.7B` |
| `~/.cache/ocrrag/gguf/deep-eval/adapter-{search,v2}` | 0.7 GB | финальные адаптеры искателя и v2 | скачать с HF |
| `~/.cache/ocrrag/lfm3/v7-gguf/LFM3-1.7B-plain-Q4_K_M.gguf` | 1.1 GB | прод-plain, отвечает в гибриде | скачать `ocrrag-lfm3-plain-gguf-v7` |
| `~/.cache/ocrrag/stack/models` | 0.65 GB | эмбеддер и реранкер рига | скачать с HF (`giga-embeddings`, `ru-reranker-edge-150m`) |
| `~/.cache/ocrrag/pgdata` | 0.15 GB | pgvector с `eval_chunks` (37 489 чанков) | поднять из `pg/eval_chunks.csv.gz`, но CSV не грузится как есть |
| `~/.cache/ocrrag/corpus` | 1.2 GB | исходный OCR-корпус | перекачать `doc2seek-distill-ocr` |
| `~/.cache/ocrrag/sft/dataset/*` | 0.6 GB | все обучающие наборы | скачать с HF |
| `~/.cache/ocrrag/deep-trace` | 0.13 GB | трейсы, спеки, токен env-сервера | трейсы невосстановимы — **не удалять** |
| `~/.cache/huggingface/hub` | 3.7 GB | кэш базовой модели LFM3 | каждая сборка GGUF потянет 3.4 GB заново |
| `~/work/llama.cpp-conv` | 1.4 GB | исходники + `build-metal` | `labs/metal_rig.sh` перестанет работать |

## Пересобрать GGUF из адаптера

```
.venv/bin/python labs/lfm3_gguf.py \
    --adapter ~/.cache/ocrrag/gguf/deep-eval/adapter-search/lora \
    --out ~/.cache/ocrrag/gguf/deep-eval/search --quants Q4_K_M
```

Мерж 19 с, F16 26 с, Q4_K_M 30 с; F16 и `merged/` после квантования не нужны и удаляются.
Перед любым замером — паритет: `labs/deep_gguf_parity.py --limit 12` (12 точных, 0 расхождений).

## Удалено 7 ноября 2026: 27 GB из `~/.cache/ocrrag` + ~2 GB вне него

| что | сколько | почему безопасно |
|---|---|---|
| F16 всех трёх моделей | 9.9 GB | собираются из адаптеров на HF за 26 с на модель |
| `merged/` всех трёх | 9.9 GB | промежуточный каталог мержа, нужен только конвертеру |
| чекпойнты v1.1 (`adapter-v11/checkpoint-*`) | 4.0 GB | лежат в `ocrrag-lfm3-deep-sft-v2`; прод-артефакт v1.1 — это Q4_K_M, он остался |
| `colab-backup/archive` (56 снапшотов `records.jsonl`) | 2.5 GB | итоговые записи слиты в `plain-v2-merged-final-fixed.jsonl` и уехали на HF |
| `lfm3/v7-gguf/LFM3-1.7B-plain-Q8_0.gguf` | 1.8 GB | в `ocrrag-lfm3-plain-gguf-v7` |
| `v2-metal.dump`, `remote/v2-metal.dump` | 0.27 GB | дампы падений |
| `/tmp/kx-sft`, `/tmp/merge-*`, `/tmp/rft-smoke` | 1.2 GB | артефакты прогонов, код в репозитории |
| кэш HF `datasets/`, `xet/` | 0.2 GB | перекачивается |
| `llama.cpp-conv/build-m` | 0.17 GB | старый CPU-билд, риг живёт на `build-metal` |

До чистки `~/.cache/ocrrag` занимал **37 GB**, после — **9.1 GB** (замер `du -sk` до и после:
27 GB). Вместе с `build-m`, кэшами HF и `/tmp` освобождено около **28 GB**. Свободно на диске: 58 GB.

Адаптер v1.1 удалён целиком (все чекпойнты): он восстанавливается из `ocrrag-lfm3-deep-sft-v2`, а
мерили мы всегда Q4_K_M, который остался на месте.

## Что перед следующим заходом

```
bash labs/metal_rig.sh embed     # эмбеддер :8098
bash labs/metal_rig.sh rerank    # реранкер :8200
.venv/bin/python labs/deep_env_server.py \
    --spec ~/.cache/ocrrag/deep-trace/spec-fresh-mac.yaml \
    --token ~/.cache/ocrrag/deep-trace/env.token --port 9101
```

Риг-скрипт был сломан чисткой и починен (`6e44206`): он указывал на удалённый `build-m`, на порт
8090 и на флаг `--rerank`, который в этом билде отвечает 501. Рабочая связка — `build-metal`,
`:8200`, `--reranking`.

Порядок обязателен: без эмбеддера каждая строка падает `TransientError: giga: embeddings transport
error`, а стенд при этом отдаёт закэшированные вызовы и выглядит живым.

## Датасеты 9 ноября

| набор | строк | где | чем восстанавливается |
|---|---:|---|---|
| `plain-v9` | **2742** | `~/.cache/ocrrag/sft/dataset/plain-v9`, HF `ocrrag-deep-env/plain-v9` | `labs/merge_sets.py` из `plain-v8` + поставки firebat; прочитан `labs/plain_set_audit.py` (`plain-v9/audit.txt` на HF) |
| `plain-v8` | 2576 | `~/.cache/ocrrag/sft/dataset/plain-v8`, HF `ocrrag-deep-env/plain-v8` | `labs/plain_v8.py` + `labs/merge_sets.py`, корпус `:5432` |
| `plain-v8-raw` | 2576 | рядом, промежуточный | тот же сборщик до мерджа |
| `search-v9` | 1496 | `~/.cache/ocrrag/sft/dataset/search-v9`, HF `ocrrag-deep-env/search-v9` | `labs/merge_sets.py --shape search` из `ocrrag-searcher/dataset/searcher-v2`, пересобран 10 ноября (см. ниже) |
| `search-v9-truncated` | 1496 | HF `ocrrag-deep-env/search-v9-truncated` | прежняя поставка 9 ноября: кап читал несуществующее поле и вымывал `fact-elsewhere` до 11 %, 85 `stop`-строк без эталона на экране. Хранится как есть - её надо видеть, а не помнить |

Корпус для обоих — v2 `ba85939c`: он единственный, у кого есть сетка клеток (1652 таблицы,
164 117 клеток). Дамп не нужен и не хранится: `metal_chunks` уже локально на `:5432`, а
`chunk_id = sha1(document_id:order)[:16]` не зависит от текста, поэтому рендер таблиц из клеток
не ломает ни один id.

Новая поставка приходит только через мерджер:

```
python labs/merge_sets.py --shape plain --base ~/.cache/ocrrag/sft/dataset/plain-v8 \
    --extra ~/incoming/plain-batch-2 --allow-world v1 --out ~/.cache/ocrrag/sft/dataset/plain-v9
```

Примерка после мерджа - две команды, обе обязательны для `--shape search`:

```
uv run --with jinja2 --with tokenizers --with transformers \
    python labs/deep_preflight.py --dir ~/.cache/ocrrag/sft/dataset/search-v9 --shape search --window 27904
.venv/bin/python labs/search_set_audit.py --dir ~/.cache/ocrrag/sft/dataset/search-v9 \
    --db postgresql://yegor@127.0.0.1:5432/ocrrag        # PASS 4/4: identity, shape, splits, evidence
```

Для plain - так же, только своим чекером (той же формы, что требует LFM3):

```
uv run --with jinja2 --with tokenizers --with transformers \
    python labs/deep_preflight.py --dir ~/.cache/ocrrag/sft/dataset/plain-v9 --shape plain --window 25856
.venv/bin/python labs/plain_set_audit.py --dir ~/.cache/ocrrag/sft/dataset/plain-v9
```

Preflight для формы `search` строковые гейты **не выполняет** - он делегирует их сборщику
(`deep_preflight.py:379`), для формы `plain` - сборщику и мерджеру. Поэтому `PASS 9/9` сам по
себе не значит, что набору можно учить. Файл читают
`labs/search_set_audit.py` (identity из схемы тула, форма трейса, сплиты, доказательства) и
`labs/plain_set_audit.py` (метки отказов против окна, цитаты, числа цели, клетки, сплиты).
`labs/sft_lint.py` на форме `messages/target` честно отказывается (код 2) вместо того, чтобы
падать.

## Чего здесь нет и почему

* **Трейсы и спеки** (`deep-trace`) — единственный невосстановимый артефакт: их не собрать заново,
  потому что сбор идёт через живой стек и платный учитель. Копия — на HF в `ocrrag-searcher` и
  `ocrrag-deep-env/stand`, но в `deep-trace` лежит больше.
* **`spec-fresh-mac.yaml`** — содержит ключ `oc_sk_…`, режим 600, в репозиторий не попадает;
  обезличенная версия лежит в `ocrrag-deep-stand`.
