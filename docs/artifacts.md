# Артефакты: где лежит и как вернуть

Правило: **на маке только то, что обслуживается**. Всё остальное опубликовано, и каждый удалённый
файл восстанавливается скачиванием или одной командой пересборки, а не заново потраченным GPU.

## Что остаётся на диске (Mac MLX стенд)

На маке только то, что обслуживает стенд `configs/pipeline/mac-mlx.yaml`. Все четыре
сервера — MLX/Metal, llama.cpp локально не нужен.

| путь | размер | зачем |
|---|---|---|
| `~/.cache/ocrrag/mlx/giga-embeddings-480m-mlx-q8` | 0.5 GiB | эмбеддер, `:8098` (`labs/mlx_servers.py embed`) |
| `~/.cache/ocrrag/mlx/ru-reranker-edge-150m-mlx` | 0.3 GiB | реранкер, `:8090` (`labs/mlx_servers.py rerank`) |
| `~/.cache/ocrrag/mlx/Qwen3-1.7B-MLX-8bit` | 1.8 GiB | ответчик plain и rewrite, `:8081` (`mlx_lm.server`) |
| `~/.cache/huggingface/hub/models--mlx-community--Unlimited-OCR-2-4bit` | 2.4 GiB | OCR VLM, `:8099` (`labs/mlx_servers.py ocr`) |
| `~/models/gguf/tokenizer-giga.json` | 11 MiB | токенизатор эмбеддера: по нему чанкер считает `max_tokens`, его требует `tokenizer_path` в спеке |
| `~/.cache/ocrrag/mlx/logs`, `run` | <1 MiB | журналы и pid'ы стенда |
| `~/.cache/ocrrag/eval/*.jsonl` | 18 MiB | замеры, на которых стоят числа в доках |

Ответчик — `lmstudio-community/Qwen3-1.7B-MLX-8bit` (в кэше имя каталога без автора).
Параметры сэмплинга в спеке — ровно non-thinking рекомендация карточки Qwen3:
`temperature 0.7`, `top_p 0.8`, `top_k 20`, `min_p 0`. `presence_penalty` не ставится:
карточка разрешает 0…2 только как лекарство от бесконечных повторов и предупреждает о
смешении языков и падении качества, а ответчику нельзя терять повторяющиеся `[id]`.
`mlx_lm.server` не реализует `response_format`, поэтому на этом стенде `json_verdict: true`
(форма просится в промпте, `JSON_INSTRUCTION`), а `json_schema: false`. Провайдер, который
схему отверг, всё равно даёт `PermanentError`; гарантия «отказ — поле» (ADR-0113) держится
прод-стеком на llama.cpp с грамматикой.

Чанкер считает бюджет по `tokenizer-giga.json` (словарь эмбеддера), а не по
`chars_per_token`: на нашем корпусе Giga даёт 3.7-4.3 символа на токен, ответчик Qwen3 —
2.6. Файла нет - чанкер отказывается стартовать.

**Корпус стенда - четыре загрузки, а не `data/corpus`.** В `data/corpus` лежат синтетические
фикстуры бенча (`contract_table_ru.pdf` и прочие, 388-1635 символов на файл); корпус стенда -
это `i.webp` (таблица продуктов), `worddavff2e...png` (ABC/XYZ по продажам),
`Dogovor-_-PAYP_PRAYS.pdf` (поставка) и `obrazec-dogovor-1-2024-12-width961.jpg.webp`
(аренда), загруженные через API. Оригиналов на диске нет: загрузка стейджится и удаляется,
в базе остаются текст и метаданные. Поэтому эти 17 чанков нарезаны **старым** коэффициентом
`chars_per_token: 4.0` и пересчитать их нечем - для честной нарезки новой настройкой нужно
загрузить файлы заново. Namespace при этом несёт хэш текущей спеки
(`mac_docs_v1_giga_1024_1611ca68`), это осознанная правка `ns` в шести таблицах, а не
следствие переиндексации.

