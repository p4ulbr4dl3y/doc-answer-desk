---
id: s1-web-scoped-chat
owner: session-1
scope:
  - apps/web/src/components/Composer.tsx
  - apps/web/src/components/DocumentPicker.tsx
  - apps/web/src/components/RequestSettings.tsx
  - apps/web/src/routes/NewChatScreen.tsx
  - apps/web/src/routes/SessionScreen.tsx
  - apps/web/src/routes/CorpusScreen.tsx
  - apps/web/e2e/scoped-chat.spec.ts
  - apps/web/src/api/client.ts
  - apps/web/src/api/queries.ts
  - apps/web/src/api/schema.d.ts
  - apps/web/src/lib/search.ts
  - apps/web/src/lib/search.test.ts
  - apps/api/src/ocrrag_api/schemas.py
  - apps/api/src/ocrrag_api/app.py
  - apps/api/tests/test_api.py
  - services/src/ocrrag_services/service.py
  - services/src/ocrrag_services/sessions.py
  - packages/core/src/ocrrag_core/pipeline.py
  - docs/tasks/s1-web-scoped-chat.md
depends_on: [s1-web-search-workbench]
status: done
dod:
  - at-picker
  - filter-chips
  - strict-mode
  - api-max-per-document
  - e2e-scoped-ask
---

# s1-web-scoped-chat: вопрос по выбранным документам

## Зачем

`AskRequest` принимает `document_ids`, `k` и `candidates` (`apps/api/src/ocrrag_api/schemas.py:66`),
`POST /ask` строит `StoreFilter` (`app.py:412`), но UI не отправляет ничего из этого. Вопрос всегда
идёт по всему корпусу, хотя хранилище умеет сужать поиск.

## Границы

- Входит: пикер `@`, чипы выбранных документов, строгий режим, `k`/`candidates` в поповере,
  «спросить по выбранным» из корпуса.
- Не входит: фильтр по тегам (фаза 4), сохранение фильтра в журнал сессии (фаза 3),
  автодополнение по сущностям внутри текста.

## Решения

- **Пикер строится по уже загруженному списку документов.** Отдельный роут поиска документов не
  нужен: `GET /documents` отдаёт имя и `document_id`, а корпус на экране уже есть.
- **Фильтр живёт в URL**, как и остальное состояние экрана: `?docs=<id>,<id>&k=20`.
- **Строгий режим - это `document_ids`, а не постфильтрация ответа.** Если документов нет, режим
  выключен: пустой фильтр в API означает «весь корпус».
- **`max_per_document` добавляется в `AskRequest`** для симметрии с `SearchRequest`; поле
  аддитивное, без бампа порта (ADR-0035). Оно проходит через `ChatService` до `pack` в ядре:
  поле, которое API принимает и молча игнорирует, было бы хуже отсутствующего.
- **Пикер и чипы живут в композере.** `Composer` открывает список по хвостовому `@` или кнопке,
  а выбранные документы рисует чипами с удалением. Экран передаёт только `document_ids` и
  состояние URL, поэтому новый чат и продолжающийся диалог ведут себя одинаково.
- **Строгий режим включён, пока выбраны документы.** Снятая галочка не прячет чипы: человек
  видит, о каких документах спрашивал, но `/ask` уходит без фильтра, и экран говорит об этом
  прямым текстом.

## DoD

| DoD | Где |
|---|---|
| `at-picker` | `DocumentPicker.tsx`; `Composer.tsx`: хвостовой `@` или кнопка открывает список, Esc закрывает |
| `filter-chips` | чипы над полем ввода; удаление чипа обновляет URL (`?docs=`) |
| `strict-mode` | `RequestSettings.tsx`: галочка «Только по выбранным документам»; `document_ids` уходит в `/ask` |
| `api-max-per-document` | `AskRequest.max_per_document` → `ChatService` → `Pipeline.ask`; тест границ в `apps/api/tests/test_api.py` |
| `e2e-scoped-ask` | `apps/web/e2e/scoped-chat.spec.ts`: вопрос по 2 документам и отключённый строгий режим |
