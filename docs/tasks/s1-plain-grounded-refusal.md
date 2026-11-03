---
id: s1-plain-grounded-refusal
owner: session-1
scope:
  - packages/plugin-answerer-plain/src/ocrrag_plugin_answerer_plain/
  - packages/plugin-answerer-plain/tests/
  - packages/lib-answer/src/ocrrag_lib_answer/
  - packages/lib-answer/tests/
  - docs/tasks/s1-plain-grounded-refusal.md
  - docs/experiments/2026-11-01-plain-prompt-and-verdict.md
depends_on: [s1-answer-events-and-flags]
status: doing
dod:
  - prompt-rewritten
  - json-verdict
  - ab-measured
---

# s1-plain-grounded-refusal: промпт plain и структурный отказ

## Зачем

`plain` отвечал на вопросы вне корпуса: на «погоду на Марсе», на налог Казахстана, на
SEC - с цитатами из посторонних фрагментов. Причина не в модели, а в протоколе: отказ
выражался текстовым маркером `ОТКАЗ:`, а плагин считал отказ с цитатой обычным ответом.

## Что делается

- `DEFAULT_SYSTEM_PROMPT` переписан по секциям Ответ / Точность / Границы / Отказ:
  числа и единицы дословно, таблицы по заголовкам, OCR-мусор игнорируется, смежная
  тема - это отказ, в отказе нет ссылок.
- `json_verdict: bool = False`: ответ приходит как `{"answer", "refusal"}`, вердикт
  читается полем, а не текстом; маркер остаётся fallback, если провайдер игнорирует
  `response_format`. В этом режиме стриминг выключен: дельты JSON - не текст ответа.
  Режим поддержан обоими ответчиками: инструкция и терпимый парсер лежат в
  `ocrrag_lib_answer.verdict`, иначе агентская ступень снова считает "найти не удалось"
  ответом (`refused=False`) - на прогоне 250 вопросов это дало 2 таких случая из 7.
- Замер: 9 вопросов × 3 прогона, 0/12 верных отказов у старого промпта, 12/12 у нового,
  ложные ответы на SEC/Казахстан/Марс/аренду ушли.
- Провайдер отзывает `response_format`: на сборке датасета 1 запрос из ~30 упал с
  `400 This response_format type is unavailable now`, то есть без fallback это проваленный
  ответ пользователю. Плагин держит второй клиент без `response_format` и на такой 400
  повторяет один раз текстом: вердикт снова читается маркером `ОТКАЗ:`, в трейсе
  `verdict=text-fallback`. Схема живёт в `extra_body`, поэтому «убрать поле» = другой клиент.

## DoD

- Тесты плагина зелёные, в том числе на `prior` в conformance.
- Отчёт с числами в `docs/experiments/`.
