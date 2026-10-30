---
id: s1-agent-loop-reliability
owner: session-1
scope:
  - packages/plugin-answerer-agent/**
  - packages/lib-llm/**
  - packages/core/src/ocrrag_core/errors.py
  - packages/core/src/ocrrag_core/__init__.py
  - packages/core/src/ocrrag_core/packing.py
  - packages/core/tests/test_pure_functions.py
  - docs/adr/0017-agent-turn-budget.md
  - docs/contracts/ports@1.md
  - docs/tasks/s1-agent-loop-reliability.md
depends_on: [s1-agent-loop-hardening, s1-llm-client]
status: done
dod:
  - usage-telemetry
  - script-aware-estimate
  - context-overflow-recovery
  - turn-budget
  - non-destructive-shrink
  - citation-prose-only
  - make-check-green
---

# s1-agent-loop-reliability: бюджет хода и честный учёт контекста

## Цель
Закрыть четыре риска, которые видны только на живом провайдере: недооценка русских
токенов, потерянный `usage`, отсутствие wall-clock бюджета внутри цикла и
неразрушающее сжатие тул-результатов. Политика цитат и шагов из ADR-0010 не меняется.

## Решение (ADR-0017)
- `estimate_tokens` считает кириллицу как 2.5 символа на токен; нижняя граница `len / 4`
  сохраняется.
- `ChatClient` парсит `usage` в `Reply.usage`; плагин пишет `prompt_tokens` и
  `completion_tokens` в `Answer.attrs` и корректирует оценку промпта на остаток хода.
- `ContextOverflow` (400/413/422 с признаками переполнения) - отдельный тип: одно
  агрессивное сжатие и повтор, второй отказ - `PermanentError`.
- `turn_budget_s` + `final_reserve_s`: новый раунд не стартует при остатке меньше резерва,
  финальный вызов получает остаток бюджета, ретраи не выходят за него. Нет времени на
  финал - честный `EMPTY_ANSWER` и `attrs["deadline"]="hit"`.
- Сжатие тул-результата - пере-рендер из `Hit` с сохранением заголовка чанка.
- Маркеры цитат ищутся только в прозе: блоки кода и markdown-ссылки не считаются.

## Не входит
- answer-метрики и A/B agent vs plain: `s1-eval-answer-metrics` (status: planned);
- семантическая проверка поддержки цитаты: eval-метрика, не рантайм;
- общий conformance-харнесс для цикла: нужен сценарный LLM-транспорт в core, отдельный таск;
- второй тул, стриминг, параллельные тул-вызовы, reasoning.

## DoD
- `usage` из ответа попадает в `Reply.usage`, суммы - в `Answer.attrs`; битый `usage` не ломает ответ.
- Оценка русского текста не ниже фактической на тестовой фикстуре (2.5 символа на токен).
- Ответ провайдера «контекст переполнен» приводит к одному сжатию и повтору, а не к падению хода.
- Ход укладывается в `turn_budget_s`; при исчерпании возвращается ответ с `deadline=hit`.
- После сжатия каждый тул-результат сохраняет заголовок `[chunk_id]`.
- `[id]` в блоке кода и `[text](url)` не становятся цитатами.
- `make check` зелёный.
