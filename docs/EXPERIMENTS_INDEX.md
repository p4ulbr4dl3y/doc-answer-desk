# Тематический указатель экспериментов

Здесь ссылки на отчёты из [журнала](experiments/README.md), сгруппированные по основной
теме названия. Исследование может относиться и к другим темам. Дата и окружение важны:
цифры и рекомендации нельзя переносить на другой корпус, модель или production без сверки.
Отчёты, сырые файлы и команды не изменялись; для каждого результата смотрите сам отчёт.

## OCR, разметка и чанки

- [2026-11-11-format-fidelity](experiments/2026-11-11-format-fidelity.md) — синтетическая проверка извлечения форматов
- [2026-11-12-ocr-reliability-digital-trust-and-coverage](experiments/2026-11-12-ocr-reliability-digital-trust-and-coverage.md) — надёжность гибридного OCR: доверие к слою текста и чернила покрытия

- [2026-10-29-chunker-audit](experiments/2026-10-29-chunker-audit.md) — 2026-10-29 — аудит корпуса перед тюнингом чанкера
- [2026-10-29-chunker-grid](experiments/2026-10-29-chunker-grid.md) — 2026-10-29 — сетка бюджета и перекрытия на референсном корпусе
- [2026-10-29-ocr-parser-tolerance](experiments/2026-10-29-ocr-parser-tolerance.md) — 2026-10-29 — терпимость парсера: страница не теряется из-за одного маркера
- [2026-10-29-parser-bbox-tolerance](experiments/2026-10-29-parser-bbox-tolerance.md) — 2026-10-29 — битый bbox не должен стоить страницы
- [2026-10-30-chunk-size-vs-rerank](experiments/2026-10-30-chunk-size-vs-rerank.md) — 2026-10-30 — размер чанка при включённом реранке: 500 против 800
- [2026-10-30-chunker-table-headers](experiments/2026-10-30-chunker-table-headers.md) — 2026-10-30 — шапка таблицы и целостность строки в чанкере
- [2026-11-01-ocr-ru-cpu](experiments/2026-11-01-ocr-ru-cpu.md) — 2026-11-01 - качество OCR на русском: CPU-набор
- [2026-11-01-ocr-ru-crops](experiments/2026-11-01-ocr-ru-crops.md) — 2026-11-01 - кропы: распознавание отдельно от детекции
- [2026-11-02-layout-audit](experiments/2026-11-02-layout-audit.md) — Разметка корпуса: где она врёт и что чинится без человека
- [2026-11-03-ocr-paddle-layout](experiments/2026-11-03-ocr-paddle-layout.md) — 2026-11-03 - paddle-разметчик: layout и таблицы поверх PP-OCRv6
- [2026-11-09-ocr-eval-paddle-vs-uocr2](experiments/2026-11-09-ocr-eval-paddle-vs-uocr2.md) — Эксперимент: Сравнительный Eval OCR для прода — PaddleOCR vs Unlimited OCR 2 vs Hybrid Router

## Поиск, эмбеддинги и реранжирование

- [2026-10-30-bm25-v1](experiments/2026-10-30-bm25-v1.md) — 2026-10-30 — BM25 на golden-set v1: первая ступень впервые меняет кандидатов
- [2026-10-30-contextual-retrieval](experiments/2026-10-30-contextual-retrieval.md) — 2026-10-30 — contextual retrieval: префикс к чанку на ингесте, A/B на dev
- [2026-10-30-golden-retrieval](experiments/2026-10-30-golden-retrieval.md) — 2026-10-30 — golden set: dense, hybrid и rerank на dev и heldout
- [2026-10-30-lexical-bm25](experiments/2026-10-30-lexical-bm25.md) — 2026-10-30 — BM25 вместо `ts_rank_cd` в лексической ветке
- [2026-10-30-lexical-or-semantics](experiments/2026-10-30-lexical-or-semantics.md) — 2026-10-30 — лексический запрос: AND → OR
- [2026-11-05-embed-server-flags](experiments/2026-11-05-embed-server-flags.md) — Флаги эмбеддера на CPU: контекст и слоты скорости не дают
- [2026-11-08-deep-search-dataset](experiments/2026-11-08-deep-search-dataset.md) — Датасет для агента-искателя из тех же трейсов (8 ноября)
- [2026-11-08-hybrid-join](experiments/2026-11-08-hybrid-join.md) — Гибрид: отвечает ли plain по окну искателя
- [2026-11-08-searcher-dataset-v2](experiments/2026-11-08-searcher-dataset-v2.md) — Searcher v2: 1911 решений из 1409 отказов (8 ноября)
- [2026-11-08-searcher-rft](experiments/2026-11-08-searcher-rft.md) — RFT искателя: сначала починить награду, потом учиться на своих ошибках
- [2026-11-08-searcher-stand](experiments/2026-11-08-searcher-stand.md) — Стенд искателя: 14 из 22, и ошибка, которая обесценила половину метрик
- [2026-11-09-plain-v8-and-search-v9](experiments/2026-11-09-plain-v8-and-search-v9.md) — plain v8 и search v9: наборы, которые проверяет корпус, а не учитель (9 ноября)
- [2026-11-09-reranker-pareto-analysis](experiments/2026-11-09-reranker-pareto-analysis.md) — Парето-оптимизация реранкера: глубина отбора (top_n) vs Recall@10 vs Latency
- [2026-11-09-retrieval-v2-corpus-v2](experiments/2026-11-09-retrieval-v2-corpus-v2.md) — retrieval-v2 на corpus-v2: датасет и замер
- [2026-11-10-search-v9-rebuild](experiments/2026-11-10-search-v9-rebuild.md) — search v9 пересобран: набор, который проходит свои же гейты (10 ноября)
- [2026-11-10-search-v9-stand](experiments/2026-11-10-search-v9-stand.md) — search v9: SFT, GGUF и стенд v2 (дефект преждевременного стопа)

