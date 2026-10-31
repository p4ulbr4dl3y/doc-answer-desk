---
id: s1-answer-events-and-flags
owner: session-1
scope:
  - packages/core/src/ocrrag_core/types.py
  - packages/core/src/ocrrag_core/pipeline.py
  - packages/core/src/ocrrag_core/conformance/answerer.py
  - packages/core/tests/
  - packages/plugin-answerer-agent/src/ocrrag_plugin_answerer_agent/
  - packages/plugin-answerer-plain/src/ocrrag_plugin_answerer_plain/
  - packages/eval/src/ocrrag_eval/runner.py
  - apps/cli/src/ocrrag_cli/cli.py
  - apps/web/src/api/schema.d.ts
  - apps/web/src/api/types.ts
  - docs/tasks/s1-answer-events-and-flags.md
depends_on: [s1-llm-stream, contract-core-citation-blocks]
status: planned
dod:
  - progress-sink
  - events-typed
  - typed-flags
  - attrs-cleaned
  - agent-reports-steps
  - eval-reads-field
  - unit-step-sequence
---

# s1-answer-events-and-flags: шаги и флаги как данные

## Зачем

Ответчик уже считает шаги, отказы и обрезку, но складывает их строками в `Answer.attrs`
(`plugin-answerer-agent/answerer.py`, `_finish`: `steps`, `truncated`, `refused`, `chunks_seen`).
`eval` читает `attrs["refused"]` (`packages/eval/src/ocrrag_eval/runner.py:167`), а web выводит
обрезку из регулярки по тексту (`apps/web/src/lib/answer.ts:195`). Это машинные факты в поле для
плоских пользовательских атрибутов.

## Границы

- Входит: `Answer.refused`, `Answer.truncated`, `Answer.steps`; тип шага; `AnswerOptions.progress`
  (колбэк, не порт); события `StepStarted`/`HitsFound`/`AnswerCompleted`; чистка `attrs`;
  правка eval и CLI.
- Не входит: `answer_stream()` в протоколе `Answerer` (ADR-0035: сигнатура не меняется), SSE
  (следующий таск), изменение нумерации цитат в тексте.

## Решения

- **Колбэк в опциях вместо нового метода порта.** `Answerer.answer` не меняется, все плагины
  остаются валидными; компилятор заставляет их игнорировать необязательный колбэк.
- **Колбэк имеет потребителя в этом же таске.** `Pipeline.ask` создаёт sink, который собирает
  `Answer.steps`; SSE в следующем таске передаст тот же sink наружу. Поле не остаётся мёртвым
  (`ARCH020`).
- **Шаг - типизированная запись, а не строка.** `AgentStep(step, kind, query, hits, duration_ms)`;
  `kind` из `retrieve | tool_search | rerank | generate`.
- **Отказ и обрезка перестают быть текстом.** `refused=True` при отсутствии резолвящихся цитат
  (как сейчас в `_finish`), `truncated=True` при `finish_reason == "length"`; `attrs` теряет
  дублирующие ключи, а `truncated`-маркер в тексте остаётся ради CLI-логов.

## DoD

| DoD | Где |
|---|---|
| `progress-sink` | `AnswerOptions.progress: ProgressSink | None`, `Pipeline.ask` собирает шаги |
| `events-typed` | `StepStarted`/`HitsFound`/`AnswerCompleted` в `types.py` |
| `typed-flags` | `Answer.refused`, `Answer.truncated`, `Answer.steps` |
| `attrs-cleaned` | из `_finish` убраны `steps`/`refused`/`truncated`/`chunks_seen` |
| `agent-reports-steps` | агент сообщает шаг из `_run_tool`, plain-ответчик молча игнорирует sink |
| `eval-reads-field` | `runner.py` читает `answer.refused`, тест `metrics` не меняет поведение |
| `unit-step-sequence` | unit: два поиска дают два шага в порядке возрастания `step` |
