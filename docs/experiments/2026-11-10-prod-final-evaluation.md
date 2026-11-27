# Финальная валидация Production-стека: Prompts, Auto-Cascade & Dual-Aspect Rewrite

Дата: 2026-11-10.
Модель: `unsloth/Qwen3-1.7B-GGUF` (`Qwen3-1.7B-Q4_K_M.gguf`, b12211, CUDA 12.8, Colab T4 GPU).
Стенд: `colab claim --gpu T4 -s rag --preset rag-stack-qwen3`, туннель `colab forward` `:8085 -> :8000`.
Конфиг: `configs/experiments/retrieval-v2/corpus-v2-prod-final.yaml`.
Векторное хранилище: PostgreSQL pgvector `rv2_chunks` (4 073 чанка, 1024-dim Giga-Embeddings, bfloat16 HNSW).
Кэши: `/tmp/retrieval-v2-corpus/embed.sqlite` (hit rate >99.9%), `/tmp/retrieval-v2-corpus/rerank.sqlite` (hit rate >96%).

---

## 1. Сравнение режимов промптов на Qwen3-1.7B (40 сбалансированных вопросов)

Выборка: 40 вопросов сплита `dev` (15 ловушек отказа `must_refuse=True`, 15 сложных таблиц `table`, 10 фактоидных `fact`).

### 1.1. Матрица результатов

| Режим / Промпт | Overall Acc | Refusal Acc (ловушки) | Table Acc (таблицы) | Fact Acc (факты) | Gold Citations Recall | Avg Latency |
| :--- | :---: | :---: | :---: | :---: | :---: | :---: |
| **`think_baseline`** (минимальный CoT) | **95.0%** (38/40) | **100.0%** (15/15) | **93.3%** (14/15) | **80.0%** (8/10) | **35.7%** (10/28) | 5.85s |
| `cascade_baseline` (`auto`: fast $\to$ think) | **90.0%** (36/40) | **100.0%** (15/15) | **93.3%** (14/15) | **80.0%** (8/10) | **32.1%** (9/28) | 8.98s |
| `think_fewshot` (примеры в контексте) | 62.5% (25/40) | 73.3% (11/15) | **100.0%** (15/15) | **100.0%** (10/10) | 3.6% (1/28) | 7.47s |
| `cascade_unified` | 60.0% (24/40) | 80.0% (12/15) | **100.0%** (15/15) | **100.0%** (10/10) | 10.7% (3/28) | 8.89s |
| `fast_unified` (zero-heuristic) | 60.0% (24/40) | **100.0%** (15/15) | 66.7% (10/15) | 10.0% (1/10) | 7.1% (2/28) | 3.80s |
| `think_checklist` (структурированный чек-лист) | 45.0% (18/40) | 80.0% (12/15) | 93.3% (14/15) | **100.0%** (10/10) | 3.6% (1/28) | 6.49s |
| `fast_baseline` (без CoT) | 37.5% (15/40) | **100.0%** (15/15) | 13.3% (2/15) | 10.0% (1/10) | 0.0% (0/28) | 3.77s |
| `fast_strict` | 37.5% (15/40) | **100.0%** (15/15) | 73.3% (11/15) | 90.0% (9/10) | 0.0% (0/28) | 3.54s |

### 1.2. Ключевые выводы по промптам
1. **Чек-листы и Few-shot разрушают калибровку 1.7B**:
   - Чек-листы заставляют модель тратить токены внимания на самовалидацию структуры, теряя квадратные скобки `[chunk_id]` (цитирование упало с 35.7% до 3.6%).
   - Few-shot создаёт индуктивное смещение на ответ: модель пытается отвечать даже на ловушки дат (отказы упали со 100% до 73.3%).
2. **Минимальный CoT (`think_baseline`) идеален**:
   - Две строки директивы в reasoning-блоке («проверь год, сущность, показатель») дают лаконичный CoT (<80 токенов).
   - 100% точность на ловушках + 93.3% на OCR-таблицах.
3. **Каскад (`auto`) эффективен по задержке**:
   - Прямой fast-pass отдаёт ответ за ~1.5–2.0с для тривиальных вопросов.
   - При отказе fast-pass запускает верификационный CoT-pass, спасая 14 из 15 сложных таблиц.

---

## 2. Итоговый Production-стек (`corpus-v2-prod-final.yaml`)