## Ответы, промпты и эскалация

- [2026-10-30-answer-metrics](experiments/2026-10-30-answer-metrics.md) — 2026-10-30 — метрики ответа: первый живой прогон агента
- [2026-10-30-answer-window](experiments/2026-10-30-answer-window.md) — 2026-10-30 — окно ответчика: эталон должен доезжать до модели
- [2026-11-01-plain-prompt-and-verdict](experiments/2026-11-01-plain-prompt-and-verdict.md) — 2026-11-01 - plain: промпт по существу вопроса и структурный отказ
- [2026-11-04-refusal-signal](experiments/2026-11-04-refusal-signal.md) — Где живёт отказ: пять способов заставить модель говорить «данных нет»
- [2026-11-08-prompt-regression](experiments/2026-11-08-prompt-regression.md) — Пять кейсов под правку промпта `plain`: что они показали на Metal
- [2026-11-09-answerer-prod-heldout](experiments/2026-11-09-answerer-prod-heldout.md) — Валидация продакшн-пайплайна на Held-out сплите (128 вопросов)
- [2026-11-09-answerer-v10-eval](experiments/2026-11-09-answerer-v10-eval.md) — Сравнительный эвал Answerer v10 vs Base на plain-corpus-v2 (Held-out + Dev)
- [2026-11-09-answerer-v2-corpus-v2](experiments/2026-11-09-answerer-v2-corpus-v2.md) — End-to-End Answerer на plain-corpus-v2: dense vs hybrid-rerank
- [2026-11-09-guard-and-window-analysis](experiments/2026-11-09-guard-and-window-analysis.md) — Анализ эскалации: Guard против галлюцинаций (№2) и окно контекста max_hits (№3)
- [2026-11-09-plain-rewrite-corpus-v2](experiments/2026-11-09-plain-rewrite-corpus-v2.md) — Эскалация Plain → Rewrite на plain-corpus-v2: спасение поиска vs ложные ответы на отказах
- [2026-11-09-plain-rewrite-escalation](experiments/2026-11-09-plain-rewrite-escalation.md) — plain → rewrite: эскалация на отказ, и что из этого вышло на Metal
- [2026-11-09-temperature-ablation](experiments/2026-11-09-temperature-ablation.md) — Арабляция параметров генерации Answerer: Temperature (0.0 vs 0.2) и Max Tokens (400 vs 512)
- [2026-11-10-answerer-qwen3-dev](experiments/2026-11-10-answerer-qwen3-dev.md) — Валидация Answerer Qwen3-1.7B на Dev сплите: структурированный вердикт (json_schema) против near-miss ловушек
- [2026-11-10-answerer-qwen3-heldout](experiments/2026-11-10-answerer-qwen3-heldout.md) — Валидация Answerer Qwen3-1.7B vs Base LFM3 на Held-out сплите
- [2026-11-10-prod-final-evaluation](experiments/2026-11-10-prod-final-evaluation.md) — Финальная валидация Production-стека: Prompts, Auto-Cascade & Dual-Aspect Rewrite
- [2026-11-10-qwen3-hybrid-tables](experiments/2026-11-10-qwen3-hybrid-tables.md) — Валидация гибридного формата таблиц (GFM Markdown / HTML) на Qwen3-1.7B (Dev сплит)
- [2026-11-10-qwen3-rewrite-formats](experiments/2026-11-10-qwen3-rewrite-formats.md) — Бенчмарк форматов рерайтера на Qwen3-1.7B с гибридным поиском и реранкером
- [2026-11-10-qwen3-thinking-comparison](experiments/2026-11-10-qwen3-thinking-comparison.md) — Сравнение режимов мышления на Qwen3-1.7B: JSON-поле (GBNF) против нативного `<think>`
- [2026-11-10-qwen3-thinking-json](experiments/2026-11-10-qwen3-thinking-json.md) — Валидация Thinking-режима (Вариант 1: JSON field reasoning) на Qwen3-1.7B
- [2026-11-10-rewrite-answerer](experiments/2026-11-10-rewrite-answerer.md) — fallback rewriter: замена агентного ReAct loop на single-pass query reformulation
- [2026-11-18-answerer-gemma4-vs-qwen3-base](experiments/2026-11-18-answerer-gemma4-vs-qwen3-base.md) — Gemma 4 E2B it против базовой Qwen3-1.7B на прод-спеке: цитаты, отказы, таблицы, бюджет 400 против 1200

