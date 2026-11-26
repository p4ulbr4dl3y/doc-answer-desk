---
name: rag-stack-colab
description: Поднимает и ведёт RAG-стенд ocrrag на арендованном GPU в Colab через пресет `rag-stack` / `rag-stack-prod` инструмента `colab` — три модели (LFM3-1.7B или Qwen3-1.7B-DPO, Giga-Embeddings 1024-dim, ru-reranker-edge-150m) и OpenAI-совместимый gateway на одной T4. Use when asked to поднять/перезапустить стенд, поймать T4 через пул аккаунтов (`colab claim`), прогнать eval на GPU, пробросить модели на Mac, поменять окно/слоты/модель стенда, или когда `colab forward` падает с `Permission denied (publickey)`, модельный сервер отвечает `400`/`500` или кончается VRAM.
---

# RAG-стенд на Colab: `rag-stack`

Пресет живёт в инструменте, не в этом репозитории:
`/Users/yegor/google-colab-cli/src/colab_cli/presets.py` (editable install, правки видны сразу).
Полная прозаическая версия с числами и обоснованием — `labs/hackathon-ii-kuznitsa/EVAL_REAL_MODEL.md`.

## 1. Поднять

```bash
colab status                                   # жива ли сессия и есть ли вообще GPU
colab account list                             # список пула сохранённых аккаунтов (9 шт.)
colab claim --gpu T4 -s rag --preset rag-stack-prod # РЕКОМЕНДУЕТСЯ для eval/бенча: Qwen3-1.7B-DPO
colab claim --gpu T4 -s rag --preset rag-stack # быстрый стенд на LFM3, только retrieval
colab new -s rag --gpu T4 --keepalive --preset rag-stack-prod   # с нуля на активном аккаунте
colab preset apply rag-stack-prod -s rag       # накатить/перекатить на существующую сессию
```

> **Модель ответчика должна совпадать с baseline бенча.** `rag-stack` — это LFM3;
> `rag-stack-prod` — Qwen3-1.7B-DPO Q4_K_M (`p4ulbr4dl3y/Qwen3-1.7B-DPO-GGUF`).
> `rag-stack-prod` — user-preset в `~/.config/colab-cli/presets/rag-stack-prod.yaml`,
> не в `presets.py`; на новом Mac его надо перенести или создать заново.
> Retrieval-метрики сравнимы на любой модели, answer/refusal — только на той же.

Пресет сам:
1. Ставит `llama.cpp` нужного тега (`b12211` CUDA 12.8 sm_75).
2. Тянет три GGUF в `/content/models` (кешируются между вызовами).
3. Генерирует `/content/gateway.py` (FastAPI).
4. Убивает прошлый стек (порты 8000, 8081, 8098, 8090; порт 8080 не трогает).
5. Поднимает все 3 бэкенда и шлюз, ждёт готовности `/health` (до 90с на прогрев весов в VRAM).
6. Выводит статус готовности и инструкцию по пробросу.

Команда **`colab claim`** (алиас `colab watch`) автоматически перебирает все сохраненные Google-аккаунты по round-robin. Если у всех кулдаун — ждет с интервалом (`-i 120`) и повторяет, а при поимке сразу активирует аккаунт, вешает keepalive, накатывает пресет и выходит с кодом `0`.

## 2. Что именно поднимается

| порт | кто | окно | слоты | зачем |
|---|---|---|---|---|
| 8081 | `LFM3-1.7B-Q4_K_M` (`rag-stack`) или `Qwen3-1.7B-DPO-Q4_K_M` (`rag-stack-prod`), `--reasoning on` | 16384/слот | 4 | ответчик `plain.yaml` |
| 8098 | `giga-embeddings-480m-0826-q8_0`, `--pooling mean` | 4096/слот | 4 | эмбеддер, dim **1024** |
| 8090 | `ru-reranker-edge-150m`, `--reranking --pooling rank` | 8192/слот | 4 | CLS-logit, `score_kind="rerank"` |
| 8000 | gateway (loopback) | — | — | `/v1/chat/completions`, `/v1/embeddings`, `/v1/rerank`, `/health`, `/v1/models` |

> [!IMPORTANT]
> **Порт 8080 запрещен**: в Colab он зарезервирован под внутренний вебсокет-шлюз Jupyter. Занятие или сброс 8080 рвёт соединение с ядром (`Connection was lost`). LLM вынесен на **8081**.