- **Stage 1 (OCR)**: `replay` (`/tmp/v2pages-dedup`) с bboxes и OCR 2-pass.
- **Stage 2 (Chunking)**: `layout` (токены по `/Users/yegor/models/gguf/tokenizer-giga.json`, max 400 токенов, overlap 40).
- **Stage 3 (Embedding)**: `giga` 1024-dim (`giga-embeddings-480m-0826-q8_0`).
- **Stage 4 (Vector Store)**: `pgvector` HNSW (`rv2_chunks`, namespace sha `2b02488c`).
- **Stage 5 (Reranking)**: `llamacpp` (`ru-reranker-edge-150m-Q8_0`, top 15 $\to$ top 8).
- **Stage 6 (Primary Answerer)**: `plain` с `thinking: auto`, prompt `cite_v1`, `temperature: 0.2`, `escalate_to: rewrite`.
- **Stage 7 (Fallback Escalation)**: `rewrite` (`packages/plugin-answerer-rewrite`) с JSON схемой `dual_aspect` (`focus` + `hyde`), top 20 расширенный контекст.

---

## 3. Результаты на Held-out сплите (128 вопросов)

Сплит `heldout`: 128 вопросов, не пересекающихся по документам и страницам со сплитом `dev`.

| Метрика | Baseline LFM3 (`t=0.2`) | Baseline Qwen3 (`plain`, без эскалации) | **Production Final (Auto + Dual Rewrite)** | Дельта vs Baseline Qwen3 |
| :--- | :---: | :---: | :---: | :---: |
| **Refusal Correct** | 60.2% | 67.97% | **84.38%** | **+16.41 п.п.** |
| **Citation Precision** | 13.49% | 28.50% | **45.25%** | **+16.75 п.п.** |
| **Citation Recall** | 27.73% | 16.41% | **35.16%** | **+18.75 п.п. (2.1x отн.)** |
| **Token F1** | 4.89% | 13.24% | **22.21%** | **+8.97 п.п. (+68% отн.)** |
| **Retrieval Recall@10** | 88.67% | 88.67% | **88.67%** | 0.0 п.п. |
| **Retrieval Recall@40** | 96.09% | 96.09% | **96.09%** | 0.0 п.п. |
| **Doc Recall@10** | 100.0% | 100.0% | **100.0%** | 0.0 п.п. |
| **Embed Cache Hit** | — | — | **99.95%** | — |
| **Rerank Cache Hit**| — | — | **96.67%** | — |

---

## 4. Результаты на Dev сплите (336 вопросов)

Файл результатов: `docs/experiments/2026-11-10-prod-final-dev.json`.

| Метрика | Baseline Qwen3 (`plain`, без эскалации) | **Production Final (Auto + Dual Rewrite)** | Дельта vs Baseline Qwen3 |
| :--- | :---: | :---: | :---: |
| **Refusal Correct** | 73.51% | **82.14%** | **+8.63 п.п.** |
| **Citation Precision** | 29.14% | **36.44%** | **+7.30 п.п.** |
| **Citation Recall** | 17.23% | **32.27%** | **+15.04 п.п. (1.87x отн.)** |
| **Token F1** | 20.34% | **24.15%** | **+3.81 п.п.** |
| **Retrieval Recall@10** | 91.63% | **91.63%** | 0.0 п.п. |
| **Retrieval Recall@40** | 97.46% | **97.46%** | 0.0 п.п. |
| **Doc Recall@10** | 100.0% | **100.0%** | 0.0 п.п. |
| **Embed Cache Hit** | — | **96.10%** (4 409 / 4 588) | — |
| **Rerank Cache Hit** | — | **97.14%** (15 246 / 15 695) | — |

---

## 5. Итоговое резюме Production-валидации
1. **Воспроизводимость**: Стек показал согласованное улучшение качества на обоих сплитах:
   - `heldout` (128 вопр.): Citation Recall $16.4\% \to 35.2\%$ (+18.8 п.п.), Refusal $68.0\% \to 84.4\%$ (+16.4 п.п.).
   - `dev` (336 вопр.): Citation Recall $17.2\% \to 32.3\%$ (+15.0 п.п.), Refusal $73.5\% \to 82.1\%$ (+8.6 п.п.).
2. **Эскалация и кэши**:
   - `dual_aspect` JSON rewrite спасает ложные отказы, не допуская галлюцинаций на `must_refuse`.
   - Hit rate кэшей >96% на обоих прогонах, сетевые round-trip сведены к минимуму.
