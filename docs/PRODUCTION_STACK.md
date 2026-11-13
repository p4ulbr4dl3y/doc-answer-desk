# Целевой Production-стек ocrrag

Дата фиксации: 2026-11-10.  
Основание: финальная валидация на корпусе V2 (`dev` 336 вопросов, `heldout` 128 вопросов) и DPO-выравнивание калибровки.


> Это фиксация экспериментального выбора и стенда, а не инструкция для копирования в
> production. Проверка 2026-11-10: экспериментальный spec использует replay OCR,
> локальные пути и адреса и `rv2_chunks`; Compose-шаблон использует hybrid OCR и те же
> hybrid retrieval (RRF-60) и `top_n=15`, но другие store/path/endpoints. Compose по
> умолчанию указывает вес LFM3, хотя шаблон называет Qwen3-DPO. Не считайте их
> взаимозаменяемыми или результаты ниже гарантией качества развёрнутого стека. Для
> эксплуатации — [multi-node.md](multi-node.md),
> [статическая сверка](audits/2026-11-10-deployment-static.md) и [SECURITY.md](SECURITY.md).
>
> 2026-11-13: retrieval в шаблоне приведён к победителю эвалов — hybrid (BM25 + Giga,
> RRF-60) + реранкер `top_n=15`. Сквозной прод-прогон при этом остаётся
> [not production-ready](experiments/2026-11-13-reliability/REPORT.md).

---

## 1. Решение: что использовать в продакшене

### Экспериментальный выбор: **`Qwen3-1.7B-DPO-Q4_K_M.gguf` + Auto Thinking + Dual-Aspect Rewrite Escalation**

Пайплайн-спецификация: [`configs/experiments/retrieval-v2/corpus-v2-prod-final.yaml`](../configs/experiments/retrieval-v2/corpus-v2-prod-final.yaml)

Шаблон для Docker Compose: [`configs/pipeline/production.yaml.example`](../configs/pipeline/production.yaml.example)

### Сводная таблица выбора модели:

| Критерий | Baseline LFM3-1.7B | Base Qwen3-1.7B | **Qwen3-1.7B-DPO (ПРОДАКШН)** | Обоснование выбора |
|---|:---:|:---:|:---:|---|
| **Точность отказов (`heldout`)** | 60.2% | 84.38% | **100.0%** (128/128) | Исключены галлюцинации дат и подмена соседних строк таблиц |
| **Citation Recall (`heldout`)** | 27.73% | 35.16% | **36.33%** | Максимальная полнота извлечения подтверждающих чанков |
| **Citation Recall (`dev`)** | — | 32.27% | **35.17%** | Устойчивый рост цитирования на обоих сплитах (+2.9 п.п.) |
| **Скорость на T4 GPU** | ~75 ток/с | ~82 ток/с | **~85 ток/с** | Быстрый префилл (~3100 ток/с), ответ за 1.5–2.5 с |
| **Объём весов / RAM** | 1.1 GB | 1.1 GB | **1.05 GB (Q4_K_M)** | Помещается в GPU-память вместе с эмбеддером и реранкером |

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
[Primary Answerer]: Qwen3-1.7B-DPO (thinking: auto, cite_v1)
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
   - Токенизатор: `tokenizer-giga.json`.
   - Окно: `max_tokens: 800`, `overlap: 120`, `min_tokens: 24`, `respect_layout: true`.
3. **Эмбеддер (`giga`)**:
   - Модель: `giga-embeddings-480m-0826-q8_0.gguf` (497 MB).
   - Размерность: `dim: 1024`, mean pooling + L2 нормализация.
4. **Векторное хранилище (`pgvector`)**:
   - Таблица: `rv2_chunks`, HNSW индекс с метрикой `cosine` (дистанция $1 - \cos$).
5. **Реранкер (`llamacpp`)**:
   - Модель: `ru-reranker-edge-150m-Q8_0.gguf` (155 MB), CLS logit (`score_kind="rerank"`).
   - Пул: Top 40 $\to$ Top 15 (отсечение нерелевантного шума перед окном генерации;
     answerer берёт `max_hits: 8`).
