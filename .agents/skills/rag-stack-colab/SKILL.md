---
name: rag-stack-colab
description: Поднимает и ведёт RAG-стенд ocrrag на арендованном GPU в Colab через пресет `rag-stack` инструмента `colab` — три модели (LFM3-1.7B, Giga-Embeddings 1024-dim, ru-reranker-edge-150m) и OpenAI-совместимый gateway на одной T4. Use when asked to поднять/перезапустить стенд, прогнать eval на GPU, пробросить модели на Mac, поменять окно/слоты/модель стенда, или когда `colab forward` падает с `Permission denied (publickey)`, модельный сервер отвечает `400`/`500` или кончается VRAM.
---

# RAG-стенд на Colab: `rag-stack`

Пресет живёт в инструменте, не в этом репозитории:
`/Users/yegor/google-colab-cli/src/colab_cli/presets.py` (editable install, правки видны сразу).
Полная прозаическая версия с числами и обоснованием — `docs/colab-evals.md` §9.

## 1. Поднять

```bash
colab status                                   # жива ли сессия и есть ли вообще GPU
colab usage                                    # compute units: 0.00 -> новую сессию не выдаст
colab new -s rag --gpu T4 --keepalive --preset rag-stack   # с нуля
colab preset apply rag-stack -s rag-test                   # на существующую сессию (модели кешируются)
```

Пресет сам: ставит llama.cpp нужного тега, тянет три GGUF в `/content/models` (кеш),
пишет `/content/gateway.py`, убивает прошлый стек, поднимает всё, ждёт `health`, гоняет
самопроверку и печатает ток/с + VRAM. Падает с `exit 1`, если в логах `out of memory`,
`cuda error` или `failed to allocate`.

## 2. Что именно поднимается

| порт | кто | окно | слоты | зачем |
|---|---|---|---|---|
| 8081 | `LFM3-1.7B-Q4_K_M`, `--reasoning on` | 16384/слот | 4 | ответчик `plain.yaml` |
| 8098 | `giga-embeddings-480m-0826-q8_0`, `--pooling mean` | 4096/слот | 4 | эмбеддер, dim **1024** |
| 8090 | `ru-reranker-edge-150m`, `--reranking --pooling rank` | 8192/слот | 4 | CLS-logit, `score_kind="rerank"` |
| 8000 | gateway (loopback) | — | — | `/v1/chat/completions`, `/v1/embeddings`, `/v1/rerank`, `/health`, `/v1/models`, `/llm/props|tokenize|slots` |

Совпадает с `configs/pipeline/{default,plain}.yaml` (порты, dim 1024, имя модели для
реранка) и с дефолтами `GigaSettings` / `LlamaCppRerankSettings`. Менять порты в пресете
без правки конфигов нельзя.

## 3. Проброс на Mac

```bash
colab forward -s rag -i ~/.ssh/id_ed25519_colab 8000
```

`-i` обязателен: CLI отдаёт публичную половину ключа, а в `~/.ssh` обычно только
`id_ed25519.pub`. Без своего ключа — `Permission denied (publickey)`:

```bash
ssh-keygen -t ed25519 -f ~/.ssh/id_ed25519_colab -N '' -C colab-forward
```

Одна сессия держит **один** SSH-мост (вторая попытка — `HTTP 429 Already-active SSH
session`). Локальные 8081/8098/8090 часто заняты своими серверами — клиенту хватает
`:8000`. Остановить: `kill -TERM <pid>` (pid печатает `colab forward`).

## 4. Проверить, что живое

```bash
curl -s http://127.0.0.1:8000/health
curl -s http://127.0.0.1:8000/v1/models
```

Минимальный прогон по всем трём (структурный ответ + размерность + порядок реранка):

```bash
curl -s http://127.0.0.1:8000/v1/chat/completions -H 'content-type: application/json' \
  -d '{"model":"LFM3-1.7B","messages":[{"role":"user","content":"Столица Франции? Одно слово."}],
       "max_tokens":24,"chat_template_kwargs":{"enable_thinking":false}}'

curl -s http://127.0.0.1:8000/v1/embeddings -H 'content-type: application/json' \
  -d '{"model":"giga-embeddings-480m","input":["привет"]}'      # dim 1024, норма 1.0

curl -s http://127.0.0.1:8000/v1/rerank -H 'content-type: application/json' \
  -d '{"model":"ru-reranker-edge-150m","query":"сроки ретенции",
       "documents":["ретенция 30 дней","погода на марсе"]}'
```

Скоры реранкера **отрицательные** — это логит, сравнивать только порядок, `softmax` не применять.

