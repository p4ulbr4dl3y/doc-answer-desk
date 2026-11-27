# ORPO Alignment Pipeline for Qwen3-1.7B

Пайплайн подготовки данных предпочтений и обучения модели Qwen3-1.7B методом **ORPO** (Odds Ratio Preference Optimization) для RAG-пайплайна `ocrrag`.

---

## 1. Архитектура и мотивация

ORPO объединяет Supervised Fine-Tuning (SFT) и выравнивание предпочтений (Preference Alignment) в одну функцию потерь без необходимости обучать отдельную Reward-модель или держать референсную модель в VRAM:

$$\mathcal{L}_{\text{ORPO}} = \mathcal{L}_{\text{SFT}} + \lambda \cdot \mathcal{L}_{\text{OR}}$$

### Устраняемые дефекты базовой модели:
1. **Галлюцинации смежных дат в ловушках отказа (`must_refuse=True`)**:
   - Базовая модель подменяет отсутствующий год (например, 2019) цифрами доступного 2024 года.
   - ORPO штрафует генерацию ответа с `refusal: false` при несовпадении периода.
2. **Ложные отказы на сложных OCR-таблицах**:
   - Без пошаговой сверки модель «сдавалась» на многоколоночных таблицах.
   - ORPO поощряет структурированный шаг сверки строки/столбца в поле `thinking`.
3. **Цитирование нерелевантных фрагментов (Distractor chunks)**:
   - ORPO штрафует цитирование дистракторов и закрепляет точную ссылку на золотой чанк `[gold_chunk_id]`.

---

## 2. Защита от грабель (Rake Protections)

| Защита | Реализация в `prepare_pairs.py` | Гарантия |
|---|---|---|
| **Баланс классов** | 125 ловушек отказа (25%), 250 таблиц (50%), 125 фактов (25%) | Ровно 500 пар, без смещения в сторону овер-отказов |
| **Length Bias** | Длины токенов `chosen` и `rejected` выравниваются через `calibrate_length_ratio` | Отношение длин $\frac{\text{len}(\text{chosen})}{\text{len}(\text{rejected})} \in [0.80, 1.25]$ для 100% строк |
| **Реальные дистракторы** | В `rejected` для ссылок используются только реальные ID других чанков из контекста | 0% выдуманных хэшей, 100% цитат в `rejected` присутствуют в промпте |
| **Структурный CoT (`thinking`)** | Обе ветки (`chosen` и `rejected`) содержат пошаговый блок рассуждений | Модель учится проверять даты и таблицы перед выставлением `refusal` |
| **Контекстное окно** | Фрагменты контекста калиброваны под лимит | Токены промпта (p95: 1540 токенов) + ответ укладываются в `max_seq_length=2048` |

---

## 3. Подготовка датасета

Скрипт формирует 500 троек `{"prompt": ..., "chosen": ..., "rejected": ...}` в `labs/orpo/data/orpo_pairs.jsonl`:

```bash
uv run python labs/orpo/prepare_pairs.py
```

### Источники данных:
- Золотой корпус: `data/golden/plain-corpus-v2.jsonl`
- Метки и золотые чанки: `data/golden/plain-corpus-v2.labels.json`
- Реальные предсказания и ошибки: `docs/experiments/2026-11-10-prod-final-dev.predictions.jsonl`, `heldout.predictions.jsonl`
- Кэш чанков: `labs/orpo/data/chunks_cache.json` (4 073 чанка, гарантирует полную автономность без Postgres)

### Проверка датасета (smoke / dry-run):
```bash
uv run python labs/orpo/train_orpo_qwen3.py --dry-run
```

---

## 4. Обучение в Google Colab T4 GPU

Скрипт оптимизирован под бесплатный GPU Tesla T4 (15 GB VRAM) с использованием Unsloth 4-bit QLoRA и `trl.ORPOTrainer`.

### Вариант А: Запуск одной командой через automated runner

```bash
bash labs/orpo/run_colab_orpo.sh orpo-qwen3
```

Скрипт автоматически:
1. Проверит наличие датасета `labs/orpo/data/orpo_pairs.jsonl` (сгенерирует при необходимости).
2. Поймает свободный инстанс T4 GPU через пул аккаунтов (`colab claim --gpu T4 -s orpo-qwen3`).
3. Установит Unsloth и TRL на Colab.
4. Загрузит код и датасет.
5. Запустит обучение ORPO и экспортирует `Qwen3-1.7B-ORPO-Q4_K_M.gguf`.

---

### Вариант Б: Пошаговый запуск через `colab` CLI

#### 1. Выделение T4 GPU
```bash
colab claim --gpu T4 -s orpo-qwen3
# или для прямого создания:
colab new -s orpo-qwen3 --gpu T4 --keepalive
```

#### 2. Установка зависимостей в сессии
```bash
echo '!pip install -q unsloth "trl>=0.8.6" peft accelerate bitsandbytes' | colab exec -s orpo-qwen3
```