Поднять/проверить стенд одной командой:

```bash
bash labs/mlx_rig.sh check     # что из четырёх серверов поднято
bash labs/mlx_rig.sh up        # поднимет недостающие
```

## Что удалено с мака (и чем возвращается)

Ответчики на LFM3 (`v7`–`v10-clean`, GGUF и merged-веса) удалены 2026-11-14: стенд перешёл на
Qwen3-1.7B-MLX-8bit, а place на диске занимали 9.3 GiB. Адаптер `v10-clean` лежит на хабе целиком
(`p4ulbr4dl3y/ocrrag-lfm3-plain-v10-clean-sft`: `adapter_model.safetensors` + чекпоинты), поэтому
GGUF пересобирается из него одной командой, а не новым SFT:

```bash
hf download p4ulbr4dl3y/ocrrag-lfm3-plain-v10-clean-sft --local-dir /tmp/lfm3-lora
# merger LoRA в LFM3-1.7B + convert_hf_to_gguf.py -> Q4_K_M / Q8_0
```

История замеров этих ответчиков осталась в `docs/experiments/2026-11-09-plain-v9-sft.md` и
`2026-11-10-plain-v10-sft.md`.

## Где что опубликовано

| артефакт | репозиторий | что внутри |
|---|---|---|
| адаптер v7 (лучший `checkpoint-280`, шаг 275, eval 0.21152) | `p4ulbr4dl3y/ocrrag-lfm3-plain-lora-v7` | адаптер в корне + карточка + 35 чекпоинтов |
| кванти v7 | `p4ulbr4dl3y/ocrrag-lfm3-plain-gguf-v7` | Q8_0, Q4_K_M, F16 |
| адаптер v9 (264 шага, eval 0.1258) | `p4ulbr4dl3y/ocrrag-lfm3-plain-v9-sft` | `lora/` + чекпоинты 10…264 |
| кванти v9 | `p4ulbr4dl3y/ocrrag-lfm3-plain-gguf-v9` | Q4_K_M, Q8_0, F16 |
| стендовый риг (модели + корпус + спек) | `p4ulbr4dl3y/ocrrag-deep-stand` (dataset) | `gguf/LFM3-1.7B-{,-v2-,-v11-}Q4_K_M.gguf`, `env/spec-stand.yaml`, `env/eval_chunks.{sql,csv.gz}`, `data/val-*.jsonl` |
| корпус v2 и его индекс (namespace dump + eval sqlite + 60 PDF) | `p4ulbr4dl3y/ocrrag-plain-corpus-v2` (dataset) | `artifacts/namespace_plain_corpus_v2.dump` (56 MiB, `rv2_chunks*` 7200 чанков), `artifacts/{embed,rerank}.sqlite` (30 MiB кэши eval), `raw/pdf/*.pdf` (60 исходных PDF, 103 MiB) |
| среда стенда и его окна | `p4ulbr4dl3y/ocrrag-deep-env` (dataset) | `gguf/edge150m-Q8_0.gguf`, `gguf/parts/emb-part-00…08`, `stand/hybrid-trained.jsonl`, `plain-v9-trl/*` (SFT-экспорт: 2118/346/227), `plain-v9/val-trl.jsonl` (стендовый val, 362 строки → 351 вопрос, sha `5f8ae5a3294614de`), `search-v9/*`, `pg/eval_chunks.*` |
| адаптер v6 (`checkpoint-280`, eval 0.19410) | `p4ulbr4dl3y/ocrrag-lfm3-plain-lora-v6` | адаптер в корне + карточка + чекпоинты |
| кванти v6 | `p4ulbr4dl3y/ocrrag-lfm3-plain-gguf-v6` | Q8_0, Q4_K_M |
| адаптер v3 (`checkpoint-150`, eval 0.19417) | `p4ulbr4dl3y/ocrrag-lfm3-plain-lora-v3` | адаптер в корне + карточка + чекпоинты |
| кванти v3 | `p4ulbr4dl3y/ocrrag-lfm3-plain-gguf` | Q8_0, Q4_K_M |
| адаптер v4 (прогон провален: 0/109 структурных) | `p4ulbr4dl3y/ocrrag-lfm3-plain-lora-v4` | чекпоинты |
| данные v7 (сырая разметка) | `p4ulbr4dl3y/ocrrag-lfm3-plain-data-v7` | train 2268 / val 154 / test 108 |
| данные v6, v5, v4, v2 | `p4ulbr4dl3y/ocrrag-lfm3-plain-data-{v6,v5,v4,v2}` | те же три файла |
| выход учителя: `sft/runs/*` и все генерации датасета | `p4ulbr4dl3y/ocrrag-plain-data-source` (dataset) | `runs/`, `dataset/` |
| firebat plain-run `20261107T103332Z-sft` (1752 строки, остановлен вручную) | `p4ulbr4dl3y/ocrrag-plain-data-source` | `runs/20261107T103332Z-sft/` |
| firebat pre-stop snapshot (1223 строки, 2026-11-07) | `p4ulbr4dl3y/ocrrag-plain-data-source` | `snapshots/firebat-20261107/` |
| firebat machine snapshot: код, логи, smoke, GGUF-реранкер | `p4ulbr4dl3y/ocrrag-work-archive` | `firebat/20261107/` |
| searcher v2: 1911 строк, три корзины, `report.json`, `mix.jsonl`, preflight | `p4ulbr4dl3y/ocrrag-searcher` (dataset) | `dataset/searcher-v2/`, `traces/searcher-v2-new-traces.tgz` |
| реранкер GGUF | `p4ulbr4dl3y/ru-reranker-edge-150m-GGUF` | `edge150m-Q8_0.gguf` |
| эмбеддер GGUF | `p4ulbr4dl3y/giga-embeddings-instruct-480M-0826-GGUF` | Q8_0 и др. |