6. **Основной ответчик (`plain`)**:
   - Модель: `Qwen3-1.7B-DPO-Q4_K_M.gguf` (1 056 MB).
   - Режим рассуждений: `thinking: auto` (быстрый ответ без reasoning для фактов, автоматическое включение reasoning-пасса при неоднозначности).
   - Промпт: `cite_v1` со структурированным JSON-вердиктом (`json_verdict: true`, `json_schema: true`).
   - Параметры: `temperature: 0.2`, `max_tokens: 400`, `max_hits: 8`, `max_context_chars: 24000`.
7. **Эскалация при отказе (`rewrite`)**:
   - Плагин: `packages/plugin-answerer-rewrite`.
   - Схема: `dual_aspect` (одновременная генерация фокусного ключевого запроса и гипотетического документа HyDE).
   - Окно эскалации: Top 20 чанков.

---

## 3. Где лежат артефакты и веса

| Артефакт | Расположение | Назначение |
|---|---|---|
| **GGUF Веса** | [`p4ulbr4dl3y/Qwen3-1.7B-DPO-GGUF`](https://huggingface.co/p4ulbr4dl3y/Qwen3-1.7B-DPO-GGUF) | Готовый квант `Qwen3-1.7B-DPO-Q4_K_M.gguf` для `llama-server` |
| **Локальный GGUF** | `models/gguf/Qwen3-1.7B-DPO-Q4_K_M.gguf` | Локальная копия на Mac (1 056 MB) |
| **LoRA Адаптер** | [`p4ulbr4dl3y/Qwen3-1.7B-DPO-LoRA`](https://huggingface.co/p4ulbr4dl3y/Qwen3-1.7B-DPO-LoRA) | Чистые веса адаптера PEFT safetensors (rank 16, alpha 32, 69.8 MB) |
| **Мерж-скрипт** | [`labs/orpo/merge_lora.py`](../labs/orpo/merge_lora.py) | Воспроизводимый чистый мерж LoRA в базу FP16 |
| **Датасет выравнивания** | [`labs/orpo/data/orpo_pairs.jsonl`](../labs/orpo/data/orpo_pairs.jsonl) | 500 сбалансированных пар предпочтений |
| **Отчёт валидации** | [`docs/experiments/2026-11-10-dpo-evaluation.md`](../docs/experiments/2026-11-10-dpo-evaluation.md) | Полные метрики Held-out и Dev сплитов |
| **Спецификация задачи** | [`docs/tasks/s2-qwen3-dpo-alignment.md`](../docs/tasks/s2-qwen3-dpo-alignment.md) | Scope, DoD и архитектурные решения |

---

## 4. Запуск и деплой

### 4.1. Пример экспериментального сервера моделей (`llama-server`, GPU Host / Colab T4)

Пример не содержит аутентификацию и TLS; запускайте только на доверенном изолированном
локальном стенде, не выставляйте порты в публичную сеть. Для удалённого доступа требуется
отдельная защищённая конфигурация. Ниже исторический замер: все три модели и единый FastAPI-шлюз укладываются в **~2.8 GB VRAM** (из 15 GB на T4):

```bash
# 1. LLM (Qwen3-1.7B-DPO)
llama-server \
  -m /path/to/Qwen3-1.7B-DPO-Q4_K_M.gguf \
  --host 127.0.0.1 --port 8081 \
  -c 24576 -np 1 -b 2048 -ub 512 \
  -ngl 99 -fa on --reasoning on \
  --alias "Qwen3-1.7B"

# 2. Эмбеддер (Giga-Embeddings)
llama-server \
  -m /path/to/giga-embeddings-480m-0826-q8_0.gguf \
  --embedding --pooling mean \
  --host 127.0.0.1 --port 8098 \
  -c 8192 -np 2 -b 4096 -ub 2048 \
  -ngl 99 -fa on \
  --alias "giga-embeddings-480m"

# 3. Реранкер (Ru-Reranker-Edge-150M)
llama-server \
  -m /path/to/edge150m-Q8_0.gguf \
  --reranking --pooling rank \
  --host 127.0.0.1 --port 8090 \
  -c 16384 -np 2 -b 2048 -ub 2048 \
  -ngl 99 -fa on \
  --alias "ru-reranker-edge-150m"
```

### 4.2. Локальный запуск на Apple Silicon Mac (Metal/MLX)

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