#### 3. Копирование файлов и запуск обучения
```bash
echo '!mkdir -p /content/labs/orpo/data /content/models/exported-orpo' | colab exec -s orpo-qwen3
colab exec -s orpo-qwen3 -f labs/orpo/train_orpo_qwen3.py

# Запуск ORPO
echo '!python /content/train_orpo_qwen3.py \
    --data /content/labs/orpo/data/orpo_pairs.jsonl \
    --model unsloth/Qwen3-1.7B \
    --max-seq-length 2048 \
    --beta 0.1 \
    --lr 5e-5 \
    --epochs 2 \
    --batch-size 2 \
    --grad-accum 4 \
    --optim paged_adamw_8bit \
    --export-dir /content/models/exported-orpo \
    --export-name Qwen3-1.7B-ORPO-Q4_K_M.gguf' | colab exec -s orpo-qwen3
```

#### 4. Скачивание квантованного GGUF
```bash
colab exec -s orpo-qwen3 "ls -lh /content/models/exported-orpo/"
# Артефакт готов для развертывания в llama-server:
# /content/models/exported-orpo/Qwen3-1.7B-ORPO-Q4_K_M.gguf
```

---

## 5. Чистый мерж и экспорт GGUF

Для гарантии воспроизводимости и исключения внутренних дефектов экспорта Unsloth:
1. LoRA-адаптер сохраняется в `safetensors` (`/content/outputs/qwen3-dpo-lora/`) и выгружается на HF Hub:
   [`p4ulbr4dl3y/Qwen3-1.7B-DPO-LoRA`](https://huggingface.co/p4ulbr4dl3y/Qwen3-1.7B-DPO-LoRA).
2. Выполняется чистый FP16 мерж весов через официальный PEFT:
   ```bash
   uv run python labs/orpo/merge_lora.py \
       --base Qwen/Qwen3-1.7B \
       --adapter /content/outputs/qwen3-dpo-lora \
       --out /content/models/merged/Qwen3-1.7B-DPO
   ```
3. Конвертация в GGUF через официальный скрипт llama.cpp:
   ```bash
   python /content/llama_src/convert_hf_to_gguf.py /content/models/merged/Qwen3-1.7B-DPO \
       --outfile /content/models/exported-orpo/Qwen3-1.7B-DPO-F16.gguf --outtype f16
   /content/llama/bin/llama-quantize \
       /content/models/exported-orpo/Qwen3-1.7B-DPO-F16.gguf \
       /content/models/exported-orpo/Qwen3-1.7B-DPO-Q4_K_M.gguf Q4_K_M
   ```
4. Финальный квантованный GGUF выгружается на HF Hub:
   [`p4ulbr4dl3y/Qwen3-1.7B-DPO-GGUF`](https://huggingface.co/p4ulbr4dl3y/Qwen3-1.7B-DPO-GGUF).

---

## 6. Результаты валидации (Held-out сплит, 128 вопросов)

Подробный отчёт: `docs/experiments/2026-11-10-dpo-evaluation.md`.

| Метрика | Baseline Qwen3 (`plain`) | Production Final (Base + Rewrite) | **DPO-aligned Qwen3 (Auto + Rewrite)** |
| :--- | :---: | :---: | :---: |
| **Refusal Correct** | 67.97% | 84.38% | **100.0%** (128/128, +15.62 п.п.) |
| **Citation Recall** | 16.41% | 35.16% | **36.33%** (2.2x рост vs plain) |
| **Citation Precision** | 28.50% | 45.25% | **35.00%** |
| **Retrieval Recall@10** | 88.67% | 88.67% | **88.67%** |
| **Doc Recall@10** | 100.0% | 100.0% | **100.0%** |

---

## 7. Параметры обучения (Гиперпараметры)

| Параметр | Значение | Обоснование |
|---|---|---|
| **Base Model** | `unsloth/Qwen3-1.7B` | Целевая компактная модель пайплайна ocrrag |
| **Max Seq Length** | 2048 | Гарантирует отсутствие OOM на T4 при батче 2 |
| **QLoRA Rank ($r$)** | 16 | Достаточная емкость адаптера для логики CoT |
| **QLoRA Alpha ($\alpha$)** | 32 | Стандартное масштабирование $2\times r$ |
| **Target Modules** | `q, k, v, o, gate, up, down` | Полная адаптация внимания и MLP-слоев |
| **ORPO Beta ($\beta$)** | 0.1 | Сбалансированный вес относительного штрафа |
| **Learning Rate** | $5 \times 10^{-5}$ | Рекомендованный LR для ORPO с косинусным шедулером |
| **Epochs** | 2 | 2 эпохи на 500 парах = 1 000 примеров (125 шагов оптимизации) |
| **Batch Size / Grad Accum** | 2 / 4 (effective batch = 8) | Стабильный градиент при экономном расходе VRAM (~4.8 GB из 15 GB) |
| **Optimizer** | `paged_adamw_8bit` | Устранение пиков фрагментации CUDA памяти |
| **Экспорт** | `Qwen3-1.7B-ORPO-Q4_K_M.gguf` | Нативная сборка в 4-bit quantization для продакшн `llama-server` |