## Обучение и подготовка данных

- [2026-11-02-lfm3-plain-adapter](experiments/2026-11-02-lfm3-plain-adapter.md) — LoRA-адаптер LFM3-1.7B для `plain`-ответчика
- [2026-11-02-plain-sft-dataset](experiments/2026-11-02-plain-sft-dataset.md) — Датасет для `plain`: сборка, цена, узкое место
- [2026-11-03-sft-v4-window-and-teacher](experiments/2026-11-03-sft-v4-window-and-teacher.md) — v4: the served window, the fact gate, and a teacher that is one slow core
- [2026-11-06-deep-v2-dataset](experiments/2026-11-06-deep-v2-dataset.md) — Deep v2: датасет из трейсов, длина промптов и цена ререранка
- [2026-11-06-sft-window-probe](experiments/2026-11-06-sft-window-probe.md) — Окно SFT v2: что влезает в T4 и сколько стоит шаг
- [2026-11-07-deep-sft-run](experiments/2026-11-07-deep-sft-run.md) — SFT v2: одна эпоха на двух T4 и что она на самом деле выучила
- [2026-11-08-plain-from-deep](experiments/2026-11-08-plain-from-deep.md) — Добор plain ответами глубокого датасета (8 ноября)
- [2026-11-09-plain-v9-sft](experiments/2026-11-09-plain-v9-sft.md) — plain v9: SFT на прозаическом промпте, GGUF и стык с искателем
- [2026-11-10-dpo-evaluation](experiments/2026-11-10-dpo-evaluation.md) — Валидация DPO/ORPO выравнивания Qwen3-1.7B (Held-out & Dev)
- [2026-11-10-plain-v10-sft](experiments/2026-11-10-plain-v10-sft.md) — plain v10: чистый датасет без утечек, SFT в Kaggle 2xT4, GGUF и боевой eval

## Стенды, окружение и прочее

- [2026-10-29-eval-overlap-ab](experiments/2026-10-29-eval-overlap-ab.md) — 2026-10-29 — eval-гейт и A/B перекрытия 60 против 120
- [2026-10-30-golden-v1](experiments/2026-10-30-golden-v1.md) — 2026-10-30 — golden set v1: расширение до 250 вопросов и срез трудности
- [2026-10-31-colab-eval](experiments/2026-10-31-colab-eval.md) — 2026-10-31 — полный eval на T4 в Colab: retrieval, реранкер и агент
- [2026-10-31-plain-vs-agent](experiments/2026-10-31-plain-vs-agent.md) — 2026-10-31 - plain и agent на одном retrieval и одной модели
- [2026-11-01-colab-quality-suite](experiments/2026-11-01-colab-quality-suite.md) — 2026-11-01 - eval-набор на T4: что он измерил, а где оказался лёгким
- [2026-11-01-escalation-on-metal](experiments/2026-11-01-escalation-on-metal.md) — Вторая ступень на реальной модели и данных
- [2026-11-07-stand-defects](experiments/2026-11-07-stand-defects.md) — Стенд на Q4_K_M: аудит самого стенда и первые числа
- [2026-11-08-mlx-quants](experiments/2026-11-08-mlx-quants.md) — Кванты для Metal: реранкер, эмбеддер, ответчик
- [2026-11-08-mlx-stand](experiments/2026-11-08-mlx-stand.md) — Стенд на Metal: три стадии на MLX без правок спеки
- [2026-11-09-load-benchmark-firebat-vs-t4](experiments/2026-11-09-load-benchmark-firebat-vs-t4.md) — Стресс-тест RPS и сайзинг ноды: Colab T4 (GPU) vs Firebat (CPU Ryzen 5 7430U)
- [2026-11-09-plain-v9-stand](experiments/2026-11-09-plain-v9-stand.md) — Стенд plain v7 на plain v9: набор читаем, отказывает промпт (9 ноября)
- [2026-11-09-v2-hybrid-seam](experiments/2026-11-09-v2-hybrid-seam.md) — Стык в мире v2: отвечает ли plain по окну искателя, когда в корпусе есть клетки
- [2026-11-10-plain-v9-audit](experiments/2026-11-10-plain-v9-audit.md) — plain v9 прочитан заново: три находки, ни одна не про метки (10 ноября)

- [2026-11-13-reliability](experiments/2026-11-13-reliability/REPORT.md) — 2026-11-13 — надёжность на Colab: retrieval, ответы, отказы, stress, OOD, multi-hop, OCR, latency; вердикт not production-ready

## Как поддерживать

При добавлении отчёта добавьте ссылку в одну из групп. `make docs-check` проверяет
наличие ссылок на все Markdown-отчёты и существование целей; другие форматы и качество
результатов проверяются отдельно.
