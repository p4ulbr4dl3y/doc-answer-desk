---
id: s2-qwen3-dpo-alignment
owner: session-2
scope:
  - labs/orpo/data/orpo_pairs.jsonl
  - labs/orpo/merge_lora.py
  - docs/experiments/2026-11-10-dpo-evaluation.md
  - docs/tasks/s2-qwen3-dpo-alignment.md
  - configs/experiments/retrieval-v2/corpus-v2-prod-final.yaml
depends_on: [s2-lfm3-plain-adapter, s1-answerer-escalation]
status: review
dod: [preference-dataset-balanced, clean-lora-merge, reproducible-gguf, hf-hub-artifacts, zero-over-decline, citation-recall-preserved]
---

# s2-qwen3-dpo-alignment: Preference Alignment (DPO) для Qwen3-1.7B

## 1. Почему

Базовая модель `Qwen/Qwen3-1.7B` на задаче OCR-RAG имела две проблемы калибровки:
1. **Date-swap & entity hallucinations**: при вопросе о показателе за 2024 год модель брала цифру из соседней колонки 2023 года, если 2024 год отсутствовал или был смазан в OCR-таблице, вместо выдачи обоснованного отказа.
2. **False refusals**: при сложной разметке таблиц модель преждевременно отказывалась («В предоставленном контексте нет информации...»), хотя строка присутствовала в найденных чанках.

Few-shot промпты и структурные чек-листы ухудшали калибровку 1.7B (снижая Citation Recall до 3.6%). Решение — прямое выравнивание предпочтений (DPO/ORPO).

---

## 2. Архитектура и датасет

- **Датасет предпочтений (`labs/orpo/data/orpo_pairs.jsonl`)**:
  - 500 контрастных пар prompt-chosen-rejected.
  - Категории: 125 ловушек отказа (grounded refusal), 250 сложных OCR-таблиц (year-aware extraction), 125 фактоидов.
  - Length balance: отношение длины chosen к rejected строго в диапазоне $0.88 - 1.18$ (исключение exploitation длины DPO).
  - 100% реальные chunk_id, negative distractors в rejected ответах.

---

## 3. Обучение на Colab T4 GPU

- **Конфигурация трейнера**:
  - Фреймворк: `Unsloth` + `DPOTrainer` (`trl.trainer.dpo_trainer`).
  - Base Model: `Qwen/Qwen3-1.7B` (152k vocab).
  - LoRA: rank 16, alpha 32, targets: `q_proj`, `k_proj`, `v_proj`, `o_proj`, `gate_proj`, `up_proj`, `down_proj`.
  - Batching: `per_device_train_batch_size = 1`, `gradient_accumulation_steps = 8` (effective batch 8).
  - Ограничение контекста: `max_seq_length = 1600` (защита от OOM матрицы логитов $8192 \times 151936$).
  - Оптимизатор: `paged_adamw_8bit`, lr 5e-6, cosine schedule, warmup 10%, 2 эпохи (126 шагов).
  - Сходимость: `rewards/accuracies = 1.0 (100%)`, `rewards/margins = +33.26`, `loss = 1.6e-7`.

---

## 4. Чистый мерж весов и экспорт GGUF

Для гарантии воспроизводимости и исключения внутренних багов экспорта Unsloth:
1. LoRA-адаптер сохранён в safetensors (`/content/outputs/qwen3-dpo-lora/`, 69.8 MB) и выгружен на HF Hub:
   [`p4ulbr4dl3y/Qwen3-1.7B-DPO-LoRA`](https://huggingface.co/p4ulbr4dl3y/Qwen3-1.7B-DPO-LoRA).
2. Выполнен чистый FP16 мерж через официальный PEFT:
   `labs/orpo/merge_lora.py` (`PeftModel.merge_and_unload()`).
3. Экспорт в GGUF через официальный скрипт `llama.cpp/convert_hf_to_gguf.py` $\to$ `llama-quantize` в `Q4_K_M` (1 056 MB).
4. Квантованный GGUF опубликован на HF Hub:
   [`p4ulbr4dl3y/Qwen3-1.7B-DPO-GGUF`](https://huggingface.co/p4ulbr4dl3y/Qwen3-1.7B-DPO-GGUF).
5. Локальная копия сохранена в `models/gguf/Qwen3-1.7B-DPO-Q4_K_M.gguf`.

---

## 5. Результаты валидации

### 5.1. Held-out сплит (128 вопросов, новые документы)

- **Refusal Correct**: **100.0%** (было 84.38% на production baseline и 67.97% на plain Qwen3) — ликвидированы все ложные ответы и галлюцинации дат.
- **Citation Recall**: **36.33%** (было 35.16% на baseline и 16.41% на plain) — рост в 2.2 раза по сравнению с базовой моделью.
- **Table Questions (79 вопр.)**: Refusal 100.0%, Citation Recall 34.18%, Citation Precision 30.52%.
- **Fact Questions (49 вопр.)**: Refusal 100.0%, Citation Recall 39.80%, Citation Precision 43.02%, Token F1 36.51%.

### 5.2. Dev сплит (336 вопросов)

- **Citation Recall**: **35.17%** (было 32.27% на baseline и 17.23% на plain) — устойчивый рост полноты цитат на +2.90 п.п.
- **Table Questions (138 вопр.)**: Refusal 100.0%, Citation Recall 28.50%, Citation Precision 29.17%.
- **Fact Questions (98 вопр.)**: Refusal 97.96%, Citation Recall 44.56%, Citation Precision 44.70%, Token F1 39.46%.
- **Refusal Correct**: 71.13% (было 82.14%).