## 5. Числа, которых ждать (T4)

| мерка | норма пресета |
|---|---|
| prefill LLM | ~4100 ток/с |
| генерация | ~112 ток/с одиночный поток, ~166 ток/с на 4 потоках |
| эмбеддинги | ~4000 ток/с (32 текста × ~245 ток) |
| реранк | ~22 док/с при 4 in-flight (`_MAX_INFLIGHT = 4` в плагине) |
| VRAM | ~4.2 ГБ из 15.4 |

Хуже в 2-10 раз → смотреть флаги (раздел 6), а не модель.

## 6. Ручки (env перед `preset apply`)

```bash
LLM_CTX=65536 LLM_NP=4        # 16384 на слот
EMB_CTX=16384 EMB_NP=4        # 4096 на слот
RRK_CTX=32768 RRK_NP=4        # 8192 на слот
EMB_UB=4096                   # главный флаг скорости эмбеддера
RRK_UB=4096
LLM_FILE=LFM3-1.7B-plain-Q4_K_M.gguf LLM_REPO=ocrrag-deep-stand   # подменить модель
RAG_STACK_HOST=127.0.0.1      # по умолчанию loopback
RAG_STACK_API_KEY=...         # bearer на /v1/* и --api-key на бэкендах
RAG_STACK_SELFCHECK=0         # не гонять самопроверку
LLAMA_TAG=b12211              # пин бинаря llama.cpp
```

Правила, из которых это следует:

* `-c` — **суммарное** окно, делится на `-np`. `-c 65536 -np 4` = 16384/слот.
  Окно меньше запроса → `400` (LLM) или `500` (эмбеддер), не тихое обрезание.
* `plain.yaml` просит `max_context_chars: 12000` (~3260 токенов ru) + история 1500 +
  ответ 400 ≈ 5.2k на слот: 16384 — тройной запас, не уменьшать.
* `-ub` у эмбеддера — единственный флаг с 10-кратным эффектом (дефолт 512 = 392 ток/с).
* `-ub` у реранкера должен покрывать `batch: 8` документов (8 × 885 ток ≈ 6.1k).
* Квантование KV-кеша на T4 не включать: экономит память, но режет генерацию в разы.
* `--reasoning on` + `chat_template_kwargs: {enable_thinking: false}` в запросе:
  без второго модель кладёт весь ответ в `reasoning_content`, `content` пустой.

## 7. Чего стенд не делает

* Postgres + pgvector (`store {dim: 1024}`) — корпус и индекс остаются снаружи.
* Дообученная v9 — по умолчанию базовая `LiquidAI/LFM3-1.7B-GGUF`; retrieval-метрики
  сравнимы, answer-метрики нет.
* Агентский ответчик: `agent.yaml` ждёт `Qwen2.5-7B-Instruct` на `:8091` и окно 32768.
* OCR-VLM `:8099` — OCR-стадии идут на Mac.

## 8. Грабли

| симптом | причина | что делать |
|---|---|---|
| `root@colab-runtime: Permission denied (publickey)` | нет приватного ключа для forward | `-i ~/.ssh/id_ed25519_colab`, см. §3 |
| `HTTP 429 Already-active SSH session` | вторая `colab forward` на одну сессию | `pkill -f 'colab_cli.cli ssh --proxy-mode'`, потом один forward |
| `Connection was lost` от `colab exec` | ядро оборвалось (порт 8080 / рестарт) | `colab status`, `colab exec -s <s> 'echo ok'`; серверы живут, ядро поднимается |
| LLM отдаёт `content: ''` | thinking включён, бюджет сгорел | добавить `chat_template_kwargs.enable_thinking=false` |
| эмбеддер `500` | вход длиннее слота (4096) | кормить чанками ≤800 токенов, не документами |
| LLM `400` на длинном промпте | окно слота меньше запроса | поднять `LLM_CTX` или снизить `LLM_NP` |
| `Current balance: 0.00` на всех аккаунтах | квота сожжена | переиспользовать живую сессию, не создавать новую |
| VRAM упирается | лишние слоты/окна | уменьшить `LLM_NP`/`LLM_CTX`, рестарт пресетом |

## 9. Уборка

```bash
colab stop -s <сессия>                 # гасит и keepalive-демон
colab keepalive -s <сессия> --status   # жив ли демон (пресет его не поднимает — его даёт --keepalive)
colab usage                            # убедиться, что не течёт
```

Забытая IDLE-сессия жжёт квоту в минус: `usage rate` не ноль при `balance 0.00` — это она.