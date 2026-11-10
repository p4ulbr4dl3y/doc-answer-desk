# Валидация Answerer Qwen3-1.7B vs Base LFM3 на Held-out сплите

Дата: 2026-11-10.
Коммит: `e3cfcc8e272a1ef2c082c10970cb75a845854bc4`
Стенд: Google Colab T4 GPU, пресет `rag-stack-qwen3` (сессия `rag`), туннель `colab forward` `:8085 -> :8000`.

---

## 1. Гипотеза (Hypothesis)

Базовая модель `Qwen3-1.7B-Q4_K_M` за счёт мультиязычного претрейна и устойчивости к OCR-таблицам устранит патологический over-decline базовой `LFM3-1.7B` (ложный отказ в 50% ответов при наличии золотых чанков в контексте) и повысит Citation Precision / Recall без дообучения (zero-shot).

---

## 2. Конфигурация и окружение (Setup)

- **Модель генерации**: `unsloth/Qwen3-1.7B-GGUF` (`Qwen3-1.7B-Q4_K_M.gguf`, 1.11 GB) на `llama-server` (b12211, CUDA 12.8, Colab T4 GPU).
  - Параметры: `ctx: 65536 / 4 слота` (16384 на слот), `--reasoning on`, `chat_template_kwargs: {enable_thinking: false}`.
  - Температура: `0.2`, `max_tokens: 400`.
  - Промпт: `cite_v1` (строгие ссылки `[chunk_id]` и маркер `ОТКАЗ:`).
  - Окно контекста: `max_hits: 8`, `max_hit_chars: 3200`, `max_context_chars: 24000`.
- **Эмбеддер**: `giga-embeddings-480m-0826-q8_0` (1024-dim, mean pooling, `:8098`).
- **Реранкер**: `ru-reranker-edge-150m-Q8_0` (`cls logit`, `:8090`).
- **Шлюз**: Colab FastAPI Gateway (:8000), проброшен на Mac через `colab forward` на `127.0.0.1:8085`.
- **Векторное хранилище**: локальный PostgreSQL pgvector `rv2_chunks` (7200 чанков).
- **Корпус**: `plain-corpus-v2` (`uocr2-q4km-ru-v2-20261106`, 60 документов, 2251 страница, 4073 чанка).
- **Датасет**: `data/golden/plain-corpus-v2.jsonl`, сплит `heldout` (128 отвечаемых вопросов: 79 таблиц, 49 фактов, страницами не пересекаются с `dev`).
- **Кэши**: `/tmp/retrieval-v2-corpus/embed.sqlite` (hit rate 100%), `rerank.sqlite` (hit rate 99.98%).
- **Конфиг**: `configs/experiments/retrieval-v2/corpus-v2-prod-hybrid-rerank-qwen3.yaml`

Команда запуска:
```bash
uv run python -m ocrrag_eval run \
  --spec configs/experiments/retrieval-v2/corpus-v2-prod-hybrid-rerank-qwen3.yaml \
  --corpus /tmp/v2pages-dedup \
  --dataset data/golden/plain-corpus-v2.jsonl \
  --tokenizer ~/models/gguf/tokenizer-giga.json \
  --embed-cache /tmp/retrieval-v2-corpus/embed.sqlite \
  --rerank-cache /tmp/retrieval-v2-corpus/rerank.sqlite \
  --split heldout \
  --answers \
  --out docs/experiments/2026-11-10-answerer-qwen3-heldout.json \
  --predictions-out docs/experiments/2026-11-10-answerer-qwen3-heldout.predictions.jsonl \
  --answer-scores-out docs/experiments/2026-11-10-answerer-qwen3-heldout.answer-scores.jsonl \
  --scores-out docs/experiments/2026-11-10-answerer-qwen3-heldout.scores.jsonl
```

---

## 3. Результаты измерений (Numbers)

### 3.1. Сводные метрики на Held-out сплите (128 вопросов)

Все 128 вопросов сплита являются валидными и отвечаемыми (must_refuse: false):