Совпадает с `configs/pipeline/{default,plain}.yaml` (порты, dim 1024, имя модели для реранка) и с дефолтами `GigaSettings` / `LlamaCppRerankSettings`. Менять порты в пресете без правки конфигов нельзя.

## 3. Проброс на Mac

```bash
colab forward -s rag 8000
```

Если ключ не выбран автоматически, явно укажите `-i`:
```bash
colab forward -s rag -i ~/.ssh/id_ed25519_colab 8000
```

Без настроенного ключа будет `Permission denied (publickey)`:
```bash
ssh-keygen -t ed25519 -f ~/.ssh/id_ed25519_colab -N '' -C colab-forward
```

Одна сессия держит **один** SSH-мост (вторая попытка — `HTTP 429 Already-active SSH session`). Локальные 8081/8098/8090 часто заняты локальными процессами — клиенту ocrrag хватает единого `:8000`. Остановить: `Ctrl+C` в терминале форвардинга.

## 4. Проверить, что живое

```bash
curl -s http://127.0.0.1:8000/health
curl -s http://127.0.0.1:8000/v1/models
```

Минимальный прогон по всем трём:

```bash
# LLM (LFM3; для prod-бенча модель = Qwen3-1.7B-DPO)
curl -s http://127.0.0.1:8000/v1/chat/completions -H 'content-type: application/json' \
  -d '{"model":"LiquidAI/LFM3-1.7B-GGUF","messages":[{"role":"user","content":"Столица Франции? Одно слово."}],
       "max_tokens":24,"chat_template_kwargs":{"enable_thinking":false}}'

# Эмбеддер (dim 1024, mean pooling + L2)
curl -s http://127.0.0.1:8000/v1/embeddings -H 'content-type: application/json' \
  -d '{"model":"p4ulbr4dl3y/giga-embeddings-instruct-480M-0826-GGUF","input":["привет"]}'

# Реранкер (cross-encoder логит)
curl -s http://127.0.0.1:8000/v1/rerank -H 'content-type: application/json' \
  -d '{"model":"p4ulbr4dl3y/ru-reranker-edge-150m-GGUF","query":"сроки ретенции",
       "documents":["ретенция 30 дней","погода на марсе"]}'
```

Скоры реранкера **отрицательные** — это чистый логит, сравнивать только порядок, `softmax` не применять.

## 5. Числа, которых ждать (T4)

| мерка | норма пресета |
|---|---|
| prefill LLM | ~4100 ток/с |
| генерация | ~75–112 ток/с одиночный поток, ~166 ток/с на 4 потоках |
| эмбеддинги | ~4000 ток/с (32 текста × ~245 ток) |
| реранк | ~22 док/с при 4 in-flight (`_MAX_INFLIGHT = 4` в плагине) |
| VRAM | ~2.5–4.2 ГБ из 15.4 ГБ (свободно >11 ГБ) |

## 6. Ручки (env перед `preset apply`)

```bash
LLM_CTX=65536 LLM_NP=4        # 16384 на слот
EMB_CTX=16384 EMB_NP=4        # 4096 на слот
RRK_CTX=32768 RRK_NP=4        # 8192 на слот
EMB_UB=4096                   # главный флаг скорости эмбеддера
RRK_UB=4096
LLM_FILE=LFM3-1.7B-plain-Q4_K_M.gguf LLM_REPO=ocrrag-deep-stand   # подменить модель
# или сразу: colab preset apply rag-stack-prod -s rag
RAG_STACK_HOST=127.0.0.1      # loopback
LLAMA_TAG=b12211              # пин бинаря llama.cpp
```

* `-c` — **суммарное** окно, делится на `-np`. `-c 65536 -np 4` = 16384/слот.
* `plain.yaml` просит `max_context_chars: 12000` (~3260 токенов ru) + история 1500 + ответ 400 ≈ 5.2k на слот.
* `-ub` у эмбеддера — единственный флаг с 10-кратным эффектом (дефолт 512 = 392 ток/с).
* `--reasoning on` + `chat_template_kwargs: {enable_thinking: false}` в запросе: без второго модель кладёт ответ в `reasoning_content`, `content` остаётся пустым.

## 7. OCR-VLM стенд (`uocr2` на порту 8099)

