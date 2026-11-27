# Целевой Production-стек ocrrag

Дата фиксации: 2026-11-10.  
Основание: финальная валидация на корпусе V2 (`dev` 336 вопросов, `heldout` 128 вопросов) и DPO-выравнивание калибровки.


> Это фиксация выбора и стенда, а не гарантия качества развёрнутого стека. Текущая
> топология (2026-11-22): три модели RAG-стека на Colab T4, Postgres + Paddle +
> Unlimited-OCR-2 на Mac — она целиком описана в
> [`configs/pipeline/production-colab.yaml`](../configs/pipeline/production-colab.yaml)
> и в §4.1. Compose-шаблон [`production.yaml.example`](../configs/pipeline/production.yaml.example)
> — альтернатива для контейнерного контура: те же hybrid retrieval (RRF-60), `top_n=15`
> и ответчик Gemma 4. Сквозной прод-прогон при этом остаётся
> [not production-ready](experiments/2026-11-13-reliability/REPORT.md). Для эксплуатации —
> [multi-node.md](multi-node.md), [статическая сверка](audits/2026-11-10-deployment-static.md)
> и [SECURITY.md](SECURITY.md).

---

## 1. Решение: что использовать в продакшене

### Текущий выбор (2026-11-22): **`gemma-4-E2B-it-Q4_K_M.gguf` + Auto Thinking + Rewrite Escalation**

Развёрнутая спека: [`configs/pipeline/production-colab.yaml`](../configs/pipeline/production-colab.yaml)
(Colab T4 + локальные Postgres/Paddle/Unlimited-OCR-2, §4.1).
Шаблон для Docker Compose: [`configs/pipeline/production.yaml.example`](../configs/pipeline/production.yaml.example)
(модель, `max_tokens: 1200` и сэмплинг зафиксированы там же).
Замер и разбор: [`docs/experiments/2026-11-18-answerer-gemma4-vs-qwen3-base.md`](experiments/2026-11-18-answerer-gemma4-vs-qwen3-base.md).

Основание — один прогон на общем стенде (тот же `index_hash`, те же кеши, hybrid RRF-60 +
реранкер `top_n=15`, `cite_v1`, `thinking: auto`, эскалация `plain → rewrite`), менялась только
модель:

| Критерий (dev 336 / heldout 128) | Qwen3-1.7B base | **Gemma 4 E2B it (ПРОДАКШН)** |
|---|:---:|:---:|
| **Citation Precision** | 21.9% / 26.0% | **49.9% / 56.4%** |
| **Citation Recall** | 16.9% / 20.3% | **56.2% / 51.2%** |
| **Token F1** | 26.0% / 21.5% | 24.6% / 23.3% |
| **Отказы (`refusal_correct`)** | 92.2% / 98.4% | **94.2% / 98.4%** |
| **Эталонное значение в ответе** | 43.2% / 31.2% | **49.6% / 43.0%** |
| **Ответов без JSON-вердикта** | 4 / 0 | 25 / 6 при 400 токенах, **0 / 0 при 1200** |

Что это решение **не** доказывает: с `Qwen3-1.7B-DPO` Gemma на одном стенде не сравнивалась
(DPO мерился 2026-11-10 на другом retrieval и другом коде). Таблицы у обеих моделей одинаково
слабые (Token F1 11.1/6.6% против 11.7/7.2%), это ограничение чанкера и окна, а не LLM.

### Предыдущий выбор (2026-11-10): **`Qwen3-1.7B-DPO-Q4_K_M.gguf` + Auto Thinking + Dual-Aspect Rewrite Escalation**

Пайплайн-спецификация того замера:
[`configs/experiments/retrieval-v2/corpus-v2-prod-final.yaml`](../configs/experiments/retrieval-v2/corpus-v2-prod-final.yaml)

