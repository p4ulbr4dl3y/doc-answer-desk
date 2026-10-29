---
id: s1-agent-loop-hardening
owner: session-1
scope:
  - packages/plugin-answerer-agent/**
  - packages/core/src/ocrrag_core/types.py
  - packages/core/tests/test_agentic.py
  - packages/session-jsonl/**
  - configs/pipeline/**
  - docs/contracts/ports@1.md
  - docs/adr/0010-agent-loop-policy.md
  - docs/tasks/s1-agent-loop-hardening.md
depends_on: [s1-agent-answerer, s1-agent-sessions-jsonl]
status: done
dod:
  - strict-citations
  - history-evidence
  - progress-and-call-caps
  - context-budget
  - retries-and-finish-reason
  - metrics-and-tests
  - make-check-green
---

# s1-agent-loop-hardening: честный и предсказуемый агентский цикл

## Цель
Довести единственный тул `search_documents` до состояния, которому можно верить:
цитаты только из увиденных фрагментов, доказательства переживают ход диалога,
контекст не переполняется, цикл не ходит по кругу, транзиентные ошибки ретраятся.

## Решение
- **Строгие цитаты.** Плагин больше не подставляет первые `seen`-чанки, если модель
  ничего не процитировала: пустые цитаты честнее нерелевантных. `agent.yaml` выключает
  `answer.auto_citations`, чтобы ядро не добавило fallback сверху. Стартовый хит
  считается увиденным, только если его блок реально попал в промпт.
- **Доказательства из истории.** `Turn` получает `citations`; `SessionLog.history()`
  заполняет их из `AssistantMessage`. Агент разрешает `[chunk_id]` и в текущих `Hit`,
  и в цитатах прошлых ходов.
- **Прогресс и лимиты.** Кэш нормализованных запросов, сообщение о повторе, явный
  пустой результат, счётчик шагов без новых чанков, `max_tool_calls` и
  `max_tool_calls_per_step`.
- **Бюджет контекста.** История режется по токенам, каждый тул-результат ограничен,
  перед каждым запросом сообщения ужимаются под `context_window - reserve_tokens`.
  Удаляются только ходы истории: пара `assistant.tool_calls` + `tool` не разрывается.
- **Без лишнего вызова.** Если раунд уже вернул ответ без тул-колов, он и есть финальный;
  повторный запрос к модели делается только когда цикл форсирует финал.
- **Ретраи и обрезка.** `LlmFailed`/transport ретраятся с backoff внутри `_chat`;
  `finish_reason=length` делает один ремонтный вызов, иначе ответ помечается обрезанным.
- **Ошибки тула - модели.** Транзиентный или постоянный сбой поиска возвращается
  как текст тул-результата, а не роняет весь ход.
- **Метрики.** `Answer.attrs`: `llm_calls`, `tool_calls`, `searches`, `duplicate_searches`,
  `chunks_seen`, `history_citations`, `citations`, `truncated`.

## Не входит
- второй тул и `get_document`/neighbor expansion;
- eval-гейт и golden-set (`s1-eval-harness`);
- reasoning-модели и `reasoning_content`;
- стриминг и параллельные тул-вызовы.

## DoD
- Модель без цитат -> `citations == ()`, `attrs["citations"] == "none"`.
- Цитата из прошлого хода разрешается через `Turn.citations`.
- Повторный запрос не вызывает поиск второй раз; пустой результат объяснён модели.
- `max_tool_calls_per_step`/`max_tool_calls` ограничивают стоимость.
- Два шага без новых чанков останавливают цикл и форсируют финальный ответ.
- Длинная история/тул-результат ужимаются под окно, а не роняют запрос.
- 500 ретраится; `finish_reason=length` ремонтируется.
- `make check` зелёный.