### firebat, 2026-11-07

Прогон `20261107T103332Z-sft` остановлен вручную 2026-11-07 в 16:39:03 UTC (19:39 MSK):
`SIGTERM` процессу `sft_build.py` (pid 79366), watchdog на Mac и llama.cpp `:8098`/`:8090`.
Последняя запись `16:38:28Z`, JSONL целые, 0 битых строк.

Итог: **1752 records** (1706 уникальных id, 26 id с дублями), **875 windows**, **3151 calls**,
**24 errors**, **59 документов**. Это plain Q/A, **не searcher-трейсы**; в `searcher-v2` строки
не входят. Полный каталог — `runs/20261107T103332Z-sft/` (`README`, `summary.json`, `SHA256SUMS`,
pre-shard-файлы). Промежуточный снапшот — `snapshots/firebat-20261107/`.

Машинный срез (код, логи, `sft-smoke`, `edge150m-Q8_0.gguf`) — `ocrrag-work-archive` →
`firebat/20261107/beam-nonrun.tgz`. Секреты (`a6_key`, `auth.json`, `rerank.key`, `env.sh`,
`*.spec.generated.yaml`) в архив не попали. Временная локальная копия:
`~/.cache/ocrrag/firebat-20261107-beam` (325 MiB) — после проверки хешей её можно удалить.

## Что удалено и почему это не потеря

| удалено | как вернуть |
|---|---|
| `lfm3/base` (4.0 GiB, `LiquidAI/LFM3-1.7B`) | `uv run hf download LiquidAI/LFM3-1.7B` |
| `lfm3/gguf/{F16,Q8_0,Q4_K_M,Q4_K_M-im,merged}` (11 GiB, v3) | кванти на хабе; F16 и `merged` - три команды ниже |
| `lfm3/v4-gguf`, `lfm3/v6-gguf` (18.6 GiB) | кванти v6 на хабе; v4 не публиковался (0/109 структурных ответов - артефакт провального прогона, адаптер на хабе) |
| `lfm3/v7-gguf/{F16,merged}` (6.6 GiB) | F16 на хабе, `merged` - 10 секунд из адаптера |
| `lfm3/adapter/lora` (1.1 GiB, чекпоинты v3) | `ocrrag-lfm3-plain-lora-v3` |
| `stack/models/edge150m-hf` (862 MiB) | `sshalimov04/ru-reranker-edge-150m` |
| `stack/models/edge150m-f16.gguf` (289 MiB) | конверсия из HF-формы, `labs/metal_rig.sh` |
| `sft/runs/*` (300 MiB, ответы учителя) | `ocrrag-plain-data-source` - **и это единственное, что стоило денег**: ~$1.6 прогонов |