| Критерий | Baseline LFM3-1.7B | Base Qwen3-1.7B | Qwen3-1.7B-DPO (2026-11-10) | Обоснование того выбора |
|---|:---:|:---:|:---:|---|
| **Точность отказов (`heldout`)** | 60.2% | 84.38% | 100.0% (128/128) | Исключены галлюцинации дат и подмена соседних строк таблиц |
| **Citation Recall (`heldout`)** | 27.73% | 35.16% | 36.33% | Максимальная полнота извлечения подтверждающих чанков |
| **Citation Recall (`dev`)** | — | 32.27% | 35.17% | Устойчивый рост цитирования на обоих сплитах (+2.9 п.п.) |
| **Скорость на T4 GPU** | ~75 ток/с | ~82 ток/с | ~85 ток/с | Быстрый префилл (~3100 ток/с), ответ за 1.5–2.5 с |
| **Объём весов / RAM** | 1.1 GB | 1.1 GB | 1.05 GB (Q4_K_M) | Помещается в GPU-память вместе с эмбеддером и реранкером |

Цифры этой таблицы получены до правок retrieval и промптов, поэтому напрямую с таблицей выше
не сравниваются: DPO остаётся кандидатом на повторный замер, а не отменённой моделью.

---

## 2. Спецификация слоёв Production-пайплайна

```
[Пользовательский запрос]
           │
           ▼
[Hybrid Retrieval]: BM25 + Giga-Embeddings (1024-dim, HNSW bfloat16)  (k=40)
           │
           ▼
[Reranker]: ru-reranker-edge-150m-Q8_0                               (Top 40 -> Top 15)
           │
           ▼
[Primary Answerer]: Gemma 4 E2B it (thinking: auto, cite_v1, max_tokens 1200)
     ├── Если ответ найден с цитатами ───────────────────────────────► [Успешный ответ]
     └── При первичном отказе (ложная тревога OCR) ──┐
                                                     ▼
                                      [Escalation: Rewrite Answerer]
                                      (Dual-Aspect JSON: focus + hyde)
                                                     │
                                                     ▼
                                      [Повторный поиск в расширенном окне Top 20]
                                                     │
                                                     ▼
                                      [Финальный верифицированный ответ или отказ]
```

### Детализация этапов:

1. **OCR**:
   - Production Hybrid OCR router: цифровое извлечение PDF (`digital_extraction: true`, порог 50 символов) $\to$ быстрый OCR (Paddle) $\to$ VLM (`unlimited`) для сложных многоколоночных таблиц.
2. **Чанкер (`layout`)**:
   - Токенизатор: `~/models/gguf/tokenizer-giga.json` (`tokenizer_path` в спеке). Бюджет
     чанка - контракт с эмбеддером, поэтому считается его словарём, а не коэффициентом
     символов: на нашем корпусе Giga даёт **3.7-4.3 символа на токен**, крайние случаи
     (`chars_per_token: 4.0`) ошибались до 8%. Файла нет - чанкер отказывается стартовать
     (`PermanentError`), а не переходит молча на символы.
   - Окно: `max_tokens: 800`, `overlap: 120`, `min_tokens: 24`, `respect_layout: true`.
   - Две разные плотности, которые нельзя путать: **эмбеддер** ~4.0 симв/токен,
     **ответчик** ~2.6 симв/токен на том же тексте (замер на Qwen3: 2.54-2.73 на
     договорах, 1.58-1.96 на таблицах; для Gemma не перемерялся).
3. **Эмбеддер (`giga`)**:
   - Модель: `giga-embeddings-480m-0826-q8_0.gguf` (497 MB).
   - Размерность: `dim: 1024`, mean pooling + L2 нормализация.
4. **Векторное хранилище (`pgvector`)**:
   - Прод-спека: таблица `chunks` (namespace `docs_v1…`), HNSW индекс с метрикой
     `cosine` (дистанция $1 - \cos$). Эвал-стенд живёт в `rv2_chunks`, Mac-dev — в
     `mac_chunks`; это разные namespace, а не одна таблица.
