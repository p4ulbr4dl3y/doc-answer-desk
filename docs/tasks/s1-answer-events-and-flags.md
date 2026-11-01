---
id: s1-answer-events-and-flags
owner: session-1
scope:
  - packages/core/src/ocrrag_core/types.py
  - packages/core/src/ocrrag_core/__init__.py
  - packages/core/src/ocrrag_core/pipeline.py
  - packages/core/src/ocrrag_core/conformance/answerer.py
  - packages/core/tests/
  - packages/plugin-answerer-agent/src/ocrrag_plugin_answerer_agent/
  - packages/plugin-answerer-agent/tests/
  - packages/plugin-answerer-plain/src/ocrrag_plugin_answerer_plain/
  - packages/plugin-answerer-plain/tests/
  - packages/eval/src/ocrrag_eval/runner.py
  - packages/eval/tests/
  - apps/cli/src/ocrrag_cli/cli.py
  - apps/web/src/api/schema.d.ts
  - apps/web/src/api/types.ts
  - docs/tasks/s1-answer-events-and-flags.md
depends_on: [s1-llm-stream, contract-core-citation-blocks]
status: done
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
| `progress-sink` | `types.py`: `AnswerOptions.progress: ProgressSink | None`, `Field(default=None, exclude=True)` - колбэк не попадает ни в `model_dump`, ни в `hash_spec`; `Pipeline.ask(..., progress=)` |
| `events-typed` | `StepStarted(step, kind, query)`, `HitsFound(step, kind, query, hits, duration_ms)`, `AnswerCompleted(answer)`; `ProgressEvent` - их объединение |
| `typed-flags` | `Answer.refused: bool | None`, `Answer.truncated: bool`, `Answer.steps: tuple[AgentStep, ...]` |
| `attrs-cleaned` | из `_finish` обоих ответчиков убраны `steps`/`refused`/`truncated`/`chunks_seen`; `attrs` остался для `llm_calls`, `tool_calls`, `model` и т.п. |
| `agent-reports-steps` | `_run_tool` шлёт `StepStarted`/`HitsFound` на каждый вызов поиска, включая повторный из кеша; невалидные аргументы не репортятся; plain-ответчик sink не читает |
| `eval-reads-field` | `runner.py:_refused` возвращает `answer.refused`; `test_answers.py` ставит флаг на `Answer` |
| `unit-step-sequence` | `test_pipeline.py`: два поиска дают два шага `[1, 2]` с `kind="tool_search"`; `AnswerCompleted` приходит последним и несёт те же шаги; шаги собираются и без слушателя |

## Последствия

- `Answer.steps` заполняет ядро, а не плагин: прямой вызов `plugin.answer()` возвращает пустой кортеж,
  поэтому тесты плагинов проверяют события sink-а, а не поле ответа.
- Конформанс `answerer` проверяет типы флагов и шагов, но не требует непустого `steps` - агент
  репортит шаги только через колбэк.
- `apps/cli` печатает `Answer.model_dump()`, поэтому `refused`/`truncated`/`steps` появляются в
  `--json` без правок CLI.
- Схема API потяжелела аддитивно (`AgentStep`, новые поля `Answer`); `apps/web` пока продолжает
  выводить обрезку из текста - это заменяется в `s1-web-live-answer`.