Пересборка F16 и квантов из адаптера (минута, без GPU):

```
uv run hf download LiquidAI/LFM3-1.7B --local-dir ~/.cache/ocrrag/lfm3/base
uv run hf download p4ulbr4dl3y/ocrrag-lfm3-plain-lora-v7 --include '*.json' '*.safetensors' \
  --local-dir ~/.cache/ocrrag/lfm3/v7-adapter
uv run python labs/lfm3_gguf.py --merge ~/.cache/ocrrag/lfm3/base \
  --adapter ~/.cache/ocrrag/lfm3/v7-adapter --out ~/.cache/ocrrag/lfm3/v7-gguf
```

## Почему F16 - это граница

Всё, что после F16, стоит минуту CPU и не хранится. Всё, что до неё, - это часы GPU (адаптер) или
чужие деньги (ответы учителя), и это публикуется. Отдельно от этого правила: `Q4_K_M-im` (imatrix)
измерен хуже по PPL и поведению, поэтому не публикуется вообще - не «пусть лежит».

## `~/work`

`~/work` вырос за три недели экспериментов до 21 GiB, и почти всё в нём не обслуживается текущим
пайплайном. Отчёта по каталогу целиком не было: каждый эксперимент описан отдельно, но связи
«этот файл на диске — это тот вывод в доке» не было нигде. Этот файл её фиксирует.

Правило то же, что и для `~/.cache/ocrrag`: **на диске остаётся то, что обслуживается**. Всё
остальное уезжает в архив на HF, а не удаляется молча.

### Что осталось (используется сейчас)

| путь | размер | зачем |
|---|---|---|
| `~/work/llama.cpp-conv` | 1.2 GiB | сборка llama.cpp под Metal (`dde879b`, `build-m/bin`): `llama-server`, `llama-quantize`, `llama-gguf`. Ею живёт `labs/metal_rig.sh` и все замеры GGUF |
| `~/work/{gguf-convert,colab,hf,ngram-ab,pages}` | 1 MiB вместе | скрипты и мелкие выборки; не модели |

`~/work/models` **не осталась ни одна модель**: пайплайн берёт их из `~/.cache/ocrrag/stack/models`
(эмбеддер, реранкер) и `~/.cache/ocrrag/lfm3/v9-gguf` (ответчик). Проверено `rg 'work/models'` по
`labs/ scripts/ docs/ Makefile` - совпадений нет.

### Что было и чем закрыто в доках