5. **Реранкер (`llamacpp`)**:
   - Модель: `ru-reranker-edge-150m-Q8_0.gguf` (155 MB), CLS logit (`score_kind="rerank"`).
   - Пул: Top 40 $\to$ Top 15 (отсечение нерелевантного шума перед окном генерации;
     answerer берёт `max_hits: 8`).
6. **Основной ответчик (`plain`)**:
   - Модель: `gemma-4-E2B-it-Q4_K_M.gguf` (`unsloth/gemma-4-E2B-it-GGUF`).
     Замер выбора и параметров: [2026-11-18](experiments/2026-11-18-answerer-gemma4-vs-qwen3-base.md).
   - Сервер: `llama-server` с `--jinja` (у Gemma 4 нет встроенного C++-шаблона) и
     `--reasoning off`. Gemma думает только когда шаблон получает `enable_thinking=true`;
     клиент дублирует `enable_thinking: false`, поэтому нативного `<think|>` в ответах нет.
     Сэмплинг сервера — дефолты карточки (1.0 / 0.95 / 64), клиент передаёт свои явно.
   - Режим рассуждений: `thinking: auto` — второй проход с полем `thinking` в JSON
     (см. ниже), а не нативное рассуждение.
   - Промпт: `cite_v1` со структурированным JSON-вердиктом (`json_verdict: true`, `json_schema: true`).
   - Порядок в user-тёрне: фрагменты $	o$ вопрос (ADR-0116). На стенде это 12 ответов из 16
     против 5 из 16 при обратном порядке; прод-адаптер обучался на старом порядке, поэтому
     `make eval` на golden-set по этой правке **ещё не прогнан**.
   - Параметры: `temperature: 0.7`, `top_p: 0.8`, `top_k: 20`, `min_p: 0` (на них снят
     замер; карточка Gemma советует 1.0 / 0.95 / 64, это дефолты сервера для клиентов,
     которые не передают сэмплинг), `max_tokens: 1200`, `max_hits: 8`,
     `max_hit_chars: 3200`, `max_context_chars: 24000`, `max_history_tokens: 0`,
     `timeout_s: 120`, `retry_attempts: 2`.
   - Бюджет промпта в токенах ответчика: окно 24000 символов ≈ 9200 токенов (2.6
     симв/токен), системный промпт 2745 символов ≈ 980 токенов, генерация 1200 (2400 во
     втором проходе) → ≈12.6k из 24 576 в `-c 24576` llama.cpp с запасом. Коэффициент 4.0
     здесь занижал бы смету в 1.5 раза.
   - Почему `max_tokens: 1200`, а не 400: на 400 у Gemma 25 из 336 dev-ответов пришли
     пустыми или с обрезанным JSON, на 1200 — ноль на обоих сплитах. Цена бюджета
     маленькая: cite P +1.3 п.п., cite R +3.6 п.п., F1 +1.2 п.п. на dev, но отказы на
     heldout 98.4% → 96.1% (модель смелее). Генерация 1200 токенов на T4 — до ~15 с
     на проход.
   - Ответ на один вопрос, без истории: `max_history_tokens: 0` не пускает диалог в
     промпт, даже если клиент передал `session`. Это инвариант прода, а не настройка
     вкуса - его сторожат `test_production_answers_one_question_without_history`,
     `test_zero_history_budget_keeps_previous_turns_out_of_the_prompt` и
     `test_history_budget_defaults_to_the_stateless_zero`: значение по умолчанию в обоих
     плагинах - `0`, поэтому забытая строка в yaml больше не открывает диалог.
     `presence_penalty` не ставится: карточка даёт 0..2 только как лекарство от повторов,
     ценой смешения языков и падения качества.
   - Транспорт: `timeout_s: 120` - потолок одного прохода (префилл + 1200 токенов на T4,
     второй проход до 2400),
     `retry_attempts: 2` только на обрыве связи, `retry_backoff_s: 0.5`; 4xx не повторяется.
   - `thinking: auto` - второй проход, если прямой отказал или не привёл ни одной цитаты.
     Он просит поле `thinking` в JSON (`JSON_INSTRUCTION_THINKING`, `JSON_SCHEMA_THINKING`,
     `max_tokens = max(2 * 1200, 800)`), а не включает нативное рассуждение: в спеке стоит
     `enable_thinking: false`. Противоречивую пару `native_thinking: true` +
     `enable_thinking: false` спека не соберёт: `setup()` отдаёт `ValueError`, потому что
     шаблон в этом режиме не открывает блок рассуждения и «thinking-проход» прошёл бы без
     него. Именно эта схема с полем `thinking` упиралась в 400 токенов у Gemma — отсюда 1200.
   - Второй проход не может отобрать ответ: если он отказывает, а прямой ответ не отказал,
     остаётся прямой (`thinking_pass: direct:kept`, `thinking_escalated: refused`). Триггер
     «нет цитаты» - повод перечитать фрагменты, а не повод объявить «данных нет».
   - Замер `auto` на стенде (те же 9 вопросов, что и для бюджета окна): один проход
     3-18 с на вопрос, `auto` - 7 мин 10 с на девять (45 с на вопрос). Выигрыш реальный:
     отказов 1 -> 0, единственный отказ прямого прохода («сколько стоит кг сыра»)
     закрывается вторым, и `kept=0` - ни одна эскалация не отменила прямой ответ.
