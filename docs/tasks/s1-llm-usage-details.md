---
id: s1-llm-usage-details
owner: session-1
scope:
  - packages/lib-llm/src/ocrrag_lib_llm/client.py
  - packages/lib-llm/tests/
  - packages/plugin-answerer-plain/src/ocrrag_plugin_answerer_plain/answerer.py
  - packages/plugin-answerer-agent/src/ocrrag_plugin_answerer_agent/answerer.py
  - docs/tasks/s1-llm-usage-details.md
depends_on: [s1-llm-client, s1-answerer-escalation]
status: done
dod: [reasoning-parsed, usage-details-parsed, cost-kept, plugins-report-them, tests-green]
---

# s1-llm-usage-details: не терять то, за что заплатили

## Почему
`ChatClient` читал из ответа три счётчика и `message.content`. Всё остальное
отбрасывалось: `reasoning_content`, `prompt_tokens_details.cached_tokens`,
`completion_tokens_details.reasoning_tokens`, `cost` и `opencode.list_cost`. Это ровно те
поля, по которым видно, почему запрос оказался дорогим (кэш не попал, модель думала) и
откуда взялся счёт провайдера. Пока режим - `reasoning_effort: none`, потерь нет; но
решение о `low` на второй ступени (ADR-0058) потребует измерения, а мерить было нечем.

Отдельный риск: у thinking-моделей текст уезжает в `reasoning_content`, а `content`
приходит пустым (это уже ловили на LFM3). Такой ответ неотличим от «модель промолчала»,
если клиент не читает оба поля.

## Что сделано
- `Usage` (+`cached_tokens`, `reasoning_tokens`, `cost_usd`, `list_cost_usd`). Деньги -
  `None`, когда сервер цену не назвал, и `0.0`, когда назвал ноль: подписка и отсутствие
  цены - разные факты.
- `Reply.reasoning` и `Delta.reasoning`: рассуждение живёт отдельно от `content` и
  складывается в `accumulate_stream` из обоих имён поля (`reasoning_content`, `reasoning`).
- Плагины `plain` и `agent` кладут в `Answer.attrs` `cached_tokens`, `reasoning_tokens`,
  `reasoning_chars`, `cost_usd`, `list_cost_usd`. Это трейс, а не данные для ветвления
  (ADR-0035): по ним ничего не решается, они только логируются и попадают в датасет.
- Порт не менялся: поля аддитивные, `attrs` уже был открытым словарём. `port@1` остаётся.

## DoD
- thinking-поля парсятся в обоих режимах (полный ответ и стрим) и не попадают в `content`;
- `cached_tokens`/`reasoning_tokens`/`cost_usd` доезжают до `Answer.attrs`;
- тесты на оба имени поля, на нестроковое значение, на «цены нет» и «цена ноль»;
- `make lint arch typecheck` и пакетные тесты зелёные.

## Итог

Закрыто 2026-11-12 по DoD. Все критерии проверены:
- `reasoning-parsed`: `Reply.reasoning`, `Delta.reasoning`, `accumulate_stream`, парсинг `reasoning_content` и `reasoning` без утечки в `content`.
- `usage-details-parsed`: `Usage` содержит `cached_tokens`, `reasoning_tokens`, `cost_usd`, `list_cost_usd`.
- `cost-kept`: разделение отсутствия цены (`None`) и бесплатного вызова (`0.0`).
- `plugins-report-them`: плагины `plain` и `agent` транслируют метрики в `Answer.attrs`.
- `tests-green`: тесты `test_chat_client.py` и `test_stream.py` зелёные, `make check` проходит.