| путь | размер | что это | где описано |
|---|---|---|---|
| `models/uocr2*` (`bf16` 5.5 GiB, `Q4_K_M` 2.0 GiB, `mmproj` 0.8 GiB, каталог 6.5 GiB) | 14.8 GiB | Unlimited-OCR 2 (3.3B MoE) и его кванты: OCR-движок ранних прогонов | `docs/experiments/2026-10-3x-*`, ADR-0005; движок снят с пайплайна |
| `models/bge-reranker-v2-m3` | 0.6 GiB | реранкер до `ru-reranker-edge-150m` | `docs/experiments/2026-10-30-*` (сравнение реранкеров) |
| `models/giga-480m`, `models/ru-reranker-edge-150m` | 1.5 GiB | HF-формы эмбеддера и реранкера | их GGUF-версии обслуживаются; исходники публичны |
| `models/edge150m-{b10180,master,v2,v3}-f16.gguf`, `edge150m-f16.gguf` | 1.2 GiB | конверсии разных ревизий реранкера, из которых выбрана одна | `docs/experiments/2026-11-01-*` |
| `llama.cpp-uocr2` | 0.4 GiB | вторая сборка llama.cpp, только под Unlimited-OCR | ADR-0005 |
| `corpus/runs` | 0.6 GiB | прогоны корпусного аудита: чанки, контексты, `distill-ocr` | `labs/corpus_audit.py`, `labs/corpus_io.py`, `docs/experiments/2026-10-30-contextual-retrieval.*` |
| `calib` | 0.25 GiB | **калибровочный корпус для imatrix**: `images/` (23 MiB реальных страниц), `real/b*.tsv` (225 MiB размеченного текста), `mk_targets.py` (разметка страниц через OCR-сервер), `syn.py` (синтетические страницы: договор, акт, счёт, регламент) | **здесь** — нигде; результат отрицательный: `docs/experiments/2026-11-02-lfm3-plain-adapter.md:116` («imatrix для Q4_K_M: измерено, выигрыша нет», PPL 7.1940 ± 0.200 против 7.1647) |
| `backup/doc2seek-distill-chunks-*.tar.gz` | 0.09 GiB | архив дистилляции чанков doc2seek на 2026-10-29 | `docs/experiments/2026-10-30-*` |
| `hf/dataset`, `hf/model`, `hf/ocr` | 0.07 GiB | рабочая папка загрузок на HF: `manifest.tsv`, `colab_imatrix.ipynb`, скрипты | репозитории `p4ulbr4dl3y/*` |

### Про `calib` — единственное, у чего не было описания

Калибровочный корпус собирался вручную и состоит из двух половин:

- `real/b2,b3,b4.tsv` — 25 реальных страниц (табличные сборники, сметы), размеченные
  `mk_targets.py`: страница кодируется в base64 и уходит на OCR-сервер, ответ складывается в
  `targets/<stem>.txt`;
- `syn.py` — генератор синтетических страниц A4 1654×2339 с русскими словами договорной и
  бюджетной лексики, `random.seed(7)`.

Смысл был в том, чтобы imatrix увидел и настоящие таблицы, и редкие слова форм. **Вывод: для
LFM3 это не сработало** — `Q4_K_M + imatrix` дал PPL 7.1940 ± 0.200 против 7.1647 у обычного
`Q4_K_M`, и по поведению 82/83 против 83/83. Поэтому сам imatrix-квант не публикуется вообще
(«не пусть лежит»), а калибровочный корпус уезжает в архив: он объясняет, как был поставлен
отрицательный опыт, и стоит 250 MiB.

### Архив

Всё из таблицы выше лежит в `p4ulbr4dl3y/ocrrag-work-archive` (dataset, private), каталоги
сохраняют исходную структуру. Вернуть целиком:

```
uv run hf download p4ulbr4dl3y/ocrrag-work-archive --repo-type dataset \
  --local-dir ~/work-archive
```

Отдельно и без архива восстанавливаются:

- модели из `models/`: `uv run hf download LiquidAI/LFM3-1.7B`, `ai-forever/giga-embeddings-480m-0826`,
  `sshalimov04/ru-reranker-edge-150m`, `deepvk/RuModernBERT-base`;
- GGUF-кванты ответчика, эмбеддера и реранкера: `bash labs/fetch_prod.sh`;
- сборка llama.cpp: `git clone` + `cmake -B build-m -DGGML_METAL=ON`.

### Числа на момент уборки

`~/.cache/ocrrag` было **47 GiB**, стало **3.6 GiB**; `~/work` было **21 GiB**, стало **1.2 GiB**.
Диск: занято 183 GiB -> 121 GiB, свободно 46 GiB -> 108 GiB.

Порядок уборки - чтобы её можно было повторить, не думая:

```
bash labs/clean_disk.sh          # список и вес, ничего не удаляет
bash labs/clean_disk.sh --yes    # удалить (откажется, если удаляемый файл кем-то открыт)
bash labs/fetch_prod.sh          # вернуть стенд одной командой
```

Проверено после уборки: `fetch_prod.sh` находит все четыре файла, эмбеддер на `:8098` отвечает
`{"status":"ok"}`. Из 19 GiB моделей в `~/work` не обслуживалась ни одна.

## Датасет v8 берётся из архива, а не у учителя

`plain-v2-trl-v7raw` (train 2268 / val 154 / test 108) — та форма окна, которую обслуживаем, и
именно на ней должен учиться следующий прогон. Она удалена с диска и восстанавливается за 53 MiB
вместо оплаты:

```
uv run hf download p4ulbr4dl3y/ocrrag-plain-data-source --repo-type dataset \
  --include 'dataset/plain-v2-trl-v7raw/*' --local-dir /tmp/x
```

Сверено после восстановления: `test.jsonl` md5 `dffb16d312bfd56b67299a06978f879a` совпадает с
независимой копией в `ocrrag-lfm3-plain-data-v7`. Компактный экспорт `plain-v2-trl-v7` — другой
файл (`fd15154e…`), и путать их нельзя: это разница в 24% окна и в 9 процентных пунктах отказа.

## Корпус v2, индекс и eval-кэши (2026-11-09)

Корпус `ocrrag-plain-corpus-v2` (60 документов, 2251 страница, 464 вопроса) полностью выгружен в датасет `p4ulbr4dl3y/ocrrag-plain-corpus-v2`:
- `artifacts/namespace_plain_corpus_v2.dump` (56 MiB) — полный срез таблиц `rv2_chunks*` из PostgreSQL для namespace `ocrrag-plain-corpus-v2_uocr2-q4km-ru-v2-20261106_giga_1024_ee02cd22` (7 200 чанков с векторами, 60 318 блоков, 4 820 страниц, 3 104 таблицы).
- `artifacts/embed.sqlite` (24 MiB) — SQLite-кэш эмбеддингов золотого корпуса.
- `artifacts/rerank.sqlite` (5.8 MiB) — SQLite-кэш реранкера `ru-reranker-edge-150m`.
- `raw/pdf/*.pdf` (103 MiB) — 60 оригинальных PDF-файлов корпуса v2.

### Восстановление на новой ноде (Firebat CPU, Colab T4, чистый сервер)

1. Восстановить проиндексированный неймспейс в Postgres (3 секунды, без затрат GPU на ингест):
```bash
uv run hf download p4ulbr4dl3y/ocrrag-plain-corpus-v2 --repo-type dataset \
  --include 'artifacts/namespace_plain_corpus_v2.dump' --local-dir data/cache
pg_restore -d ocrrag -O -x data/cache/artifacts/namespace_plain_corpus_v2.dump
```

2. Восстановить кэши для мгновенных евалов (без сетевых задержек к эмбеддеру/реранкеру):
```bash
uv run hf download p4ulbr4dl3y/ocrrag-plain-corpus-v2 --repo-type dataset \
  --include 'artifacts/*.sqlite' --local-dir data/cache/retrieval-v2
```

3. Восстановить исходные PDF корпуса:
```bash
uv run hf download p4ulbr4dl3y/ocrrag-plain-corpus-v2 --repo-type dataset \
  --include 'raw/pdf/*' --local-dir data/corpora/plain-corpus-v2
```

### Локальные бенчмарки в репозитории

- `data/bench/ocr_corpus/` (552 КБ, закоммичен в git): 9 канонических страниц (`contract_table_ru`, `invoice_amounts_ru`, `twocol_reglament_ru`, `rotated_contract_ru`, `photo_warped_ru`, `scan_noise_ru`) + `ground_truth.jsonl`.
- `data/golden/plain-corpus-v2.jsonl`: 464 размеченных вопроса к корпусу v2.