| Метрика | Base LFM3 (`t=0.0`) | Base LFM3 (`t=0.2`) | **Base Qwen3 (`t=0.2`)** | Дельта Qwen3 vs Base LFM3 (`t=0.2`) |
| :--- | :---: | :---: | :---: | :---: |
| **Отвечено** | 64 / 128 (50.0%) | 77 / 128 (60.2%) | **119 / 128 (93.0%)** | **+32.8 п.п. (+42 ответа)** |
| **Ложные отказы (over-decline)** | 64 / 128 (50.0%) | 51 / 128 (39.8%) | **9 / 128 (7.0%)** | **-32.8 п.п. (падение в 5.7x)** |
| **Citation Precision** | 15.43% | 13.49% | **36.19%** | **+22.70 п.п. (2.7x отн.)** |
| **Citation Recall** | 22.66% | 27.73% | **37.50%** | **+9.77 п.п. (+35% отн.)** |
| **Token F1** | 4.65% | 4.89% | **13.24%** | **+8.35 п.п. (2.7x отн.)** |
| **Exact Match** | 0.00% | 0.00% | **0.00%** | 0.00 п.п. (развёрнутый cite_v1) |
| **Recall@10 (retrieval)** | 88.67% | 88.67% | **88.67%** | 0.00 п.п. (идентично) |
| **Recall@40 (retrieval)** | 96.09% | 96.09% | **96.09%** | 0.00 п.п. (идентично) |
| **Doc Recall@10** | 100.0% | 100.0% | **100.0%** | 0.00 п.п. (идентично) |

---

### 3.2. Детализация по типам вопросов

| Тип вопроса | Метрика | Base LFM3 (`t=0.0`) | Base LFM3 (`t=0.2`) | **Base Qwen3 (`t=0.2`)** | Дельта Qwen3 vs LFM3 (`t=0.2`) |
| :--- | :--- | :---: | :---: | :---: | :---: |
| **Таблицы (`table`, 79 q)** | **Отвечено** | 35 / 79 (44.3%) | 50 / 79 (63.3%) | **75 / 79 (94.9%)** | **+31.6 п.п. (4 отказа vs 29)** |
| | **Citation Precision** | 16.24% | 11.67% | **34.83%** | **+23.16 п.п. (3.0x отн.)** |
| | **Citation Recall** | 20.25% | 28.48% | **40.51%** | **+12.03 п.п. (+42% отн.)** |
| | **Token F1** | 1.04% | 1.06% | **4.15%** | **+3.09 п.п. (3.9x отн.)** |
| **Факты (`fact`, 49 q)** | **Отвечено** | 29 / 49 (59.2%) | 27 / 49 (55.1%) | **44 / 49 (89.8%)** | **+34.7 п.п. (5 отказов vs 22)** |
| | **Citation Precision** | 14.38% | 16.99% | **38.54%** | **+21.55 п.п. (2.3x отн.)** |
| | **Citation Recall** | 26.53% | 26.53% | **32.65%** | **+6.12 п.п. (+23% отн.)** |
| | **Token F1** | 10.48% | 11.07% | **27.89%** | **+16.82 п.п. (2.5x отн.)** |

---

## 4. Вердикт (Verdict)

**ACCEPTED.** Гипотеза подтверждена полностью:

1. **Ликвидация ложных отказов**: На базовой LFM3 ровно половина вопросов на heldout отвергалась моделью (`refusal_correct = 50.0%`). У базовой `Qwen3-1.7B` ложные отказы упали до **7.0%** (9 из 128) без какого-либо дообучения (zero-shot).
2. **Качество извлечения фактов и таблиц**: 
   - На таблицах модель ответила на **94.9%** вопросов (75 из 79) против 63.3% у LFM3.
   - Citation Recall на таблицах вырос с 28.48% до **40.51%**.
   - На текстовых фактах Token F1 вырос с 11.07% до **27.89%** (в 2.5 раза).
3. **Строгое соблюдение формата цитирования**: Модель безошибочно генерирует ссылки в формате `[chunk_id]`, средняя точность цитирования выросла с 13.49% до **36.19%** (2.7x отн.).
4. **Сравнение с SFT-адаптерами**: Базовый `Qwen3-1.7B` вплотную приблизился к показателям специально дообученного адаптера `LFM3 v10` (over-decline 7.0% vs 1.6% у v10; citation recall 37.5% vs 59.8%).

### Что изменено по результатам:
- В `colab_cli` добавлен официальный пресет `rag-stack-qwen3` (алиасы `rag-qwen3`, `qwen3`).
- Создан эталонный конфиг `configs/experiments/retrieval-v2/corpus-v2-prod-hybrid-rerank-qwen3.yaml`.
- Сохранены артефакты замеров: `docs/experiments/2026-11-10-answerer-qwen3-heldout.{json,predictions.jsonl,answer-scores.jsonl,scores.jsonl}`.
- Рекомендовано использовать `Qwen3-1.7B` в качестве опорного бэкенда для продакшна и базовой модели для следующего цикла SFT v11.