7. **Эскалация при отказе (`rewrite`)**:
   - Плагин: `packages/plugin-answerer-rewrite`.
   - Схема: `dual_aspect` (одновременная генерация фокусного ключевого запроса и гипотетического документа HyDE).
   - Окно эскалации: Top 20 чанков.
   - Сам шаг переписывания (`focus`/`hyde`, 128 токенов) идёт при `temperature=0.0`
     осознанно: это извлечение двух строк, а не генерация, и жадный разбор делает запросы
     воспроизводимыми. Остальные параметры ответа - как у `plain`.

---

## 3. Где лежат артефакты и веса

Прод-набор — три GGUF: ответчик, эмбеддер и реранкер. Модели едут на T4 из пресета
`rag-stack-gemma4`; на Mac остаются только OCR-веса (Paddle в процессе, Unlimited-OCR-2
через MLX).

| Артефакт | Расположение | Назначение |
|---|---|---|
| **Ответчик** | [`unsloth/gemma-4-E2B-it-GGUF`](https://huggingface.co/unsloth/gemma-4-E2B-it-GGUF) | `gemma-4-E2B-it-Q4_K_M.gguf`, нужен `llama.cpp` новее `b12433` (`--jinja`) |
| **Эмбеддер** | `giga-embeddings-480m-0826-q8_0.gguf` | 497 MB, `dim: 1024`, mean pooling |
| **Реранкер** | `ru-reranker-edge-150m-Q8_0.gguf` | 155 MB, CLS logit (`score_kind="rerank"`) |
| **Токенизатор чанкера** | `~/models/gguf/tokenizer-giga.json` | Бюджет чанка в словаре эмбеддера; без файла чанкер не стартует |
| **OCR-VLM** | MLX `mlx-community/Unlimited-OCR-2-4bit` | `:8099` локально, в RAG-стек не входит |
| **Прошлый ответчик (2026-11-10)** | [`p4ulbr4dl3y/Qwen3-1.7B-DPO-GGUF`](https://huggingface.co/p4ulbr4dl3y/Qwen3-1.7B-DPO-GGUF) + [LoRA](https://huggingface.co/p4ulbr4dl3y/Qwen3-1.7B-DPO-LoRA) | DPO-выравнивание; кандидат на повторный замер, не текущий прод |
| **Мерж-скрипт и датасет** | [`labs/orpo/merge_lora.py`](../labs/orpo/merge_lora.py), [`labs/orpo/data/orpo_pairs.jsonl`](../labs/orpo/data/orpo_pairs.jsonl) | Воспроизводимый мерж LoRA и 500 пар предпочтений |
| **Отчёт DPO** | [`docs/experiments/2026-11-10-dpo-evaluation.md`](../docs/experiments/2026-11-10-dpo-evaluation.md) | Исторические метрики Held-out и Dev |

---

## 4. Запуск и деплой

### 4.1. Прод-топология: Colab T4 + локальный Mac

Три модели RAG-стека — на арендованной T4, Postgres и OCR — на Mac. Спека:
[`configs/pipeline/production-colab.yaml`](../configs/pipeline/production-colab.yaml);
порты `18xxx` в ней — это `colab forward`, потому что `8081/8090/8098` на Mac заняты
MLX-стендом.

```bash
colab claim -s rag --gpu T4 -p rag-stack-gemma4   # Gemma :8081, Giga :8098, реранкер :8090
colab forward -s rag -i ~/.ssh/id_ed25519_colab 18081:8081 18090:8090 18098:8098
bash labs/mlx_rig.sh ocr                         # только OCR-VLM :8099 (нужен для ingest)
uv run ocrrag-api --spec configs/pipeline/production-colab.yaml --port 8021
npm run dev --prefix apps/web
colab stop -s rag                                # закончил — гаси T4, она тратит юниты
```

Пресет пиннит `llama.cpp` тегом `b12433` (в более старых сборках нет Gemma 4), поднимает
`gemma-4-E2B-it` с `--jinja --reasoning off` и сэмплингом карточки; клиент передаёт свои
0.7 / 0.8 / 20 и `enable_thinking: false`. Соединение идёт по SSH-туннелю на loopback,
поэтому `api_key` в спеке нет: если пресет применён с `RAG_STACK_API_KEY`, тот же ключ
нужно добавить в три модельные стадии. Store — локальный Postgres
`postgresql://localhost:5432/ocrrag` (peer auth, таблица `chunks`); `OCRAG_STORE_DSN`
переопределяет спеку для БД на другом хосте. Три модели и шлюз укладываются
в ~4.2 ГБ из 15.4 ГБ T4 (замер пресета `rag-stack`), так что рядом остаётся место
OCR-VLM при желании перенести и его.

Ручной запуск серверов без пресета остаётся возможным — флаги и ручки в
[`docs/colab-evals.md`](colab-evals.md) §9, — но рецепт прода — пресет: он проверяет
health всех трёх бэкендов и падает на OOM, а не отдаёт пустые ответы.

Paddle ставится extra-зависимостью: `uv sync --package ocrrag-plugin-ocr-paddle --extra paddle`.
Без неё гибридный OCR не падает, а уходит на VLM (в `ocrrag doctor` это видно как
«falling back to VLM»), то есть меняет качество распознавания — ставьте extra до ingest.

### 4.2. Dev-стенд на Apple Silicon Mac (Metal/MLX)

Это локальный стенд для чтения фрагментов, не прод: ответчик здесь Qwen3-1.7B на MLX,
а не Gemma. Прод-спека — §4.1.

```bash
# Запуск локального модельного стенда
bash labs/mlx_rig.sh up

# Запуск API бэкенда
uv run ocrrag-api --spec configs/pipeline/mac-mlx.yaml --port 8000

# Запуск Web UI
npm run dev --prefix apps/web
```

### 4.3. Docker Compose

Копирование спеки и `docker compose up` недостаточны: нужны секреты, совместимые модели,
bootstrap БД и проверка границ сети. Следуйте [порядку развёртывания](multi-node.md#быстрый-старт-одна-машина)
и учитывайте отмеченные там ограничения. На дату сверки Docker-сценарий в этом окружении
не выполнялся.
