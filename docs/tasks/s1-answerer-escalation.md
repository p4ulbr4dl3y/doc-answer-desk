---
id: s1-answerer-escalation
owner: session-1
scope:
  - packages/core/src/ocrrag_core/types.py
  - packages/core/src/ocrrag_core/spec.py
  - packages/core/src/ocrrag_core/stage_kinds.py
  - packages/core/src/ocrrag_core/pipeline.py
  - packages/core/src/ocrrag_core/rules.py
  - packages/core/src/ocrrag_core/ports.py
  - packages/core/src/ocrrag_core/__init__.py
  - packages/core/src/ocrrag_core/conformance/
  - packages/core/tests/
  - packages/plugin-answerer-agent/src/ocrrag_plugin_answerer_agent/
  - packages/plugin-answerer-agent/tests/
  - services/src/ocrrag_services/service.py
  - services/src/ocrrag_services/sessions.py
  - services/tests/
  - apps/api/src/ocrrag_api/app.py
  - apps/api/src/ocrrag_api/schemas.py
  - apps/api/tests/
  - apps/web/src/api/schema.d.ts
  - docs/contracts/ports@1.md
  - docs/tasks/s1-answerer-escalation.md
  - docs/adr/0048-answerer-escalation.md
  - docs/experiments/2026-11-01-escalation-on-metal.md
depends_on: [s1-answer-events-and-flags, contract-core-citation-blocks]
status: doing
dod:
  - prior-typed
  - chain-in-spec
  - escalate-flag
  - deep-prompt
  - multi-query-fusion
  - unit-core
  - real-run
---

# s1-answerer-escalation: глубокий поиск по требованию после отказа

## Зачем

`plain` отвечает одним проходом. Когда нужный факт лежит в чанке, который реранкер
поставил 35-м, ответчик честно отказывается - и пользователь ничего не может сделать.
Агентский цикл этот кейс переживает, но как дефолт он дорог: лишние вызовы модели на
каждый вопрос, включая те, где отказ верен.

Нужна вторая ступень **по требованию**: клиент нажимает «глубокий поиск», первая
ступень отдаёт свой отказ второй, вторая ищет другими запросами.

## Что делается

1. Контракт (аддитивно, ADR-0035): `PriorAttempt` (отказ + уже показанные `chunk_ids` +
   выполненные запросы), `AnswerOptions.prior`, `Answer.escalation: EscalationInfo`
   (кто, чем кончилось, сколько стоило - типизированно, не через `attrs`),
   `StepKind += escalate`, `budget.escalation_s`.
2. Спека: вторая стадия `answerer` с `id`, у первой `escalate_to: <id>`; глубина 1,
   валидация ids/целей/циклов в `validate_structure`.
3. `Pipeline.ask(escalate=False)`: вторая ступень вызывается только при
   `Answer.refused is True` и только по флагу; получает те же `hits`, `history` с
   отказом, `prior`; падение/таймаут второй ступени возвращает первый ответ плюс
   `Answer.escalation` с `outcome="failed"` и причиной в `error`.
4. Мульти-запрос в туле: `queries: 1..3`, `MultiSearchFn` в core (RRF-слияние,
   реранк по исходному вопросу-якорю), повторы помечены и посчитаны.
5. Промпты: агентский учит `queries`, режим восстановления объясняет, что уже
   проверено, и требует `ОТКАЗ` после 2-3 раундов без новых чанков.
6. API: `escalation: "off"|"auto"` в `POST /ask` и `POST /ask/stream`, дефолт `off`.

## DoD

- `make check` зелёный; `arch` без новых нарушений.
- Тесты: цепочка (валидация, триггер, деградация, бюджет, шаги), `retrieve_many`
  (слияние, якорь), агент (`queries`, повторы, промпт), сервис (on-demand), API (поле).
- Реальный прогон на Metal: отказ → глубокий поиск на `gs1-239` и на must-refuse;
  метрики `rescue_rate`, `fabrication_rate`, латентность.