Для выноса распознавания сканов и PDF документов на Colab GPU доступен отдельный пресет **`uocr2`** (алиасы: `ocr`, `uocr`, `unlimited-ocr`).

```bash
# Поймать T4 через пул аккаунтов и развернуть Unlimited-OCR 2
colab claim --gpu T4 -s ocr --preset uocr2

# Либо поднять на текущем аккаунте
colab new -s ocr --gpu T4 --preset uocr2 --keepalive

# Пробросить на локальный порт 8099
colab forward -s ocr 8099
```

Пресет автоматически:
1. Скачивает и распаковывает патченный бинарник `llama-server` с CUDA sm_75:
   `https://huggingface.co/p4ulbr4dl3y/unlimited-ocr-2-ru-gguf/resolve/main/binaries/uocr2-llama-cpp-cuda75.tar.gz`.
2. Скачивает веса `uocr2-Q4_K_M.gguf` и мультимодальный проектор `mmproj-uocr2-f16.gguf`.
3. Запускает `llama-server` с флагами `-c 16384 -np 1 -b 2048 -ub 1024 -ngl 99 -fa off --special --jinja --no-repeat-ngram-size 24 --no-repeat-ngram-window 1024` на порту **8099**. Скорость: ~124 tok/s декодинг, ~480 tok/s визуальный prefill (~0.76с на страницу). `-fa off` критичен для T4, чтобы vision encoder не падал на CPU.
4. Плагин `packages/plugin-ocr-unlimited` по умолчанию стучится в `http://127.0.0.1:8099/v1/chat/completions`. После `colab forward -s ocr 8099` весь инференс VLM прозрачно переносится на Colab T4 GPU без локальной нагрузки на Mac.

## 8. Чего стенд не делает

* Postgres + pgvector (`store {dim: 1024}`) — корпус и индекс остаются снаружи.
* `rag-stack` по умолчанию — базовая `LiquidAI/LFM3-1.7B-GGUF`; retrieval-метрики
  сравнимы, answer/refusal — нет. Для бенча answer-метрик поднимай `rag-stack-prod`
  (Qwen3-1.7B-DPO) и не меняй модель между baseline и кандидатом.
* Агентский ответчик: `agent.yaml` ждёт `Qwen2.5-7B-Instruct` на `:8091` и окно 32768.

## 9. Грабли

| симптом | причина | что делать |
|---|---|---|
| Отказ в T4 / кулдаун на аккаунте | исчерпаны бесплатные compute units | запустить `colab claim --gpu T4 -s rag` (переберет все 9 аккаунтов) |
| `root@colab-runtime: Permission denied (publickey)` | нет приватного ключа для forward | `-i ~/.ssh/id_ed25519_colab`, см. §3 |
| `HTTP 429 Already-active SSH session` | повторный `colab forward` на одну сессию | `pkill -f 'colab_cli.cli ssh --proxy-mode'`, затем запустить один forward |
| `Connection was lost` от `colab exec` | ядро оборвалось (попытка занять порт 8080) | проверить, что LLM на 8081; перезапустить `colab restart-kernel -s <s>` |
| `Connection was lost` при `colab claim --preset ...`, но `colab status` = `IDLE` | provision-канал отвалился, стек не поднят (или поднят частично) | не пересоздавать сессию: `colab preset apply rag-stack-prod -s rag`; модели в `/content/models` кешированы |
| `Status: BUSY (preset(...))` дольше ~15 мин | залип `preset apply`/self-check, часто после потери websocket | подождать до таймаута, затем `colab stop -s rag` и новый `claim`; не запускать второй preset параллельно |
| `/health` возвращает `status 503` | llama-server ещё читает GGUF с диска в VRAM | подождать ~30-45 секунд до появления `200 OK {"status":"ok"}` |
| LLM отдаёт `content: ''` | thinking включён, бюджет сгорел | передать `chat_template_kwargs.enable_thinking=false` |
| эмбеддер `500` | вход длиннее слота (4096) | кормить чанками ≤800 токенов, не гигантскими документами |
| VRAM упирается | слишком много слотов/окон | уменьшить `LLM_NP`/`LLM_CTX` |

## 10. Уборка

```bash
colab stop -s <сессия>                 # гасит сессию и её keepalive-демон
colab keepalive -s <сессия> --status   # статус фонового демона
colab usage                            # проверить отсутствие утечки compute units
```
